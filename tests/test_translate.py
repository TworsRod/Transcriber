import sys, time, types
from pathlib import Path
import numpy as np
sys.path.insert(0, str(Path(__file__).resolve().parent))
from lt import engine, macfast, offline, store
from test_engine import FakeDev, FakeSeg


class Info:
    def __init__(self, language): self.language = language


class Main:
    """Hears English, then Vietnamese, then English... (the language it reports for each stretch)."""
    def __init__(self): self.calls, self.langs_asked, self.tasks = 0, [], []

    def transcribe(self, data, **kw):
        self.langs_asked.append(kw.get("language")); self.tasks.append(kw.get("task"))
        self.calls += 1
        lang = "en" if self.calls % 2 else "vi"
        text = f"english line {self.calls}" if lang == "en" else f"xin chao {self.calls}"
        return iter([FakeSeg(text, 0, len(data) / 16000)]), Info(lang)


class Tr:
    def __init__(self): self.asked = []
    def transcribe(self, data, **kw):
        self.asked.append((kw.get("language"), kw.get("task")))
        return iter([FakeSeg("hello everyone", 0, 1)]), Info("vi")


def _run(tmp_path, monkeypatch, live, model_name="turbo", tr=None):
    main, tr = Main(), tr or Tr()
    monkeypatch.setattr(engine, "load_model", lambda name, progress=None: main)
    monkeypatch.setattr(engine, "load_translator", lambda name, progress=None: tr)
    s = store.Session.create("T", root=tmp_path)
    e = engine.Engine(s, lambda i, seg: None, lambda m: None)
    e.live_translate = live
    e.start({"Mic": FakeDev(0.1)}, model_name, "en", False, "")
    time.sleep(3.5)
    e.stop()
    return main, tr, store.Session.load(s.folder).segments


def test_other_language_lines_are_translated_and_the_original_is_kept(tmp_path, monkeypatch):
    main, tr, segs = _run(tmp_path, monkeypatch, True)
    assert len(segs) >= 2
    assert set(main.langs_asked) == {None}                        # it works out the language itself
    assert tr.asked and all(a == ("vi", "translate") for a in tr.asked)
    translated = [g for g in segs if g.get("lang") == "vi"]
    assert translated and all(g["text"] == "hello everyone" and g["orig"].startswith("xin chao") for g in translated)
    english = [g for g in segs if "lang" not in g]
    assert english and all(g["text"].startswith("english line") and "orig" not in g for g in english)


def test_off_means_nothing_changes(tmp_path, monkeypatch):
    main, tr, segs = _run(tmp_path, monkeypatch, False)
    assert set(main.langs_asked) == {"en"} and not tr.asked
    assert all("orig" not in g for g in segs)


def test_a_model_that_can_translate_does_it_itself(tmp_path, monkeypatch):
    main, tr, segs = _run(tmp_path, monkeypatch, True, model_name="small")
    assert not tr.asked and "translate" in main.tasks and any(g.get("lang") == "vi" for g in segs)


def test_translator_that_fails_to_load_leaves_lines_as_heard(tmp_path, monkeypatch):
    main = Main()
    status = []
    monkeypatch.setattr(engine, "load_model", lambda name, progress=None: main)
    def boom(name, progress=None): raise OSError("no internet")
    monkeypatch.setattr(engine, "load_translator", boom)
    s = store.Session.create("T2", root=tmp_path)
    e = engine.Engine(s, lambda i, seg: None, status.append)
    e.live_translate = True
    e.start({"Mic": FakeDev(0.1)}, "turbo", "en", False, "")
    time.sleep(3)
    e.stop()
    assert any("Live translation couldn't start" in m for m in status)
    assert e.live_translate is False and all("orig" not in g for g in store.Session.load(s.folder).segments)


def test_mac_engine_reports_the_language(monkeypatch):
    fake = types.SimpleNamespace(transcribe=lambda *a, **k: {"segments": [{"start": 0, "end": 1, "text": " hi"}], "language": "vi"})
    monkeypatch.setitem(sys.modules, "mlx_whisper", fake)
    segs, info = macfast.Model("x").transcribe(np.zeros(16000, dtype=np.float32), language=None)
    assert info.language == "vi" and list(segs)[0].text == " hi"


def test_offline_check_asks_for_the_translator_only_when_needed(monkeypatch):
    monkeypatch.setattr(engine, "resolve_model", lambda n: "turbo")
    names = lambda s: [n for n, _ in offline.speech_names(s)]
    assert names({"translate_to_en": False}) == ["turbo"]
    assert names({"translate_to_en": True, "translate_model": "medium"}) == ["turbo", "medium"]
    assert names({"translate_to_en": True, "language": "Vietnamese", "translate_model": "medium"}) == ["turbo", "small"]  # everything: turbo can't


def test_mac_engine_mutes_noise_and_drops_made_up_lines(monkeypatch):
    rng = np.random.default_rng(0)
    a = (rng.standard_normal(16000 * 10) * 0.003).astype(np.float32)   # room noise
    a[16000 * 4:16000 * 6] += (np.sin(np.arange(32000) / 5) * 0.05).astype(np.float32)   # 2 s of "speech"
    out = macfast.mute_noise(a)
    assert len(out) == len(a) and np.all(out[:16000 * 3] == 0) and np.array_equal(out[16000 * 4:16000 * 6], a[16000 * 4:16000 * 6])
    seen = {}
    def fake(audio, **k):
        seen.update(k)
        return {"segments": [{"start": 0, "end": 1, "text": " real", "compression_ratio": 1.2, "no_speech_prob": 0.1, "avg_logprob": -0.3},
                             {"start": 1, "end": 2, "text": " in a in a", "compression_ratio": 3.1},
                             {"start": 2, "end": 3, "text": " ghost", "no_speech_prob": 0.9, "avg_logprob": -1.5}], "language": "en"}
    monkeypatch.setitem(sys.modules, "mlx_whisper", types.SimpleNamespace(transcribe=fake))
    segs, _ = macfast.Model("x").transcribe(a, language="en")
    assert [s.text for s in segs] == [" real"] and seen["temperature"] == (0.0, 0.4, 0.8)
    macfast.Model("x").transcribe(a, language="en", temperature=0.0)
    assert seen["temperature"] == (0.0, 0.4)


def test_quiet_audio_does_not_get_the_last_line_as_a_prompt():
    e = engine.Engine.__new__(engine.Engine)
    e.glossary, e.last_text = "gloss", {"Mic": "previous line"}
    assert "previous line" in e._prompt("Mic", np.full(16000, 0.3, dtype=np.float32))
    assert e._prompt("Mic", np.full(16000, 0.03, dtype=np.float32)) == "gloss"
