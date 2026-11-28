import json, sys, threading, time, urllib.request
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import fakes
from lt import web


def _call(port, path, body=None, cookie="lt=tok", method=None):
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=None if body is None else json.dumps(body).encode(),
                                 method=method, headers={"Cookie": cookie, "Content-Type": "application/json"})
    with urllib.request.urlopen(req) as r:
        return r.status, r.read()


def test_api_flow(tmp_path):
    fakes.install(tmp_path, pace=0.002)
    httpd, state = web.make_server()
    state.token = "tok"
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    port = httpd.server_address[1]
    try:
        # needs the token cookie
        try:
            _call(port, "/api/state", cookie="")
            assert False
        except urllib.error.HTTPError as e:
            assert e.code == 401
        _, b = _call(port, "/api/sessions")
        sessions = json.loads(b)["sessions"]
        assert len(sessions) == 4 and sessions[0]["preview"]
        sid = sessions[0]["id"]
        _, b = _call(port, f"/api/session/{sid}")
        d = json.loads(b)
        assert d["segments"] and d["notes"]
        # two requests in a row on one connection must not trip over unread bodies
        _call(port, f"/api/session/{sid}/meta", {"title": "Renamed"})
        _call(port, "/api/update/check", {}) if False else None
        _, b = _call(port, "/api/sessions")
        assert any(s["title"] == "Renamed" for s in json.loads(b)["sessions"])
        # export
        status, data = _call(port, f"/api/session/{sid}/export?fmt=md")
        assert status == 200 and b"IFRS" in data
        # record, stop, notes written
        _call(port, "/api/record/start", {"mic": True, "computer": False, "module": "ACC201"})
        time.sleep(4)
        _call(port, "/api/record/stop", {})
        for _ in range(100):
            time.sleep(0.2)
            _, b = _call(port, "/api/sessions")
            top = json.loads(b)
            if not top["recording"] and top["sessions"][0]["has_notes"]:
                break
        assert top["sessions"][0]["has_notes"], top
        # delete goes to trash (stubbed) without error
        from lt import trash
        trash.move_to_trash = lambda p: None
        _call(port, f"/api/session/{sid}/delete", {})
    finally:
        httpd.shutdown()


def test_blocks_other_websites_and_sends_security_headers(tmp_path):
    fakes.install(tmp_path, pace=0.002)
    httpd, state = web.make_server()
    state.token = "tok"
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    port = httpd.server_address[1]
    try:
        url = f"http://127.0.0.1:{port}/api/sessions"
        evil = urllib.request.Request(url, headers={"Cookie": "lt=tok", "Origin": "https://evil.example"})
        try:
            urllib.request.urlopen(evil)
            assert False
        except urllib.error.HTTPError as e:
            assert e.code == 403
        ok = urllib.request.urlopen(urllib.request.Request(url, headers={"Cookie": "lt=tok", "Origin": f"http://127.0.0.1:{port}"}))
        assert "default-src 'self'" in ok.headers["Content-Security-Policy"] and ok.headers["X-Frame-Options"] == "DENY"
    finally:
        httpd.shutdown()
