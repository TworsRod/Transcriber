"""Speech-engine fixes: quiet-speech muting on Apple Silicon, the turbo model's folder name, the graphics card's number format."""
import sys
import time
import types

import numpy as np

from lt import engine, gpu, macfast

SR = 16000


def _speech(seconds, level, seed=0):
    """Noise with a syllable-like rhythm: loud and quiet in turn, never silent."""
    rng = np.random.default_rng(seed)
    t = np.arange(int(SR * seconds)) / SR
    rhythm = 1 - 0.25 * (1 + np.sin(2 * np.pi * 4 * t))
    return (rng.standard_normal(len(t)) * level * rhythm).astype(np.float32)


def test_unbroken_speech_is_never_muted():          # on the old rule every 3 to 5 second stretch of talking came out silent
    for seconds, level in ((3, 0.1), (5, 0.08), (5, 0.01), (12, 0.05)):
        a = _speech(seconds, level)
        assert np.array_equal(macfast.mute_noise(a), a), (seconds, level)


def test_a_steady_loud_sound_is_left_alone():
    a = (np.sin(np.arange(SR * 4) / 5) * 0.05).astype(np.float32)
    assert np.array_equal(macfast.mute_noise(a), a)


def test_quiet_gaps_between_sentences_are_still_muted():
    rng = np.random.default_rng(1)
    a = (rng.standard_normal(SR * 12) * 0.003).astype(np.float32)               # room noise
    for start in (1, 5, 9):                                                      # three sentences of 2 s
        a[SR * start:SR * (start + 2)] = _speech(2, 0.06, seed=start)
    out = macfast.mute_noise(a)
    assert len(out) == len(a)
    for start in (1, 5, 9):                                                      # speech comes through untouched
        assert np.array_equal(out[SR * start:SR * (start + 2)], a[SR * start:SR * (start + 2)])
    assert np.all(out[int(SR * 3.5):int(SR * 4.5)] == 0) and np.all(out[int(SR * 7.5):int(SR * 8.5)] == 0)


def test_soft_speech_next_to_room_noise_survives():
    rng = np.random.default_rng(2)
    a = (rng.standard_normal(SR * 8) * 0.003).astype(np.float32)
    a[SR * 3:SR * 6] = _speech(3, 0.012)                                         # a quiet speaker, four times the noise
    out = macfast.mute_noise(a)
    assert np.array_equal(out[SR * 3:SR * 6], a[SR * 3:SR * 6])


def test_silence_and_short_audio_pass_through():
    assert np.array_equal(macfast.mute_noise(np.zeros(SR * 5, dtype=np.float32)), np.zeros(SR * 5, dtype=np.float32))
    short = _speech(1, 0.05)
    assert macfast.mute_noise(short) is short


def test_turbo_is_found_under_its_real_hugging_face_name(monkeypatch, tmp_path):
    monkeypatch.setattr(engine.Path, "home", classmethod(lambda cls: tmp_path))
    hub = tmp_path / ".cache" / "huggingface" / "hub"
    assert not engine.model_downloaded("turbo")
    (hub / "models--mobiuslabsgmbh--faster-whisper-large-v3-turbo").mkdir(parents=True)   # where faster-whisper puts it
    assert engine.model_downloaded("turbo")
    assert hub / "models--mobiuslabsgmbh--faster-whisper-large-v3-turbo" in engine._model_roots("turbo")


def _card(monkeypatch, types_):
    fake = types.SimpleNamespace(get_supported_compute_types=lambda device: set(types_))
    monkeypatch.setitem(sys.modules, "ctranslate2", fake)


def test_new_cards_use_half_precision_old_cards_use_eight_bit(monkeypatch):
    _card(monkeypatch, {"float32", "float16", "int8", "int8_float16", "int8_float32"})
    assert gpu.compute_type() == "float16"
    _card(monkeypatch, {"float32", "int8", "int8_float32"})                       # a GTX 10 series card
    assert gpu.compute_type() == "int8_float32"
    _card(monkeypatch, {"float32"})
    assert gpu.compute_type() == "float32"


def test_compute_type_falls_back_to_the_old_behaviour_when_the_library_cant_say(monkeypatch):
    def broken(device):
        raise RuntimeError("no CUDA here")
    monkeypatch.setitem(sys.modules, "ctranslate2", types.SimpleNamespace(get_supported_compute_types=broken))
    assert gpu.compute_type() == "float16"


# ---- cutting a long stretch of talking ------------------------------------------------------------

def test_a_long_stretch_without_a_pause_is_cut_at_its_quietest_spot_not_through_a_word(monkeypatch):
    from lt import audio
    monkeypatch.setattr(audio.Segmenter, "_paused", lambda self: False)     # no pause is ever heard: only the 14 s limit can cut
    rng = np.random.default_rng(5)
    talk = (rng.standard_normal(SR * 20) * 0.1).astype(np.float32)
    talk[int(SR * 12.0):int(SR * 12.1)] *= 0.05                       # the one tiny dip inside the last 3 s before the 14 s limit
    seg, out, fed = audio.Segmenter(), [], 0
    for i in range(0, len(talk), 2000):
        got = seg.feed(talk[i:i + 2000])
        fed += 2000
        if got:
            out.append(got)
    first_start, first = out[0]
    assert abs(len(first) / SR - 12.05) < 0.1, len(first) / SR        # it used to be cut at 14.0 s, wherever that fell
    assert seg.consumed + len(seg.buf) == fed                         # nothing lost or repeated
    assert len(out) < 2 or abs(out[1][0] - len(first) / SR) < 0.01    # the next chunk starts exactly where the first stopped


def test_live_cuts_follow_the_voice_detector_not_the_loudness(monkeypatch):
    from lt import audio
    seg = audio.Segmenter()

    def detector(tail):                                     # someone talks for the first 6 s, then only a loud fan
        end = len(tail) - max(seg.consumed + len(seg.buf) - 6 * SR, 0)
        return [(0, end)] if end > 0 else []
    monkeypatch.setattr(audio, "_speech_spans", detector)
    fan = (np.random.default_rng(2).standard_normal(SR * 12) * 0.1).astype(np.float32)
    got = next(g for g in (seg.feed(fan[i:i + 2000]) for i in range(0, len(fan), 2000)) if g)
    assert got[0] == 0 and 6.6 <= len(got[1]) / SR < 6.8


def test_the_voice_detector_that_comes_with_faster_whisper_runs():
    from lt import audio
    assert audio._speech_spans(np.zeros(SR * 2, dtype=np.float32)) == []   # None would mean it couldn't run


def test_noise_reduction_when_improving_works_on_one_piece_at_a_time(tmp_path, monkeypatch):
    from lt import audio, importer, store
    seen = []
    monkeypatch.setattr(audio, "denoise", lambda x, *a, **k: (seen.append(len(x)), x)[1])
    monkeypatch.setattr(importer, "load_model", lambda name, progress=None: types.SimpleNamespace(
        transcribe=lambda data, **kw: (iter([types.SimpleNamespace(text="a real sentence", start=0.0, end=1.0)]), None)))
    s = store.Session.create("R9", "lecture", source="import", root=tmp_path)
    audio.write_wav(s.audio_path, (np.random.default_rng(0).standard_normal(SR * 500) * 0.1).astype(np.float32))   # 8 minutes
    importer.repolish(s, "small", "en", "", lambda m: None, reduce_noise=True)
    assert len(seen) >= 3 and max(seen) <= 200 * SR, seen                # never the whole recording in one go
    assert abs(sum(seen) - 500 * SR) < 2 * SR                            # and every second of it still gets cleaned


def test_improving_twice_keeps_the_original_transcript(tmp_path, monkeypatch):
    import json
    from lt import audio, importer, store
    def model(text):
        return types.SimpleNamespace(transcribe=lambda data, **kw: (iter([types.SimpleNamespace(text=text, start=0.0, end=1.0)]), None))
    s = store.Session.create("R8", "lecture", source="import", root=tmp_path)
    audio.write_wav(s.audio_path, (np.random.default_rng(0).standard_normal(SR * 3) * 0.1).astype(np.float32))
    s.add_segment(0.0, 1.0, "what we heard live", source="")
    for name, text in (("small", "first improved version"), ("turbo", "second improved version")):
        monkeypatch.setattr(importer, "load_model", lambda n, progress=None, t=text: model(t))
        importer.repolish(s, name, "en", "", lambda m: None)
    kept = json.loads((s.folder / "segments_before_polish.json").read_text(encoding="utf-8"))
    assert [g["text"] for g in kept] == ["what we heard live"]            # not the first improved version
    assert [g["text"] for g in s.segments] == ["second improved version"]


def _mac_engine_holder(monkeypatch, model_age):
    """The speech models the app holds, plus the copy MLX Whisper keeps for itself (a class attribute that outlives ours)."""
    holder = types.SimpleNamespace(model=object(), model_path="/fake/model")
    monkeypatch.setitem(sys.modules, "mlx_whisper.transcribe", types.SimpleNamespace(ModelHolder=holder))
    monkeypatch.setattr(engine, "_model_cache", {"name": "turbo", "model": object(), "used": time.time() - model_age, "device": "mac-fast"})
    monkeypatch.setattr(engine, "_tr_cache", {"name": "small", "model": object()})
    return holder


def test_resetting_the_speech_model_frees_the_mac_engines_copy_too(monkeypatch):    # 8 GB Mac: the notes AI needs that memory
    holder = _mac_engine_holder(monkeypatch, 0)
    engine.reset_model()
    assert holder.model is None and holder.model_path is None
    assert engine._model_cache["model"] is None and engine._tr_cache["model"] is None


def test_an_idle_app_frees_the_mac_engines_copy_too(monkeypatch):
    holder = _mac_engine_holder(monkeypatch, 3600)
    assert engine.unload_if_idle(minutes=15) is True
    assert holder.model is None and holder.model_path is None
    holder = _mac_engine_holder(monkeypatch, 60)                         # used a minute ago: stays loaded
    assert engine.unload_if_idle(minutes=15) is False and holder.model is not None
