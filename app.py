"""
Live Transcriber: free, private, offline lecture/meeting notes.
Speech to text: faster-whisper.  Notes, translation and questions: Ollama (a local AI).
Everything is saved in the 'TranscribeNotes' folder in your home folder.

This file starts a small server that only your own computer can reach, then opens the app
in its own window (using Edge or Chrome that's already on your computer).
"""
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import traceback
import urllib.request
import webbrowser
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
_ENV = dict(os.environ)  # as it was at the start, for starting the previous version
_instance_lock = None  # held for as long as the program runs


def undo_broken_update():
    """A freshly installed update that can't even start: put the previous version back and run that instead."""
    from lt import recover  # nothing but the standard library, so it still works when the rest doesn't
    version = recover.undo_unconfirmed(APP_DIR)
    if not version:
        return
    print(f"The latest update couldn't start, so version {version} was put back.")
    if _instance_lock:
        _instance_lock.close()
    sys.exit(subprocess.call([sys.executable, str(APP_DIR / "app.py")], cwd=str(APP_DIR), env=_ENV))


try:
    from lt import tray, config, engine, maintenance, recover, selfcheck, store, web
except Exception:
    traceback.print_exc()
    undo_broken_update()
    raise

RUNNING = config.DATA_DIR / ".running.json"


def find_browser():
    """A Chromium browser can open the app as a clean window with no tabs or address bar."""
    cands = []
    if sys.platform.startswith("win"):
        for base in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles"), os.environ.get("LocalAppData")):
            if base:
                cands += [Path(base) / "Microsoft/Edge/Application/msedge.exe",
                          Path(base) / "Google/Chrome/Application/chrome.exe"]
    elif sys.platform == "darwin":
        cands += [Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
                  Path("/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"),
                  Path("/Applications/Brave Browser.app/Contents/MacOS/Brave Browser"),
                  Path("/Applications/Chromium.app/Contents/MacOS/Chromium")]
    else:
        for n in ("google-chrome", "chromium", "chromium-browser", "microsoft-edge"):
            w = shutil.which(n)
            if w:
                cands.append(Path(w))
    return next((str(c) for c in cands if c.exists()), None)


def open_window(url):
    exe = find_browser()
    if exe:
        profile = config.DATA_DIR / ".window"
        try:
            subprocess.Popen([exe, f"--app={url}", f"--user-data-dir={profile}", "--window-size=1200,820",
                              "--no-first-run", "--no-default-browser-check"],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return
        except OSError:
            pass
    webbrowser.open(url)  # any browser works, just with tabs around it


def already_running():
    """If the app is already open, just bring up its window again."""
    try:
        info = json.loads(RUNNING.read_text())
        with urllib.request.urlopen(f"http://127.0.0.1:{info['port']}/api/ping", timeout=1.5) as r:
            if json.load(r).get("app") == "live-transcriber":
                return info
    except Exception:
        pass
    return None


def write_private(path, text):
    """A file only this account can read, from the first moment it exists (the key to the app is inside)."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(text)


def main():
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    if sys.platform != "win32":
        try:  # on a shared Mac or Linux computer, other accounts must not be able to browse the lectures
            os.chmod(config.DATA_DIR, 0o700)
        except OSError:
            pass  # a drive that has no permissions (USB stick, some cloud folders)
    info = already_running()
    if info:
        open_window(f"http://127.0.0.1:{info['port']}/?t={info['token']}")
        return
    # Only one copy at a time. A second copy would "rescue" the first one's live recording (and mix away its audio parts),
    # which is what happens if the first is too busy to answer the check above. After a restart the old copy is still letting go.
    global _instance_lock
    for _ in range(40 if os.environ.get("LT_RESTART_PORT") else 1):
        _instance_lock = store.single_instance(config.DATA_DIR / ".lock")
        if _instance_lock:
            break
        time.sleep(0.5)
    if not _instance_lock:
        for _ in range(20):  # it's open but slow to answer: give it a moment, then show its window
            info = already_running()
            if info:
                open_window(f"http://127.0.0.1:{info['port']}/?t={info['token']}")
                return
            time.sleep(0.5)
        print("Live Transcriber is already open. Look for its window, or close it before starting another copy.")
        return
    maintenance.sweep_uploads()  # recordings uploaded for import that never finished
    # after a restart the new program takes over the old address and key, so the open page can simply reconnect
    old_port = int(os.environ.pop("LT_RESTART_PORT", "0") or 0)
    old_token = os.environ.pop("LT_RESTART_TOKEN", "")
    httpd = None
    for _ in range(40 if old_port else 1):
        try:
            httpd, state = web.make_server(old_port)
            break
        except OSError:
            time.sleep(0.5)  # the old program may still be letting go of the port
    if httpd is None:
        httpd, state = web.make_server()
        old_port = 0
    if old_port and old_token:
        state.token = old_token
    port = httpd.server_address[1]
    write_private(RUNNING, json.dumps({"port": port, "token": state.token}))  # on a shared computer, other accounts mustn't read the app's key
    url = f"http://127.0.0.1:{port}/?t={state.token}"
    icon = None
    if state.settings.get("tray", True):
        try:
            icon = tray.make(state, lambda: open_window(url))
        except Exception:
            icon = None  # no icon is fine: the app works the same without it
    state.tray_on = icon is not None  # with an icon the app stays in the corner after the window closes
    web.watch_window(state, httpd)
    t = threading.Timer(30, selfcheck.run, args=(state,))  # a quiet check once the app has settled
    t.daemon = True
    t.start()
    engine.preload(state.settings.get("whisper_model", "auto"))  # warm up while the window opens
    if old_port:  # the page that was open reconnects by itself; only open a new window if nobody comes back
        def reopen():
            time.sleep(25)
            if state.hub.connected == 0:
                open_window(url)
        threading.Thread(target=reopen, daemon=True).start()
    else:
        open_window(url)
    print(f"Live Transcriber is running. If no window opened, go to:\n{url}\n"
          + ("(Close the window and it stays in the corner of the screen. Use its icon to quit.)" if icon else "(Close the window to quit.)"))
    recover.confirm(APP_DIR)  # it started, so the last update is fine
    try:
        if icon is not None and sys.platform == "darwin":
            threading.Thread(target=httpd.serve_forever, daemon=True).start()
            icon.run()  # the Mac menu bar must be run from the main thread
        else:
            if icon is not None:
                icon.run_detached()
            httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        try:
            RUNNING.unlink()
        except OSError:
            pass
    if state.restart:  # after an update: the new files only take effect in a fresh program
        kw = {"creationflags": 0x00000010} if sys.platform.startswith("win") else {"start_new_session": True}  # a new console / session
        env = dict(os.environ, LT_RESTART_PORT=str(port), LT_RESTART_TOKEN=state.token)
        try:
            subprocess.Popen([sys.executable, str(Path(__file__).resolve())], cwd=str(Path(__file__).resolve().parent), env=env, **kw)
        except OSError:
            pass
    os._exit(0)  # stop any background threads that are still finishing


if __name__ == "__main__":
    try:
        main()
    except Exception:
        traceback.print_exc()
        undo_broken_update()
        raise
