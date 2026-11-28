"""A search index for transcripts (SQLite, built into Python). It is only a speed-up: the notes and transcripts in their
folders stay the real copy. If the index file is missing or damaged it is deleted and rebuilt, and nothing is lost."""
import json
import re
import sqlite3
import threading
from pathlib import Path

from . import config

_lock = threading.Lock()


def _path(root):
    return Path(root) / ".index.db"


def _open(root):
    db = sqlite3.connect(str(_path(root)), timeout=10, check_same_thread=False)
    try:
        db.execute("CREATE TABLE IF NOT EXISTS files (sid TEXT PRIMARY KEY, stamp TEXT)")
        db.execute("CREATE VIRTUAL TABLE IF NOT EXISTS lines USING fts5(text, sid UNINDEXED, idx UNINDEXED, tokenize='unicode61 remove_diacritics 2')")
    except Exception:
        db.close()  # Windows can't delete a file that is still open
        raise
    return db


def _stamp(f):
    st = f.stat()
    return f"{st.st_mtime_ns}:{st.st_size}"


def sync(root=None):
    """Bring the index up to date with the transcripts on disk. Only changed transcripts are read."""
    root = Path(root) if root else config.DATA_DIR
    db = _open(root)
    try:
        have = dict(db.execute("SELECT sid, stamp FROM files"))
        seen = set()
        for d in root.iterdir() if root.exists() else []:
            f = d / "segments.json"
            if not (d.is_dir() and not d.name.startswith(".") and f.exists()):
                continue
            seen.add(d.name)
            try:
                stamp = _stamp(f)
                if have.get(d.name) == stamp:
                    continue
                segs = json.loads(f.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            db.execute("DELETE FROM lines WHERE sid = ?", (d.name,))
            db.executemany("INSERT INTO lines (text, sid, idx) VALUES (?, ?, ?)", [(s.get("text", ""), d.name, i) for i, s in enumerate(segs)])
            db.execute("INSERT OR REPLACE INTO files VALUES (?, ?)", (d.name, stamp))
        for sid in set(have) - seen:
            db.execute("DELETE FROM lines WHERE sid = ?", (sid,))
            db.execute("DELETE FROM files WHERE sid = ?", (sid,))
        db.commit()
    finally:
        db.close()


def search(query, root=None, limit=2000):
    """[(session folder name, line number, text)] for lines containing every word of the query (words match by their start)."""
    root = Path(root) if root else config.DATA_DIR
    words = re.findall(r"\w+", query.lower())
    if not words:
        return []
    match = " AND ".join(f'"{w}"*' for w in words)
    with _lock:
        try:
            sync(root)
            db = _open(root)
            try:
                return [(s, int(i), t) for t, s, i in db.execute("SELECT text, sid, idx FROM lines WHERE lines MATCH ? LIMIT ?", (match, limit))]
            finally:
                db.close()
        except sqlite3.DatabaseError:
            _path(root).unlink(missing_ok=True)  # damaged or no full-text support: the caller falls back to the slow search
            return None
