"""Captions without speech recognition: YouTube's own captions (fetched automatically) or a transcript the
user pastes (YouTube's "Show transcript" text, .srt or .vtt). Everything becomes the same transcript format
the rest of the app uses: {"segments": [{start, end, text, words: [{start, end, word}]}]}, in seconds of the
original video."""
from __future__ import annotations

import json
import re

BRACKETS = re.compile(r"^\[.*\]$|^\(.*\)$")   # [Music], [Laughter], (applause)


def _spread(text: str, start: float, end: float) -> list[dict]:
    """Word times inside a line, by word length (longer words take longer to say)."""
    words = [w for w in text.split() if not BRACKETS.match(w)]
    if not words or end <= start:
        return []
    weights = [len(w) + 2 for w in words]
    total = sum(weights)
    out, t = [], start
    for w, k in zip(words, weights):
        d = (end - start) * k / total
        out.append({"start": round(t, 3), "end": round(t + d, 3), "word": w})
        t += d
    return out


def _clean(text: str) -> str:
    text = re.sub(r"<[^>]+>", "", text)                # <c>, <i>, <00:00:01.000> tags
    text = re.sub(r"\[[^\]]*\]", " ", text)            # [Music]
    return re.sub(r"\s+", " ", text).strip()


def from_json3(data: dict) -> dict:
    """YouTube's json3 caption format. Automatic captions carry a time for every word."""
    events = [e for e in data.get("events", []) if e.get("segs") and "tStartMs" in e
              and _clean("".join(x.get("utf8", "") for x in e["segs"]))]
    segs = []
    for i, e in enumerate(events):
        start = e["tStartMs"] / 1000
        end = start + e.get("dDurationMs", 0) / 1000
        nxt = events[i + 1]["tStartMs"] / 1000 if i + 1 < len(events) else end
        end = max(start + 0.2, min(end, nxt) if nxt > start else end)
        pieces = [(s.get("tOffsetMs", 0) / 1000, s.get("utf8", "")) for s in e["segs"]]
        text = _clean("".join(p for _, p in pieces))
        if not text:
            continue
        words = []
        if len(pieces) > 1:  # word-timed (automatic captions)
            for k, (off, p) in enumerate(pieces):
                w = _clean(p)
                if not w or BRACKETS.match(w):
                    continue
                a = start + off
                b = start + pieces[k + 1][0] if k + 1 < len(pieces) else end
                words.append({"start": round(a, 3), "end": round(max(a + 0.08, min(b, end, a + 1.5)), 3), "word": w})
        else:
            words = _spread(text, start, end)
        if words:
            segs.append({"start": round(start, 3), "end": round(end, 3), "text": text, "words": words})
    return {"segments": segs, "language": None, "source": "youtube"}


TS = r"(?:(\d{1,2}):)?(\d{1,2}):(\d{2})(?:[.,](\d{1,3}))?"
CUE = re.compile(rf"^\s*{TS}\s*-->\s*{TS}")
STAMP_ONLY = re.compile(rf"^\s*\[?{TS}\]?\s*$")
STAMP_TEXT = re.compile(rf"^\s*\[?{TS}\]?\s+(.+)$")
SPOKEN_TIME = re.compile(r"^\s*\d+\s+(hours?|minutes?|seconds?)(,\s*\d+\s+(hours?|minutes?|seconds?))*\s*$", re.I)


def _secs(h, m, s, ms) -> float:
    return int(h or 0) * 3600 + int(m) * 60 + int(s) + (int(ms.ljust(3, "0")) / 1000 if ms else 0)


def from_pasted(text: str) -> dict:
    """A transcript the user pasted. Needs timestamps so each line can be placed in the video:
    YouTube's "Show transcript" panel (0:05 / line), '[0:05] line', '0:05 line', or .srt/.vtt subtitles."""
    lines = text.replace("\r", "").split("\n")
    rows: list[tuple[float, float | None, str]] = []
    if any(CUE.match(l) for l in lines):  # SRT / VTT
        cur = None
        for l in lines + [""]:
            m = CUE.match(l)
            if m:
                g = m.groups()
                cur = [_secs(*g[:4]), _secs(*g[4:]), []]
            elif not l.strip():
                if cur and cur[2]:
                    rows.append((cur[0], cur[1], " ".join(cur[2])))
                cur = None
            elif cur is not None and not l.strip().isdigit():
                cur[2].append(l.strip())
    else:  # timestamp lines
        start, buf = None, []
        for l in lines:
            if SPOKEN_TIME.match(l):
                continue  # YouTube adds "2 minutes, 5 seconds" lines for screen readers
            m1, m2 = STAMP_ONLY.match(l), STAMP_TEXT.match(l)
            if m1 or m2:
                if start is not None and buf:
                    rows.append((start, None, " ".join(buf)))
                g = (m1 or m2).groups()
                start, buf = _secs(*g[:4]), ([g[4].strip()] if m2 else [])
            elif l.strip() and start is not None:
                buf.append(l.strip())
        if start is not None and buf:
            rows.append((start, None, " ".join(buf)))
    rows = [(a, b, _clean(t)) for a, b, t in rows if _clean(t)]
    if len(rows) < 2:
        raise ValueError("Couldn't find timestamps in that transcript. On YouTube, open the video's description, "
                         "click \"Show transcript\", then select and copy the whole transcript (with the times "
                         "like 0:05), and paste it here. .srt and .vtt subtitle text works too.")
    rows.sort(key=lambda r: r[0])
    segs = []
    for i, (a, b, t) in enumerate(rows):
        guess = a + min(8.0, 0.45 * len(t.split()) + 1.0)
        nxt = rows[i + 1][0] if i + 1 < len(rows) else guess
        end = b if b and b > a else min(guess, nxt) if nxt > a else guess
        words = _spread(t, a, end)
        if words:
            segs.append({"start": round(a, 3), "end": round(end, 3), "text": t, "words": words})
    return {"segments": segs, "language": None, "source": "pasted"}


def to_file_time(tr: dict, offset: float, lo: float, hi: float) -> dict | None:
    """Original-video times -> times in the downloaded file (which starts `offset` seconds in), keeping only
    what falls inside the part being analysed."""
    out = []
    for s in tr.get("segments", []):
        a, b = s["start"] - offset, s["end"] - offset
        if b <= lo or a >= hi:
            continue
        words = [{**w, "start": round(w["start"] - offset, 3), "end": round(w["end"] - offset, 3)}
                 for w in s["words"] if lo <= w["start"] - offset < hi]
        if words:
            out.append({**s, "start": round(a, 3), "end": round(b, 3), "words": words})
    return {**tr, "segments": out} if out else None


def pick_track(info: dict) -> tuple[str, str] | None:
    """(json3 url, 'manual'|'auto') for the best caption track: creator's English captions, then YouTube's
    automatic captions in the video's own language, then automatic English."""
    def json3(fmts):
        return next((f["url"] for f in fmts or [] if f.get("ext") == "json3" and f.get("url")), None)
    subs, auto = info.get("subtitles") or {}, info.get("automatic_captions") or {}
    for k in sorted(subs, key=lambda k: (not k.startswith("en"), k)):
        if k != "live_chat" and (u := json3(subs[k])) and k.startswith("en"):
            return u, "manual"
    for k in [k for k in auto if k.endswith("-orig")] + ["en"]:
        if k in auto and (u := json3(auto[k])):
            return u, "auto"
    for k in subs:
        if k != "live_chat" and (u := json3(subs[k])):
            return u, "manual"
    return None


def fetch_youtube(url: str) -> dict | None:
    """YouTube's captions for a video, or None if it has none (or they can't be fetched)."""
    import yt_dlp
    opts = {"quiet": True, "no_warnings": True, "skip_download": True, "noplaylist": True}
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=False)
        track = pick_track(info)
        if not track:
            return None
        data = json.loads(ydl.urlopen(track[0]).read().decode("utf-8", "replace"))
    tr = from_json3(data)
    tr["source"] = "youtube-auto" if track[1] == "auto" else "youtube"
    return tr if tr["segments"] else None
