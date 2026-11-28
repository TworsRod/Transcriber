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
import urllib.request
import webbrowser
from pathlib import Path

from lt import config, engine, web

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


def main():
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    info = already_running()
    if info:
        open_window(f"http://127.0.0.1:{info['port']}/?t={info['token']}")
        return
    httpd, state = web.make_server()
    port = httpd.server_address[1]
    RUNNING.write_text(json.dumps({"port": port, "token": state.token}))
    url = f"http://127.0.0.1:{port}/?t={state.token}"
    web.watch_window(state, httpd)
    engine.preload(state.settings.get("whisper_model", "auto"))  # warm up while the window opens
    open_window(url)
    print(f"Live Transcriber is running. If no window opened, go to:\n{url}\n(Close the window to quit.)")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        try:
            RUNNING.unlink()
        except OSError:
            pass
    os._exit(0)  # stop any background threads that are still finishing


if __name__ == "__main__":
    main()
