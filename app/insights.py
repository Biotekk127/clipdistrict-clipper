"""Turns YouTube numbers into something to act on. Plain statistics, all on this computer.

Raw views can't be compared: an older video has had longer to collect them, and a big channel's bad day beats a small
channel's best. So every video is compared with its *peers*: up to 20 videos of the same kind (Short or long) posted
closest to it, which makes them about the same age and from the same stage of the channel.

  times   engaged views ÷ the peers' median. 2.0 means twice your usual. Engaged views leave out plays that were
          scrolled past at once. YouTube started counting those as views (Shorts in 2025, everything else on August 27,
          2026), so plain views from before and after can't be compared. Plain views are the fallback.
  result  -1..1, what the clip picker learns from: 60% views, 40% how much of the video people watched. Views
          depend a lot on luck and timing; how much people watch says more about the clip itself.

A video counts once it's 3 days old, because YouTube's analytics run 2-3 days behind.
"""
from __future__ import annotations

import math
import re
import time
from datetime import datetime, timezone
from statistics import median
from zoneinfo import ZoneInfo

from app import youtube

SHORT_MAX = 180       # seconds. Only used until YouTube has reported what type a video is.
SETTLE_S = 3 * 86400
PEERS, MIN_PEERS = 20, 5
MIN_GROUP = 4         # fewer videos than this in a group say nothing


def _kind(v: dict) -> str:
    if v.get("type") in ("SHORTS", "VIDEO_ON_DEMAND", "LIVE_STREAM"):
        return "short" if v["type"] == "SHORTS" else "long"
    return "short" if 0 < v["duration"] <= SHORT_MAX else "long"


def score(videos: list[dict], now: float | None = None) -> list[dict]:
    """Adds kind, times, watched_diff and result. They stay None while there's nothing fair to compare with."""
    now = now or time.time()
    out = [{**v, "kind": _kind(v), "settled": v["privacy"] == "public" and now - v["published"] >= SETTLE_S,
            "times": None, "watched_diff": None, "result": None} for v in videos]
    for kind in ("short", "long"):
        group = [v for v in out if v["kind"] == kind and v["settled"]]
        count = "engaged" if group and all(v.get("engaged") is not None for v in group) else "views"
        for v in group:
            peers = sorted((p for p in group if p is not v), key=lambda p: abs(p["published"] - v["published"]))[:PEERS]
            if len(peers) < MIN_PEERS:
                continue
            v["times"] = round((v[count] + 1) / (median(p[count] for p in peers) + 1), 2)
            views = max(-1.0, min(1.0, math.log2(v["times"]) / 2 if v["times"] > 0 else -1.0))
            pct = [p["watched_pct"] for p in peers if p.get("watched_pct") is not None]
            if v.get("watched_pct") is not None and len(pct) >= MIN_PEERS:
                v["watched_diff"] = round(v["watched_pct"] - median(pct), 1)
                v["result"] = round(0.6 * views + 0.4 * max(-1.0, min(1.0, v["watched_diff"] / 25)), 3)
            else:
                v["result"] = round(views, 3)
    return out


# ---- what your best videos have in common ----

EMOJI = re.compile("[\U0001F300-\U0001FAFF\u2600-\u27BF]")
CAPTIONS = {"highlight": "Yellow word", "green": "Green word", "pop": "TikTok pop", "streamer": "Streamer",
            "yellow": "Cartoon", "clean": "Clean", "box": "Dark box", "none": "No captions"}
MODES = {"moments": "Best moments", "marathon": "Long clips", "series": "Part series"}
HEADLINES = {"pop": "Big colourful title", "bar": "White bar", "none": "No headline"}
LENGTHS = ((20, "Under 20 s"), (35, "20–35 s"), (60, "35–60 s"), (181, "1–3 min"))
LONG_LENGTHS = ((180, "Under 3 min"), (480, "3–8 min"), (1200, "8–20 min"), (1e9, "Over 20 min"))


def _length(v: dict) -> str:
    return next(n for top, n in (LENGTHS if v["kind"] == "short" else LONG_LENGTHS) if v["duration"] < top)


def _time_of_day(h: int) -> str:
    return "Night, 22–5" if h >= 22 or h < 5 else "Morning, 5–12" if h < 12 else "Afternoon, 12–17" if h < 17 else "Evening, 17–22"


def _title(v: dict) -> str:
    return re.sub(r"\s*#\w+", "", v["title"]).strip()


def factors(tz) -> list[tuple]:
    """(id, label, what to say about a video or None to leave it out)."""
    def local(v):
        return datetime.fromtimestamp(v["published"], tz)

    def clip(field, names=None):
        def read(v):
            x = (v.get("clip") or {}).get(field)
            return (names.get(x) if names else x) if x else None
        return read
    return [
        ("length", "Length", _length),
        ("time", "Time you post", lambda v: _time_of_day(local(v).hour)),
        ("day", "Day you post", lambda v: "Weekend" if local(v).weekday() >= 5 else "Weekday"),
        ("title_len", "Title length", lambda v: "Under 40 letters" if len(_title(v)) < 40 else "40 letters or more"),
        ("title_emoji", "Emoji in the title", lambda v: "With emoji" if EMOJI.search(v["title"]) else "No emoji"),
        ("title_question", "Question in the title", lambda v: "A question" if "?" in v["title"] else "Not a question"),
        ("captions", "Caption style", clip("caption_style", CAPTIONS)),
        ("headline", "Headline on the video", clip("headline_style", HEADLINES)),
        ("mode", "Clip type", clip("mode", MODES)),
        ("category", "Kind of moment", clip("category")),
    ]


def _beats(a: list[float], b: list[float]) -> float:
    """How often a random video from a did better than a random one from b (0.5 = no difference)."""
    return sum((x > y) + 0.5 * (x == y) for x in a for y in b) / (len(a) * len(b))


def patterns(videos: list[dict], tz=timezone.utc) -> list[dict]:
    """Groups that clearly did better than the rest. Shorts and long videos are never mixed: the kind you post most."""
    done = [v for v in videos if v["result"] is not None]
    shorts = [v for v in done if v["kind"] == "short"]
    pool = shorts if len(shorts) * 2 >= len(done) else [v for v in done if v["kind"] == "long"]
    out = []
    for fid, label, read in factors(tz):
        groups: dict[str, list[dict]] = {}
        for v in pool:
            if (g := read(v)) is not None:
                groups.setdefault(g, []).append(v)
        groups = {g: vs for g, vs in groups.items() if len(vs) >= MIN_GROUP}
        if len(groups) < 2:
            continue
        rows = sorted(({"name": g, "n": len(vs), "times": round(median(v["times"] for v in vs), 2),
                        "result": median(v["result"] for v in vs)} for g, vs in groups.items()),
                      key=lambda r: -r["result"])
        best = groups[rows[0]["name"]]
        rest = [v for g, vs in groups.items() if g != rows[0]["name"] for v in vs]
        wins = _beats([v["result"] for v in best], [v["result"] for v in rest])
        gain = (median(v["times"] for v in best) + 0.01) / (median(v["times"] for v in rest) + 0.01)
        if wins < 0.62 or gain < 1.2:
            continue  # could easily be chance, or too small to act on
        out.append({"id": fid, "label": label, "groups": rows, "wins": round(wins, 2),
                    "clear": wins >= 0.7 and len(best) >= 8 and len(rest) >= 8})
    return sorted(out, key=lambda p: (not p["clear"], -p["wins"]))


def suggested_settings(found: list[dict]) -> dict:
    """The part of the patterns that maps onto the New clips form."""
    top = {p["id"]: p["groups"][0]["name"] for p in found}
    out: dict = {}
    if rng := {"Under 20 s": (8, 20), "20–35 s": (20, 35), "35–60 s": (35, 60), "1–3 min": (60, 180)}.get(top.get("length")):
        out["min_len"], out["max_len"] = rng
    for fid, key, names in (("captions", "caption_style", CAPTIONS), ("headline", "headline", HEADLINES)):
        if fid in top:
            v = next(k for k, n in names.items() if n == top[fid])
            if v == "none" and key == "caption_style":
                out["captions"] = False
            else:
                out[key] = v
    return out


def picker_check(videos: list[dict]) -> dict | None:
    """Does the app's own clip score predict what happens on YouTube? Honest either way."""
    pairs = [(v["clip"]["score"], v["result"]) for v in videos
             if v.get("clip") and v["result"] is not None and v["clip"].get("score") is not None]
    if len(pairs) < 8:
        return {"n": len(pairs), "need": 8, "wins": None}
    mid = median(s for s, _ in pairs)
    hi, lo = [r for s, r in pairs if s >= mid], [r for s, r in pairs if s < mid]
    return {"n": len(pairs), "need": 8, "wins": round(_beats(hi, lo), 2) if hi and lo else None}


# ---- for the rest of the app ----

def _zone(name: str | None):
    try:
        return ZoneInfo(name) if name else timezone.utc
    except (KeyError, ValueError, OSError):
        return timezone.utc


def videos() -> list[dict]:
    """Every tracked video with its score and, when known, its clip."""
    d = youtube.data()
    if not d:
        return []
    rows, links = youtube.clips(), youtube.links()
    out = score(d["videos"])
    for v in out:
        ln = links.get(v["id"])
        v["clip"] = rows.get(ln["key"]) if ln and ln.get("key") else None
        v["how"] = ln["how"] if ln else None
    return out


def outcomes() -> list[dict]:
    """For the clip picker: what each posted clip was made of, and how it did."""
    return [{"features": v["clip"]["features"], "result": v["result"]} for v in videos()
            if v["result"] is not None and v["clip"] and v["clip"].get("features")]


def report(tz: str | None = None) -> dict:
    from app import learn
    vs = videos()
    taken = {v["clip"]["key"] for v in vs if v["clip"]}
    free = [r for k, r in youtube.clips().items() if k not in taken]
    found = patterns(vs, _zone(tz))
    projects = {k.split(":")[0] for k in taken}
    alive = {p for p in projects if (youtube.store.project_dir(p) / "project.json").exists()}

    def public(v: dict) -> dict:
        c = v["clip"]
        maybe = [] if v["how"] else youtube.suggestions(v, free)
        return {**v, "clip": c and {k: c.get(k) for k in ("key", "project", "n", "video", "quote", "score", "category")}
                | {"exists": c["project"] in alive},
                "maybe": [{"key": r["key"], "video": r["video"], "n": r["n"], "quote": r["quote"],
                           "duration": r["duration"]} for _, r in maybe]}
    return {"days": (youtube.data() or {}).get("days", []), "videos": [public(v) for v in vs], "patterns": found,
            "suggested": suggested_settings(found), "picker": picker_check(vs), "learning": learn.summary(),
            "min_videos": MIN_PEERS + 1}
