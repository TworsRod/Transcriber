"""Hardening from the bug and exploit sweep: each test pins down something that used to go wrong."""
import http.client
import json
import sys
import threading
import time
import zipfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fakes
from lt import config, store, updater, web


@pytest.fixture
def server(tmp_path):
    fakes.install(tmp_path, pace=0.002)
    httpd, state = web.make_server()
    state.token = "tok"
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield httpd.server_address[1], state, tmp_path
    httpd.shutdown()


def _req(port, method, path, body=None, headers=None, raw=None):
    """One request with full control of the headers. Returns (status, body bytes)."""
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    h = {"Cookie": "lt=tok"}
    h.update(headers or {})
    data = raw if raw is not None else (None if body is None else json.dumps(body))
    c.request(method, path, body=data, headers=h)
    r = c.getresponse()
    out = r.read()
    c.close()
    return r.status, out


# ---- the page on another port of this computer must not be able to use the app's cookie
def test_another_local_port_cannot_make_requests_with_our_cookie(server):
    port, state, _ = server
    plain = {"Content-Type": "text/plain"}  # a "simple" cross-site request: no preflight, the cookie still rides along
    for origin in ("http://127.0.0.1:9999", "http://localhost:9999", "http://localhost:%d" % port):
        st, _ = _req(port, "POST", "/api/settings", {"template": "meeting"}, dict(plain, Origin=origin))
        assert st == 403, origin
    assert state.settings["template"] != "meeting"
    for site in ("same-site", "cross-site"):
        assert _req(port, "POST", "/api/settings", {"template": "meeting"}, {"Sec-Fetch-Site": site})[0] == 403
    assert _req(port, "GET", "/api/sessions", headers={"Sec-Fetch-Site": "cross-site"})[0] == 403


def test_the_app_window_itself_still_works(server):
    port, state, _ = server
    same = {"Origin": f"http://127.0.0.1:{port}", "Sec-Fetch-Site": "same-origin"}
    assert _req(port, "POST", "/api/settings", {"template": "meeting"}, same)[0] == 200
    assert state.settings["template"] == "meeting"
    assert _req(port, "GET", "/api/sessions", headers={"Sec-Fetch-Site": "none"})[0] == 200  # typed into the address bar
    assert _req(port, "GET", "/api/sessions", headers={"Origin": f"http://localhost:{port}", "Host": f"localhost:{port}"})[0] == 200


def test_odd_characters_in_the_key_are_a_clean_refusal(server):
    port, _, _ = server
    assert _req(port, "GET", "/api/sessions", headers={"Cookie": "lt=caf\xe9"})[0] == 401
    st, _ = _req(port, "GET", "/?t=caf%C3%A9", headers={"Cookie": ""})
    assert st == 401


# ---- a request body that is not a JSON object is the sender's mistake, not a crash
@pytest.mark.parametrize("raw", ["[]", '"text"', "5", "null", "true"])
def test_json_body_that_is_not_an_object_is_a_400(server, raw):
    port, _, _ = server
    for path in ("/api/settings", "/api/ask", "/api/record/module", "/api/wipe"):
        assert _req(port, "POST", path, raw=raw)[0] == 400, path


# ---- settings must keep their type, or one bad request can break every later start
def test_settings_with_the_wrong_type_are_refused_and_not_saved(server):
    port, state, tmp = server
    for bad in ({"live_notes_min": "abc"}, {"language": ["English"]}, {"tray": "yes"}, {"glossary": "x" * 200_000}):
        assert _req(port, "POST", "/api/settings", bad)[0] == 400, bad
    assert state.settings["live_notes_min"] == 0 and state.settings["language"] == "English"
    assert _req(port, "POST", "/api/settings", {"live_notes_min": 5, "tray": False})[0] == 200
    assert json.loads((tmp / "settings.json").read_text())["live_notes_min"] == 5


# ---- a power cut in the middle of a save must never leave a half-written file
def _cut_power_when_writing(monkeypatch, name):
    real = Path.write_text

    def flaky(self, data, *a, **k):
        if self.name.startswith(name):  # the file itself, or the temporary copy a safe writer uses first
            real(self, data[: len(data) // 2], *a, **k)
            raise OSError("power cut")
        return real(self, data, *a, **k)
    monkeypatch.setattr(Path, "write_text", flaky)


def test_notes_file_survives_a_crash_while_saving(tmp_path, monkeypatch):
    s = store.Session.create(module="ACC", title="t", root=tmp_path)
    s.write_text("notes.md", "the good old notes " * 20)
    _cut_power_when_writing(monkeypatch, "notes.md")
    with pytest.raises(OSError):
        s.write_text("notes.md", "brand new notes " * 20)
    monkeypatch.undo()
    assert s.read_text("notes.md") == "the good old notes " * 20
    assert not list(s.folder.glob("*.tmp"))


def test_settings_file_survives_a_crash_while_saving(tmp_path, monkeypatch):
    fakes.install(tmp_path)
    s = config.load_settings()
    s["language"] = "French"
    config.save_settings(s)
    good = (tmp_path / "settings.json").read_text()
    _cut_power_when_writing(monkeypatch, "settings.json")
    s["language"] = "German"
    config.save_settings(s)  # must not raise: a failed settings save is never worth a crash
    monkeypatch.undo()
    assert (tmp_path / "settings.json").read_text() == good
    assert config.load_settings()["language"] == "French"


# ---- recording can always be started again after a start that failed
def test_a_failed_start_does_not_leave_the_app_stuck(server, monkeypatch):
    port, state, _ = server
    from lt import engine

    class Boom(Exception):
        pass

    def boom(*a, **k):
        raise Boom("engine would not even build")
    real = engine.Engine
    monkeypatch.setattr(engine, "Engine", boom)
    st, _ = _req(port, "POST", "/api/record/start", {"mic": True, "computer": False})
    assert st >= 400
    assert state.rec is None and not state.starting
    monkeypatch.setattr(engine, "Engine", real)
    assert _req(port, "POST", "/api/record/start", {"mic": True, "computer": False})[0] == 200
    time.sleep(0.5)
    assert _req(port, "POST", "/api/record/stop", {})[0] == 200


# ---- an update that dies half way must still be undoable
def _update_zip(path, files):
    with zipfile.ZipFile(path, "w") as zf:
        for name, text in files.items():
            zf.writestr(f"Transcriber-main/{name}", text)


def test_a_bad_download_keeps_the_previous_way_back(tmp_path, monkeypatch):
    app = tmp_path / "app"
    (app / ".previous").mkdir(parents=True)
    (app / ".previous" / "manifest.json").write_text(json.dumps({"version": "0.9.0", "created": [], "replaced": []}))
    (app / "app.py").write_text("old app")
    z = tmp_path / "bad.zip"
    with zipfile.ZipFile(z, "w") as zf:
        zf.writestr("Transcriber-main/README.md", "not the app")
    monkeypatch.setattr(updater, "_urlopen", lambda url, timeout=20: open(z, "rb"))
    with pytest.raises(RuntimeError):
        updater.apply_update(zip_url="x", app_dir=app)
    assert updater.rollback_info(app) == "0.9.0"


# ---- an upload that stops half way is not a finished file
def test_a_cut_off_upload_creates_no_note(server):
    port, state, _ = server
    before = len(store.list_metas())
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    c.putrequest("POST", "/api/import?kind=text&name=cut.txt")
    c.putheader("Cookie", "lt=tok")
    c.putheader("Content-Length", "100000")
    c.endheaders()
    c.send(b"only a few words arrived before the connection dropped. " * 3)
    c.sock.shutdown(1)  # the sender goes away without finishing
    try:
        c.getresponse().read()
    except Exception:
        pass
    c.close()
    time.sleep(0.5)
    assert len(store.list_metas()) == before
    assert not list((config.DATA_DIR / ".tmp").glob("*cut.txt")) if (config.DATA_DIR / ".tmp").exists() else True
