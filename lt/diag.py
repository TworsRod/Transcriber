"""Support tools that are safe to share: a scrubbed error log and a benchmark with numbers only.
Nothing here includes audio, transcripts, notes, file paths, names or device names."""
import collections
import getpass
import os
import platform
import re
import socket
import sys
import time
from pathlib import Path

from . import config

_LINES = collections.deque(maxlen=500)
_installed = False


class _Tee:
    """Copies everything written to stderr into a small in-memory log (kept only while the app runs)."""
    def __init__(self, real):
        self.real, self._buf = real, ""

    def write(self, s):
        try:
            self.real.write(s)
        except Exception:
            pass
        self._buf += s
        while "\n" in self._buf:
            line, self._buf = self._buf.split("\n", 1)
            if line.strip():
                _LINES.append(f"{time.strftime('%H:%M:%S')} {line}")
        return len(s)

    def flush(self):
        try:
            self.real.flush()
        except Exception:
            pass

    def __getattr__(self, k):
        return getattr(self.real, k)


def install():
    global _installed
    if not _installed and sys.stderr is not None:
        sys.stderr = _Tee(sys.stderr)
        _installed = True


def _hide_home_path(m):
    """A path inside the home folder: school, course and folder names go; a file name like settings.json stays."""
    segs = re.split(r"[\\/]", m.group(1))[1:]
    last, _, rest = segs[-1].partition(" ")  # a path can hold spaces; where it ends is a guess, so only the last piece is cut at a space
    tail = f"/{last}" if re.search(r"\.\w{1,5}$", last) else ""
    return "<home>/..." + tail + (f" {rest}" if rest else "")


def _hide_sentence(m):
    return f"{m.group(1)}<text>{m.group(1)}" if m.group(2).count(" ") >= 5 else m.group(0)  # words someone said, in an error message


def scrub(text, extra=()):
    """Remove anything that could identify the person or their computer."""
    text = re.sub(r'File "[^"\n]{0,400}?([\\/](?:lt|tools|tests)[\\/][^"\n]+)"', r'File "<app>\1"', text)  # where the app is installed
    text = re.sub(r'File "[^"\n]{0,400}?([\\/]Lib[\\/][^"\n]+)"', r'File "<python>\1"', text)
    text = re.sub(r'File "[^"\n]{0,400}?([\\/]site-packages[\\/][^"\n]+)"', r'File "<python>\1"', text)  # which library failed is worth keeping
    for folder, tag in ((config.DATA_DIR, "<data folder>"), (config.APP_DIR, "<app>"), (Path.home(), "<home>")):  # the notes folder sits inside home
        raw = str(folder)
        if not raw.strip("\\/"):  # a home that is just "/" has no name to hide, and would wipe every slash from the log
            continue
        for form in {raw, raw.replace("\\", "/"), raw.replace("/", "\\")}:  # Windows paths turn up with either slash, in any case
            text = re.sub(re.escape(form), tag, text, flags=re.I)
    text = re.sub(r"(<data folder>[\\/])\d{4}-\d{2}-\d{2}_[^\\/\s'\"]*", r"\1<note>", text)  # a note's folder name holds its module
    text = re.sub(r"<home>((?:[\\/][^\\/\n'\"]+)+)", _hide_home_path, text)  # school, course and folder names inside the home folder
    text = re.sub(r"((?:\\\\){1,2})[A-Za-z0-9_.$-]{2,}(?=\\)", r"\1<host>", text)  # a network share's computer name (before names are swapped)
    for word in sorted({getpass.getuser(), socket.gethostname(), Path.home().name, *extra}, key=len, reverse=True):  # longest first, or "rod" leaves "<name>.smith"
        if word and len(word) > 2:
            text = re.sub(re.escape(word), "<name>", text, flags=re.I)
    text = re.sub(r"[A-Za-z]:\\Users\\[^\\\s]+", r"C:\\Users\\<user>", text, flags=re.I)
    text = re.sub(r"/(?:Users|home)/[^/\s]+", "/<user>", text)
    text = re.sub(r"/Volumes/[^/\s'\"]+", "/Volumes/<drive>", text)  # an external drive's name
    text = re.sub(r"[\w.+-]{1,64}@[\w-]{1,255}\.[\w.-]{1,255}", "<email>", text)  # bounded, or a long line of letters takes minutes
    text = re.sub(r"\b\d{1,3}(?:\.\d{1,3}){3}\b", "<ip>", text)
    text = re.sub(r"(token|cookie|lt)=[^\s;&]+", r"\1=<hidden>", text, flags=re.I)
    text = re.sub(r"(['\"])([^'\"\n]{40,})\1", _hide_sentence, text)
    return text


def system_info():
    from . import gpu, power
    return {"app": config.app_version(), "os": f"{platform.system()} {platform.release()}", "python": platform.python_version(),
            "cpu_threads": os.cpu_count(), "ram_gb": power.ram_gb(), "gpu": gpu.status().get("summary", "unknown")}


def error_log(extra=()):
    info = system_info()
    head = "\n".join(f"{k}: {v}" for k, v in info.items())
    body = "\n".join(_LINES) or "(no messages yet)"
    return scrub(f"Live Transcriber log (names, paths and devices removed)\n{head}\n\n{body}\n", extra)


def run_benchmark(model_name, progress=lambda m: None):
    """Timing numbers only. Uses generated noise, never your recordings."""
    from . import engine
    out = dict(system_info())
    name = engine.resolve_model(model_name)
    out["speech_model"] = name
    t0 = time.time()
    progress("Loading the speech model...")
    model = engine.load_model(name, progress)
    out["model_load_s"] = round(time.time() - t0, 2)
    progress("Timing speech recognition...")
    out["speed_x_realtime"] = round(engine.benchmark(model), 2)
    out["device"] = engine.current_device()
    try:
        import numpy as np
        from . import audio
        rng = np.random.default_rng(2)
        quiet = (rng.standard_normal(16000 * 6) * 0.004).astype(np.float32)
        t1 = time.time()
        audio.denoise(quiet)
        out["noise_reduction_6s_ms"] = round((time.time() - t1) * 1000)
    except Exception:
        pass
    return out


def format_benchmark(r):
    return "Live Transcriber benchmark (numbers only)\n" + "\n".join(f"{k}: {v}" for k, v in r.items()) + "\n"
