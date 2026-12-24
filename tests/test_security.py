"""Security guards: downloads are checked, archives can't escape their folder, notes can't be reached by a crafted id,
and other websites can't talk to the local server. No network, microphone or models needed."""
import hashlib
import io
import json
import sys
import tarfile
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fakes
from lt import diarize, updater, web


class _Resp(io.BytesIO):
    headers = {}

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


def _fake_download(monkeypatch, payload):
    monkeypatch.setattr(updater, "_urlopen", lambda url, timeout=20, tries=4: _Resp(payload))  # what diarize._download opens addresses with


def test_download_with_wrong_checksum_is_refused_and_removed(tmp_path, monkeypatch):
    _fake_download(monkeypatch, b"not the real model")
    dest = tmp_path / "m.onnx"
    with pytest.raises(RuntimeError, match="didn't match"):
        diarize._download("https://x", dest, lambda m: None, sha256="0" * 64)
    assert not dest.exists() and not list(tmp_path.glob("*.part"))


def test_download_with_right_checksum_is_kept(tmp_path, monkeypatch):
    data = b"real model bytes"
    _fake_download(monkeypatch, data)
    dest = tmp_path / "m.onnx"
    diarize._download("https://x", dest, lambda m: None, sha256=hashlib.sha256(data).hexdigest())
    assert dest.read_bytes() == data


def test_pinned_model_checksums_look_valid():
    for h in (diarize.SEG_SHA256, diarize.EMB_SHA256):
        assert len(h) == 64 and int(h, 16) >= 0


def _tar(path, name, data=b"x"):
    with tarfile.open(path, "w:bz2") as t:
        info = tarfile.TarInfo(name)
        info.size = len(data)
        t.addfile(info, io.BytesIO(data))


def test_model_archive_cannot_write_outside_its_folder(tmp_path):
    arc, out = tmp_path / "a.tar.bz2", tmp_path / "out"
    out.mkdir()
    _tar(arc, "../escaped.txt")
    with pytest.raises(RuntimeError, match="unsafe"):
        diarize._safe_extract(arc, out)
    assert not (tmp_path / "escaped.txt").exists()


def test_model_archive_normal_files_unpack(tmp_path):
    arc, out = tmp_path / "a.tar.bz2", tmp_path / "out"
    out.mkdir()
    _tar(arc, "folder/model.onnx", b"ok")
    diarize._safe_extract(arc, out)
    assert (out / "folder" / "model.onnx").read_bytes() == b"ok"


def test_update_zip_cannot_write_outside_the_app_folder(tmp_path, monkeypatch):
    import zipfile
    app = tmp_path / "app"
    app.mkdir()
    (app / "app.py").write_text("old")
    z = tmp_path / "u.zip"
    with zipfile.ZipFile(z, "w") as zf:
        zf.writestr("Transcriber-main/app.py", "new")
        zf.writestr("Transcriber-main/VERSION", "1.0.1")
        zf.writestr("Transcriber-main/../../evil.txt", "bad")
    monkeypatch.setattr(updater, "_urlopen", lambda url, timeout=20: open(z, "rb"))
    monkeypatch.setattr(updater.config, "app_version", lambda: "1.0.0")
    updater.apply_update(zip_url="x", app_dir=app)
    assert not (tmp_path / "evil.txt").exists() and not (tmp_path.parent / "evil.txt").exists()
    assert (app / "app.py").read_text() == "new"


@pytest.fixture
def server(tmp_path):
    fakes.install(tmp_path, pace=0.002)
    httpd, state = web.make_server()
    state.token = "tok"
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield httpd.server_address[1], state, tmp_path
    httpd.shutdown()


def _get(port, path, cookie="lt=tok", host=None):
    h = {"Cookie": cookie} if cookie else {}
    if host:
        h["Host"] = host
    try:
        with urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{port}{path}", headers=h)) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code


def test_note_ids_that_climb_out_of_the_notes_folder_are_refused(server):
    port, state, tmp = server
    (state.session.__globals__["config"].DATA_DIR.parent / "meta.json").write_text("{}")  # a decoy one folder above the notes
    for bad in ("..", ".", ".hidden"):
        assert _get(port, f"/api/session/{bad}") == 404
    assert _get(port, "/api/session/..%2f..%2fetc") == 404


def test_server_needs_the_cookie_and_the_right_host(server):
    port, _, _ = server
    assert _get(port, "/api/sessions") == 200
    assert _get(port, "/api/sessions", cookie="lt=wrong") == 401
    assert _get(port, "/api/sessions", cookie=None) == 401
    assert _get(port, "/api/sessions", host="evil.example") == 403  # DNS-rebinding style request


def test_static_files_cannot_climb_out_of_the_web_folder(server):
    port, _, _ = server
    for p in ("/../app.py", "/..%2fapp.py", "/%2e%2e/app.py", "/..%5capp.py"):
        assert _get(port, p) in (404, 401)


def test_voice_model_download_is_pinned_and_hash_checked(tmp_path):
    import hashlib, http.server, threading
    from lt import diarize, separate
    assert separate.MODEL_COMMIT in separate.MODEL_URL and "/main/" not in separate.MODEL_URL
    assert len(separate.MODEL_SHA256) == 64
    data = b"x" * 1000

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200); self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data)
        def log_message(self, *a): pass
    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_address[1]}/m.onnx"
    try:
        dest = tmp_path / "m.onnx"
        try:
            diarize._download(url, dest, lambda m: None, "the voice-separating model", sha256="0" * 64)
            assert False, "a file with the wrong fingerprint must be refused"
        except RuntimeError:
            pass
        assert not dest.exists() and not list(tmp_path.glob("*.part"))
        diarize._download(url, dest, lambda m: None, "the voice-separating model", sha256=hashlib.sha256(data).hexdigest())
        assert dest.read_bytes() == data
    finally:
        srv.shutdown()
