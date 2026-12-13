"""FFmpeg helpers. Every command is an argument list built from validated values (never a shell)."""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

FFMPEG = os.environ.get("FFMPEG_BIN", "ffmpeg")
FFPROBE = os.environ.get("FFPROBE_BIN", "ffprobe")


class MediaError(RuntimeError):
    pass


def run(cmd: list[str], cwd: Path | None = None, timeout: float | None = None) -> subprocess.CompletedProcess:
    r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout)
    if r.returncode != 0:
        tail = "\n".join(r.stderr.strip().splitlines()[-6:])
        raise MediaError(f"{Path(cmd[0]).name} failed: {tail}")
    return r


def probe(path: Path) -> dict:
    r = run([FFPROBE, "-v", "error", "-print_format", "json", "-show_streams", "-show_format", str(path)], timeout=120)
    data = json.loads(r.stdout or "{}")
    streams = data.get("streams", [])
    v = next((s for s in streams if s.get("codec_type") == "video"), None)
    a = next((s for s in streams if s.get("codec_type") == "audio"), None)
    if not v:
        raise MediaError("This file has no video track.")
    duration = float(data.get("format", {}).get("duration") or v.get("duration") or 0)
    if duration <= 0:
        raise MediaError("Couldn't read the video's length; the file may be damaged.")
    num, _, den = (v.get("avg_frame_rate") or "30/1").partition("/")
    try:
        fps = float(num) / float(den or 1)
    except (ValueError, ZeroDivisionError):
        fps = 30.0
    return {"duration": duration, "width": int(v.get("width") or 0), "height": int(v.get("height") or 0),
            "fps": round(fps, 3) if fps > 0 else 30.0, "has_audio": a is not None,
            "video_codec": v.get("codec_name"), "audio_codec": a.get("codec_name") if a else None}


def extract_speech_audio(src: Path, out: Path, start: float, end: float) -> None:
    """16 kHz mono Opus of the analysis range: small on disk even for an 8-hour VOD."""
    run([FFMPEG, "-hide_banner", "-y", "-ss", f"{start:.3f}", "-t", f"{end - start:.3f}", "-i", str(src),
         "-vn", "-ac", "1", "-ar", "16000", "-c:a", "libopus", "-b:a", "32k", str(out)])


def thumbnail(src: Path, at: float, out: Path, width: int = 360) -> None:
    run([FFMPEG, "-hide_banner", "-y", "-ss", f"{max(0.0, at):.3f}", "-i", str(src), "-frames:v", "1",
         "-vf", f"scale={width}:-2", "-q:v", "4", str(out)], timeout=120)
