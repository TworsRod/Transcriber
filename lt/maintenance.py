"""Storage use, deleting old audio, and wiping everything."""
import time
from pathlib import Path

from . import config, store, trash


def _size(path):
    return path.stat().st_size if path.is_file() else sum(f.stat().st_size for f in path.rglob("*") if f.is_file())


def usage(root=None):
    root = Path(root) if root else config.DATA_DIR
    audio = text = 0
    notes = []
    for d in root.iterdir() if root.exists() else []:
        if not (d / "meta.json").exists():
            continue
        a = sum(f.stat().st_size for f in d.glob("*.wav"))
        t = _size(d) - a
        audio, text = audio + a, text + t
        notes.append({"id": d.name, "audio": a})
    projects = _size(root / "projects") if (root / "projects").exists() else 0
    return {"audio": audio, "text": text, "materials": projects, "notes": len(notes)}


def delete_audio(sid=None, older_than_days=None, root=None):
    """Remove saved audio but keep transcripts and notes. Returns bytes freed."""
    root = Path(root) if root else config.DATA_DIR
    freed, cutoff = 0, time.time() - (older_than_days or 0) * 86400
    for d in [root / sid] if sid else list(root.iterdir()):
        if not (d / "meta.json").exists():
            continue
        s = store.Session.load(d)
        if older_than_days is not None:
            from datetime import datetime
            if datetime.fromisoformat(s.meta.get("created", "2999-01-01")).timestamp() > cutoff:
                continue
        for f in d.glob("*.wav"):
            freed += f.stat().st_size
            f.unlink()
    return freed


def wipe(root=None):
    """Delete every note, recording and course file for good (not the app, models or settings)."""
    root = Path(root) if root else config.DATA_DIR
    for d in list(root.iterdir()) if root.exists() else []:
        if d.name in ("projects", "results", ".pending_delete") or (d / "meta.json").exists():
            trash.delete_forever(d)
    (root / ".index.db").unlink(missing_ok=True)  # the search index holds transcript words, so it goes too
