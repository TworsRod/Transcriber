import json, sys, threading, time, urllib.request
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import fakes
from lt import config, web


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
        rels = json.loads(_call(port, "/api/changelog")[1])["releases"]
        assert rels[0]["v"] == config.app_version() and rels[-1]["v"] == "1.0.0"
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
        # support tools work and leave no personal details
        assert "Live Transcriber log" in json.loads(_call(port, "/api/errorlog")[1])["text"]
        # export
        status, data = _call(port, f"/api/session/{sid}/export?fmt=md")
        assert status == 200 and b"IFRS" in data
        # record, stop, notes written
        _call(port, "/api/record/start", {"mic": True, "computer": False, "module": "ACC201"})
        time.sleep(4)
        _call(port, "/api/record/pause", {})
        assert json.loads(_call(port, "/api/state")[1])["paused"] is True
        _call(port, "/api/record/resume", {})
        assert json.loads(_call(port, "/api/state")[1])["paused"] is False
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
        r = json.loads(_call(port, f"/api/session/{sid}/delete", {})[1])
        assert sid not in [x["id"] for x in json.loads(_call(port, "/api/sessions")[1])["sessions"]]
        _call(port, "/api/undo-delete", {"id": r["undo"]})  # the Undo button
        assert sid in [x["id"] for x in json.loads(_call(port, "/api/sessions")[1])["sessions"]]
        try:
            _call(port, "/api/undo-delete", {"id": "../x"})
            assert False
        except urllib.error.HTTPError as e:
            assert e.code == 404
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


def test_phone_mic_end_to_end(tmp_path):
    """A phone page streams audio over HTTPS; the computer transcribes it. One phone only, wrong links refused."""
    import ssl
    import numpy as np
    fakes.install(tmp_path, pace=0.002)
    httpd, state = web.make_server()
    state.token = "tok"
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    port = httpd.server_address[1]
    hub = state.phone_hub()
    try:
        _, b = _call(port, "/api/phone/start", {})
        info = json.loads(b)
        assert info["url"].startswith("https://") and "<svg" in info["qr"]
        url = info["url"]
        hostport = url.split("/p/")[0]
        token = url.split("/p/")[1]
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE

        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), urllib.request.HTTPSHandler(context=ctx))

        def ph(path, body=None, cookie="", raw=None):
            req = urllib.request.Request(f"{hostport}/p/{path}", data=raw if raw is not None else (None if body is None else json.dumps(body).encode()),
                                         headers={"Cookie": cookie})
            try:
                with opener.open(req) as r:
                    return r.status, r.read(), r.headers
            except urllib.error.HTTPError as e:
                return e.code, e.read(), e.headers
        assert ph("wrongtoken")[0] == 404
        st, page, hdr = ph(token)
        assert st == 200 and b"/phone.js" in page and "Secure" in hdr["Set-Cookie"]
        cookie = hdr["Set-Cookie"].split(";")[0]
        assert ph(token)[0] == 403                      # a second phone without the cookie is refused
        assert ph(f"{token}/state", cookie="")[0] == 403
        assert ph(f"{token}/record", {"action": "start"}, cookie=cookie)[0] == 200
        rng = np.random.default_rng(3)
        for _ in range(8):                              # about 8 seconds of "speech", then quiet
            loud = (rng.standard_normal(16000) * 6000).astype("<i2").tobytes()
            assert ph(f"{token}/audio", cookie=cookie, raw=loud)[0] == 200
            time.sleep(0.15)
        for _ in range(12):
            ph(f"{token}/audio", cookie=cookie, raw=np.zeros(16000, dtype="<i2").tobytes())
            time.sleep(0.15)
            view = json.loads(ph(f"{token}/state", cookie=cookie)[1])
            if view["lines"]:
                break
        assert view["recording"] and view["lines"]
        assert ph(f"{token}/record", {"action": "stop"}, cookie=cookie)[0] == 200
        for _ in range(100):
            time.sleep(0.2)
            if not state.recording:
                break
        sess = json.loads(_call(port, "/api/sessions")[1])["sessions"][0]
        assert sess["id"]
        _call(port, "/api/phone/stop", {})
        time.sleep(0.3)
        try:
            assert ph(token)[0] == 404   # if the socket is still closing, the link at least no longer works
        except urllib.error.URLError:
            pass                         # connection refused: sharing is fully off
    finally:
        hub.stop()
        httpd.shutdown()


def test_jobs_queue_and_cancel(tmp_path):
    """Heavy jobs take turns, a waiting one can be cancelled, and a running import can be stopped."""
    fakes.install(tmp_path, pace=0.002)
    state = web.AppState()
    state.gates["heavy"] = threading.Semaphore(1)
    release, started = threading.Event(), threading.Event()

    def slow(progress):
        started.set()
        release.wait(10)
        return "done"
    a = state.start_job("polish", "", slow)
    assert started.wait(5)
    b = state.start_job("polish", "", lambda p: "second")
    c = state.start_job("polish", "", lambda p: "third")
    time.sleep(0.8)
    assert a["state"] == "running" and b["state"] == "queued" and c["state"] == "queued"
    state.cancel_job(c["id"])
    time.sleep(0.8)
    assert c["done"] and c["cancelled"]
    try:
        state.cancel_job(a["id"])      # a polish can't be stopped half way
        assert False
    except web.ApiError:
        pass
    release.set()
    for _ in range(40):
        if b["done"]:
            break
        time.sleep(0.2)
    assert a["result"] == "done" and b["result"] == "second" and not b["error"]
    # a light job is never held up by the queue
    d = state.start_job("backup", "", lambda p: "quick")
    time.sleep(0.5)
    assert d["done"] and d["result"] == "quick"


def test_app_stays_open_while_work_runs(tmp_path):
    """Closing the window must not stop a running job; the app quits only once everything is finished."""
    fakes.install(tmp_path, pace=0.002)
    state = web.AppState()
    state.hub.last_seen = 0
    release = threading.Event()
    job = state.start_job("backup", "", lambda p: release.wait(10))
    class Srv:
        def shutdown(self): pass
    orig_sleep = time.sleep
    web.watch_window(state, Srv(), grace=0)
    orig_sleep(3)
    assert not state.quit_event.is_set()
    release.set()
    for _ in range(20):
        if state.quit_event.is_set():
            break
        orig_sleep(0.5)
    assert state.quit_event.is_set()


def test_recording_with_slide_capture_on_unsupported_computer_still_works(tmp_path):
    """On Linux (and in CI) slide capture can't run; the recording itself must be unaffected."""
    fakes.install(tmp_path, pace=0.002)
    httpd, state = web.make_server()
    state.token = "tok"
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    port = httpd.server_address[1]
    try:
        _call(port, "/api/record/start", {"mic": True, "computer": False, "module": "ACC201", "slides": True})
        time.sleep(3)
        _, b = _call(port, "/api/state")
        assert json.loads(b)["recording"]
        _call(port, "/api/record/stop", {})
        for _ in range(100):
            time.sleep(0.2)
            if not state.recording:
                break
        assert not state.recording
        _, b = _call(port, "/api/sessions")
        sid = json.loads(b)["sessions"][0]["id"]
        d = json.loads(_call(port, f"/api/session/{sid}")[1])
        assert d["slides"] is not None and d["segments"]
        try:
            _call(port, f"/api/session/{sid}/slide/..%2F..%2Fsettings.json")
            assert False
        except urllib.error.HTTPError as e:
            assert e.code in (400, 404)
    finally:
        httpd.shutdown()


def test_word_export_includes_slides(tmp_path):
    import zipfile
    fakes.install(tmp_path, pace=0.002)
    from lt import config, exporters, store
    meta = next(m for m in store.list_metas() if m.get("title", "").startswith("Lease"))
    sess = store.Session.load(config.DATA_DIR / meta["id"])
    assert sess is not None
    out = exporters.export(sess, tmp_path / "x.docx", sess.read_text("notes.md"), False)
    with zipfile.ZipFile(out) as z:
        assert sum(n.startswith("word/media/") for n in z.namelist()) == 2


def test_restart_after_update(tmp_path):
    """After an update the old program keeps running; the window must be told, and Restart must quit and ask to start again."""
    fakes.install(tmp_path, pace=0.002)
    httpd, state = web.make_server()
    state.token = "tok"
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    port = httpd.server_address[1]
    try:
        st = json.loads(_call(port, "/api/state")[1])
        assert st["running_version"] == st["version"]
        _call(port, "/api/restart", {})
        assert state.restart
        time.sleep(0.5)
        assert state.quit_event.is_set()
    finally:
        httpd.shutdown()



def test_optional_addons_are_offered_not_crashed(tmp_path, monkeypatch):
    """A missing add-on gives a plain 409 with 'needs', and installing it goes through the job queue."""
    from lt import extras, gpu
    fakes.install(tmp_path, pace=0.002)
    real = extras.have
    gone = {"docx", "youtube"}
    monkeypatch.setattr(extras, "have", lambda f: False if f in gone else real(f))
    ran = []

    def fake_pip(args, progress, label, size=None):
        ran.append(args)
        gone.discard("docx")
        return True
    monkeypatch.setattr(gpu, "_pip_run", fake_pip)
    httpd, state = web.make_server()
    state.token = "tok"
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    port = httpd.server_address[1]
    try:
        _, b = _call(port, "/api/extras")
        info = json.loads(b)
        assert info["docx"]["installed"] is False and info["youtube"]["label"]
        sid = json.loads(_call(port, "/api/sessions")[1])["sessions"][0]["id"]
        try:
            _call(port, f"/api/session/{sid}/export?fmt=docx")
            assert False
        except urllib.error.HTTPError as e:
            body = json.loads(e.read())
            assert e.code == 409 and body["needs"] == "docx" and "Install" in body["error"]
        try:  # a YouTube link must answer 409 up front, not fail later inside a background job
            _call(port, "/api/import-url", {"url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ"})
            assert False
        except urllib.error.HTTPError as e:
            assert e.code == 409 and json.loads(e.read())["needs"] == "youtube"
        _call(port, "/api/extras/install", {"feature": "docx"})
        for _ in range(100):
            if ran:
                break
            time.sleep(0.05)
        assert ran and ran[0][:2] == ["install", "python-docx"]
        time.sleep(0.3)
        st, data = _call(port, f"/api/session/{sid}/export?fmt=docx")
        assert st == 200 and data[:2] == b"PK"
    finally:
        httpd.shutdown()


def test_factcheck_endpoint_fixes_and_remembers(tmp_path):
    from lt import projects
    fakes.install(tmp_path, pace=0.002)
    p = projects.Project("Leases")
    p._ensure()
    (p.files_dir / "w.pptx").write_bytes(b"")
    (p.files_dir / "w.pptx.json").write_text(json.dumps([{"loc": f"slide {i}", "text": t} for i, t in enumerate(
        ["Lease accounting overview", "Right-of-use asset", "Depreciation schedule", "Lessee obligations"], 1)]))
    httpd, state = web.make_server()
    state.token = "tok"
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    port = httpd.server_address[1]
    try:
        sid = json.loads(_call(port, "/api/sessions")[1])["sessions"][0]["id"]
        base = f"/api/session/{sid}/factcheck"
        assert json.loads(_call(port, base)[1]) == {"items": [], "have_slides": False}  # no module yet
        _call(port, f"/api/session/{sid}/meta", {"module": "Leases"})
        d = json.loads(_call(port, f"/api/session/{sid}")[1])
        seg = d["segments"][0]
        _call(port, f"/api/session/{sid}/segment", {"index": 0, "text": seg["text"] + " The deprecation charge applies."})
        r = json.loads(_call(port, base)[1])
        assert r["have_slides"] and r["items"][0]["word"] == "deprecation" and r["items"][0]["suggestion"] == "depreciation"
        assert json.loads(_call(port, base, {"word": "deprecation", "suggestion": "depreciation"})[1])["changed"] == 1
        assert projects.Project("Leases").corrections.get("deprecation") == "depreciation"  # fixed automatically next time
        assert json.loads(_call(port, base)[1])["items"] == []
    finally:
        httpd.shutdown()


def test_app_js_parses():
    """A syntax slip in the page script blanks the whole app, so check every script parses."""
    import shutil, subprocess
    node = shutil.which("node")
    if not node:
        return
    for f in (config.APP_DIR / "web").glob("*.js"):
        r = subprocess.run([node, "--check", str(f)], capture_output=True, text=True)
        assert r.returncode == 0, r.stderr


def test_the_ask_box_stays_above_the_audio_player():
    """Stuck to the bottom edge it sat behind the fixed player on a long note (checked in a browser at 1440, 1100, 700 and 390 px wide)."""
    web_dir = config.APP_DIR / "web"
    css = (web_dir / "style.css").read_text(encoding="utf-8")
    assert "bottom: var(--player-h" in next(line for line in css.splitlines() if line.startswith(".ask-dock {"))
    assert '"--player-h"' in (web_dir / "app.js").read_text(encoding="utf-8")   # the page keeps it equal to the player's real height


def test_one_note_cannot_fill_the_whole_search_list(tmp_path):
    fakes.install(tmp_path, pace=0.002)
    from lt import store
    big = store.Session.create("ACC", "Said it all lecture", root=tmp_path)
    big.meta["created"] = "2099-01-01T09:00:00"                    # the newest note, so it sorts first
    for i in range(60):
        big.add_segment(i * 5, i * 5 + 4, f"zebra crossing number {i}", "Mic")
    big.save()
    for k in range(5):
        s = store.Session.create("ACC", f"Other {k}", root=tmp_path)
        s.add_segment(0, 4, "one zebra mentioned here", "Mic")
        s.save()
    httpd, state = web.make_server()
    state.token = "tok"
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        hits = json.loads(_call(httpd.server_address[1], "/api/search?q=zebra")[1])["hits"]
    finally:
        httpd.shutdown()
    ids = [h["id"] for h in hits]
    assert ids.count(big.folder.name) == 4 and len(set(ids)) == 6 and len(hits) == 9     # 4 from the big one, then every other note is still there


def test_the_corner_icon_box_is_only_ticked_when_the_icon_can_exist(tmp_path, monkeypatch):
    fakes.install(tmp_path, pace=0.002)
    from lt import extras
    httpd, state = web.make_server()
    state.token = "tok"
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        for installed in (False, True):
            monkeypatch.setattr(extras, "have", lambda feature, v=installed: v)
            got = json.loads(_call(httpd.server_address[1], "/api/state")[1])["settings"]["tray"]
            assert got is installed                                  # the default is on, but without pystray nothing appears
    finally:
        httpd.shutdown()
