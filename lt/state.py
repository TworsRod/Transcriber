"""The app's working parts: the running state (recording, jobs, settings) and the helpers around it. The web server in web.py uses these."""
import json
import os
import queue
import re
import secrets
import subprocess
import sys
import threading
import time
import traceback

from . import backup, config, downloads, extras, llm, offline, power, projects, prompts, rag, store, study, trash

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
        downloads.set_sink(self.hub.publish)  # every download reports to the window's pop-up
        self.settings = config.load_settings()
        self.engine = None
        self.live_spk = None
        self.rec = None            # the Session being recorded
        self.rec_started = 0.0     # moves later by the length of each pause, so "now - rec_started" is the recording time so far
        self.paused_at = None      # when the current pause began (None = not paused)
        self.starting = False
        self._start_lock = threading.Lock()
        self.cancel_flags = {}
        self.gates = {"heavy": threading.Semaphore(1 if (os.cpu_count() or 4) < 8 else 2), "ai": threading.Semaphore(1)}
        self.tray_on = False       # a corner-of-the-screen icon keeps the app running after the window closes
        self.rec_awake = False
        self.slides, self.slide_status = None, ""
        self.phone = None          # phone-as-microphone sharing (see lt/phone.py)
        self.last_partial, self.last_status = "", ""
        self.jobs = {}             # id -> dict
        self.job_lock = threading.Lock()
        self.live_busy = False
        self.live_notes_off = False  # live notes gave up for THIS recording; the setting itself is left alone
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
        return config.save_settings(self.settings)

    def session(self, sid):
        if self.rec is not None and self.rec.folder.name == sid:
            return self.rec  # the live one, so edits and text stay in step
        if not re.fullmatch(r"\w[\w.\-]*", sid or "") or len(sid) > 150:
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

    def glossary(self, module):
        """Words to help the speech engine: the module's key terms plus the student's own glossary and accent."""
        return projects.glossary_for(module, self.settings.get("glossary", ""), accent=self.settings.get("accent", ""))

    def notes_model(self):
        return (self.settings.get("notes_model") or "llama3.2:3b").strip()

    # ---- background jobs (notes, translate, import...)
    # Heavy jobs use the speech model and the processor; AI jobs use Ollama. Each kind takes turns so the computer isn't swamped.
    JOB_CLASS = {"import": "heavy", "polish": "heavy", "speakers": "heavy", "separate": "heavy", "notes": "ai", "translate": "ai", "terms": "ai", "chapters": "ai", "study": "ai", "recipe": "ai"}
    CANCELLABLE = {"import"}

    def start_job(self, kind, sid, fn, cleanup=None):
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

        p0 = {}

        def progress(msg):
            job["message"] = msg
            m = re.search(r"(\d+)%", msg or "")
            if m:  # percent + a rough time-left guess from how fast the percent has been climbing
                pc, now = int(m.group(1)), time.time()
                first = p0.setdefault("v", (pc, now))
                job["pct"] = pc
                job["eta"] = int((now - first[1]) * (100 - pc) / (pc - first[0])) if pc - first[0] >= 2 else None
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
                    with power.awake:
                        job["result"] = fn(progress)
                    if ev.is_set():
                        job["cancelled"] = True
            except llm.OllamaError as e:
                job["error"] = str(e)
            except FileNotFoundError:
                job["error"] = "That note was deleted or moved while this was running, so nothing was saved."
            except Exception as e:  # shown to the user in plain words
                job["error"] = str(e) or e.__class__.__name__
                traceback.print_exc()
            finally:
                if got:
                    self.gates[cls].release()
                if cleanup:  # whatever the job was given to work on (an uploaded file) goes whether it ran, failed or was cancelled
                    try:
                        cleanup()
                    except Exception:
                        pass
            if (job["cancelled"] or job["error"]) and kind == "import" and sid:
                try:  # stopped or failed before anything was written: don't leave an empty note behind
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
        if self.settings.get("auto_notes", True) and notes_model and not power.low_memory():  # on 8 GB the notes AI waits until recording ends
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

    def start_recording(self, *args, **kw):
        """Two Starts at the same moment (two windows, a double click) would each begin a recording and leave one running that
        Stop can't reach. The second one is told to wait."""
        if not self._start_lock.acquire(blocking=False):
            raise ApiError("A recording is already starting.")
        try:
            return self._start_recording(*args, **kw)
        finally:
            self._start_lock.release()

    def _start_recording(self, use_computer, use_mic, module, template=None, only=None, slides=False, computer_source=""):
        from . import engine as eng
        if self.recording:
            raise ApiError("Already recording.")
        if self.starting:  # Stop was pressed while the speech model was still loading: it has to finish first
            raise ApiError("The speech model is still getting ready from your last Start. Try again in a moment.")
        computer, mics = ({}, {}) if only else self.devices(refresh=True)  # headphones may have been plugged in since the app opened
        sources = dict(only or {})
        if use_computer and computer:
            want = computer_source or self.settings.get("computer_source")  # a Mac can offer two: BlackHole and its own tap
            label = want if want in computer else next(iter(computer))
            sources[label] = computer[label]
        if use_mic and mics:
            label = next(iter(mics))
            sources[label] = mics[label]
        if not sources:
            if use_computer and not computer:
                raise ApiError("No computer audio found. A Mac needs macOS 14.2 or later, or BlackHole (see Settings > Updates & help).")
            raise ApiError("No microphone found. Check that one is plugged in and allowed.")
        s = self.settings
        if not only:
            s["use_computer"], s["use_mic"], s["module"] = bool(use_computer), bool(use_mic), module
            s["capture_slides"] = bool(slides)
            if computer_source in computer:
                s["computer_source"] = computer_source
            self.save_settings()
        lang = eng.LANGUAGES.get(s.get("language", "English"), "en")
        # one switch: with English or Auto-detect only the stretches in other languages are translated; with another language, everything
        translate = bool(s.get("translate_to_en")) and lang not in ("en", None)
        mixed = bool(s.get("translate_to_en")) and not translate
        if template in llm.templates():
            s["template"] = template
            self.save_settings()
        sess = store.Session.create(module=module, language=lang)
        sess.meta["template"] = s.get("template", "lecture")
        self.starting = True
        self.rec = sess
        self.rec_started = time.time()
        self.paused_at = None
        self.live_t, self.last_live = 0.0, time.time()
        self.live_notes_off = False
        try:
            model_name = chosen = self.resolve_model(translate)
            switch = self._battery_switch(chosen)
            if switch and power.on_battery():
                model_name = switch.current = switch.low
            e = eng.Engine(sess, self._on_segment, self._on_status, on_partial=self._on_partial, on_level=self._on_level)
            e.on_problem = lambda m: self.hub.publish("toast", level="error", text=m)  # a lost microphone must not go unnoticed
            self.engine = e
            glossary = self.glossary(module)
            e.reduce_noise = bool(s.get("reduce_noise"))
            e.live_translate = mixed
            e.translator_name = s.get("translate_model") or "small"
            e.fix = lambda t: projects.Project(sess.meta.get("module", "")).fix(t)
            saving = power.on_battery()
            if saving:
                e.min_gap = e.partial_gap = 3.0  # live typing re-listens less often, which saves battery
        except Exception as ex:  # otherwise the app would say "recording" for ever and Start would never work again
            traceback.print_exc()
            self.starting, self.rec, self.engine = False, None, None
            trash.delete_forever(sess.folder)  # the empty note this attempt made
            raise ApiError(f"Couldn't start: {ex}", 500)

        def go():
            try:
                e.start(sources, model_name, lang, translate, glossary, bool(s.get("live_typing", True)))
                if e.stop_flag.is_set() or self.rec is not sess:  # Stop was pressed while the model loaded: nothing to switch on
                    self.starting = False
                    return
                self.rec_started = e.t_start  # the clock the saved audio and every line use, so flags and typed notes line up with them
                self.starting = False
                if not self.rec_awake:
                    power.awake.__enter__()  # no sleeping mid-lecture; released when recording stops
                    self.rec_awake = True
                if slides and not extras.have("slides"):
                    self.hub.publish("toast", level="info", text="Slide capture needs a small download first. Turn it on again from Home to install it.")
                elif slides:
                    self._start_slides(sess, e)
                if saving:
                    self.hub.publish("toast", level="info", text="On battery, so live typing is gentler. Plug in for faster typing.")
                if switch:
                    if model_name != chosen:
                        self.hub.publish("toast", level="info", text=f"Battery mode: on battery, so the smaller {model_name} speech model is used. It switches back when you plug in.")
                    threading.Thread(target=self._watch_power, args=(e, switch), daemon=True).start()
                if e.model is not None and not s.get("bench_model") and model_name in ("small", "base") and model_name == chosen:
                    self._speed_check(e.model, model_name)
                self._start_live_speakers(sess, e)
                self.hub.publish("recording", state="on", id=sess.folder.name, started=self.rec_started)
            except Exception as ex:
                self.starting = False
                self.rec, self.engine = None, None
                self.hub.publish("recording", state="error", text=f"Couldn't start: {ex}")
        threading.Thread(target=go, daemon=True).start()
        return sess

    POWER_POLL = 15  # seconds between looks at the charger

    def _battery_switch(self, chosen):
        """Battery mode (off unless switched on): a PowerSwitch, or None when it doesn't apply or the smaller model isn't downloaded yet."""
        if not self.settings.get("battery_mode") or power.battery_model(chosen) == chosen:
            return None
        low = power.battery_model(chosen)
        if not offline.speech_ready(low):
            self.hub.publish("toast", level="info", text=f"Battery mode needs the {low} speech model downloaded first, so it's off for this recording. Settings, Ready for offline? can download it.")
            return None
        return power.PowerSwitch(chosen)

    def _watch_power(self, e, switch):
        """While recording, follow the charger: smaller speech model when unplugged, the chosen one when plugged in."""
        while not e.stop_flag.wait(self.POWER_POLL):
            old = switch.current
            new = switch.update(power.on_battery())
            if not new:
                continue
            try:
                e.switch_model(new)
            except Exception as ex:
                switch.current = old
                self.hub.publish("toast", level="info", text=f"Battery mode couldn't change the speech model, so it stays as it is. ({str(ex)[:100]})")
                continue
            self.hub.publish("toast", level="info", text=f"Unplugged, so the smaller {new} speech model is used to save battery." if new == switch.low
                             else f"Plugged in, so back to the {new} speech model.")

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
        self.slides = sl.SlideWatcher(sess.folder, e.elapsed, on_status, paused=e.paused.is_set).start()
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

    def _start_live_speakers(self, sess, e):
        """Speaker labels while recording. Only if the student turned it on and the speakers add-on is installed; never asks mid-recording."""
        if not self.settings.get("live_speakers") or not extras.have("speakers"):
            return

        def go():
            try:
                from . import diarize, livespk
                _, emb = diarize.ensure_models()
                if self.rec is not sess:
                    return
                live = livespk.LiveSpeakers(emb, lambda src, t0, name: self._on_speaker(sess, src, t0, name), on_off=lambda: self.hub.publish(
                    "toast", level="info", text="Live speaker labels switched off: this computer is too slow for them. Stop will still work out the speakers."))
                self.live_spk = live
                sess.meta["live_speakers"] = True

                def feed(chunk, label, start):
                    if not (sess.meta.get("source_names") or {}).get(label):  # an input the student already named is one person
                        live.submit(chunk, label, start)
                e.on_audio = feed
            except Exception:
                self.hub.publish("toast", level="info", text="Live speaker labels couldn't start. Stop will still work out the speakers.")
        threading.Thread(target=go, daemon=True).start()

    def _on_speaker(self, sess, source, t0, name):
        with sess._lock:
            seg = next((g for g in reversed(sess.segments) if g.get("source") == source and abs(g["t0"] - t0) < 1e-6), None)
            if seg is None or seg.get("speaker"):
                return
            seg["speaker"] = name
        self.hub.publish("speaker", t0=t0, source=source, speaker=name)

    def _on_segment(self, idx, seg):
        self.hub.publish("segment", index=idx, segment=seg)
        self._maybe_live_notes()

    def _maybe_live_notes(self):
        mins = int(self.settings.get("live_notes_min") or 0)
        sess = self.rec
        if not mins or not sess or self.live_notes_off or self.live_busy or time.time() - self.last_live < mins * 60:
            return
        if power.low_memory():  # as promised in v2.32: on 8 GB the notes AI waits until recording ends, or the Mac swaps and typing lags
            self.live_notes_off = True
            self.hub.publish("toast", level="info", text="Live notes are off on this computer: its memory is too small to run the notes AI "
                                                         "alongside the speech model. The notes are written when you stop.")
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
                self.live_notes_off = True
                self.hub.publish("toast", level="error", text=f"Live notes stopped for this recording: {ex}")
            finally:
                self.live_busy = False
        threading.Thread(target=go, daemon=True).start()

    @property
    def paused(self):
        return self.paused_at is not None

    def rec_elapsed(self):
        """Seconds recorded so far, not counting pauses."""
        return round((self.paused_at or time.time()) - self.rec_started, 1)

    def pause_recording(self):
        if not self.rec or self.starting or not self.engine:
            raise ApiError("Not recording.")
        if self.paused:
            return
        self.paused_at = time.time()
        self.engine.pause()
        self.hub.publish("recording", state="paused", id=self.rec.folder.name, elapsed=self.rec_elapsed())

    def resume_recording(self):
        if not self.rec or not self.paused:
            return
        self.rec_started += time.time() - self.paused_at
        self.paused_at = None
        self.engine.resume()
        self.hub.publish("recording", state="resumed", id=self.rec.folder.name, started=self.rec_started)

    def stop_recording(self):
        sess, e = self.rec, self.engine
        if sess is None:
            raise ApiError("Not recording.")
        sid = sess.folder.name
        self.paused_at = None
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
            if self.rec_awake:
                self.rec_awake = False
                power.awake.__exit__(None, None, None)
            live, self.live_spk = self.live_spk, None
            refine = False
            try:
                if live:
                    live.close()
                refine = bool(sess.meta.pop("live_speakers", False)) and sess.segments
                sess.save()
            except Exception as ex:  # e.g. the disk is full: the audio is already in the note's folder, and the app must not stay "recording"
                traceback.print_exc()
                self.hub.publish("toast", level="error", text=f"The last part couldn't be saved ({ex}). Free up some space on this computer; the audio is kept in the note's folder.")
            self.rec, self.engine = None, None
            self.hub.publish("recording", state="off", id=sid)
            self.hub.publish("sessions")
            if self.settings.get("auto_separate") and extras.have("separate") and sess.has_audio and sess.segments:
                try:  # does the speaker pass too, so it replaces the refine below. Waits until live typing is idle on small computers
                    refine = False
                    from . import separate
                    model, lang, glossary = self.resolve_model(False), sess.meta.get("language"), self.glossary(sess.meta.get("module", ""))
                    self.start_job("separate", sid, lambda progress: separate.separate_session(sess, model, lang, glossary, progress))
                except Exception:
                    pass
            if refine and sess.has_audio:  # a fuller pass over the saved audio; names the student chose are kept
                try:
                    from . import diarize
                    self.start_job("speakers", sid, lambda progress: diarize.label_session(sess, None, progress))
                except Exception:
                    pass
            if sess.segments and sess.has_audio and self.settings.get("auto_improve") and not refine:
                self._improve_then_notes(sess, sid)
            elif sess.segments and self.settings.get("auto_notes", True):
                self.make_notes(sid, quiet=True)
            else:
                self.backup_now()
        threading.Thread(target=go, daemon=True).start()
        return sid

    def _improve_then_notes(self, sess, sid):
        """A second, fuller pass over the saved audio, then the notes are written from the better transcript."""
        from .importer import repolish
        proj = projects.Project(sess.meta.get("module", ""))
        model, lang = self.resolve_model(False), sess.meta.get("language")
        glossary = self.glossary(sess.meta.get("module", ""))

        def fn(progress):
            try:
                repolish(sess, model, lang, glossary, progress, fix=proj.fix, reduce_noise=bool(self.settings.get("reduce_noise")), slides=proj.slides_for_fix())
            except Exception as ex:  # the live transcript is still there, so carry on to the notes
                self.hub.publish("toast", level="info", text=f"The extra improving pass didn't finish ({ex}). Your live transcript was kept.")
            self.hub.publish("sessions")
            if sess.segments and self.settings.get("auto_notes", True):
                self.make_notes(sid, quiet=True)
            else:
                self.backup_now()
        self.start_job("polish", sid, fn)

    # ---- notes etc.
    def make_notes(self, sid, quiet=False):
        sess = self.session(sid)
        if not sess.segments:
            raise ApiError("There's nothing to write notes from yet.")
        if self.busy_with(sid, "notes"):
            raise ApiError("Notes are already being written.")
        model = self.notes_model()
        if power.low_memory() and not self.recording:
            from . import engine
            engine.reset_model()  # 8 GB: give the speech model's memory back before the notes AI loads
        text = sess.plain_text(with_time=False, with_speaker=True)
        proj = projects.Project(sess.meta.get("module", ""))
        terms = proj.terms[:80] if proj.exists else None
        template = sess.meta.get("template") or self.settings.get("template", "lecture")
        slides = llm.slide_outline(proj.pages()) if proj.exists and self.settings.get("slide_notes", True) else ""
        mine = sess.read_text("my_notes.md")  # its [12:03] stamps show which part of a long recording each point belongs with
        times = [g["t0"] for g in sess.segments for _ in f"{sess.who(g)} {g['text']}".split()] if sess.timed else []  # one per word of `text`
        flagged = flagged_lines(sess)

        def fn(progress):
            if len(text.split()) < llm.MIN_NOTES_WORDS:  # too little to write notes from: a small model would make something up
                if quiet:
                    self.backup_now()
                    return ""
                raise ApiError("There isn't enough in this recording to write notes from yet.")
            try:
                llm.check_model(model)
            except llm.OllamaError as ex:
                if quiet:  # automatic notes: stay calm, the note still has its transcript
                    self.hub.publish("toast", level="info", text=f"Notes weren't written. {ex} Then press Write notes.")
                    self.backup_now()
                    return ""
                raise
            self.hub.publish("notes_start", id=sid)
            notes = llm.make_notes(text, model, progress, terms=terms, template=template, mine=mine, slides=slides, flagged=flagged,
                                   times=times, on_token=lambda t: self.hub.publish("notes_delta", id=sid, text=t))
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
        chapters = llm.make_chapters(list(sess.segments), dur, model, llm.template_name(sess.meta.get("template", "lecture")))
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

    def make_study(self, sid, kind):
        sess = self.session(sid)
        if kind not in study.KINDS:
            raise ApiError("Choose flashcards or practice questions.")
        source = sess.read_text("notes.md").strip() or sess.plain_text(with_time=False)
        if len(source.split()) < llm.MIN_NOTES_WORDS:
            raise ApiError("There isn't enough in this note to make revision material from yet.")
        model = self.notes_model()

        def fn(progress):
            llm.check_model(model)
            cards = study.make(kind, source, model, progress)
            if not cards:
                raise RuntimeError("The AI didn't give back anything usable. Try again, or try a bigger AI model in Settings.")
            study.save(sess, kind, cards)
            return len(cards)
        return self.start_job("study", sid, fn)

    def run_recipe(self, rid, sid=None, module=None):
        """Follow a saved prompt on one note, or on every note in a module. The answer is saved and shown next to what it was run on."""
        recipe = next((r for r in prompts.recipes() if r["id"] == rid), None)
        if not recipe:
            raise ApiError("That saved prompt isn't there any more.", 404)
        if sid:
            sessions, scope, target = [self.session(sid)], "note", sid
        else:
            module = (module or "").strip()
            sessions = [store.Session.load(config.DATA_DIR / m["id"]) for m in reversed(store.list_metas()) if m.get("module") == module]
            scope, target = "module", module
        docs = [(s.label, s.read_text("notes.md").strip() or s.plain_text(with_time=False)) for s in sessions]
        docs = [d for d in docs if len(d[1].split()) >= llm.MIN_NOTES_WORDS]
        if not docs:
            raise ApiError("There isn't enough in " + ("this note" if sid else "this module's notes") + " to run a prompt on yet.")
        model = self.notes_model()
        title = sessions[0].meta.get("title") or sessions[0].label if sid else module

        def fn(progress):
            llm.check_model(model)
            text = llm.run_recipe(recipe["prompt"], docs, model, progress)
            if not text.strip():
                raise RuntimeError("The AI didn't give back anything. Try again.")
            return prompts.save_result(recipe["name"], scope, target, title, text)["id"]
        return self.start_job("recipe", sid or "", fn)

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
            fresh = self.session(sid)  # the note may have been edited while this ran: add to its latest version, not the old copy
            fresh.meta.setdefault("translations", {})[slugify(language)] = language
            fresh.save()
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


def changelog():
    """Every release's notes, newest first, from the file shipped with the app (works offline)."""
    try:
        return json.loads((config.APP_DIR / "whatsnew.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []


def whats_new(settings, running):
    """Release notes newer than the last version the student saw. People who have just started using the app see none."""
    vt = lambda v: tuple(int(x) for x in re.findall(r"\d+", v or "0")[:3])
    seen = settings.get("seen_version") or ("2.11.0" if settings.get("onboarded") else running)
    rows = changelog()
    return [r for r in rows if vt(seen) < vt(r["v"]) <= vt(running)]
