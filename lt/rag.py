"""Tiny offline search over transcripts, used to answer questions ('ask your lecture')."""
import math
import re

from .store import fmt_time

STOP = set("the a an and or of to in on is are was were be been it this that for with as at by from "
           "what which who whom how why when where do does did can could should would i you we they he she".split())


def tokens(text):
    return [t for t in re.findall(r"[a-z0-9]+", text.lower()) if t not in STOP]


def chunks_for(session, words=130):
    out, buf, n, t0, t1 = [], [], 0, 0.0, 0.0
    for seg in session.segments:
        if not buf:
            t0 = seg["t0"]
        buf.append(seg["text"])
        n += len(seg["text"].split())
        t1 = seg["t1"]
        if n >= words:
            out.append({"session": session, "t0": t0, "t1": t1, "text": " ".join(buf)})
            buf, n = [], 0
    if buf:
        out.append({"session": session, "t0": t0, "t1": t1, "text": " ".join(buf)})
    return out


def rank(question, chunks, k=6):
    q = tokens(question)
    if not q or not chunks:
        return []
    docs = [tokens(c["text"]) for c in chunks]
    avg = sum(len(d) for d in docs) / len(docs) or 1
    df = {}
    for d in docs:
        for t in set(d):
            df[t] = df.get(t, 0) + 1
    N = len(docs)
    scored = []
    for c, d in zip(chunks, docs):
        score = 0.0
        for t in set(q):
            f = d.count(t)
            if not f:
                continue
            idf = math.log(1 + (N - df[t] + 0.5) / (df[t] + 0.5))
            score += idf * f * 2.5 / (f + 1.5 * (0.25 + 0.75 * len(d) / avg))
        if score > 0:
            scored.append((score, c))
    scored.sort(key=lambda x: -x[0])
    return [c for _, c in scored[:k]]


def cite(chunk):
    if chunk.get("label"):  # course material: "slides.pptx, slide 4"
        return f"Course material: {chunk['label']}"
    s = chunk["session"]
    return f"{s.label} @ {fmt_time(chunk['t0'])}" if s.timed else s.label
