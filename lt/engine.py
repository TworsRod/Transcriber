"""Live transcription: listens to one or more sources, saves audio, writes timestamped segments."""
import difflib
import os
import queue
import re
import sys
import threading
import time
import zlib
from pathlib import Path

import numpy as np

from . import audio
from .config import SAMPLE_RATE

# Bigger = more accurate but slower. "small" is a good default on a normal laptop CPU.
# "turbo" is the most accurate but needs a stronger computer, and it cannot translate.
WHISPER_MODELS = ["tiny", "base", "small", "turbo", "medium"]
NO_TRANSLATE_MODELS = {"turbo"}
# What the Settings list shows. "turbo" is Whisper large-v3-turbo: the best fit for accented English and lectures.
MODEL_LABELS = {
    "tiny": "tiny (fastest, least accurate)", "base": "base (fast)", "small": "small (balanced)",
    "turbo": "turbo (best for accents and lectures, about 1.6 GB, needs a strong computer)",
    "medium": "medium (accurate but slow, about 1.5 GB)",
}
LANGUAGES = {
    "Auto-detect": None, "English": "en", "Chinese": "zh", "Malay": "ms",
    "Tamil": "ta", "Japanese": "ja", "Korean": "ko", "French": "fr",
    "German": "de", "Spanish": "es", "Indonesian": "id", "Vietnamese": "vi",
}


def auto_model():
    """Pick a speech model that keeps up on this computer (the user never has to choose)."""
    from . import config
    measured = config.load_settings().get("bench_model")  # set by the speed check after the first recording
    if measured:
        return measured
    cores = os.cpu_count() or 4
    return "small" if cores >= 6 else "base"


def resolve_model(name):
    return auto_model() if name in (None, "", "auto") else name


_model_lock = threading.Lock()
_model_cache = {"name": None, "model": None, "used": 0.0, "device": "cpu"}


def current_device():
    return _model_cache["device"]


def load_model(name, progress=lambda m: None):
    """Load the speech model once and keep it, so the second recording starts instantly."""
    name = resolve_model(name)
    with _model_lock:
        _model_cache["used"] = time.time()
        if _model_cache["name"] == name and _model_cache["model"] is not None:
            return _model_cache["model"]
        progress(f"Getting the speech model ready ({name})... the first time it downloads.")
        os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
        _model_cache["model"] = None  # free the old one before loading the new one
        from . import macfast
        fast = macfast.load(name, MODEL_MB.get(name, 500), progress)  # Apple Silicon Mac: the quick engine; anything else: None
        if fast:
            _model_cache.update(model=fast, name=name, device="mac-fast")
            progress("Using the fast speech engine for Apple Silicon Macs.")
            return fast
        from faster_whisper import WhisperModel
        opts = dict(device="cpu", compute_type="int8", cpu_threads=min(8, os.cpu_count() or 4))
        _model_cache["device"] = "cpu"
        from . import config as _cfg, gpu
        if _cfg.load_settings().get("use_gpu", "auto") == "auto" and model_downloaded(name) and gpu.status(name).get("ok"):
            try:  # proven by a separate test run; if it still fails, quietly carry on with the processor
                _model_cache["model"] = WhisperModel(name, local_files_only=True, device="cuda", compute_type=gpu.compute_type())
                _model_cache["device"] = "gpu"
            except Exception:
                gpu.forget_failure()
        if _model_cache["model"] is None:
            try:  # already downloaded: load it without touching the internet at all
                _model_cache["model"] = WhisperModel(name, local_files_only=True, **opts)
            except Exception:
                _model_cache["model"] = _download_model(name, opts)  # first time only: download once, with a pop-up
        _model_cache["name"] = name
        return _model_cache["model"]


_tr_cache = {"name": None, "model": None}


def load_translator(name, progress=lambda m: None):
    """A second, smaller speech model that can translate (turbo can't), kept beside the main one while recording.
    shortcut: it always runs on the processor or the Mac engine, never the graphics card; fine for small/medium, upgrade if it ever lags."""
    with _model_lock:
        if _tr_cache["name"] == name and _tr_cache["model"] is not None:
            return _tr_cache["model"]
        progress(f"Getting the translator ready ({name})... the first time it downloads.")
        _tr_cache["model"] = None
        from . import macfast
        m = macfast.load(name, MODEL_MB.get(name, 500), progress)
        if m is None:
            from faster_whisper import WhisperModel
            opts = dict(device="cpu", compute_type="int8", cpu_threads=min(8, os.cpu_count() or 4))
            try:
                m = WhisperModel(name, local_files_only=True, **opts)
            except Exception:
                m = _download_model(name, opts)
        _tr_cache.update(name=name, model=m)
        return m


def reset_model():
    """Forget the loaded speech model, so the next load picks the right device (card or processor)."""
    with _model_lock:
        _model_cache["model"], _model_cache["name"] = None, None
        _tr_cache.update(model=None, name=None)
        from . import macfast
        macfast.forget()  # also lets go of what the Mac engine keeps for itself


def unload_if_idle(minutes=15):
    """Give the memory back when the app has been idle for a while. The next recording reloads it from disk."""
    with _model_lock:
        if _model_cache["model"] is not None and time.time() - _model_cache["used"] > minutes * 60:
            _model_cache["model"], _model_cache["name"] = None, None
            _tr_cache.update(model=None, name=None)
            from . import macfast
            macfast.forget()
            return True
    return False


# Rough download sizes in MB, so the pop-up can show how far along a first-time download is.
MODEL_MB = {"tiny": 75, "base": 145, "small": 485, "medium": 1530, "turbo": 1620}
MODEL_FOLDER = {"turbo": "faster-whisper-large-v3-turbo"}


def _model_roots(name):
    hub = Path.home() / ".cache" / "huggingface" / "hub"
    folder = MODEL_FOLDER.get(name, f"faster-whisper-{name}")
    return [hub / f"models--{org}--{folder}" for org in ("Systran", "mobiuslabsgmbh", "deepdml")]


def _download_model(name, opts):
    """First time only: fetch the speech model, with the download pop-up showing its size and progress."""
    from . import downloads
    mb = MODEL_MB.get(name, 500)
    size = f"{mb / 1024:.1f} GB" if mb >= 1000 else f"{mb} MB"
    from faster_whisper import WhisperModel
    with downloads.watch_folders(f"the speech model ({name})", size, mb * 2 ** 20, lambda: _model_roots(name),
                                 failed_text="Couldn't download the speech model. Check your internet and try again."):
        return WhisperModel(name, **opts)


def model_downloaded(name):
    """True if the speech model is already on this computer (so warming it up won't start a big download)."""
    name = resolve_model(name)
    from . import macfast
    if macfast.enabled() and name in macfast.REPOS and (Path.home() / ".cache" / "huggingface" / "hub" / macfast.repo_folder(name)).exists():
        return True
    return any(r.exists() for r in _model_roots(name))


def preload(name, progress=lambda m: None):
    """Warm the model in the background while the app opens (only if it's already downloaded)."""
    if not model_downloaded(name):
        return
    def run():
        try:
            load_model(name, progress)
        except Exception:
            pass  # a real error is shown when the user presses Record
    threading.Thread(target=run, daemon=True).start()


def prepare_chunk(chunk, reduce_noise=False):
    """Quiet mics: scale up so speech is clearly audible to the model."""
    if reduce_noise:
        chunk = audio.denoise(chunk)
    peak = float(np.max(np.abs(chunk))) if len(chunk) else 0.0
    if 0.005 < peak < 0.5:
        chunk = chunk * min(0.7 / peak, 12.0)
    return chunk


def is_loop(text):
    """True for Whisper's stuck-record glitch ("in a, in a, in a, ..."): a long line that squashes down to almost nothing."""
    b = text.encode()
    return len(text.split()) >= 12 and len(b) / max(1, len(zlib.compress(b))) > 2.4


# lines Whisper invents out of silence (it learnt them from video subtitles); only dropped when they are the whole line
SILENCE_GHOSTS = {"thank you for watching", "thanks for watching", "please subscribe", "like and subscribe", "subscribe to my channel"}


def trim_loops(text):
    """Cut a repeated phrase (1 to 6 words) out of a line. 8 or more repeats in a row is a glitch, so all of it goes;
    fewer could be someone stressing a point, so one copy stays. Real words around it are kept."""
    words = text.split()
    key = [re.sub(r"\W+", "", w.lower()) for w in words]
    out, i = [], 0
    while i < len(words):
        for n in range(1, 7):
            need = 6 if n == 1 else 4  # one word said 4 or 5 times can be real ("no, no, no, no")
            if i + need * n > len(words):
                continue
            reps = 1
            while i + (reps + 1) * n <= len(words) and key[i + reps * n:i + (reps + 1) * n] == key[i:i + n]:
                reps += 1
            if reps >= need and any(key[i:i + n]):
                out += [] if reps >= 8 else words[i:i + n]
                i += reps * n
                break
        else:
            out.append(words[i])
            i += 1
    return " ".join(out)


def clean_text(text):
    """Remove glitch loops. Returns '' when nothing real is left."""
    text = trim_loops(text)
    if is_loop(text) or not re.search(r"\w", text) or re.sub(r"[^\w ]", "", text.lower()).strip() in SILENCE_GHOSTS:
        return ""
    return text


def _norm(t):
    return " ".join(re.findall(r"[a-z0-9']+", t.lower()))


def benchmark(model, seconds=8):
    """How many times faster than real time this computer runs the model (higher is better)."""
    noise = (np.random.default_rng(1).standard_normal(SAMPLE_RATE * seconds) * 0.05).astype(np.float32)
    t0 = time.time()
    segs, _ = model.transcribe(noise, language="en", beam_size=1, vad_filter=False, without_timestamps=True)
    list(segs)
    return seconds / max(time.time() - t0, 0.01)


class Engine:
    PARTIAL_EVERY = 1.0   # seconds between live-typing updates
    STALL_AFTER = 10.0    # a source that sends nothing for this long has stopped (a block normally takes 0.125 s)
    WATCH_EVERY = 2.0     # how often that is checked
    STOP_WAIT = 15.0      # Stop waits this long for the sources to finish; one that stopped answering is given up on
    SLOW_PARTIAL = 5.0    # if a live-typing update takes longer than this (3 times in a row), switch it off

    def __init__(self, session, on_segment, on_status, on_partial=None, on_level=None):
        self.session = session
        self.on_segment = on_segment  # (index, segment dict)
        self.on_audio = None  # (samples, source, start) after each finished sentence; used for live speaker labels
        self.on_status = on_status
        self.on_level = on_level      # (label, loudness 0..1), a few times a second
        self.peaks = {}
        self._last_level = 0.0
        self.warned_silent = False
        self.warned_src = set()
        self.silent_hints = {}        # label -> what to tell the student if that source hears nothing at all
        self.on_problem = None        # (text): something the student must not miss (a toast), as well as the status line
        self.last_block = {}          # label -> when sound last arrived from that source
        self.stalled, self.disk_full = set(), set()
        self.lost = {}                # label -> seconds to wait before the next try, while that source is down
        self.abandon = threading.Event()  # Stop gave up waiting for a source that stopped answering
        self.capture = {}             # label -> the thread recording that source
        self.writers = {}             # label -> that source's open WAV file, so Stop can close one whose thread is stuck
        self.t_start = 0.0
        self.on_partial = on_partial  # (label, text): the words heard so far, before the sentence is final
        self.partials = False
        self.pending = {}             # label -> (start, audio snapshot), newest only
        self.final_end = {}           # label -> time up to which text is already final
        self.slow_hits = 0
        self.partial_gap = self.PARTIAL_EVERY   # adapts to how fast this computer is
        self.min_gap = self.PARTIAL_EVERY       # raised on battery
        self.lock = threading.Lock()
        self.stop_flag = threading.Event()
        self.paused = threading.Event()   # while set, nothing is heard, saved or typed
        self._paused_at, self._paused_total = None, 0.0
        self.threads = []
        self.chunks = queue.Queue()
        self.model = None
        self.last_text = {}
        self.parts = {}
        self.aec = {}              # microphone label -> EchoCanceller (only when computer audio is recorded too)
        self.reduce_noise = False
        self.live_translate = False    # lectures that switch language: lines heard in another language are translated into English
        self.translator_name = "small"
        self.translator = None
        self.fix = lambda text: text   # learned corrections, set by the app

    def start(self, sources, model_name, language, translate, glossary="", partials=True):
        """sources: {label: soundcard device}"""
        self.stop_flag.clear()
        self.abandon.clear()
        self.model = load_model(model_name, self.on_status)
        if self.stop_flag.is_set():  # Stop was pressed while the model was loading
            return
        if self.live_translate:
            self._get_translator(resolve_model(model_name))
            if self.stop_flag.is_set():
                return
        self.language, self.translate = language, translate
        self.glossary = glossary.strip()
        self.partials = bool(partials and self.on_partial)
        self.session.meta["recording"] = True   # cleared on a clean stop; if still set later, the app recovers it
        self.session.meta["multi_source"] = len(sources) > 1
        self.session.meta["language"] = language
        self.session.save()
        audio.load_detector()
        slow = [d for d in sources.values() if hasattr(d, "prepare")]  # the Mac sound tap: opened now, so the sources start level
        for dev in slow:
            dev.prepare()
        if self.stop_flag.is_set():
            for dev in slow:
                dev.close()
            return
        self.silent_hints = {l: d.silent_hint for l, d in sources.items() if getattr(d, "silent_hint", "")}
        self.parts = {}
        loop = [l for l in sources if l.endswith("(computer audio)")]
        # a microphone next to speakers hears the computer's sound too: learn it from the computer audio and subtract it
        self.aec = {l: audio.EchoCanceller() for l in sources if loop and l not in loop}
        t = threading.Thread(target=self._transcribe_loop, daemon=True)
        t.start()
        self.threads = [t]
        self.t_start = time.time()
        for n, (label, dev) in enumerate(sources.items(), 1):
            # a device name can hold characters a file name can't (a slash, a colon): the name only picks the label, never the file
            self.parts[label] = self.session.folder / f"audio_{n}_{re.sub(r'[^A-Za-z0-9._-]+', '_', label)[:40]}.wav"
            self.last_block[label] = time.time()
            c = threading.Thread(target=self._capture_loop, args=(label, dev), daemon=True)
            c.start()
            self.threads.append(c)
            self.capture[label] = c
        threading.Thread(target=self._watch_sources, daemon=True).start()
        self.on_status("Listening...")

    def _get_translator(self, main_name):
        """The model that translates other languages into English. The main model does it itself when it can (turbo can't)."""
        try:
            if main_name not in NO_TRANSLATE_MODELS:
                self.translator = self.model
            else:
                name = self.translator_name if self.translator_name not in NO_TRANSLATE_MODELS else "small"
                self.translator = load_translator(name, self.on_status)
        except Exception as ex:
            self.live_translate, self.translator = False, None
            self.on_status(f"Live translation couldn't start, so lines are kept in the language spoken. ({str(ex)[:100]})")

    def switch_model(self, name):
        """Change speech model during a recording. The new one is loaded first, so no sentence is lost while it loads."""
        self.model = load_model(name, self.on_status)
        if self.live_translate:
            self._get_translator(name)
        import gc
        gc.collect()
        try:  # the Mac engine keeps a cache of its own
            import mlx.core as mx
            mx.clear_cache()
        except Exception:
            pass

    def elapsed(self):
        """Seconds of recording so far, not counting time spent paused (matches the saved audio and the line times)."""
        now = self._paused_at if self._paused_at is not None else time.time()
        return max(0.0, now - self.t_start - self._paused_total)

    def pause(self):
        if self._paused_at is not None or self.stop_flag.is_set():
            return
        self._paused_at = time.time()
        self.session.meta.setdefault("pauses", []).append({"t": round(self.elapsed(), 1)})  # lets the transcript show where
        self.session.save_soon()
        self.paused.set()
        self.on_status("Paused. Nothing is being recorded.")

    def resume(self):
        if self._paused_at is None:
            return
        gap = time.time() - self._paused_at
        self._paused_total += gap
        self._paused_at = None
        pauses = self.session.meta.get("pauses")
        if pauses:
            pauses[-1]["s"] = round(gap, 1)
        self.session.save_soon()
        self.paused.clear()
        self.on_status("Listening...")

    def set_glossary(self, glossary):
        self.glossary = (glossary or "").strip()

    def stop(self):
        _model_cache["used"] = time.time()
        self.stop_flag.set()
        if self._paused_at is not None:
            self.resume()
        deadline = time.time() + self.STOP_WAIT
        for label, t in list(self.capture.items()):  # the sources first: a stuck one must not hold up the save for ever
            t.join(timeout=1.0 if label in self.stalled else max(0.1, deadline - time.time()))
        self.abandon.set()
        self.threads[0].join(timeout=15) if self.threads else None
        for label, t in list(self.capture.items()):  # a stuck source still has its file open, and Windows won't rename an open file
            w = self.writers.get(label)
            if t.is_alive() and w is not None:
                try:
                    w.close()  # every write already keeps the header current, so nothing heard so far is lost
                except Exception:
                    pass
        audio.mix_wavs(list(self.parts.values()), self.session.audio_path)
        self.session.meta["recording"] = False
        self.session.meta["duration"] = max(self.session.meta.get("duration", 0),
                                            audio.wav_duration(self.session.audio_path) if self.session.has_audio else 0)
        self.session.save()

    def _alert(self, text):
        """A problem the student must not miss: the status line, and a pop-up if the app wired one up."""
        self.on_status(text)
        if self.on_problem:
            self.on_problem(text)

    def _watch_sources(self):
        """A source that goes quiet for good (unplugged, switched off, the computer woke from sleep) can leave its capture
        thread waiting for ever, with the timer still running. Say so, instead of looking like a recording that is going fine."""
        while not self.stop_flag.wait(self.WATCH_EVERY):
            if self.paused.is_set():
                continue
            for label, t in list(self.last_block.items()):
                if time.time() - t < self.STALL_AFTER:
                    if label in self.stalled:
                        self.stalled.discard(label)
                        self.on_status(f"The sound from '{label}' is back.")
                elif label not in self.stalled:
                    self.stalled.add(label)
                    self._alert(f"No sound is coming from '{label}' any more. It may have been unplugged or switched off. "
                                "Everything so far is saved. Press Stop, then Start to carry on.")

    def _reconnect(self, label, dev, err, seg):
        """The sound source failed. Say so once, finish the sentence that was being spoken, then wait a little and look the
        device up again. Returns the device to try next, or None when Stop was pressed meanwhile."""
        if label not in self.lost:
            self.lost[label] = 1.0
            self._alert(f"Lost the sound from '{label}' ({str(err)[:80]}). Trying to get it back...")
            got = seg.flush()
            if got is not None:
                self.chunks.put((label, got[0], got[1]))
        wait = self.lost[label]
        self.lost[label] = min(wait * 2, 10.0)
        if self.stop_flag.wait(wait):
            return None
        try:  # a replugged device can be a new object: look it up by name again
            computer, mics = audio.list_sources()
            dev = {**computer, **mics}.get(label) or dev
        except Exception:
            pass
        return dev

    def _source_is_back(self, label, writer, seg):
        """First sound after a failure: fill the gap with silence, so this source's later lines stay in step with the clock."""
        self.lost.pop(label, None)
        if not self.paused.is_set():
            # shortcut: the fill stops at 30 minutes (a longer outage shifts the later line times); lectures aren't that long
            gap = min(int((time.time() - self.last_block.get(label, time.time())) * SAMPLE_RATE), 1800 * SAMPLE_RATE)
            quiet = np.zeros(SAMPLE_RATE, dtype=np.float32)
            while gap > 0:
                n = min(gap, SAMPLE_RATE)
                self._disk(label, audio.write_block, writer, quiet[:n])
                seg.feed(quiet[:n])
                gap -= n
        self.on_status(f"The sound from '{label}' is back.")

    def _disk(self, label, fn, *args):
        """Saving the audio can fail (the disk is full). Say so once and keep listening: the lines still get typed."""
        try:
            fn(*args)
        except OSError as e:
            if label not in self.disk_full:
                self.disk_full.add(label)
                self._alert(f"The audio can't be saved ({e.strerror or e}). Free up some space on your computer. "
                            "The typing carries on, and Stop will save what it can.")

    def _capture_loop(self, label, dev):
        audio.com_init()
        seg = audio.Segmenter()
        writer = None
        last_partial = time.time()
        last_len = 0
        last_flush = last_follow = time.time()
        was_paused = False
        try:
            writer = audio.open_wav_writer(self.parts[label])
            self.writers[label] = writer
            follow = label.endswith("(computer audio)") and sys.platform == "win32"
            while True:
                moved = None
                try:
                    with dev.recorder(samplerate=SAMPLE_RATE, channels=1, blocksize=audio.blocksize(SAMPLE_RATE // 8)) as rec:
                        while not self.stop_flag.is_set():
                            if follow and time.time() - last_follow > 3:  # headphones plugged in or output switched: keep recording what is played
                                last_follow = time.time()
                                moved = audio.moved_output(dev)
                                if moved:
                                    break
                            data = rec.record(numframes=SAMPLE_RATE // 8)
                            if label in self.lost:
                                self._source_is_back(label, writer, seg)
                            # a phone fills a quiet spell with silence to keep time, so it says when real sound last came
                            self.last_block[label] = getattr(rec, "last_audio", 0.0) or time.time()
                            if self.paused.is_set():  # keep the device drained, but throw the sound away: not saved, not transcribed
                                if not was_paused:
                                    was_paused = True
                                    if self.on_level:
                                        self.on_level(label, 0.0)
                                    got = seg.flush()  # finish the sentence being spoken at the moment of pausing
                                    last_len = 0
                                    with self.lock:
                                        self.final_end[label] = seg.consumed / SAMPLE_RATE
                                        self.pending.pop(label, None)
                                    seg.flushed = False
                                    if got is not None:
                                        self.chunks.put((label, got[0], got[1]))
                                continue
                            was_paused = False
                            block = np.asarray(data, dtype=np.float32).reshape(-1)
                            if label in self.aec:
                                block = self.aec[label].process(block)
                                if not len(block):
                                    continue
                            elif self.aec and label.endswith("(computer audio)"):
                                for c in self.aec.values():
                                    c.push_ref(block)
                            self._disk(label, audio.write_block, writer, block)
                            self._level(label, block)
                            if time.time() - last_flush > 5:
                                last_flush = time.time()
                                self._disk(label, audio.flush_wav, writer)
                            got = seg.feed(block)
                            if seg.flushed:
                                seg.flushed = False
                                last_len = 0
                                with self.lock:
                                    self.final_end[label] = seg.consumed / SAMPLE_RATE
                                    self.pending.pop(label, None)
                            if got is not None:
                                self.chunks.put((label, got[0], got[1]))
                            elif self.partials and time.time() - last_partial >= self.partial_gap:
                                last_partial = time.time()
                                # only re-listen when there is at least half a second of new speech
                                if len(seg.buf) - last_len >= SAMPLE_RATE // 2:
                                    snap = seg.peek()
                                    if snap is not None:
                                        last_len = len(seg.buf)
                                        with self.lock:
                                            self.pending[label] = snap
                        if label in self.aec:  # the last bit of audio the echo canceller was still holding
                            tail = self.aec[label].flush()
                            if len(tail):
                                self._disk(label, audio.write_block, writer, tail)
                                got = seg.feed(tail)
                                if got is not None:
                                    self.chunks.put((label, got[0], got[1]))
                        got = seg.flush()
                        if got is not None:
                            self.chunks.put((label, got[0], got[1]))
                except Exception as e:  # the microphone or speaker failed mid-recording: don't give up on the lecture
                    if self.stop_flag.is_set():
                        break
                    dev = self._reconnect(label, dev, e, seg)
                    if dev is None:
                        break
                    continue
                if not moved or self.stop_flag.is_set():
                    break
                dev = moved
                self.on_status(f"Sound output changed. Now recording from {dev.name}.")
        except Exception as e:  # device problems should not crash the app
            self._alert(f"Audio problem with '{label}': {e}")
        finally:
            if writer is not None:
                writer.close()

    SILENT = 0.004  # louder than this counts as sound
    NOT_ALLOWED_AFTER = 15.0  # a source with a silent_hint that has heard exact zeros this long gets the hint

    def _level(self, label, block):
        rms = float(np.sqrt(np.mean(block ** 2))) if len(block) else 0.0
        self.peaks[label] = max(self.peaks.get(label, 0.0), rms)
        now = time.time()
        if self.on_level and now - self._last_level > 0.2:  # 5 meter updates a second is plenty
            self._last_level = now
            self.on_level(label, min(1.0, rms * 8))
        hint = self.silent_hints.get(label)
        if (not self.warned_silent and self.elapsed() > 10 and self.peaks and max(self.peaks.values()) < self.SILENT
                and len(self.silent_hints) < len(self.parts)):  # not about a microphone when the Mac's own sound is all there is
            self.warned_silent = True  # only if every source is silent, so an idle Zoom track doesn't nag
            self.on_status("No sound heard yet. Check the right microphone is chosen and not muted.")
        elif (label.endswith("(computer audio)") and label not in self.warned_src
              and self.elapsed() > (self.NOT_ALLOWED_AFTER if hint else 10) and self.peaks.get(label, 1) < self.SILENT):
            self.warned_src.add(label)  # the computer's own sound is silent while something else is not
            if hint and self.peaks[label] == 0.0:  # exact zeros: not allowed to record, or nothing has played at all
                self._alert(hint)
            elif hint:  # the Mac sound tap hears something, only very quietly: no output device to set up
                self.on_status("No computer sound heard yet. Check the video is playing and its volume is up.")
            else:
                out = "Windows is playing through the same output you ticked" if sys.platform == "win32" else "the Mac's sound output is your Multi-Output Device (speakers + BlackHole)"
                self.on_status(f"No computer sound heard yet. Check the video is playing, the volume is up, and {out}.")

    ECHO_HOLD = 4.0  # seconds a microphone line waits, so the computer audio's version of the same words is written first

    def _hold_mic(self, label):
        return len(self.parts) > 1 and not label.endswith("(computer audio)") and any(l.endswith("(computer audio)") for l in self.parts)

    def strip_echo(self, label, start, end, text):
        """With microphone + computer audio, the mic can still hear the speakers. Take out the words of a microphone line
        that repeat, in a run of 3 or more, what the other source said around the same time, and keep the rest (that is you
        talking over it). A line that is nearly all echo comes back empty. Computer audio is never touched."""
        if len(self.parts) < 2 or label.endswith("(computer audio)"):
            return text
        words = text.split()
        toks = [(i, t) for i, w in enumerate(words) for t in _norm(w).split()]
        other = [w for g in list(self.session.segments)[-20:]
                 if g.get("source") != label and g["t1"] >= start - 6 and g["t0"] <= end + 6 for w in _norm(g["text"]).split()]
        if not toks or not other:
            return text
        blocks = difflib.SequenceMatcher(None, [t for _, t in toks], other, autojunk=False).get_matching_blocks()
        hit = sum(m.size for m in blocks)
        n = len(toks)
        if n < 3:
            return "" if hit == n else text  # one or two words must match exactly, so a quick "yes" survives
        gone = {toks[k][0] for m in blocks if m.size >= 3 for k in range(m.a, m.a + m.size)}
        kept = [w for i, w in enumerate(words) if i not in gone]
        if hit / n >= 0.7 and (not gone or len(kept) <= 1):
            return ""  # a rough hearing of the same words
        return text if not gone else ("" if len(kept) <= 1 else " ".join(kept))

    def is_echo(self, label, start, end, text):
        return not self.strip_echo(label, start, end, text)

    def _prompt(self, label, chunk=None):
        # quiet audio (far from the speaker) is where Whisper gets stuck, and the last line fed back in makes it worse: leave it out
        quiet = chunk is not None and float(np.max(np.abs(chunk), initial=0.0)) < 0.1
        return " ".join(p for p in (self.glossary, "" if quiet else self.last_text.get(label, "")) if p) or None

    def _take_partial(self):
        with self.lock:
            if not self.pending:
                return None
            label = next(iter(self.pending))
            start, chunk = self.pending.pop(label)
            return label, start, chunk

    def _do_partial(self, label, start, chunk):
        t0 = time.time()
        segments, _ = self.model.transcribe(
            prepare_chunk(chunk, self.reduce_noise), language=None if self.live_translate else self.language,
            task="translate" if self.translate else "transcribe",
            vad_filter=True, beam_size=1, initial_prompt=self._prompt(label, chunk),
            condition_on_previous_text=False, without_timestamps=True, temperature=0.0)
        text = " ".join(s.text.strip() for s in segments).strip()
        if text and clean_text(text) != text:
            text = clean_text(text)
            self.last_text.pop(label, None)
        took = time.time() - t0
        # back off when slow, so live typing never starves the real transcription
        self.partial_gap = min(4.0, max(self.min_gap, took * 1.5))
        self.slow_hits = self.slow_hits + 1 if took > self.SLOW_PARTIAL else 0
        if self.slow_hits >= 3:
            self.partials = False
            self.on_status("Live typing switched off: this computer is too slow for it with this model. "
                           "Sentences will still appear. Try a smaller model for live typing.")
            return
        with self.lock:
            stale = start < self.final_end.get(label, 0.0) - 0.01
        if not stale and self.on_partial:
            self.on_partial(label, text)

    def _translate(self, chunk, lang, beam):
        """English for a stretch heard in another language, or '' if that didn't work (the line is then kept as heard)."""
        try:
            segs, _ = self.translator.transcribe(prepare_chunk(chunk, self.reduce_noise), language=lang, task="translate", vad_filter=True,
                                                 beam_size=beam, initial_prompt=self.glossary or None, condition_on_previous_text=False)
            return " ".join(s.text.strip() for s in segs).strip()
        except Exception as e:
            self.on_status(f"Translation problem: {e}")
            return ""

    def _transcribe_loop(self):
        held = []  # (ready time, chunk): microphone chunks waiting out ECHO_HOLD
        while not (self.stop_flag.is_set() and self.chunks.empty() and not held and
                   (self.abandon.is_set() or not any(t.is_alive() for t in self.threads[1:]))):
            ready = next((h for h in held if h[0] <= time.time() or self.stop_flag.is_set()), None)
            try:
                if ready:
                    held.remove(ready)
                    label, start, chunk = ready[1]
                else:
                    item = self.chunks.get(timeout=0.05)
                    if self._hold_mic(item[0]):
                        held.append((time.time() + self.ECHO_HOLD, item))
                        continue
                    label, start, chunk = item
            except queue.Empty:
                job = self._take_partial() if self.partials else None
                if job:
                    try:
                        self._do_partial(*job)
                    except Exception as e:
                        self.on_status(f"Live typing problem: {e}")
                continue
            try:
                prompt = self._prompt(label, chunk)  # before the volume boost, which would hide that it was quiet
                chunk = prepare_chunk(chunk, self.reduce_noise)
                # if the computer falls behind, listen a little less carefully until it catches up
                beam = 5 if self.chunks.qsize() < 2 else 1
                segments, info = self.model.transcribe(
                    chunk, language=None if self.live_translate else self.language,  # None: it works out the language of each stretch
                    task="translate" if self.translate else "transcribe",
                    vad_filter=True, beam_size=beam, initial_prompt=prompt,
                    condition_on_previous_text=False)
                text = " ".join(s.text.strip() for s in segments).strip()
                if text and clean_text(text) != text:  # stuck on a phrase: cut it and forget the hint, or it gets fed back in
                    self.last_text.pop(label, None)
                    text = clean_text(text)
                extra, heard = {}, text
                lang = getattr(info, "language", None) if self.live_translate and text else None
                if lang and lang != "en" and self.translator is not None:
                    english = self._translate(chunk, lang, beam)
                    if english:
                        text, extra = english, {"orig": heard, "lang": lang}
                text = self.fix(text)
                end = start + len(chunk) / SAMPLE_RATE
                if text:
                    text = self.strip_echo(label, start, end, text)  # the microphone heard the speakers: those words are already there from the other source
                    if not text:
                        continue
                if text:
                    self.last_text[label] = heard[-200:] if extra else text[-200:]  # what was said, in the language it was said in
                    idx = self.session.add_segment(start, end, text, source=label, **extra)
                    self.on_segment(idx, self.session.segments[idx])
                    if self.on_audio:
                        self.on_audio(chunk, label, start)
                elif self.on_partial:
                    self.on_partial(label, "")
            except Exception as e:
                self.on_status(f"Transcription problem: {e}")
        self.on_status("Stopped.")
