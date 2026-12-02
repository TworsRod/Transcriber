import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import fakes
from lt import extras, llm, offline


def _rows(s):
    return {r["key"]: r for r in offline.check(s)}


def test_check_lists_what_is_missing_and_fix_downloads_only_that(tmp_path, monkeypatch):
    fakes.install(tmp_path)
    got = []
    monkeypatch.setattr(offline, "speech_ready", lambda name: False)
    monkeypatch.setattr(llm, "models", lambda: ["llama3.2:3b"])
    monkeypatch.setattr(extras, "have", lambda f: f == "pdf")
    monkeypatch.setattr(offline, "_fix_one", lambda key, progress: got.append(key))
    s = {"whisper_model": "small", "notes_model": "llama3.2:3b", "live_speakers": True, "auto_separate": False}
    rows = _rows(s)
    assert rows["speech:small"]["ok"] is False and rows["speech:small"]["need"]
    assert rows["notes:llama3.2:3b"]["ok"] is True
    assert rows["extra:speakers"]["need"] and not rows["extra:speakers"]["ok"]
    assert rows["extra:separate"]["need"] is False      # switched off: optional, not demanded
    assert rows["extra:pdf"]["ok"] is True
    offline.fix(s, None)   # everything needed, nothing optional
    assert "speech:small" in got and "extra:speakers" in got and "speakermodels" in got
    assert "extra:separate" not in got and "extra:docx" not in got and "sepmodel" not in got
    got.clear()
    offline.fix(s, ["extra:docx", "../../etc/passwd"])   # one optional row; an unknown key is ignored
    assert got == ["extra:docx"]


def test_ollama_not_running_is_reported_not_fixable(tmp_path, monkeypatch):
    fakes.install(tmp_path)
    def down():
        raise llm.OllamaError("down")
    monkeypatch.setattr(llm, "models", down)
    monkeypatch.setattr(offline, "speech_ready", lambda name: True)
    r = _rows({"whisper_model": "small"})["ollama"]
    assert not r["ok"] and not r["fixable"] and "Ollama" in r["note"]


def test_failed_download_is_named_but_others_still_run(tmp_path, monkeypatch):
    fakes.install(tmp_path)
    monkeypatch.setattr(offline, "speech_ready", lambda name: False)
    monkeypatch.setattr(llm, "models", lambda: [])
    ran = []
    def one(key, progress):
        ran.append(key)
        if key.startswith("speech"):
            raise OSError("no internet")
    monkeypatch.setattr(offline, "_fix_one", one)
    try:
        offline.fix({"whisper_model": "small", "notes_model": "llama3.2:3b"}, None)
        assert False
    except RuntimeError as e:
        assert "Speech model" in str(e)
    assert "notes:llama3.2:3b" in ran


def test_offline_api(tmp_path, monkeypatch):
    import json, threading, urllib.request
    from lt import web
    fakes.install(tmp_path)
    monkeypatch.setattr(offline, "speech_ready", lambda name: True)
    httpd, state = web.make_server()
    state.token = "tok"
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        req = urllib.request.Request(f"http://127.0.0.1:{httpd.server_address[1]}/api/offline", headers={"Cookie": "lt=tok"})
        rows = json.load(urllib.request.urlopen(req))["rows"]
        assert any(r["key"].startswith("speech:") and r["ok"] for r in rows)
    finally:
        httpd.shutdown()
