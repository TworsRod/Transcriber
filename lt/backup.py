"""Copy your notes to a folder you choose (OneDrive, iCloud Drive, a USB stick). Only changed files are copied."""
import shutil
from pathlib import Path

from . import config

SKIP = {".tmp", ".index.db", ".index.db-journal", ".pending_delete", ".window", "models", ".running.json", ".lock", "phone"}  # "phone" holds a private key while sharing


def suggestions():
    home = Path.home()
    cands = [home / "OneDrive", home / "Library/Mobile Documents/com~apple~CloudDocs", home / "iCloud Drive",
             home / "Dropbox", home / "Google Drive"]
    return [str(c) for c in cands if c.exists()]


def run(dest, src=None):
    """Mirror the notes folder into dest/Live Transcriber backup. Returns the number of files copied."""
    src = Path(src) if src else config.DATA_DIR
    dest = Path(dest).expanduser()
    if not str(dest).strip() or dest.resolve() == src.resolve() or src.resolve() in dest.resolve().parents:
        raise ValueError("Pick a folder outside the notes folder.")
    root = dest / "Live Transcriber backup"
    root.mkdir(parents=True, exist_ok=True)
    n = 0
    for f in src.rglob("*"):
        rel = f.relative_to(src)
        if not f.is_file() or rel.parts[0] in SKIP or f.suffix == ".tmp":
            continue
        out = root / rel
        st = f.stat()
        if out.exists() and out.stat().st_size == st.st_size and out.stat().st_mtime >= st.st_mtime:
            continue
        out.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(f, out)
        n += 1
    return n
