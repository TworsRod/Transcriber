"""Paths and saved settings."""
import json
import math
import os
import secrets
import sys
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path.home() / "TranscribeNotes"
SETTINGS_FILE = DATA_DIR / "settings.json"
SAMPLE_RATE = 16000
OLLAMA_URL = "http://127.0.0.1:11434"
REPO = "TworsRod/Transcriber"
BRANCH = "main"


def app_version():
    try:
        return (APP_DIR / "VERSION").read_text().strip()
    except OSError:
        return "0"


STARTED_VERSION = app_version()  # what the running program really is; the files on disk can be newer after an update


DEFAULT_SETTINGS = {
    "whisper_model": "auto",
    "language": "English",
    "notes_model": "llama3.2:3b",
    "module": "",
    "glossary": "",
    "translate_to_en": False,
    "translate_model": "small",
    "live_typing": True,
    "live_speakers": False,
    "auto_separate": False,
    "live_notes_min": 0,
    "use_computer": True,
    "computer_source": "",  # which computer-audio source, when a Mac offers two
    "use_mic": True,
    "auto_improve": False,
    "auto_notes": True,
    "template": "lecture",
    "battery_mode": False,
    "bench_model": "",
    "accent": "",
    "reduce_noise": False,
    "backup_dir": "",
    "onboarded": False,
    "seen_version": "",
    "selfcheck_at": 0,
    "ui_text": "normal",
    "ui_contrast": False,
    "ui_theme": "auto",
    "home_ripple": True,
    "check_updates": True,
    "use_gpu": "auto",
    "fast_mac": "auto",
    "auto_chapters": True,
    "slide_notes": True,
    "capture_slides": False,
    "tray": True,
    "gpu_libs_installed": False,
}


# Things that belong to one computer (its devices, graphics card, installed models, folders, screen). Everything else is shared.
DEVICE_KEYS = {"whisper_model", "notes_model", "use_gpu", "fast_mac", "bench_model", "gpu_libs_installed", "backup_dir", "use_computer", "computer_source", "use_mic",
               "tray", "battery_mode", "translate_model", "capture_slides", "reduce_noise", "live_typing", "live_speakers", "auto_separate", "ui_text", "ui_contrast",
               "ui_theme", "home_ripple", "onboarded", "seen_version", "selfcheck_at"}
_machine = []


def machine_id():
    """A short code for this computer. It is a one-way hash of the network card number and the system name: nothing personal, no computer name."""
    if not _machine:
        import hashlib
        import platform
        import uuid
        _machine.append(hashlib.sha256(f"{uuid.getnode()}|{platform.system()}".encode()).hexdigest()[:12])
    return _machine[0]


def atomic_write(path, text):
    """Write via a temp file so a crash or power cut never leaves a half-written file."""
    path = Path(path)
    tmp = path.with_name(f"{path.name}.{secrets.token_hex(3)}.tmp")
    try:
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def valid_setting(key, value):
    """The same kind of value as the default (a number stays a number) and nothing absurd: a wrong type saved here would break every later start."""
    want = DEFAULT_SETTINGS[key]
    if isinstance(want, bool):
        return isinstance(value, bool)
    if isinstance(want, (int, float)):
        return isinstance(value, (int, float)) and not isinstance(value, bool) and abs(value) < 1e9 and math.isfinite(value)
    return isinstance(value, str) and len(value) <= 20_000


def _read_file():
    try:
        d = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def load_settings():
    """Shared settings from the file, then this computer's own on top. A computer with none yet starts from the old single list (so nothing is lost)."""
    raw = _read_file()
    mine = (raw.get("per_device") or {}).get(machine_id())
    s = dict(DEFAULT_SETTINGS)
    s.update({k: v for k, v in raw.items() if k != "per_device"})
    if isinstance(mine, dict):
        s.update(mine)
    if s.pop("live_translate", None) is True:  # the two translate switches became one
        s["translate_to_en"] = True
    if s.get("whisper_model") == "distil-large-v3":  # no longer offered
        s["whisper_model"] = "turbo"
    return s


def save_settings(s):
    """Shared settings are saved at the top; this computer's go under its own code, and other computers' are left alone."""
    try:
        raw = _read_file()
        per = raw.get("per_device") if isinstance(raw.get("per_device"), dict) else {}
        per[machine_id()] = {k: v for k, v in s.items() if k in DEVICE_KEYS}
        out = {k: v for k, v in raw.items() if k in DEVICE_KEYS}  # keep the old values: a new computer starts from them
        out.update({k: v for k, v in s.items() if k not in DEVICE_KEYS})
        out["per_device"] = per
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        atomic_write(SETTINGS_FILE, json.dumps(out, indent=2))
        return True
    except OSError as e:
        print(f"Couldn't save the settings: {e}", file=sys.stderr)  # goes to the shareable log; the old file is untouched
        return False


def export_settings(s):
    """Settings worth carrying to another computer: no folders."""
    return {k: v for k, v in s.items() if k in DEFAULT_SETTINGS and k not in ("backup_dir", "seen_version", "selfcheck_at", "bench_model", "gpu_libs_installed")}


def import_settings(s, data):
    """Apply a settings file from export_settings. Unknown or wrongly-typed entries are skipped. Returns how many were applied."""
    n = 0
    for k, v in (data or {}).items():
        if k in export_settings(DEFAULT_SETTINGS) and valid_setting(k, v):
            s[k] = v
            n += 1
    return n


def where_is_everything():
    """Plain-language list of where this app keeps things."""
    home = Path.home()
    return [
        ("Recordings, transcripts, notes, course materials, speaker models, settings", DATA_DIR),
        ("Speech-recognition models (downloaded once)", home / ".cache" / "huggingface" / "hub"),
        ("Notes AI models (Ollama)", home / ".ollama" / "models"),
        ("The app itself", APP_DIR),
    ]
