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


# ---- figures in notes and flashcards that were never said: a small AI model can invent them

_UNITS = {w: i for i, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
                                     "fifteen sixteen seventeen eighteen nineteen".split())}
_UNITS.update({w: i + 1 for i, w in enumerate("first second third fourth fifth sixth seventh eighth ninth tenth eleventh twelfth "
                                              "thirteenth fourteenth fifteenth sixteenth seventeenth eighteenth nineteenth".split())})
_TENS = {w: 10 * i for i, w in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split(), 2)}
_TENS.update({w.replace("y", "ieth"): v for w, v in _TENS.items()})
_SCALE = {"hundred": 100, "thousand": 10**3, "million": 10**6, "billion": 10**9}
_SUFFIX = {"k": 10**3, "m": 10**6, "bn": 10**9, "thousand": 10**3, "million": 10**6, "billion": 10**9}
_FIGURE = re.compile(r"(\d+(?:,\d{3})*(?:\.\d+)?)(?:(k|m|bn)\b|\s*(thousand|million|billion)\b)?(\s*%)?", re.I)


def _value(x):
    return round(float(x), 4)


def _figures(text):
    """[(as written, value)] for every number written in digits, so 12,000 = 12000 and 1.2m = 1.2 million = 1200000."""
    out = []
    for m in _FIGURE.finditer(text):
        n = float(m.group(1).replace(",", ""))
        n *= _SUFFIX.get((m.group(2) or m.group(3) or "").lower(), 1)
        out.append((m.group(0).strip(), _value(n)))
    return out


def _spoken(text):
    """Values of numbers said in words ("fifty thousand five hundred and forty eight", "six point five", "twenty twenty six")."""
    found = []
    for clause in re.split(r"(?<!\d)[.,;:!?]|[.,;:!?](?!\d)", text.lower().replace("-", " ")):  # a comma ends a number, 12,000 doesn't
        found += _numbers_in(re.findall(r"[a-z]+|\d+(?:,\d{3})*(?:\.\d+)?", clause))
    return {_value(v) for v in found}


def _numbers_in(words):
    found, run, total, cur, last = [], [], 0, None, ""

    def done():
        nonlocal total, cur, last
        if cur is not None:
            run.append(total + cur)
            found.append(total + cur)
        total, cur, last = 0, None, ""

    for i, w in enumerate(words):
        nxt = words[i + 1] if i + 1 < len(words) else ""
        if w[0].isdigit():
            done()
            cur, last = float(w.replace(",", "")), "digits"
        elif w in _UNITS or w in _TENS:
            v = _UNITS.get(w, _TENS.get(w))
            if cur is not None and not (last in ("hundred", "scale", "and") or (last == "tens" and v < 10)):
                done()
            cur, last = (cur or 0) + v, "tens" if w in _TENS else "unit"
        elif w in _SCALE and (cur is not None or words[i - 1:i] in (["a"], ["an"])):
            cur = 1 if cur is None else cur
            if w == "hundred":
                cur, last = cur * 100, "hundred"
            else:
                total, cur, last = total + cur * _SCALE[w], 0, "scale"
        elif w == "_":  # a digit already taken in after "point"
            continue
        elif w == "and" and cur is not None and last in ("hundred", "scale"):
            last = "and"
        elif w == "point" and cur is not None and nxt in _UNITS and _UNITS[nxt] < 10:
            digits = ""
            for d in words[i + 1:]:
                if d not in _UNITS or _UNITS[d] > 9:
                    break
                digits += str(_UNITS[d])
            cur, last = cur + float("0." + digits), "point"
            words[i + 1:i + 1 + len(digits)] = ["_"] * len(digits)
        else:
            done()
    done()
    # years are said in two halves: "twenty twenty six", "nineteen eighty four"
    return found + [a * 100 + b for a, b in zip(run, run[1:]) if 10 <= a <= 99 and 0 <= b <= 99]


def unheard_figures(text, heard):
    """Figures in `text` (notes or flashcards) that appear nowhere in `heard` (transcript, typed points, slides), as written."""
    text = re.sub(r"(?m)^\s*(?:[-*]\s+)?\d{1,2}[.)]\s|\[(?:\d+:)?\d{1,2}:\d{2}\]|\b(?:slide|part|page)s?\s+\d+|\(\d+\s*-\s*\d+ sentences\)",
                  " ", text, flags=re.I)
    said = {v for _, v in _figures(heard)} | _spoken(heard)
    out = []
    for written, v in _figures(text):
        # small whole numbers ("three things", "Stage 2") are counting, not facts worth a warning
        if v not in said and (v > 10 or "." in written or "%" in written) and written not in out:
            out.append(written)
    return out[:8]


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
