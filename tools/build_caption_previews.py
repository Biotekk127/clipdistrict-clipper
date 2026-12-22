"""Draws app/static/img/captions/<style>.webp: each caption style exactly as the clip renderer draws it.

Run it again whenever STYLES in app/render.py changes (needs ffmpeg with libass and the Inter font):
    .venv/bin/python -m tools.build_caption_previews
"""
from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

from app.render import FONTS_DIR, STYLES, build_ass

OUT = Path(__file__).resolve().parent.parent / "app" / "static" / "img" / "captions"
W, H, MARGIN, STRIP = 1080, 1920, 560, 240  # the renderer's vertical canvas; captions sit 560 px off the bottom
WORDS = [("no", 0.0), ("way", 1.0), ("bro!", 2.0)]
SAY = {"clean": "no way he did that", "box": "no way he did"}


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for style in STYLES:
        words = [{"word": w, "start": float(i), "end": i + 1.0}
                 for i, w in enumerate((SAY.get(style) or " ".join(w for w, _ in WORDS)).split())]
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "c.ass").write_text(build_ass(words, W, H, len(words), True, style), encoding="utf-8")
            subprocess.run(
                ["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", f"color=black@0:s={W}x{H}:r=10:d=4,format=rgba",
                 "-vf", f"ass=c.ass:fontsdir={FONTS_DIR}:alpha=1,crop={W}:{STRIP}:0:{H - MARGIN - STRIP + 50},scale=540:-2",
                 "-ss", "1.5", "-frames:v", "1", "-c:v", "libwebp", "-quality", "88", str(OUT / f"{style}.webp")],
                cwd=tmp, check=True)
        print(style, (OUT / f"{style}.webp").stat().st_size)


if __name__ == "__main__":
    main()
