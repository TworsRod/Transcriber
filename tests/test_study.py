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
