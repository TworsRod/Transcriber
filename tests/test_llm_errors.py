"""The AI helper (Ollama) failing in all the ways it really fails: the notes must never be replaced by half an answer."""
import http.client
import json
import sys
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fakes
from fake_ollama import FakeOllama
from lt import config, llm, store, web

REAL_GENERATE = llm.generate  # captured before any test swaps in the fake


@pytest.fixture
def ollama(monkeypatch):
    f = FakeOllama()
    monkeypatch.setattr(config, "OLLAMA_URL", f.url)
    monkeypatch.setattr(llm, "generate", REAL_GENERATE)
    monkeypatch.setattr(llm, "_send_think", True)
    yield f
    f.close()


def test_a_good_answer_comes_back_whole_and_thinking_is_switched_off(ollama):
    assert llm.generate("ok", "hi") == "Good notes."
    assert ollama.seen[0]["think"] is False


@pytest.mark.parametrize("mode, words", [
    ("first_error", "while running the model"),
    ("midstream_error", "while running the model"),   # three good words, then Ollama gives up
    ("truncated", "stopped before it finished"),      # the connection just ends: not a finished answer
    ("http500", "5.9 GiB"),                           # Ollama's own reason, not "HTTP Error 500"
    ("hangup", "stopped answering"),
    ("garbage", "stopped answering"),
    ("thinking_only", "came back with nothing"),
])
def test_a_failed_or_cut_off_answer_is_an_error_in_plain_words(ollama, mode, words):
    with pytest.raises(llm.OllamaError) as e:
        llm.generate(mode, "hi")
    assert words in str(e.value)


def test_ollama_not_running_is_said_plainly(monkeypatch):
    monkeypatch.setattr(llm, "generate", REAL_GENERATE)
    monkeypatch.setattr(config, "OLLAMA_URL", "http://127.0.0.1:1")
    with pytest.raises(llm.OllamaError, match="isn't running"):
        llm.generate("ok", "hi")


def test_an_old_ollama_that_refuses_the_think_switch_still_works(ollama):
    assert llm.generate("rejects_think", "hi") == "Good notes."
    assert "think" not in ollama.seen[-1] and llm._send_think is False
    assert llm.generate("rejects_think", "again") == "Good notes."  # remembered: no second refusal
    assert len(ollama.seen) == 3


def test_stopping_part_way_is_not_an_error(ollama):
    assert llm.generate("ok", "hi", should_cancel=lambda: True) == ""


# ---- notes: a failure must leave the old notes alone and say why
@pytest.fixture
def app(tmp_path, ollama):
    fakes.install(tmp_path, pace=0.002)
    llm.generate = REAL_GENERATE  # install() put the fake back
    httpd, state = web.make_server()
    state.token = "tok"
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield httpd.server_address[1], state, tmp_path
    httpd.shutdown()


def _post(port, path, body):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
    c.request("POST", path, json.dumps(body), {"Cookie": "lt=tok"})
    r = c.getresponse()
    return r.status, json.loads(r.read() or b"{}")


def _with_notes(tmp):
    return next(s.folder for s in store.list_sessions(tmp) if (s.folder / "notes.md").exists())


def _wait_job(state, job):
    for _ in range(200):
        if state.jobs[job["id"]]["done"]:
            return state.jobs[job["id"]]
        time.sleep(0.05)
    raise AssertionError("job never finished")


@pytest.mark.parametrize("mode", ["midstream_error", "first_error", "truncated", "thinking_only"])
def test_notes_are_not_overwritten_when_the_ai_fails(app, mode):
    port, state, tmp = app
    folder = _with_notes(tmp)
    before = (folder / "notes.md").read_text(encoding="utf-8")
    state.settings["notes_model"] = mode
    job = _wait_job(state, state.make_notes(folder.name))
    assert job["error"], job
    assert (folder / "notes.md").read_text(encoding="utf-8") == before


def test_notes_work_with_a_healthy_ai(app):
    port, state, tmp = app
    folder = _with_notes(tmp)
    state.settings["notes_model"] = "ok"
    job = _wait_job(state, state.make_notes(folder.name))
    assert not job["error"] and (folder / "notes.md").read_text(encoding="utf-8").startswith("Good notes.")


# ---- the routes that ask the AI straight from the page
def test_ask_with_ollama_closed_says_so_instead_of_blaming_the_app(app, monkeypatch):
    port, state, _ = app
    monkeypatch.setattr(config, "OLLAMA_URL", "http://127.0.0.1:1")
    status, body = _post(port, "/api/ask", {"question": "What is a lease liability?"})
    assert status == 503 and "Ollama isn't running" in body["error"]


def test_ask_when_ollama_hangs_up_still_answers_the_page(app, monkeypatch):
    port, state, _ = app
    state.settings["notes_model"] = "hangup"
    status, body = _post(port, "/api/ask", {"question": "What is a lease liability?"})
    assert status == 503 and "stopped answering" in body["error"]
