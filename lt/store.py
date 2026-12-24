"""Saved sessions: one folder per recording with meta, transcript segments, audio and notes."""
import bisect
import json
import re
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

from . import config


def fmt_time(sec):
    sec = int(max(0, sec))
    h, r = divmod(sec, 3600)
    m, s = divmod(r, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


_POINT = re.compile(r"^[ \t]*\[((?:\d+:)?\d{1,2}:\d{2})\][ \t]*")


def _stamp_seconds(stamp):
    secs = 0
    for part in stamp.split(":"):
        secs = secs * 60 + int(part)
    return secs


def parse_points(text):
    """The points a student typed while recording. Each line starts with the time it was typed, like [12:03]. Returns [{'t': seconds, 'text': ...}]."""
    out = []
    for line in (text or "").splitlines():
        m = _POINT.match(line)
        if m and line[m.end():].strip():
            out.append({"t": _stamp_seconds(m.group(1)), "text": line[m.end():].strip()})
    return out


def strip_points(text):
    """The same notes without the [12:03] stamps, for the AI."""
    return "\n".join(_POINT.sub("", line) for line in (text or "").splitlines())


_atomic_write = config.atomic_write  # one crash-safe writer for the whole app


def _segments_from_transcript(path):
    """Best effort: '[12:03] words' lines back into segments (a line's end is where the next one starts)."""
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError:
        return []
    rows = []
    for m in re.finditer(r"^\[((?:\d+:)?\d{1,2}:\d{2})\] (.*(?:\n(?!\n|\[).*)*)", text, re.M):
        rows.append((_stamp_seconds(m.group(1)), m.group(2).strip()))
    return [{"t0": float(t), "t1": float(min(rows[i + 1][0], t + 30) if i + 1 < len(rows) else t + 5), "text": words, "source": "", "speaker": ""}
            for i, (t, words) in enumerate(rows) if words]


def single_instance(path):
    """Hold a lock for as long as this program runs. Returns the open file to keep, or None when another copy of the app holds it.
    Two copies at once would each 'recover' the other's live recording, so the second one must stand aside."""
    f = open(path, "a+")
    try:
        if sys.platform.startswith("win"):
            import msvcrt
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as e:
        if isinstance(e, BlockingIOError) or e.errno in (13, 36):  # "someone else has it" (EACCES / EDEADLK on Windows)
            f.close()
            return None
        # a drive that can't lock (some cloud folders): carry on as before rather than refuse to start
    return f


class Session:
    SAVE_EVERY = 2.0  # seconds: live recording saves at most this often

    def __init__(self, folder):
        self.folder = Path(folder)
        self.meta = {}
        self.segments = []
        self._lock = threading.RLock()
        self._dirty = False
        self._timer = None

    # ---- create / load
    @classmethod
    def create(cls, module="", title="", source="recording", language=None, root=None):
        root = Path(root) if root else config.DATA_DIR
        now = datetime.now()
        slug = re.sub(r"[^A-Za-z0-9]+", "-", module).strip("-")[:60]  # a folder name has a length limit
        name = now.strftime("%Y-%m-%d_%H-%M") + (f"_{slug}" if slug else "")
        folder, n = root / name, 2
        while True:  # two notes started in the same minute must not fight over one folder
            try:
                folder.mkdir(parents=True)
                break
            except FileExistsError:
                folder = root / f"{name}_{n}"
                n += 1
        s = cls(folder)
        s.meta = {
            "title": title or "", "module": module or "", "source": source,
            "created": now.isoformat(timespec="seconds"), "duration": 0.0,
            "language": language, "multi_source": False,
        }
        s.save()
        return s

    @classmethod
    def load(cls, folder):
        s = cls(folder)
        s.meta = json.loads((s.folder / "meta.json").read_text(encoding="utf-8"))
        seg = s.folder / "segments.json"
        if seg.exists():
            try:
                s.segments = json.loads(seg.read_text(encoding="utf-8"))
            except ValueError:  # cut short by a power cut in an older version: keep it aside, rebuild from the transcript text
                seg.replace(s.folder / "segments.damaged.json")
                s.segments = _segments_from_transcript((s.folder / "transcript.txt"))
                _atomic_write(seg, json.dumps(s.segments, ensure_ascii=False))
        return s

    # ---- saving
    def save(self):
        """Write everything now."""
        with self._lock:
            if self._timer:
                self._timer.cancel()
                self._timer = None
            self._dirty = False
            self.meta["words"] = sum(len(g["text"].split()) for g in self.segments)
            self.meta["preview"] = " ".join(g["text"] for g in self.segments[:6])[:160]
            _atomic_write(self.folder / "meta.json", json.dumps(self.meta, indent=2))
            _atomic_write(self.folder / "segments.json", json.dumps(self.segments, ensure_ascii=False))
            _atomic_write(self.folder / "transcript.txt", self.plain_text(with_time=True))

    def save_soon(self):
        """Save in a moment. Many quick changes become one write, so recording stays light."""
        with self._lock:
            self._dirty = True
            if self._timer is None:
                self._timer = threading.Timer(self.SAVE_EVERY, self._flush_timer)
                self._timer.daemon = True
                self._timer.start()

    def _flush_timer(self):
        with self._lock:
            self._timer = None
            if self._dirty:
                self.save()

    def add_segment(self, t0, t1, text, source="", **extra):
        with self._lock:
            seg = {"t0": round(float(t0), 2), "t1": round(float(t1), 2), "text": text, "source": source, "speaker": (self.meta.get("source_names") or {}).get(source, "")}
            seg.update(extra)  # e.g. orig and lang for a line that was translated as it was heard
            keys = [s["t0"] for s in self.segments]
            idx = bisect.bisect_right(keys, seg["t0"])
            self.segments.insert(idx, seg)
            self.meta["duration"] = max(self.meta.get("duration", 0.0), seg["t1"])
        self.save_soon()
        return idx

    # ---- derived
    @property
    def audio_path(self):
        return self.folder / "audio.wav"

    @property
    def has_audio(self):
        return self.audio_path.exists()

    @property
    def label(self):
        created = self.meta.get("created", "")[:16].replace("T", " ")
        mod = self.meta.get("module") or ""
        title = self.meta.get("title") or ""
        return " | ".join(p for p in (created, mod, title) if p)

    @property
    def timed(self):
        return not self.meta.get("timeless")

    def who(self, seg):
        return seg.get("speaker") or (seg.get("source") if self.meta.get("multi_source") else "") or ""

    def plain_text(self, with_time=False, with_speaker=True):
        lines = []
        for seg in self.segments:
            who = self.who(seg) if with_speaker else ""
            head = (f"[{fmt_time(seg['t0'])}] " if with_time and self.timed else "") + (f"{who}: " if who else "")
            lines.append(head + seg["text"])
        return "\n\n".join(lines) if with_time else "\n".join(lines)

    def add_text_import(self, paragraphs):
        """Fill a session from plain text (no audio, so no real timestamps)."""
        self.meta["timeless"] = True
        with self._lock:
            self.segments = [{"t0": 0.0, "t1": 0.0, "text": p, "source": "Text", "speaker": ""} for p in paragraphs]
        self.save()

    def read_text(self, name):
        p = self.folder / name
        return p.read_text(encoding="utf-8") if p.exists() else ""

    HISTORY_KEEP = 20

    def save_notes(self, text, force=False):
        """Write notes.md, first keeping the old version so a rewrite can be undone."""
        old = self.read_text("notes.md")
        hist = self.folder / "notes_history"
        if old.strip() and old != text:
            hist.mkdir(exist_ok=True)
            snaps = sorted(hist.glob("*.md"))
            # typing edits snapshot at most every 5 minutes; a rewrite or restore (force) always does
            if force or not snaps or time.time() - snaps[-1].stat().st_mtime > 300:
                from datetime import timedelta
                when = datetime.now()
                while (hist / (when.strftime("%Y%m%d-%H%M%S") + ".md")).exists():
                    when += timedelta(seconds=1)  # two quick saves in the same second
                (hist / (when.strftime("%Y%m%d-%H%M%S") + ".md")).write_text(old, encoding="utf-8")
                for extra in sorted(hist.glob("*.md"))[:-self.HISTORY_KEEP]:
                    extra.unlink()
        self.write_text("notes.md", text)

    def versions(self):
        hist = self.folder / "notes_history"
        out = []
        for f in sorted(hist.glob("*.md"), reverse=True) if hist.exists() else []:
            t = f.read_text(encoding="utf-8")
            out.append({"id": f.stem, "when": datetime.strptime(f.stem, "%Y%m%d-%H%M%S").isoformat(),
                        "preview": " ".join(t.split())[:140]})
        return out

    def restore_version(self, vid):
        f = self.folder / "notes_history" / f"{vid}.md"
        if not re.fullmatch(r"\d{8}-\d{6}", vid) or not f.exists():
            raise ValueError("That version no longer exists.")
        self.save_notes(f.read_text(encoding="utf-8"), force=True)

    def write_text(self, name, text):
        _atomic_write(self.folder / name, text)


def list_sessions(root=None):
    root = Path(root) if root else config.DATA_DIR
    out = []
    if not root.exists():
        return out
    for d in root.iterdir():
        if d.is_dir() and (d / "meta.json").exists():
            try:
                out.append(Session.load(d))
            except (OSError, ValueError):
                continue
    out.sort(key=lambda s: s.meta.get("created", ""), reverse=True)
    return out


def list_metas(root=None):
    """Light listing for the library: reads only each meta.json, never the transcripts."""
    root = Path(root) if root else config.DATA_DIR
    out = []
    if not root.exists():
        return out
    for d in root.iterdir():
        mj = d / "meta.json"
        if d.is_dir() and mj.exists():
            try:
                m = json.loads(mj.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            m["id"] = d.name
            m["has_notes"] = (d / "notes.md").exists()
            out.append(m)
    out.sort(key=lambda m: m.get("created", ""), reverse=True)
    return out


def search(query, sessions, limit=300):
    """Find segments containing every word of the query. Returns [(session, index, snippet)]."""
    terms = [t for t in re.findall(r"\w+", query.lower()) if t]
    if not terms:
        return []
    hits = []
    for s in sessions:
        for i, seg in enumerate(s.segments):
            low = seg["text"].lower()
            if all(t in low for t in terms):
                hits.append((s, i, seg["text"]))
                if len(hits) >= limit:
                    return hits
    return hits


def recover_interrupted(root=None):
    """Finish recordings the app never got to close (crash, power cut). Returns their folder names."""
    from . import audio
    root = Path(root) if root else config.DATA_DIR
    fixed = []
    for d in root.iterdir() if root.exists() else []:
        mj = d / "meta.json"
        if not (d.is_dir() and mj.exists()):
            continue
        try:
            s = Session.load(d)
        except (OSError, ValueError):
            continue
        if not s.meta.get("recording"):
            continue
        parts = sorted(d.glob("audio_*.wav"))
        for p in parts:
            audio.repair_wav(p)
        if parts and not s.has_audio:
            audio.mix_wavs(parts, s.audio_path)
        if s.has_audio:
            s.meta["duration"] = max(s.meta.get("duration", 0), audio.wav_duration(s.audio_path))
        s.meta["recording"] = False
        s.meta["recovered"] = True
        s.save()
        fixed.append(d.name)
    return fixed
