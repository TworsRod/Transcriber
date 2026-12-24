"""Export a session to Word, PDF or Markdown (Notion imports Markdown directly)."""
import re
from datetime import datetime
from pathlib import Path

from .store import fmt_time


_TABLE_DASHES = re.compile(r"^\s*\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?\s*$")
_NUMBER = re.compile(r"^[\s$£€()+-]*(S\$)?\d[\d,]*(\.\d+)?\s*%?\)?\s*$")


def _cells(line):
    line = line.strip()
    line = line[1:] if line.startswith("|") else line
    line = line[:-1] if line.endswith("|") else line
    return [c.strip() for c in line.split("|")]


def parse_markdown(md, tables=False):
    """Very small Markdown reader: returns [(kind, text)] with kind in h1,h2,h3,bullet,p.
    With tables=True a table comes back as one ("table", rows) block; otherwise each row is a plain line (the row of dashes is dropped)."""
    blocks = []
    lines = md.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i].rstrip()
        i += 1
        if not line.strip():
            continue
        if "|" in line and i < len(lines) and "|" in lines[i] and _TABLE_DASHES.match(lines[i]):
            rows = [_cells(line)]
            i += 1
            while i < len(lines) and lines[i].strip() and "|" in lines[i]:
                rows.append(_cells(lines[i]))
                i += 1
            if tables:
                blocks.append(("table", rows))
            else:
                blocks.extend(("p", " | ".join(r)) for r in rows)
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


def _page_number(par):
    """Adds a centred 'Page N' field to a Word footer paragraph."""
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    par.alignment = WD_ALIGN_PARAGRAPH.CENTER
    par.add_run("Page ")
    run = par.add_run()
    for kind, text in (("begin", None), (None, "PAGE"), ("end", None)):
        if kind:
            el = OxmlElement("w:fldChar")
            el.set(qn("w:fldCharType"), kind)
        else:
            el = OxmlElement("w:instrText")
            el.text = text
        run._r.append(el)


def _docx_slides(doc, session):
    """Captured lesson slides, each with what was said while it was on screen."""
    folder = getattr(session, "folder", None)
    if folder is None:
        return
    from docx.shared import Cm
    from . import slides
    items = slides.load(folder)
    if not items:
        return
    doc.add_heading("Slides", 1)
    for i, x in enumerate(items):
        end = items[i + 1]["t"] if i + 1 < len(items) else float("inf")
        said = " ".join(g["text"] for g in session.segments if x["t"] - 0.5 <= g["t0"] < end)
        try:
            doc.add_picture(str(folder / "slides" / x["file"]), width=Cm(15))
        except Exception:
            continue
        doc.add_paragraph(_xml_safe(f"[{fmt_time(x['t'])}] {said}".strip()))


def to_docx(session, path, notes="", include_transcript=True):
    from docx import Document
    from docx.shared import Pt

    doc = Document()
    doc.styles["Normal"].font.name = "Calibri"
    doc.styles["Normal"].font.size = Pt(11)
    from docx.shared import Cm, RGBColor
    for sec in doc.sections:
        sec.left_margin = sec.right_margin = Cm(2.2)
        sec.top_margin = sec.bottom_margin = Cm(2)
        _page_number(sec.footer.paragraphs[0])
    for name in ("Title", "Heading 1", "Heading 2", "Heading 3"):
        st = doc.styles[name]
        st.font.name = "Calibri"
        st.font.color.rgb = RGBColor(0x1F, 0x3A, 0x5F)
    notes = _xml_safe(notes)
    doc.add_heading(_xml_safe(_title(session)), 0)
    doc.add_paragraph(_xml_safe(_header_lines(session))).runs[0].italic = True

    def add_runs(par, text):
        for t, bold in _bold_runs(text):
            r = par.add_run(_xml_safe(t))
            r.bold = bold

    from docx.enum.text import WD_ALIGN_PARAGRAPH
    for kind, text in parse_markdown(notes, tables=True):
        if kind == "table":
            cols = max(len(r) for r in text)
            grid = doc.add_table(rows=len(text), cols=cols)
            grid.style = "Table Grid"
            for r, row in enumerate(text):
                for c in range(cols):
                    cell = row[c] if c < len(row) else ""
                    par = grid.cell(r, c).paragraphs[0]
                    add_runs(par, cell)
                    if r == 0:
                        for run in par.runs:
                            run.bold = True
                    elif _NUMBER.match(cell):
                        par.alignment = WD_ALIGN_PARAGRAPH.RIGHT
            doc.add_paragraph()
        elif kind.startswith("h"):
            doc.add_heading(re.sub(r"\*\*", "", text), int(kind[1]))
        elif kind == "bullet":
            add_runs(doc.add_paragraph(style="List Bullet"), text)
        else:
            add_runs(doc.add_paragraph(), text)
    _docx_slides(doc, session)
    if include_transcript and session.segments:
        doc.add_heading("Transcript", 1)
        for t, who, text in transcript_lines(session):
            p = doc.add_paragraph()
            if t:
                p.add_run(f"[{t}] ").bold = True
            if who:
                p.add_run(_xml_safe(f"{who}: ")).bold = True
            p.add_run(_xml_safe(text))
    doc.save(str(path))


def _xml_safe(text):
    """Word files can't hold most control characters (a form feed from copied PDF text, a stray NUL); python-docx refuses them."""
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", text)


def to_pdf(session, path, notes="", include_transcript=True):
    from xml.sax.saxutils import escape

    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.lib.units import cm
    from reportlab.lib import colors
    from reportlab.platypus import ListFlowable, ListItem, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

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

    for kind, text in parse_markdown(notes, tables=True):
        if kind == "bullet":
            bullets.append(text)
            continue
        flush()
        if kind == "table":
            cols = max(len(r) for r in text)
            data = [[Paragraph(rich(r[c]) if c < len(r) else "", styles["Normal"]) for c in range(cols)] for r in text]
            grid = Table(data, repeatRows=1)
            grid.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.5, colors.grey), ("BACKGROUND", (0, 0), (-1, 0), colors.whitesmoke),
                                      ("VALIGN", (0, 0), (-1, -1), "TOP")]))
            story.append(grid)
        elif kind.startswith("h"):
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

    def numbered(canvas, d):
        canvas.setFont("Helvetica", 8)
        canvas.drawCentredString(A4[0] / 2, 1 * cm, f"Page {d.page}")

    doc.build(story, onFirstPage=numbered, onLaterPages=numbered)


def slide_groups(notes, per_slide=6):
    """Notes Markdown -> [(title, [bullets])]. A heading starts a slide; long lists continue on a '(cont.)' slide."""
    groups, title, items = [], None, []

    def flush():
        if title is None and not items:
            return
        t = title or "Notes"
        for i in range(0, max(len(items), 1), per_slide):
            groups.append((t if i == 0 else f"{t} (cont.)", items[i:i + per_slide]))

    for kind, text in parse_markdown(notes):
        if kind.startswith("h"):
            flush()
            title, items = re.sub(r"\*\*", "", text), []
        else:
            items.append(re.sub(r"\*\*", "", text))
    flush()
    return groups


def to_pptx(session, path, notes="", include_transcript=False):
    from pptx import Presentation
    from pptx.util import Pt

    prs = Presentation()
    prs.slide_width, prs.slide_height = 12192000, 6858000  # 16:9
    first = prs.slides.add_slide(prs.slide_layouts[0])
    first.shapes.title.text = _title(session)
    first.placeholders[1].text = _header_lines(session)
    for title, items in slide_groups(notes):
        sl = prs.slides.add_slide(prs.slide_layouts[1])
        sl.shapes.title.text = title
        body = sl.placeholders[1]
        body.left, body.width = 600000, prs.slide_width - 1200000
        tf = body.text_frame
        tf.word_wrap = True
        for i, it in enumerate(items):
            par = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
            par.text = it
            par.font.size = Pt(24 if len(items) <= 4 else 20)
    prs.save(str(path))


def export(session, path, notes="", include_transcript=True):
    path = Path(path)
    ext = path.suffix.lower()
    if ext in (".docx", ".pdf", ".pptx"):
        from . import extras
        extras.need(ext[1:])
    if ext == ".docx":
        to_docx(session, path, notes, include_transcript)
    elif ext == ".pdf":
        to_pdf(session, path, notes, include_transcript)
    elif ext == ".pptx":
        to_pptx(session, path, notes)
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
