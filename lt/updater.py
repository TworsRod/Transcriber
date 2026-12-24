"""One-click update: download the latest version from GitHub and copy it over the app files.
Your recordings and notes live in ~/TranscribeNotes and are never touched."""
import hashlib
import io
import json
import os
import re
import shutil
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

from . import config, recover

# tests/ and tools/ are for building the app, and the ready-to-run download doesn't have them, so an update doesn't add them
SKIP_DIRS = {".git", ".venv", "python", "__pycache__", ".github", ".previous", ".previous.new", "tests", "tools"}
# Launcher scripts may be running right now, and the ready-to-run download has its own: updates never touch them.
LEAVE_ALONE_EXT = {".bat", ".command"}
_lock = threading.Lock()  # one update (or undo) at a time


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


def latest_tested(api_base=None):
    """The newest change on the main branch that passed the automatic tests (.github/workflows/tests.yml), as (commit, version).
    A change that fails them is never offered. Raises if GitHub can't say."""
    api = api_base or f"https://api.github.com/repos/{config.REPO}"
    try:
        with _urlopen(f"{api}/actions/workflows/tests.yml/runs?branch={config.BRANCH}&event=push&status=success&per_page=1") as r:
            sha = str(json.load(r)["workflow_runs"][0]["head_sha"])
        if not re.fullmatch(r"[0-9a-f]{40}", sha):
            raise ValueError("not a commit number")
        with _urlopen(f"https://raw.githubusercontent.com/{config.REPO}/{sha}/VERSION") as r:
            return sha, r.read().decode().strip()
    except urllib.error.HTTPError as e:
        if e.code in (403, 429):  # GitHub limits how often one internet address may ask
            raise ConnectionError("GitHub is busy right now. Try again in an hour.") from e
        raise


def remote_version(api_base=None):
    return latest_tested(api_base)[1]


def update_available(api_base=None):
    """Returns the newer version string, or None. Never raises (no internet is fine)."""
    try:
        remote = remote_version(api_base)
    except Exception:
        return None
    return remote if vtuple(remote) > vtuple(config.app_version()) else None


def _file_hash(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest() if Path(p).exists() else ""


def apply_update(zip_url=None, app_dir=None, progress=lambda m: None):
    """Download + copy files. Returns list of changed files. Raises on failure, with the old files put back first."""
    if not _lock.acquire(blocking=False):
        raise RuntimeError("An update is already running.")
    try:
        return _apply_update(zip_url, app_dir, progress)
    finally:
        _lock.release()


def _download(url, progress):
    from . import downloads
    progress("Downloading the latest version...")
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
        return b"".join(chunks)


def _apply_update(zip_url, app_dir, progress):
    from . import downloads
    app_dir = Path(app_dir) if app_dir else config.APP_DIR
    url = zip_url or f"https://github.com/{config.REPO}/archive/{latest_tested()[0]}.zip"
    data = _download(url, progress)
    # Check the download is whole and is this app BEFORE touching anything.
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
        damaged = zf.testzip()
    except zipfile.BadZipFile:
        damaged = "?"
    if damaged:
        raise RuntimeError("The download was damaged. Nothing was changed. Try again.")
    names = [n for n in zf.namelist() if not n.endswith("/")]
    if not names:
        raise RuntimeError("The download was empty.")
    tops = {n.split("/")[0] for n in names}
    if len(tops) != 1:
        raise RuntimeError("The download doesn't look like the app (unexpected layout). Nothing was changed.")
    top = tops.pop()
    prev = app_dir / ".previous"  # a copy of what this update replaces, so it can be undone
    stage = app_dir / ".previous.new"  # built first; it only becomes `.previous` once the update has worked
    with tempfile.TemporaryDirectory() as tmp:
        zf.extractall(tmp)
        src_root = Path(tmp) / top
        if not (src_root / "app.py").exists():
            raise RuntimeError("The download doesn't look like the app (app.py missing).")
        try:
            new_v = (src_root / "VERSION").read_text(encoding="utf-8").strip()
        except OSError:
            new_v = ""
        if not re.fullmatch(r"\d+(\.\d+){1,3}", new_v):
            raise RuntimeError("The download has no version number, so it wasn't installed.")
        if vtuple(new_v) < vtuple(config.app_version()):
            raise RuntimeError(f"The download (version {new_v}) is older than the one you have ({config.app_version()}), so it wasn't installed.")
        progress("Installing...")
        plan = []
        for src in sorted(src_root.rglob("*")):
            if src.is_dir():
                continue
            rel = src.relative_to(src_root)
            if any(part in SKIP_DIRS for part in rel.parts) or rel.suffix.lower() in LEAVE_ALONE_EXT:
                continue
            dst = app_dir / rel
            if dst.exists() and dst.read_bytes() == src.read_bytes():
                continue
            plan.append((src, dst, rel))
        if not plan:
            return []
        plan.sort(key=lambda p: p[2].as_posix() == "VERSION")  # the version number goes last: a half-done update still says it is out of date
        new_req = src_root / "requirements.txt"
        if new_req.exists() and _file_hash(new_req) != _file_hash(app_dir / "requirements.txt"):
            # new parts first: if that fails, the app is still the old, working one
            progress("Installing new parts (this can take a few minutes)...")
            with downloads.track("new app parts", failed_text="Couldn't download the new parts. Check your internet and try again."):
                res = subprocess.run([sys.executable, "-m", "pip", "install", "-r", str(new_req)], capture_output=True, text=True)
                if res.returncode != 0:
                    raise RuntimeError("Couldn't install the new parts the update needs, so nothing was changed:\n" + res.stderr[-600:])
        manifest = {"version": config.app_version(), "replaced": [rel.as_posix() for _, dst, rel in plan if dst.exists()],
                    "created": [rel.as_posix() for _, dst, rel in plan if not dst.exists()]}
        try:  # the safety copy of everything that is about to be replaced, made before the first file is touched
            shutil.rmtree(stage, ignore_errors=True)
            (stage / "files").mkdir(parents=True)
            for _, dst, rel in plan:
                if dst.exists():
                    (stage / "files" / rel).parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(dst, stage / "files" / rel)
            (stage / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        except Exception as e:
            shutil.rmtree(stage, ignore_errors=True)
            raise RuntimeError(f"Couldn't make a safety copy of the old version first ({e}), so nothing was changed.") from e
        changed = []
        try:
            for src, dst, rel in plan:
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)
                changed.append(str(rel))
        except Exception as e:  # a full disk, a file another program has locked: go back to exactly how it was
            try:
                recover.restore(app_dir, stage, manifest)
            except Exception:
                raise RuntimeError(f"The update stopped half way ({e}) and the old files couldn't all be put back. "
                                   "Download the app again from its GitHub page (the steps are in the README). Your notes are safe.") from e
            shutil.rmtree(stage, ignore_errors=True)
            raise RuntimeError(f"The update stopped half way ({e}). Your old version was put back, nothing was lost.") from e
    shutil.rmtree(prev, ignore_errors=True)  # only now that the new files are all in place
    (stage / "unconfirmed").touch()  # app.py removes this once the new version has started; until then it can undo it
    os.replace(stage, prev)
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
    if not _lock.acquire(blocking=False):
        raise RuntimeError("An update is running. Try again in a minute.")
    try:
        try:
            m = json.loads((prev / "manifest.json").read_text(encoding="utf-8"))
            m["replaced"], m["created"], m["version"]
        except (OSError, ValueError, KeyError):
            raise RuntimeError("There's no earlier version saved to go back to.")
        recover.restore(app_dir, prev, m)
        shutil.rmtree(prev, ignore_errors=True)
        return m["version"]
    finally:
        _lock.release()
