"""'Ready for offline?': is everything the app might need already on this computer, so nothing tries to download on slow Wi-Fi?
Checking reads folders and asks the local Ollama only. Fixing downloads the missing pieces, each with the usual download pop-up."""
from . import downloads, extras

# Add-ons the settings switch on, and the export add-ons (small, handy to have before a trip).
_NEEDED_BY = {"live_speakers": ["speakers"], "auto_separate": ["separate"], "tray": ["tray"], "capture_slides": ["slides"]}
_EXPORTS = ["docx", "pdf", "pptx", "pdfread"]


def _row(key, label, ok, need=True, size="", fixable=True, note=""):
    return {"key": key, "label": label, "ok": bool(ok), "need": need, "size": size, "fixable": fixable, "note": note}


def speech_ready(name):
    """The speech model is on this computer (the fast Mac one where that's what will run)."""
    from . import macfast
    if macfast.enabled() and name in macfast.REPOS:
        if not extras.have("fastmac"):
            return False
        try:
            macfast._fetch(name, 0, find_local_only=True)
            return True
        except Exception:
            return False
    try:
        from faster_whisper.utils import download_model
        download_model(name, local_files_only=True)
        return True
    except Exception:
        return False


def _size(mb):
    return f"{mb / 1024:.1f} GB" if mb >= 1000 else f"{mb} MB"


def speech_names(s):
    """Every speech model the settings could end up using, with why."""
    from . import engine
    main = engine.resolve_model(s.get("whisper_model", "auto"))
    out = [(main, "")]
    if s.get("battery_mode"):
        from . import power
        low = power.battery_model(main)
        if low != main:
            out.append((low, " (for when unplugged)"))
    if s.get("translate_to_en") and main in engine.NO_TRANSLATE_MODELS:
        mixed = s.get("language", "English") in ("English", "Auto-detect")  # else everything is translated, by "small"
        name = (s.get("translate_model") or "small") if mixed else "small"
        if name not in engine.NO_TRANSLATE_MODELS and name not in [n for n, _ in out]:
            out.append((name, " (translates other languages)"))
    return out


def check(s):
    from . import diarize, engine, llm, macfast, separate
    rows = []
    for name, why in speech_names(s):
        fast = macfast.enabled() and name in macfast.REPOS
        rows.append(_row(f"speech:{name}", f"Speech model: {name}{why}" + (" (fast Mac version)" if fast else ""),
                         speech_ready(name), size=_size(engine.MODEL_MB.get(name, 500))))
    model = s.get("notes_model") or "llama3.2:3b"
    try:
        have = llm.models()
        rows.append(_row(f"notes:{model}", f"Notes AI model: {model}", any(h == model or h.split(":")[0] == model for h in have)))
    except llm.OllamaError:
        rows.append(_row("ollama", "Notes AI (Ollama) is running", False, fixable=False,
                         note="Open the Ollama app and leave it running, then check again. Notes can't be written without it."))
    wanted = {f for k, fs in _NEEDED_BY.items() if s.get(k) for f in fs}
    for f in [*_NEEDED_BY["live_speakers"], *_NEEDED_BY["auto_separate"], *_NEEDED_BY["tray"], *_NEEDED_BY["capture_slides"], *_EXPORTS]:
        label, _, _, size = extras.FEATURES[f]
        rows.append(_row(f"extra:{f}", f"Add-on: {label}", extras.have(f), need=f in wanted, size=size))
    models_wanted = bool(wanted & {"speakers", "separate"})
    rows.append(_row("speakermodels", "Speaker models (who said what)", (diarize.MODEL_DIR / diarize.EMB_NAME).exists()
                     and (diarize.MODEL_DIR / "sherpa-onnx-pyannote-segmentation-3-0" / "model.onnx").exists(), need=models_wanted, size="40 MB"))
    rows.append(_row("sepmodel", "Voice-separating model", separate.model_path().exists() and separate.model_path().stat().st_size > separate.MIN_MODEL_BYTES,
                     need="separate" in wanted, size="20 MB"))
    return rows


def fetch_speech(name, progress):
    """Download a speech model without loading it into memory."""
    from . import engine, macfast
    mb = engine.MODEL_MB.get(name, 500)
    if macfast.enabled() and name in macfast.REPOS:
        if not extras.have("fastmac"):
            extras.install("fastmac", progress)
        macfast._fetch(name, mb)
        return
    from faster_whisper.utils import download_model
    with downloads.watch_folders(f"the speech model ({name})", _size(mb), mb * 2 ** 20, lambda: engine._model_roots(name),
                                 failed_text="Couldn't download the speech model. Check your internet and try again."):
        download_model(name)


def _fix_one(key, progress):
    from . import diarize, llm, separate
    kind, _, arg = key.partition(":")
    if kind == "speech":
        fetch_speech(arg, progress)
    elif kind == "notes":
        llm.pull(arg, progress)
    elif kind == "extra":
        extras.install(arg, progress)
    elif key == "speakermodels":
        diarize.ensure_models(progress)
    elif key == "sepmodel":
        separate.ensure_model(progress)


def fix(s, keys, progress=lambda m: None):
    """Download what's missing. keys=None means everything that is needed; otherwise just those rows (only rows from check() are accepted)."""
    todo = [r for r in check(s) if not r["ok"] and r["fixable"] and (r["need"] if keys is None else r["key"] in keys)]
    if not todo:
        return "Everything you need is already on this computer."
    failed, done = [], 0
    for r in todo:
        progress(f"Downloading: {r['label']}...")
        try:
            _fix_one(r["key"], progress)
            done += 1
        except Exception as e:
            failed.append(f"{r['label']} ({str(e)[:100]})")
    if failed:
        raise RuntimeError("Some downloads didn't finish: " + "; ".join(failed) + ". Check your internet and press the button again.")
    return f"Downloaded {done} item{'s' if done != 1 else ''}. Check again to make sure you're ready."
