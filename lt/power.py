"""Is this laptop running on battery? (Windows and Mac; anything else counts as plugged in.)"""
import subprocess
import sys


def on_battery():
    try:
        if sys.platform.startswith("win"):
            import ctypes

            class Status(ctypes.Structure):
                _fields_ = [("ac", ctypes.c_ubyte), ("flag", ctypes.c_ubyte), ("pct", ctypes.c_ubyte), ("x", ctypes.c_ubyte),
                            ("a", ctypes.c_ulong), ("b", ctypes.c_ulong)]
            st = Status()
            ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(st))
            return st.ac == 0
        if sys.platform == "darwin":
            return "Battery Power" in subprocess.run(["pmset", "-g", "batt"], capture_output=True, text=True, timeout=3).stdout
    except Exception:
        pass
    return False


SMALL_MODELS = ("tiny", "base", "small")


def battery_model(chosen):
    """The speech model to use while unplugged: 'small' (or the chosen one if it is already that small)."""
    return chosen if chosen in SMALL_MODELS else "small"


class PowerSwitch:
    """Decides when to change speech model as the charger goes in or out. It waits for two readings in a row that agree,
    so a flickering power reading doesn't make the app swap models back and forth."""

    def __init__(self, chosen, current=None):
        self.chosen, self.low = chosen, battery_model(chosen)
        self.current, self._seen = current or chosen, None

    def update(self, unplugged):
        """The model to switch to now, or None to stay as it is."""
        want = self.low if unplugged else self.chosen
        if want == self.current:
            self._seen = None
            return None
        if self._seen != want:
            self._seen = want
            return None
        self.current, self._seen = want, None
        return want


def ram_gb():
    """Installed memory in GB (0 if it can't be read)."""
    try:
        if sys.platform.startswith("win"):
            import ctypes

            class Mem(ctypes.Structure):
                _fields_ = [("len", ctypes.c_ulong), ("load", ctypes.c_ulong), ("total", ctypes.c_ulonglong),
                            ("avail", ctypes.c_ulonglong), ("a", ctypes.c_ulonglong), ("b", ctypes.c_ulonglong),
                            ("c", ctypes.c_ulonglong), ("d", ctypes.c_ulonglong), ("e", ctypes.c_ulonglong)]
            m = Mem()
            m.len = ctypes.sizeof(Mem)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
            return round(m.total / 2**30)
        if sys.platform == "darwin":
            return round(int(subprocess.run(["sysctl", "-n", "hw.memsize"], capture_output=True, text=True, timeout=3).stdout) / 2**30)
        with open("/proc/meminfo") as f:
            return round(int(f.readline().split()[1]) / 2**20)
    except Exception:
        return 0


_ram = {}


def low_memory():
    """8 GB or less: the speech model and the notes AI can't both stay in memory comfortably."""
    if "gb" not in _ram:
        _ram["gb"] = ram_gb()
    return 0 < _ram["gb"] <= 8


def recommended_notes_model(gb=None):
    gb = ram_gb() if gb is None else gb
    if 0 < gb < 6:
        return "llama3.2:1b"
    if gb >= 32:
        return "qwen2.5:14b"
    if gb >= 16:
        return "qwen2.5:7b"
    return "llama3.2:3b"


class KeepAwake:
    """Stops the computer going to sleep by itself while the app is busy. Counts users, so two jobs at once are fine.
    shortcut: closing a laptop's lid still sleeps it (macOS and Windows both insist), so this only covers the idle timer."""
    def __init__(self):
        import threading
        self.lock, self.n, self.proc, self.stop = threading.Lock(), 0, None, None

    def __enter__(self):
        with self.lock:
            self.n += 1
            if self.n == 1:
                self._start()
        return self

    def __exit__(self, *a):
        with self.lock:
            self.n -= 1
            if self.n == 0:
                self._end()
        return False

    def _start(self):
        try:
            if sys.platform == "darwin":
                import os
                self.proc = subprocess.Popen(["caffeinate", "-i", "-w", str(os.getpid())], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            elif sys.platform == "win32":
                import ctypes
                import threading
                self.stop = threading.Event()

                def hold(stop):  # the setting belongs to the thread that made it, so a thread holds it
                    ctypes.windll.kernel32.SetThreadExecutionState(0x80000001)  # ES_CONTINUOUS | ES_SYSTEM_REQUIRED
                    stop.wait()
                    ctypes.windll.kernel32.SetThreadExecutionState(0x80000000)
                threading.Thread(target=hold, args=(self.stop,), daemon=True).start()
        except Exception:
            pass  # not being able to stay awake must never stop the work itself

    def _end(self):
        try:
            if self.proc:
                self.proc.terminate()
            if self.stop:
                self.stop.set()
        except Exception:
            pass
        self.proc = self.stop = None


awake = KeepAwake()
