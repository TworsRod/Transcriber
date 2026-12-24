"""YouTube links: one video only, Cancel really stops the download, live streams and very long videos are refused, and the
add-on brings what YouTube needs now (the solver scripts and a JavaScript runtime)."""
import sys
import types

import pytest

from lt import extras, youtube


def test_only_links_to_one_video_are_taken():
    for ok in ("https://www.youtube.com/watch?v=abc123xyz", "youtu.be/abc123", "https://www.youtube.com/watch?v=abc&list=PL123",
               "https://www.youtube.com/shorts/abc123", "https://www.youtube.com/live/abc123", "https://m.youtube.com/watch?v=x",
               "https://music.youtube.com/watch?v=abc123"):
        assert youtube.check_url(ok), ok
    for bad in ("https://www.youtube.com/playlist?list=PL123", "https://www.youtube.com/@somechannel", "https://www.youtube.com/channel/UC123",
                "https://www.youtube.com/", "https://www.youtube.com/watch", "https://youtu.be/", "https://www.youtube.com/results?search_query=x"):
        with pytest.raises(ValueError):
            youtube.check_url(bad)


def test_the_youtube_add_on_installs_the_solver_scripts_and_a_javascript_runtime():
    _, mods, reqs, _ = extras.FEATURES["youtube"]
    assert "yt_dlp_ejs" in mods and reqs == ["yt-dlp[default,deno]"]          # without these most videos fail on current YouTube
    assert extras.installed_but_broken() is not None                          # the repair check copes with an extras requirement


class _Cancelled(Exception):
    pass


def _fake_yt_dlp(monkeypatch, tmp_path, info, ticks=3):
    seen = {"hooks": 0, "opts": None}
    out = tmp_path / "abc.webm"

    class YDL:
        def __init__(self, opts):
            seen["opts"] = opts

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def extract_info(self, url, download=True):
            opts = seen["opts"]
            opts["match_filter"](info, incomplete=True)
            opts["match_filter"](info)
            for i in range(ticks):
                seen["hooks"] += 1
                for h in opts["progress_hooks"]:
                    h({"status": "downloading", "downloaded_bytes": i + 1, "total_bytes": ticks})
            out.write_bytes(b"audio")
            return {"title": "Lecture 4", "requested_downloads": [{"filepath": str(out)}]}

        def prepare_filename(self, info):
            return str(tmp_path / "wrong.m4a")
    mod = types.ModuleType("yt_dlp")
    mod.YoutubeDL = YDL
    mod.utils = types.SimpleNamespace(DownloadCancelled=_Cancelled)
    monkeypatch.setitem(sys.modules, "yt_dlp", mod)
    monkeypatch.setattr(extras, "need", lambda feature: None)
    return seen, out


def test_a_normal_download_returns_the_real_file(tmp_path, monkeypatch):
    seen, out = _fake_yt_dlp(monkeypatch, tmp_path, {"duration": 3000})
    path, title = youtube.download_audio("https://youtu.be/abc123", tmp_path / "t", lambda m: None)
    assert path == out and title == "Lecture 4" and seen["hooks"] == 3        # the file yt-dlp reports, not a guess at its name


def test_cancel_stops_the_download_itself(tmp_path, monkeypatch):
    seen, _ = _fake_yt_dlp(monkeypatch, tmp_path, {"duration": 3000}, ticks=50)

    def progress(msg):
        pass
    progress.cancelled = lambda: seen["hooks"] >= 2
    assert youtube.download_audio("https://youtu.be/abc123", tmp_path / "t", progress) == (None, "")
    assert seen["hooks"] == 2                                                 # it did not carry on to 50


def test_live_streams_and_marathon_videos_are_refused_with_a_plain_reason(tmp_path, monkeypatch):
    for info, word in (({"is_live": True}, "live stream"), ({"duration": 7 * 3600}, "over 6 hours")):
        _fake_yt_dlp(monkeypatch, tmp_path, info)
        with pytest.raises(RuntimeError, match=word):
            youtube.download_audio("https://youtu.be/abc123", tmp_path / "t", lambda m: None)
