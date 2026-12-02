"""One-click update: download the latest version from GitHub and copy it over the app files.
Your recordings and notes live in ~/TranscribeNotes and are never touched."""
import hashlib
import io
import json
import shutil
import ssl
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

from . import config

SKIP_DIRS = {".git", ".venv", "python", "__pycache__", ".github", ".previous"}
# Launcher scripts may be running right now, so existing ones are never overwritten.
KEEP_EXISTING_EXT = {".bat", ".command"}


def _ssl_contexts():
    """Certificate lists to try, best first. Windows' own list (truststore) can fetch a missing middle certificate, which the
    bundled lists can't, and that's what made updates fail now and then. python.org Python on a Mac ships with no roots at all,
    so certifi's list or the Mac's own come next. Verification is never switched off."""
    import ssl
    out = []
    try:
        import truststore
        out.append(truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT))
    except Exception:
        pass
    paths = []
    try:
        import certifi
        paths.append(certifi.where())
    except Exception:
        pass
    paths += ["/etc/ssl/cert.pem", "/private/etc/ssl/cert.pem"]  # macOS system roots
    for p in paths:
        if Path(p).exists():
            try:
                out.append(ssl.create_default_context(cafile=p))
                break
            except Exception:
                pass
    out.append(ssl.create_default_context())
    return out


def _urlopen(url, timeout=20, tries=4):
    """Open an address, trying each certificate list in turn and retrying a few times (a flaky connection or a server that
    briefly sends an incomplete certificate chain usually works a moment later)."""
    req = urllib.request.Request(url, headers={"User-Agent": "LiveTranscriber-updater"})
    ctxs, last = _ssl_contexts(), None
    for i in range(tries):
        try:
            return urllib.request.urlopen(req, timeout=timeout, context=ctxs[i % len(ctxs)])
        except urllib.error.HTTPError:
            raise  # the server answered (e.g. not found): retrying won't help
        except (urllib.error.URLError, OSError) as e:
            last = e
            if i < tries - 1:
                time.sleep(i + 1)
    secure = isinstance(getattr(last, "reason", last), ssl.SSLError)
    raise ConnectionError("Couldn't make a secure connection to GitHub. Check your internet (and that your clock is right) and try again."
                          if secure else "Couldn't reach GitHub. Check your internet and try again.") from last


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
    from . import downloads
    with downloads.track("the app update", failed_text="Couldn't download the update. Check your internet and try again.") as d:
        with _urlopen(url, timeout=60) as r:
            total = int(getattr(r, "headers", {}).get("Content-Length") or 0)  # a plain stream (tests) has none
            if total:
                d.update(size=downloads.fmt_size(total))
            chunks, got = [], 0
            while True:
                block = r.read(1 << 18)
                if not block:
                    break
                chunks.append(block)
                got += len(block)
                d.update(pct=100 * got / total if total else None, note=f"{downloads.fmt_size(got)} so far")
        data = b"".join(chunks)
    zf = zipfile.ZipFile(io.BytesIO(data))
    names = [n for n in zf.namelist() if not n.endswith("/")]
    if not names:
        raise RuntimeError("The download was empty.")
    top = names[0].split("/")[0]
    old_req = _file_hash(app_dir / "requirements.txt")
    changed = []
    prev = app_dir / ".previous"  # a copy of what this update replaces, so it can be undone
    shutil.rmtree(prev, ignore_errors=True)
    manifest = {"version": config.app_version(), "created": [], "replaced": []}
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
            if dst.exists():
                (prev / "files" / rel).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(dst, prev / "files" / rel)
                manifest["replaced"].append(rel.as_posix())
            else:
                manifest["created"].append(rel.as_posix())
            shutil.copy2(src, dst)
            changed.append(str(rel))
    if changed:
        prev.mkdir(parents=True, exist_ok=True)
        (prev / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    if _file_hash(app_dir / "requirements.txt") != old_req:
        progress("Installing new parts (this can take a few minutes)...")
        with downloads.track("new app parts", failed_text="Couldn't download the new parts. Check your internet and try again."):
            res = subprocess.run([sys.executable, "-m", "pip", "install", "-r", str(app_dir / "requirements.txt")],
                                 capture_output=True, text=True)
            if res.returncode != 0:
                raise RuntimeError("Updated the app, but installing new parts failed:\n" + res.stderr[-600:])
    return changed


def rollback_info(app_dir=None):
    """The version an update can be undone to, or None."""
    try:
        return json.loads(((Path(app_dir) if app_dir else config.APP_DIR) / ".previous" / "manifest.json").read_text(encoding="utf-8"))["version"]
    except (OSError, ValueError, KeyError):
        return None


def rollback(app_dir=None):
    """Put back the files the last update replaced and remove the ones it added. Recordings and notes are never touched."""
    app_dir = Path(app_dir) if app_dir else config.APP_DIR
    prev = app_dir / ".previous"
    try:
        m = json.loads((prev / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise RuntimeError("There's no earlier version saved to go back to.")
    root = app_dir.resolve()
    for rel in m["replaced"]:
        dst = (app_dir / rel).resolve()
        if root in dst.parents and (prev / "files" / rel).exists():
            shutil.copy2(prev / "files" / rel, dst)
    for rel in m["created"]:
        dst = (app_dir / rel).resolve()
        if root in dst.parents:
            dst.unlink(missing_ok=True)
    shutil.rmtree(prev, ignore_errors=True)
    return m["version"]
