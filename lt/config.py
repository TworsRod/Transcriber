"""Paths and saved settings."""
import json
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
    "live_typing": True,
    "live_speakers": False,
    "live_notes_min": 0,
    "use_computer": True,
    "use_mic": True,
    "auto_notes": True,
    "template": "lecture",
    "battery_saver": True,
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
    "check_updates": True,
    "use_gpu": "auto",
    "auto_chapters": True,
    "slide_notes": True,
    "capture_slides": False,
    "tray": True,
    "gpu_libs_installed": False,
}


def load_settings():
    s = dict(DEFAULT_SETTINGS)
    try:
        s.update(json.loads(SETTINGS_FILE.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        pass
    return s


def save_settings(s):
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        SETTINGS_FILE.write_text(json.dumps(s, indent=2), encoding="utf-8")
    except OSError:
        pass


def where_is_everything():
    """Plain-language list of where this app keeps things."""
    home = Path.home()
    return [
        ("Recordings, transcripts, notes, course materials, speaker models, settings", DATA_DIR),
        ("Speech-recognition models (downloaded once)", home / ".cache" / "huggingface" / "hub"),
        ("Notes AI models (Ollama)", home / ".ollama" / "models"),
        ("The app itself", APP_DIR),
    ]
