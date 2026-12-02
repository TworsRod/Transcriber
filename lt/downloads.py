"""One place that tells the window about every download, so each one shows the same pop-up
(what it is, about how big, how far along, then Ready or a plain error). Nothing is sent anywhere:
this only reports to the app's own window on this computer."""
import itertools
import os
import threading
import time
from contextlib import contextmanager
from pathlib import Path

_lock = threading.Lock()
_items = {}          # id -> the latest picture of each download the window should still be showing
_ids = itertools.count(1)
_sink = lambda *a, **k: None  # set to hub.publish by the app


def set_sink(fn):
    global _sink
    _sink = fn


def fmt_size(n):
    """12345678 -> '12 MB'."""
    n = float(n or 0)
    if n >= 2 ** 30:
        return f"{n / 2 ** 30:.1f} GB"
    return f"{max(1, round(n / 2 ** 20))} MB"


class Download:
    def __init__(self, label, size=""):
        self.id = f"d{next(_ids)}"
        self.d = {"id": self.id, "label": label, "size": size, "pct": None, "note": "", "state": "running", "error": ""}
        self._last = 0.0
        self._push()

    def _push(self):
        with _lock:
            _items[self.id] = dict(self.d)
        _sink("download", **self.d)

    def update(self, pct=None, note=None, size=None):
        if pct is not None:
            self.d["pct"] = max(0, min(99, int(pct)))
        if note is not None:
            self.d["note"] = note
        if size:
            self.d["size"] = size
        now = time.time()
        if now - self._last >= 0.25:  # a few updates a second is plenty
            self._last = now
            self._push()

    def done(self):
        self.d.update(state="done", pct=100, error="")
        self._push()

    def fail(self, message):
        self.d.update(state="failed", error=str(message) or "The download didn't finish.")
        self._push()


@contextmanager
def track(label, size="", failed_text=None):
    """Show the pop-up for the duration of a download. A failure is shown in plain words, then re-raised."""
    d = Download(label, size)
    try:
        yield d
    except BaseException as e:
        d.fail(failed_text or str(e) or e.__class__.__name__)
        raise
    d.done()


def active():
    """Downloads the window should show right now (running, or failed and not yet dismissed)."""
    with _lock:
        return [dict(v) for v in _items.values() if v["state"] in ("running", "failed")]


def dismiss(did):
    with _lock:
        _items.pop(did, None)


def folder_bytes(root):
    """Bytes in a folder tree, counting real files only (not the links the model cache uses)."""
    total = 0
    for dirpath, _, files in os.walk(root):
        for f in files:
            try:
                st = os.lstat(os.path.join(dirpath, f))
            except OSError:
                continue
            if not os.path.islink(os.path.join(dirpath, f)):
                total += st.st_size
    return total


@contextmanager
def watch_folders(label, size_text, expected_bytes, find_roots, failed_text=None):
    """For downloads that don't report progress themselves (the speech models): measure the folder that fills up.
    find_roots() returns the folders to add up; progress is bytes so far against the expected total."""
    stop = threading.Event()
    with track(label, size_text, failed_text) as d:
        def poll():
            while not stop.wait(1.0):
                try:
                    have = sum(folder_bytes(r) for r in find_roots() if Path(r).exists())
                except OSError:
                    continue
                d.update(pct=100 * have / expected_bytes if expected_bytes else None,
                         note=f"{fmt_size(have)} of about {size_text}" if have else "")
        t = threading.Thread(target=poll, daemon=True)
        t.start()
        try:
            yield d
        finally:
            stop.set()
