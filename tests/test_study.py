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
        assert json.loads(_call(port, base)[1]) == {"cards": [], "questions": []}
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
