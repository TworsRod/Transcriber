"""The app's local web server. It only listens on this computer (127.0.0.1) and nothing leaves it.

The window you see is a normal web page served from here; this file is what lets the page
record, transcribe, write notes and read your library.
"""
import json
import os
import mimetypes
import queue
import re
import secrets
import shutil
import sys
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlparse

from . import slides as slides_mod
from . import backup, config, downloads, exporters, extras, factcheck, index, llm, maintenance, offline, projects, prompts, store, study, trash
from .state import changelog, whats_new, CSP, MAX_JSON, WEB_DIR, ApiError, AppState, _read_json, eng_models, meta_card, open_folder


def _heard(s):
    """Everything a figure in the notes can fairly come from: what was said, what was typed, and the module's slides."""
    proj = projects.Project(s.meta.get("module", ""))
    slides = [p.get("text", "") for p in proj.pages()] if proj.exists else []
    return "\n".join([s.plain_text(with_speaker=False), store.strip_points(s.read_text("my_notes.md")), *slides])


class Handler(BaseHTTPRequestHandler):
    server_version = "LiveTranscriber"
    protocol_version = "HTTP/1.1"
    timeout = 60  # a connection that goes quiet is dropped, instead of holding a thread for ever
    app: AppState = None  # set by make_server

    def log_message(self, *a):
        pass

    # ---- plumbing
    def _host_ok(self):
        host = (self.headers.get("Host") or "").split(":")[0]
        return host in ("127.0.0.1", "localhost")  # blocks DNS-rebinding tricks from other websites

    def _origin_ok(self):
        """A page on another website can't make this app act for you, and neither can a page on another port of this
        computer: cookies are shared between ports, so the whole address (not just the name) has to match."""
        o = self.headers.get("Origin")
        if o and urlparse(o).netloc.lower() != (self.headers.get("Host") or "").lower():
            return False
        return self.headers.get("Sec-Fetch-Site", "same-origin") in ("same-origin", "none")

    def _is_token(self, value):
        return secrets.compare_digest(value.encode(), self.app.token.encode())  # bytes: odd characters can't crash the check

    def _cookie_ok(self):
        for part in (self.headers.get("Cookie") or "").split(";"):
            k, _, v = part.strip().partition("=")
            if k == "lt" and self._is_token(v):
                return True
        return False

    def _safety_headers(self):
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy", CSP)

    def _send(self, status, body=b"", ctype="application/json", headers=None):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self._safety_headers()
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, obj, status=200):
        self._send(status, json.dumps(obj, ensure_ascii=False).encode("utf-8"))

    def _clen(self):
        try:
            return max(0, int(self.headers.get("Content-Length") or 0))
        except ValueError:
            raise ApiError("That didn't go through. Try again.")

    def _body_json(self):
        n = self._clen()
        if n > MAX_JSON:
            raise ApiError("That's too big to send. Try a smaller file.", 413)
        raw = self.rfile.read(n) if n else b"{}"
        self._read += n
        try:
            body = json.loads(raw or b"{}")
            json.dumps(body, ensure_ascii=False).encode("utf-8")  # a lone surrogate (half an emoji) can't be saved or sent back
        except (ValueError, RecursionError):  # UnicodeEncodeError is a ValueError
            raise ApiError("That didn't go through. Try again.")
        if not isinstance(body, dict):  # every handler reads named values from it
            raise ApiError("That didn't go through. Try again.")
        return body

    def _save_upload(self, name):
        """Stream an uploaded file to a temp file (big recordings never sit in memory)."""
        n = self._clen()
        tmpdir = config.DATA_DIR / ".tmp"
        tmpdir.mkdir(parents=True, exist_ok=True)
        if n > shutil.disk_usage(tmpdir).free - (500 << 20):  # keep some room: a full disk breaks saving notes too
            raise ApiError("There isn't enough free space on this computer for that file.", 413)
        safe = re.sub(r"[^\w.\- ]+", "_", Path(name).name) or "upload"
        dest = tmpdir / f"{secrets.token_hex(3)}_{safe}"
        left = n
        try:
            with open(dest, "wb") as f:
                while left > 0:
                    chunk = self.rfile.read(min(1 << 20, left))
                    if not chunk:
                        break
                    f.write(chunk)
                    left -= len(chunk)
                    self._read += len(chunk)
            if left > 0:  # the sender went away part way: a half file must not become a note
                raise ApiError("The upload stopped before it finished. Try again.")
        except BaseException:
            dest.unlink(missing_ok=True)
            raise
        return dest, safe

    def do_HEAD(self):
        self._dispatch()

    def do_GET(self):
        self._dispatch()

    def do_POST(self):
        self._dispatch()

    def do_DELETE(self):
        self._dispatch()

    def _drain(self):
        """Read any request body the handler didn't use, so it can't spill into the next request."""
        try:
            left = self._clen() - self._read
        except ApiError:
            self.close_connection = True
            return
        if left > (4 << 30):  # nobody sends this; just hang up instead of reading it
            self.close_connection = True
            return
        while left > 0:
            chunk = self.rfile.read(min(1 << 20, left))
            if not chunk:
                break
            left -= len(chunk)

    def _dispatch(self):
        self._read = 0
        try:
            self._dispatch_inner()
        finally:
            try:
                self._drain()
            except OSError:
                pass

    def _dispatch_inner(self):
        try:
            if not self._host_ok() or not self._origin_ok():
                return self._send(403, b"Forbidden", "text/plain")
            url = urlparse(self.path)
            q = {k: v[0] for k, v in parse_qs(url.query).items()}
            path = url.path
            # first visit carries the one-time token: remember it in a cookie, then drop it from the address
            if path == "/" and q.get("t") and self._is_token(q["t"]):
                return self._send(302, b"", "text/plain", {
                    "Location": "/", "Set-Cookie": f"lt={self.app.token}; Path=/; HttpOnly; SameSite=Strict"})
            if path == "/api/ping":
                return self._json({"app": "live-transcriber", "version": config.app_version(), "pid": os.getpid()})
            if not self._cookie_ok():
                return self._send(401, "Open this app from its shortcut, not from a saved link.".encode(), "text/plain")
            if path.startswith("/api/"):
                return self._api(path, q)
            return self._static(path)
        except ApiError as e:
            self._json({"error": str(e), "needs": e.needs}, e.status)
        except extras.Needed as e:
            self._json({"error": str(e), "needs": e.feature}, 409)
        except llm.OllamaError as e:  # Ask, recap and deadlines call the AI straight from the page
            self._json({"error": str(e)}, 503)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception:
            traceback.print_exc()
            try:
                self._json({"error": "Something went wrong. Try again. If it keeps happening, close and reopen the app."}, 500)
            except OSError:
                pass

    def _static(self, path):
        rel = "index.html" if path in ("/", "") else unquote(path).lstrip("/")
        try:
            f = (WEB_DIR / rel).resolve()
            found = WEB_DIR.resolve() in f.parents and f.is_file()
        except (OSError, ValueError):  # a name with a NUL in it, or one that is far too long
            found = False
        if not found:
            return self._send(404, b"Not found", "text/plain")
        ctype = mimetypes.guess_type(str(f))[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
            ctype += "; charset=utf-8"
        self._send(200, f.read_bytes(), ctype)

    # ---- the API
    def _api(self, path, q):
        from . import diag
        a, m = self.app, self.command
        parts = [unquote(p) for p in path[5:].split("/") if p]

        if parts == ["events"] and m == "GET":
            return self._events()
        if parts == ["state"] and m == "GET":
            return self._json(self._state())
        if parts == ["sessions"] and m == "GET":
            metas = store.list_metas()
            return self._json({"sessions": [meta_card(x) for x in metas],
                               "recording": a.rec.folder.name if a.rec else None})
        if parts == ["search"] and m == "GET":
            text = (q.get("q") or "").strip()
            return self._json({"hits": self._search(text) if len(text) >= 2 else []})
        if parts == ["settings"] and m == "POST":
            body = self._body_json()
            new = {k: v for k, v in body.items() if k in config.DEFAULT_SETTINGS}
            if not all(config.valid_setting(k, v) for k, v in new.items()):  # a wrong type here would break every later start
                raise ApiError("That setting isn't valid.")
            a.settings.update(new)
            if "fast_mac" in body:
                from . import engine
                engine.reset_model()  # the next recording loads the engine that was just chosen
            if not a.save_settings():
                raise ApiError("Your change is on for now, but couldn't be saved. Check there is free space on this computer.", 507)
            return self._json({"settings": a.settings})
        if parts == ["settings", "save"] and m == "POST":
            if not a.save_settings():
                raise ApiError("Couldn't save the settings. Check there is free space on this computer.", 507)
            return self._json({"saved": True, "machine": config.machine_id()})
        if parts == ["settings", "export"] and m == "GET":
            return self._json({"live_transcriber_settings": 1, **config.export_settings(a.settings)})
        if parts == ["settings", "import"] and m == "POST":
            n = config.import_settings(a.settings, self._body_json())
            if not a.save_settings():
                raise ApiError("The settings were applied but couldn't be saved. Check there is free space on this computer.", 507)
            return self._json({"applied": n, "settings": a.settings})
        if parts == ["prompts"] and m == "GET":
            return self._json({"recipes": prompts.recipes(), "templates": prompts.template_cards(llm.TEMPLATES)})
        if parts == ["prompts", "templates"] and m == "POST":
            b = self._body_json()
            try:
                tid = prompts.save_template(str(b.get("id") or ""), b.get("name"), b.get("sections"), llm.TEMPLATES)
            except ValueError as e:
                raise ApiError(str(e))
            return self._json({"id": tid, "templates": prompts.template_cards(llm.TEMPLATES)})
        if len(parts) == 3 and parts[:2] == ["prompts", "templates"] and m == "DELETE":
            try:
                prompts.delete_template(parts[2], llm.TEMPLATES)
            except ValueError as e:
                raise ApiError(str(e), 404)
            return self._json({"templates": prompts.template_cards(llm.TEMPLATES)})
        if parts == ["prompts", "recipes"] and m == "POST":
            return self._json({"recipes": prompts.save_recipes(self._body_json().get("recipes"))})
        if parts == ["results"] and m == "GET":
            scope, target = ("note", q.get("note", "")) if q.get("note") else ("module", q.get("module", ""))
            return self._json({"results": prompts.list_results(scope, target)})
        if len(parts) == 2 and parts[0] == "results" and m == "DELETE":
            try:
                prompts.delete_result(parts[1])
            except ValueError as e:
                raise ApiError(str(e), 404)
            return self._json({"ok": True})
        if parts == ["devices"] and m == "GET":
            c, mi = a.devices(refresh=q.get("refresh") == "1")
            return self._json({"computer": list(c), "mics": list(mi)})
        if parts == ["record", "start"] and m == "POST":
            b = self._body_json()
            sess = a.start_recording(bool(b.get("computer")), bool(b.get("mic")), (b.get("module") or "").strip(),
                                     b.get("template"), slides=bool(b.get("slides")))
            return self._json({"id": sess.folder.name})
        if parts == ["record", "stop"] and m == "POST":
            return self._json({"id": a.stop_recording()})
        if parts == ["record", "pause"] and m == "POST":
            a.pause_recording()
            return self._json({"paused": True})
        if parts == ["record", "resume"] and m == "POST":
            a.resume_recording()
            return self._json({"paused": False})
        if parts == ["record", "flag"] and m == "POST":
            if not a.rec or a.starting:
                raise ApiError("Not recording.")
            t = a.rec_elapsed()
            a.rec.meta.setdefault("flags", []).append(t)
            a.rec.save_soon()
            return self._json({"t": t})
        if parts == ["record", "module"] and m == "POST":
            mod = (self._body_json().get("module") or "").strip()
            if a.rec:
                a.rec.meta["module"] = mod
                a.rec.save_soon()
                if a.engine:
                    a.engine.set_glossary(a.glossary(mod))
            return self._json({"ok": True})
        if parts == ["import"] and m == "POST":
            return self._import(q)
        if parts == ["import-url"] and m == "POST":
            return self._import_url(self._body_json().get("url"))
        if parts == ["ask"] and m == "POST":
            b = self._body_json()
            question = (b.get("question") or "").strip()
            if not question:
                raise ApiError("Type a question first.")
            return self._json(a.ask(question, b.get("session")))
        if parts == ["open-data-folder"] and m == "POST":
            config.DATA_DIR.mkdir(parents=True, exist_ok=True)
            open_folder(config.DATA_DIR)
            return self._json({"ok": True})
        if parts == ["update", "check"] and m == "POST":
            from . import updater
            try:
                remote = updater.remote_version()
            except ConnectionError as e:
                print(f"Update check failed: {e!r}", file=sys.stderr)
                raise ApiError(str(e))
            except Exception as e:
                print(f"Update check failed: {e!r}", file=sys.stderr)  # goes to the shareable log
                raise ApiError("Couldn't check for updates. Either you're offline or the project page isn't public. (Details are in the log under Settings, Updates & help.)")
            newer = updater.vtuple(remote) > updater.vtuple(config.app_version())
            a.update_info = remote if newer else None
            return self._json({"newer": newer, "version": remote, "current": config.app_version()})
        if parts == ["update", "apply"] and m == "POST":
            if a.recording:
                raise ApiError("Stop recording first, then update.")
            from . import updater
            if any(j["kind"] == "update" and not j["done"] for j in list(a.jobs.values())):
                raise ApiError("An update is already running.")  # a double click must not start a second one
            job = a.start_job("update", "", lambda progress: "updated" if updater.apply_update(progress=progress)
                              else "same")
            return self._json(job)
        if parts == ["changelog"] and m == "GET":
            return self._json({"releases": changelog()})
        if parts == ["update", "rollback"] and m == "GET":
            from . import updater
            return self._json({"version": updater.rollback_info()})
        if parts == ["update", "rollback"] and m == "POST":
            if a.recording:
                raise ApiError("Stop recording first.")
            from . import updater
            try:
                return self._json({"version": updater.rollback()})
            except RuntimeError as e:
                raise ApiError(str(e))
        if parts == ["repair"] and m == "POST":
            if a.recording:
                raise ApiError("Stop recording first.")
            from . import repair
            return self._json(a.start_job("repair", "", repair.run))
        if parts == ["benchmark"] and m == "POST":
            if a.recording:
                raise ApiError("Stop recording first.")
            return self._json(a.start_job("benchmark", "", lambda progress: diag.format_benchmark(
                diag.run_benchmark(a.resolve_model(False), progress))))
        if parts == ["errorlog"] and m == "GET":
            extra = [n for n in self._module_names()]
            try:
                extra += list(a.devices()[0]) + list(a.devices()[1])
            except Exception:
                pass
            return self._json({"text": diag.error_log(extra)})
        if parts == ["undo-delete"] and m == "POST":
            if not trash.restore(str(self._body_json().get("id", "")), config.DATA_DIR):
                raise ApiError("That note can't be brought back any more. Look in the Recycle Bin or Trash.", 404)
            a.hub.publish("sessions")
            return self._json({"ok": True})
        if parts == ["extras"] and m == "GET":
            return self._json(extras.info())
        if parts == ["extras", "install"] and m == "POST":
            f = self._body_json().get("feature")
            if f not in extras.FEATURES:
                raise ApiError("Unknown add-on.")
            return self._json(a.start_job("extras", "", lambda progress: extras.install(f, progress)))
        if parts == ["gpu"] and m == "GET":
            from . import gpu
            return self._json(gpu.info())
        if parts == ["gpu", "install"] and m == "POST":
            from . import gpu
            if a.recording:
                raise ApiError("Stop recording first.")

            def fn(progress):
                text = gpu.install(a.resolve_model(False), progress)
                a.settings["gpu_libs_installed"] = True
                a.save_settings()
                return text
            return self._json(a.start_job("gpu", "", fn))
        if parts == ["gpu", "remove"] and m == "POST":
            from . import gpu
            if a.recording:
                raise ApiError("Stop recording first.")

            def fn(progress):
                text = gpu.uninstall(progress)
                a.settings["gpu_libs_installed"] = False
                a.save_settings()
                return text
            return self._json(a.start_job("gpu", "", fn))
        if parts == ["offline"] and m == "GET":
            return self._json({"rows": offline.check(a.settings)})
        if parts == ["offline", "fix"] and m == "POST":
            keys = self._body_json().get("keys")  # none: everything that is needed
            if keys is not None and not (isinstance(keys, list) and all(isinstance(k, str) for k in keys)):
                raise ApiError("Unknown item.")
            return self._json(a.start_job("offline", "", lambda progress: offline.fix(a.settings, keys, progress)))
        if parts == ["downloads"] and m == "GET":
            return self._json({"downloads": downloads.active()})
        if len(parts) == 3 and parts[0] == "downloads" and parts[2] == "dismiss" and m == "POST":
            downloads.dismiss(parts[1])
            return self._json({"ok": True})
        if parts == ["jobs"] and m == "GET":
            return self._json({"jobs": [j for j in a.jobs.values() if not j["done"]]})
        if len(parts) == 3 and parts[0] == "jobs" and parts[2] == "cancel" and m == "POST":
            a.cancel_job(parts[1])
            return self._json({"ok": True})
        if parts == ["phone"] and m == "GET":
            return self._json(a.phone_hub().status())
        if parts == ["phone", "start"] and m == "POST":
            if a.recording:
                raise ApiError("Stop recording first.")
            try:
                url = a.phone_hub().start()
            except extras.Needed:
                raise
            except RuntimeError as e:
                raise ApiError(str(e))
            try:
                import segno
                qr = segno.make(url, error="m").svg_inline(scale=5, border=2, dark="#111", light="#fff")
            except Exception:
                qr = ""
            return self._json({"url": url, "qr": qr})
        if parts == ["phone", "stop"] and m == "POST":
            a.phone_hub().stop()
            a.phone_stop()
            return self._json({"ok": True})
        if parts == ["warmup"] and m == "POST":
            return self._json({"started": a.warm_up()})
        if parts == ["backup"] and m == "POST":
            if not (a.settings.get("backup_dir") or "").strip():
                raise ApiError("Choose a backup folder first.")
            return self._json(a.backup_now())
        if parts == ["backup", "folders"] and m == "GET":
            return self._json({"folders": backup.suggestions()})
        if parts == ["health"] and m == "GET":
            c, mi = a.devices()
            try:
                have = llm.models()
                ai = "ok" if any(h == a.notes_model() or h.split(":")[0] == a.notes_model() for h in have) else "missing"
            except llm.OllamaError:
                have, ai = [], "down"
            return self._json({"mics": len(mi), "computer": len(c), "ai": ai, "model": a.notes_model()})
        if parts == ["ai"] and m == "GET":
            from . import power
            try:
                installed, running = llm.models(), True
            except llm.OllamaError:
                installed, running = [], False
            return self._json({"installed": installed, "running": running, "ram": power.ram_gb(),
                               "recommended": power.recommended_notes_model()})
        if parts == ["ai", "pull"] and m == "POST":
            model = (self._body_json().get("model") or "").strip()
            if not re.fullmatch(r"[\w.\-:/]+", model):
                raise ApiError("That isn't a model name.")

            def fn(progress):
                llm.pull(model, progress)
                a.settings["notes_model"] = model
                a.save_settings()
                return model
            return self._json(a.start_job("pull", "", fn))
        if parts == ["selftest"] and m == "POST":
            if a.recording:
                raise ApiError("Stop recording first, then test your setup.")
            from . import selftest
            return self._json({"results": selftest.run(a.notes_model(), a.resolve_model(False))})
        if parts == ["storage"] and m == "GET":
            return self._json(maintenance.usage())
        if parts == ["storage", "delete-audio"] and m == "POST":
            if a.recording:
                raise ApiError("Stop recording first.")
            days = self._body_json().get("days")
            if not isinstance(days, int) or isinstance(days, bool) or days < 1:  # no number must never mean "everything"
                raise ApiError("Choose how many days.")
            return self._json({"freed": maintenance.delete_audio(older_than_days=days)})
        if parts == ["wipe"] and m == "POST":
            if a.recording:
                raise ApiError("Stop recording first.")
            if self._body_json().get("confirm") != "DELETE":
                raise ApiError("Type DELETE to confirm.")
            maintenance.wipe()
            a.hub.publish("sessions")
            return self._json({"ok": True})
        if parts == ["quit"] and m == "POST":
            if a.recording:
                raise ApiError("Stop recording first.")
            self._json({"ok": True})
            a.quit_event.set()
            return
        if parts == ["restart"] and m == "POST":
            if a.recording:
                raise ApiError("Stop recording first.")
            if any(not j["done"] for j in a.jobs.values()):
                raise ApiError("Wait for the running task to finish, then restart.")
            a.restart = True
            self._json({"ok": True})
            a.quit_event.set()
            return

        if parts and parts[0] == "modules":
            return self._modules(parts[1:], m, q)
        if len(parts) >= 2 and parts[0] == "session":
            return self._session_api(parts[1], parts[2:], m, q)
        raise ApiError("Couldn't find that.", 404)

    def _state(self):
        a = self.app
        from . import engine as eng, macfast
        s = dict(a.settings)
        s["tray"] = bool(s.get("tray", True)) and extras.have("tray")  # ticked by default, but there is no icon until its add-on is installed: don't claim there is
        recovered, a.recovered = a.recovered, []   # tell the window once
        return {
            "version": config.app_version(), "running_version": config.STARTED_VERSION, "settings": s,
            "whats_new": whats_new(s, config.STARTED_VERSION),
            "auto_model": eng.auto_model(), "fast_mac_here": macfast.apple_silicon(), "models": eng.WHISPER_MODELS, "model_labels": eng.MODEL_LABELS,
            "languages": list(eng.LANGUAGES), "translate_languages": llm.LANGUAGES,
            "recording": a.rec.folder.name if a.rec else None, "starting": a.starting,
            "started": a.rec_started if a.rec and not a.starting else None, "paused": a.paused, "elapsed": a.rec_elapsed() if a.rec else 0,
            "update": a.update_info, "modules": self._module_names(),
            "data_dir": str(config.DATA_DIR),
            "where": [[label, str(p)] for label, p in config.where_is_everything()],
            "platform": sys.platform, "templates": {k: v[0] for k, v in llm.templates().items()},
            "recovered": recovered, "slide_status": a.slide_status,
        }

    def _module_names(self):
        names = {m.get("module") for m in store.list_metas() if m.get("module")}
        names.update(projects.list_projects())
        return sorted(names, key=str.lower)

    def _events(self):
        q = self.app.hub.subscribe()
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "keep-alive")
        self.end_headers()
        try:
            self.wfile.write(b"retry: 1500\n\n")
            self.wfile.flush()
            while not self.app.quit_event.is_set():
                try:
                    msg = q.get(timeout=10)
                    self.wfile.write(f"data: {msg}\n\n".encode("utf-8"))
                except queue.Empty:
                    self.wfile.write(b": keep-alive\n\n")  # also tells us when the window has closed
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            self.app.hub.unsubscribe(q)
            self.close_connection = True

    # ---- sessions
    def _session_api(self, sid, rest, m, q):
        a = self.app
        from . import diarize
        s = a.session(sid)
        live = a.rec is s
        if m == "POST" and rest in (["meta"], ["segment"], ["rename-speaker"], ["factcheck"]):
            if any(a.busy_with(sid, kind) for kind in ("import", "polish", "speakers", "separate")):
                # the job saves its own copy of the note when it ends, which would quietly undo what is typed now
                raise ApiError("This note is being updated in the background. Try again when it has finished.", 409)
        if not rest and m == "GET":
            tr = sorted(p.name[len("translation_"):-3] for p in s.folder.glob("translation_*.md"))
            names = s.meta.get("translations", {})
            return self._json({
                "id": sid, "meta": s.meta, "segments": s.segments, "has_audio": s.has_audio,
                "notes": s.read_text("notes.md"), "live_notes": s.read_text("notes_live.md"),
                "translations": [{"id": t, "language": names.get(t, t.replace("_", " ").title())} for t in tr],
                "live": live, "speakers": diarize.speakers_in(s), "my_notes": s.read_text("my_notes.md"),
                "points": store.parse_points(s.read_text("my_notes.md")),
                "people": projects.Project(s.meta.get("module", "")).people,
                "writing_notes": a.busy_with(sid, "notes"),
                "flags": s.meta.get("flags", []),
                "unheard": factcheck.unheard_figures(s.read_text("notes.md"), _heard(s)),
                "chapters": _read_json(s, "chapters.json"),
                "slides": slides_mod.load(s.folder),
            })
        if rest == ["meta"] and m == "POST":
            b = self._body_json()
            for k in ("title", "module"):
                if k in b:
                    s.meta[k] = str(b[k]).strip()[:200]
            if b.get("template") in llm.templates():
                s.meta["template"] = b["template"]
            s.save()
            self.app.hub.publish("sessions")
            return self._json({"ok": True})
        if len(rest) == 2 and rest[0] == "slide" and m == "GET":
            f = rest[1]
            if not re.fullmatch(r"slide_\d{3}\.jpg", f) or not (s.folder / "slides" / f).is_file():
                raise ApiError("Couldn't find that.", 404)
            return self._send(200, (s.folder / "slides" / f).read_bytes(), "image/jpeg")
        if rest == ["chapters"] and m == "POST":
            return self._json(self.app.make_chapters(sid))
        if rest == ["mynotes"] and m == "POST":
            s.write_text("my_notes.md", self._body_json().get("text", ""))
            return self._json({"ok": True})
        if rest == ["notes"] and m == "POST":
            text = self._body_json().get("text", "")
            s.save_notes(text)
            self.app.hub.publish("sessions")
            return self._json({"ok": True, "unheard": factcheck.unheard_figures(text, _heard(s))})
        if len(rest) == 2 and rest[0] == "translation" and m == "GET":
            if not re.fullmatch(r"[a-z0-9_]+", rest[1]):
                raise ApiError("Couldn't find that.", 404)
            return self._json({"text": s.read_text(f"translation_{rest[1]}.md")})
        if rest == ["segment"] and m == "POST":
            b = self._body_json()
            i, text = int(b.get("index", -1)), (b.get("text") or "").strip()
            if not 0 <= i < len(s.segments) or not text:
                raise ApiError("Nothing to save.")
            old = s.segments[i]["text"]
            s.segments[i]["text"] = text
            s.save()
            learned = projects.Project(s.meta.get("module", "")).learn(old, text) if old != text else {}
            return self._json({"learned": learned})
        if rest == ["factcheck"] and m == "GET":
            proj = projects.Project(s.meta.get("module", ""))
            pages = proj.pages() if proj.exists else []
            if not pages:
                return self._json({"items": [], "have_slides": False})
            items = factcheck.find(s.segments, pages, factcheck.load_ignored(proj.folder))
            return self._json({"items": items, "have_slides": True})
        if rest == ["factcheck"] and m == "POST":
            b = self._body_json()
            word, fix = (b.get("word") or "").strip(), (b.get("suggestion") or "").strip()
            if not word or not re.fullmatch(r"[A-Za-z][A-Za-z'-]*", word):
                raise ApiError("Nothing to change.")
            proj = projects.Project(s.meta.get("module", ""))
            if b.get("ignore"):
                factcheck.save_ignored(proj.folder, factcheck.load_ignored(proj.folder) + [word])
                return self._json({"ok": True})
            if live:
                raise ApiError("Stop recording first.")
            if not re.fullmatch(r"[A-Za-z][A-Za-z'-]*", fix):
                raise ApiError("Nothing to change.")
            n = factcheck.apply(s.segments, word, fix)
            if n:
                s.save()
                proj.learn(word, fix)  # next recordings are corrected automatically
            return self._json({"changed": n})
        if rest == ["polish"] and m == "POST":
            if live:
                raise ApiError("Stop recording first.")
            model = self._body_json().get("model") or "small"
            if model not in eng_models():
                raise ApiError("That model isn't available.")
            lang = s.meta.get("language")
            glossary = a.glossary(s.meta.get("module", ""))
            proj = projects.Project(s.meta.get("module", ""))
            from .importer import repolish
            return self._json(a.start_job("polish", sid, lambda progress: repolish(
                s, model, lang, glossary, progress, fix=proj.fix, reduce_noise=bool(a.settings.get("reduce_noise")), slides=proj.slides_for_fix())))
        if rest == ["versions"] and m == "GET":
            return self._json({"versions": s.versions()})
        if rest == ["restore"] and m == "POST":
            try:
                s.restore_version(self._body_json().get("id", ""))
            except ValueError as e:
                raise ApiError(str(e), 404)
            return self._json({"ok": True})
        if rest == ["recap"] and m == "POST":
            if not s.segments:
                raise ApiError("Nothing has been said yet.")
            end = s.segments[-1]["t1"]
            text = " ".join(g["text"] for g in s.segments if g["t1"] >= end - 240)
            llm.check_model(a.notes_model())
            return self._json({"text": llm.recap(text, a.notes_model(), llm.template_name(s.meta.get("template") or "lecture").lower())})
        if rest == ["deadlines.ics"] and m == "GET":
            notes = s.read_text("notes.md")
            if not notes.strip():
                raise ApiError("Write the notes first, then export their deadlines.")
            llm.check_model(a.notes_model())
            items = llm.deadlines(notes, s.meta.get("created", "")[:10], a.notes_model())
            if not items:
                raise ApiError("No tasks with a clear date were found in these notes.")
            return self._send(200, exporters.to_ics(items, s.folder.name).encode("utf-8"), "text/calendar; charset=utf-8")
        if rest == ["recipe"] and m == "POST":
            return self._json(self.app.run_recipe(self._body_json().get("id", ""), sid=sid))
        if rest == ["study"] and m == "GET":
            d = study.load(s)
            text = "\n".join(f"{c.get('q', '')} {c.get('a', '')}" for c in d["cards"] + d["questions"])
            return self._json({**d, "unheard": factcheck.unheard_figures(text, _heard(s))})
        if rest == ["study"] and m == "POST":
            return self._json(self.app.make_study(sid, self._body_json().get("kind", "")))
        if rest == ["study.csv"] and m == "GET":
            d = study.load(s)
            if not (d["cards"] or d["questions"]):
                raise ApiError("Make some flashcards or practice questions first.")
            return self._send(200, study.to_csv(d).encode("utf-8"), "text/csv; charset=utf-8",
                              {"Content-Disposition": f"attachment; filename*=UTF-8''{quote(exporters.default_filename(s, '_flashcards.csv'))}"})
        if rest == ["make-notes"] and m == "POST":
            return self._json(a.make_notes(sid))
        if rest == ["translate"] and m == "POST":
            lang = (self._body_json().get("language") or "").strip()
            if not lang:
                raise ApiError("Choose a language.")
            return self._json(a.translate(sid, lang))
        if rest == ["speakers"] and m == "POST":
            n = self._body_json().get("count")
            n = int(n) if str(n or "").isdigit() and int(n) > 0 else None
            if live:
                raise ApiError("Stop recording first.")
            extras.need("speakers")
            return self._json(a.start_job("speakers", sid, lambda progress: diarize.label_session(s, n, progress)))
        if rest == ["separate"] and m == "POST":
            if live:
                raise ApiError("Stop recording first.")
            extras.need("separate")
            from . import separate
            model, lang, glossary = a.resolve_model(False), s.meta.get("language"), a.glossary(s.meta.get("module", ""))
            return self._json(a.start_job("separate", sid, lambda progress: separate.separate_session(s, model, lang, glossary, progress)))
        if rest == ["rename-speaker"] and m == "POST":
            b = self._body_json()
            if b.get("source") is not None:  # a line with no speaker yet: name everyone heard on that input
                n = diarize.name_source(s, str(b["source"]), b.get("new", ""))
            else:
                n = diarize.rename_speaker(s, b.get("old", ""), b.get("new", ""))
                if live and a.live_spk:
                    a.live_spk.rename(b.get("old", ""), b.get("new", "").strip())
            projects.Project(s.meta.get("module", "")).add_person(b.get("new", ""))
            return self._json({"renamed": n})
        if rest == ["delete-audio"] and m == "POST":
            if live:
                raise ApiError("Stop recording first.")
            freed = maintenance.delete_audio(sid=sid)
            a.hub.publish("sessions")
            return self._json({"freed": freed})
        if rest == ["delete"] and m == "POST":
            if live:
                raise ApiError("Stop recording before deleting this note.")
            name = trash.hold(s.folder, config.DATA_DIR)
            a.hub.publish("sessions")
            t = threading.Timer(60, trash.flush, args=(config.DATA_DIR,))
            t.daemon = True
            t.start()
            return self._json({"ok": True, "undo": name})
        if rest == ["audio"] and m in ("GET", "HEAD"):
            return self._audio(s)
        if rest == ["export"] and m == "GET":
            fmt = q.get("fmt", "docx")
            if fmt not in ("docx", "pdf", "md", "pptx"):
                raise ApiError("That file type isn't supported.")
            tmp = config.DATA_DIR / ".tmp"
            tmp.mkdir(parents=True, exist_ok=True)
            name = exporters.default_filename(s, "." + fmt)
            out = tmp / f"{secrets.token_hex(3)}_{name}"
            try:
                exporters.export(s, out, s.read_text("notes.md"), q.get("transcript", "1") == "1")
                data = out.read_bytes()
            finally:
                out.unlink(missing_ok=True)
            ctype = {"docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                     "pdf": "application/pdf", "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation", "md": "text/markdown; charset=utf-8"}[fmt]
            return self._send(200, data, ctype, {"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}"})
        raise ApiError("Couldn't find that.", 404)

    def _audio(self, s):
        """Serve the saved recording with Range support, so the player can jump to any line."""
        p = s.audio_path
        if not p.exists():
            raise ApiError("No audio saved for this note.", 404)
        size = p.stat().st_size
        start, end, status = 0, size - 1, 200
        rng = self.headers.get("Range")
        if rng:
            mt = re.fullmatch(r"bytes=(\d*)-(\d*)", rng.strip())
            if mt and (mt.group(1) or mt.group(2)):
                if mt.group(1):
                    start = int(mt.group(1))
                    end = int(mt.group(2)) if mt.group(2) else size - 1
                else:
                    start = max(0, size - int(mt.group(2)))
                end = min(end, size - 1)
                if start > end:
                    return self._send(416, b"", "text/plain", {"Content-Range": f"bytes */{size}"})
                status = 206
        length = end - start + 1
        self.send_response(status)
        self.send_header("Content-Type", "audio/wav")
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(length))
        self._safety_headers()  # the recording must not be kept in the browser's cache
        if status == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.end_headers()
        if self.command == "HEAD":
            return
        with open(p, "rb") as f:
            f.seek(start)
            left = length
            while left > 0:
                chunk = f.read(min(1 << 18, left))
                if not chunk:
                    break
                self.wfile.write(chunk)
                left -= len(chunk)

    # ---- importing recordings / transcripts
    def _import(self, q):
        a = self.app
        kind = q.get("kind", "audio")
        name = q.get("name", "file")
        module = (q.get("module") or "").strip()
        src, safe = self._save_upload(name)
        title = Path(safe).stem
        if kind == "text":
            try:
                paras = projects.text_paragraphs(src)
            except extras.Needed:
                raise  # the page offers the add-on download
            except Exception as e:
                raise ApiError(str(e))
            finally:
                src.unlink(missing_ok=True)
            if not paras:
                raise ApiError("There's no readable text in that file.")
            sess = store.Session.create(module=module, title=title, source="text")
            sess.add_text_import(paras)
            a.hub.publish("sessions")
            return self._json({"id": sess.folder.name, "job": None})
        from . import engine as eng
        from .importer import import_file
        s = a.settings
        lang = eng.LANGUAGES.get(s.get("language", "English"), "en")
        translate = bool(s.get("translate_to_en"))
        sess = store.Session.create(module=module, title=title, source="import", language=lang)
        model = a.resolve_model(translate)
        glossary = a.glossary(module)
        proj = projects.Project(module)

        def fn(progress):
            try:
                n = import_file(src, sess, model, lang, translate, glossary, progress, should_cancel=progress.cancelled,
                                fix=proj.fix, slides=proj.slides_for_fix())
            finally:
                src.unlink(missing_ok=True)
            sess.save()
            if n and s.get("auto_notes", True) and not progress.cancelled():
                a.make_notes(sess.folder.name, quiet=True)
            return n
        job = a.start_job("import", sess.folder.name, fn, cleanup=lambda: src.unlink(missing_ok=True))  # also when it's cancelled while queued
        a.hub.publish("sessions")
        return self._json({"id": sess.folder.name, "job": job["id"]})

    def _search(self, text):
        """Fast path: the SQLite index. If it can't be used, the old scan of every transcript still works.
        At most 4 lines from one note, so a word said a hundred times in one lecture can't push every other note off the list."""
        per_note, shown = 4, {}

        def room(sid):
            shown[sid] = shown.get(sid, 0) + 1
            return shown[sid] <= per_note
        rows = index.search(text)
        if rows is None:
            return [{"id": x.folder.name, "title": x.meta.get("title") or "", "module": x.meta.get("module") or "",
                     "created": x.meta.get("created"), "t0": x.segments[i]["t0"] if x.timed else None, "text": snip[:200]}
                    for x, i, snip in store.search(text, store.list_sessions(), limit=400) if room(x.folder.name)][:40]
        metas = {m["id"]: m for m in store.list_metas()}
        rows = [r for r in rows if r[0] in metas]
        rows.sort(key=lambda r: (metas[r[0]].get("created", ""), -r[1]), reverse=True)
        out = []
        for sid, i, snip in rows:
            if len(out) >= 40:
                break
            if not room(sid):
                continue
            m = metas[sid]
            t0 = None
            if not m.get("timeless"):
                try:
                    t0 = json.loads((config.DATA_DIR / sid / "segments.json").read_text(encoding="utf-8"))[i]["t0"]
                except (OSError, ValueError, IndexError, KeyError):
                    pass
            out.append({"id": sid, "title": m.get("title") or "", "module": m.get("module") or "", "created": m.get("created"), "t0": t0, "text": snip[:200]})
        return out

    def _import_url(self, url):
        from . import engine as eng, youtube
        from .importer import import_file
        a = self.app
        extras.need("youtube")  # before the job starts, so the app can offer Install (a job error can't)
        try:
            url = youtube.check_url(url)
        except ValueError as e:
            raise ApiError(str(e))
        s = a.settings
        module = (s.get("module") or "").strip()
        lang = eng.LANGUAGES.get(s.get("language", "English"), "en")
        translate = bool(s.get("translate_to_en"))
        sess = store.Session.create(module=module, title="YouTube lecture", source="import", language=lang)
        model = a.resolve_model(translate)
        glossary = a.glossary(module)
        proj = projects.Project(module)

        def fn(progress):
            tmp = config.DATA_DIR / ".tmp" / secrets.token_hex(3)
            try:
                src, title = youtube.download_audio(url, tmp, progress)
                if progress.cancelled():
                    return 0
                sess.meta["title"] = title
                sess.meta["imported_from"] = "YouTube"
                n = import_file(src, sess, model, lang, translate, glossary, progress, should_cancel=progress.cancelled,
                                fix=proj.fix, slides=proj.slides_for_fix())
            finally:
                shutil.rmtree(tmp, ignore_errors=True)
            sess.meta["imported_from"] = "YouTube"
            sess.save()
            if n and s.get("auto_notes", True) and not progress.cancelled():
                a.make_notes(sess.folder.name, quiet=True)
            return n
        job = a.start_job("import", sess.folder.name, fn)
        a.hub.publish("sessions")
        return self._json({"id": sess.folder.name, "job": job["id"]})

    # ---- modules (course materials)
    def _modules(self, rest, m, q):
        a = self.app
        if not rest and m == "GET":
            out = []
            for name in self._module_names():
                p = projects.Project(name)
                out.append({"name": name, "files": p.files() if p.exists else [],
                            "terms": len(p.terms) if p.exists else 0})
            return self._json({"modules": out})
        name = rest[0]
        p = projects.Project(name)
        if len(rest) == 1 and m == "GET":
            return self._json({"name": name, "files": p.files() if p.exists else [],
                               "terms": p.terms if p.exists else []})
        if rest[1:] == ["terms"] and m == "POST":
            raw = self._body_json().get("terms", "")
            p.set_terms(re.split(r"[,\n]", raw) if isinstance(raw, str) else list(raw))
            return self._json({"terms": p.terms})
        if rest[1:] == ["files"] and m == "POST":
            src, safe = self._save_upload(q.get("name", "file"))
            final = src.with_name(safe)
            try:
                if final.exists():
                    final.unlink()
                src.rename(final)
                try:
                    pages, new = p.add_file(final)
                except Exception as e:
                    raise ApiError(f"Couldn't read {safe}: {e}")
            finally:
                final.unlink(missing_ok=True)
                src.unlink(missing_ok=True)
            return self._json({"pages": pages, "new_terms": new, "files": p.files(), "terms": p.terms})
        if len(rest) == 3 and rest[1] == "files" and m == "DELETE":
            p.remove_file(rest[2])
            return self._json({"files": p.files()})
        if rest[1:] == ["recipe"] and m == "POST":
            return self._json(a.run_recipe(self._body_json().get("id", ""), module=name))
        if rest[1:] == ["suggest-terms"] and m == "POST":
            model = a.notes_model()
            text = " ".join(pg["text"] for pg in p.pages())
            if not text.strip():
                raise ApiError("Add some slides or documents first.")

            def fn(progress):
                progress("Asking the AI for more terms...")
                llm.check_model(model)
                new = llm.suggest_terms(text, model)
                have = {t.lower() for t in p.terms}
                p.set_terms(p.terms + [t for t in new if t.lower() not in have])
                return len(new)
            return self._json(a.start_job("terms", "", fn))
        raise ApiError("Couldn't find that.", 404)


# --------------------------------------------------------------------------- start
def make_server(port=0):
    from . import diag
    diag.install()
    state = AppState()
    trash.flush(config.DATA_DIR)  # anything deleted just before the app last closed goes to the Recycle Bin/Trash now
    try:
        state.recovered = store.recover_interrupted()
    except Exception:
        traceback.print_exc()
    def warm_index():
        try:
            with index._lock:
                index.sync()
        except Exception:
            pass  # only a speed-up: searching falls back to the slow way
    threading.Thread(target=warm_index, daemon=True).start()
    handler = type("BoundHandler", (Handler,), {"app": state})
    class Quiet(ThreadingHTTPServer):
        def handle_error(self, request, client_address):
            if not isinstance(sys.exc_info()[1], (ConnectionError, TimeoutError)):  # the browser closing a request is normal
                super().handle_error(request, client_address)
    httpd = Quiet(("127.0.0.1", port), handler)
    httpd.daemon_threads = True
    return httpd, state


def watch_window(state, httpd, grace=25):
    """Quit when the window has been closed (but never while a recording or job is running)."""
    def run():
        while not state.quit_event.is_set():
            time.sleep(2)
            idle = state.hub.connected == 0 and time.time() - state.hub.last_seen > grace
            busy = state.recording or state.starting or any(not j["done"] for j in state.jobs.values())
            if idle and not busy and not state.tray_on:
                state.quit_event.set()
            if not busy:
                from . import engine
                engine.unload_if_idle()
        httpd.shutdown()
    threading.Thread(target=run, daemon=True).start()
