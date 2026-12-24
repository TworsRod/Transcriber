"""Undo the last update. Standard library only, and no other part of the app: app.py uses this when a freshly updated
app can't even start."""
import json
import shutil
from pathlib import Path


def restore(app_dir, prev, m):
    """Put back the files an update replaced (the version number last) and remove the ones it added."""
    root = app_dir.resolve()
    for rel in sorted(m["replaced"], key=lambda r: r == "VERSION"):
        dst = (app_dir / rel).resolve()
        if root in dst.parents and (prev / "files" / rel).exists():
            shutil.copy2(prev / "files" / rel, dst)
    for rel in m["created"]:
        dst = (app_dir / rel).resolve()
        if root in dst.parents:
            dst.unlink(missing_ok=True)


def undo_unconfirmed(app_dir):
    """If the last update has never started properly, put the previous version back and return its number. Otherwise None."""
    prev = Path(app_dir) / ".previous"
    if not (prev / "unconfirmed").exists():
        return None
    try:
        m = json.loads((prev / "manifest.json").read_text(encoding="utf-8"))
        version = m["version"]
        restore(Path(app_dir), prev, m)
    except (OSError, ValueError, KeyError):
        return None
    shutil.rmtree(prev, ignore_errors=True)
    return version


def confirm(app_dir):
    """The app has started, so the last update is fine."""
    try:
        (Path(app_dir) / ".previous" / "unconfirmed").unlink(missing_ok=True)
    except OSError:
        pass
