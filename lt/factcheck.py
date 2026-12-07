"""Compare a transcript with the module's own slides: spot words that look like mis-hearings of slide terms.
No AI needed, so it works offline and instantly."""
import difflib
import json
import re

WORD = re.compile(r"[A-Za-z][A-Za-z'-]{4,}")


def slide_vocab(pages):
    """{lowercase word: where it first appears, e.g. 'slide 4'} for words of 6+ letters on the slides."""
    out = {}
    for p in pages:
        for w in re.findall(r"[A-Za-z][A-Za-z'-]{5,}", p.get("text", "")):
            out.setdefault(w.lower(), p.get("loc", ""))
    return out


def _norm(w):
    return w.replace("z", "s").replace("our", "or")  # UK and US spellings count as the same word


def _same_family(a, b):
    if _norm(a) == _norm(b):
        return True
    """Inflections and UK/US spellings (liability/liabilities, amortisation/amortization) aren't mistakes."""
    n = 0
    for x, y in zip(a, b):
        if x != y:
            break
        n += 1
    return n >= min(len(a), len(b)) - 2


def find(segments, pages, ignored=(), limit=30):
    vocab = slide_vocab(pages)
    if len(vocab) < 5:
        return []
    ignored = {w.lower() for w in ignored}
    known = {_norm(t) for t in vocab}
    by_first = {}
    for t in vocab:
        by_first.setdefault(t[0], []).append(t)
    seen = {}
    for i, seg in enumerate(segments):
        for w in WORD.findall(seg["text"]):
            lw = w.lower().strip("'-")
            if lw in vocab or _norm(lw) in known or lw in ignored or len(lw) < 5:
                continue
            e = seen.setdefault(lw, {"word": lw, "index": i, "count": 0, "context": seg["text"], "t0": seg.get("t0", 0)})
            e["count"] += 1
    out = []
    for lw, e in seen.items():
        best, score = None, 0.0
        for t in by_first.get(lw[0], []):
            if abs(len(t) - len(lw)) > 2 or _same_family(lw, t):
                continue
            r = difflib.SequenceMatcher(None, lw, t).ratio()
            if r > score:
                best, score = t, r
        if best and score >= 0.8:
            out.append({**e, "suggestion": best, "where": vocab[best], "score": round(score, 2)})
    out.sort(key=lambda x: (-x["score"], -x["count"]))
    return out[:limit]


def apply(segments, word, suggestion):
    """Replace the word everywhere (whole word, keeping a capital letter if it had one). Returns how many lines changed."""
    pat = re.compile(r"(?<![\w'-])" + re.escape(word) + r"(?![\w'-])", re.I)
    changed = 0

    def sub(m):
        s = m.group(0)
        return suggestion[:1].upper() + suggestion[1:] if s[:1].isupper() else suggestion
    for seg in segments:
        new = pat.sub(sub, seg["text"])
        if new != seg["text"]:
            seg["text"] = new
            changed += 1
    return changed


AUTO_SCORE = 0.88  # stricter than the manual check, so ordinary words don't get swapped for slide terms


def auto_apply(segments, pages, ignored=()):
    """Swap clear mis-hearings of slide terms without asking. Returns [(heard, slide term, lines changed)]."""
    done = []
    for e in find(segments, pages, ignored):
        if e["score"] >= AUTO_SCORE:
            n = apply(segments, e["word"], e["suggestion"])
            if n:
                done.append((e["word"], e["suggestion"], n))
    return done


def load_ignored(folder):
    f = folder / "factcheck_ignored.json"
    try:
        return json.loads(f.read_text(encoding="utf-8")) if f.exists() else []
    except ValueError:
        return []


def save_ignored(folder, words):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "factcheck_ignored.json").write_text(json.dumps(sorted(set(words))), encoding="utf-8")
