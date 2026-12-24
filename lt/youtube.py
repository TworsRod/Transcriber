"""Fetch the audio of a YouTube lecture so it can be transcribed on this computer.
Free, no account or key. Only the audio download touches the internet; transcribing stays local."""
import re
from pathlib import Path
from urllib.parse import parse_qs, urlparse

HOSTS = ("youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be", "www.youtu.be")
MAX_HOURS = 6   # the whole recording is loaded into memory to transcribe it


def check_url(url):
    """Return a cleaned YouTube link, or raise ValueError with a plain message."""
    url = (url or "").strip()
    if url and "://" not in url:
        url = "https://" + url
    u = urlparse(url)
    if u.scheme not in ("http", "https") or (u.hostname or "").lower() not in HOSTS:
        raise ValueError("That doesn't look like a YouTube link. Paste the address from the video's page.")
    parts = [x for x in u.path.split("/") if x]
    if u.hostname.lower().endswith("youtu.be"):
        one = bool(parts)
    elif parts[:1] == ["watch"]:
        one = bool(parse_qs(u.query).get("v", [""])[0])
    else:
        one = len(parts) >= 2 and parts[0] in ("shorts", "live", "embed", "v")
    if not one:  # a playlist or channel link would download every video in it
        raise ValueError("That link isn't one video. Open the video's own page and paste its address (playlists and channels aren't supported).")
    return url


class _Refused(Exception):
    """A video the app won't take. The message is shown as it is."""


def _vet(info, *, incomplete=False):
    """yt-dlp calls this before downloading (and again once it knows more); raising stops it."""
    if info.get("is_live"):
        raise _Refused("That's a live stream. Try again after it has ended.")
    if (info.get("duration") or 0) > MAX_HOURS * 3600:
        raise _Refused(f"That video is over {MAX_HOURS} hours, which is more than this app takes in one go.")


def download_audio(url, folder, progress=lambda m: None):
    """Download just the audio into folder. Returns (path, video title), or (None, "") if Cancel was pressed."""
    from . import extras
    extras.need("youtube")
    import yt_dlp
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)

    from . import downloads

    def hook(d):
        if getattr(progress, "cancelled", lambda: False)():  # Cancel stops the download itself, not just what comes after it
            raise yt_dlp.utils.DownloadCancelled("Cancelled")
        total = d.get("total_bytes") or d.get("total_bytes_estimate")
        if d.get("status") == "downloading" and total:
            progress(f"Downloading the audio... {int(100 * d.get('downloaded_bytes', 0) / total)}%")
            shown.update(pct=100 * d.get("downloaded_bytes", 0) / total, size=downloads.fmt_size(total),
                         note=f"{downloads.fmt_size(d.get('downloaded_bytes', 0))} of {downloads.fmt_size(total)}")

    opts = {"format": "bestaudio/best", "noplaylist": True, "quiet": True, "no_warnings": True, "outtmpl": str(folder / "%(id)s.%(ext)s"),
            "progress_hooks": [hook], "match_filter": _vet, "socket_timeout": 20, "retries": 3, "cachedir": False}
    progress("Contacting YouTube...")
    shown = downloads.Download("the YouTube audio", "")
    try:
        with yt_dlp.YoutubeDL(opts) as y:
            info = y.extract_info(url, download=True)
            done = ((info.get("requested_downloads") or [{}])[0]).get("filepath")  # where it really ended up
            path = Path(done) if done else Path(y.prepare_filename(info))
    except yt_dlp.utils.DownloadCancelled:
        shown.done()
        return None, ""
    except _Refused as e:
        shown.fail(str(e))
        raise RuntimeError(str(e))
    except Exception as e:
        msg = re.sub(r"\x1b\[[0-9;]*m", "", str(e))
        private = "Private" in msg or "Sign in" in msg or "members-only" in msg
        err = "That video is private or needs a sign-in, so I can't get it." if private else \
            "Couldn't download that video. Check the link and your internet, then try again."
        shown.fail(err)
        raise RuntimeError(err)
    shown.done()
    return path, (info.get("title") or "YouTube lecture")
