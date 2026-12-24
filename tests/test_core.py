import io, json, os, sys, tempfile, threading, zipfile, wave
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
import numpy as np
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from lt import store, rag, exporters, audio, llm, updater, config


def mk_session(root):
    s = store.Session.create("ACC201", "Lecture 3", root=root)
    s.add_segment(5, 9, "Depreciation allocates the cost of an asset over its useful life.", "Mic")
    s.add_segment(0, 4, "Welcome to week three on IFRS sixteen leases.", "Mic")
    s.add_segment(70, 80, "A lease liability is the present value of lease payments.", "Mic")
    s.save()
    return s


def test_store_and_search(tmp_path):
    s = mk_session(tmp_path)
    assert [g["t0"] for g in s.segments] == [0, 5, 70]  # sorted
    s2 = store.Session.load(s.folder)
    assert len(s2.segments) == 3 and s2.meta["module"] == "ACC201"
    hits = store.search("lease liability", [s2])
    assert len(hits) == 1 and hits[0][1] == 2
    assert store.search("nothing here", [s2]) == []
    assert store.fmt_time(3725) == "1:02:05" and store.fmt_time(65) == "01:05"
    assert [x.folder for x in store.list_sessions(tmp_path)] == [s.folder]


def test_rag(tmp_path):
    s = mk_session(tmp_path)
    ch = rag.chunks_for(s, words=10)
    top = rag.rank("what is a lease liability", ch, k=1)
    assert "lease liability" in top[0]["text"]


def test_exports(tmp_path):
    s = mk_session(tmp_path)
    notes = "## Summary\nA **short** summary.\n\n## Key points\n- Depreciation: *spread* cost\n* Leases\n"
    for ext in (".docx", ".pdf", ".md"):
        p = exporters.export(s, tmp_path / f"x{ext}", notes)
        assert p.stat().st_size > 200
    import docx
    d = docx.Document(str(tmp_path / "x.docx"))
    txt = "\n".join(p.text for p in d.paragraphs)
    assert "Key points" in txt and "[01:10]" in txt and "short" in txt
    assert "**[00:00]**" in (tmp_path / "x.md").read_text()


def test_segmenter_and_wav(tmp_path):
    rng = np.random.default_rng(0)
    sp = lambda sec: (rng.standard_normal(int(16000 * sec)) * 0.1).astype(np.float32)
    q = lambda sec: np.zeros(int(16000 * sec), dtype=np.float32)
    seg = audio.Segmenter()
    out = []
    for blk in [q(2), sp(2), sp(2), q(1), sp(3), q(1)]:
        for i in range(0, len(blk), 4000):
            g = seg.feed(blk[i:i + 4000])
            if g: out.append(g)
    g = seg.flush()
    if g: out.append(g)
    assert out and out[0][0] >= 0
    assert all(out[i][0] < out[i + 1][0] for i in range(len(out) - 1))
    a, b = tmp_path / "a.wav", tmp_path / "b.wav"
    audio.write_wav(a, sp(3)); audio.write_wav(b, sp(5))
    audio.mix_wavs([a, b], tmp_path / "m.wav")
    assert abs(audio.wav_duration(tmp_path / "m.wav") - 5) < 0.1 and not a.exists()


class FakeOllama(BaseHTTPRequestHandler):
    prompts = []
    def log_message(self, *a): pass
    def do_GET(self):
        body = json.dumps({"models": [{"name": "llama3.2:3b"}]}).encode()
        self.send_response(200); self.end_headers(); self.wfile.write(body)
    def do_POST(self):
        n = int(self.headers["Content-Length"]); req = json.loads(self.rfile.read(n))
        FakeOllama.prompts.append(req["prompt"])
        self.send_response(200); self.end_headers()
        # like the real thing: the answer, then a closing line that says it is finished
        self.wfile.write((json.dumps({"response": " ok:" + str(len(FakeOllama.prompts)), "done": False}) + "\n"
                          + json.dumps({"response": "", "done": True}) + "\n").encode())


def test_llm(tmp_path, monkeypatch):
    srv = HTTPServer(("127.0.0.1", 0), FakeOllama)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setattr(config, "OLLAMA_URL", f"http://127.0.0.1:{srv.server_port}")
    assert llm.models() == ["llama3.2:3b"]
    llm.check_model("llama3.2:3b")
    try: llm.check_model("nope"); assert False
    except llm.OllamaError as e: assert "ollama pull nope" in str(e)
    asked = len(FakeOllama.prompts)
    long = llm.make_notes("word " * 6000, "llama3.2:3b")  # 3 parts and one overview, merged into one set
    assert len(FakeOllama.prompts) == asked + 4 and long.startswith("## Summary") and "# Part" not in long
    assert llm.translate("## Hi\n- a\n- b", "French", "llama3.2:3b").startswith("ok")
    s = mk_session(tmp_path)
    ans, src = llm.ask("lease liability?", rag.rank("lease liability", rag.chunks_for(s, 10)), "llama3.2:3b")
    assert ans.startswith("ok") and src and "Lease" not in FakeOllama.prompts[-1][:0]
    assert "Question: lease liability?" in FakeOllama.prompts[-1]
    srv.shutdown()


def test_updater(tmp_path, monkeypatch):
    app = tmp_path / "app"; app.mkdir()
    (app / "app.py").write_text("old"); (app / "start.bat").write_text("OLDBAT"); (app / "requirements.txt").write_bytes(b"numpy\n")
    (app / ".venv").mkdir(); (app / ".venv" / "keep").write_text("x")
    zbuf = io.BytesIO()
    with zipfile.ZipFile(zbuf, "w") as z:
        z.writestr("Transcriber-main/app.py", "new"); z.writestr("Transcriber-main/start.bat", "NEWBAT")
        z.writestr("Transcriber-main/new.bat", "added"); z.writestr("Transcriber-main/requirements.txt", "numpy\n")
        z.writestr("Transcriber-main/lt/x.py", "x"); z.writestr("Transcriber-main/VERSION", "9.9.9")
    z_path = tmp_path / "z.zip"; z_path.write_bytes(zbuf.getvalue())
    changed = updater.apply_update(z_path.as_uri(), app)
    assert (app / "app.py").read_text() == "new" and (app / "lt" / "x.py").exists()
    assert (app / "start.bat").read_text() == "OLDBAT" and not (app / "new.bat").exists()  # launchers are never touched
    assert (app / ".venv" / "keep").exists() and "requirements.txt" not in changed
    assert updater.vtuple("1.10.0") > updater.vtuple("1.9.2")
    bad = tmp_path / "bad.zip"
    with zipfile.ZipFile(bad, "w") as z: z.writestr("a/b.txt", "x")
    try: updater.apply_update(bad.as_uri(), app); assert False
    except RuntimeError: pass
    assert updater.update_available("http://127.0.0.1:1") is None


def test_diarize_assign_and_rename(tmp_path):
    from lt import diarize
    s = store.Session.create("D", root=tmp_path)
    s.add_segment(0, 4, "hello class", "Mic")
    s.add_segment(5, 9, "yes professor", "Mic")
    s.add_segment(10, 12, "next slide", "Mic")
    s.add_segment(30, 31, "no overlap", "Mic")
    turns = [(0, 4.5, 3), (4.5, 9.5, 1), (9.5, 12, 3)]
    assert diarize.assign_speakers(s.segments, turns) == 2
    assert [g["speaker"] for g in s.segments] == ["Speaker 1", "Speaker 2", "Speaker 1", ""]
    assert diarize.speakers_in(s) == ["Speaker 1", "Speaker 2"]
    assert diarize.rename_speaker(s, "Speaker 2", "Prof Tan") == 1
    s2 = store.Session.load(s.folder)
    assert s2.segments[1]["speaker"] == "Prof Tan" and "Prof Tan:" in s2.plain_text()
    assert s2.meta["multi_source"] is False


def test_crash_recovery(tmp_path):
    import shutil, wave
    import numpy as np
    from lt import audio
    s = store.Session.create("ACC", root=tmp_path)
    s.meta["recording"] = True
    s.add_segment(0, 2, "before the crash", "Mic")
    s.save()
    part = s.folder / "audio_Mic.wav"
    w = audio.open_wav_writer(part)
    audio.write_block(w, np.random.default_rng(0).standard_normal(16000 * 3).astype(np.float32) * 0.1)
    audio.flush_wav(w)
    shutil.copy(part, s.folder / "frozen.wav")   # what the disk holds if the power dies now
    w.close(); part.unlink()
    (s.folder / "frozen.wav").rename(part)
    assert store.recover_interrupted(tmp_path) == [s.folder.name]
    s2 = store.Session.load(s.folder)
    assert s2.has_audio and abs(audio.wav_duration(s2.audio_path) - 3) < 0.1
    assert s2.meta["recovered"] and not s2.meta["recording"] and s2.segments[0]["text"] == "before the crash"
    assert store.recover_interrupted(tmp_path) == []


def test_templates_and_own_notes(monkeypatch):
    from lt import llm
    seen = []
    monkeypatch.setattr(llm, "generate", lambda m, p, timeout=0, **kw: seen.append(p) or "ok")
    llm.make_notes("they decided x", "m", template="meeting", mine="- ask about budget")
    assert "Action items" in seen[0] and "meeting transcript" in seen[0] and "ask about budget" in seen[0]
    llm.make_notes("lecture words", "m")
    assert "Likely exam points" in seen[1]


def test_selftest_storage_and_long_notes(tmp_path, monkeypatch):
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import fakes
    from lt import llm, maintenance, selftest, engine, audio
    fakes.install(tmp_path, pace=0.001)
    res = selftest.run("llama3.2:3b", "base")
    assert {r["name"] for r in res} == {"Microphone", "Computer audio", "Notes AI", "Speed"} and all(r["ok"] for r in res), res
    s = store.list_sessions(tmp_path)[0]
    audio.write_wav(s.audio_path, __import__("numpy").zeros(16000, dtype="float32"))
    u = maintenance.usage(tmp_path)
    assert u["audio"] > 0 and u["notes"] == 4
    assert maintenance.delete_audio(sid=s.folder.name, root=tmp_path) > 0 and not s.has_audio
    maintenance.wipe(tmp_path)
    assert store.list_sessions(tmp_path) == []
    seen = []
    monkeypatch.setattr(llm, "generate", lambda m, p, timeout=0, **kw: seen.append(p) or "ok")
    llm.make_notes("word " * 6000, "m")
    assert len(seen) == 4 and "overall summary" in seen[-1]


def test_history_ics_and_flags(tmp_path, monkeypatch):
    from lt import exporters, llm
    s = store.Session.create("X", root=tmp_path)
    s.save_notes("first")
    s.save_notes("second", force=True)
    s.save_notes("third", force=True)
    v = s.versions()
    assert len(v) == 2 and s.read_text("notes.md") == "third"
    s.restore_version(v[-1]["id"])
    assert s.read_text("notes.md") == "first"
    ics = exporters.to_ics([("Read ch 7, part 1", "2026-12-05")])
    assert "DTSTART;VALUE=DATE:20261205" in ics and "DTEND;VALUE=DATE:20261206" in ics and "ch 7\\, part" in ics
    monkeypatch.setattr(llm, "generate", lambda m, p, timeout=0, **kw: 'Sure: [{"title": "Essay", "date": "2026-12-01"}, {"title": "bad", "date": "soon"}]')
    assert llm.deadlines("x", "2026-11-28", "m") == [("Essay", "2026-12-01")]
    from lt import state
    s.meta["flags"] = [20.0]
    s.add_segment(0, 3, "intro", "M"); s.add_segment(10, 18, "this will be tested", "M"); s.add_segment(60, 70, "later", "M")
    assert state.flagged_lines(s) == ["this will be tested"]


def test_noise_corrections_and_polish(tmp_path, monkeypatch):
    import numpy as np, sys
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import fakes
    from lt import audio, projects, importer
    rng = np.random.default_rng(0)
    t = np.arange(16000 * 4) / 16000
    speech = (np.sin(2 * np.pi * 300 * t) * (t % 1 < 0.5) * 0.3).astype(np.float32)
    noisy = speech + (rng.standard_normal(len(t)) * 0.05).astype(np.float32)
    quiet = np.concatenate([noisy[:8000], np.zeros(0)])
    clean = audio.denoise(noisy)
    gap = slice(int(0.6 * 16000), int(0.9 * 16000))  # a pause: only background noise
    assert np.std(clean[gap]) < 0.5 * np.std(noisy[gap]) and len(clean) == len(noisy)
    # learning from a fixed line
    monkeypatch.setattr(projects.config, "DATA_DIR", tmp_path)
    p = projects.Project("ACC201")
    assert p.learn("the sfri sixteen rules", "the SFRS 16 rules") == {"sfri sixteen": "SFRS 16"}
    assert p.fix("Today SFRI Sixteen applies") == "Today SFRS 16 applies"
    assert "SFRS 16" in p.terms
    assert "Singapore" in projects.glossary_for("ACC201", "", accent="singapore")
    assert "Vietnamese" in projects.glossary_for("ACC201", "", accent="vietnamese")
    # polish replaces the transcript, keeps a backup
    fakes.install(tmp_path / "d", pace=0.001)
    s = store.list_sessions(tmp_path / "d")[0]
    audio.write_wav(s.audio_path, noisy)
    monkeypatch.setattr(importer, "load_model", lambda name, progress=None: fakes.Model())
    n = importer.repolish(s, "small", "en", "", lambda m: None)
    assert n >= 1 and (s.folder / "segments_before_polish.json").exists() and s.meta["polished_with"] == "small"


def test_backup_and_model_choice(tmp_path):
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import fakes
    from lt import backup, power
    src, dest = tmp_path / "notes", tmp_path / "usb"
    fakes.install(src, pace=0.001)
    n = backup.run(dest, src)
    assert n > 10 and (dest / "Live Transcriber backup" / "settings.json").exists() is False
    assert backup.run(dest, src) == 0           # nothing changed, nothing copied
    s = store.list_sessions(src)[0]; s.write_text("notes.md", "changed"); assert backup.run(dest, src) == 1
    try:
        backup.run(src / "inside", src); assert False
    except ValueError:
        pass
    assert [power.recommended_notes_model(g) for g in (4, 8, 16, 64)] == ["llama3.2:1b", "llama3.2:3b", "qwen2.5:7b", "qwen2.5:14b"]


def test_export_pptx_docx_pdf(tmp_path):
    from lt import exporters

    class S:  # minimal stand-in: exporters only read meta, segments, who(), timed
        meta = {"title": "Leases", "created": "2026-01-02T10:00:00", "duration": 60}
        segments = []
        timed = True

        def who(self, seg):
            return ""

    notes = "# Leases\n- **Lessee** records a right-of-use asset\n" + "\n".join(f"- point {i}" for i in range(8))
    groups = exporters.slide_groups(notes)
    assert groups[0][0] == "Leases" and len(groups[0][1]) == 6 and groups[1][0] == "Leases (cont.)"
    for ext in (".pptx", ".docx", ".pdf"):
        out = exporters.export(S(), tmp_path / f"x{ext}", notes, False)
        assert out.stat().st_size > 1000


def test_youtube_link_check():
    import pytest
    from lt import youtube
    assert youtube.check_url("youtu.be/abc123").startswith("https://youtu.be/")
    assert youtube.check_url(" https://www.youtube.com/watch?v=x ")
    for bad in ("", "https://evil.example/watch?v=x", "file:///etc/passwd", "http://127.0.0.1:8000/"):
        with pytest.raises(ValueError):
            youtube.check_url(bad)


def test_scrub_removes_personal_details():
    import getpass
    from lt import diag
    me = getpass.getuser()
    mail = "x" + "@" + "example" + ".org"
    text = f"File C:\\Users\\{me}\\TranscribeNotes\\x.py and /home/{me}/a, mail {mail}, ip 192.168.1.20, Yeti Mic, cookie=abc123"
    out = diag.scrub(text, extra=["Yeti Mic"])
    for secret in ("@", "192.168.1.20", "Yeti Mic", "abc123"):
        assert secret not in out
    assert mail not in out
    if len(me) > 2:
        assert me not in out


def test_update_can_be_rolled_back(tmp_path, monkeypatch):
    import io, zipfile
    from lt import updater
    app = tmp_path / "app"
    app.mkdir()
    (app / "app.py").write_text("old")
    (app / "VERSION").write_text("1.0.0")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("r/app.py", "new")
        z.writestr("r/VERSION", "1.0.1")
        z.writestr("r/extra.txt", "added")
    zpath = tmp_path / "u.zip"
    zpath.write_bytes(buf.getvalue())
    monkeypatch.setattr(updater, "_urlopen", lambda url, timeout=20: open(zpath, "rb"))
    monkeypatch.setattr(updater.config, "app_version", lambda: "1.0.0")
    assert updater.apply_update(zip_url="x", app_dir=app)
    assert (app / "app.py").read_text() == "new" and (app / "extra.txt").exists()
    assert updater.rollback_info(app) == "1.0.0"
    assert updater.rollback(app) == "1.0.0"
    assert (app / "app.py").read_text() == "old" and not (app / "extra.txt").exists()
    assert updater.rollback_info(app) is None


def test_gpu_never_blocks_cpu(monkeypatch):
    from lt import gpu
    gpu._cache.clear()
    monkeypatch.setattr(gpu, "_libs_load", lambda: "cublas64_12.dll")
    class FakeCT:
        __version__ = "0"
        @staticmethod
        def get_cuda_device_count():
            return 1
    import sys
    monkeypatch.setitem(sys.modules, "ctranslate2", FakeCT)
    r = gpu.status("small", refresh=True)
    assert r["ok"] is False and "cublas64_12.dll" in r["summary"]


def test_chapters_parse_and_blocks():
    from lt import llm
    reply = "Here you go:\n00:00 | Intro\n**05:30** - Lease basics\n04:00 | out of order\n12:10 | Journal entries\n99:00 | too late\nnot a line"
    ch = llm.parse_chapters(reply, 1800)
    assert [c["t"] for c in ch] == [0, 330, 730] and ch[1]["title"] == "Lease basics"
    assert llm.parse_chapters("00:10 | Only one", 600) == []
    segs = [{"t0": i * 30, "t1": i * 30 + 25, "text": f"word{i} " * 80} for i in range(40)]
    blocks = llm.chapter_blocks(segs, 1200)
    assert blocks.count("[") == 20 and len(blocks.split()) < 1500


def test_window_choice_is_automatic_and_never_arbitrary():
    from lt import windowcap as wc
    wins = [{"id": 1, "app": "notepad.exe", "title": "private.txt", "w": 900, "h": 700, "pid": 5},
            {"id": 2, "app": "chrome.exe", "title": "Bank - Google Chrome", "w": 1400, "h": 900, "pid": 6},
            {"id": 3, "app": "Zoom.exe", "title": "Zoom Meeting", "w": 1280, "h": 720, "pid": 7},
            {"id": 4, "app": "Zoom.exe", "title": "Zoom", "w": 400, "h": 300, "pid": 7}]
    w, why = wc.find_lesson_window(wins, playing=[])
    assert w["id"] == 3 and why == "app"
    w, why = wc.find_lesson_window(wins[:2], playing=["notepad"])
    assert w["id"] == 1 and why == "audio"
    w, why = wc.find_lesson_window(wins[:2], playing=[])   # nothing known is playing: never guess
    assert w is None
    assert wc.is_browser("msedge.exe") and not wc.is_browser("Zoom.exe")
    assert wc.browser_tab_key("Lecture 3 - YouTube and 2 more pages - Personal - Microsoft Edge") == "lecture 3 - youtube"


def test_windows_and_mac_backends_never_crash():
    """On the real Windows/macOS test machines this exercises the actual window APIs (listing and grabbing)."""
    from lt import windowcap as wc
    wins = wc.list_windows()
    assert isinstance(wins, list)
    for w in wins[:3]:
        img = wc.grab(w)
        assert img is None or img.size[0] > 0


def test_slide_watcher_saves_changes_only_and_pauses_when_hidden(tmp_path):
    from PIL import Image
    from lt import slides
    state = {"img": Image.new("RGB", (640, 360), (255, 255, 255)), "alive": True, "title": "Lesson - Google Chrome"}
    clock = {"t": 0.0}
    log = []
    win = {"id": 1, "app": "chrome.exe", "title": "Lesson - Google Chrome", "w": 640, "h": 360}
    w = slides.SlideWatcher(tmp_path, lambda: clock["t"], log.append, interval=99, finder=lambda: (win, "audio"),
                            grab=lambda _w: state["img"] if state["alive"] else None, alive=lambda _w: state["alive"],
                            title_of=lambda _w: state["title"])
    (tmp_path / "slides").mkdir()
    def step(dt=7):
        clock["t"] += dt
        w.last_search = 0
        w.tick()
    step(); step()                                   # first slide is saved once; the same picture again is ignored
    assert len(w.saved) == 1
    state["img"] = Image.new("RGB", (640, 360), (10, 10, 10)); step()   # changed, but not steady yet
    assert len(w.saved) == 1
    step(); assert len(w.saved) == 2                 # steady: saved
    state["title"] = "Bank - Google Chrome"; state["img"] = Image.new("RGB", (640, 360), (200, 0, 0))
    step(); step(); assert len(w.saved) == 2         # another tab in the same browser: nothing captured
    assert "another tab" in log[-1]
    state["title"] = "Lesson - Google Chrome"; state["alive"] = False
    step(); assert "paused" in log[-1] and len(w.saved) == 2   # hidden window: nothing captured, no screen fall-back
    assert slides.load(tmp_path)[0]["file"] == "slide_001.jpg" and (tmp_path / "slides" / "slide_002.jpg").exists()


def test_tray_menu_follows_recording_state_and_survives_missing_screen():
    import threading
    from lt import tray

    class St:
        recording, starting = False, False
        settings = {"use_mic": True, "use_computer": False, "module": "ACC201", "capture_slides": False}
        quit_event = threading.Event()
        calls = []
        def start_recording(self, *a, **k): self.calls.append(("start", a, k)); self.recording = True
        def stop_recording(self): self.calls.append("stop"); self.recording = False
        paused = False
        def pause_recording(self): self.paused = True
        def resume_recording(self): self.paused = False
    s = St()
    assert tray.menu_items(s)[1] == ("Start recording", "start")
    opened = []
    assert tray.do(s, "start", lambda: opened.append(1)) == "" and s.calls[0][1][2] == "ACC201" and opened
    assert tray.menu_items(s)[1] == ("Pause recording", "pause")
    tray.do(s, "pause", lambda: None)
    assert tray.menu_items(s)[1] == ("Resume recording", "resume")
    tray.do(s, "resume", lambda: None)
    assert tray.menu_items(s)[2] == ("Stop recording", "stop")
    tray.do(s, "stop", lambda: None)
    assert s.calls[-1] == "stop"
    s.start_recording = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("No microphone found."))
    assert tray.do(s, "start", lambda: None) == "No microphone found."   # problems are shown, not crashed on
    tray.do(s, "quit", lambda: None)
    assert s.quit_event.is_set()
    icon = tray.make(s, lambda: None)      # None on Linux; a real icon object on Windows/Mac
    assert icon is None or hasattr(icon, "run")


def test_gpu_support_install_logic(tmp_path, monkeypatch):
    """The 1 GB download is faked; this checks where libraries are found, activated, and when the button is offered."""
    import os, sys, types
    from lt import gpu
    bin_dir = tmp_path / "nvidia" / "cublas" / ("bin" if sys.platform.startswith("win") else "lib")
    bin_dir.mkdir(parents=True)
    (bin_dir / "libx.txt").write_text("not a library")
    fake = types.ModuleType("nvidia")
    fake.__path__ = [str(tmp_path / "nvidia")]
    monkeypatch.setitem(sys.modules, "nvidia", fake)
    gpu._active.clear()
    assert gpu.dll_dirs() == [bin_dir]
    monkeypatch.setenv("PATH", "/usr/bin")
    gpu.activate()
    assert os.environ["PATH"].startswith(str(bin_dir))
    # install: refuses where there is no NVIDIA card, and when disk space is short
    import pytest
    class CT:
        __version__ = "4"
        @staticmethod
        def get_cuda_device_count(): return 1
    monkeypatch.setitem(sys.modules, "ctranslate2", CT)
    monkeypatch.setattr(gpu.sys, "platform", "win32")
    monkeypatch.setattr(gpu.shutil, "disk_usage", lambda p: types.SimpleNamespace(free=1 * 2 ** 30))
    with pytest.raises(RuntimeError, match="free"):
        gpu.install("small")
    monkeypatch.setattr(gpu.shutil, "disk_usage", lambda p: types.SimpleNamespace(free=50 * 2 ** 30))
    seen = []
    monkeypatch.setattr(gpu, "_pip_run", lambda args, progress, label, size=None: seen.append(args) or True)
    monkeypatch.setattr(gpu, "status", lambda model=None, refresh=False: {"ok": True})
    monkeypatch.setattr("lt.engine.reset_model", lambda: None)
    assert "NVIDIA card is on" in gpu.install("small")
    assert seen[0][0] == "install" and any("cudnn" in a for a in seen[0])
    monkeypatch.setattr(gpu.sys, "platform", "darwin")
    with pytest.raises(RuntimeError):
        gpu.install("small")
    assert gpu.info()["can_install"] is False       # never offered on a Mac


def test_slide_notes_outline_and_factcheck(tmp_path):
    from lt import factcheck, llm
    pages = [{"file": "week3.pptx", "loc": f"slide {i}", "text": t} for i, t in enumerate(
        ["Lease accounting\nIFRS 16 overview", "Right-of-use asset\nInitial measurement", "Amortisation schedule and depreciation", "Lessee obligations"], 1)]
    out = llm.slide_outline(pages)
    assert "1. Lease accounting" in out and "3. Amortisation schedule" in out and "(slide N)" in out
    assert llm.slide_outline(pages[:2]) == ""  # too few slides to be worth it
    assert llm.slide_outline([{"file": "n.docx", "loc": "slide 1", "text": "x"}] * 5) == ""  # only slides and PDFs
    segs = [{"text": "Today the lessee records a deprecation charge.", "t0": 0, "t1": 3},
            {"text": "Amortization of the asset follows. The deprecation is straight line.", "t0": 3, "t1": 6},
            {"text": "Lessees and lessors both matter.", "t0": 6, "t1": 8}]
    items = factcheck.find(segs, pages)
    assert [(i["word"], i["suggestion"]) for i in items] == [("deprecation", "depreciation")]  # spelling variants and plurals are left alone
    assert items[0]["count"] == 2 and items[0]["where"] == "slide 3"
    assert factcheck.find(segs, pages, ignored=["Deprecation"]) == []
    got = factcheck.auto_apply(segs, pages)  # the automatic version used by Improve transcript
    assert got == [("deprecation", "depreciation", 2)] and "deprecation" not in segs[1]["text"].lower()
    segs2 = [{"text": "The deprecation charge.", "t0": 0, "t1": 1}]
    assert factcheck.auto_apply(segs2, pages, ignored=["deprecation"]) == [] and "deprecation" in segs2[0]["text"]
    assert factcheck.apply(segs2, "deprecation", "depreciation") == 1
    assert "Depreciation" not in segs[0]["text"] and "depreciation charge" in segs[0]["text"]


def test_delete_hold_undo_and_flush(tmp_path, monkeypatch):
    from lt import trash
    (tmp_path / "n1").mkdir(); (tmp_path / "n1" / "meta.json").write_text("{}")
    trash.hold(tmp_path / "n1", tmp_path)
    assert not (tmp_path / "n1").exists() and (tmp_path / ".pending_delete" / "n1").exists()
    assert trash.restore("n1", tmp_path) and (tmp_path / "n1" / "meta.json").exists()
    trash.hold(tmp_path / "n1", tmp_path)
    monkeypatch.setattr(trash, "move_to_trash", lambda p: False)  # the Recycle Bin isn't available: nothing may be lost
    trash.flush(tmp_path)
    assert (tmp_path / "n1" / "meta.json").exists()
    trash.hold(tmp_path / "n1", tmp_path)
    monkeypatch.setattr(trash, "move_to_trash", lambda p: trash.delete_forever(p))
    trash.flush(tmp_path)
    assert not (tmp_path / "n1").exists() and not trash.restore("n1", tmp_path)


def test_whats_new_only_for_updaters():
    from lt import state
    rows = json.loads((config.APP_DIR / "whatsnew.json").read_text(encoding="utf-8"))
    top, older = rows[0]["v"], rows[1]["v"]
    assert state.whats_new({"onboarded": False}, top) == []  # brand new: nothing to show
    assert state.whats_new({"onboarded": True, "seen_version": top}, top) == []
    assert [r["v"] for r in state.whats_new({"onboarded": True, "seen_version": older}, top)] == [top]
    assert state.whats_new({"onboarded": True}, top)  # updating from before this feature existed



def test_selfcheck_fixes_once_a_day(tmp_path, monkeypatch):
    import time, fakes
    from lt import repair, selfcheck, web
    fakes.install(tmp_path)
    st = web.AppState()
    calls = []
    monkeypatch.setattr(repair, "broken", lambda: ["numpy"])
    monkeypatch.setattr(repair, "run", lambda progress=None: calls.append(1) or "ok")
    assert selfcheck.run(st, now=1_000_000) == ["numpy"]
    for _ in range(100):
        if calls:
            break
        time.sleep(0.05)
    assert calls == [1]
    assert selfcheck.run(st, now=1_000_100) == []  # already checked today
    monkeypatch.setattr(repair, "broken", lambda: [])
    assert selfcheck.run(st, now=1_000_000 + 2 * 86400) == []


def test_search_index_follows_the_files(tmp_path):
    from lt import index, store
    s = store.Session.create("ACC", "Leases", root=tmp_path)
    s.add_segment(0, 3, "The lessee records a right-of-use asset.", "Mic"); s.add_segment(4, 8, "Depreciation is straight line.", "Mic"); s.save()
    assert [(r[0] == s.folder.name, r[1]) for r in index.search("lessee asset", tmp_path)] == [(True, 0)]
    assert [r[1] for r in index.search("deprec", tmp_path)] == [1]  # words match by their start
    s.segments[1]["text"] = "Amortisation is straight line."; s.save()  # an edit is picked up
    assert index.search("deprec", tmp_path) == [] and len(index.search("amortisation", tmp_path)) == 1
    (tmp_path / ".index.db").write_bytes(b"not a database")  # damage: it is rebuilt, or the caller falls back
    res = index.search("lessee", tmp_path)
    assert res is None or len(res) == 1
    assert len(index.search("lessee", tmp_path)) == 1  # second try works on the rebuilt file
    import shutil; shutil.rmtree(s.folder)
    assert index.search("lessee", tmp_path) == []  # a deleted note leaves no words behind


def test_speaker_split_inside_a_line_and_mic_vs_computer():
    from lt import diarize
    segs = [{"t0": 0.0, "t1": 8.0, "text": "so that is the lease term and then yes I agree it starts today", "source": "Mic"}]
    turns = [(0.0, 4.0, 0), (4.2, 8.0, 1)]  # two people inside one line: A then B
    assert diarize.assign_speakers(segs, turns) == 2 and len(segs) == 2
    assert segs[0]["speaker"] == "Speaker 1" and segs[1]["speaker"] == "Speaker 2"
    assert " ".join(g["text"] for g in segs).split() == "so that is the lease term and then yes I agree it starts today".split()  # no word lost
    assert segs[0]["t1"] <= segs[1]["t0"]
    short = [{"t0": 0.0, "t1": 3.0, "text": "one two three four", "source": "Mic"}]  # a brief interruption doesn't cut a line
    assert diarize.assign_speakers(short, [(0.0, 2.6, 0), (2.6, 3.0, 1)]) == 1 and len(short) == 1
    two = [{"t0": 0, "t1": 3, "text": "hello", "source": "Mic"}, {"t0": 4, "t1": 7, "text": "hi there", "source": "Computer"}]
    assert diarize.assign_speakers(two, [(0, 3, 0), (4, 7, 0)]) == 1   # same voice cluster, one source each
    assert diarize.assign_speakers(two, [(0, 3, 0), (4, 7, 0)], by_source=True) == 2  # you versus the call


def test_name_a_source_applies_now_and_to_new_lines(tmp_path):
    from lt import diarize, store
    s = store.Session.create("", "x", root=tmp_path)
    s.add_segment(0, 2, "hello", "Mic"); s.add_segment(2, 4, "hi", "Mic (computer audio)")
    assert diarize.name_source(s, "Mic", "Rod") == 1
    assert [g["speaker"] for g in s.segments] == ["Rod", ""]
    s.add_segment(5, 6, "later line", "Mic")  # a line that arrives afterwards while recording
    assert s.segments[-1]["speaker"] == "Rod"
    assert diarize.name_source(s, "Mic", "Rod B") == 2  # renaming again changes all of that input's lines
    assert [g["speaker"] for g in s.segments] == ["Rod B", "", "Rod B"]


def test_live_clusterer_groups_voices_and_carries_names():
    import numpy as np
    from lt import diarize, livespk
    rng = np.random.default_rng(1)
    a, b = rng.normal(size=64), rng.normal(size=64)
    c = livespk.Clusterer()
    ids = [c.assign(v + rng.normal(scale=0.2, size=64)) for v in (a, b, a, a, b)]
    assert ids == [0, 1, 0, 0, 1]
    capped = livespk.Clusterer(max_speakers=2)
    assert [capped.assign(rng.normal(size=64)) for _ in range(6)].count(2) == 0  # never more people than the cap
    # after Stop, a new "Speaker k" takes the name the student chose for the person who mostly fills it
    segs = [{"t0": 0, "t1": 10, "speaker": "Speaker 1"}, {"t0": 10, "t1": 20, "speaker": "Speaker 2"}, {"t0": 20, "t1": 30, "speaker": "Speaker 1"}]
    old = [(0, 10, "Alex"), (10, 20, "Speaker 2"), (20, 30, "Alex")]
    assert diarize.carry_names(old, segs) == {"Speaker 1": "Alex"}
    assert [g["speaker"] for g in segs] == ["Alex", "Speaker 2", "Alex"]
    split = [{"t0": 0, "t1": 10, "speaker": "Speaker 1"}]  # no name dominates: nothing is carried
    assert diarize.carry_names([(0, 3, "Alex"), (3, 10, "Sam")], split) == {"Speaker 1": "Sam"}
    even = [{"t0": 0, "t1": 10, "speaker": "Speaker 1"}]
    assert diarize.carry_names([(0, 5, "Alex"), (5, 10, "Sam")], even) == {} and even[0]["speaker"] == "Speaker 1"


def test_live_speaker_label_lands_on_the_right_line(tmp_path):
    from types import SimpleNamespace
    from lt import state, store
    s = store.Session.create(module="", language="en")
    s.add_segment(0.0, 3.0, "hello there", source="Mic")
    s.add_segment(3.0, 6.0, "hi back", source="Call")
    seen = []
    fake = SimpleNamespace(hub=SimpleNamespace(publish=lambda *a, **k: seen.append(k)))
    state.AppState._on_speaker(fake, s, "Call", 3.0, "Speaker 1")
    state.AppState._on_speaker(fake, s, "Mic", 0.0, "Speaker 2")
    s.segments[0]["speaker"] = "Rod"  # a name the student typed in the meantime is never overwritten
    state.AppState._on_speaker(fake, s, "Mic", 0.0, "Speaker 3")
    assert [g.get("speaker") for g in s.segments] == ["Rod", "Speaker 1"] and len(seen) == 2


def test_moved_output_follows_the_default_speaker(monkeypatch):
    from types import SimpleNamespace as NS
    from lt import audio
    sc = NS(default_speaker=lambda: NS(name="Headphones"), get_microphone=lambda n, include_loopback: NS(name=n))
    monkeypatch.setattr(audio, "import_soundcard", lambda: sc)
    assert audio.moved_output(NS(name="Speakers")).name == "Headphones"
    assert audio.moved_output(NS(name="Headphones")) is None


def test_audio_lists_devices_from_a_worker_thread():
    import sys
    import threading
    from lt import audio
    out = {}

    def work():
        audio.com_init()
        audio.com_init()  # a second call must be harmless
        if sys.platform == "win32":  # the web server asks for devices on a fresh thread each time
            try:
                audio.list_sources()
            except Exception as e:
                out["err"] = str(e)
    t = threading.Thread(target=work)
    t.start()
    t.join()
    assert "0x800401f0" not in out.get("err", "")


def test_log_scrub_hides_install_and_home_folders():
    from lt import diag
    home = "C:" + "\\Us" + "ers\\Zed"
    raw = f'File "{home}\\OneDrive\\My Stuff\\App-main\\lt\\web.py", line 9\nFile "{home}\\AppData\\Python312\\Lib\\socket.py", line 2'
    out = diag.scrub(raw)
    assert "My Stuff" not in out and "OneDrive" not in out and "Zed" not in out and "lt\\web.py" in out


def test_com_init_imports_soundcard_first_and_ignores_already_on_answers(monkeypatch):
    """soundcard fails if COM was already switched on in the thread that first imports it (S_FALSE = 1), so the import must come first."""
    import threading
    from lt import audio
    calls = []
    monkeypatch.setattr(audio.sys, "platform", "win32")
    monkeypatch.setattr(audio, "import_soundcard", lambda: calls.append("import"))
    for answer in (1, 0x80010106 - 2 ** 32):  # S_FALSE, RPC_E_CHANGED_MODE
        monkeypatch.setattr(audio, "_ole32", lambda a=answer: type("O", (), {"CoInitializeEx": staticmethod(lambda *x: calls.append("init") or a)})())
        calls.clear()
        t = threading.Thread(target=audio.com_init)
        t.start()
        t.join()
        assert calls == ["import", "init"]


def test_settings_are_kept_per_computer(tmp_path, monkeypatch):
    import json
    from lt import config
    f = tmp_path / "settings.json"
    monkeypatch.setattr(config, "SETTINGS_FILE", f)
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    f.write_text(json.dumps({"language": "French", "whisper_model": "tiny"}))  # an old single list
    monkeypatch.setattr(config, "_machine", ["pc"])
    s = config.load_settings()
    assert s["language"] == "French" and s["whisper_model"] == "tiny"  # migrated: nothing lost
    s["whisper_model"], s["language"] = "large", "Malay"
    config.save_settings(s)
    monkeypatch.setattr(config, "_machine", ["mac"])
    m = config.load_settings()
    assert m["language"] == "Malay" and m["whisper_model"] == "tiny"  # shared follows, the device choice starts from the old value
    m["whisper_model"] = "small"
    config.save_settings(m)
    monkeypatch.setattr(config, "_machine", ["pc"])
    assert config.load_settings()["whisper_model"] == "large"  # the Mac did not overwrite the PC
    ex = config.export_settings(s)
    assert "backup_dir" not in ex and config.import_settings(m, {**ex, "language": 5, "evil": 1, "whisper_model": "base"}) >= 1
    assert m["whisper_model"] == "base" and m["language"] != 5 and "evil" not in m
    monkeypatch.setattr(config, "_machine", [])
    assert len(config.machine_id()) == 12


def test_short_or_trivial_talk_never_reaches_the_ai(monkeypatch):
    from lt import llm
    def boom(*a, **k):
        raise AssertionError("the AI must not be asked about a few words")
    monkeypatch.setattr(llm, "generate", boom)
    assert llm.recap("Hey hey hey. What are you doing?", "m") == llm.NOT_MUCH
    assert llm.recap("", "m") == llm.NOT_MUCH
    # every prompt that summarises a transcript tells the model to stick to it
    for p in (llm.NOTES_PROMPT, llm.ROLLING_PROMPT, llm.RECAP_PROMPT, llm.CHAPTERS_PROMPT):
        assert "only" in p.lower() and "mitochond" not in p.lower()


def test_notes_are_not_written_from_a_few_words(tmp_path, monkeypatch):
    from lt import llm, state, store
    s = store.Session.create(module="", language="en")
    s.add_segment(0, 2, "Hey hey hey", source="Mic")
    def boom(*a, **k):
        raise AssertionError("no AI call expected")
    monkeypatch.setattr(llm, "generate", boom)
    monkeypatch.setattr(llm, "check_model", boom)
    a = state.AppState()
    a.session = lambda sid: s
    job = a.make_notes("x", quiet=True)
    import time
    for _ in range(50):
        if job["done"]:
            break
        time.sleep(0.1)
    assert job["done"] and not job["error"] and not s.read_text("notes.md")


def test_mac_lists_blackhole_as_computer_audio_without_loopback(monkeypatch):
    from types import SimpleNamespace as NS
    import importlib
    from lt import audio
    importlib.reload(audio)  # other tests swap in fake devices for good
    mics = [NS(name="MacBook Air Microphone"), NS(name="BlackHole 2ch")]

    def boom():
        raise AssertionError("macOS has no speaker loopback; must not be asked")
    sc = NS(all_speakers=boom, all_microphones=lambda include_loopback: mics, default_microphone=lambda: mics[0])
    monkeypatch.setattr(audio, "import_soundcard", lambda: sc)
    monkeypatch.setattr(audio.sys, "platform", "darwin")
    monkeypatch.setattr(audio.mactap, "supported", lambda: False)  # an older Mac: the built-in tap has its own tests
    computer, got = audio.list_sources()
    assert list(computer) == ["BlackHole 2ch (computer audio)"] and "MacBook Air Microphone" in got


def test_blocksize_is_capped_on_mac_only(monkeypatch):
    from lt import audio
    monkeypatch.setattr(audio.sys, "platform", "darwin")
    assert audio.blocksize(2000) == 512 and audio.blocksize(100) == 100
    monkeypatch.setattr(audio.sys, "platform", "win32")
    assert audio.blocksize(2000) == 2000


def test_updater_ssl_context_falls_back_to_system_certs(monkeypatch):
    import builtins
    import ssl
    from lt import updater
    real = builtins.__import__
    monkeypatch.setattr(builtins, "__import__", lambda n, *a, **k: (_ for _ in ()).throw(ImportError()) if n in ("certifi", "truststore") else real(n, *a, **k))
    seen = []
    monkeypatch.setattr(ssl, "create_default_context", lambda cafile=None: seen.append(cafile) or "ctx")
    monkeypatch.setattr(updater.Path, "exists", lambda self: self.as_posix() == "/etc/ssl/cert.pem")
    assert updater._ssl_contexts() == ["ctx", "ctx"] and seen == ["/etc/ssl/cert.pem", None]


def test_urlopen_retries_certificate_errors_then_gives_a_plain_message(monkeypatch):
    import pytest
    import ssl
    import urllib.error
    from lt import updater
    monkeypatch.setattr(updater.time, "sleep", lambda s: None)
    monkeypatch.setattr(updater, "_ssl_contexts", lambda: ["a", "b"])
    used = []

    def flaky(req, timeout=0, context=None):
        used.append(context)
        if len(used) < 3:
            raise urllib.error.URLError(ssl.SSLCertVerificationError("unable to get issuer certificate"))
        return "ok"
    monkeypatch.setattr(updater.urllib.request, "urlopen", flaky)
    assert updater._urlopen("https://x") == "ok" and used == ["a", "b", "a"]

    def always(req, timeout=0, context=None):
        raise urllib.error.URLError(ssl.SSLCertVerificationError("unable to get issuer certificate"))
    monkeypatch.setattr(updater.urllib.request, "urlopen", always)
    with pytest.raises(ConnectionError, match="secure connection"):
        updater._urlopen("https://x")


def test_separate_overlap_regions_and_merge_rules():
    from lt import separate
    turns = [(0, 5, 0), (4, 9, 1), (20, 24, 0), (30, 31, 1), (30.3, 30.5, 0)]
    r = separate.overlap_regions(turns, 40)
    assert len(r) == 1 and r[0][2] == [0, 1] and abs(r[0][0] - 3.7) < 1e-6 and abs(r[0][1] - 5.3) < 1e-6  # tiny overlaps are ignored
    long = separate.overlap_regions([(0, 60, 0), (0, 60, 1)], 60)
    assert all(b - a <= separate.MAX_CLIP + 1e-6 for a, b, _ in long) and len(long) == 3
    assert separate.is_repeat("so the liability is the present value", ["So, the liability is the present value."])
    assert not separate.is_repeat("completely different words here", ["so the liability is the present value"])
    assert separate._free_parts(0, 10, [(2, 4, [])]) == [(0, 2), (4, 10)]
    a, b = np.array([1.0, 0.0]), np.array([0.0, 1.0])
    assert separate._assign([b, a], [7, 8], {7: a, 8: b}) == [8, 7]
    assert separate._assign([a, b], [7], {7: a}) == [None, None]


def test_separate_session_adds_lines_under_the_right_speakers(tmp_path, monkeypatch):
    import types
    from lt import separate, diarize, extras, engine
    s = store.Session.create(module="T", root=tmp_path)
    sr = config.SAMPLE_RATE
    audio.write_wav(s.audio_path, (np.random.RandomState(0).randn(sr * 12) * 0.1).astype(np.float32))
    s.add_segment(0, 4, "Revenue went up this year.")
    s.add_segment(4.2, 8, "Costs fell because of the new supplier.")
    turns = [(0, 5, 0), (4, 9, 1)]
    monkeypatch.setattr(extras, "need", lambda f: None)
    monkeypatch.setattr(separate, "ensure_model", lambda p=None: "m")
    monkeypatch.setattr(diarize, "ensure_models", lambda p=None: ("s", "e"))

    def fake_label(session, n, progress, turns_out=None):
        turns_out.extend(turns)
        for g, name in zip(session.segments, ["Ann", "Bob"]):
            g["speaker"] = name
    monkeypatch.setattr(diarize, "label_session", fake_label)
    def fake_worker(clips, progress):
        out = {}
        for k, c in clips.items():
            out[k] = np.stack([c * 0.9, c * 0.6])
        return out
    monkeypatch.setattr(separate, "_run_worker", fake_worker)
    # fake voice fingerprints: loud track looks like Bob, the quieter one like Ann
    monkeypatch.setattr(separate, "_voiceprint", lambda ext, x: np.array([0.0, 1.0]) if float(np.sqrt(np.mean(x ** 2))) > 0.08 else np.array([1.0, 0.0]))
    monkeypatch.setattr(separate, "_reference", lambda smp, t, w, r: np.zeros(10))
    refs = {0: np.array([1.0, 0.0]), 1: np.array([0.0, 1.0])}
    orig = separate._assign
    monkeypatch.setattr(separate, "_assign", lambda tr, who, _r: orig(tr, who, refs))
    fake_sherpa = types.SimpleNamespace(SpeakerEmbeddingExtractor=lambda c: None, SpeakerEmbeddingExtractorConfig=lambda **k: None)
    monkeypatch.setitem(sys.modules, "sherpa_onnx", fake_sherpa)

    texts = iter(["Costs fell because of the new supplier", "I said the margin improved too"] * 4)

    class M:
        def transcribe(self, data, **kw):
            return iter([types.SimpleNamespace(text=next(texts), start=0.5, end=1.5)]), None
    monkeypatch.setattr(engine, "load_model", lambda name, progress: M())

    class P:
        def __call__(self, m): pass
        def cancelled(self): return False
    added = separate.separate_session(s, "small", "en", "", P())
    new = [g for g in s.segments if g.get("separated")]
    assert added == len(new) >= 1
    assert all(g["text"] != "Costs fell because of the new supplier" for g in new)  # repeats of existing lines are dropped
    assert [g["speaker"] for g in new] == ["Ann"]  # the quieter track matched Ann's voice
    assert len(s.segments) == 2 + added
    again = separate.separate_session(s, "small", "en", "", P())
    assert len([g for g in s.segments if g.get("separated")]) == again  # a second run replaces, never piles up


def test_keep_awake_counts_and_never_raises(monkeypatch):
    from lt import power
    k = power.KeepAwake()
    started = []
    monkeypatch.setattr(k, "_start", lambda: started.append(1))
    monkeypatch.setattr(k, "_end", lambda: started.append(0))
    with k:
        with k:
            assert k.n == 2
    assert started == [1, 0] and k.n == 0
    power.KeepAwake().__enter__().__exit__(None, None, None)  # the real thing, whatever this computer is


def test_job_progress_gives_percent_and_time_left(monkeypatch):
    from lt import state
    import time
    a = state.AppState()
    def fn(progress):
        progress("Improving the transcript... 10%")
        time.sleep(0.05)
        progress("Improving the transcript... 20%")
        return "ok"
    job = a.start_job("polish", "x", fn)
    for _ in range(50):
        if job["done"]:
            break
        time.sleep(0.1)
    assert job["pct"] == 20 and isinstance(job["eta"], int) and job["eta"] >= 0


def test_polish_windows_cover_audio_without_gaps():
    import numpy as np
    from lt import importer
    sr = importer.SAMPLE_RATE
    w = importer._windows(np.ones(sr * 500, dtype=np.float32))
    assert w[0][0] == 0 and abs(w[-1][1] - 500) < 1e-6 and len(w) >= 3
    assert all(w[i][1] == w[i + 1][0] for i in range(len(w) - 1))
    assert importer._windows(np.ones(sr * 60, dtype=np.float32)) == [(0.0, 60.0)]
