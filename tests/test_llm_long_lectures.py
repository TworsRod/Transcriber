"""Long lectures and the local AI: typed notes, chapters, deadlines and flashcards were all written for short ones."""
import json
import re
import time

from lt import config, llm, state, store, study


def _record(monkeypatch, answer=lambda prompt: "ok"):
    seen = []

    def fake(model, prompt, **kw):
        seen.append(prompt)
        return answer(prompt)
    monkeypatch.setattr(llm, "generate", fake)
    return seen


def _parts(monkeypatch, *answers, overview="- The whole lecture.", **kw):
    """Notes for a lecture of len(answers) parts, the AI answering each part as given."""
    left = list(answers)
    _record(monkeypatch, lambda p: overview if "overall summary" in p else left.pop(0))
    return llm.make_notes("word " * (2500 * len(answers)), "m", **kw)


def _headings(notes):
    return [x for x in notes.splitlines() if x.startswith("#")]


PART_1 = """Here are the notes:
```markdown

## Summary (2-4 sentences)
Recap of part one.

## Key points
### Leases
- A lease creates a right-of-use asset.
- The liability is the present value of the payments.

## Definitions & terms
| Term | Meaning |
|---|---|
| ROU | right of use |

## Likely exam points
- None mentioned.
```"""

PART_2 = """**Summary:**
Recap of part two.
- The examiner loves the lease term ⭐

### key points:
### Leases
- a lease creates a right-of-use asset
- Discount at the implicit rate ⭐

**Definitions and Terms**
1. Dr Right-of-use asset 10,000
2. Cr Lease liability 10,000

## Questions to follow up
- What if the rate is unknown?"""

PART_3 = """## Examples
- Dr Cash 1,000
- Cr Revenue 1,000
- Dr Cash 1,000
- Cr Deferred income 1,000

## LIKELY EXAM POINTS (only things the lecturer stressed or said would be tested)
- Discounting is examinable.

---

## 6. **Questions to follow up**
- What if the rate is unknown?"""


def test_a_long_lecture_becomes_one_set_of_notes_however_the_headings_are_written(monkeypatch):
    out = _parts(monkeypatch, PART_1, PART_2, PART_3, overview="## Overall summary\n- Leases go on the balance sheet.")
    assert _headings(out) == ["## Summary", "## Key points", "### Leases", "## Definitions & terms", "## Examples / worked figures",
                              "## Likely exam points", "## Questions to follow up"]
    assert out.startswith("## Summary\n\n- Leases go on the balance sheet.\n\n- The examiner loves the lease term ⭐\n\n## Key points")
    assert "Recap of part" not in out and "Here are" not in out and "None mentioned" not in out and "---\n\n" not in out and "```" not in out
    assert out.lower().count("a lease creates a right-of-use asset") == 1 and out.count("What if the rate is unknown?") == 1
    assert ("### Leases\n- A lease creates a right-of-use asset.\n- The liability is the present value of the payments.\n"
            "- Discount at the implicit rate ⭐\n\n") in out
    assert "| Term | Meaning |\n|---|---|\n| ROU | right of use |\n\n1. Dr Right-of-use asset 10,000\n2. Cr Lease liability 10,000\n\n" in out
    assert "- Dr Cash 1,000\n- Cr Revenue 1,000\n- Dr Cash 1,000\n- Cr Deferred income 1,000" in out  # journal lines are never "repeats"


def test_slide_headings_merge_by_number_and_stay_in_slide_order(monkeypatch):
    first = "## Summary\nx\n## Lease basics (slide 1)\n- a\n## Measurement (slide 2)\n- b\n## Other points\n- room change\n## Questions to follow up\n- q"
    second = "## Key points\n**Disclosure (Slide 5)**\n- d\n**Compare with slide 1**\n- same disclosure\n### Measuring it (slide 2)\n- c\n## Slide 3: Changes\n- e"
    out = _parts(monkeypatch, first, second, slides="The lecturer's slides...")
    assert _headings(out) == ["## Summary", "## Lease basics (slide 1)", "## Measurement (slide 2)", "## Slide 3: Changes",
                              "## Disclosure (Slide 5)", "## Questions to follow up", "## Other points"]
    assert "- d\n**Compare with slide 1**\n- same disclosure" in out  # a mention of a slide isn't a slide heading
    assert "## Measurement (slide 2)\n\n- b\n- c\n\n" in out and "Summary\n\n- The whole lecture.\n\n##" in out


def test_a_style_without_a_summary_gets_one_and_nothing_a_part_said_is_lost(monkeypatch):
    out = _parts(monkeypatch, "## Summary\nOnly a break in this part.", "## Answer\n- 42\n## A heading of its own\n- kept",
                 "Just a loose line.", template="worked")
    assert _headings(out) == ["## Summary", "## Answer", "## A heading of its own", "## Other points"]
    assert "## Other points\n\nOnly a break in this part.\n\nJust a loose line." in out


def test_each_part_gets_only_what_was_typed_during_it_and_no_typed_line_is_lost(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "SETTINGS_FILE", tmp_path / "settings.json")
    sess = store.Session.create("ACC201", root=tmp_path)
    # 750 lines of 10 words (the speaker's name counts), one every 4 s: parts begin at 0, 1000 s and 2000 s
    sess.segments = [{"t0": i * 4.0, "t1": i * 4.0 + 4, "text": "word " * 8, "source": "Mic", "speaker": "Speaker 1"} for i in range(750)]
    sess.save()
    typed = ["[00:30] ask about the budget", "[16:38] last thing before the break", "[16:40] second part opens here",
             "[45:00] this one the AI drops", "[45:10] ROU", "no time on this line", "[1:00:00] typed after the end"]
    sess.write_text("my_notes.md", "\n".join(typed))
    prompts = []

    def fake(model, prompt, **kw):
        prompts.append(prompt)
        if "overall summary" in prompt:
            return "- All about leases, ROU assets too."
        got = [t.split("] ")[1] for t in typed if t.startswith("[") and t.split("] ")[1] in prompt]
        return "## Key points\n" + "\n".join(f"- **{t.capitalize()}**." for t in got if "drops" not in t and t != "ROU")
    monkeypatch.setattr(llm, "generate", fake)
    monkeypatch.setattr(llm, "check_model", lambda m: None)
    app = state.AppState()
    app.settings["auto_chapters"] = False
    job = app.make_notes(sess.folder.name)
    for _ in range(200):
        if job["done"]:
            break
        time.sleep(0.05)
    assert job["done"] and not job["error"], job

    where = {t: [n for n, p in enumerate(prompts[:3]) if t.split("] ")[-1] in p] for t in typed}
    assert list(where.values()) == [[0], [0], [1], [2], [2], [], [2]] and len(prompts) == 4
    assert not any("[00:30]" in p for p in prompts)  # the AI never sees the stamps
    notes = sess.read_text("notes.md")
    main, own = notes.split("## Your own notes")
    assert own.strip().splitlines() == ["this one the AI drops", "ROU", "no time on this line"]  # "ROU" in a sentence isn't the typed line
    for t in ("Ask about the budget", "Last thing before the break", "Second part opens here", "Typed after the end"):
        assert main.count(t) == 1
    assert "Summary" in main and "## Part" not in notes and "# Part" not in notes


def test_without_timestamps_typed_notes_are_added_once_at_the_end(monkeypatch):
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


def test_the_same_bullet_under_another_sub_heading_or_label_is_kept(monkeypatch):
    first = ("## Key points\n### Finance lease\n- Recognise an asset.\n- Recognise an asset.\n### Operating lease\n- Recognise an asset.\n"
             "**Lessor**\n- Recognise an asset.\nYear 1:\n- Interest 3,000\nYear 2:\n- Interest 3,000")
    second = "## Key points\n### Finance lease\n- recognise an asset\n- A new point.\n### Lessee\n- Recognise an asset."
    out = _parts(monkeypatch, first, second)
    assert out.count("Recognise an asset.") == 5 and "recognise an asset\n" not in out + "\n"  # only the repeat of part 1 goes
    assert out.count("- Interest 3,000") == 2 and "- A new point." in out
