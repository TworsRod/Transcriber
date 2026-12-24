"""The two translate switches and the two battery switches became one each, and distil-large-v3 is gone."""
import json
import time
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))
import fakes
from lt import config, engine


def test_old_saved_choices_carry_over(tmp_path, monkeypatch):
    f = tmp_path / "settings.json"
    f.write_text(json.dumps({"live_translate": True, "battery_saver": False,
                             "per_device": {config.machine_id(): {"whisper_model": "distil-large-v3"}}}))
    monkeypatch.setattr(config, "SETTINGS_FILE", f)
    s = config.load_settings()
    assert s["translate_to_en"] is True and s["whisper_model"] == "turbo" and "live_translate" not in s
    assert "distil-large-v3" not in engine.WHISPER_MODELS


def test_the_one_translate_switch_follows_the_language(tmp_path, monkeypatch):
    fakes.install(tmp_path, pace=0.01)
    from lt import web
    httpd, st = web.make_server()
    started = []
    monkeypatch.setattr(engine.Engine, "start", lambda self, sources, model, lang, translate, *a: started.append((lang, translate, self.live_translate)))
    st.settings.update(translate_to_en=True, auto_notes=False)
    for language in ("English", "Vietnamese", "Auto-detect"):
        st.settings["language"] = language
        st.start_recording(False, True, "")
        for _ in range(200):
            if len(started) and not st.starting:
                break
            time.sleep(0.02)
        st.stop_recording()
        for _ in range(200):
            if not st.recording:
                break
            time.sleep(0.02)
    # English and Auto-detect: only other languages are translated. Vietnamese: everything.
    assert started == [("en", False, True), ("vi", True, False), (None, False, True)]
    httpd.server_close()
