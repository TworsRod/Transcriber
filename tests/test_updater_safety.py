"""The updater is all-or-nothing: a failure leaves the app exactly as it was, and the way back is never lost."""
import io
import sys
import threading
import zipfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from lt import updater  # noqa: E402
from test_hardening import _req, server  # noqa: E402,F401  (the fixture and the request helper)


def _zip(tmp_path, name, files):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for k, v in files.items():
            z.writestr(f"r/{k}", v)
    p = tmp_path / name
    p.write_bytes(buf.getvalue())
    return p


def _app(tmp_path):
    app = tmp_path / "app"
    (app / "lt").mkdir(parents=True)
    for rel, text in {"app.py": "old", "VERSION": "1.0.0", "lt/a.py": "old a", "lt/b.py": "old b", "requirements.txt": "numpy\n"}.items():
        (app / rel).write_text(text)
    return app


def _go(app, zpath, monkeypatch, current="1.0.0"):
    monkeypatch.setattr(updater, "_urlopen", lambda url, timeout=20: open(zpath, "rb"))
    monkeypatch.setattr(updater.config, "app_version", lambda: current)
    return updater.apply_update(zip_url="x", app_dir=app)


NEW = {"app.py": "new", "VERSION": "1.0.1", "lt/a.py": "new a", "lt/b.py": "new b", "requirements.txt": "numpy\n"}


def test_an_update_that_stops_half_way_puts_every_file_back(tmp_path, monkeypatch):
    app = _app(tmp_path)
    good = _zip(tmp_path, "g.zip", {**NEW, "VERSION": "1.0.1", "lt/a.py": "good a"})
    _go(app, good, monkeypatch)                                   # a first, good update: this is the way back
    assert updater.rollback_info(app) == "1.0.0"
    before = {p.relative_to(app).as_posix(): p.read_text() for p in app.rglob("*") if p.is_file() and ".previous" not in p.parts}
    bad = _zip(tmp_path, "b.zip", {**NEW, "VERSION": "1.0.2", "lt/a.py": "bad a", "lt/b.py": "bad b", "app.py": "bad app"})
    real, n = updater.shutil.copy2, {"n": 0}

    def flaky(src, dst, *a, **k):
        if str(dst).startswith(str(app)) and ".previous" not in str(dst):   # a copy INTO the app (not into the safety copy)
            n["n"] += 1
            if n["n"] == 3:
                raise OSError(28, "No space left on device")
        return real(src, dst, *a, **k)
    monkeypatch.setattr(updater.shutil, "copy2", flaky)
    with pytest.raises(RuntimeError, match="put back"):
        _go(app, bad, monkeypatch, current="1.0.1")
    monkeypatch.undo()
    after = {p.relative_to(app).as_posix(): p.read_text() for p in app.rglob("*") if p.is_file() and ".previous" not in p.parts}
    assert after == before                                         # not one file is half-old, half-new
    assert updater.rollback_info(app) == "1.0.0"                   # and the way back from the good update is still there
    assert not (app / ".previous.new").exists()


def test_the_version_number_is_written_last(tmp_path, monkeypatch):
    app = _app(tmp_path)
    order = []
    real = updater.shutil.copy2
    monkeypatch.setattr(updater.shutil, "copy2", lambda src, dst, *a, **k: (order.append(Path(dst).name), real(src, dst, *a, **k))[1])
    _go(app, _zip(tmp_path, "z.zip", NEW), monkeypatch)
    into_app = [n for n in order if n in {"app.py", "VERSION", "a.py", "b.py"}]
    assert into_app[-1] == "VERSION" or order[-1] == "VERSION"


def test_a_bad_download_does_not_cost_the_way_back(tmp_path, monkeypatch):
    app = _app(tmp_path)
    _go(app, _zip(tmp_path, "g.zip", NEW), monkeypatch)
    assert updater.rollback_info(app) == "1.0.0"
    with pytest.raises(RuntimeError):
        _go(app, _zip(tmp_path, "empty.zip", {"readme.txt": "no app here"}), monkeypatch, current="1.0.1")
    assert updater.rollback_info(app) == "1.0.0"
    again = _go(app, _zip(tmp_path, "same.zip", NEW), monkeypatch, current="1.0.1")   # an update with nothing new in it
    assert again == [] and updater.rollback_info(app) == "1.0.0"


def test_a_damaged_download_is_refused_before_anything_is_touched(tmp_path, monkeypatch):
    app = _app(tmp_path)
    p = _zip(tmp_path, "z.zip", NEW)
    raw = bytearray(p.read_bytes())
    raw[40] ^= 0xFF                                                # a flipped byte inside the first file
    p.write_bytes(bytes(raw))
    with pytest.raises(RuntimeError, match="damaged"):
        _go(app, p, monkeypatch)
    assert (app / "app.py").read_text() == "old" and not (app / ".previous").exists()


def test_two_updates_at_once_are_refused(tmp_path, monkeypatch):
    app = _app(tmp_path)
    assert updater._lock.acquire(blocking=False)
    try:
        with pytest.raises(RuntimeError, match="already running"):
            _go(app, _zip(tmp_path, "z.zip", NEW), monkeypatch)
        with pytest.raises(RuntimeError, match="update is running"):
            updater.rollback(app)
    finally:
        updater._lock.release()
    assert (app / "app.py").read_text() == "old"


def test_an_older_download_is_not_installed(tmp_path, monkeypatch):
    app = _app(tmp_path)
    with pytest.raises(RuntimeError, match="older"):
        _go(app, _zip(tmp_path, "z.zip", {**NEW, "VERSION": "0.9.0"}), monkeypatch)
    assert (app / "app.py").read_text() == "old"
    with pytest.raises(RuntimeError, match="version number"):
        _go(app, _zip(tmp_path, "n.zip", {"app.py": "x"}), monkeypatch)


def test_new_parts_are_installed_before_any_file_is_replaced(tmp_path, monkeypatch):
    app = _app(tmp_path)
    seen = {}

    def pip(cmd, **k):
        seen["app_py_when_pip_ran"] = (app / "app.py").read_text()
        seen["cmd"] = cmd
        return type("R", (), {"returncode": 1, "stderr": "no internet"})()
    monkeypatch.setattr(updater.subprocess, "run", pip)
    with pytest.raises(RuntimeError, match="nothing was changed"):
        _go(app, _zip(tmp_path, "z.zip", {**NEW, "requirements.txt": "numpy\nsegno\n"}), monkeypatch)
    assert seen["app_py_when_pip_ran"] == "old" and (app / "app.py").read_text() == "old"   # still the old, working app
    assert "-r" in seen["cmd"]


def test_an_update_does_not_add_dev_files_or_launchers(tmp_path, monkeypatch):
    app = _app(tmp_path)
    files = {**NEW, "tests/test_x.py": "t", "tools/build.py": "b", "install_windows.bat": "@echo", "start_mac.command": "#!/bin/sh"}
    _go(app, _zip(tmp_path, "z.zip", files), monkeypatch)
    assert (app / "app.py").read_text() == "new"
    assert not (app / "tests").exists() and not (app / "tools").exists()
    assert not (app / "install_windows.bat").exists() and not (app / "start_mac.command").exists()


def test_the_update_button_cannot_start_a_second_update(server):
    port, st, _ = server
    gate = threading.Event()
    st.start_job("update", "", lambda progress: gate.wait(5) and "updated")
    try:
        code, body = _req(port, "POST", "/api/update/apply", {}, {"Origin": f"http://127.0.0.1:{port}", "Content-Type": "application/json"})
        assert code == 400 and b"already running" in body
    finally:
        gate.set()
