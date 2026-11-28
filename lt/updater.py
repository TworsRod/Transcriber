"""One-click update: download the latest version from GitHub and copy it over the app files.
Your recordings and notes live in ~/TranscribeNotes and are never touched."""
import hashlib
import io
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

from . import config

SKIP_DIRS = {".git", ".venv", "__pycache__", ".github"}
# Launcher scripts may be running right now, so existing ones are never overwritten.
KEEP_EXISTING_EXT = {".bat", ".command"}


def _urlopen(url, timeout=20):
    req = urllib.request.Request(url, headers={"User-Agent": "LiveTranscriber-updater"})
    return urllib.request.urlopen(req, timeout=timeout)


def vtuple(v):
    out = []
    for p in str(v).strip().split("."):
        digits = "".join(ch for ch in p if ch.isdigit())
        out.append(int(digits) if digits else 0)
    return tuple(out)


def remote_version(raw_base=None):
    base = raw_base or f"https://raw.githubusercontent.com/{config.REPO}/{config.BRANCH}"
    with _urlopen(f"{base}/VERSION") as r:
        return r.read().decode().strip()


def update_available(raw_base=None):
    """Returns the newer version string, or None. Never raises (no internet is fine)."""
    try:
        remote = remote_version(raw_base)
    except Exception:
        return None
    return remote if vtuple(remote) > vtuple(config.app_version()) else None


def _file_hash(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest() if Path(p).exists() else ""


def apply_update(zip_url=None, app_dir=None, progress=lambda m: None):
    """Download + copy files. Returns list of changed files. Raises on failure."""
    app_dir = Path(app_dir) if app_dir else config.APP_DIR
    url = zip_url or f"https://github.com/{config.REPO}/archive/refs/heads/{config.BRANCH}.zip"
    progress("Downloading the latest version...")
    with _urlopen(url, timeout=60) as r:
        data = r.read()
    zf = zipfile.ZipFile(io.BytesIO(data))
    names = [n for n in zf.namelist() if not n.endswith("/")]
    if not names:
        raise RuntimeError("The download was empty.")
    top = names[0].split("/")[0]
    old_req = _file_hash(app_dir / "requirements.txt")
    changed = []
    with tempfile.TemporaryDirectory() as tmp:
        zf.extractall(tmp)
        src_root = Path(tmp) / top
        if not (src_root / "app.py").exists():
            raise RuntimeError("The download doesn't look like the app (app.py missing).")
        progress("Installing...")
        for src in src_root.rglob("*"):
            if src.is_dir():
                continue
            rel = src.relative_to(src_root)
            if any(part in SKIP_DIRS for part in rel.parts):
                continue
            dst = app_dir / rel
            if dst.exists() and dst.suffix.lower() in KEEP_EXISTING_EXT:
                continue
            if dst.exists() and dst.read_bytes() == src.read_bytes():
                continue
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            changed.append(str(rel))
    if _file_hash(app_dir / "requirements.txt") != old_req:
        progress("Installing new parts (this can take a few minutes)...")
        res = subprocess.run([sys.executable, "-m", "pip", "install", "-r", str(app_dir / "requirements.txt")],
                             capture_output=True, text=True)
        if res.returncode != 0:
            raise RuntimeError("Updated the app, but installing new parts failed:\n" + res.stderr[-600:])
    return changed
