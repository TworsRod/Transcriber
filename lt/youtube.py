"""Fetch the audio of a YouTube lecture so it can be transcribed on this computer.
Free, no account or key. Only the audio download touches the internet; transcribing stays local."""
import re
from pathlib import Path
from urllib.parse import urlparse

HOSTS = ("youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be", "www.youtu.be")


def check_url(url):
    """Return a cleaned YouTube link, or raise ValueError with a plain message."""
    url = (url or "").strip()
    if url and "://" not in url:
        url = "https://" + url
    u = urlparse(url)
    if u.scheme not in ("http", "https") or (u.hostname or "").lower() not in HOSTS:
        raise ValueError("That doesn't look like a YouTube link. Paste the address from the video's page.")
    return url


def download_audio(url, folder, progress=lambda m: None):
    """Download just the audio into folder. Returns (path, video title)."""
    from . import extras
    extras.need("youtube")
    import yt_dlp
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)

    from . import downloads

    def hook(d):
        if d.get("status") == "downloading" and d.get("total_bytes") or d.get("total_bytes_estimate"):
            total = d.get("total_bytes") or d.get("total_bytes_estimate")
            progress(f"Downloading the audio... {int(100 * d.get('downloaded_bytes', 0) / total)}%")
            shown.update(pct=100 * d.get("downloaded_bytes", 0) / total, size=downloads.fmt_size(total),
                         note=f"{downloads.fmt_size(d.get('downloaded_bytes', 0))} of {downloads.fmt_size(total)}")

    opts = {"format": "bestaudio/best", "noplaylist": True, "quiet": True, "no_warnings": True, "outtmpl": str(folder / "%(id)s.%(ext)s"),
            "progress_hooks": [hook], "socket_timeout": 20, "retries": 3, "cachedir": False}
    progress("Contacting YouTube...")
    shown = downloads.Download("the YouTube audio", "")
    try:
        with yt_dlp.YoutubeDL(opts) as y:
            info = y.extract_info(url, download=True)
            path = Path(y.prepare_filename(info))
    except Exception as e:
        msg = re.sub(r"\x1b\[[0-9;]*m", "", str(e))
        private = "Private" in msg or "Sign in" in msg or "members-only" in msg
        err = "That video is private or needs a sign-in, so I can't get it." if private else \
            "Couldn't download that video. Check the link and your internet, then try again."
        shown.fail(err)
        raise RuntimeError(err)
    shown.done()
    return path, (info.get("title") or "YouTube lecture")
