"""Fast speech engine for Apple Silicon Macs (MLX Whisper: same Whisper models, run on the Mac's own chip).
Everything here is optional: if anything goes wrong, load() returns None and the app carries on with the normal engine.
Nothing is sent anywhere; the model is downloaded once from Hugging Face, like the other speech models."""
import platform
import sys

import numpy as np

# The same Whisper models as the normal engine, converted for MLX (same accuracy).
REPOS = {
    "tiny": "mlx-community/whisper-tiny-mlx", "base": "mlx-community/whisper-base-mlx",
    "small": "mlx-community/whisper-small-mlx", "medium": "mlx-community/whisper-medium-mlx",
    "turbo": "mlx-community/whisper-large-v3-turbo", "distil-large-v3": "mlx-community/distil-whisper-large-v3",
}
_failed = set()  # models that already failed this time the app was open: don't retry on every recording


def apple_silicon():
    return sys.platform == "darwin" and platform.machine() == "arm64"


def enabled():
    from . import config
    return apple_silicon() and config.load_settings().get("fast_mac", "auto") == "auto"


def repo_folder(name):
    return "models--" + REPOS[name].replace("/", "--")


class Seg:
    def __init__(self, d):
        self.start, self.end, self.text = float(d["start"]), float(d["end"]), d["text"]


class Info:
    def __init__(self, language):
        self.language = language


FRAME = 4000  # 0.25 s at 16 kHz


def mute_noise(audio):
    """The fast engine has no silence filter, so noise between sentences gets decoded and Whisper makes things up (or loops) on it.
    Set the stretches that are clearly only background noise to silence. Length stays the same, so timestamps don't move.
    With no clear quiet stretch (one unbroken sentence, or nothing but noise) the audio is left alone: a wrong guess would erase speech.
    Shortcut: this compares loudness, it is not a real speech detector; upgrade to one if loud noise between sentences gets through."""
    n = len(audio) // FRAME
    if n < 8:
        return audio
    rms = np.sqrt(np.mean(audio[:n * FRAME].reshape(n, FRAME) ** 2, axis=1))
    floor, loud = np.percentile(rms, 10), np.percentile(rms, 90)  # the quiet end and the speaking end of this audio
    if loud == 0 or loud < floor * 4:
        return audio
    loud_enough = rms > floor * 2.5
    voiced = loud_enough.copy()
    for k in (1, 2):  # keep half a second either side, so soft word ends and starts aren't clipped
        voiced |= np.r_[loud_enough[k:], [False] * k] | np.r_[[False] * k, loud_enough[:-k]]
    out = audio.copy()
    out[:n * FRAME] *= np.repeat(voiced, FRAME)
    return out


def keep(seg):
    """False for a line the model itself marks as made-up: it heard no speech, or it is stuck repeating."""
    if seg.get("compression_ratio", 0) > 2.4:
        return False
    return not (seg.get("no_speech_prob", 0) > 0.6 and seg.get("avg_logprob", 0) < -1.0)


class Model:
    """Looks like the normal engine's model: transcribe(audio, ...) -> (segments, info)."""

    def __init__(self, path):
        self.path = path

    def transcribe(self, audio, language=None, task="transcribe", initial_prompt=None,
                   condition_on_previous_text=True, temperature=None, **_unused):
        # _unused: beam_size, vad_filter, without_timestamps. MLX has no beam search, and the app already cuts the audio at pauses.
        import mlx_whisper
        # Retry a failed stretch at 1 or 2 hotter settings, not the default 5: on noisy audio every stretch fails and each retry is a full pass
        kw = {"temperature": (0.0, 0.4, 0.8) if temperature is None else (0.0, 0.4)}
        r = mlx_whisper.transcribe(mute_noise(np.asarray(audio, dtype=np.float32)), path_or_hf_repo=self.path, language=language,
                                   task=task, initial_prompt=initial_prompt or None, verbose=None,
                                   condition_on_previous_text=condition_on_previous_text,
                                   compression_ratio_threshold=2.4, no_speech_threshold=0.6, logprob_threshold=-1.0, **kw)
        return iter([Seg(s) for s in r["segments"] if keep(s)]), Info(r.get("language"))


def forget():
    """Give the Mac engine's memory back. MLX Whisper keeps the model it last used in a class attribute, so dropping our own
    reference frees nothing; clear that one too (it is only there once mlx_whisper has been imported), then let MLX release its cache."""
    holder = getattr(sys.modules.get("mlx_whisper.transcribe"), "ModelHolder", None)
    if holder is not None:
        holder.model = holder.model_path = None
    import gc
    gc.collect()
    try:
        import mlx.core as mx
        mx.clear_cache()
    except Exception:  # not a Mac with MLX, or an older MLX without this call
        pass


def _fetch(name, mb, find_local_only=False):
    from huggingface_hub import snapshot_download
    from pathlib import Path
    from . import downloads
    repo = REPOS[name]
    try:
        return snapshot_download(repo, local_files_only=True)  # already on this computer: no internet at all
    except Exception:
        if find_local_only:
            raise
    size = f"{mb / 1024:.1f} GB" if mb >= 1000 else f"{mb} MB"
    hub = Path.home() / ".cache" / "huggingface" / "hub"
    with downloads.watch_folders(f"the fast speech model ({name})", size, mb * 2 ** 20, lambda: [hub / repo_folder(name)],
                                 failed_text="Couldn't download the fast speech model. Check your internet and try again."):
        return snapshot_download(repo)


def load(name, mb, progress=lambda m: None):
    """A ready fast model, or None (not an Apple Silicon Mac, turned off, or it failed: the normal engine is used instead)."""
    if name not in REPOS or name in _failed or not enabled():
        return None
    try:
        from . import extras
        if not extras.have("fastmac"):
            progress("Setting up the fast speech engine for your Mac (one-time download)...")
            extras.install("fastmac", progress)
        model = Model(_fetch(name, mb))
        model.transcribe(np.zeros(16000, dtype=np.float32), language="en")  # loads it now, so a problem shows up here and not mid-lecture
        return model
    except Exception as e:
        _failed.add(name)
        progress(f"The fast Mac speech engine couldn't start, so the standard one is used instead. ({str(e)[:120]})")
        return None
