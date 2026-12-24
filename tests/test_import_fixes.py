"""Importing a recording (a file or a YouTube link): cleaned like a live one, and done in pieces so progress and Cancel work."""
import types

import numpy as np

from lt import audio, importer, store

SR = 16000
PAGES = [{"file": "w3.pptx", "loc": f"slide {i}", "text": t} for i, t in enumerate(
    ["Lease accounting\nIFRS 16 overview", "Right-of-use asset\nInitial measurement", "Amortisation schedule and depreciation", "Lessee obligations"], 1)]


def _seg(text, a, b):
    return types.SimpleNamespace(text=text, start=a, end=b)


def _wav(tmp_path, seconds):
    src = tmp_path / "lecture.wav"
    audio.write_wav(src, (np.random.default_rng(0).standard_normal(SR * seconds) * 0.1).astype(np.float32))
    return src


def _model(monkeypatch, make):
    monkeypatch.setattr(importer, "load_model", lambda name, progress=None: types.SimpleNamespace(transcribe=make))


def test_an_imported_recording_is_cleaned_like_a_live_one(tmp_path, monkeypatch):
    lines = ["Thanks for watching!", "in a, " * 12, "the sfri sixteen rules", "A real point about leases"]
    _model(monkeypatch, lambda data, **kw: (iter([_seg(t, i, i + 1) for i, t in enumerate(lines)]), None))
    s = store.Session.create("I1", "lecture", source="import", root=tmp_path)
    n = importer.import_file(_wav(tmp_path, 5), s, "small", "en", False, "", lambda m: None, fix=lambda t: t.replace("sfri sixteen", "SFRS 16"))
    assert n == 2 and [g["text"] for g in s.segments] == ["the SFRS 16 rules", "A real point about leases"]


def test_an_imported_recording_gets_clear_slide_terms_fixed(tmp_path, monkeypatch):
    _model(monkeypatch, lambda data, **kw: (iter([_seg("The deprecation charge is straight line.", 0, 3), _seg("Deprecation again here.", 3, 5)]), None))
    s = store.Session.create("I2", "lecture", source="import", root=tmp_path)
    importer.import_file(_wav(tmp_path, 6), s, "small", "en", False, "", lambda m: None, slides=(PAGES, []))
    assert all("depreciation" in g["text"].lower() and "deprecation" not in g["text"].lower() for g in s.segments)
    assert s.meta["slide_fixes"] == [{"heard": "deprecation", "now": "depreciation", "lines": 2}]


def test_a_long_import_goes_in_pieces_with_the_right_times_progress_and_a_working_cancel(tmp_path, monkeypatch):
    calls = []

    def make(data, **kw):
        calls.append(len(data) / SR)
        return iter([_seg(f"line {len(calls)}", 1.0, 2.0)]), None
    _model(monkeypatch, make)
    src = _wav(tmp_path, 500)                                              # 8 minutes
    s = store.Session.create("I3", "lecture", source="import", root=tmp_path)
    msgs = []
    n = importer.import_file(src, s, "small", "en", False, "", msgs.append)
    assert len(calls) >= 3 and max(calls) <= 200 and abs(sum(calls) - 500) < 1, calls   # never one 8 minute lump
    assert n == len(calls) and [g["t0"] for g in s.segments] == sorted(g["t0"] for g in s.segments)
    assert s.segments[0]["t0"] == 1.0 and s.segments[1]["t0"] > 100         # each line is placed in the whole recording, not its piece
    pcts = [int(m.split("%")[0].split()[-1]) for m in msgs if m.startswith("Transcribing") and "%" in m]
    assert pcts == sorted(pcts) and pcts[-1] == 100

    calls.clear()                                                          # Cancel is noticed between pieces, which is what the fast Mac engine needs
    s2 = store.Session.create("I4", "lecture", source="import", root=tmp_path)
    n2 = importer.import_file(src, s2, "small", "en", False, "", lambda m: None, should_cancel=lambda: len(calls) >= 2)
    assert len(calls) == 2 and n2 == 1                                     # stopped in the second piece: the first piece's line stays, no third piece starts
