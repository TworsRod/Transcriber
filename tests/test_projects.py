import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from lt import projects, rag, llm, store

SAMPLE = ("IFRS 16 Leases requires a lessee to recognise a right-of-use asset and a lease liability. "
          "The lease liability is measured at the present value of lease payments. Depreciation of the right-of-use asset "
          "follows IAS 16. Under IFRS 16 the lessee no longer classifies leases. Discount rate: incremental borrowing rate. "
          "The right-of-use asset is depreciated; the lease liability accrues interest. Singapore Airlines leases aircraft.")


def make_files(tmp):
    import docx, reportlab.pdfgen.canvas as cv
    from pptx import Presentation
    d = docx.Document(); d.add_paragraph(SAMPLE); d.save(tmp / "notes.docx")
    pr = Presentation(); sl = pr.slides.add_slide(pr.slide_layouts[1])
    sl.shapes.title.text = "IFRS 16 Leases"; sl.placeholders[1].text = SAMPLE; pr.save(tmp / "slides.pptx")
    c = cv.Canvas(str(tmp / "chap.pdf")); c.drawString(72, 700, "IFRS 16 right-of-use asset lease liability"); c.save()
    (tmp / "t.txt").write_text(SAMPLE)


def test_extract_and_terms(tmp_path):
    make_files(tmp_path)
    for f in ("notes.docx", "slides.pptx", "chap.pdf", "t.txt"):
        pages = projects.extract_pages(tmp_path / f)
        assert pages and "IFRS 16" in pages[0]["text"], f
    terms = projects.extract_terms([SAMPLE])
    low = [t.lower() for t in terms]
    assert any("ifrs 16" in t for t in low), terms
    assert any("right-of-use" in t for t in low) or any("lease liability" in t for t in low), terms
    assert "the" not in low and "and" not in low
    try: projects.extract_pages(tmp_path / "x.zip"); assert False
    except ValueError: pass


def test_project_flow(tmp_path):
    make_files(tmp_path)
    root = tmp_path / "proj"
    p = projects.Project("ACC 201", root)
    assert not p.exists and projects.glossary_for("ACC 201", "Prof Tan", root) == "Prof Tan"
    pages, new = p.add_file(tmp_path / "slides.pptx")
    assert pages == 1 and new and p.files() == ["slides.pptx"]
    p.add_file(tmp_path / "notes.docx")
    assert projects.list_projects(root) == ["ACC 201"]
    p.set_terms(["Zeta", "IFRS 16"] + p.terms)
    assert p.terms[0] == "Zeta" and len({t.lower() for t in p.terms}) == len(p.terms)
    g = projects.glossary_for("ACC 201", "Prof Tan, SFRS(I)", root)
    assert g.startswith("Prof Tan, SFRS(I), Zeta") and len(g) <= 410
    ch = p.chunks()
    assert ch and ch[0]["label"].startswith("slides.pptx") or ch[0]["label"].startswith("notes.docx")
    top = rag.rank("what is the discount rate", ch, k=1)
    assert "Course material" in rag.cite(top[0])
    p.remove_file("slides.pptx")
    assert p.files() == ["notes.docx"]


def test_ai_terms_and_notes_terms(monkeypatch):
    monkeypatch.setattr(llm, "generate", lambda m, p, timeout=0: "IFRS 16, Right-of-use asset,\n- ROU, x, SFRS(I)")
    assert llm.suggest_terms("some text", "m") == ["IFRS 16", "Right-of-use asset", "ROU", "SFRS(I)"]
    seen = []
    monkeypatch.setattr(llm, "generate", lambda m, p, timeout=0: seen.append(p) or "ok")
    llm.make_notes("hello world", "m", terms=["IFRS 16", "ROU"])
    assert "IFRS 16, ROU" in seen[0]
    llm.make_notes("hello world", "m")
    assert "Course terms" not in seen[1]
