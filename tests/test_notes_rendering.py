"""Notes on screen: tables, journal entries and tick boxes. Runs the page's own md() in node (skipped where node isn't installed)."""
import json
import re
import shutil
import subprocess

import pytest

from lt import config

NODE = shutil.which("node")


def _render(markdown):
    src = (config.APP_DIR / "web" / "app.js").read_text(encoding="utf-8")
    esc = re.search(r"^const esc = .*$", src, re.M).group(0)
    fn = re.search(r"^function md\(src\) \{.*?^\}", src, re.M | re.S).group(0)
    code = f"{esc}\n{fn}\nprocess.stdout.write(md({json.dumps(markdown)}));"
    r = subprocess.run([NODE, "-"], input=code, capture_output=True, encoding="utf-8", timeout=30)   # utf-8 both ways: Windows defaults to cp1252
    assert r.returncode == 0, r.stderr
    return r.stdout


pytestmark = pytest.mark.skipif(not NODE, reason="node isn't installed")


def test_a_markdown_table_becomes_a_table_with_numbers_on_the_right():
    html = _render("## Trial balance\n\n| Account | Dr | Cr |\n|---|---|---|\n| Cash | 1,000 | |\n| Revenue | | (1,000) |\n\nDone.")
    assert "<table>" in html and html.count("<tr>") == 3
    assert "<th>Account</th>" in html and '<td class="right">1,000</td>' in html and '<td class="right">(1,000)</td>' in html
    assert "<td>Cash</td>" in html and "<p>Done.</p>" in html
    assert "|---" not in html                                    # the row of dashes is gone


def test_a_table_with_chosen_alignment_and_missing_cells():
    html = _render("a | b | c\n:--|:-:|--:\n1 | 2\nx | y | z")
    assert '<th>a</th>' in html and '<th class="center">b</th>' in html and '<th class="right">c</th>' in html
    assert html.count("<td") == 6                               # short rows are padded, not dropped


def test_journal_entry_lines_stay_on_their_own_lines_with_their_indent():
    html = _render("Dr Cash 1,000\n    Cr Revenue 1,000\n\nNext idea")
    assert "<p>Dr Cash 1,000<br>&nbsp;&nbsp;&nbsp;&nbsp;Cr Revenue 1,000</p>" in html
    assert "<p>Next idea</p>" in html


def test_tick_boxes_show_as_boxes():
    html = _render("- [ ] Read chapter 4\n- [x] Hand in the quiz\n- A normal point")
    assert "\u2610 Read chapter 4" in html and "\u2611 Hand in the quiz" in html and "<li>A normal point</li>" in html
    assert "[ ]" not in html


def test_a_dashed_line_alone_is_still_a_rule_and_hostile_cells_are_escaped():
    assert "<hr>" in _render("text\n\n---\n\nmore")
    html = _render("| a |\n|---|\n| <img src=x onerror=alert(1)> |")
    assert "<img" not in html and "&lt;img" in html


# ---- the same notes in Word and PDF ---------------------------------------------------------------

NOTES = "## Trial balance\n\n| Account | Dr | Cr |\n|---|---|---|\n| Cash | 1,000 | |\n| Revenue | | (1,000) |\n\nAfter the table."


def test_parse_markdown_hands_back_tables_only_when_asked():
    from lt import exporters
    assert exporters.parse_markdown(NOTES, tables=True)[1] == ("table", [["Account", "Dr", "Cr"], ["Cash", "1,000", ""], ["Revenue", "", "(1,000)"]])
    flat = exporters.parse_markdown(NOTES)                      # slides and plain text: one line per row, no row of dashes
    assert ("p", "Account | Dr | Cr") in flat and not any("---" in t for _, t in flat)


def test_a_table_in_the_notes_is_a_table_in_the_word_file(tmp_path):
    pytest.importorskip("docx")                                 # an add-on: the core-only run doesn't have it
    from docx import Document
    from lt import exporters, store
    s = store.Session.create("T", "Trial balance", root=tmp_path)
    out = tmp_path / "n.docx"
    exporters.to_docx(s, out, NOTES, include_transcript=False)
    doc = Document(str(out))
    assert len(doc.tables) == 1
    rows = [[c.text for c in r.cells] for r in doc.tables[0].rows]
    assert rows == [["Account", "Dr", "Cr"], ["Cash", "1,000", ""], ["Revenue", "", "(1,000)"]]
    assert not any("|---" in p.text for p in doc.paragraphs)


def test_a_table_in_the_notes_makes_a_pdf(tmp_path):
    pytest.importorskip("reportlab")
    from lt import exporters, store
    s = store.Session.create("T", "Trial balance", root=tmp_path)
    out = tmp_path / "n.pdf"
    exporters.to_pdf(s, out, NOTES, include_transcript=False)
    assert out.read_bytes().startswith(b"%PDF") and out.stat().st_size > 1000
    pypdf = pytest.importorskip("pypdf")
    text = "".join(p.extract_text() for p in pypdf.PdfReader(str(out)).pages)
    assert "Account" in text and "(1,000)" in text and "|---" not in text
