"""Download a YouTube video or Twitch VOD with yt-dlp (free, no account or API key)."""
from __future__ import annotations

from pathlib import Path
from typing import Callable
from urllib.parse import urlparse


class DownloadError(RuntimeError):
    pass


def validate_url(url: str) -> str:
    url = (url or "").strip()
    p = urlparse(url)
    if p.scheme not in ("http", "https") or not p.netloc or len(url) > 2000:
        raise DownloadError("Paste a full link that starts with https://")
    return url


def friendly(msg: str) -> str:
    m = msg.lower()
    if "sign in to confirm" in m or "not a bot" in m:
        return ("YouTube asked for a sign-in check for this video. Try again later, or download the video "
                "another way and use Upload file.")
    if "age" in m and "restrict" in m:
        return "This video is age-restricted, so it can't be downloaded without signing in. Use Upload file instead."
    if "private video" in m:
        return "This video is private."
    if "subscriber" in m or "sub-only" in m or "subscribers-only" in m:
        return "This VOD is subscriber-only, so it can't be downloaded without signing in."
    if "unsupported url" in m:
        return "That link isn't a video page the downloader recognizes. Paste a YouTube video or Twitch VOD link."
    if "is live" in m or "live event" in m:
        return "This is a live stream. Wait until it ends and the VOD is available."
    if "failed to resolve" in m or "name or service not known" in m or "timed out" in m or "connection" in m:
        return "Couldn't reach the video site. Check your internet connection and try again."
    if "unavailable" in m or "removed" in m or "does not exist" in m:
        return "This video is unavailable or was removed."
    return "Download failed: " + msg.strip().splitlines()[-1][:300]


def fetch(url: str, dest: Path, on_progress: Callable[[float | None], None],
          section: tuple[float, float] | None = None) -> dict:
    import yt_dlp
    from yt_dlp.utils import download_range_func

    def hook(d: dict) -> None:
        if d.get("status") == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate")
            done = d.get("downloaded_bytes")
            on_progress(min(1.0, done / total) if total and done else None)

    opts = {
        "outtmpl": str(dest / "source.%(ext)s"),
        # Up to 1080p; prefer H.264/AAC, which every tool decodes quickly.
        "format": ("bv*[height<=1080][vcodec^=avc1]+ba[acodec^=mp4a]/bv*[height<=1080]+ba/"
                   "b[height<=1080]/bv*+ba/b"),
        "merge_output_format": "mp4",
        "noplaylist": True, "quiet": True, "no_warnings": True, "noprogress": True,
        "progress_hooks": [hook], "retries": 5, "fragment_retries": 5,
        "concurrent_fragment_downloads": 4, "overwrites": True,
    }
    if section:
        opts["download_ranges"] = download_range_func(None, [section])
        opts["force_keyframes_at_cuts"] = False
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)
            if info.get("_type") == "playlist":
                raise DownloadError("That's a playlist or channel link. Paste the link of a single video.")
            if info.get("is_live"):
                raise DownloadError("This is a live stream. Wait until it ends and the VOD is available.")
            info = ydl.process_ie_result(info, download=True)
    except DownloadError:
        raise
    except Exception as e:  # yt-dlp raises many error types; show the user something useful
        raise DownloadError(friendly(str(e))) from e

    files = [Path(r["filepath"]) for r in info.get("requested_downloads", []) if r.get("filepath")]
    path = next((f for f in files if f.exists()), None) or next(iter(sorted(dest.glob("source.*"))), None)
    if not path or not path.exists():
        raise DownloadError("The download finished but no video file was saved.")
    heat = [{"start": float(h["start_time"]), "end": float(h["end_time"]), "value": float(h["value"])}
            for h in (info.get("heatmap") or []) if "start_time" in h and "value" in h]
    return {
        "path": path, "title": info.get("title") or "Untitled", "uploader": info.get("uploader") or info.get("channel"),
        "duration": info.get("duration"), "thumbnail": info.get("thumbnail"),
        "webpage_url": info.get("webpage_url") or url, "site": info.get("extractor_key"), "heatmap": heat,
    }
