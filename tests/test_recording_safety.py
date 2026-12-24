"""Recording safety from the bug sweep: Stop, Quit, notes and the clock must behave when things go wrong."""
import json
import sys
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fakes
from lt import engine, llm, power, state, store, tray, web


def _app(tmp_path, **settings):
    fakes.install(tmp_path, pace=0.005)
    httpd, st = web.make_server()
    st.settings.update(auto_notes=False, **settings)
    return httpd, st


def _wait(cond, secs=10):
    for _ in range(int(secs / 0.05)):
        if cond():
            return True
        time.sleep(0.05)
    return False


def _record(st):
    st.start_recording(False, True, "")
    assert _wait(lambda: st.recording and not st.starting, 15)


def test_stop_still_ends_the_recording_when_the_disk_is_full(tmp_path, monkeypatch):
    httpd, st = _app(tmp_path)
    _record(st)
    time.sleep(0.3)
    sub = st.hub.subscribe()

    def full(self, *a, **k):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(store.Session, "save", full)
    st.stop_recording()
    assert _wait(lambda: st.rec is None), "the app is stuck on 'recording'"
    msgs = []
    while not sub.empty():
        msgs.append(json.loads(sub.get()))
    assert any(m["type"] == "recording" and m.get("state") == "off" for m in msgs)  # the window is told it has ended
    assert any(m["type"] == "toast" and "couldn't be saved" in m["text"] for m in msgs)
    monkeypatch.undo()
    _record(st)  # and Start works again
    st.stop_recording()
    assert _wait(lambda: st.rec is None)
    httpd.server_close()


def test_stop_while_the_speech_model_is_still_loading_leaves_nothing_switched_on(tmp_path, monkeypatch):
    httpd, st = _app(tmp_path)
    gate = threading.Event()
    monkeypatch.setattr(engine, "load_model", lambda name, progress=None: (gate.wait(15), fakes.Model())[1])
    sub = st.hub.subscribe()
    st.start_recording(False, True, "")
    assert st.starting
    st.stop_recording()
    assert _wait(lambda: st.rec is None)
    with pytest.raises(state.ApiError, match="getting ready"):  # not "Already recording." for a recording that isn't there
        st.start_recording(False, True, "")
    gate.set()
    assert _wait(lambda: not st.starting)
    time.sleep(0.3)
    assert st.rec is None and not st.rec_awake and power.awake.n == 0
    msgs = []
    while not sub.empty():
        msgs.append(json.loads(sub.get()))
    assert [m["state"] for m in msgs if m["type"] == "recording"][-1] == "off"  # no stray "on" after "off"
    httpd.server_close()


def test_flags_and_typed_notes_use_the_same_clock_as_the_audio(tmp_path, monkeypatch):
    httpd, st = _app(tmp_path)
    monkeypatch.setattr(engine, "load_model", lambda name, progress=None: (time.sleep(1.2), fakes.Model())[1])
    _record(st)
    time.sleep(0.6)
    t = st.rec_elapsed()
    assert t == pytest.approx(st.engine.elapsed(), abs=0.2)
    assert t < 1.1  # the 1.2 s the model took to load don't count: line times start when the microphone does
    st.stop_recording()
    assert _wait(lambda: st.rec is None)
    httpd.server_close()


# ---- live notes
def _live_session(tmp_path):
    sess = store.Session.create("ACC", "t", root=tmp_path)
    for i in range(12):
        sess.add_segment(i * 5, i * 5 + 4, "word " * 10, "Mic")
    return sess


def test_live_notes_giving_up_does_not_change_the_saved_setting(tmp_path, monkeypatch):
    httpd, st = _app(tmp_path, live_notes_min=5)
    monkeypatch.setattr(power, "low_memory", lambda: False)
    monkeypatch.setattr(llm, "rolling_notes", lambda text, model: (_ for _ in ()).throw(llm.OllamaError("Ollama isn't running.")))
    st.rec, st.last_live, st.live_t = _live_session(tmp_path), 0.0, 0.0
    st._maybe_live_notes()
    assert _wait(lambda: not st.live_busy and st.live_notes_off)
    assert st.settings["live_notes_min"] == 5  # still on for the next recording
    st.rec = None
    httpd.server_close()


def test_live_notes_wait_on_a_computer_with_8gb(tmp_path, monkeypatch):
    httpd, st = _app(tmp_path, live_notes_min=5)
    monkeypatch.setattr(power, "low_memory", lambda: True)
    called = []
    monkeypatch.setattr(llm, "rolling_notes", lambda text, model: called.append(1) or "- x")
    st.rec, st.last_live, st.live_t = _live_session(tmp_path), 0.0, 0.0
    st._maybe_live_notes()
    time.sleep(0.3)
    assert not called and st.live_notes_off and st.settings["live_notes_min"] == 5
    st.rec = None
    httpd.server_close()


# ---- notes that couldn't be written
def test_quiet_notes_that_cant_be_written_say_why_and_still_back_up(tmp_path, monkeypatch):
    httpd, st = _app(tmp_path)
    sid = next(s.folder.name for s in store.list_sessions(tmp_path) if s.segments)
    monkeypatch.setattr(llm, "check_model", lambda m: (_ for _ in ()).throw(llm.OllamaError("The AI model 'x' isn't downloaded yet. Run: ollama pull x")))
    backed = []
    monkeypatch.setattr(st, "backup_now", lambda quiet=True: backed.append(1))
    sub = st.hub.subscribe()
    job = st.make_notes(sid, quiet=True)
    assert _wait(lambda: job["done"])
    assert not job["error"] and backed
    msgs = []
    while not sub.empty():
        msgs.append(json.loads(sub.get_nowait()))
    assert any(m["type"] == "toast" and "ollama pull x" in m["text"] for m in msgs)  # says what is wrong, not just "Ollama isn't running"
    httpd.server_close()


# ---- the menu-bar / tray icon
def test_quitting_from_the_tray_while_recording_asks_to_stop_first():
    class S:
        recording, starting, quit_event = True, False, threading.Event()
    assert "Stop the recording first" in tray.do(S, "quit", lambda: None)
    assert not S.quit_event.is_set()
    S.recording = False
    assert tray.do(S, "quit", lambda: None) == "" and S.quit_event.is_set()
