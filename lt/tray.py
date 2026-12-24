"""A small icon in the corner of the screen (Windows tray, Mac menu bar) to start and stop recording."""
import sys
import threading


def menu_items(state):
    """What the menu shows right now: [(label, action)]. Pure logic, so it can be tested without a screen."""
    busy = state.starting
    rec = state.recording
    items = [("Open Live Transcriber", "open"),
             ("Stop recording" if rec else ("Starting..." if busy else "Start recording"), "stop" if rec else "start")]
    if rec and not busy:
        items.insert(1, ("Resume recording", "resume") if getattr(state, "paused", False) else ("Pause recording", "pause"))
    return items + [("Quit", "quit")]


def do(state, action, open_window):
    """Run a menu choice. Returns a short message for the user, or ''."""
    if action == "open":
        open_window()
    elif action == "start":
        try:
            s = state.settings
            state.start_recording(bool(s.get("use_computer")), bool(s.get("use_mic", True)), (s.get("module") or "").strip(),
                                  slides=bool(s.get("capture_slides")))
            open_window()
        except Exception as e:
            return str(e)
    elif action in ("pause", "resume"):
        try:
            (state.pause_recording if action == "pause" else state.resume_recording)()
        except Exception as e:
            return str(e)
    elif action == "stop":
        try:
            state.stop_recording()
        except Exception as e:
            return str(e)
    elif action == "quit":
        if state.recording:
            return "Stop the recording first, then quit."  # quitting now would cut the last seconds off
        state.quit_event.set()
    return ""


def _image(recording, paused=False):
    from PIL import Image, ImageDraw
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.ellipse((6, 6, 58, 58), fill=(214, 140, 20, 255) if paused else (200, 56, 45, 255) if recording else (29, 107, 85, 255))
    if paused:
        d.rectangle((21, 20, 29, 44), fill=(255, 255, 255, 255))
        d.rectangle((35, 20, 43, 44), fill=(255, 255, 255, 255))
    else:
        d.ellipse((24, 24, 40, 40), fill=(255, 255, 255, 255)) if recording else d.rectangle((26, 20, 38, 44), fill=(255, 255, 255, 255))
    return img


def make(state, open_window):
    """The icon, or None where it isn't available (other systems, or the part isn't installed)."""
    if not (sys.platform.startswith("win") or sys.platform == "darwin"):
        return None
    try:
        import pystray
    except Exception:
        return None

    def build():
        return pystray.Menu(*[pystray.MenuItem(label, (lambda a: lambda icon, item: _run(a))(action)) for label, action in menu_items(state)])

    def _run(action):
        msg = do(state, action, open_window)
        if msg:
            try:
                icon.notify(msg, "Live Transcriber")
            except Exception:
                pass
        icon.menu = build()
        try:
            icon.update_menu()
        except Exception:
            pass

    icon = pystray.Icon("live-transcriber", _image(False), "Live Transcriber", build())

    def keep_in_step():
        was = None
        while not state.quit_event.wait(1):
            rec = (state.recording, state.paused)
            if rec != was:
                was = rec
                icon.icon = _image(*rec)
                icon.title = "Live Transcriber: paused" if rec[1] else "Live Transcriber: recording" if rec[0] else "Live Transcriber"
                icon.menu = build()
                try:
                    icon.update_menu()
                except Exception:
                    pass
        icon.stop()
    threading.Thread(target=keep_in_step, daemon=True).start()
    return icon
