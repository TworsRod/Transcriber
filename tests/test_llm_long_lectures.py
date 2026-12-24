"""Long lectures and the local AI: typed notes, chapters, deadlines and flashcards were all written for short ones."""
import json
import re

from lt import llm, study


def _record(monkeypatch, answer=lambda prompt: "ok"):
    seen = []

    def fake(model, prompt, **kw):
        seen.append(prompt)
        return answer(prompt)
    monkeypatch.setattr(llm, "generate", fake)
    return seen


def test_typed_notes_are_added_once_not_repeated_in_every_part(monkeypatch):
    seen = _record(monkeypatch)
    out = llm.make_notes("word " * 6000, "m", mine="- ask about the budget")      # 3 parts
    parts = [p for p in seen if "ask about the budget" in p]
    assert not parts, "typed notes went into the prompts of the parts"
    assert out.count("ask about the budget") == 1 and out.rstrip().endswith("## Your own notes\n\n- ask about the budget")


def test_a_short_session_still_gets_its_typed_notes_placed_by_the_ai(monkeypatch):
    seen = _record(monkeypatch)
    llm.make_notes("they decided x " * 20, "m", mine="- ask about the budget")
    assert len(seen) == 1 and "ask about the budget" in seen[0]


def test_a_flagged_moment_is_only_sent_with_the_part_that_has_it(monkeypatch):
    seen = _record(monkeypatch)
    text = " ".join(["filler"] * 2500) + " the examiner loves lease modifications " + " ".join(["filler"] * 2500)
    llm.make_notes(text, "m", flagged=["the examiner loves lease modifications"])
    notes_prompts = [p for p in seen if "examiner loves lease" in p]
    assert len(notes_prompts) == 1 and "flagged as important" in notes_prompts[0]


def test_chapters_ask_for_a_range_that_makes_sense_at_any_length(monkeypatch):
    seen = _record(monkeypatch, lambda p: "00:00 | Start\n10:00 | Next")
    segs = [{"t0": float(t), "t1": float(t) + 5, "text": f"words {t}"} for t in range(0, 4 * 3600, 30)]
    for hours in (0.25, 1, 1.9, 2, 3, 4):
        seen.clear()
        llm.make_chapters(segs, hours * 3600, "m")
        lo, hi = map(int, re.search(r"into (\d+) to (\d+) chapters", seen[0]).groups())
        assert 3 <= lo < hi <= 12, (hours, lo, hi)


def test_deadlines_said_late_in_the_lecture_are_found(monkeypatch):
    notes = "\n".join(["## Topic", "- a point about leases"] * 400 + ["- Assignment 2 is due 2027-01-15"])   # far more than the first 6,000 characters
    assert len(notes) > 12000
    _record(monkeypatch, lambda p: json.dumps([{"title": "Assignment 2", "date": "2027-01-15"}]) if "Assignment 2 is due" in p else "[]")
    assert llm.deadlines(notes, "2026-12-01", "m") == [("Assignment 2", "2027-01-15")]


def test_flashcards_from_a_long_lecture_without_notes_cover_all_of_it(monkeypatch):
    text = " ".join(f"zone{i // 1800}" for i in range(15 * 1800))                  # 15 parts
    def cards(prompt):
        z = re.search(r"zone(\d+)", prompt).group(1)
        return "\n\n".join(f"Q: question {k} about zone {z}\nA: answer" for k in range(8))
    _record(monkeypatch, cards)
    got = study.make("cards", text, "m")
    zones = {int(re.search(r"zone (\d+)", c["q"]).group(1)) for c in got}
    assert len(got) == 40 and max(zones) >= 12 and min(zones) == 0, sorted(zones)   # it used to stop after the first third
