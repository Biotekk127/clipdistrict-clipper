"""Download a YouTube video or Twitch VOD with yt-dlp (free, no account or API key)."""
from __future__ import annotations

import os
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable
from urllib.parse import urljoin, urlparse

from app.media import MediaError, probe, run, FFMPEG

# Links are limited to the sites the app is made for. On a server this also stops the downloader from being
# pointed at internal addresses. LINK_HOSTS adds sites (comma-separated); ALLOW_ANY_LINK=1 lifts the limit.
DEFAULT_HOSTS = ("youtube.com", "youtu.be", "youtube-nocookie.com", "twitch.tv")


class DownloadError(RuntimeError):
    pass


def validate_url(url: str) -> str:
    url = (url or "").strip()
    p = urlparse(url)
    if p.scheme not in ("http", "https") or not p.netloc or len(url) > 2000:
        raise DownloadError("Paste a full link that starts with https://")
    if os.environ.get("DISABLE_LINKS") == "1":
        raise DownloadError("Links are turned off on this server. Use Upload file.")
    if os.environ.get("ALLOW_ANY_LINK") != "1":
        host = (p.hostname or "").lower().rstrip(".")
        extra = [h.strip().lower() for h in os.environ.get("LINK_HOSTS", "").split(",") if h.strip()]
        if not any(host == h or host.endswith("." + h) for h in (*DEFAULT_HOSTS, *extra)):
            raise DownloadError("Only YouTube and Twitch links work here. For other videos, use Upload file.")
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


VIDEO_FORMAT = ("bv*[height<=1080][vcodec^=avc1]+ba[acodec^=mp4a]/bv*[height<=1080]+ba/"
                "b[height<=1080]/bv*+ba/b")
AUDIO_FORMAT = "ba[acodec^=mp4a]/ba/b"
EXACT_CUT = ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "17", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k"]


def segments(playlist: str, base: str, start: float, end: float) -> tuple[list[str], float]:
    """The files of an HLS playlist that cover start..end, and the time the first of them starts at."""
    out, first, t, length, head, sent = [], 0.0, 0.0, 0.0, None, None
    for line in (l.strip() for l in playlist.splitlines()):
        if line.startswith("#EXT-X-MAP:"):  # newer videos: a header file that the parts can't be read without
            m = re.search(r'URI="([^"]+)"', line)
            head = urljoin(base, m.group(1)) if m else None
        elif line.startswith("#EXTINF:"):
            length = float(line[8:].split(",")[0])
        elif line and not line.startswith("#"):
            if t + length > start and t < end:
                if not out:
                    first = t
                if head and head != sent:
                    out.append(head)
                    sent = head
                out.append(urljoin(base, line))
            t += length
    return out, first


def read_piece(ydl, url: str, ask: Callable = lambda url: url) -> bytes:
    """One file of a Twitch VOD. ask: turns the address into a request, to get only part of the file."""
    try:
        return ydl.urlopen(ask(url)).read()
    except Exception:
        if "-unmuted" not in url:
            raise
        return ydl.urlopen(ask(url.replace("-unmuted", "-muted"))).read()  # sound Twitch removed for copyright


def _twitch_part(ydl, info: dict, out: Path, start: float, end: float, exact_cut: bool,
                 on_progress: Callable[[float | None], None] | None) -> None:
    """Part of a Twitch VOD. FFmpeg can't jump to a time in Twitch's newer (fMP4) videos: it reads all the rest of
    the stream and saves an empty file. So get the 10-second pieces the part needs, join them, and cut that."""
    urls, first = segments(read_piece(ydl, info["url"]).decode("utf-8", "replace"), info["url"], start, end)
    if not urls:
        raise DownloadError("The part you chose is after the end of this video.")
    raw = out.with_name(out.stem + ".raw")
    try:
        with raw.open("wb") as f, ThreadPoolExecutor(4) as pool:
            for i in range(0, len(urls), 8):  # a few at a time, so hours of video never sit in memory
                for piece in pool.map(lambda u: read_piece(ydl, u), urls[i:i + 8]):
                    f.write(piece)
                if on_progress:
                    on_progress(min(1.0, (i + 8) / len(urls)))
        length = ["-t", f"{end - start:.3f}"] if end != float("inf") else []
        run([FFMPEG, "-nostdin", "-hide_banner", "-y", "-ss", f"{max(0.0, start - first):.3f}", "-i", str(raw), *length,
             "-map", "0:v:0?", "-map", "0:a:0?", *(EXACT_CUT if exact_cut else ["-c", "copy"]), str(out)])
        probe(out, need_video=False)  # an empty file must never pass as a clip
    except MediaError as e:
        raise DownloadError(f"Twitch sent this part of the video, but it couldn't be read. {e}") from e
    finally:
        raw.unlink(missing_ok=True)


def _info(info: dict, url: str, path: Path) -> dict:
    heat = [{"start": float(h["start_time"]), "end": float(h["end_time"]), "value": float(h["value"])}
            for h in (info.get("heatmap") or []) if "start_time" in h and "value" in h]
    return {
        "path": path, "title": info.get("title") or "Untitled", "uploader": info.get("uploader") or info.get("channel"),
        "duration": info.get("duration"), "thumbnail": info.get("thumbnail"),
        "webpage_url": info.get("webpage_url") or url, "site": info.get("extractor_key"), "heatmap": heat,
    }


def _download(url: str, dest: Path, stem: str, fmt: str, on_progress: Callable[[float | None], None] | None,
              section: tuple[float, float] | None, exact_cut: bool = False) -> dict:
    import yt_dlp
    from yt_dlp.utils import download_range_func

    def hook(d: dict) -> None:
        if on_progress and d.get("status") == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate")
            done = d.get("downloaded_bytes")
            on_progress(min(1.0, done / total) if total and done else None)

    twitch = section and (urlparse(url).hostname or "").lower().endswith("twitch.tv")
    if twitch:
        fmt = "ba/b" if fmt == AUDIO_FORMAT else "b[height<=1080]/b"
    opts = {
        "outtmpl": str(dest / f"{stem}.%(ext)s"), "format": fmt, "merge_output_format": "mp4",
        "noplaylist": True, "quiet": True, "no_warnings": True, "noprogress": True,
        "progress_hooks": [hook], "retries": 5, "fragment_retries": 5,
        "concurrent_fragment_downloads": 4, "overwrites": True,
    }
    if section:
        opts["download_ranges"] = download_range_func(None, [section])
        opts["force_keyframes_at_cuts"] = exact_cut
        if exact_cut:  # cut on the exact frame (a quick re-encode) so captions line up with the speech
            opts["external_downloader_args"] = {"ffmpeg_o": EXACT_CUT}
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)
            if info.get("_type") == "playlist":
                raise DownloadError("That's a playlist or channel link. Paste the link of a single video.")
            if info.get("is_live"):
                raise DownloadError("This is a live stream. Wait until it ends and the VOD is available.")
            if twitch and str(info.get("protocol", "")).startswith("m3u8"):
                out = dest / f"{stem}.{'m4a' if info.get('vcodec') == 'none' else 'mp4'}"
                _twitch_part(ydl, info, out, *section, exact_cut, on_progress)
                return _info(info, url, out)
            info = ydl.process_ie_result(info, download=True)
    except DownloadError:
        raise
    except Exception as e:  # yt-dlp raises many error types; show the user something useful
        raise DownloadError(friendly(str(e))) from e

    files = [Path(r["filepath"]) for r in info.get("requested_downloads", []) if r.get("filepath")]
    path = next((f for f in files if f.exists()), None) or next(
        (f for f in sorted(dest.glob(f"{stem}.*")) if f.suffix not in (".part", ".ytdl")), None)
    if not path or not path.exists():
        raise DownloadError("The download finished but no file was saved.")
    return _info(info, url, path)


def fetch(url: str, dest: Path, on_progress: Callable[[float | None], None],
          section: tuple[float, float] | None = None) -> dict:
    """The whole video (or the chosen part of it), up to 1080p."""
    return _download(url, dest, "source", VIDEO_FORMAT, on_progress, section)


def fetch_audio(url: str, dest: Path, on_progress: Callable[[float | None], None],
                section: tuple[float, float] | None = None) -> dict:
    """Fast mode: only the sound, to find the best moments. About 1/20th the size of the video."""
    return _download(url, dest, "audio", AUDIO_FORMAT, on_progress, section)


def fetch_section(url: str, dest: Path, stem: str, start: float, end: float) -> Path:
    """Fast mode: just the few seconds of video one clip needs."""
    return _download(url, dest, stem, VIDEO_FORMAT, None, (max(0.0, start), end), exact_cut=True)["path"]
