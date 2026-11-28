"""Capture ONE window, never the screen.

Privacy rules this module keeps:
- Only the window that is playing the lesson is ever captured (Zoom, Teams, Webex... or whatever app is playing sound).
- The picture is taken from that window itself, so other windows on top of it or beside it are not in the image.
- If that window is minimised, closed or can't be read, nothing is captured. There is no fall-back to the whole screen.
- Window titles are only used in memory to decide; they are never saved, logged or sent anywhere."""
import ctypes
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

LESSON_APPS = ("zoom", "ms-teams", "teams", "webex", "ciscowebex", "atmgr", "skype", "slack", "discord", "facetime", "bluejeans", "gotomeeting")
BROWSERS = ("chrome", "msedge", "edge", "firefox", "brave", "opera", "vivaldi", "safari", "arc")
OWN_TITLE = "live transcriber"   # our own window is never a lesson
MIN_W, MIN_H = 320, 200


def supported():
    return sys.platform.startswith("win") or sys.platform == "darwin"


def _app_key(name):
    return re.sub(r"\.exe$", "", (name or "").lower()).strip()


def is_browser(app):
    return any(b in _app_key(app) for b in BROWSERS)


def is_lesson_app(app):
    return any(k in _app_key(app) for k in LESSON_APPS)


def browser_tab_key(title):
    """The tab's own name, without the browser's name and tab counts, so a tab switch can be noticed."""
    t = re.sub(r"\s+(and \d+ more pages?).*$", "", title or "")
    t = re.sub(r"\s+-\s+(Google Chrome|Microsoft.? Edge|Mozilla Firefox|Brave|Opera|Vivaldi|Personal|Work).*$", "", t, flags=re.I)
    return t.strip().lower()


# ------------------------------------------------------------------ Windows
if sys.platform.startswith("win"):
    from ctypes import wintypes
    _u, _g = ctypes.windll.user32, ctypes.windll.gdi32
    _k = ctypes.windll.kernel32
    try:
        _u.SetProcessDPIAware()  # real pixel sizes, not scaled ones
    except Exception:
        pass
    # Handles are 64-bit on modern Windows: say so, or ctypes would cut them to 32 bits and fail on some computers.
    _H = ctypes.c_void_p
    for _f, _a, _r in [
        (_u.IsWindowVisible, [_H], wintypes.BOOL), (_u.IsIconic, [_H], wintypes.BOOL), (_u.IsWindow, [_H], wintypes.BOOL),
        (_u.GetWindowTextLengthW, [_H], ctypes.c_int), (_u.GetWindowTextW, [_H, wintypes.LPWSTR, ctypes.c_int], ctypes.c_int),
        (_u.GetClientRect, [_H, ctypes.POINTER(wintypes.RECT)], wintypes.BOOL),
        (_u.GetWindowThreadProcessId, [_H, ctypes.POINTER(wintypes.DWORD)], wintypes.DWORD),
        (_u.GetDC, [_H], _H), (_u.ReleaseDC, [_H, _H], ctypes.c_int), (_u.PrintWindow, [_H, _H, wintypes.UINT], wintypes.BOOL),
        (_g.CreateCompatibleDC, [_H], _H), (_g.CreateCompatibleBitmap, [_H, ctypes.c_int, ctypes.c_int], _H),
        (_g.SelectObject, [_H, _H], _H), (_g.DeleteObject, [_H], wintypes.BOOL), (_g.DeleteDC, [_H], wintypes.BOOL),
        (_g.GetDIBits, [_H, _H, wintypes.UINT, wintypes.UINT, ctypes.c_void_p, ctypes.c_void_p, wintypes.UINT], ctypes.c_int),
        (_k.OpenProcess, [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD], _H), (_k.CloseHandle, [_H], wintypes.BOOL),
        (_k.QueryFullProcessImageNameW, [_H, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)], wintypes.BOOL),
    ]:
        _f.argtypes, _f.restype = _a, _r

    def _exe_of(pid):
        h = _k.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return ""
        try:
            buf = ctypes.create_unicode_buffer(520)
            n = wintypes.DWORD(520)
            return os.path.basename(buf.value) if _k.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)) else ""
        finally:
            _k.CloseHandle(h)

    def _title(hwnd):
        n = _u.GetWindowTextLengthW(hwnd)
        buf = ctypes.create_unicode_buffer(n + 1)
        _u.GetWindowTextW(hwnd, buf, n + 1)
        return buf.value

    def _client_size(hwnd):
        r = wintypes.RECT()
        _u.GetClientRect(hwnd, ctypes.byref(r))
        return r.right - r.left, r.bottom - r.top

    def list_windows():
        """Visible, not-minimised, reasonably large top-level windows: [{id, app, title, w, h}]."""
        out = []
        EnumProc = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, wintypes.LPARAM)

        def cb(hwnd, _):
            try:
                if not _u.IsWindowVisible(hwnd) or _u.IsIconic(hwnd):
                    return True
                title = _title(hwnd)
                if not title or OWN_TITLE in title.lower():
                    return True
                w, h = _client_size(hwnd)
                if w < MIN_W or h < MIN_H:
                    return True
                pid = wintypes.DWORD()
                _u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                out.append({"id": int(hwnd or 0), "app": _exe_of(pid.value), "pid": pid.value, "title": title, "w": w, "h": h})
            except Exception:
                pass
            return True
        _u.EnumWindows(EnumProc(cb), 0)
        return out

    def playing_apps():
        """Names of programs that are playing sound right now (empty if that can't be told)."""
        try:
            from pycaw.pycaw import AudioUtilities
            names = []
            for s in AudioUtilities.GetAllSessions():
                if s.Process is not None and s.State == 1:  # 1 = active
                    names.append(_app_key(s.Process.name()))
            return names
        except Exception:
            return []

    def alive(win):
        h = win["id"]
        return bool(_u.IsWindow(h) and _u.IsWindowVisible(h) and not _u.IsIconic(h))

    def current_title(win):
        return _title(win["id"])

    def grab(win):
        """A picture of just that window's own contents. None if it's minimised, gone or unreadable."""
        from PIL import Image
        h = win["id"]
        if not alive(win):
            return None
        w, ht = _client_size(h)
        if w < MIN_W or ht < MIN_H:
            return None
        hdc = _u.GetDC(h)
        mem = _g.CreateCompatibleDC(hdc)
        bmp = _g.CreateCompatibleBitmap(hdc, w, ht)
        old = _g.SelectObject(mem, bmp)
        try:
            ok = _u.PrintWindow(h, mem, 0x3)  # PW_CLIENTONLY | PW_RENDERFULLCONTENT: this window only, even if covered
            if not ok:
                return None

            class BIH(ctypes.Structure):
                _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
                            ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                            ("biSizeImage", wintypes.DWORD), ("biXPels", wintypes.LONG), ("biYPels", wintypes.LONG),
                            ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD)]
            bi = BIH(ctypes.sizeof(BIH), w, -ht, 1, 32, 0, 0, 0, 0, 0, 0)
            buf = ctypes.create_string_buffer(w * ht * 4)
            _g.GetDIBits(mem, bmp, 0, ht, buf, ctypes.byref(bi), 0)
            img = Image.frombuffer("RGB", (w, ht), buf, "raw", "BGRX", 0, 1)
            return None if _blank(img) else img.copy()
        finally:
            _g.SelectObject(mem, old)
            _g.DeleteObject(bmp)
            _g.DeleteDC(mem)
            _u.ReleaseDC(h, hdc)

# ------------------------------------------------------------------ macOS
elif sys.platform == "darwin":
    def list_windows():
        try:
            import Quartz
            infos = Quartz.CGWindowListCopyWindowInfo(
                Quartz.kCGWindowListOptionOnScreenOnly | Quartz.kCGWindowListExcludeDesktopElements, Quartz.kCGNullWindowID)
        except Exception:
            return []
        out = []
        for i in infos or []:
            b = i.get("kCGWindowBounds") or {}
            w, h = int(b.get("Width", 0)), int(b.get("Height", 0))
            title, app = i.get("kCGWindowName") or "", i.get("kCGWindowOwnerName") or ""
            if i.get("kCGWindowLayer", 1) != 0 or w < MIN_W or h < MIN_H or OWN_TITLE in title.lower():
                continue
            out.append({"id": int(i["kCGWindowNumber"]), "app": app, "pid": int(i.get("kCGWindowOwnerPID", 0)), "title": title, "w": w, "h": h})
        return out

    def playing_apps():
        return []  # macOS doesn't tell other programs who is playing sound, so only known lesson apps are used

    def alive(win):
        return any(w["id"] == win["id"] for w in list_windows())

    def current_title(win):
        return next((w["title"] for w in list_windows() if w["id"] == win["id"]), "")

    def grab(win):
        """`screencapture -l` takes one window by its number, nothing else. Needs Screen Recording permission."""
        from PIL import Image
        if not alive(win):
            return None
        fd, name = tempfile.mkstemp(suffix=".png")
        os.close(fd)
        try:
            r = subprocess.run(["screencapture", "-x", "-o", "-l", str(win["id"]), name], capture_output=True, timeout=10)
            if r.returncode != 0 or Path(name).stat().st_size < 100:
                return None
            img = Image.open(name).convert("RGB")
            img.load()
            return None if _blank(img) else img
        except Exception:
            return None
        finally:
            try:
                os.unlink(name)
            except OSError:
                pass

else:
    def list_windows():
        return []

    def playing_apps():
        return []

    def alive(win):
        return False

    def current_title(win):
        return ""

    def grab(win):
        return None


def _blank(img):
    """Entirely black or empty pictures mean the window couldn't be read (protected or not drawn yet)."""
    small = img.resize((32, 18)).convert("L")
    return max(small.getdata()) < 6


def find_lesson_window(windows=None, playing=None):
    """Pick the lesson window by itself: the window of a program that is playing sound, else a known meeting app.
    Returns (window, reason) or (None, why not). Never picks an arbitrary window."""
    windows = list_windows() if windows is None else windows
    playing = playing_apps() if playing is None else playing
    mine = os.getpid()
    cands = [w for w in windows if w.get("pid") != mine]

    def best(items):
        # prefer a window that says it's a meeting, then the biggest
        return max(items, key=lambda w: (bool(re.search(r"meeting|webinar|call|lecture|class", w["title"], re.I)), w["w"] * w["h"]))
    # 1. a known meeting app (Zoom, Teams...) that is open
    lesson = [w for w in cands if is_lesson_app(w["app"])]
    lesson_playing = [w for w in lesson if _app_key(w["app"]) in playing or any(k in _app_key(w["app"]) for k in playing)]
    if lesson_playing or lesson:
        return best(lesson_playing or lesson), "app"
    # 2. anything else that is playing sound right now
    pl = [w for w in cands if playing and (_app_key(w["app"]) in playing)]
    if pl:
        return best(pl), "audio"
    return None, "none"
