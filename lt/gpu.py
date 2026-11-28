"""NVIDIA GPU support that can't break the app: it is used only after a separate test run proves it works.
Any problem (missing libraries, old driver, a crash in the test) leaves the app on the processor."""
import ctypes
import json
import subprocess
import sys

from . import config

_cache = {}
CHECK = config.DATA_DIR / "gpu_check.json"


def _libs_load():
    """The CUDA libraries faster-whisper needs. Their absence caused the 'cublas64_12.dll' error before."""
    names = ["cublas64_12.dll", "cudnn64_9.dll"] if sys.platform.startswith("win") else ["libcublas.so.12", "libcudnn.so.9"]
    for n in names:
        try:
            ctypes.CDLL(n)
        except OSError:
            return n
    return None


def _smoke_test(model_name):
    """Run the real model on the GPU in a separate process, so a crash can't take the app with it."""
    code = ("import numpy as np\nfrom faster_whisper import WhisperModel\n"
            f"m=WhisperModel({model_name!r},device='cuda',compute_type='float16',local_files_only=True)\n"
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
    try:
        import ctranslate2
        if ctranslate2.get_cuda_device_count() > 0:
            missing = _libs_load()
            if missing:
                res["summary"] = (f"An NVIDIA card was found, but {missing} is missing, so the processor is used. "
                                  "The processor works fine, just slower.")
            elif not model_name:
                res["summary"] = "An NVIDIA card was found. It will be tested the first time a recording starts."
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
