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
