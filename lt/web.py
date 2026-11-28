"""The app's local web server. It only listens on this computer (127.0.0.1) and nothing leaves it.

The window you see is a normal web page served from here; this file is what lets the page
record, transcribe, write notes and read your library.
"""
import json
import mimetypes
import os
import queue
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlparse

from . import slides as slides_mod
from . import backup, config, exporters, extras, factcheck, llm, maintenance, projects, rag, store, trash

WEB_DIR = config.APP_DIR / "web"
MAX_JSON = 2_000_000


class ApiError(Exception):
    def __init__(self, message, status=400, needs=""):
        super().__init__(message)
        self.status = status
        self.needs = needs  # an optional add-on the page can offer to download


# --------------------------------------------------------------------------- events
class Hub:
    """Pushes live updates (words being typed, progress) to the open window."""

    def __init__(self):
        self.clients = []
        self.lock = threading.Lock()
        self.last_seen = time.time()

    def subscribe(self):
        q = queue.Queue(maxsize=500)
        with self.lock:
            self.clients.append(q)
        return q

    def unsubscribe(self, q):
        with self.lock:
            if q in self.clients:
                self.clients.remove(q)
            self.last_seen = time.time()

    def publish(self, _type, **data):
        msg = json.dumps({"type": _type, **data}, ensure_ascii=False)
        with self.lock:
            for q in self.clients:
                try:
                    q.put_nowait(msg)
                except queue.Full:
                    pass  # a stalled window just misses a few live updates

    @property
    def connected(self):
        with self.lock:
            return len(self.clients)


# --------------------------------------------------------------------------- the app
def slugify(text):
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_") or "x"


class AppState:
    def __init__(self):
        self.hub = Hub()
        self.settings = config.load_settings()
        self.engine = None
        self.rec = None            # the Session being recorded
        self.rec_started = 0.0
        self.starting = False
        self.cancel_flags = {}
        self.gates = {"heavy": threading.Semaphore(1 if (os.cpu_count() or 4) < 8 else 2), "ai": threading.Semaphore(1)}
        self.tray_on = False       # a corner-of-the-screen icon keeps the app running after the window closes
        self.slides, self.slide_status = None, ""
        self.phone = None          # phone-as-microphone sharing (see lt/phone.py)
        self.last_partial, self.last_status = "", ""
        self.jobs = {}             # id -> dict
        self.job_lock = threading.Lock()
        self.live_busy = False
        self.live_t = 0.0
        self.last_live = 0.0
        self.sources = None        # cached (computer, mics)
        self.token = secrets.token_urlsafe(24)
        self.update_info = None
        self.quit_event = threading.Event()
        self.restart = False       # quit, then start the app again (after an update)
        self.recovered = []        # recordings that were cut short last time and have been rescued

    # ---- helpers
    @property
    def recording(self):
        return self.rec is not None

    def save_settings(self):
        config.save_settings(self.settings)

    def session(self, sid):
        if self.rec is not None and self.rec.folder.name == sid:
            return self.rec  # the live one, so edits and text stay in step
        if not re.fullmatch(r"[\w.\-]+", sid or ""):
            raise ApiError("Couldn't find that.", 404)
        folder = config.DATA_DIR / sid
        if not (folder / "meta.json").exists():
            raise ApiError("That note no longer exists.", 404)
        return store.Session.load(folder)

    def devices(self, refresh=False):
        if self.sources is None or refresh:
            from . import audio
            try:
                self.sources = audio.list_sources()
            except Exception as e:
                self.sources = ({}, {})
                self.hub.publish("toast", level="error", text=f"Couldn't read your audio devices: {e}")
        return self.sources

    def notes_model(self):
        return (self.settings.get("notes_model") or "llama3.2:3b").strip()

    # ---- background jobs (notes, translate, import...)
    # Heavy jobs use the speech model and the processor; AI jobs use Ollama. Each kind takes turns so the computer isn't swamped.
    JOB_CLASS = {"import": "heavy", "polish": "heavy", "speakers": "heavy", "notes": "ai", "translate": "ai", "terms": "ai", "chapters": "ai"}
    CANCELLABLE = {"import"}

    def start_job(self, kind, sid, fn):
        jid = secrets.token_hex(4)
        cls = self.JOB_CLASS.get(kind)
        job = {"id": jid, "kind": kind, "session": sid, "message": "Starting...", "done": False, "error": "",
               "state": "queued" if cls else "running", "cancelled": False, "started": time.time()}
        ev = threading.Event()
        with self.job_lock:
            self.jobs[jid] = job
            self.cancel_flags[jid] = ev
            for old in [k for k, j in self.jobs.items() if j["done"] and time.time() - j.get("ended", 0) > 3600]:
                self.jobs.pop(old, None)
                self.cancel_flags.pop(old, None)

        def progress(msg):
            job["message"] = msg
            self.hub.publish("job", **job)
        progress.cancelled = ev.is_set

        def wait_turn():
            gate = self.gates[cls]
            while True:
                if ev.is_set():
                    return False
                if cls == "heavy" and (os.cpu_count() or 4) < 8 and (self.recording or self.starting):
                    progress("Waiting until the recording ends, so live typing stays smooth.")
                    ev.wait(1)
                    continue
                if gate.acquire(timeout=0.5):
                    return True
                if job["message"] != "Waiting for its turn...":
                    progress("Waiting for its turn...")

        def run():
            got = False
            try:
                if cls:
                    got = wait_turn()
                    if not got:
                        job["cancelled"], job["result"] = True, "cancelled"
                if not cls or got:
                    job["state"] = "running"
                    progress("Starting...")
                    job["result"] = fn(progress)
                    if ev.is_set():
                        job["cancelled"] = True
            except llm.OllamaError as e:
                job["error"] = str(e)
            except Exception as e:  # shown to the user in plain words
                job["error"] = str(e) or e.__class__.__name__
                traceback.print_exc()
            finally:
                if got:
                    self.gates[cls].release()
            if job["cancelled"] and kind == "import" and sid:
                try:  # stopped before anything was written: don't leave an empty note behind
                    sess = self.session(sid)
                    if not sess.segments:
                        trash.move_to_trash(sess.folder)
                except Exception:
                    pass
            job["done"], job["ended"] = True, time.time()
            self.hub.publish("job", **job)
            self.hub.publish("sessions")
        self.hub.publish("job", **job)
        threading.Thread(target=run, daemon=True).start()
        return job

    def cancel_job(self, jid):
        job, ev = self.jobs.get(jid), self.cancel_flags.get(jid)
        if not job or job["done"]:
            raise ApiError("That one has already finished.")
        if job["state"] == "running" and job["kind"] not in self.CANCELLABLE:
            raise ApiError("This one can't be stopped half way, but it won't take long.")
        ev.set()
        job["message"] = "Stopping..."
        self.hub.publish("job", **job)

    def warm_up(self):
        """Load the speech model and wake the notes AI in the background, so Record starts at once."""
        if self.recording:
            return False
        name = self.resolve_model(False)
        from . import engine as eng
        eng.preload(name)
        notes_model = self.notes_model()
        if self.settings.get("auto_notes", True) and notes_model:
            threading.Thread(target=lambda: _wake_ollama(notes_model), daemon=True).start()
        return True

    def backup_now(self, quiet=True):
        dest = (self.settings.get("backup_dir") or "").strip()
        if not dest:
            return None

        def fn(progress):
            progress("Backing up...")
            return backup.run(dest)
        job = self.start_job("backup", "", fn)
        return job

    def busy_with(self, sid, kind):
        return any(j["session"] == sid and j["kind"] == kind and not j["done"] for j in self.jobs.values())

    # ---- recording
    def resolve_model(self, translate):
        from . import engine as eng
        name = eng.resolve_model(self.settings.get("whisper_model", "auto"))
        if translate and name in eng.NO_TRANSLATE_MODELS:
            name = "small"
        return name

    def start_recording(self, use_computer, use_mic, module, template=None, only=None, slides=False):
        from . import engine as eng
        if self.recording or self.starting:
            raise ApiError("Already recording.")
        computer, mics = ({}, {}) if only else self.devices()
        sources = dict(only or {})
        if use_computer and computer:
            label = next(iter(computer))
            sources[label] = computer[label]
        if use_mic and mics:
            label = next(iter(mics))
            sources[label] = mics[label]
        if not sources:
            if use_computer and not computer:
                raise ApiError("No computer audio found. On a Mac, install BlackHole first (see Settings > Help).")
            raise ApiError("No microphone found. Check that one is plugged in and allowed.")
        s = self.settings
        if not only:
            s["use_computer"], s["use_mic"], s["module"] = bool(use_computer), bool(use_mic), module
            s["capture_slides"] = bool(slides)
            self.save_settings()
        lang = eng.LANGUAGES.get(s.get("language", "English"), "en")
        translate = bool(s.get("translate_to_en"))
        if template in llm.TEMPLATES:
            s["template"] = template
            self.save_settings()
        sess = store.Session.create(module=module, language=lang)
        sess.meta["template"] = s.get("template", "lecture")
        self.starting = True
        self.rec = sess
        self.rec_started = time.time()
        self.live_t, self.last_live = 0.0, time.time()
        model_name = self.resolve_model(translate)
        e = eng.Engine(sess, self._on_segment, self._on_status, on_partial=self._on_partial, on_level=self._on_level)
        self.engine = e
        glossary = projects.glossary_for(module, s.get("glossary", ""), accent=s.get("accent", ""))
        e.reduce_noise = bool(s.get("reduce_noise"))
        e.fix = lambda t: projects.Project(sess.meta.get("module", "")).fix(t)
        from . import power
        saving = bool(s.get("battery_saver", True)) and power.on_battery()
        if saving:
            e.min_gap = e.partial_gap = 3.0  # live typing re-listens less often, which saves battery

        def go():
            try:
                e.start(sources, model_name, lang, translate, glossary, bool(s.get("live_typing", True)))
                self.starting = False
                if slides and not extras.have("slides"):
                    self.hub.publish("toast", level="info", text="Slide capture needs a small download first. Turn it on again from Home to install it.")
                elif slides:
                    self._start_slides(sess, e)
                if saving:
                    self.hub.publish("toast", level="info", text="On battery, so live typing is gentler. Plug in for faster typing.")
                if e.model is not None and not s.get("bench_model") and model_name in ("small", "base"):
                    self._speed_check(e.model, model_name)
                self.hub.publish("recording", state="on", id=sess.folder.name, started=self.rec_started)
            except Exception as ex:
                self.starting = False
                self.rec, self.engine = None, None
                self.hub.publish("recording", state="error", text=f"Couldn't start: {ex}")
        threading.Thread(target=go, daemon=True).start()
        return sess

    def _start_slides(self, sess, e):
        from . import slides as sl, windowcap
        if not windowcap.supported():
            self.hub.publish("toast", level="info", text="Slide capture works on Windows and Mac only.")
            return

        def on_status(text):
            self.slide_status = text
            self.hub.publish("slides", text=text)
            if "Heads-up" in text:
                self.hub.publish("toast", level="info", text="The lesson is in a browser. Keep it in its own window so other tabs aren't captured.")
        self.slide_status = ""
        self.slides = sl.SlideWatcher(sess.folder, lambda: time.time() - e.t_start, on_status).start()
        sess.meta["slides"] = True
        sess.save()

    def _speed_check(self, model, name):
        """Once: time the model. If this computer is too slow for it, use a smaller one from next time."""
        def run():
            try:
                from . import engine as eng
                rtf = eng.benchmark(model)
            except Exception:
                return
            pick = name
            if name == "small" and rtf < 2:
                pick = "base"
            elif name == "base" and rtf < 1.5:
                pick = "tiny"
            self.settings["bench_model"] = pick
            self.save_settings()
            if pick != name:
                self.hub.publish("toast", level="info",
                                 text=f"This computer is a bit slow for the '{name}' speech model, so next recording uses '{pick}'.")
        threading.Thread(target=run, daemon=True).start()

    # ---- phone as a microphone
    def phone_hub(self):
        from . import phone
        if self.phone is None:
            self.phone = phone.PhoneHub(self)
        return self.phone

    def phone_start(self, source):
        if self.recording or self.starting:
            raise ApiError("The computer is already recording. Stop that first.")
        sess = self.start_recording(False, False, (self.settings.get("module") or "").strip(), only={"Phone": source})
        sess.meta["source"] = "phone"
        sess.save()
        return sess

    def phone_stop(self):
        if self.rec is not None:
            self.stop_recording()

    def phone_view(self):
        sess = self.rec
        lines = [g["text"] for g in list(sess.segments)[-6:]] if sess else []
        return {"recording": bool(sess) and not self.starting, "starting": self.starting, "lines": lines,
                "partial": self.last_partial if sess else "", "status": self.last_status if sess else "",
                "ended": sess is None}

    def _on_status(self, msg):
        self.last_status = msg
        self.hub.publish("status", text=msg)

    def _on_level(self, label, level):
        self.hub.publish("level", level=round(level, 2))

    def _on_partial(self, label, text):
        self.last_partial = text
        self.hub.publish("partial", source=label, text=text)

    def _on_segment(self, idx, seg):
        self.hub.publish("segment", index=idx, segment=seg)
        self._maybe_live_notes()

    def _maybe_live_notes(self):
        mins = int(self.settings.get("live_notes_min") or 0)
        sess = self.rec
        if not mins or not sess or self.live_busy or time.time() - self.last_live < mins * 60:
            return
        segs = [g for g in list(sess.segments) if g["t0"] >= self.live_t]
        text = " ".join(g["text"] for g in segs)
        if len(text.split()) < 40:
            return
        t_from, t_to = segs[0]["t0"], max(g["t1"] for g in segs)
        model = self.notes_model()
        self.live_busy = True

        def go():
            try:
                llm.check_model(model)
                notes = llm.rolling_notes(text, model)
                sess.write_text("notes_live.md", sess.read_text("notes_live.md")
                                + f"### {store.fmt_time(t_from)} - {store.fmt_time(t_to)}\n{notes}\n\n")
                self.live_t, self.last_live = t_to, time.time()
                self.hub.publish("live_notes", id=sess.folder.name, text=sess.read_text("notes_live.md"))
            except Exception as ex:
                self.settings["live_notes_min"] = 0
                self.hub.publish("toast", level="error", text=f"Live notes stopped: {ex}")
            finally:
                self.live_busy = False
        threading.Thread(target=go, daemon=True).start()

    def stop_recording(self):
        sess, e = self.rec, self.engine
        if sess is None:
            raise ApiError("Not recording.")
        sid = sess.folder.name
        self.hub.publish("recording", state="stopping", id=sid)

        def go():
            try:
                if self.slides:
                    self.slides.stop()
                    self.slides = None
                    self.slide_status = ""
                    self.hub.publish("slides", text="")
                if e:
                    e.stop()
            except Exception as ex:
                self.hub.publish("toast", level="error", text=f"Something went wrong while saving: {ex}")
            sess.save()
            self.rec, self.engine = None, None
            self.hub.publish("recording", state="off", id=sid)
            self.hub.publish("sessions")
            if sess.segments and self.settings.get("auto_notes", True):
                self.make_notes(sid, quiet=True)
            else:
                self.backup_now()
        threading.Thread(target=go, daemon=True).start()
        return sid

    # ---- notes etc.
    def make_notes(self, sid, quiet=False):
        sess = self.session(sid)
        if not sess.segments:
            raise ApiError("There's nothing to write notes from yet.")
        if self.busy_with(sid, "notes"):
            raise ApiError("Notes are already being written.")
        model = self.notes_model()
        text = sess.plain_text(with_time=False, with_speaker=True)
        proj = projects.Project(sess.meta.get("module", ""))
        terms = proj.terms[:80] if proj.exists else None
        template = sess.meta.get("template") or self.settings.get("template", "lecture")
        slides = llm.slide_outline(proj.pages()) if proj.exists and self.settings.get("slide_notes", True) else ""
        mine = sess.read_text("my_notes.md")
        flagged = flagged_lines(sess)
        if flagged:
            mine += ("\nMoments the student flagged as important while listening. Make sure each is covered, "
                     "and mark it with a star (⭐):\n" + "\n".join(f"- {t}" for t in flagged))

        def fn(progress):
            try:
                llm.check_model(model)
            except llm.OllamaError:
                if quiet:  # automatic notes: stay calm, the note still has its transcript
                    self.hub.publish("toast", level="info",
                                     text="Notes weren't written because the AI helper (Ollama) isn't running. "
                                          "Open Ollama, then press Write notes.")
                    return ""
                raise
            self.hub.publish("notes_start", id=sid)
            notes = llm.make_notes(text, model, progress, terms=terms, template=template, mine=mine, slides=slides,
                                   on_token=lambda t: self.hub.publish("notes_delta", id=sid, text=t))
            sess.save_notes(notes + "\n", force=True)
            if self.settings.get("auto_chapters", True):
                try:
                    progress("Finding chapters...")
                    self._write_chapters(sess, model)
                except Exception:
                    pass  # chapters are a bonus: never fail the notes because of them
            self.backup_now()
            return "ok"
        return self.start_job("notes", sid, fn)

    def _write_chapters(self, sess, model):
        dur = max([g["t1"] for g in sess.segments] or [0])
        chapters = llm.make_chapters(list(sess.segments), dur, model, sess.meta.get("template", "lecture"))
        sess.write_text("chapters.json", json.dumps(chapters))
        return chapters

    def make_chapters(self, sid):
        sess = self.session(sid)
        if not sess.segments:
            raise ApiError("There's nothing to split into chapters yet.")
        model = self.notes_model()

        def fn(progress):
            llm.check_model(model)
            progress("Finding chapters...")
            chapters = self._write_chapters(sess, model)
            if not chapters:
                raise RuntimeError("I couldn't find clear chapters in this one. It may be too short.")
            return len(chapters)
        return self.start_job("chapters", sid, fn)

    def translate(self, sid, language):
        sess = self.session(sid)
        if not sess.segments:
            raise ApiError("There's nothing to translate yet.")
        model = self.notes_model()
        source = sess.read_text("notes.md").strip() or sess.plain_text(with_time=False)

        def fn(progress):
            llm.check_model(model)
            out = llm.translate(source, language, model, progress)
            sess.write_text(f"translation_{slugify(language)}.md", out + "\n")
            sess.meta.setdefault("translations", {})[slugify(language)] = language
            sess.save()
            return slugify(language)
        return self.start_job("translate", sid, fn)

    def ask(self, question, sid):
        model = self.notes_model()
        if sid:
            pool = [self.session(sid)]
        else:
            pool = store.list_sessions()
        chunks = [c for s in pool for c in rag.chunks_for(s)]
        for module in sorted({s.meta.get("module", "") for s in pool}):
            proj = projects.Project(module)
            if proj.exists:
                chunks += proj.chunks()
        top = rag.rank(question, chunks, k=6)
        llm.check_model(model)
        ans, sources = llm.ask(question, top, model)
        return {"answer": ans, "sources": sources}


# --------------------------------------------------------------------------- HTTP
def open_folder(path):
    path = str(path)
    if sys.platform.startswith("win"):
        os.startfile(path)  # noqa
    elif sys.platform == "darwin":
        subprocess.run(["open", path])
    else:
        subprocess.run(["xdg-open", path])


def _read_json(sess, name, default=None):
    try:
        return json.loads(sess.read_text(name) or "null") or ([] if default is None else default)
    except ValueError:
        return [] if default is None else default


def _wake_ollama(model):
    """Ask Ollama to load the notes model into memory (it keeps it for 30 minutes). Silent if Ollama isn't running."""
    try:
        llm.generate(model, "Hi", max_tokens=1, timeout=120)
    except Exception:
        pass


def eng_models():
    from . import engine
    return engine.WHISPER_MODELS


def flagged_lines(sess):
    """Transcript lines near each moment the student pressed Flag."""
    out = []
    for t in sess.meta.get("flags", []):
        for g in sess.segments:
            if g["t1"] >= t - 15 and g["t0"] <= t + 3 and g["text"] not in out:
                out.append(g["text"])
    return out


def meta_card(m):
    return {k: m.get(k) for k in ("id", "title", "module", "created", "duration", "has_notes", "preview",
                                  "words", "timeless", "source")}


CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
       "media-src 'self' blob:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")


class Handler(BaseHTTPRequestHandler):
    server_version = "LiveTranscriber"
    protocol_version = "HTTP/1.1"
    app: AppState = None  # set by make_server

    def log_message(self, *a):
        pass

    # ---- plumbing
    def _host_ok(self):
        host = (self.headers.get("Host") or "").split(":")[0]
        return host in ("127.0.0.1", "localhost")  # blocks DNS-rebinding tricks from other websites

    def _origin_ok(self):
        o = self.headers.get("Origin")  # a page on another website can't make this app act for you
        return not o or (urlparse(o).hostname or "") in ("127.0.0.1", "localhost")

    def _cookie_ok(self):
        for part in (self.headers.get("Cookie") or "").split(";"):
            k, _, v = part.strip().partition("=")
            if k == "lt" and secrets.compare_digest(v, self.app.token):
                return True
        return False

    def _send(self, status, body=b"", ctype="application/json", headers=None):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy", CSP)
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
            return json.loads(raw or b"{}")
        except ValueError:
            raise ApiError("That didn't go through. Try again.")

    def _save_upload(self, name):
        """Stream an uploaded file to a temp file (big recordings never sit in memory)."""
        n = self._clen()
        tmpdir = config.DATA_DIR / ".tmp"
        tmpdir.mkdir(parents=True, exist_ok=True)
        safe = re.sub(r"[^\w.\- ]+", "_", Path(name).name) or "upload"
        dest = tmpdir / f"{secrets.token_hex(3)}_{safe}"
        left = n
        with open(dest, "wb") as f:
            while left > 0:
                chunk = self.rfile.read(min(1 << 20, left))
                if not chunk:
                    break
                f.write(chunk)
                left -= len(chunk)
                self._read += len(chunk)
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
        left = self._clen() - self._read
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
            if path == "/" and q.get("t") and secrets.compare_digest(q["t"], self.app.token):
                return self._send(302, b"", "text/plain", {
                    "Location": "/", "Set-Cookie": f"lt={self.app.token}; Path=/; HttpOnly; SameSite=Strict"})
            if path == "/api/ping":
                return self._json({"app": "live-transcriber", "version": config.app_version()})
            if not self._cookie_ok():
                return self._send(401, "Open this app from its shortcut, not from a saved link.".encode(), "text/plain")
            if path.startswith("/api/"):
                return self._api(path, q)
            return self._static(path)
        except ApiError as e:
            self._json({"error": str(e), "needs": e.needs}, e.status)
        except extras.Needed as e:
            self._json({"error": str(e), "needs": e.feature}, 409)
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
        f = (WEB_DIR / rel).resolve()
        if WEB_DIR.resolve() not in f.parents or not f.is_file():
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
            hits = store.search(text, store.list_sessions(), limit=40) if len(text) >= 2 else []
            return self._json({"hits": [{"id": x.folder.name, "title": x.meta.get("title") or "",
                                         "module": x.meta.get("module") or "", "created": x.meta.get("created"),
                                         "t0": x.segments[i]["t0"] if x.timed else None, "text": snip[:200]}
                                        for x, i, snip in hits]})
        if parts == ["settings"] and m == "POST":
            body = self._body_json()
            allowed = set(config.DEFAULT_SETTINGS) | {"auto_notes"}
            a.settings.update({k: v for k, v in body.items() if k in allowed})
            a.save_settings()
            return self._json({"settings": a.settings})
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
        if parts == ["record", "flag"] and m == "POST":
            if not a.rec or a.starting:
                raise ApiError("Not recording.")
            t = round(time.time() - a.rec_started, 1)
            a.rec.meta.setdefault("flags", []).append(t)
            a.rec.save_soon()
            return self._json({"t": t})
        if parts == ["record", "module"] and m == "POST":
            mod = (self._body_json().get("module") or "").strip()
            if a.rec:
                a.rec.meta["module"] = mod
                a.rec.save_soon()
                if a.engine:
                    a.engine.set_glossary(projects.glossary_for(mod, a.settings.get("glossary", ""), accent=a.settings.get("accent", "")))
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
            except Exception:
                raise ApiError("Couldn't check for updates. Either you're offline or the project page isn't public.")
            newer = updater.vtuple(remote) > updater.vtuple(config.app_version())
            a.update_info = remote if newer else None
            return self._json({"newer": newer, "version": remote, "current": config.app_version()})
        if parts == ["update", "apply"] and m == "POST":
            if a.recording:
                raise ApiError("Stop recording first, then update.")
            from . import updater
            job = a.start_job("update", "", lambda progress: "updated" if updater.apply_update(progress=progress)
                              else "same")
            return self._json(job)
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
            return self._json({"freed": maintenance.delete_audio(older_than_days=int(days) if days is not None else 0)})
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
        from . import engine as eng
        s = dict(a.settings)
        recovered, a.recovered = a.recovered, []   # tell the window once
        return {
            "version": config.app_version(), "running_version": config.STARTED_VERSION, "settings": s,
            "auto_model": eng.auto_model(), "models": eng.WHISPER_MODELS,
            "languages": list(eng.LANGUAGES), "translate_languages": llm.LANGUAGES,
            "recording": a.rec.folder.name if a.rec else None, "starting": a.starting,
            "started": a.rec_started if a.rec else None,
            "update": a.update_info, "modules": self._module_names(),
            "data_dir": str(config.DATA_DIR),
            "where": [[label, str(p)] for label, p in config.where_is_everything()],
            "platform": sys.platform, "templates": {k: v[0] for k, v in llm.TEMPLATES.items()},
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
        if not rest and m == "GET":
            tr = sorted(p.name[len("translation_"):-3] for p in s.folder.glob("translation_*.md"))
            names = s.meta.get("translations", {})
            return self._json({
                "id": sid, "meta": s.meta, "segments": s.segments, "has_audio": s.has_audio,
                "notes": s.read_text("notes.md"), "live_notes": s.read_text("notes_live.md"),
                "translations": [{"id": t, "language": names.get(t, t.replace("_", " ").title())} for t in tr],
                "live": live, "speakers": diarize.speakers_in(s), "my_notes": s.read_text("my_notes.md"),
                "people": projects.Project(s.meta.get("module", "")).people,
                "writing_notes": a.busy_with(sid, "notes"),
                "flags": s.meta.get("flags", []),
                "chapters": _read_json(s, "chapters.json"),
                "slides": slides_mod.load(s.folder),
            })
        if rest == ["meta"] and m == "POST":
            b = self._body_json()
            for k in ("title", "module"):
                if k in b:
                    s.meta[k] = str(b[k]).strip()[:200]
            if b.get("template") in llm.TEMPLATES:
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
            s.save_notes(self._body_json().get("text", ""))
            self.app.hub.publish("sessions")
            return self._json({"ok": True})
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
            glossary = projects.glossary_for(s.meta.get("module", ""), a.settings.get("glossary", ""), accent=a.settings.get("accent", ""))
            proj = projects.Project(s.meta.get("module", ""))
            from .importer import repolish
            return self._json(a.start_job("polish", sid, lambda progress: repolish(
                s, model, lang, glossary, progress, fix=proj.fix, reduce_noise=bool(a.settings.get("reduce_noise")))))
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
            return self._json({"text": llm.recap(text, a.notes_model(), (s.meta.get("template") or "lecture"))})
        if rest == ["deadlines.ics"] and m == "GET":
            notes = s.read_text("notes.md")
            if not notes.strip():
                raise ApiError("Write the notes first, then export their deadlines.")
            llm.check_model(a.notes_model())
            items = llm.deadlines(notes, s.meta.get("created", "")[:10], a.notes_model())
            if not items:
                raise ApiError("No tasks with a clear date were found in these notes.")
            return self._send(200, exporters.to_ics(items, s.folder.name).encode("utf-8"), "text/calendar; charset=utf-8")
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
            return self._json(a.start_job("speakers", sid, lambda progress: diarize.label_session(s, n, progress)))
        if rest == ["rename-speaker"] and m == "POST":
            b = self._body_json()
            n = diarize.rename_speaker(s, b.get("old", ""), b.get("new", ""))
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
            trash.move_to_trash(s.folder)
            a.hub.publish("sessions")
            return self._json({"ok": True})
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
        glossary = projects.glossary_for(module, s.get("glossary", ""), accent=s.get("accent", ""))

        def fn(progress):
            try:
                n = import_file(src, sess, model, lang, translate, glossary, progress, should_cancel=progress.cancelled)
            finally:
                src.unlink(missing_ok=True)
            sess.save()
            if n and s.get("auto_notes", True) and not progress.cancelled():
                a.make_notes(sess.folder.name, quiet=True)
            return n
        job = a.start_job("import", sess.folder.name, fn)
        a.hub.publish("sessions")
        return self._json({"id": sess.folder.name, "job": job["id"]})

    def _import_url(self, url):
        from . import engine as eng, youtube
        from .importer import import_file
        a = self.app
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
        glossary = projects.glossary_for(module, s.get("glossary", ""), accent=s.get("accent", ""))

        def fn(progress):
            tmp = config.DATA_DIR / ".tmp" / secrets.token_hex(3)
            try:
                src, title = youtube.download_audio(url, tmp, progress)
                if progress.cancelled():
                    return 0
                sess.meta["title"] = title
                sess.meta["imported_from"] = "YouTube"
                n = import_file(src, sess, model, lang, translate, glossary, progress, should_cancel=progress.cancelled)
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
    try:
        state.recovered = store.recover_interrupted()
    except Exception:
        traceback.print_exc()
    handler = type("BoundHandler", (Handler,), {"app": state})
    httpd = ThreadingHTTPServer(("127.0.0.1", port), handler)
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
