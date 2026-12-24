"""Updates only come from changes that passed the tests, an update that can't start is undone, and a blank window offers the way back."""
import io
import json
import shutil
import subprocess
import sys
import urllib.error
import zipfile
from pathlib import Path

import pytest

from lt import recover, updater

ROOT = Path(__file__).resolve().parent.parent
SHA = "a" * 40


class Reply(io.BytesIO):
    headers = {}


def github(monkeypatch, sha=SHA, version="9.0.0", zip_bytes=b""):
    asked = []

    def fake(url, timeout=20):
        asked.append(url)
        if "/actions/workflows/tests.yml/runs" in url:
            return Reply(json.dumps({"workflow_runs": [{"head_sha": sha}]}).encode())
        if url.endswith("/VERSION"):
            return Reply(version.encode())
        return Reply(zip_bytes)
    monkeypatch.setattr(updater, "_urlopen", fake)
    return asked


def test_the_version_offered_is_the_last_one_that_passed_the_tests(monkeypatch, tmp_path):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(f"Transcriber-{SHA}/app.py", "new")
        z.writestr(f"Transcriber-{SHA}/VERSION", "9.0.0")
    asked = github(monkeypatch, zip_bytes=buf.getvalue())
    monkeypatch.setattr(updater.config, "app_version", lambda: "1.0.0")
    assert updater.remote_version() == "9.0.0"
    assert "event=push&status=success" in asked[0] and f"/{SHA}/VERSION" in asked[1]
    app = tmp_path / "app"
    app.mkdir()
    (app / "app.py").write_text("old")
    assert updater.apply_update(app_dir=app)
    assert asked[-1].endswith(f"/archive/{SHA}.zip")  # the files come from that exact change, not from whatever is newest
    assert (app / ".previous" / "unconfirmed").exists()


def test_a_strange_answer_from_github_is_refused(monkeypatch):
    github(monkeypatch, sha="../../somewhere-else")
    with pytest.raises(ValueError):
        updater.remote_version()


def test_being_asked_too_often_says_so_plainly(monkeypatch):
    def limited(url, timeout=20):
        raise urllib.error.HTTPError(url, 403, "rate limit exceeded", {}, None)
    monkeypatch.setattr(updater, "_urlopen", limited)
    with pytest.raises(ConnectionError, match="GitHub is busy"):
        updater.remote_version()


def test_the_update_check_looks_at_the_tests_workflow_that_exists():
    assert (ROOT / ".github" / "workflows" / "tests.yml").exists()


def test_an_update_that_cannot_start_is_undone_and_the_old_version_runs(tmp_path):
    app = tmp_path / "app"
    (app / "lt").mkdir(parents=True)
    shutil.copy(ROOT / "app.py", app / "app.py")
    shutil.copy(ROOT / "lt" / "recover.py", app / "lt")
    (app / "lt" / "__init__.py").write_text("")
    (app / "lt" / "tray.py").write_text("def broken(:\n", encoding="utf-8")  # the new version can't even be loaded
    prev = app / ".previous"
    (prev / "files").mkdir(parents=True)
    (prev / "files" / "app.py").write_text("print('the old version is running')\n", encoding="utf-8")
    (prev / "manifest.json").write_text(json.dumps({"version": "1.0.0", "replaced": ["app.py"], "created": ["lt/tray.py"]}))
    (prev / "unconfirmed").touch()
    r = subprocess.run([sys.executable, str(app / "app.py")], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert "the old version is running" in r.stdout, r.stdout + r.stderr
    assert "version 1.0.0 was put back" in r.stdout
    assert not (app / "lt" / "tray.py").exists() and not prev.exists()


def test_a_version_that_has_already_started_is_left_alone(tmp_path):
    prev = tmp_path / ".previous"
    prev.mkdir()
    (prev / "manifest.json").write_text(json.dumps({"version": "1.0.0", "replaced": [], "created": []}))
    (prev / "unconfirmed").touch()
    recover.confirm(tmp_path)
    assert recover.undo_unconfirmed(tmp_path) is None and prev.exists()  # still there for "Go back"


def test_the_blank_window_check_is_loaded_first_and_app_js_reports_in():
    html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
    assert html.index('src="/watchdog.js"') < html.index('src="/app.js"')
    assert "window.ltReady = true" in (ROOT / "web" / "app.js").read_text(encoding="utf-8")
