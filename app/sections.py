"""Twitch only: which parts of a VOD are gaming, reacting to videos, chatting, or out and about.

Twitch's own chapters only say what category the streamer picked, and "Just Chatting" can cover ten hours of mostly
watching videos. So this looks at the picture: a small frame every 15 to 60 seconds, compared with short
descriptions ("a youtube video playing on a computer screen with a small webcam in the corner") by a free image
model (SigLIP, Apache 2.0) on this computer. Three things then steady the answer: frames that look alike vote
together, a game category counts towards gaming, and one odd frame isn't enough to start a new section."""
from __future__ import annotations

import io
import logging
import os
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable
from urllib.parse import urlparse

import numpy as np

from app.download import read_piece, segments
from app.media import FFMPEG

log = logging.getLogger("clipper")
KINDS = ("game", "react", "chat", "irl", "break")
NAMES = {"game": "Gaming", "react": "Reacting", "chat": "Chatting", "irl": "Out and about", "break": "Break screen"}
SHORTEST = 300.0       # videos under five minutes are one thing anyway
FRAMES = 720           # looked at per video: every 30 seconds of a 6-hour stream
STEP = (15.0, 60.0)    # seconds between frames
FRAME_BYTES = 150_000  # the start of a 10-second piece is enough for its first frame
REPO, FILE = "Xenova/siglip-base-patch16-224", "onnx/vision_model_quantized.onnx"
REVISION = "4649052661e53c7000355844105f8a1792088239"  # pinned, so the model can't change under us
# The app never needs the text half of the model: the descriptions were turned into numbers once, in sections.npz.
WORDS = Path(__file__).with_name("sections.npz")
OUTSIDE = {"irl", "travel & outdoors", "food & drink", "sports", "fitness & health"}
NOT_GAMES = OUTSIDE | {"just chatting", "music", "art", "talk shows & podcasts", "asmr", "special events", "always on",
                       "pools, hot tubs, and beaches", "software and game development", "makers & crafting", "politics",
                       "science & technology", "beauty & body art", "animals, aquariums, and zoos", "crypto",
                       "i'm only sleeping", "watch parties", "co-working & studying"}
# Set by comparing with streams sorted by eye:
CHANGE = 3.0    # what it costs to start a new section
APART = 600.0   # seconds between two pictures before their outlines are compared
NO_GAME = 2.0   # taken off gaming when Twitch's category isn't a game
MOVING = 0.36    # below this much repeated outline, the camera is being carried around
_lock = threading.Lock()


def is_twitch(url: str) -> bool:
    return (urlparse(url or "").hostname or "").lower().endswith("twitch.tv")


def _chapter_kind(title: str | None) -> str | None:
    t = (title or "").strip().lower()
    return None if not t else "irl" if t in OUTSIDE else None if t in NOT_GAMES else "game"


# ---- getting the frames ----

def look(url: str, start: float, end: float, on_progress: Callable[[float], None]) -> tuple[list[dict], list[tuple]]:
    """The VOD's chapters, and [(time, picture)] from start to end. About 0.15 MB is downloaded per picture."""
    import yt_dlp
    from yt_dlp.networking import Request
    with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, "noprogress": True, "retries": 3}) as ydl:
        info = ydl.extract_info(url, download=False)
        chapters = [{"start": float(c["start_time"]), "end": float(c["end_time"]), "title": c.get("title") or ""}
                    for c in info.get("chapters") or [] if (c.get("end_time") or 0) > (c.get("start_time") or 0)]
        videos = [f for f in info.get("formats") or [] if f.get("height") and
                  str(f.get("protocol", "")).startswith("m3u8")]
        if not videos:
            return chapters, []
        f = min(videos, key=lambda f: abs(f["height"] - 360))
        playlist = ydl.urlopen(f["url"]).read().decode("utf-8", "replace")
        step = min(STEP[1], max(STEP[0], (end - start) / FRAMES))
        times = np.arange(start + min(5.0, step / 2), end, step).tolist()
        heads: dict[str, bytes] = {}
        done = [0]

        def one(t: float):
            try:
                urls, _ = segments(playlist, f["url"], t, t + 0.1)
                for u in urls[:-1]:  # newer videos: the header file
                    if u not in heads:
                        heads[u] = read_piece(ydl, u)
                part = read_piece(ydl, urls[-1], lambda u: Request(u, headers={"Range": f"bytes=0-{FRAME_BYTES}"}))
                r = subprocess.run([FFMPEG, "-nostdin", "-loglevel", "error", "-i", "pipe:0", "-frames:v", "1",
                                    "-vf", "scale=-2:256", "-f", "image2pipe", "-c:v", "mjpeg", "-q:v", "3", "pipe:1"],
                                   input=b"".join(heads[u] for u in urls[:-1]) + part, capture_output=True, timeout=60)
                return (t, r.stdout) if r.stdout else None
            except Exception as e:  # one missing picture doesn't matter
                log.info("no frame at %.0f: %s", t, e)
                return None
            finally:
                done[0] += 1
                if done[0] % 10 == 0:
                    on_progress(done[0] / len(times))

        with ThreadPoolExecutor(8) as pool:
            return chapters, [r for r in pool.map(one, times) if r]


# ---- what each picture looks like ----

def _measure(pictures: list[bytes], models: Path, on_progress: Callable[[float], None]) -> tuple[np.ndarray, np.ndarray]:
    """For each picture: the model's description of it, and its outlines (to see what stays still)."""
    import onnxruntime as ort
    from huggingface_hub import hf_hub_download
    from PIL import Image
    path = hf_hub_download(REPO, FILE, revision=REVISION, cache_dir=str(models))
    o = ort.SessionOptions()
    o.intra_op_num_threads = os.cpu_count() or 4
    o.enable_cpu_mem_arena = False  # give memory back between batches
    model = ort.InferenceSession(path, o, providers=["CPUExecutionProvider"])
    seen, lines = [], []
    for i in range(0, len(pictures), 8):
        batch = []
        for raw in pictures[i:i + 8]:
            im = Image.open(io.BytesIO(raw)).convert("RGB")
            batch.append(np.asarray(im.resize((224, 224), Image.BICUBIC), np.float32) / 127.5 - 1)
            g = np.asarray(im.convert("L").resize((64, 36), Image.BILINEAR), np.float32)
            lines.append(np.minimum(np.abs(np.diff(g, axis=0, prepend=g[:1])) +
                                    np.abs(np.diff(g, axis=1, prepend=g[:, :1])), 60).ravel())
        seen.append(model.run(["pooler_output"], {"pixel_values": np.stack(batch).transpose(0, 3, 1, 2)})[0])
        on_progress(min(1.0, (i + 8) / len(pictures)))
    e = np.concatenate(seen)
    return e / np.linalg.norm(e, axis=1, keepdims=True), np.array(lines)


def _alike(x: np.ndarray, times: np.ndarray, apart: float, k: int = 4) -> np.ndarray:
    """How much of each picture's outline comes back at other times. A webcam in a room stays put for hours; a
    camera carried around never shows the same view twice. Pictures taken moments apart don't count."""
    x = x - x.mean(1, keepdims=True)
    x = x / (np.linalg.norm(x, axis=1, keepdims=True) + 1e-3)
    q = x @ x.T
    q[np.abs(times[:, None] - times[None]) < apart] = -1
    return np.sort(q, 1)[:, -k:].clip(0).mean(1)


def classify(times: np.ndarray, seen: np.ndarray, lines: np.ndarray, chapters: list[dict]) -> list[str]:
    """The kind of each picture."""
    n = len(times)
    words = np.load(WORDS)
    score = np.stack([np.sort(seen @ words[k].astype(np.float32).T, 1)[:, -3:].mean(1) for k in KINDS], 1) * 100
    span = float(times[-1] - times[0]) if n > 1 else 0.0
    still = _alike(lines, times, min(APART, span / 10))
    k = min(12, max(2, n // 6))
    q = seen @ seen.T
    near = np.argsort(-q, 1)[:, :k]
    w = np.exp((np.take_along_axis(q, near, 1) - 1) * 20)
    score = (score[near] * w[..., None]).sum(1) / w.sum(1, keepdims=True)
    score[:, 3] += 4 * np.clip((MOVING - still[near].mean(1)) / 0.08, -1.5, 1)
    for i, t in enumerate(times):
        kind = _chapter_kind(next((c["title"] for c in chapters if c["start"] <= t < c["end"]), None))
        score[i, 0] += 4 if kind == "game" else -NO_GAME
        score[i, 3] += 3 if kind == "irl" else -4 if kind == "game" else 0
    # The likeliest run of kinds, where every change has a price (the Viterbi method).
    change, best, back = CHANGE, score[0].copy(), []
    for i in range(1, n):
        b = int(best.argmax())
        jump = best[b] - change
        back.append([j if best[j] >= jump else b for j in range(len(KINDS))])
        best = np.maximum(best, jump) + score[i]
    path = [int(best.argmax())]
    for b in reversed(back):
        path.append(b[path[-1]])
    return [KINDS[j] for j in reversed(path)]


def join(times: list[float], kinds: list[str], chapters: list[dict], start: float, end: float) -> list[dict]:
    """Pictures -> sections. A change is placed halfway between the two pictures it happened between."""
    out: list[dict] = []
    for i, (t, k) in enumerate(zip(times, kinds)):
        if not out or out[-1]["kind"] != k:
            at = start if i == 0 else (times[i - 1] + t) / 2
            if out:
                out[-1]["end"] = at
            out.append({"start": at, "end": end, "kind": k})
    # Watching a video filmed outside looks like being outside. Nobody leaves for a few minutes between two videos.
    for a, b, c in zip(out, out[1:], out[2:]):
        if a["kind"] == c["kind"] == "react" and b["kind"] == "irl" and b["end"] - b["start"] < 600:
            b["kind"] = "react"
    return _name_games(out, chapters)


def _name_games(sections: list[dict], chapters: list[dict]) -> list[dict]:
    """Give gaming sections the game's name from Twitch, split where the game changes."""
    out = []
    for s in sections:
        cuts = [c for c in chapters if s["kind"] == "game" and c["end"] > s["start"] and c["start"] < s["end"]]
        parts = [{**s, "start": max(s["start"], c["start"]), "end": min(s["end"], c["end"]),
                  "label": c["title"] if _chapter_kind(c["title"]) == "game" else None} for c in cuts]
        parts = [p for p in parts if p["end"] - p["start"] >= 30] or [s]
        parts[0]["start"], parts[-1]["end"] = s["start"], s["end"]
        for a, b in zip(parts, parts[1:]):
            a["end"] = b["start"]
        for p in parts:
            if out and out[-1]["kind"] == p["kind"] and out[-1].get("label") == p.get("label"):
                out[-1]["end"] = p["end"]
            else:
                out.append(p)
    return [{"start": round(s["start"], 1), "end": round(s["end"], 1), "kind": s["kind"],
             **({"label": s["label"]} if s.get("label") else {})} for s in out]


def from_chapters(chapters: list[dict], start: float, end: float) -> list[dict]:
    """When the pictures can't be looked at: Twitch's categories, which can't tell reacting from chatting."""
    rows = [{"start": max(start, c["start"]), "end": min(end, c["end"]), "kind": _chapter_kind(c["title"]) or "chat"}
            for c in chapters if c["end"] > start and c["start"] < end]
    return _name_games(rows, chapters)


def find(url: str, start: float, end: float, models: Path, on_progress: Callable[[str, float], None]) -> dict:
    """{"sections": [{start, end, kind, label?}], "how": "picture" | "chapters", "step": seconds}, times in the VOD."""
    on_progress("Looking at what's on screen", 0)
    chapters, frames = look(url, start, end, lambda p: on_progress("Looking at what's on screen", p * 0.3))
    try:
        if len(frames) < 8:
            raise RuntimeError("Twitch sent too few pictures")
        with _lock:
            seen, lines = _measure([f for _, f in frames], models,
                                   lambda p: on_progress("Sorting gaming, reacting and chatting", 0.3 + p * 0.7))
        times = np.array([t for t, _ in frames])
        found = join(times.tolist(), classify(times, seen, lines, chapters), chapters, start, end)
        return {"sections": found, "how": "picture", "step": round(float(np.median(np.diff(times))), 1)}
    except Exception as e:
        log.warning("couldn't sort the stream by its picture: %s", e)
        return {"sections": from_chapters(chapters, start, end), "how": "chapters", "step": 0}


def at(sections: list[dict], start: float, end: float) -> dict | None:
    """The section most of start..end is in."""
    best = max(sections, key=lambda s: min(end, s["end"]) - max(start, s["start"]), default=None)
    return best if best and min(end, best["end"]) > max(start, best["start"]) else None
