"""Everything that talks to the local Ollama AI model. Free, offline."""
import http.client
import json
import re
import urllib.error
import urllib.request

from . import config
from . import power
from .rag import cite

TEMPLATES = {
    "lecture": ("Lecture", ["Summary (2-4 sentences)", "Key points (bullets, grouped under short sub-headings by topic)",
                            "Definitions & terms", "Examples / worked figures",
                            "Likely exam points (only things the lecturer stressed or said would be tested)",
                            "Questions to follow up"]),
    "seminar": ("Seminar", ["Summary (2-4 sentences)", "Discussion points (who argued what)", "Arguments & evidence",
                            "Readings, cases and sources mentioned", "Takeaways", "Questions to follow up"]),
    "tutorial": ("Tutorial", ["Summary (2-4 sentences)", "Questions covered (with the working and answers given)",
                              "Methods & formulas used", "Common mistakes the tutor pointed out", "To practise"]),
    "worked": ("Worked example", ["Problem (what is asked, with the figures given)", "Method and formulas used",
                                  "Step-by-step working", "Answer", "Common mistakes"]),
    "case": ("Case study", ["Summary of the case (2-4 sentences)", "Facts", "Issue", "Rule (law or standard applied)",
                            "Application (how the rule applies to these facts)", "Conclusion", "Exam takeaways"]),
    "meeting": ("Meeting", ["Summary (2-4 sentences)", "Decisions made", "Action items (who, what, by when)",
                            "Open questions", "Next meeting"]),
}

def templates():
    """Every note style: the built-in ones, with whatever the student has changed or added in Settings."""
    from . import prompts
    return prompts.templates(TEMPLATES)


def template_name(tid):
    return (templates().get(tid) or ("Lecture",))[0]


NOTES_PROMPT = """You are helping a university accountancy student turn a raw {kind} transcript into clean notes.

Rules:
- Use only what is in the transcript. Do not invent facts, numbers, topics or standards, and never add anything the speakers did not say.
- If the transcript has little of substance (greetings, small talk, a few words), write one short line saying so instead of notes.
- Fix obvious speech-recognition mistakes only when the intended word is clear.
- Output Markdown with these sections (skip a section if there is nothing for it):
{sections}
- Write the way a sharp student writes their own notes: short, plain, direct. Keep the lecturer's own terms.
- Prefer concrete statements ("Lessee records a right-of-use asset at the start") over vague ones ("this is important").
- Avoid filler openers and stock phrases ("delve into", "it is important to note", "in conclusion", "plays a crucial role", "key takeaways"). No closing summary line.
- Bullets are fragments, not full formal sentences. Use bold only for defined terms and numbers that matter.
- Be concise.

{terms}{slides}{mine}Transcript:
{text}
"""

ROLLING_PROMPT = """You are taking live notes in a lecture/meeting for a university student. Below is the latest few minutes of transcript.
Write short Markdown bullet-point notes for just this part: key points, definitions, figures, and any tasks or deadlines.
Use only what was said, never add topics that were not mentioned. If there is nothing of substance, write "Nothing of substance yet." Plain, short fragments like a student's own notes. No introduction or summary. At most 8 bullets.

Transcript:
{text}
"""

SUMMARY_PROMPT = """Below are notes from consecutive parts of one long {kind}. Write a short overall summary (5-8 bullets) of the whole {kind}, using only these notes.
Plain, direct wording, no stock phrases. Output only the bullets.

{text}
"""

TRANSLATE_PROMPT = """Translate the following text into {language}. Keep the Markdown formatting (headings, bullets, bold) exactly as it is.
Keep names, numbers and accounting standard names (like IFRS 16) unchanged. Output only the translation, nothing else.

Text:
{text}
"""

ASK_PROMPT = """Answer the student's question using ONLY the excerpts below, which come from lecture transcripts and the course's own slides/documents. Each excerpt is labelled with where it came from.
If the answer is not in the excerpts, say you could not find it in the transcripts. Be concise, and mention which excerpt(s) you used, e.g. [2].

Excerpts:
{context}

Question: {question}
"""

LANGUAGES = ["Chinese (Simplified)", "Chinese (Traditional)", "Malay", "Tamil", "Japanese",
             "Korean", "French", "German", "Spanish", "Indonesian", "Vietnamese", "Thai", "Hindi"]


class OllamaError(Exception):
    pass


def models():
    try:
        with urllib.request.urlopen(f"{config.OLLAMA_URL}/api/tags", timeout=3) as r:
            return [m["name"] for m in json.load(r).get("models", [])]
    except Exception as e:
        raise OllamaError("Ollama isn't running. Open the Ollama app, then try again.") from e


def check_model(model):
    have = models()
    if not any(h == model or h.split(":")[0] == model for h in have):
        raise OllamaError(f"The AI model '{model}' isn't downloaded yet. In Terminal/Command Prompt run:  ollama pull {model}")


_send_think = True  # shortcut: very old Ollama builds refuse the "think" switch; one refusal turns it off for good


def _http_reason(e):
    """What Ollama itself said about a refused request (e.g. 'model requires more system memory'), in its own words."""
    try:
        reason = json.loads(e.read().decode("utf-8", "replace")).get("error")
    except Exception:
        reason = None
    return str(reason or f"Ollama answered with error {e.code}.")


def generate(model, prompt, timeout=1800, on_token=None, max_tokens=None, should_cancel=None):
    """Ask the local AI. Streams, so words can show up as they're written.
    Anything that isn't a finished answer (Ollama stopped, ran out of memory, the connection dropped) raises OllamaError,
    so half an answer is never saved as if it were the real one."""
    global _send_think
    opts = {"temperature": 0.1, "num_ctx": 8192}
    if max_tokens:
        opts["num_predict"] = max_tokens
    for _ in range(2):
        # keep_alive: the model stays loaded between requests, so the next one starts at once
        # think off: a "thinking" model would otherwise spend the whole budget thinking and answer with nothing
        payload = {"model": model, "prompt": prompt, "stream": True,
                   "keep_alive": "2m" if power.low_memory() else "30m", "options": opts}
        if _send_think:
            payload["think"] = False
        req = urllib.request.Request(f"{config.OLLAMA_URL}/api/generate", json.dumps(payload).encode(), {"Content-Type": "application/json"})
        out, finished, cancelled = [], False, False
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                for line in r:
                    if should_cancel and should_cancel():
                        cancelled = True
                        break
                    if not line.strip():
                        continue
                    j = json.loads(line)
                    if j.get("error"):
                        raise OllamaError(str(j["error"]))
                    piece = j.get("response", "")
                    if piece:
                        out.append(piece)
                        if on_token:
                            on_token(piece)
                    if j.get("done"):
                        finished = True
        except urllib.error.HTTPError as e:
            reason = _http_reason(e)
            if _send_think and e.code == 400 and "think" in reason.lower():
                _send_think = False
                continue
            raise OllamaError(reason) from e
        except urllib.error.URLError as e:
            raise OllamaError("Ollama isn't running. Open the Ollama app, then try again.") from e
        except (OSError, http.client.HTTPException, ValueError) as e:
            raise OllamaError("Ollama stopped answering. Open the Ollama app and try again.") from e
        if not finished and not cancelled:
            raise OllamaError("Ollama stopped before it finished. Try again.")
        text = "".join(out).strip()
        if not text and not cancelled:
            raise OllamaError("The AI came back with nothing. Try again.")
        return text


def split_words(text, size=2500):
    words = text.split()
    return [" ".join(words[i:i + size]) for i in range(0, len(words), size)] or [""]


def split_lines(text, max_words=900):
    """Split on line breaks so Markdown isn't cut mid-line."""
    parts, cur, n = [], [], 0
    for line in text.splitlines():
        w = len(line.split())
        if cur and n + w > max_words:
            parts.append("\n".join(cur))
            cur, n = [], 0
        cur.append(line)
        n += w
    if cur:
        parts.append("\n".join(cur))
    return parts or [""]


def terms_block(terms):
    if not terms:
        return ""
    return ("Course terms from the lecturer's own materials (use these spellings when the transcript has a close mis-heard word; "
            "do not add them if they were not discussed): " + ", ".join(terms[:80]) + "\n\n")


def slide_outline(pages, limit=60):
    """The lecturer's slide titles in order, from the module's uploaded PowerPoint/PDF files. '' if there are none worth using."""
    rows = []
    for p in pages:
        m = re.fullmatch(r"(slide|page) (\d+)", p.get("loc", ""))
        if not m or not str(p.get("file", "")).lower().endswith((".pptx", ".pdf")):
            continue
        line = next((x.strip() for x in p.get("text", "").splitlines() if len(x.strip()) > 2), "")
        if line:
            rows.append(f"{m.group(2)}. {' '.join(line.split()[:12])}")
    if len(rows) < 3:
        return ""
    return ("The lecturer's slides, in order:\n" + "\n".join(rows[:limit]) + "\n"
            "Order the notes to follow this slide order, with a short heading per slide that was actually discussed and (slide N) after it. "
            "Skip slides that were not covered. Anything said that fits no slide goes last under 'Other points'. "
            "Do not add slide content the lecturer didn't say.\n\n")


def mine_block(mine):
    if not (mine or "").strip():
        return ""
    return ("The student also typed these notes during the session. Keep every point and their wording, "
            "and place each under the right section:\n" + mine.strip() + "\n\n")


def flagged_block(lines):
    if not lines:
        return ""
    return ("Moments the student flagged as important while listening. Make sure each is covered, "
            "and mark it with a star (\u2b50):\n" + "\n".join(f"- {t}" for t in lines) + "\n\n")


def make_notes(transcript, model, progress=lambda m: None, terms=None, on_token=None, template="lecture", mine="", slides="", flagged=()):
    styles = templates()
    kind, secs = styles.get(template) or styles["lecture"]
    sections = "\n".join(f"  ## {x}" for x in secs)
    parts = split_words(transcript)
    several = len(parts) > 1
    out = []
    for i, part in enumerate(parts, 1):
        progress(f"Writing notes... part {i} of {len(parts)}")
        head = "" if len(parts) == 1 else f"# Part {i}\n\n"
        if on_token and head:
            on_token(("\n\n" if i > 1 else "") + head)
        # typed points can't be matched to one part, so with several parts they go in once, as typed, at the end (not repeated in every part)
        extra = ("" if several else mine_block(mine)) + flagged_block([t for t in flagged if " ".join(t.split()) in part])
        notes = generate(model, NOTES_PROMPT.format(text=part, terms=terms_block(terms), kind=kind.lower(), sections=sections, mine=extra, slides=slides), on_token=on_token)
        out.append(head + notes)
    body = "\n\n".join(out)
    if several:  # long session: add an overview on top of the part-by-part notes
        progress("Writing the overall summary...")
        words = " ".join(body.split()[:6000])
        overview = generate(model, SUMMARY_PROMPT.format(kind=kind.lower(), text=words))
        body = f"# Overall summary\n\n{overview}\n\n" + body
        if mine.strip():
            body += "\n\n## Your own notes\n\n" + mine.strip()
    return body


RECIPE_PROMPT = """Follow the instruction below using ONLY the material that comes after it. Do not invent facts, numbers, standards or examples that are not in the material.
Write short, plain Markdown the way a sharp student writes their own notes. No filler openers, no closing summary.

Instruction: {instruction}

Material{label}:
{text}
"""

COMBINE_PROMPT = """Below are several partial results from following this instruction on different parts of a student's notes:

Instruction: {instruction}

Merge them into ONE result that follows the instruction. Remove repeats and keep the structure the instruction asks for. Use only what is below. Output only the merged result.

{text}
"""


def run_recipe(instruction, docs, model, progress=lambda m: None):
    """Follow a saved prompt over one or many notes. docs = [(label, text)]. Long material is done in parts, then merged."""
    parts = [(label, chunk) for label, text in docs for chunk in split_words(text, 2500) if chunk.strip()]
    outs = []
    for i, (label, chunk) in enumerate(parts, 1):
        progress(f"Running your prompt... part {i} of {len(parts)}")
        outs.append(generate(model, RECIPE_PROMPT.format(instruction=instruction, text=chunk,
                                                         label=f" ({label})" if len(docs) > 1 else "")))
    while len(outs) > 1:
        progress("Putting the results together...")
        groups = [outs[i:i + 4] for i in range(0, len(outs), 4)]
        outs = [g[0] if len(g) == 1 else generate(model, COMBINE_PROMPT.format(instruction=instruction, text="\n\n---\n\n".join(g)))
                for g in groups]
    return outs[0] if outs else ""


def rolling_notes(text, model):
    return generate(model, ROLLING_PROMPT.format(text=text), max_tokens=400)


def translate(text, language, model, progress=lambda m: None, on_token=None):
    parts = split_lines(text)
    out = []
    for i, part in enumerate(parts, 1):
        progress(f"Translating... part {i} of {len(parts)}")
        if on_token and i > 1:
            on_token("\n")
        out.append(generate(model, TRANSLATE_PROMPT.format(language=language, text=part), on_token=on_token)
                   if part.strip() else part)
    return "\n".join(out)


def ask(question, chunks, model):
    if not chunks:
        return "I couldn't find anything related in the transcripts.", []
    context = "\n\n".join(f"[{i}] ({cite(c)})\n{c['text']}" for i, c in enumerate(chunks, 1))
    answer = generate(model, ASK_PROMPT.format(context=context, question=question), timeout=600)
    return answer, [f"[{i}] {cite(c)}" for i, c in enumerate(chunks, 1)]


TERMS_PROMPT = """Below is text from a lecturer's slides/notes. List the key technical terms, accounting/standard names (like IFRS 16), acronyms,
people and company names that a speech-to-text system might misspell. Output ONLY a comma-separated list of at most 60 items, no numbering, no explanations.

Text:
{text}
"""


def suggest_terms(text, model, max_words=2500):
    words = text.split()[:max_words]
    raw = generate(model, TERMS_PROMPT.format(text=" ".join(words)), timeout=600)
    items = [t.strip(" -•*\t\"'.") for t in raw.replace("\n", ",").split(",")]
    return [t for t in items if 1 < len(t) <= 40][:60]


RECAP_PROMPT = """The student zoned out for a moment in a {kind}. In at most 4 short bullets, say what was just covered in this part of the transcript. Plain words, no introduction.
Use only what is in the transcript below. Never add topics or facts that were not said. If it is only greetings or small talk, say that in one short line.

{text}
"""

DEADLINES_PROMPT = """From these notes, list every task or deadline that has a specific date. Today is {today} (use it to work out dates like "next Friday").
Output ONLY a JSON list like [{{"title": "Read chapter 7", "date": "2026-12-05"}}]. Output [] if there are none. Do not guess dates.

Notes:
{text}
"""


MIN_RECAP_WORDS = 20   # below this a small model starts inventing a topic, so don't ask it
MIN_NOTES_WORDS = 30
NOT_MUCH = "Not much has been said yet, so there's nothing to recap."


def recap(text, model, kind="lecture"):
    if len(text.split()) < MIN_RECAP_WORDS:
        return NOT_MUCH
    return generate(model, RECAP_PROMPT.format(kind=kind, text=text), max_tokens=250)


def deadlines(text, today, model):
    """[(title, 'YYYY-MM-DD')] found in the notes. Reads all of them, a piece at a time: lecturers give deadlines at the end."""
    import re
    out = []
    for piece in split_lines(text, max_words=1500):
        raw = generate(model, DEADLINES_PROMPT.format(text=piece, today=today), max_tokens=400)
        m = re.search(r"\[.*\]", raw, re.S)
        try:
            items = json.loads(m.group(0)) if m else []
        except ValueError:
            continue
        for it in items if isinstance(items, list) else []:
            if isinstance(it, dict) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(it.get("date", ""))) and it.get("title"):
                got = (str(it["title"])[:120], it["date"])
                if got not in out:
                    out.append(got)
    return out


def pull(model, progress=lambda m: None):
    """Download an AI model through Ollama, reporting percent as it goes."""
    from . import downloads
    body = json.dumps({"model": model, "stream": True}).encode()
    req = urllib.request.Request(f"{config.OLLAMA_URL}/api/pull", body, {"Content-Type": "application/json"})
    with downloads.track(f"the AI model ({model})") as d:
        try:
            with urllib.request.urlopen(req, timeout=3600) as r:
                biggest = 0
                for line in r:
                    if not line.strip():
                        continue
                    j = json.loads(line)
                    if j.get("error"):
                        raise OllamaError(j["error"])
                    if j.get("total"):
                        pct = int(100 * j.get("completed", 0) / j["total"])
                        progress(f"Downloading {model}... {pct}%")
                        if j["total"] >= biggest:  # the big layer is the model itself; small ones are config files
                            biggest = j["total"]
                            d.update(pct=pct, size=downloads.fmt_size(biggest),
                                     note=f"{downloads.fmt_size(j.get('completed', 0))} of {downloads.fmt_size(biggest)}")
                    else:
                        progress(f"{model}: {j.get('status', '')}")
                        d.update(note=str(j.get("status", ""))[:60])
        except urllib.error.HTTPError as e:
            raise OllamaError(_http_reason(e)) from e
        except urllib.error.URLError as e:
            raise OllamaError("Ollama isn't running. Open the Ollama app, then try again.") from e
        except (OSError, http.client.HTTPException, ValueError) as e:
            raise OllamaError("Ollama stopped answering. Open the Ollama app and try again.") from e


CHAPTERS_PROMPT = """Below is a {kind} transcript with a time stamp at the start of each block.
Split it into {lo} to {hi} chapters, one for each change of topic. For each chapter give its start time and a short plain title (2 to 6 words).
Use only times and topics that appear in the transcript. Output only lines in exactly this form, in time order:
MM:SS | Title

Transcript:
{text}
"""


def _stamp(t):
    t = int(t)
    return f"{t // 60:02d}:{t % 60:02d}"


def chapter_blocks(segments, duration):
    """Compress a long transcript into time-stamped blocks the AI can read in one go."""
    n = int(min(60, max(8, duration // 60)))
    width = max(duration / n, 1)
    blocks = {}
    for g in segments:
        blocks.setdefault(int(g["t0"] // width), []).append(g["text"])
    return "\n".join(f"[{_stamp(i * width)}] {' '.join(' '.join(t).split()[:50])}" for i, t in sorted(blocks.items()))


def parse_chapters(reply, duration):
    """'MM:SS | Title' lines -> [{'t': seconds, 'title': str}], in order, inside the recording."""
    import re
    out = []
    for line in reply.splitlines():
        m = re.match(r"^\W*(\d{1,3}):(\d{2})(?::(\d{2}))?[*\]]*\s*[|\-\u2013:]\s*(.+?)\s*$", line)
        if not m:
            continue
        a, b, c = int(m.group(1)), int(m.group(2)), m.group(3)
        t = a * 3600 + b * 60 + int(c) if c else a * 60 + b
        title = re.sub(r"[*#_`]", "", m.group(4)).strip()[:80]
        if title and 0 <= t <= duration and (not out or t > out[-1]["t"]):
            out.append({"t": t, "title": title})
    if len(out) < 2:
        return []
    out[0]["t"] = 0  # the first chapter always starts at the beginning
    return out[:14]


def make_chapters(segments, duration, model, kind="lecture"):
    if not segments or duration < 180:
        return []
    n = max(3, int(duration // 600) + 3)
    hi = min(12, n + 3)  # a 2 hour lecture asked for "13 to 12" chapters before
    reply = generate(model, CHAPTERS_PROMPT.format(kind=kind.lower(), lo=min(max(3, n - 2), hi - 2), hi=hi,
                                                   text=chapter_blocks(segments, duration)), max_tokens=500)
    return parse_chapters(reply, duration)
