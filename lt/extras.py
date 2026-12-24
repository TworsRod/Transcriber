"""Optional add-ons. The core app is small; each of these is downloaded the first time it's needed, into the app's own folder."""
import importlib
import importlib.util
import sys

_SLIDE_MODS = ["PIL"] + (["pycaw"] if sys.platform == "win32" else ["Quartz"] if sys.platform == "darwin" else [])
_SLIDE_REQS = ["pillow"] + (["pycaw"] if sys.platform == "win32" else ["pyobjc-framework-Quartz"] if sys.platform == "darwin" else [])

# key -> (label, import names that must exist, pip requirements in the same order, rough download size)
FEATURES = {
    "docx": ("Word export", ["docx"], ["python-docx"], "2 MB"),
    "pdf": ("PDF export", ["reportlab"], ["reportlab"], "4 MB"),
    "pptx": ("PowerPoint export", ["pptx"], ["python-pptx"], "8 MB"),
    "pdfread": ("Reading PDF files", ["pypdf"], ["pypdf"], "1 MB"),
    "speakers": ("Speaker labels", ["sherpa_onnx"], ["sherpa-onnx"], "40 MB"),
    "separate": ("Separating overlapping voices", ["onnxruntime", "sherpa_onnx"], ["onnxruntime", "sherpa-onnx"], "70 MB"),
    # YouTube needs yt-dlp's own solver scripts (yt_dlp_ejs) and a JavaScript runtime (deno), which these two extras bring
    "youtube": ("YouTube links", ["yt_dlp", "yt_dlp_ejs"], ["yt-dlp[default,deno]"], "55 MB"),
    "phone": ("Using your phone as a microphone", ["segno", "cryptography"], ["segno", "cryptography"], "6 MB"),
    "fastmac": ("Faster speech engine for Apple Silicon Macs", ["mlx_whisper"], ["mlx-whisper"], "250 MB"),
    "tray": ("The corner icon", ["pystray", "PIL"], ["pystray", "pillow"], "5 MB"),
    "slides": ("Slide capture", _SLIDE_MODS, _SLIDE_REQS, "10 MB"),
}


class Needed(RuntimeError):
    def __init__(self, feature):
        label, _, _, size = FEATURES[feature]
        super().__init__(f"{label} needs a small free add-on (about {size}). Press Install to download it.")
        self.feature = feature


def have(feature):
    return all(importlib.util.find_spec(m) is not None for m in FEATURES[feature][1])


def need(feature):
    """Call at the start of a feature. Raises Needed (a plain-words RuntimeError) if its add-on isn't installed yet."""
    if not have(feature):
        raise Needed(feature)


def info():
    return {k: {"label": v[0], "size": v[3], "installed": have(k)} for k, v in FEATURES.items()}


def install(feature, progress=lambda m: None):
    from . import gpu
    label, _, reqs, size = FEATURES[feature]
    progress(f"Downloading {label.lower()}...")
    if not gpu._pip_run(["install", *reqs], progress, label + ":", f"about {size}"):
        raise RuntimeError("The download didn't finish. Check your internet and try again.")
    importlib.invalidate_caches()
    if not have(feature):
        raise RuntimeError("It downloaded but won't load. Close the app, open it again and try once more.")
    if feature == "separate":  # the voice-separating model itself (about 20 MB), fetched once
        from . import separate
        separate.ensure_model(progress)
    return f"{label} is ready."


def installed_but_broken():
    """pip names of add-ons that were installed once but no longer load. Used by Repair."""
    from importlib import metadata
    bad = set()
    for _, mods, reqs, _ in FEATURES.values():
        for mod, req in zip(mods, reqs):
            if importlib.util.find_spec(mod) is None:
                try:
                    metadata.version(req.split("[")[0])
                    bad.add(req)  # registered with pip but the files are gone
                except metadata.PackageNotFoundError:
                    pass
    return sorted(bad)
