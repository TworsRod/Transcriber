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
    monkeypatch.setattr(llm, "generate", lambda m, p, timeout=0, **kw: "IFRS 16, Right-of-use asset,\n- ROU, x, SFRS(I)")
    assert llm.suggest_terms("some text", "m") == ["IFRS 16", "Right-of-use asset", "ROU", "SFRS(I)"]
    seen = []
    monkeypatch.setattr(llm, "generate", lambda m, p, timeout=0, **kw: seen.append(p) or "ok")
    llm.make_notes("hello world", "m", terms=["IFRS 16", "ROU"])
    assert "IFRS 16, ROU" in seen[0]
    llm.make_notes("hello world", "m")
    assert "Course terms" not in seen[1]


def test_text_import_and_trash(tmp_path):
    from lt import trash
    (tmp_path / "tr.txt").write_text("First para here.\n\nSecond para here.\n\nThird.")
    paras = projects.text_paragraphs(tmp_path / "tr.txt")
    assert paras == ["First para here.", "Second para here.", "Third."]
    s = store.Session.create("ACC", "imported", source="text", root=tmp_path)
    s.add_text_import(paras)
    s2 = store.Session.load(s.folder)
    assert not s2.timed and len(s2.segments) == 3 and s2.plain_text(with_time=True).startswith("First para")
    from lt import exporters
    md = exporters.to_markdown(s2, "", True)
    assert "**[" not in md and "First para here." in md
    exporters.export(s2, tmp_path / "t.docx", "", True); exporters.export(s2, tmp_path / "t.pdf", "", True)
    assert store.search("second", [s2])
    # trash: real send2trash on this machine; failure path returns False without deleting
    assert trash.move_to_trash(s.folder) is True and not s.folder.exists()
    keep = tmp_path / "keep"; keep.mkdir()
    import lt.trash as T
    import builtins
    real = builtins.__import__
    def fake(name, *a, **k):
        if name == "send2trash": raise ImportError
        return real(name, *a, **k)
    builtins.__import__ = fake
    try:
        assert T.move_to_trash(keep) is False and keep.exists()
    finally:
        builtins.__import__ = real
    assert T.delete_forever(keep) and not keep.exists()


def test_a_damaged_slide_text_file_is_skipped_not_fatal(tmp_path):
    (tmp_path / "a.txt").write_text(SAMPLE)
    (tmp_path / "b.txt").write_text(SAMPLE)
    p = projects.Project("ACC 201", tmp_path / "proj")
    p.add_file(tmp_path / "a.txt"); p.add_file(tmp_path / "b.txt")
    (p.files_dir / "a.txt.json").write_text('[{"loc": "page 1", "te', encoding="utf-8")  # cut off mid-write
    assert [pg["file"] for pg in p.pages()] == ["b.txt"]
