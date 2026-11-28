"""Export a session to Word, PDF or Markdown (Notion imports Markdown directly)."""
import re
from datetime import datetime
from pathlib import Path

from .store import fmt_time


def parse_markdown(md):
    """Very small Markdown reader: returns [(kind, text)] with kind in h1,h2,h3,bullet,p."""
    blocks = []
    for raw in md.splitlines():
        line = raw.rstrip()
        if not line.strip():
            continue
        m = re.match(r"^(#{1,6})\s+(.*)$", line)
        if m:
            blocks.append((f"h{min(len(m.group(1)), 3)}", m.group(2).strip()))
            continue
        m = re.match(r"^\s*[-*•]\s+(.*)$", line)
        if m:
            blocks.append(("bullet", m.group(1).strip()))
            continue
        blocks.append(("p", line.strip()))
    return blocks


def _bold_runs(text):
    """Split 'a **b** c' into [(a,False),(b,True),(c,False)]; also strip stray markers."""
    parts = re.split(r"(\*\*[^*]+\*\*)", text)
    runs = []
    for p in parts:
        if p.startswith("**") and p.endswith("**") and len(p) > 4:
            runs.append((p[2:-2], True))
        elif p:
            runs.append((p.replace("**", ""), False))
    return runs


def _header_lines(session):
    m = session.meta
    created = m.get("created", "")[:16].replace("T", " ")
    bits = [created]
    if m.get("module"):
        bits.append(m["module"])
    if not m.get("timeless"):
        bits.append(f"Length {fmt_time(m.get('duration', 0))}")
    return " · ".join(b for b in bits if b)


def _title(session):
    return session.meta.get("title") or session.meta.get("module") or "Notes"


def transcript_lines(session):
    out = []
    for seg in session.segments:
        who = session.who(seg)
        out.append((fmt_time(seg["t0"]) if session.timed else "", who, seg["text"]))
    return out


def to_markdown(session, notes="", include_transcript=True):
    lines = [f"# {_title(session)}", "", f"*{_header_lines(session)}*", ""]
    if notes.strip():
        lines += [notes.strip(), ""]
    if include_transcript and session.segments:
        lines += ["## Transcript", ""]
        for t, who, text in transcript_lines(session):
            lines.append((f"**[{t}]** " if t else "") + (f"**{who}:** " if who else "") + text)
            lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def to_docx(session, path, notes="", include_transcript=True):
    from docx import Document
    from docx.shared import Pt

    doc = Document()
    doc.styles["Normal"].font.name = "Calibri"
    doc.styles["Normal"].font.size = Pt(11)
    doc.add_heading(_title(session), 0)
    doc.add_paragraph(_header_lines(session)).runs[0].italic = True

    def add_runs(par, text):
        for t, bold in _bold_runs(text):
            r = par.add_run(t)
            r.bold = bold

    for kind, text in parse_markdown(notes):
        if kind.startswith("h"):
            doc.add_heading(re.sub(r"\*\*", "", text), int(kind[1]))
        elif kind == "bullet":
            add_runs(doc.add_paragraph(style="List Bullet"), text)
        else:
            add_runs(doc.add_paragraph(), text)
    if include_transcript and session.segments:
        doc.add_heading("Transcript", 1)
        for t, who, text in transcript_lines(session):
            p = doc.add_paragraph()
            if t:
                p.add_run(f"[{t}] ").bold = True
            if who:
                p.add_run(f"{who}: ").bold = True
            p.add_run(text)
    doc.save(str(path))


def to_pdf(session, path, notes="", include_transcript=True):
    from xml.sax.saxutils import escape

    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.lib.units import cm
    from reportlab.platypus import ListFlowable, ListItem, Paragraph, SimpleDocTemplate, Spacer

    styles = getSampleStyleSheet()
    doc = SimpleDocTemplate(str(path), pagesize=A4, leftMargin=2 * cm, rightMargin=2 * cm,
                            topMargin=2 * cm, bottomMargin=2 * cm, title=_title(session))

    def rich(text):
        return "".join(f"<b>{escape(t)}</b>" if b else escape(t) for t, b in _bold_runs(text))

    story = [Paragraph(escape(_title(session)), styles["Title"]),
             Paragraph(f"<i>{escape(_header_lines(session))}</i>", styles["Normal"]), Spacer(1, 10)]
    bullets = []

    def flush():
        nonlocal bullets
        if bullets:
            story.append(ListFlowable([ListItem(Paragraph(rich(b), styles["Normal"])) for b in bullets],
                                      bulletType="bullet", leftIndent=14))
            bullets = []

    for kind, text in parse_markdown(notes):
        if kind == "bullet":
            bullets.append(text)
            continue
        flush()
        if kind.startswith("h"):
            story.append(Paragraph(rich(text), styles[{"h1": "Heading1", "h2": "Heading2", "h3": "Heading3"}[kind]]))
        else:
            story.append(Paragraph(rich(text), styles["Normal"]))
        story.append(Spacer(1, 4))
    flush()
    if include_transcript and session.segments:
        story += [Spacer(1, 8), Paragraph("Transcript", styles["Heading1"])]
        for t, who, text in transcript_lines(session):
            who_txt = f"<b>{escape(who)}:</b> " if who else ""
            stamp = f"<b>[{t}]</b> " if t else ""
            story.append(Paragraph(f"{stamp}{who_txt}{escape(text)}", styles["Normal"]))
            story.append(Spacer(1, 4))
    doc.build(story)


def export(session, path, notes="", include_transcript=True):
    path = Path(path)
    ext = path.suffix.lower()
    if ext == ".docx":
        to_docx(session, path, notes, include_transcript)
    elif ext == ".pdf":
        to_pdf(session, path, notes, include_transcript)
    else:
        path.write_text(to_markdown(session, notes, include_transcript), encoding="utf-8")
    return path


def default_filename(session, ext):
    base = session.meta.get("title") or session.meta.get("module") or "notes"
    base = re.sub(r"[^A-Za-z0-9_-]+", "_", base).strip("_") or "notes"
    day = session.meta.get("created", datetime.now().isoformat())[:10]
    return f"{base}_{day}{ext}"


def to_ics(items, uid_seed="lt"):
    """items: [(title, 'YYYY-MM-DD')] -> an all-day-event calendar file (opens in Google/Apple/Outlook calendars)."""
    import uuid
    from datetime import timedelta
    def esc(t):
        return t.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", " ")
    stamp = datetime.now().strftime("%Y%m%dT%H%M%SZ")
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Live Transcriber//EN"]
    for title, day in items:
        d = datetime.strptime(day, "%Y-%m-%d")
        lines += ["BEGIN:VEVENT", f"UID:{uuid.uuid5(uuid.NAMESPACE_URL, uid_seed + title + day)}@live-transcriber",
                  f"DTSTAMP:{stamp}", f"DTSTART;VALUE=DATE:{d:%Y%m%d}", f"DTEND;VALUE=DATE:{d + timedelta(days=1):%Y%m%d}",
                  f"SUMMARY:{esc(title)}", "END:VEVENT"]
    lines.append("END:VCALENDAR")
    return "\r\n".join(lines) + "\r\n"
