"""Self-repair: put the app's own libraries back. Never touches recordings, notes, settings or models."""
import importlib
import subprocess
import sys

from . import config

# import name -> pip name
CHECKS = {"faster_whisper": "faster-whisper", "av": "av", "soundcard": "soundcard", "numpy": "numpy", "send2trash": "send2trash"}


def broken():
    out = []
    for mod, pip in CHECKS.items():
        try:
            importlib.import_module(mod)
        except Exception:
            out.append(pip)
    from . import extras  # add-ons are only fixed if they were downloaded before
    return out + extras.installed_but_broken()


def _pip(args, label="the app's parts"):
    from . import downloads
    d = downloads.Download(label, "")  # shows the pop-up while pip fetches anything it's missing
    try:
        r = subprocess.run([sys.executable, "-m", "pip", *args], capture_output=True, text=True, timeout=1800)
    except BaseException:
        d.fail("The download didn't finish. Check your internet and try again.")
        raise
    d.done() if r.returncode == 0 else d.fail("The download didn't finish. Check your internet and try again.")
    return r.returncode == 0, r.stderr[-300:]


def run(progress=lambda m: None):
    """Reinstall what is missing or broken. Returns a plain-words summary."""
    bad = broken()
    if not bad:
        progress("Checking the app's parts...")
        ok, err = _pip(["install", "-r", str(config.APP_DIR / "requirements.txt")])
        if not ok:
            raise RuntimeError("Couldn't reach the download site. Check your internet and try again.")
        from . import gpu
        extra = gpu.keep_working(progress)
        return "Everything was already in place. I re-checked it against the list and it's all up to date." + extra
    progress(f"Reinstalling {len(bad)} part(s)...")
    ok, err = _pip(["install", "--force-reinstall", *bad])
    if not ok:
        raise RuntimeError("Couldn't reinstall. Check your internet and try again.")
    still = broken()
    if still:
        raise RuntimeError("Some parts still don't load: " + ", ".join(still) + ". Close the app and open it again, then repair once more.")
    from . import gpu
    return f"Repaired: {', '.join(bad)}.{gpu.keep_working(progress)} Close the app and open it again."
