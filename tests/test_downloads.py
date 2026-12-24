"""Every download shows the same pop-up: what it is, about how big, how far along, then ready or a plain error."""
import hashlib, http.server, json, sys, threading, types
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import pytest
from lt import diarize, downloads, engine, web


@pytest.fixture
def events():
    got = []
    downloads.set_sink(lambda t, **d: got.append(d) if t == "download" else None)
    yield got
    downloads.set_sink(lambda *a, **k: None)


def test_track_reports_start_done_and_failure(events):
    with downloads.track("the thing", "5 MB") as d:
        d.update(pct=50, note="half")
    assert [e["state"] for e in events][0] == "running" and events[-1]["state"] == "done" and events[-1]["pct"] == 100
    with pytest.raises(RuntimeError):
        with downloads.track("the other", failed_text="Check your internet."):
            raise RuntimeError("raw boom")
    assert events[-1]["state"] == "failed" and events[-1]["error"] == "Check your internet."
    assert any(x["label"] == "the other" for x in downloads.active())  # a failure stays until dismissed
    downloads.dismiss(events[-1]["id"])
    assert not any(x["label"] == "the other" for x in downloads.active())


def test_folder_progress_ignores_links_and_reports_percent(tmp_path, events):
    (tmp_path / "blobs").mkdir()
    (tmp_path / "blobs" / "a").write_bytes(b"x" * 1000)
    (tmp_path / "snap").mkdir()
    (tmp_path / "snap" / "a").symlink_to(tmp_path / "blobs" / "a")
    assert downloads.folder_bytes(tmp_path) == 1000
    assert downloads.fmt_size(1.6 * 2 ** 30) == "1.6 GB" and downloads.fmt_size(3_000_000) == "3 MB"


def test_first_speech_model_download_shows_popup_with_size(monkeypatch, events):
    fake = types.ModuleType("faster_whisper")
    fake.WhisperModel = lambda name, **o: (_ for _ in ()).throw(OSError("no internet"))
    monkeypatch.setitem(sys.modules, "faster_whisper", fake)
    with pytest.raises(OSError):
        engine._download_model("turbo", {})
    assert events[0]["label"] == "the speech model (turbo)" and events[0]["size"] == "1.6 GB"
    assert events[-1]["state"] == "failed" and "internet" in events[-1]["error"]
    fake.WhisperModel = lambda name, **o: "model"
    assert engine._download_model("small", {}) == "model" and events[-1]["state"] == "done" and events[-1]["size"] == "485 MB"


def _serve(body):
    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
        def log_message(self, *a): pass
    s = http.server.HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    return s


def test_file_download_shows_size_progress_and_refuses_a_bad_file(tmp_path, events):
    body = b"y" * 3_000_000
    s = _serve(body)
    try:
        url = f"http://127.0.0.1:{s.server_address[1]}/m"
        diarize._download(url, tmp_path / "m.onnx", lambda m: None, "the speaker model", hashlib.sha256(body).hexdigest())
        assert events[0]["label"] == "the speaker model" and events[-1]["state"] == "done" and (tmp_path / "m.onnx").exists()
        assert any(e["pct"] == 100 or e["size"] == "3 MB" for e in events)
        with pytest.raises(RuntimeError):
            diarize._download(url, tmp_path / "bad.onnx", lambda m: None, "the speaker model", "0" * 64)
        assert events[-1]["state"] == "failed" and not (tmp_path / "bad.onnx").exists()
    finally:
        s.shutdown()


def test_pip_downloads_show_popup_but_removals_do_not(events, monkeypatch):
    from lt import gpu

    class FakePip:
        returncode = 0
        stdout = ["Collecting segno", "Downloading segno-1.6.whl (90 kB)"]
        def __init__(self, *a, **k): pass
        def wait(self): pass
    monkeypatch.setattr(gpu.subprocess, "Popen", FakePip)
    assert gpu._pip_run(["install", "segno"], lambda m: None, "Test add-on:", "about 3 MB")
    assert events[0]["label"] == "Test add-on" and events[0]["size"] == "about 3 MB" and events[-1]["state"] == "done"
    n = len(events)
    gpu._pip_run(["uninstall", "-y", "segno"], lambda m: None, "Removing:")
    assert len(events) == n
    FakePip.returncode = 1
    assert not gpu._pip_run(["install", "segno"], lambda m: None, "Test add-on:", "about 3 MB")
    assert events[-1]["state"] == "failed" and "internet" in events[-1]["error"]


def test_window_can_ask_for_running_and_failed_downloads(tmp_path):
    import fakes
    fakes.install(tmp_path, pace=0.002)
    state = web.AppState()
    d = downloads.Download("the test file", "2 MB")
    assert any(x["id"] == d.id for x in downloads.active())
    d.fail("nope")
    d.done()
    assert not any(x["id"] == d.id for x in downloads.active())


def test_model_files_are_fetched_with_the_updaters_certificate_fallbacks(tmp_path, events, monkeypatch):
    # python.org Python on a Mac has no root certificates: a plain urlopen fails there, the updater's helper tries other lists
    import io
    from lt import updater
    asked = []

    class Resp(io.BytesIO):
        headers = {"Content-Length": "3"}
    monkeypatch.setattr(updater, "_urlopen", lambda url, timeout=20, tries=4: (asked.append(url), Resp(b"abc"))[1])
    diarize._download("https://github.com/x/model.onnx", tmp_path / "m.onnx", lambda m: None, "the speaker model")
    assert asked == ["https://github.com/x/model.onnx"] and (tmp_path / "m.onnx").read_bytes() == b"abc"
