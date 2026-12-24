"""NVIDIA GPU support that can't break the app: it is used only after a separate test run proves it works.
Any problem (missing libraries, old driver, a crash in the test) leaves the app on the processor."""
import ctypes
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from . import config

# The free NVIDIA runtime libraries faster-whisper needs for CUDA 12. They install into the app's own Python only.
PACKAGES = ["nvidia-cublas-cu12>=12,<13", "nvidia-cudnn-cu12>=9,<10"]
PACKAGE_NAMES = ["nvidia-cublas-cu12", "nvidia-cudnn-cu12"]
NEED_FREE_GB = 3

_cache = {}
CHECK = config.DATA_DIR / "gpu_check.json"


def dll_dirs():
    """Folders inside the app's own Python where the installed NVIDIA libraries live."""
    try:
        import nvidia  # a namespace package: its folders are the installed libraries
        roots = [Path(p) for p in nvidia.__path__]
    except Exception:
        return []
    sub = "bin" if sys.platform.startswith("win") else "lib"
    return [d for r in roots for d in sorted(r.glob(f"*/{sub}")) if d.is_dir()]


_active = set()


def activate():
    """Make the installed NVIDIA libraries findable by this program (they are not on the system path)."""
    for d in dll_dirs():
        if str(d) in _active:
            continue
        _active.add(str(d))
        if hasattr(os, "add_dll_directory"):
            try:
                os.add_dll_directory(str(d))
            except OSError:
                pass
        os.environ["PATH"] = str(d) + os.pathsep + os.environ.get("PATH", "")
        # load them by full path now, so the later short-name lookups succeed on Windows and Linux alike
        for f in sorted(d.iterdir()):
            if f.suffix.lower() in (".dll", ".so") or ".so." in f.name:
                try:
                    ctypes.CDLL(str(f))
                except OSError:
                    pass


def installed_versions():
    from importlib import metadata
    out = {}
    for n in PACKAGE_NAMES:
        try:
            out[n] = metadata.version(n)
        except metadata.PackageNotFoundError:
            pass
    return out


def _libs_load():
    """The CUDA libraries faster-whisper needs. Their absence caused the 'cublas64_12.dll' error before."""
    names = ["cublas64_12.dll", "cudnn64_9.dll"] if sys.platform.startswith("win") else ["libcublas.so.12", "libcudnn.so.9"]
    for n in names:
        try:
            ctypes.CDLL(n)
        except OSError:
            return n
    return None


def compute_type():
    """The number format to run the card in: half precision where it is supported (GTX 16 series, RTX and newer);
    older cards (GTX 10 series) run an 8-bit version instead, because the library would otherwise widen the model to double the memory."""
    try:
        import ctranslate2
        have = ctranslate2.get_supported_compute_types("cuda")
    except Exception:
        return "float16"
    return next((t for t in ("float16", "int8_float32", "int8", "float32") if t in have), "float16")


def _smoke_test(model_name):
    """Run the real model on the GPU in a separate process, so a crash can't take the app with it."""
    code = (f"import sys; sys.path.insert(0, {str(config.APP_DIR)!r})\nfrom lt import gpu; gpu.activate()\n"
            "import numpy as np\nfrom faster_whisper import WhisperModel\n"
            f"m=WhisperModel({model_name!r},device='cuda',compute_type=gpu.compute_type(),local_files_only=True)\n"
            "list(m.transcribe(np.zeros(16000*2,dtype='float32'),language='en')[0])\nprint('GPU_OK')")
    try:
        r = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, timeout=180)
        return "GPU_OK" in r.stdout
    except Exception:
        return False


def status(model_name=None, refresh=False):
    """{'ok': bool, 'summary': plain words}. Cheap checks first; the slow test runs once and is remembered."""
    if _cache and not refresh and not model_name:
        return _cache
    res = {"ok": False, "summary": "Using the processor (no NVIDIA graphics card found)."}
    activate()
    try:
        import ctranslate2
        if ctranslate2.get_cuda_device_count() > 0:
            missing = _libs_load()
            if missing:
                res["summary"] = (f"An NVIDIA card was found, but {missing} is missing, so the processor is used. "
                                  "The processor works fine, just slower.")
            elif not model_name:
                res["summary"] = "An NVIDIA card was found and its libraries are installed. It's tested the first time you record."
                res["pending"] = True
            else:
                key = f"{model_name}|{ctranslate2.__version__}"
                try:
                    saved = json.loads(CHECK.read_text())
                except (OSError, ValueError):
                    saved = {}
                if key not in saved:
                    saved[key] = _smoke_test(model_name)
                    try:
                        config.DATA_DIR.mkdir(parents=True, exist_ok=True)
                        CHECK.write_text(json.dumps(saved))
                    except OSError:
                        pass
                res["ok"] = bool(saved[key])
                res["summary"] = ("Using your NVIDIA graphics card." if res["ok"] else
                                  "An NVIDIA card was found but failed its test, so the processor is used.")
    except Exception:
        pass
    _cache.clear()
    _cache.update(res)
    return _cache


def forget_failure():
    try:
        CHECK.unlink()
    except OSError:
        pass
    _cache.clear()


def info():
    """For Settings: what to say, and whether to offer installing or removing the NVIDIA libraries."""
    st = dict(status())
    can = False
    if sys.platform.startswith("win") or sys.platform.startswith("linux"):
        try:
            import ctranslate2
            can = ctranslate2.get_cuda_device_count() > 0 and _libs_load() is not None
        except Exception:
            can = False
    return {"summary": st.get("summary", ""), "can_install": can, "installed": bool(installed_versions()),
            "ok": bool(st.get("ok"))}


def _pip_run(args, progress, label, size=None):
    """Run pip, passing its plain 'Downloading ...' lines on as progress. No file paths are shown.
    size (e.g. "about 1 GB") turns on the download pop-up; leave it out for things that only remove or check."""
    from . import downloads
    d = downloads.Download(label.rstrip(":"), size) if size is not None else None
    p = subprocess.Popen([sys.executable, "-m", "pip", *args, "--progress-bar", "off", "--disable-pip-version-check"],
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    tail = []
    for line in p.stdout:
        line = line.strip()
        tail = (tail + [line])[-6:]
        if line.startswith(("Downloading", "Collecting", "Installing", "Uninstalling", "Found existing")):
            name = line.split()[1] if len(line.split()) > 1 else ""
            progress(f"{label} {line.split()[0].lower()} {name.split('/')[-1][:40]}...")
            if d:
                d.update(note=f"{line.split()[0]} {name.split('/')[-1][:40]}...")
    p.wait()
    if d:
        d.done() if p.returncode == 0 else d.fail("The download didn't finish. Check your internet and try again.")
    return p.returncode == 0


def install(model_name, progress=lambda m: None):
    """Download the NVIDIA libraries (about 1 GB) into the app's Python, then test. Returns plain words."""
    if not (sys.platform.startswith("win") or sys.platform.startswith("linux")):
        raise RuntimeError("NVIDIA graphics cards aren't used on this computer.")
    try:
        import ctranslate2
        if ctranslate2.get_cuda_device_count() < 1:
            raise RuntimeError("No NVIDIA graphics card was found, so there's nothing to turn on.")
    except ImportError:
        raise RuntimeError("The speech engine isn't installed. Use Repair the app first.")
    free = shutil.disk_usage(config.APP_DIR).free / 2 ** 30
    if free < NEED_FREE_GB:
        raise RuntimeError(f"You need about {NEED_FREE_GB} GB free for this, and there's only {free:.1f} GB. Free some space and try again.")
    progress("Downloading NVIDIA parts (about 1 GB). This can take several minutes...")
    if not _pip_run(["install", *PACKAGES], progress, "NVIDIA graphics-card support:", "about 1 GB"):
        raise RuntimeError("The download didn't finish. Check your internet and try again.")
    forget_failure()
    progress("Testing your graphics card...")
    st = status(model_name, refresh=True)
    if st.get("ok"):
        from . import engine
        engine.reset_model()  # the next recording loads the model onto the card
        return "Your NVIDIA card is on. The next recording will use it."
    if st.get("pending"):
        return "Installed. Your card will be tested the first time you record."
    return "Installed, but your card failed its test, so the processor is still used. You can remove the NVIDIA parts below."


def uninstall(progress=lambda m: None):
    progress("Removing the NVIDIA parts...")
    if not _pip_run(["uninstall", "-y", *PACKAGE_NAMES], progress, "Removing:"):
        raise RuntimeError("Couldn't remove them. Close the app, open it again and try once more.")
    forget_failure()
    from . import engine
    engine.reset_model()
    return "Removed. The processor is used again."


def keep_working(progress=lambda m: None):
    """Used by Repair: if the NVIDIA parts were installed before, make sure they are still whole."""
    if not config.load_settings().get("gpu_libs_installed"):
        return ""
    missing = [n for n in PACKAGE_NAMES if n not in installed_versions()]
    if missing or not dll_dirs():
        progress("Putting the NVIDIA parts back...")
        if not _pip_run(["install", "--force-reinstall", *PACKAGES], progress, "NVIDIA graphics-card support:", "about 1 GB"):
            raise RuntimeError("Couldn't put the NVIDIA parts back. Check your internet and try again.")
    activate()
    forget_failure()
    return " The NVIDIA parts are in place too."
