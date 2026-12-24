import csv, io, json, sys, threading, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import fakes
from lt import study, web
from test_web import _call


def test_parse_handles_messy_ai_replies():
    raw = """Here are your cards:

**Q:** What is IFRS 16?
**A:** The leases standard.
It puts leases on the balance sheet.

Question 2) Define a lease liability
Answer 2) The present value of the payments.

Q: A question with no answer
Q: What is a right-of-use asset?
A: The right to use the leased item.
Q: What is IFRS 16?
A: Duplicate, but parse itself keeps it.
"""
    cards = study.parse(raw)
    assert cards[0] == {"q": "What is IFRS 16?", "a": "The leases standard. It puts leases on the balance sheet."}
    assert cards[1]["q"] == "Define a lease liability" and cards[1]["a"] == "The present value of the payments."
    assert [c["q"] for c in cards[2:]] == ["What is a right-of-use asset?", "What is IFRS 16?"]  # the answerless one is dropped
    assert study.parse("Sorry, I can't help with that.") == []


def test_make_removes_repeats_and_respects_the_cap(monkeypatch):
    monkeypatch.setattr(study.llm, "generate", lambda *a, **k: "\n".join(f"Q: Question {i % 3}\nA: Answer {i}" for i in range(30)))
    out = study.make("cards", "word " * 6000, "m")  # 4 parts, same questions each time
    assert [c["q"] for c in out] == ["Question 0", "Question 1", "Question 2"]


def test_csv_has_front_and_back_and_quotes_commas():
    out = study.to_csv({"cards": [{"q": "Debit, or credit?", "a": 'He said "debit".'}], "questions": [{"q": "Q2", "a": "A2"}]})
    assert list(csv.reader(io.StringIO(out))) == [["Debit, or credit?", 'He said "debit".'], ["Q2", "A2"]]


def test_study_endpoints(tmp_path):
    fakes.install(tmp_path, pace=0.002)
    httpd, state = web.make_server()
    state.token = "tok"
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    port = httpd.server_address[1]
    try:
        sid = json.loads(_call(port, "/api/sessions")[1])["sessions"][0]["id"]
        base = f"/api/session/{sid}/study"
        assert json.loads(_call(port, base)[1]) == {"cards": [], "questions": [], "unheard": []}
        try:
            _call(port, base + ".csv")
            assert False
        except Exception as e:
            assert e.code == 400
        for kind in ("cards", "questions"):
            _call(port, base, {"kind": kind})
            for _ in range(100):
                time.sleep(0.1)
                if json.loads(_call(port, base)[1])[kind]:
                    break
        d = json.loads(_call(port, base)[1])
        assert len(d["cards"]) == 2 and len(d["questions"]) == 1
        status, data = _call(port, base + ".csv")
        assert status == 200 and len(list(csv.reader(io.StringIO(data.decode())))) == 3
        try:
            _call(port, base, {"kind": "nonsense"})
            assert False
        except Exception as e:
            assert e.code == 400
    finally:
        httpd.shutdown()


def test_typed_points_are_found_and_hidden_from_the_ai():
    from lt import store
    text = "[05:12] Lessee records an asset\n[1:02:03]  Second point\nno stamp here\n[07:00]\n  [00:09] Indented"
    assert store.parse_points(text) == [{"t": 312, "text": "Lessee records an asset"}, {"t": 3723, "text": "Second point"}, {"t": 9, "text": "Indented"}]
    assert store.strip_points(text) == "Lessee records an asset\nSecond point\nno stamp here\n\nIndented"
    assert store.parse_points("") == [] and store.strip_points(None) == ""


def test_session_returns_points_and_notes_prompt_has_no_stamps(tmp_path):
    fakes.install(tmp_path, pace=0.002)
    httpd, state = web.make_server()
    state.token = "tok"
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    port = httpd.server_address[1]
    seen = []
    real = fakes.fake_generate
    web.llm.generate = lambda model, prompt, **k: (seen.append(prompt), real(model, prompt, **k))[1]
    try:
        sid = json.loads(_call(port, "/api/sessions")[1])["sessions"][0]["id"]
        _call(port, f"/api/session/{sid}/mynotes", {"text": "[00:14] Liability is the present value\n[00:30] Chapter seven is due"})
        d = json.loads(_call(port, f"/api/session/{sid}")[1])
        assert [p["t"] for p in d["points"]] == [14, 30]
        _call(port, f"/api/session/{sid}/make-notes", {})
        for _ in range(100):
            time.sleep(0.1)
            if any("Liability is the present value" in p for p in seen):
                break
        mine = [p for p in seen if "Liability is the present value" in p][0]
        assert "[00:14]" not in mine and "Chapter seven is due" in mine
    finally:
        httpd.shutdown()


def _wait_job_done(port, kind):
    for _ in range(150):
        time.sleep(0.1)
        if all(j["done"] for j in json.loads(_call(port, "/api/jobs")[1])["jobs"] if j["kind"] == kind):
            return


def test_saved_prompts_run_on_a_note_and_a_module(tmp_path):
    from lt import prompts
    fakes.install(tmp_path, pace=0.002)
    httpd, state = web.make_server()
    state.token = "tok"
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    port = httpd.server_address[1]
    try:
        # starter examples until the student changes them; blank and extra entries are tidied away
        assert [r["id"] for r in json.loads(_call(port, "/api/prompts")[1])["recipes"]] == ["revision-pack", "formulas", "glossary"]
        saved = json.loads(_call(port, "/api/prompts/recipes", {"recipes": [
            {"id": "mine", "name": "Exam traps", "prompt": "List the traps."}, {"name": "", "prompt": "x"}, {"id": "../x", "name": "B", "prompt": "y"}, "junk"]})[1])["recipes"]
        assert [r["name"] for r in saved] == ["Exam traps", "B"] and saved[0]["id"] == "mine" and saved[1]["id"] != "../x"
        assert (tmp_path / "prompts.json").exists()
        sessions = json.loads(_call(port, "/api/sessions")[1])["sessions"]
        sid = next(s["id"] for s in sessions if s["module"] == "ACC201")
        _call(port, f"/api/session/{sid}/recipe", {"id": "mine"})
        _wait_job_done(port, "recipe")
        res = json.loads(_call(port, f"/api/results?note={sid}")[1])["results"]
        assert len(res) == 1 and res[0]["recipe"] == "Exam traps" and "present value" in res[0]["text"]
        # a module with two notes: each is run, then merged into one saved result
        _call(port, "/api/modules/ACC201/recipe", {"id": "mine"})
        _wait_job_done(port, "recipe")
        mod = json.loads(_call(port, "/api/results?module=ACC201")[1])["results"]
        assert len(mod) == 1 and "Merged" in mod[0]["text"]
        try:
            _call(port, "/api/modules/Nothing/recipe", {"id": "mine"})
            assert False
        except Exception as e:
            assert e.code == 400
        try:
            _call(port, f"/api/session/{sid}/recipe", {"id": "gone"})
            assert False
        except Exception as e:
            assert e.code == 404
        # delete, and refuse anything that isn't a result id
        _call(port, f"/api/results/{res[0]['id']}", method="DELETE")
        assert json.loads(_call(port, f"/api/results?note={sid}")[1])["results"] == []
        for bad in ("..%2Fsettings", "nope"):
            try:
                _call(port, f"/api/results/{bad}", method="DELETE")
                assert False
            except Exception as e:
                assert e.code == 404
    finally:
        httpd.shutdown()


def test_note_styles_can_be_changed_added_and_put_back(tmp_path):
    from lt import llm, prompts
    fakes.install(tmp_path, pace=0.002)
    b = llm.TEMPLATES
    assert {"worked", "case"} <= set(b)
    assert [c["builtin"] for c in prompts.template_cards(b)].count(True) == len(b)
    # change a built-in style, and add one of our own (bullets and blank lines in the list are tidied away)
    prompts.save_template("lecture", "Lecture", ["Summary", "Exam traps"], b)
    mine = prompts.save_template("", "Audit planning", "## Risks\n- Materiality\n\n  Procedures  \n", b)
    assert mine == "audit-planning" and prompts.save_template("", "Audit planning", "x", b).startswith("audit-planning-")
    cards = {c["id"]: c for c in prompts.template_cards(b)}
    assert cards["lecture"]["edited"] and cards["lecture"]["sections"] == ["Summary", "Exam traps"]
    assert cards[mine]["sections"] == ["Risks", "Materiality", "Procedures"] and not cards[mine]["builtin"]
    # the notes prompt uses the changed headings
    seen = []
    llm.generate = lambda model, prompt, **k: seen.append(prompt) or "ok"
    llm.make_notes("word " * 50, "m", template="lecture")
    llm.make_notes("word " * 50, "m", template=mine)
    llm.make_notes("word " * 50, "m", template="deleted-style")  # an unknown style falls back to Lecture
    assert "## Exam traps" in seen[0] and "## Procedures" in seen[1] and "## Exam traps" in seen[2]
    # put back / delete
    prompts.delete_template("lecture", b)
    assert llm.templates()["lecture"] == llm.TEMPLATES["lecture"]
    prompts.delete_template(mine, b)
    assert mine not in llm.templates()
    for bad in (lambda: prompts.delete_template("lecture", b), lambda: prompts.save_template("", "", "x", b), lambda: prompts.save_template("", "N", " \n", b)):
        try:
            bad()
            assert False
        except ValueError:
            pass


def test_note_styles_over_the_web(tmp_path):
    fakes.install(tmp_path, pace=0.002)
    httpd, state = web.make_server()
    state.token = "tok"
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    port = httpd.server_address[1]
    try:
        r = json.loads(_call(port, "/api/prompts/templates", {"name": "Case study 2", "sections": "Facts\nIssue"})[1])
        assert r["id"] == "case-study-2" and r["id"] in json.loads(_call(port, "/api/state")[1])["templates"]
        sid = json.loads(_call(port, "/api/sessions")[1])["sessions"][0]["id"]
        _call(port, f"/api/session/{sid}/meta", {"template": r["id"]})
        assert json.loads(_call(port, f"/api/session/{sid}")[1])["meta"]["template"] == "case-study-2"
        _call(port, f"/api/prompts/templates/{r['id']}", method="DELETE")
        try:
            _call(port, "/api/prompts/templates", {"name": "", "sections": ""})
            assert False
        except Exception as e:
            assert e.code == 400
    finally:
        httpd.shutdown()
