"""Save a picture of the lesson window whenever the slide changes. Everything stays in the note's own folder."""
import json
import threading
import time

import numpy as np

from . import windowcap

MAX_SLIDES = 400
WIDTH = 1280


def _signature(img):
    return np.asarray(img.convert("L").resize((96, 54)), dtype=np.float32)


class SlideWatcher:
    """Looks at one window every few seconds. `finder`, `grab`, `alive` and `title_of` are passed in so tests can fake them."""

    def __init__(self, folder, clock, on_status, interval=3.0, finder=None, grab=None, alive=None, title_of=None, paused=lambda: False):
        self.dir = folder / "slides"
        self.clock = clock                      # seconds since the recording started
        self.on_status = on_status
        self.interval = interval
        self.paused = paused                    # while the recording is paused, no pictures are taken
        self.find = finder or windowcap.find_lesson_window
        self.grab = grab or windowcap.grab
        self.alive = alive or windowcap.alive
        self.title_of = title_of or windowcap.current_title
        self.stop_flag = threading.Event()
        self.win = None
        self.tab_key = None
        self.saved = []                         # [{"t": seconds, "file": name}]
        self.last_sig = None
        self.cand_sig = None
        self.last_save_t = -99.0
        self.status = ""
        self.thread = None
        self.last_search = 0.0

    def start(self):
        self.dir.mkdir(parents=True, exist_ok=True)
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()
        return self

    def stop(self):
        self.stop_flag.set()
        if self.thread:
            self.thread.join(timeout=10)

    def _say(self, text):
        if text != self.status:
            self.status = text
            self.on_status(text)

    def _choose(self):
        if time.time() - self.last_search < 8:
            return
        self.last_search = time.time()
        win, why = self.find()
        if not win:
            self._say("Slide capture is waiting for the lesson window (Zoom, Teams...).")
            return
        self.win, self.last_sig, self.cand_sig = win, None, None
        app = windowcap._app_key(win["app"]).replace("ms-teams", "Teams").title()
        self.tab_key = windowcap.browser_tab_key(win["title"]) if windowcap.is_browser(win["app"]) else None
        if self.tab_key is not None:
            self._say(f"Capturing slides from {app}. Heads-up: this is a browser, so keep the lesson in its own window. "
                      "Capture pauses if you switch to another tab.")
        else:
            self._say(f"Capturing slides from {app} only.")
        self.app_label = app

    def _run(self):
        while not self.stop_flag.wait(self.interval):
            if self.paused():
                continue
            try:
                self.tick()
            except Exception:
                self._say("Slide capture paused (couldn't read the window).")

    def tick(self):
        if self.win is not None and not self.alive(self.win):
            # hidden, minimised or closed: capture nothing (never fall back to the screen), and look again for the lesson window
            if self.win is not None:
                self.win = None
                self._say("Slide capture paused: the lesson window is hidden or closed.")
            self.last_search = 0.0
        if self.win is None:
            self._choose()
            if self.win is None:
                return
        if self.tab_key is not None and windowcap.browser_tab_key(self.title_of(self.win)) != self.tab_key:
            self._say("Slide capture paused: you're on another tab. Switch back to the lesson tab.")
            return
        img = self.grab(self.win)
        if img is None:
            self._say("Slide capture paused: can't read the lesson window right now.")
            return
        self._say(f"Capturing slides from {getattr(self, 'app_label', 'the lesson window')} only.")
        self._consider(img)

    def _consider(self, img):
        sig = _signature(img)
        if self.last_sig is not None and float(np.mean(np.abs(sig - self.last_sig))) < 6:
            self.cand_sig = None
            return
        # something changed: wait until it holds still for one more look, so transitions and the mouse don't count
        if self.cand_sig is None or float(np.mean(np.abs(sig - self.cand_sig))) >= 3:
            self.cand_sig = sig
            if self.last_sig is not None:
                return
        t = self.clock()
        if self.last_sig is not None and t - self.last_save_t < 6:
            return
        if len(self.saved) >= MAX_SLIDES:
            return
        self._save(img, t, sig)

    def _save(self, img, t, sig):
        from PIL import Image
        if img.width > WIDTH:
            img = img.resize((WIDTH, int(img.height * WIDTH / img.width)), Image.LANCZOS)
        name = f"slide_{len(self.saved) + 1:03d}.jpg"
        img.convert("RGB").save(self.dir / name, "JPEG", quality=80)
        self.saved.append({"t": round(t, 1), "file": name})
        (self.dir.parent / "slides.json").write_text(json.dumps(self.saved), encoding="utf-8")
        self.last_sig, self.cand_sig, self.last_save_t = sig, None, t


def load(folder):
    try:
        return json.loads((folder / "slides.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
