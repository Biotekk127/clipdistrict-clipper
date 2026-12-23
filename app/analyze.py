"""Find the best moments without any paid AI.

Signals, scored per second of the video:
- loud:   how loud this moment is compared with the rest of the video
- spike:  a sudden jump in volume (shouting, laughing, screaming)
- speech: fast talking / back-and-forth (from the transcript)
- hype:   reaction words ("no way", "bro", "oh my god", laughing...)
- scene:  lots of cuts/action on screen
- heat:   YouTube's "most replayed" graph, when the video has one
"""
from __future__ import annotations

import math
import re
import subprocess
from pathlib import Path

import numpy as np

from app.media import FFMPEG

HYPE_PHRASES = [
    "no way", "oh my god", "oh my gosh", "what the", "let's go", "lets go", "are you serious", "you're joking",
    "are you kidding", "holy", "oh no", "run run", "get out", "shut up", "i'm dead", "im dead", "i can't",
    "what just happened", "did you see", "look at", "watch this", "bro", "dude", "yo ", "wait", "crazy",
    "insane", "unbelievable", "haha", "hahaha", "lol", "lmao", "cops", "police", "chase", "shoot", "go go",
    "help", "oh shit", "what?!", "nah", "bruh", "sheesh", "clip that", "clip it",
]
SWEARS = re.compile(r"\b(fuck\w*|shit\w*|damn|hell|bitch\w*|ass)\b", re.I)


def loudness_per_second(src: Path, lo: float, hi: float) -> np.ndarray:
    """Loudest half-second (dBFS) in each second, streamed so long VODs don't fill memory."""
    rate, hop = 8000, 4000
    cmd = [FFMPEG, "-hide_banner", "-v", "error", "-ss", f"{lo:.3f}", "-t", f"{hi - lo:.3f}", "-i", str(src),
           "-vn", "-ac", "1", "-ar", str(rate), "-f", "s16le", "-"]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    vals: list[float] = []
    assert proc.stdout
    while True:
        buf = proc.stdout.read(hop * 2)
        if not buf:
            break
        x = np.frombuffer(buf[: len(buf) // 2 * 2], dtype=np.int16).astype(np.float32) / 32768.0
        rms = float(np.sqrt(np.mean(x * x))) if x.size else 0.0
        vals.append(20 * math.log10(max(rms, 1e-5)))
    proc.wait()
    n = max(1, math.ceil(hi - lo))
    halves = np.array(vals or [-100.0], dtype=np.float32)
    if halves.size % 2:
        halves = np.append(halves, halves[-1])
    per_sec = halves.reshape(-1, 2).max(axis=1)
    out = np.full(n, -100.0, dtype=np.float32)
    out[: min(n, per_sec.size)] = per_sec[:n]
    return out


def scene_changes(src: Path, lo: float, hi: float) -> list[float]:
    """Cut times, decoding only keyframes so it stays fast on multi-hour VODs."""
    cmd = [FFMPEG, "-hide_banner", "-nostats", "-skip_frame", "nokey", "-ss", f"{lo:.3f}", "-t", f"{hi - lo:.3f}",
           "-i", str(src), "-an", "-sn", "-vf", "scale=160:-2,select='gt(scene\\,0.30)',showinfo", "-f", "null", "-"]
    r = subprocess.run(cmd, capture_output=True, text=True)
    return [lo + float(m) for m in re.findall(r"pts_time:([0-9.]+)", r.stderr)]


def _rank(x: np.ndarray) -> np.ndarray:
    if x.size < 2:
        return np.zeros_like(x)
    order = x.argsort(kind="stable")
    r = np.empty(x.size, dtype=np.float32)
    r[order] = np.arange(x.size, dtype=np.float32)
    return r / (x.size - 1)


def _smooth(x: np.ndarray, width: int) -> np.ndarray:
    if width <= 1 or x.size == 0:
        return x
    k = np.ones(width, dtype=np.float32) / width
    return np.convolve(x, k, mode="same")


def _norm(x: np.ndarray, pct: float = 95) -> np.ndarray:
    top = float(np.percentile(x, pct)) if x.size else 0.0
    return np.clip(x / top, 0, 1) if top > 0 else np.zeros_like(x)


def hype_hits(text: str) -> list[str]:
    t = " " + re.sub(r"\s+", " ", text.lower()) + " "
    hits = [p for p in HYPE_PHRASES if p in t]
    hits += [m.group(0).lower() for m in SWEARS.finditer(text)]
    if text.count("!") >= 1:
        hits.append("!")
    return hits


def build_signals(db: np.ndarray, lo: float, transcript: dict | None, scenes: list[float],
                  heatmap: list[dict] | None) -> dict[str, np.ndarray]:
    n = db.size
    t = np.arange(n, dtype=np.float32)
    audible = db > -55
    loud = _rank(db) * audible
    baseline = np.array([np.median(db[max(0, i - 12): max(1, i - 2)]) for i in range(n)], dtype=np.float32)
    spike = np.clip((db - baseline) / 15.0, 0, 1) * audible

    speech = np.zeros(n, dtype=np.float32)
    hype = np.zeros(n, dtype=np.float32)
    voice = np.zeros(n, dtype=np.float32)
    if transcript:
        for seg in transcript.get("segments", []):
            for w in seg.get("words") or []:
                i = int(w["start"] - lo)
                if 0 <= i < n:
                    speech[i] += 1
                    voice[i] = 1
            hits = hype_hits(seg.get("text", ""))
            if hits:
                i0, i1 = int(seg["start"] - lo), int(math.ceil(seg["end"] - lo))
                hype[max(0, i0): max(0, min(n, i1 + 1))] += len(hits)
        speech = _norm(_smooth(speech, 5))
        hype = 1 - np.exp(-_smooth(hype, 5))
    # The streamer reacting: a loud jump or reaction words *while someone is talking*. Game explosions with
    # nobody talking don't count, so clips centre on the person, not the game.
    voice_near = np.clip(_smooth(voice, 3) * 3, 0, 1)
    react = np.clip(np.maximum(spike, 0.8 * hype) * voice_near, 0, 1) if transcript else np.zeros(n, np.float32)

    scene = np.zeros(n, dtype=np.float32)
    for s in scenes:
        i = int(s - lo)
        if 0 <= i < n:
            scene[i] += 1
    scene = _norm(_smooth(scene, 7))

    heat = None
    if heatmap:
        heat = np.zeros(n, dtype=np.float32)
        for h in heatmap:
            i0, i1 = int(h["start"] - lo), int(math.ceil(h["end"] - lo))
            if i1 > 0 and i0 < n:
                heat[max(0, i0): min(n, i1)] = h["value"]
        heat = heat if heat.max() > 0 else None
    return {"t": t, "db": db, "loud": loud, "spike": spike, "speech": speech, "hype": hype, "scene": scene,
            "heat": heat, "react": react.astype(np.float32)}


FOCUS = ("streamer", "action")
SIGNALS = ("react", "hype", "speech", "spike", "loud", "scene")


def weights(has_transcript: bool, has_heat: bool, focus: str = "streamer",
            tune: dict[str, float] | None = None) -> dict[str, float]:
    """How much each signal counts. 'streamer' (default): the person reacting and talking matters most.
    'action': big in-game moments. tune = multipliers learned from the user's 👍/👎 ratings."""
    if focus == "action":
        w = {"react": 0.0, "loud": 0.20, "spike": 0.28, "speech": 0.16, "hype": 0.21, "scene": 0.15}
    else:
        w = {"react": 0.30, "hype": 0.24, "speech": 0.20, "spike": 0.10, "loud": 0.10, "scene": 0.06}
    if not has_transcript:
        w = {"react": 0.0, "loud": 0.32, "spike": 0.45, "speech": 0.0, "hype": 0.0, "scene": 0.23}
    if tune:
        w = {k: v * float(tune.get(k, 1.0)) for k, v in w.items()}
        total = sum(w.values()) or 1.0
        w = {k: v / total for k, v in w.items()}
    if has_heat:
        w = {k: v * 0.6 for k, v in w.items()} | {"heat": 0.4}
    return w


REASONS = {
    "react": "Streamer reacting (shouting or laughing while talking)",
    "heat": "One of the most replayed parts of the video",
    "spike": "Sudden loud reaction (shouting or laughing)",
    "loud": "High-energy audio",
    "speech": "Fast back-and-forth talking",
    "hype": "Reaction words",
    "scene": "Lots of action on screen",
}


def speech_units(segs: list[dict], db: np.ndarray, lo: float, hi: float) -> list[tuple[float, float, str]]:
    """Stretches of talking, as (start, end, text). From the transcript when there is one, otherwise from
    the volume: anything clearly above the quiet background counts as someone talking or something happening."""
    if segs:
        return [(float(s["start"]), float(s["end"]), s.get("text", "")) for s in segs if s["end"] > s["start"]]
    n = db.size
    if n == 0:
        return []
    floor = float(np.percentile(db, 20))
    active = (db > max(floor + 6, -55)).astype(np.int8)
    # Join runs separated by less than a second; each run becomes a unit.
    units, i = [], 0
    while i < n:
        if active[i]:
            j = i
            while j + 1 < n and (active[j + 1] or (j + 2 < n and active[j + 2])):
                j += 1
            units.append((lo + i, lo + j + 1, ""))
            i = j + 1
        else:
            i += 1
    # Split very long runs (constant noise) into 6-second pieces so windows can still start inside them.
    out = []
    for a, b, t in units:
        while b - a > 12:
            out.append((a, a + 6, t))
            a += 6
        out.append((a, b, t))
    if not out:  # silent video: plain 5-second blocks
        out = [(lo + k, min(hi, lo + k + 5), "") for k in range(0, int(hi - lo), 5)]
    return out


def activity_seconds(sections: list[dict] | None, lo: float, n: int) -> dict[str, np.ndarray]:
    """For each kind of activity in a Twitch VOD (see app.sections): 1 for every second it was going on."""
    out: dict[str, np.ndarray] = {}
    for s in sections or []:
        on = out.setdefault(s["kind"], np.zeros(n, dtype=np.float32))
        on[max(0, int(s["start"] - lo)): max(0, int(math.ceil(s["end"] - lo)))] = 1
    return {k: v for k, v in out.items() if v.any()}


def _shares(on: dict[str, np.ndarray], count: int) -> dict[str, int]:
    """How many of `count` picks each activity is promised, most common first. A little over half are promised, by
    time spent, and at least one each; the rest go to the best moments of any kind."""
    secs = {k: float(v.sum()) for k, v in on.items() if k != "break"}
    total = sum(secs.values()) or 1.0
    real = [k for k in sorted(secs, key=lambda k: -secs[k]) if secs[k] >= max(120.0, 0.02 * total)]
    out: dict[str, int] = {}
    for k in real:
        room = count - sum(out.values()) - (len(real) - len(out) - 1)  # keep one for each kind still to come
        out[k] = max(0, min(max(1, int(0.6 * count * secs[k] / total)), max(1, room), count - sum(out.values())))
    return out


def _choose(cands: list[dict], count: int, gap: float, sections: list[dict] | None, lo: float, n: int) -> list[dict]:
    """The best clips that don't touch each other. On a sorted Twitch VOD, every activity gets some."""
    chosen: list[dict] = []

    def fill(ranked: list[dict], want: int) -> None:
        for c in ranked:
            if want <= 0 or len(chosen) >= count:
                return
            if all(c["end"] + gap <= o["start"] or c["start"] >= o["end"] + gap for o in chosen):
                chosen.append(c)
                want -= 1

    on = activity_seconds(sections, lo, n)
    if len(on) > 1:
        sums = {k: np.concatenate([[0.0], np.cumsum(v)]) for k, v in on.items()}
        for c in cands:
            i0, i1 = int(c["start"] - lo), min(n, max(int(c["start"] - lo) + 1, int(c["end"] - lo)))
            part = {k: (v[i1] - v[i0]) / (i1 - i0) for k, v in sums.items()}
            c["activity"] = max(part, key=part.get)
            if part[c["activity"]] < 0.85:
                c["score"] -= 0.06  # half game, half something else
        cands = [c for c in cands if c["activity"] != "break"] or cands
    ranked = sorted(cands, key=lambda c: -c["score"])
    if len(on) > 1:
        for k, want in _shares(on, count).items():
            fill([c for c in ranked if c["activity"] == k], want)
        for c in cands:
            c.pop("activity")
    fill(ranked, count)
    return chosen


def listen_spans(sig: dict[str, np.ndarray], lo: float, hi: float, width: float, budget: float,
                 focus: str = "streamer", tune: dict[str, float] | None = None,
                 sections: list[dict] | None = None) -> list[tuple[float, float]]:
    """The parts of a long stream worth listening to, from its sound and picture alone: about `budget` seconds in
    windows of `width`. Half goes to the best window of each equal stretch, so a quiet hour still gets heard; the
    rest goes to the strongest moments anywhere. With sections, every activity gets heard and break screens don't."""
    n = sig["db"].size
    w = weights(False, sig.get("heat") is not None, focus, tune)
    score = _smooth(sum(w[k] * sig[k] for k in w).astype(np.float32), 5)
    left = score.copy()
    taken: list[tuple[float, float]] = []
    on = activity_seconds(sections, lo, n)
    if "break" in on and not on["break"].all():
        left[on["break"] > 0] = -1

    def take(a: int, b: int, where: np.ndarray | None = None) -> bool:
        i = a + int(np.argmax(left[a:b] if where is None else np.where(where[a:b] > 0, left[a:b], -1)))
        if left[i] < 0:
            return False
        start = min(max(lo, lo + i - 0.6 * width), max(lo, hi - width))  # more before the moment than after it
        taken.append((start, min(hi, start + width)))
        left[max(0, int(i - 0.8 * width)): int(i + 0.8 * width) + 1] = -1
        return True

    windows = max(2, int(budget / width))
    even = windows // 2
    for k in range(even):
        a, b = n * k // even, n * (k + 1) // even
        if b > a:
            take(a, b)
    for k, want in _shares(on, windows).items():
        have = sum(on[k][min(n - 1, int(a + 0.6 * width - lo))] > 0 for a, _ in taken)
        while have < want and len(taken) < windows and take(0, n, on[k]):
            have += 1
    while len(taken) < windows and take(0, n):
        pass
    out: list[list[float]] = []
    for a, b in sorted(taken):
        if out and a - out[-1][1] < 30:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return [(round(a, 2), round(b, 2)) for a, b in out]


STARTS_MID_THOUGHT = re.compile(r"^\s*(and|but|so|because|cause|or|then|which|that)\b", re.I)


def _prepare(sig: dict[str, np.ndarray], lo: float, hi: float, transcript: dict | None, focus: str,
             tune: dict[str, float] | None) -> dict:
    """What every picker needs: the per-second score, the talking stretches, and running sums."""
    n = sig["db"].size
    has_t = bool(transcript and transcript.get("segments"))
    w = weights(has_t, sig.get("heat") is not None, focus, tune)
    score = sum(w[k] * sig[k] for k in w).astype(np.float32)
    segs = transcript["segments"] if has_t else []
    units = speech_units(segs, sig["db"], lo, hi)
    if focus == "action" and segs:  # game moments can happen with nobody talking: add loud stretches too
        sound = [u for u in speech_units([], sig["db"], lo, hi)
                 if not any(u[0] < s["end"] and u[1] > s["start"] for s in segs)]
        units = sorted(units + sound)
    talk = np.zeros(n, dtype=np.float32)  # 1 where someone is talking / something audible happens
    for a, b, _ in units:
        talk[max(0, int(a - lo)): max(0, min(n, int(math.ceil(b - lo))))] = 1
    # Seconds that gentle jump cuts (render.GENTLE) will take out, so long clips are measured as watched.
    cut = np.zeros(n, dtype=np.float32)
    prev = None
    # On a long stream only some parts are listened to. The time between them isn't a pause anyone will cut.
    skipped = [a for a, _ in (transcript or {}).get("heard") or []]
    for sg in segs:
        for wd in sg.get("words") or []:
            if prev is not None and wd["start"] - prev > 2.0 and not any(prev < a <= wd["start"] for a in skipped):
                i = int(prev - lo)
                if 0 <= i < n:
                    cut[i] += (wd["start"] - prev) - 0.6
            prev = max(prev or wd["end"], wd["end"])
    return {"n": n, "has_t": has_t, "w": w, "score": score, "segs": segs, "units": units, "talk": talk,
            "rsum": np.concatenate([[0.0], np.cumsum(cut)]),
            "csum": np.concatenate([[0.0], np.cumsum(score)]), "tsum": np.concatenate([[0.0], np.cumsum(talk)]),
            "streamer": focus != "action" and has_t}


def pick_clips(sig: dict[str, np.ndarray], lo: float, hi: float, transcript: dict | None,
               count: int, mn: float, mx: float, focus: str = "streamer",
               tune: dict[str, float] | None = None, sections: list[dict] | None = None) -> list[dict]:
    """Pick whole conversations, not just the loudest seconds.

    Every candidate clip starts where someone starts talking after a pause and ends where an exchange
    finishes, so nothing is cut off mid-sentence or mid-conversation. Candidates are then scored on:
    how strong the moment is, a clean pause before and after, something happening in the first seconds
    (the hook), the big moment landing in the second half (the payoff), little dead air, and a length
    around 25-45 seconds that people watch to the end."""
    P = _prepare(sig, lo, hi, transcript, focus, tune)
    n, w, score, segs, units, csum, tsum = P["n"], P["w"], P["score"], P["segs"], P["units"], P["csum"], P["tsum"]
    has_t, streamer = P["has_t"], P["streamer"]
    if not units:
        return []
    pref = min(mx, max(mn, 32.0))

    cands = []
    for i, (a, _, text_a) in enumerate(units):
        if a < lo:  # a line that started before the skipped intro: starting there would cut it in half
            continue
        gap_before = a - units[i - 1][1] if i > 0 else 3.0
        start = max(lo, a - min(0.25, max(0.0, gap_before / 2)))
        for j in range(i, len(units)):
            b = units[j][1]
            if b > hi:
                break
            gap_after = units[j + 1][0] - b if j + 1 < len(units) else 3.0
            end = min(hi, b + min(0.5, max(0.1, gap_after / 2)))
            dur = end - start
            if dur > mx:
                break
            if dur < mn:
                continue
            i0, i1 = int(start - lo), min(n, max(int(start - lo) + 1, int(end - lo)))
            win = score[i0:i1]
            k = min(5, win.size)
            top = float(np.partition(win, -k)[-k:].mean())
            mean = float((csum[i1] - csum[i0]) / (i1 - i0))
            base = 0.5 * mean + 0.5 * top
            peak_pos = (int(np.argmax(win)) + 0.5) / win.size
            dead = 1 - float((tsum[i1] - tsum[i0]) / (i1 - i0))
            hook = float(score[i0:min(i1, i0 + 3)].max()) / (top + 1e-6)
            bonus = 0.07 * min(1.0, gap_before / 1.2) + 0.07 * min(1.0, gap_after / 1.2)
            bonus += 0.05 * min(1.0, hook)                                   # something happens right away
            # payoff: the big moment lands after a short setup, with the reaction/aftermath still in the clip
            if streamer:
                bonus += 0.06 if 0.2 <= peak_pos <= 0.7 else (-0.06 if peak_pos > 0.8 else 0.0)
            else:
                bonus += 0.05 if 0.3 <= peak_pos <= 0.9 else (-0.03 if peak_pos > 0.95 else 0.0)
            bonus -= (0.35 if streamer else 0.25) * max(0.0, dead - 0.2)       # dead air / nobody talking
            bonus -= 0.05 * min(1.0, ((dur - pref) / 25.0) ** 2)              # length people finish
            last_text = units[j][2].strip()
            if last_text.endswith("?"):
                bonus -= 0.06    # a question with the answer cut off
            if STARTS_MID_THOUGHT.match(text_a or ""):
                bonus -= 0.04    # starts in the middle of a thought
            cands.append({"start": round(start, 2), "end": round(end, 2), "score": base + bonus, "base": base,
                          "peak": lo + i0 + int(np.argmax(win)), "dead": dead})

    chosen = _choose(cands, count, 2, sections, lo, n)

    return sorted(_describe(chosen, sig, lo, transcript, P), key=lambda c: -c["score"])


SHORTS_MAX = 180.0                                       # YouTube Shorts can be up to 3 minutes
MARATHON_MAX = {"youtube": SHORTS_MAX, "tiktok": 240.0}  # TikTok: up to 4 minutes
MARATHON_MIN = 60.0
PART_LEN = {"short": (45.0, 75.0), "normal": (60.0, 90.0), "long": (90.0, 150.0)}


class _Sustain:
    """Scores long stretches on how well they hold attention all the way through: a high average, big moments
    spread across the whole stretch, no long dead patches, and something happening in the first seconds."""

    def __init__(self, P: dict, lo: float, trims_pauses: bool = False):
        self.P, self.lo = P, lo
        self.quiet_cost = 0.35 if trims_pauses else 1.0  # jump cuts take most silent stretches out anyway
        score, n = P["score"], P["n"]
        self.thr = float(np.percentile(score, 88)) if n else 1.0
        hot = (score >= self.thr).astype(np.float32)
        self.hsum = np.concatenate([[0.0], np.cumsum(hot)])
        # Big moments: strongest seconds, at least 15 s apart.
        peaks: list[int] = []
        for i in np.argsort(-score, kind="stable"):
            if score[i] < self.thr:
                break
            if all(abs(int(i) - q) >= 15 for q in peaks):
                peaks.append(int(i))
        mark = np.zeros(n, dtype=np.float32)
        mark[peaks] = 1
        self.psum = np.concatenate([[0.0], np.cumsum(mark)])
        # Length of the quiet run (nobody talking) ending at each second.
        run = np.zeros(n, dtype=np.float32)
        quiet = P["talk"] < 0.5
        for i in range(n):
            run[i] = (run[i - 1] + 1 if i else 1) if quiet[i] else 0
        self.run = run

    def value(self, start: float, end: float, pref: float) -> tuple[float, dict]:
        P, lo = self.P, self.lo
        n = P["n"]
        i0 = max(0, int(start - lo))
        i1 = min(n, max(i0 + 1, int(end - lo)))
        L = i1 - i0
        mean = float((P["csum"][i1] - P["csum"][i0]) / L)
        dead = 1 - float((P["tsum"][i1] - P["tsum"][i0]) / L)
        longest_quiet = float(min(self.run[i0:i1].max(initial=0), L))
        blocks = max(1, L // 20)                                   # how many 20 s blocks have a big moment
        covered = sum(1 for b in range(blocks)
                      if self.hsum[i0 + (b + 1) * L // blocks] - self.hsum[i0 + b * L // blocks] > 0) / blocks
        peaks = float(self.psum[i1] - self.psum[i0])
        first = P["score"][i0:min(i1, i0 + 8)]
        hook = float(first.max()) / max(self.thr, 1e-6) if first.size else 0.0
        val = 0.55 * mean + 0.16 * covered + 0.05 * min(1.0, peaks / max(1.0, L / 40))
        val += 0.06 if hook >= 0.9 else -0.06 * (0.9 - hook)          # jump straight into the action
        val -= 0.30 * self.quiet_cost * max(0.0, dead - 0.25)
        val -= 0.12 * self.quiet_cost * min(1.0, max(0.0, longest_quiet - 10) / 10)  # 15 s+ of nothing loses viewers
        val -= 0.03 * min(1.0, ((end - start - pref) / 60.0) ** 2)
        return val, {"covered": covered, "peaks": peaks, "hook": hook, "dead": dead}


def _windows(P: dict, lo: float, hi: float, mn: float, mx: float):
    """Every (start, end) running from where someone starts talking to where an exchange finishes."""
    units = P["units"]
    for i, (a, _, text_a) in enumerate(units):
        if a < lo:  # a line that started before the skipped intro: starting there would cut it in half
            continue
        gap_before = a - units[i - 1][1] if i > 0 else 3.0
        start = max(lo, a - min(0.25, max(0.0, gap_before / 2)))
        for j in range(i, len(units)):
            b = units[j][1]
            if b > hi:
                break
            gap_after = units[j + 1][0] - b if j + 1 < len(units) else 3.0
            end = min(hi, b + min(0.5, max(0.1, gap_after / 2)))
            if end - start > mx:
                break
            if end - start >= mn:
                yield i, j, start, end, gap_before, gap_after, text_a, units[j][2]


def _watched(P: dict, lo: float, start: float, end: float) -> float:
    """How long a stretch lasts after gentle jump cuts."""
    i0, i1 = max(0, int(start - lo)), min(P["n"], max(0, int(end - lo)))
    return (end - start) - float(P["rsum"][i1] - P["rsum"][i0]) if i1 > i0 else end - start


def _payoff_ok(P: dict, lo: float, start: float, end: float) -> float:
    """+ when the biggest moment lands with its aftermath still in the clip, - when it ends right on it."""
    i0, i1 = int(start - lo), max(int(start - lo) + 1, int(end - lo))
    pos = (int(np.argmax(P["score"][i0:i1])) + 0.5) / (i1 - i0)
    return 0.03 if pos <= 0.85 else -0.05


def pick_marathon(sig: dict[str, np.ndarray], lo: float, hi: float, transcript: dict | None, count: int,
                  max_len: float = SHORTS_MAX, focus: str = "streamer",
                  tune: dict[str, float] | None = None, trims_pauses: bool = True,
                  sections: list[dict] | None = None) -> list[dict]:
    """Long clips (1 minute up to max_len) that keep people watching: several big moments spread through, no
    dead patches, starting right where the action starts, never cut mid-sentence."""
    P = _prepare(sig, lo, hi, transcript, focus, tune)
    if not P["units"] or hi - lo < MARATHON_MIN:
        return []
    mx = min(max_len, hi - lo)
    mn = min(MARATHON_MIN, mx)
    pref = min(mx, max(mn, 0.66 * mx))
    S = _Sustain(P, lo, trims_pauses)
    cands = _marathon_cands(P, S, lo, hi, mn, mx, pref, trims_pauses, need=mn)
    if not cands:  # a short video with long pauses: the longest clip it holds, even if under a minute once trimmed
        cands = _marathon_cands(P, S, lo, hi, mn, mx, pref, trims_pauses, need=min(mn, 30.0))
    chosen = _choose(cands, count, 10, sections, lo, P["n"])
    for c in chosen:
        info = c.pop("info")
        c["kind"] = "marathon"
        extra = [f"{int(info['peaks'])} big moments spread through it" if info["peaks"] >= 2 else
                 "Holds attention the whole way"]
        if info["hook"] >= 0.9:
            extra.append("Starts right in the action")
        c["extra_reasons"] = extra
    return sorted(_describe(chosen, sig, lo, transcript, P, scale=0.8), key=lambda c: -c["score"])


def _marathon_cands(P: dict, S: "_Sustain", lo: float, hi: float, mn: float, mx: float, pref: float,
                    trims_pauses: bool, need: float) -> list[dict]:
    cands = []
    for i, j, start, end, gb, ga, text_a, text_b in _windows(P, lo, hi, mn, mx):
        watched = _watched(P, lo, start, end) if trims_pauses else end - start
        if watched < need:
            continue  # under a minute once the dead air is cut
        val, info = S.value(start, end, pref)
        val += 0.08 * min(1.0, (watched - mn) / max(1.0, pref - mn))  # the point is watch time: longer wins ties
        val += 0.03 * min(1.0, gb / 1.2) + 0.03 * min(1.0, ga / 1.2) + _payoff_ok(P, lo, start, end)
        if text_b.strip().endswith("?"):
            val -= 0.05
        if STARTS_MID_THOUGHT.match(text_a or ""):
            val -= 0.04
        cands.append({"start": round(start, 2), "end": round(end, 2), "score": val, "info": info,
                      "peak": lo + int(start - lo) + int(np.argmax(P["score"][int(start - lo):max(int(start - lo) + 1, int(end - lo))]))})
    return cands


def pick_series(sig: dict[str, np.ndarray], lo: float, hi: float, transcript: dict | None, parts: int = 0,
                part_len: str = "normal", focus: str = "streamer",
                tune: dict[str, float] | None = None, trims_pauses: bool = True) -> list[dict]:
    """A Part 1, Part 2 … Final series: the best continuous stretch of the video, cut into back-to-back parts.
    Each cut sits in a pause just before a big moment (a cliffhanger), so people want the next part.
    parts=0 picks 3-5 parts, whichever makes the strongest series."""
    P = _prepare(sig, lo, hi, transcript, focus, tune)
    if not P["units"]:
        return []
    plo, phi = PART_LEN.get(part_len, PART_LEN["normal"])
    S = _Sustain(P, lo, trims_pauses)
    options = [parts] if parts else [3, 4, 5]
    best = None
    for N in options:
        mn, mx = N * plo, N * phi
        if hi - lo < N * plo:
            continue
        pref = N * (plo + phi) / 2
        for i, j, start, end, gb, ga, text_a, text_b in _windows(P, lo, hi, mn, mx):
            val, info = S.value(start, end, pref)
            val += _payoff_ok(P, lo, start, end) + 0.03 * min(1.0, ga / 1.2)
            if STARTS_MID_THOUGHT.match(text_a or ""):
                val -= 0.04
            val += 0.01 * N if parts == 0 else 0.0  # auto: a longer series wins a near tie
            if best is None or val > best[0]:
                best = (val, N, start, end, info)
    if best is None:  # video too short for even 3 short parts: as many parts as fit
        N = max(2, int((hi - lo) // plo))
        if (hi - lo) < 2 * min(plo, 30):
            return []
        best = (0.0, N, lo, hi, {})
    _, N, start, end, _ = best
    cuts = _series_cuts(P, S, lo, start, end, N, plo, phi)
    out = []
    for k, (a, b) in enumerate(cuts, 1):
        i0, i1 = int(a - lo), max(int(a - lo) + 1, int(b - lo))
        val, _ = S.value(a, b, (plo + phi) / 2)
        out.append({"start": round(a, 2), "end": round(b, 2), "score": val, "part": k, "parts": len(cuts),
                    "kind": "series", "peak": lo + i0 + int(np.argmax(P["score"][i0:i1])),
                    "extra_reasons": ["Final part: the payoff" if k == len(cuts) else
                                      "Ends just before a big moment (cliffhanger)"]})
    return _describe(out, sig, lo, transcript, P, scale=0.8)


def _series_cuts(P: dict, S: _Sustain, lo: float, start: float, end: float, N: int, plo: float,
                 phi: float) -> list[tuple[float, float]]:
    """Where each part ends. Cuts go in pauses between talking (never mid-sentence), preferring the pause
    right before a big moment, near an even split."""
    units = [u for u in P["units"] if u[0] >= start - 0.3 and u[1] <= end + 0.6]
    score = P["score"]
    cuts, a = [], start
    for k in range(1, N):
        left = N - k                                    # parts still to come after this one
        target = a + (end - a) / (left + 1)
        best = None
        for idx in range(len(units) - 1):
            b, nxt = units[idx][1], units[idx + 1][0]
            if not (plo <= b - a <= phi and left * plo <= end - nxt <= left * phi):
                continue
            pause = min(1.0, (nxt - b) / 1.0)
            j0 = int(nxt - lo)
            ahead = score[j0:j0 + 8]
            cliff = float(ahead.max()) / max(S.thr, 1e-6) if ahead.size else 0.0
            val = 0.5 * min(1.2, cliff) + 0.3 * pause - 0.4 * abs(b - target) / max(1.0, phi - plo)
            if best is None or val > best[0]:
                best = (val, b, nxt)
        if best is None:  # no pause fits the limits: nearest pause to an even split
            near = min(range(len(units) - 1), key=lambda t: abs(units[t][1] - target)) if len(units) > 1 else None
            if near is None:
                b = nxt = target
            else:
                b, nxt = units[near][1], units[near + 1][0]
            best = (0.0, b, nxt)
        _, b, nxt = best
        gap = max(0.0, nxt - b)
        cut_end = b + min(0.4, gap / 2)
        cuts.append((a, cut_end))
        a = max(cut_end, nxt - min(0.25, gap / 2))
    cuts.append((a, end))
    return [(round(x, 2), round(y, 2)) for x, y in cuts]


def _describe(chosen: list[dict], sig: dict, lo: float, transcript: dict | None, P: dict,
              scale: float = 0.85) -> list[dict]:
    """Adds what the page shows for each clip: reasons, the best quote, a 1-99 score, zooms and features."""
    w, score, segs, has_t = P["w"], P["score"], P["segs"], P["has_t"]
    means = {k: float(sig[k].mean()) if sig.get(k) is not None else 0.0 for k in w}
    for c in chosen:
        i0, i1 = int(c["start"] - lo), max(int(c["start"] - lo) + 1, int(c["end"] - lo))
        # Describe the clip by its strongest stretch (the 8 best seconds), not the calm build-up around it.
        peak_idx = i0 + np.argsort(-score[i0:i1], kind="stable")[:8]
        reasons = []
        for k in sorted(w, key=lambda k: -w[k]):
            if w[k] == 0:
                continue
            m = float(sig[k][peak_idx].mean())
            if m > 0.35 and m > 1.4 * max(means[k], 0.05):
                reasons.append(REASONS[k])
        words_in = [s for s in segs if s["end"] > c["start"] and s["start"] < c["end"]]
        hits: list[str] = []
        for s in words_in:
            hits += [h for h in hype_hits(s["text"]) if h != "!"]
        if hits and REASONS["hype"] in reasons:
            uniq = list(dict.fromkeys(h.strip() for h in hits))[:3]
            reasons[reasons.index(REASONS["hype"])] = "Reaction words: " + ", ".join(f'"{u}"' for u in uniq)
        reasons = c.pop("extra_reasons", []) + reasons
        if has_t and len(words_in) >= 2:
            reasons.append("Whole conversation, not cut off" if len(words_in) >= 3 else "Complete exchange")
        c["reasons"] = reasons[:4] or ["Strongest moment found in this part of the video"]
        c["quote"] = best_quote(words_in, lo, sig)
        c["score"] = round(max(1.0, min(99.0, 100 * c["score"] / scale)), 0)
        c["duration"] = round(c["end"] - c["start"], 2)
        dur = c["end"] - c["start"]
        c["zooms"] = zoom_moments(sig, lo, c["start"], c["end"], transcript, most=max(3, int(dur // 25)))
        c["features"] = clip_features(sig, lo, c["start"], c["end"])
        c.pop("base", None)
        c.pop("dead", None)
    return chosen


def clip_features(sig: dict, lo: float, start: float, end: float) -> dict[str, float]:
    """What a clip is made of (average of each signal over its strongest 10 seconds). Stored with each clip
    so the user's 👍/👎 ratings can teach the picker what they find clippable."""
    n = sig["db"].size
    i0, i1 = max(0, int(start - lo)), min(n, max(int(start - lo) + 1, int(end - lo)))
    out = {}
    for k in SIGNALS:
        if sig.get(k) is None:
            continue
        win = np.sort(sig[k][i0:i1])[::-1][:10]
        out[k] = round(float(win.mean()) if win.size else 0.0, 4)
    return out


def zoom_moments(sig: dict, lo: float, start: float, end: float, transcript: dict | None,
                 most: int = 3) -> list[float]:
    """Seconds (from the clip start) worth a quick punch-in zoom: sudden loud reactions and reaction words.
    At most 3 per clip and at least 5 seconds apart, so it adds energy without getting tiring."""
    n = sig["db"].size
    i0, i1 = max(0, int(start - lo)), min(n, int(end - lo))
    cands: list[tuple[float, float]] = []
    for i in range(i0, i1):
        if sig["spike"][i] > 0.45:
            cands.append((float(sig["spike"][i]) + 0.2, lo + i))
    if transcript:
        for s in transcript.get("segments", []):
            for w in s.get("words") or []:
                if start <= w["start"] < end and hype_hits(" " + w["word"].strip().lower() + " "):
                    cands.append((0.9, float(w["start"])))
    out: list[float] = []
    for _, t in sorted(cands, key=lambda c: -c[0]):
        rel = t - start
        if rel < 1.0 or rel > (end - start) - 2.5:
            continue
        if all(abs(rel - o) >= 5 for o in out):
            out.append(round(rel, 2))
        if len(out) >= most:
            break
    return sorted(out)


def best_quote(segs: list[dict], lo: float, sig: dict) -> str | None:
    """The line people will remember: most reaction words, then loudest. Taken verbatim from the transcript."""
    if not segs:
        return None

    def rank(s: dict) -> tuple:
        n = sig["db"].size
        i0 = min(max(0, int(s["start"] - lo)), n)   # a line can start just before the analysed range
        i1 = min(max(i0 + 1, int(s["end"] - lo)), n)
        loud = float(sig["db"][i0:i1].max()) if i0 < i1 else -100
        return (len(hype_hits(s["text"])), loud)

    text = max(segs, key=rank)["text"].strip()
    if len(text) > 80:
        text = text[:80].rsplit(" ", 1)[0] + "…"
    return text or None


def words_between(transcript: dict | None, start: float, end: float) -> list[dict]:
    if not transcript:
        return []
    return [{"start": round(w["start"] - start, 3), "end": round(w["end"] - start, 3), "word": w["word"]}
            for s in transcript.get("segments", []) for w in (s.get("words") or [])
            if w["start"] >= start - 0.05 and w["end"] <= end + 0.05]
