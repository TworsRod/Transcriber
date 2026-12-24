"""Flashcards and practice questions made from a note by the local AI, plus a CSV file Anki can import."""
import csv
import io
import json
import re

from . import llm

CARDS_PROMPT = """You are making revision flashcards for a university accountancy student from the notes below.

Rules:
- Use only what is in the notes. Never invent facts, numbers, standards or cases.
- One idea per card. The front is a short question or a term. The back is a short, direct answer: one or two sentences, or the formula.
- Make at most {n} cards. Skip anything vague.
- Output ONLY the cards, in exactly this form, with a blank line between cards and nothing else:
Q: the question
A: the answer

Notes:
{text}
"""

QUESTIONS_PROMPT = """You are writing exam-style practice questions for a university accountancy student from the notes below.

Rules:
- Use only the facts, rules and numbers in the notes. Never invent any.
- Write at most {n} questions. Mix short-answer questions with application questions (a small situation, then what to do or calculate).
- Each question gets a model answer that shows the key steps or working, in a few lines.
- Output ONLY the questions, in exactly this form, with a blank line between them and nothing else:
Q: the question
A: the model answer

Notes:
{text}
"""

KINDS = {"cards": (CARDS_PROMPT, 8, 40), "questions": (QUESTIONS_PROMPT, 3, 12)}  # prompt, per part of the notes, most to keep

_Q = re.compile(r"^\W*Q(?:uestion)?\s*\d*\s*[:.)]\s*(.*)$", re.I)
_A = re.compile(r"^\W*A(?:nswer)?\s*\d*\s*[:.)]\s*(.*)$", re.I)


def _clean(text):
    return re.sub(r"\s+", " ", text.replace("**", "").replace("__", "")).strip()


def parse(raw):
    """Turn the AI's 'Q: ... A: ...' reply into [{'q', 'a'}]. A answer may run over several lines. Half-finished cards are dropped."""
    cards, cur, field = [], {"q": [], "a": []}, None

    def close():
        q, a = _clean(" ".join(cur["q"])), _clean(" ".join(cur["a"]))
        if q and a and q.lower() != a.lower():
            cards.append({"q": q, "a": a})
        cur["q"], cur["a"] = [], []

    for line in raw.splitlines():
        mq, ma = _Q.match(line), _A.match(line)
        if mq:
            close()
            cur["q"].append(mq.group(1))
            field = "q"
        elif ma and field:
            cur["a"].append(ma.group(1))
            field = "a"
        elif line.strip() and field:
            cur[field].append(line.strip(" -•*"))
    close()
    return cards


def make(kind, text, model, progress=lambda m: None):
    prompt, per, cap = KINDS[kind]
    parts = llm.split_words(text, 1800)
    needed = -(-cap // per)  # how many parts it takes to reach the cap
    if len(parts) > needed:  # a long lecture with no notes: take parts from all of it, not just the first few
        parts = [parts[i * len(parts) // needed] for i in range(needed)]
    out, seen = [], set()
    for i, part in enumerate(parts, 1):
        progress(f"Making {'flashcards' if kind == 'cards' else 'practice questions'}... part {i} of {len(parts)}")
        for c in parse(llm.generate(model, prompt.format(n=per, text=part), max_tokens=1200)):
            if c["q"].lower() not in seen:
                seen.add(c["q"].lower())
                out.append(c)
        if len(out) >= cap:
            break
    return out[:cap]


def load(sess):
    try:
        d = json.loads(sess.read_text("study.json") or "{}")
    except ValueError:
        d = {}
    return {k: d.get(k) if isinstance(d.get(k), list) else [] for k in KINDS}


def save(sess, kind, cards):
    d = load(sess)
    d[kind] = cards
    sess.write_text("study.json", json.dumps(d, ensure_ascii=False))


def to_csv(d):
    """Front,Back rows for Anki (File > Import). Flashcards first, then practice questions."""
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    for c in d.get("cards", []) + d.get("questions", []):
        w.writerow([c["q"], c["a"]])
    return buf.getvalue()
