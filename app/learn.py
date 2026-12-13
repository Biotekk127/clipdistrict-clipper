"""Learns what *you* find clippable from your 👍 / 👎 ratings. Free, local, and easy to inspect.

Every clip stores what it was made of (how much streamer reaction, reaction words, talking, loud game
audio, on-screen action...). When you rate clips, signals that show up more in the clips you liked than
in the ones you didn't get more weight next time, and the opposite for the ones you didn't like.
Ratings are kept in data/feedback.json; delete that file to start over."""
from __future__ import annotations

import json
import math
import threading
import time

from app import store
from app.analyze import SIGNALS

MIN_RATINGS = 3        # start adjusting after this many ratings
STRENGTH = 2.5         # how strongly ratings move the weights
LIMITS = (0.4, 2.5)    # a signal can count at most 2.5x more or 0.4x as much as the default
_lock = threading.Lock()


def _file():
    return store.DATA_DIR / "feedback.json"


def _load() -> list[dict]:
    try:
        return json.loads(_file().read_text())
    except (OSError, ValueError):
        return []


def record(pid: str, n: int, vote: int, features: dict | None, focus: str) -> None:
    """vote: 1 = good clip, -1 = bad clip, 0 = remove my rating."""
    with _lock:
        rows = [r for r in _load() if not (r["project"] == pid and r["n"] == n)]
        if vote and features:
            rows.append({"project": pid, "n": n, "vote": vote, "features": features, "focus": focus,
                         "at": time.time()})
        rows = rows[-2000:]
        tmp = _file().with_suffix(".tmp")
        tmp.write_text(json.dumps(rows))
        tmp.replace(_file())


def tune() -> dict[str, float] | None:
    """Weight multipliers per signal, or None until there are enough ratings."""
    rows = _load()
    if len(rows) < MIN_RATINGS:
        return None
    up = [r["features"] for r in rows if r["vote"] > 0]
    down = [r["features"] for r in rows if r["vote"] < 0]
    everything = up + down
    out = {}
    for k in SIGNALS:
        def mean(group):
            vals = [f.get(k, 0.0) for f in group]
            return sum(vals) / len(vals) if vals else None
        mu, md, ma = mean(up), mean(down), mean(everything)
        if mu is None or ma is None:
            diff = (ma - md) if md is not None and ma is not None else 0.0
        elif md is None:
            diff = mu - ma * 0.8   # only likes: lean towards what they have in common
        else:
            diff = mu - md
        out[k] = round(min(LIMITS[1], max(LIMITS[0], math.exp(STRENGTH * diff))), 3)
    return out


def summary() -> dict:
    rows = _load()
    return {"ratings": len(rows), "likes": sum(r["vote"] > 0 for r in rows),
            "dislikes": sum(r["vote"] < 0 for r in rows), "active": len(rows) >= MIN_RATINGS, "tune": tune()}
