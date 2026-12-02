import sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import fakes
from lt import engine, offline, power, state, store


def test_battery_model_choice():
    assert power.battery_model("turbo") == "small" and power.battery_model("medium") == "small"
    assert power.battery_model("base") == "base" and power.battery_model("tiny") == "tiny"


def test_switch_waits_for_two_matching_readings():
    sw = power.PowerSwitch("turbo")
    assert sw.update(False) is None                 # plugged in, nothing to do
    assert sw.update(True) is None                  # first unplugged reading: wait
    assert sw.update(False) is None                 # flicker back: forget it
    assert sw.update(True) is None and sw.update(True) == "small"
    assert sw.update(True) is None                  # already small
    assert sw.update(False) is None and sw.update(False) == "turbo"
    assert power.PowerSwitch("small").update(True) is None  # nothing smaller to go to


def test_offline_check_includes_battery_model_only_when_on(monkeypatch):
    monkeypatch.setattr(engine, "resolve_model", lambda n: "turbo")
    assert [n for n, _ in offline.speech_names({"battery_mode": False})] == ["turbo"]
    assert [n for n, _ in offline.speech_names({"battery_mode": True})] == ["turbo", "small"]


def test_engine_switch_model_swaps_the_model(tmp_path, monkeypatch):
    loaded = []
    monkeypatch.setattr(engine, "load_model", lambda name, progress=None: loaded.append(name) or name)
    e = engine.Engine(store.Session.create("B1", root=tmp_path), lambda i, s: None, lambda m: None)
    e.model = "turbo"
    e.switch_model("small")
    assert e.model == "small" and loaded == ["small"]


def test_recording_follows_the_charger(tmp_path, monkeypatch):
    fakes.install(tmp_path, pace=0.01)
    loaded = []
    monkeypatch.setattr(engine, "load_model", lambda name, progress=None: loaded.append(name) or fakes.Model())
    monkeypatch.setattr(engine, "resolve_model", lambda n: "turbo")
    monkeypatch.setattr(offline, "speech_ready", lambda n: True)
    plugged = {"on_battery": True}
    monkeypatch.setattr(power, "on_battery", lambda: plugged["on_battery"])
    monkeypatch.setattr(state.AppState, "POWER_POLL", 0.05, raising=False)
    from lt import web
    httpd, st = web.make_server()
    st.settings["battery_mode"] = True
    st.settings["auto_notes"] = False
    st.start_recording(False, True, "")
    for _ in range(100):
        if st.recording and loaded:
            break
        time.sleep(0.05)
    assert loaded[0] == "small"            # unplugged at the start: the smaller model
    plugged["on_battery"] = False
    for _ in range(100):
        if "turbo" in loaded:
            break
        time.sleep(0.05)
    assert loaded[-1] == "turbo"           # plugged in: back to the chosen one
    st.stop_recording()
    httpd.server_close()


def test_battery_mode_is_off_by_default_and_skipped_without_the_model(tmp_path, monkeypatch):
    from lt import config, web
    assert config.DEFAULT_SETTINGS["battery_mode"] is False
    fakes.install(tmp_path)
    httpd, st = web.make_server()
    monkeypatch.setattr(offline, "speech_ready", lambda n: False)
    assert st._battery_switch("turbo") is None          # off
    st.settings["battery_mode"] = True
    assert st._battery_switch("turbo") is None          # on, but 'small' isn't downloaded: no surprise download
    monkeypatch.setattr(offline, "speech_ready", lambda n: True)
    assert st._battery_switch("turbo").low == "small"
    assert st._battery_switch("small") is None
    httpd.server_close()
