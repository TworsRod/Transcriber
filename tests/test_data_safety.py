"""Data safety from the bug sweep: files and recordings must survive mistakes, crashes and a second copy of the app."""
import http.client
import json
import sys
import threading
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fakes
from lt import audio, backup, maintenance, projects, store, web


# ---- "learned" corrections
def test_learned_corrections_never_rewrite_numbers_or_everyday_words(tmp_path):
    p = projects.Project("ACC201", root=tmp_path)
    assert p.learn("IFRS 15 applies here", "IFRS 16 applies here") == {}
    assert p.learn("there goal is clear", "their goal is clear") == {}
    assert p.learn("the sfri sixteen rules", "the SFRS 16 rules") == {"sfri sixteen": "SFRS 16"}  # a real mishearing still sticks
    # rules an older version saved are not applied any more either
    (p.folder / "corrections.json").write_text(json.dumps({"15": "16", "there": "their", "sfri sixteen": "SFRS 16"}), encoding="utf-8")
    assert p.fix("A 15% rate, there is sfri sixteen on page 15.") == "A 15% rate, there is SFRS 16 on page 15."


# ---- deleting a course file must stay inside the course's folder
@pytest.mark.parametrize("name", ["../../../settings.json", "..", ".", "", "a/../../../../settings.json", "..\\..\\..\\settings.json"])
def test_removing_a_course_file_cannot_reach_outside_its_folder(tmp_path, name):
    p = projects.Project("ACC201", root=tmp_path)
    p._ensure()
    (tmp_path / "settings.json").write_text("{}")
    (p.files_dir / "slides.pdf").write_bytes(b"x")
    p.remove_file(name)
    assert (tmp_path / "settings.json").exists() and (p.files_dir / "slides.pdf").exists()
    p.remove_file("slides.pdf")
    assert not (p.files_dir / "slides.pdf").exists()


def test_the_delete_route_refuses_a_path_hidden_in_the_address(tmp_path):
    fakes.install(tmp_path, pace=0.002)
    httpd, state = web.make_server()
    state.token = "tok"
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        (tmp_path / "settings.json").write_text("{}")
        proj = projects.Project("ACC201")
        proj._ensure()
        c = http.client.HTTPConnection("127.0.0.1", httpd.server_address[1], timeout=10)
        c.request("DELETE", "/api/modules/ACC201/files/..%2f..%2f..%2fsettings.json", headers={"Cookie": "lt=tok"})
        c.getresponse().read()
        assert (tmp_path / "settings.json").exists()
    finally:
        httpd.shutdown()


# ---- "Delete everything" and backups
def test_wipe_also_removes_leftover_uploads_and_sharing_keys(tmp_path):
    for d in (".tmp", "phone"):
        (tmp_path / d).mkdir()
        (tmp_path / d / "x").write_bytes(b"private")
    maintenance.wipe(tmp_path)
    assert not (tmp_path / ".tmp").exists() and not (tmp_path / "phone").exists()


def test_a_backup_never_copies_the_phone_sharing_key(tmp_path):
    src = tmp_path / "notes"
    (src / "phone").mkdir(parents=True)
    (src / "phone" / "key.pem").write_text("secret")
    (src / "a").mkdir()
    (src / "a" / "meta.json").write_text("{}")
    backup.run(tmp_path / "dest", src)
    assert not list((tmp_path / "dest").rglob("key.pem")) and list((tmp_path / "dest").rglob("meta.json"))


# ---- recordings
def test_a_mix_that_stops_half_way_leaves_the_parts_and_no_short_audio_file(tmp_path, monkeypatch):
    a, b, out = tmp_path / "audio_a.wav", tmp_path / "audio_b.wav", tmp_path / "audio.wav"
    for p in (a, b):
        audio.write_wav(p, np.full(16000 * 70, 0.01, dtype=np.float32))
    real, calls = audio.write_block, {"n": 0}

    def flaky(w, x):
        calls["n"] += 1
        if calls["n"] == 2:
            raise OSError(28, "No space left on device")
        return real(w, x)
    monkeypatch.setattr(audio, "write_block", flaky)
    with pytest.raises(OSError):
        audio.mix_wavs([a, b], out)
    assert a.exists() and b.exists() and not out.exists() and not list(tmp_path.glob("*.part"))
    monkeypatch.undo()
    assert audio.mix_wavs([a, b], out) and out.exists() and not a.exists() and not b.exists()
    assert audio.wav_duration(out) == pytest.approx(70, abs=0.1)


def test_only_one_copy_of_the_app_can_hold_the_lock(tmp_path):
    first = store.single_instance(tmp_path / ".lock")
    assert first
    assert store.single_instance(tmp_path / ".lock") is None  # a second copy must stand aside, not "recover" the first one's recording
    first.close()
    again = store.single_instance(tmp_path / ".lock")
    assert again
    again.close()


def test_a_damaged_segments_file_is_set_aside_and_rebuilt_from_the_transcript(tmp_path):
    s = store.Session.create("ACC", "t", root=tmp_path)
    for i, line in enumerate(["one two", "three four", "five six"]):
        s.add_segment(i * 5, i * 5 + 4, line, "Mic")
    s.save()
    (s.folder / "segments.json").write_text('[{"t0": 0.0, "t1": 4.0, "te', encoding="utf-8")  # cut short by a power cut in an older version
    loaded = store.Session.load(s.folder)
    assert [g["text"] for g in loaded.segments] == ["one two", "three four", "five six"]
    assert [g["t0"] for g in loaded.segments] == [0.0, 5.0, 10.0]
    assert (s.folder / "segments.damaged.json").exists()
    assert len(json.loads((s.folder / "segments.json").read_text(encoding="utf-8"))) == 3  # healed for next time
