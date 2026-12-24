"""Course materials per module: slides/PDFs/Word files that help the transcriber spell and understand
the subject. Everything is read locally; nothing is uploaded anywhere."""
import json
import re
import shutil
from collections import Counter
from pathlib import Path

from . import config

TEXT_EXT = {".txt", ".md"}
SUPPORTED = {".pdf", ".docx", ".pptx"} | TEXT_EXT
PROMPT_CHARS = 400  # Whisper only reads roughly the last 220 tokens of a prompt, so keep it short

STOP = set("""a about above after again all also am an and any are as at be because been before being below between both but by
can could did do does doing down during each few for from further had has have having he her here hers him his how i if in into is
it its just me more most my no nor not now of off on once only or other our out over own same she should so some such than that the
their them then there these they this those through to too under until up very was we were what when where which while who why will
with would you your yours chapter figure table slide page example note see per using use used one two three may must shall""".split())


def _is_mishearing(wrong):
    """Could this be the speech engine mishearing a term? Numbers and everyday words ('15', 'there') fixed on one line are
    just that line's correction: repeating them everywhere would quietly rewrite later notes."""
    words = wrong.lower().split()
    return bool(words) and not any(re.search(r"\d", w) for w in words) and not all(w in STOP for w in words)


def slug(name):
    return re.sub(r"[^A-Za-z0-9]+", "-", (name or "").strip()).strip("-") or "General"


# ---------------------------------------------------------------- reading files
def extract_pages(path):
    """Return [{'loc': 'slide 3', 'text': '...'}] for a PDF, Word, PowerPoint or text file."""
    path = Path(path)
    ext = path.suffix.lower()
    out = []
    from . import extras
    if ext in (".pdf", ".pptx", ".docx"):
        extras.need({".pdf": "pdfread", ".pptx": "pptx", ".docx": "docx"}[ext])
    if ext == ".pdf":
        from pypdf import PdfReader
        for i, page in enumerate(PdfReader(str(path)).pages, 1):
            out.append({"loc": f"page {i}", "text": (page.extract_text() or "").strip()})
    elif ext == ".pptx":
        from pptx import Presentation
        for i, slide in enumerate(Presentation(str(path)).slides, 1):
            parts = []
            for shape in slide.shapes:
                if shape.has_text_frame:
                    parts.append(shape.text_frame.text)
                if getattr(shape, "has_table", False) and shape.has_table:
                    for row in shape.table.rows:
                        parts.append(" | ".join(c.text for c in row.cells))
            if slide.has_notes_slide:
                parts.append(slide.notes_slide.notes_text_frame.text)
            out.append({"loc": f"slide {i}", "text": "\n".join(p for p in parts if p).strip()})
    elif ext == ".docx":
        from docx import Document
        doc = Document(str(path))
        paras = [p.text for p in doc.paragraphs if p.text.strip()]
        for t in doc.tables:
            for row in t.rows:
                paras.append(" | ".join(c.text for c in row.cells))
        # group into pseudo-pages of ~250 words so answers can point somewhere
        buf, n, k = [], 0, 1
        for p in paras:
            buf.append(p)
            n += len(p.split())
            if n >= 250:
                out.append({"loc": f"section {k}", "text": "\n".join(buf)})
                buf, n, k = [], 0, k + 1
        if buf:
            out.append({"loc": f"section {k}", "text": "\n".join(buf)})
    elif ext in TEXT_EXT:
        text = path.read_text(encoding="utf-8", errors="ignore")
        words = text.split()
        for k, i in enumerate(range(0, len(words), 250), 1):
            out.append({"loc": f"part {k}", "text": " ".join(words[i:i + 250])})
    else:
        raise ValueError(f"Can't read '{ext}' files. Use PDF, Word (.docx), PowerPoint (.pptx) or text.")
    return [p for p in out if p["text"]]


# ---------------------------------------------------------------- key terms
def extract_terms(texts, limit=80):
    """Offline key-term finder: acronyms, standard names (IFRS 16), capitalised names/phrases,
    repeated multi-word phrases and long subject words. Simple on purpose; you can edit the list."""
    text = "\n".join(texts)
    score = Counter()
    display = {}

    def add(term, pts):
        key = term.lower()
        display.setdefault(key, term)
        score[key] += pts

    for m in re.finditer(r"\b([A-Z]{2,}[A-Za-z]*(?:\s?\d{1,3}[A-Z]?)?)\b", text):  # IFRS 16, ROU, SFRS(I)
        t = m.group(1).strip()
        if len(t) <= 14:
            add(t, 3)
    for m in re.finditer(r"\b((?:IAS|IFRS|FRS|SFRS|ISA|SSA|ASC|GAAP|Topic|Section)\s?\(?[A-Z0-9]{1,4}\)?(?:\s\d{1,3})?)\b", text):
        add(m.group(1), 4)
    for line in text.splitlines():  # capitalised phrases not at the start of a sentence
        for m in re.finditer(r"(?<![.!?]\s)(?<!^)\b([A-Z][a-z]{2,}(?:\s[A-Z][a-z]{2,}){1,3})\b", line):
            if m.group(1).split()[0].lower() not in STOP:
                add(m.group(1), 2)
    words = re.findall(r"[A-Za-z][A-Za-z'-]+", text)
    low = [w.lower() for w in words]
    uni = Counter(w for w in low if w not in STOP and len(w) >= 9)
    for w, c in uni.items():
        if c >= 2:
            display.setdefault(w, w)
            score[w] += min(c, 6)
    for n in (2, 3):  # repeated phrases without stopwords at the edges
        grams = Counter()
        for i in range(len(low) - n + 1):
            g = low[i:i + n]
            if g[0] in STOP or g[-1] in STOP or any(len(x) < 3 for x in g):
                continue
            grams[" ".join(g)] += 1
        for g, c in grams.items():
            if c >= 2:
                display.setdefault(g, g)
                score[g] += min(c, 6) * 1.5
    ranked = [display[k] for k, _ in score.most_common(limit * 2)]
    out, seen = [], set()
    for t in ranked:  # drop a term if a longer kept term already contains it
        k = t.lower()
        if any(k in o.lower() for o in out) or k in seen:
            continue
        seen.add(k)
        out.append(t)
        if len(out) >= limit:
            break
    return out


# ---------------------------------------------------------------- project (one per module)
def projects_root(root=None):
    return Path(root) if root else config.DATA_DIR / "projects"


def list_projects(root=None):
    r = projects_root(root)
    names = []
    if r.exists():
        for d in sorted(r.iterdir()):
            pj = d / "project.json"
            if pj.exists():
                try:
                    names.append(json.loads(pj.read_text(encoding="utf-8")).get("name", d.name))
                except (OSError, ValueError):
                    names.append(d.name)
    return names


class Project:
    def __init__(self, name, root=None):
        self.name = (name or "").strip() or "General"
        self.folder = projects_root(root) / slug(self.name)
        self.files_dir = self.folder / "files"

    def _ensure(self):
        self.files_dir.mkdir(parents=True, exist_ok=True)
        pj = self.folder / "project.json"
        if not pj.exists():
            pj.write_text(json.dumps({"name": self.name}), encoding="utf-8")

    @property
    def exists(self):
        return (self.folder / "project.json").exists()

    # files
    def files(self):
        return sorted(p.name for p in self.files_dir.glob("*") if p.is_file() and not p.name.endswith(".json")) if self.files_dir.exists() else []

    def add_file(self, src):
        """Copy a file in, read it, merge its key terms. Returns (pages, new_terms)."""
        src = Path(src)
        pages = extract_pages(src)  # raises for unsupported types
        self._ensure()
        dest = self.files_dir / src.name
        if src.resolve() != dest.resolve():
            shutil.copy2(src, dest)
        (self.files_dir / f"{src.name}.json").write_text(json.dumps(pages, ensure_ascii=False), encoding="utf-8")
        if not pages:
            return 0, []
        mine = extract_terms([p["text"] for p in pages])
        current = self.terms
        have = {t.lower() for t in current}
        new = [t for t in mine if t.lower() not in have]
        self.set_terms(current + new)
        return len(pages), new

    def remove_file(self, name):
        if not name or name in (".", "..") or name != Path(name).name or "\\" in name:
            return  # a bare file name only: a path here would delete things outside the module's folder
        for p in (self.files_dir / name, self.files_dir / f"{name}.json"):
            p.unlink(missing_ok=True)

    def pages(self):
        out = []
        for name in self.files():
            j = self.files_dir / f"{name}.json"
            if j.exists():
                try:
                    out += [{"file": name, **p} for p in json.loads(j.read_text(encoding="utf-8"))]
                except (OSError, ValueError, TypeError):
                    pass  # a damaged copy of one file's text: skip it (adding the file again rewrites it), keep the rest
        return out

    # terms
    @property
    def terms(self):
        f = self.folder / "terms.txt"
        if not f.exists():
            return []
        return [t.strip() for t in re.split(r"[,\n]", f.read_text(encoding="utf-8")) if t.strip()]

    def set_terms(self, terms):
        self._ensure()
        seen, clean = set(), []
        for t in terms:
            t = t.strip()
            if t and t.lower() not in seen:
                seen.add(t.lower())
                clean.append(t)
        (self.folder / "terms.txt").write_text(", ".join(clean[:300]), encoding="utf-8")

    @property
    def corrections(self):
        f = self.folder / "corrections.json"
        try:
            return json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
        except ValueError:
            return {}

    def learn(self, old, new):
        """Compare a line before and after the student fixed it. Remember word swaps so they stick
        next time (replaced automatically) and add the right spellings to the module's key terms."""
        import difflib
        tok = lambda t: re.findall(r"[\w'’-]+", t)
        a, b = tok(old), tok(new)
        found = {}
        for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, [w.lower() for w in a], [w.lower() for w in b]).get_opcodes():
            if op == "replace" and 0 < i2 - i1 <= 3 and 0 < j2 - j1 <= 3:
                wrong = " ".join(a[i1:i2]).lower()
                if _is_mishearing(wrong):
                    found[wrong] = " ".join(b[j1:j2])
        if found:
            self._ensure()
            mine = self.corrections
            mine.update(found)
            (self.folder / "corrections.json").write_text(json.dumps(mine, ensure_ascii=False), encoding="utf-8")
            have = {t.lower() for t in self.terms}
            self.set_terms(self.terms + [r for r in found.values() if r.lower() not in have])
        return found

    def slides_for_fix(self):
        """(slide pages, ignored words) for the automatic slide-term fix, or None without slides."""
        from . import factcheck
        pages = self.pages() if self.exists else []
        return (pages, factcheck.load_ignored(self.folder)) if pages else None

    def fix(self, text):
        """Apply remembered corrections to fresh transcript text."""
        for wrong, right in self.corrections.items():
            if not _is_mishearing(wrong):  # rules learned by older versions: a number or everyday word must never be swapped everywhere
                continue
            text = re.sub(r"(?<![\w])" + re.escape(wrong) + r"(?![\w])", right, text, flags=re.I)
        return text

    @property
    def people(self):
        f = self.folder / "people.txt"
        return [x for x in f.read_text(encoding="utf-8").splitlines() if x.strip()] if f.exists() else []

    def add_person(self, name):
        """Remember a speaker's name for this module, so renaming next time is one click."""
        name = (name or "").strip()
        if name and name not in self.people and not name.startswith("Speaker "):
            self._ensure()
            (self.folder / "people.txt").write_text("\n".join(self.people + [name]), encoding="utf-8")

    def prompt_terms(self, chars=PROMPT_CHARS):
        """Comma-separated top terms that fit in the speech model's prompt."""
        out, n = [], 0
        for t in self.terms:
            if n + len(t) + 2 > chars:
                break
            out.append(t)
            n += len(t) + 2
        return ", ".join(out)

    # Q&A chunks
    def chunks(self, words=130):
        out = []
        for p in self.pages():
            toks = p["text"].split()
            for i in range(0, len(toks), words):
                out.append({"session": None, "t0": None, "t1": None, "text": " ".join(toks[i:i + words]),
                            "label": f"{p['file']}, {p['loc']}"})
        return out


ACCENTS = {"singapore": "Singapore English with Singlish: lah, leh, lor, sia, can, HDB, MRT, NUS, NTU, GST, SFRS.",
           "vietnamese": "A university lecture in English, spoken with a Vietnamese accent. Clear full sentences."}


def glossary_for(module, user_terms="", root=None, accent=""):
    """The text handed to the speech model: your own terms first, then the module's course terms."""
    proj = Project(module, root)
    parts = [t.strip() for t in re.split(r"[,\n]", user_terms or "") if t.strip()]
    base = ", ".join(([ACCENTS[accent]] if accent in ACCENTS else []) + parts)
    extra = proj.prompt_terms(max(PROMPT_CHARS - len(base) - 2, 0)) if proj.exists else ""
    return ", ".join(x for x in (base, extra) if x)


def text_paragraphs(path, chunk_words=60):
    """Split a transcript/notes file (.txt .md .docx .pdf) into paragraphs for importing into the library."""
    path = Path(path)
    ext = path.suffix.lower()
    if ext in TEXT_EXT:
        raw = path.read_text(encoding="utf-8", errors="ignore")
        blocks = [b.strip() for b in re.split(r"\n\s*\n", raw) if b.strip()]
        if len(blocks) <= 1:
            blocks = [ln.strip() for ln in raw.splitlines() if ln.strip()]
    elif ext == ".docx":
        from . import extras
        extras.need("docx")
        from docx import Document
        blocks = [p.text.strip() for p in Document(str(path)).paragraphs if p.text.strip()]
    elif ext == ".pdf":
        blocks = []
        for pg in extract_pages(path):
            for b in re.split(r"\n\s*\n", pg["text"]):
                b = " ".join(b.split())
                if b:
                    blocks.append(b)
    else:
        raise ValueError(f"Can't read '{ext}' files. Use .txt, .md, .docx or .pdf.")
    out = []
    for b in blocks:  # keep paragraphs readable: split very long ones
        words = b.split()
        if len(words) <= chunk_words * 3:
            out.append(b)
        else:
            out += [" ".join(words[i:i + chunk_words * 2]) for i in range(0, len(words), chunk_words * 2)]
    return out
