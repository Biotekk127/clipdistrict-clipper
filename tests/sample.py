"""Original, fully synthetic ~2-minute test video. No third-party footage.

Calm narration, then one loud "reaction" (louder speech + a cheering-like noise burst + fast scene cuts)
around the middle, then calm again. Returns the video path and the true line timings.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

LINES = [  # (text, amplitude, pause after)
    ("Okay chat, we are just driving around the city tonight.", 60, 4.0),
    ("Nothing much is happening, the traffic is pretty slow.", 60, 5.0),
    ("I think we should stop and get some gas at the station.", 60, 6.0),
    ("Let me check the map real quick to find the next place.", 60, 6.0),
    ("Wait wait wait, who is that guy?", 120, 0.6),
    ("No way! Bro he just stole our car! Oh my god!", 200, 0.6),
    ("Get him! Go go go! This is insane!", 200, 3.0),
    ("Alright, that was crazy, let's calm down now.", 60, 6.0),
    ("Anyway, we are heading back to the garage for the night.", 60, 6.0),
    ("The weather is nice and the roads are empty out here.", 60, 6.0),
]


def _dur(path: Path) -> float:
    return float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0",
                                 str(path)], capture_output=True, text=True, check=True).stdout)


def make(out: Path) -> tuple[Path, list[dict]]:
    if not (shutil.which("espeak-ng") and shutil.which("ffmpeg")):
        raise RuntimeError("espeak-ng and ffmpeg are required")
    work = out.parent
    inputs, filt, timings, t = [], [], [], 0.0
    for i, (text, amp, pause) in enumerate(LINES):
        wav = work / f"line{i}.wav"
        subprocess.run(["espeak-ng", "-s", "150", "-a", str(amp), "-w", str(wav), text], check=True)
        d = _dur(wav)
        timings.append({"text": text, "start": round(t, 3), "end": round(t + d, 3)})
        t += d + pause
        inputs += ["-i", str(wav)]
        filt.append(f"[{i}:a]aresample=48000,apad=pad_dur={pause}[a{i}]")
    total = t
    loud_start = timings[4]["start"]
    loud_end = timings[6]["end"]
    concat = "".join(f"[a{i}]" for i in range(len(LINES)))
    # Quiet room tone everywhere, plus a loud noise burst ("crowd going wild") during the reaction.
    filt.append(f"{concat}concat=n={len(LINES)}:v=0:a=1[speech]")
    filt.append(f"anoisesrc=d={total}:c=pink:a=0.01:r=48000[tone]")
    filt.append(f"anoisesrc=d={loud_end - loud_start}:c=white:a=0.35:r=48000,"
                f"adelay={int(loud_start * 1000)}|{int(loud_start * 1000)},apad=whole_dur={total}[burst]")
    filt.append("[speech][tone][burst]amix=inputs=3:normalize=0[aout]")
    audio = work / "audio.wav"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *inputs, "-filter_complex", ";".join(filt),
                    "-map", "[aout]", "-t", f"{total}", str(audio)], check=True)
    # Video: slow scene; during the reaction, irregular hard cuts to different colours.
    cuts = [(0.8, 2.3, "blue"), (2.9, 4.6, "green"), (5.4, 6.2, "yellow"), (7.5, 9.6, "purple"), (10.1, 11.0, "white")]
    boxes = ",".join(f"drawbox=x=0:y=0:w=iw:h=ih:color={c}:t=fill:enable='between(t,{loud_start + a:.2f},"
                     f"{loud_start + b:.2f})'" for a, b, c in cuts)
    subprocess.run([
        "ffmpeg", "-y", "-loglevel", "error",
        "-f", "lavfi", "-i", f"testsrc2=size=1920x1080:rate=30:duration={total}",
        "-i", str(audio),
        "-vf", f"drawbox=x='mod(t*120,1700)':y=600:w=220:h=140:color=red@0.8:t=fill,{boxes}",
        "-c:v", "libx264", "-preset", "veryfast", "-g", "15", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "160k", "-shortest", str(out)], check=True)
    (work / "timings.json").write_text(json.dumps(timings))
    return out, timings


def fake_transcript(timings: list[dict]) -> dict:
    """What a speech model would return for the sample: the real line texts with evenly spread word times."""
    segs = []
    for tm in timings:
        words = tm["text"].split()
        step = (tm["end"] - tm["start"]) / len(words)
        segs.append({"start": tm["start"], "end": tm["end"], "text": tm["text"],
                     "words": [{"start": round(tm["start"] + i * step, 3), "end": round(tm["start"] + (i + 1) * step, 3),
                                "word": w} for i, w in enumerate(words)]})
    return {"segments": segs, "language": "en"}


def fake_long(n: int = 1200, seed: int = 1):
    """A synthetic 20-minute 'stream' for the picker: lines of speech with pauses, a few long quiet patches and
    some big reactions. Returns (transcript, loudness per second)."""
    import random

    import numpy as np
    rnd = random.Random(seed)
    segs, t = [], 3.0
    lines = ["what is he doing", "no way bro", "look at this guy", "oh my god", "that's insane", "wait wait wait",
             "he just stole the car", "chat are you seeing this", "bro", "let's go", "nah this is crazy", "okay okay"]
    while t < n - 5:
        if rnd.random() < 0.06:
            t += rnd.uniform(15, 25)
            continue
        dur = rnd.uniform(1.5, 5.0)
        text = rnd.choice(lines)
        k = text.split()
        words = [{"start": round(t + dur * i / len(k), 2), "end": round(t + dur * i / len(k) + dur / len(k) * 0.9, 2),
                  "word": w} for i, w in enumerate(k)]
        segs.append({"start": round(t, 2), "end": round(t + dur, 2), "text": text, "words": words})
        t += dur + rnd.uniform(0.3, 2.5)
    db = np.full(n, -40.0)
    for s in segs:
        db[int(s["start"]):int(s["end"]) + 1] = rnd.uniform(-28, -20)
    for c in (200, 470, 520, 610, 900, 950, 1010):
        db[c:c + 3] = -6
    return {"segments": segs, "language": "en"}, db.astype(np.float32)
