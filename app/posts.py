"""Ready-to-post captions for YouTube Shorts, TikTok and Instagram Reels. No AI service.

Built only from what is really in the clip: the words actually said (transcript), the kind of moment the
analysis detected, where the peak happens, and the source video's title and channel. Nothing is invented.
"""
from __future__ import annotations

import re

CATEGORIES = [  # (name, emoji, trigger phrases, hashtags)
    ("Police chase", "🚔", ["cops", "police", "chase", "officer", "pull over", "sirens", "pursuit", "get in the car"],
     ["policechase", "cops"]),
    ("Shootout", "🔫", ["shoot", "shots", "gun", "bullets", "shot him", "reload"], ["shootout"]),
    ("Betrayal", "🐍", ["betray", "snitch", "set me up", "set us up", "backstab", "traitor", "you lied", "lied to"],
     ["betrayal", "plottwist"]),
    ("Heated argument", "😤", ["shut up", "why would you", "what is wrong with you", "listen to me", "don't talk",
                               "how dare", "get out of my"], ["drama", "argument"]),
    ("Funny moment", "😂", ["haha", "lol", "lmao", "i'm dead", "im dead", "funny", "laughing", "bruh", "i can't"],
     ["funny", "funnymoments"]),
    ("Unexpected moment", "😳", ["no way", "what just happened", "oh my god", "what the", "are you kidding",
                                 "unbelievable", "did you see", "are you serious"], ["unexpected", "nowaythishappened"]),
]
FALLBACK = {  # by strongest analysis signal
    "spike": ("Crazy reaction", "😱", ["reaction"]),
    "heat": ("Most replayed moment", "🔥", ["viral"]),
    "scene": ("Action moment", "💥", ["action"]),
}
GAMING = {"gta": ["GTA5", "GTARP"], "fivem": ["FiveM"], "rp": ["roleplay"], "nopixel": ["NoPixel"],
          "minecraft": ["minecraft"], "fortnite": ["fortnite"], "warzone": ["warzone"], "valorant": ["valorant"]}
STOP = set("the a an and or of to in on at for with from by is are was were be this that it my your our you we "
           "i me he she they them his her their new full stream vod video live part episode ep day clip clips "
           "highlights highlight best funniest moments moment official".split())


def detect_category(text: str, reasons: list[str]) -> tuple[str, str, list[str]]:
    t = " " + text.lower() + " "
    best, hits = None, 0
    for name, emoji, triggers, tags in CATEGORIES:
        n = sum(t.count(p) for p in triggers)
        if n > hits:
            best, hits = (name, emoji, tags), n
    if best:
        return best
    joined = " ".join(reasons).lower()
    if "most replayed" in joined:
        return FALLBACK["heat"]
    if "loud reaction" in joined:
        return FALLBACK["spike"]
    if "action" in joined:
        return FALLBACK["scene"]
    return ("Highlight", "🎬", ["highlights"])


def _camel(s: str) -> str:
    return "".join(w[:1].upper() + w[1:] for w in re.findall(r"[A-Za-z0-9]+", s))[:30]


def hashtags(title: str, uploader: str | None, cat_tags: list[str], extra: list[str], limit: int) -> list[str]:
    game: list[str] = []
    low = title.lower()
    for key, vals in GAMING.items():
        if re.search(rf"\b{key}\b", low):
            game += vals
    words = [w.lower() for w in re.findall(r"[A-Za-z][A-Za-z0-9]{2,}", title) if w.lower() not in STOP]
    # Most useful first, so the platform tags always survive the limit.
    tags = game[:2] + ([_camel(uploader)] if uploader else []) + cat_tags[:1] + extra + game[2:] + cat_tags[1:] + words[:3]
    seen, out = set(), []
    for t in tags:
        k = t.lower()
        if t and k not in seen:
            seen.add(k)
            out.append("#" + t)
    return out[:limit]


def _short(text: str, n: int) -> str:
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) <= n:
        return text
    return text[: n - 1].rsplit(" ", 1)[0].rstrip(",.;:") + "…"


def _source_name(title: str) -> str | None:
    """The video's title, if it reads like a real title (not 'IMG_1234' or a file name)."""
    t = re.sub(r"\s+", " ", title or "").strip()
    if not t or re.fullmatch(r"(img|vid|mov|dsc|pxl|screen ?recording)[\s_\-]*[\d_\-\s]*", t, re.I):
        return None
    if not re.search(r"[A-Za-z]{3,}", t) or t.startswith("http"):
        return None
    return _short(t, 45)


def build(clip: dict, text: str, title: str, uploader: str | None, rank: int,
          source_url: str | None = None, platform: str = "youtube") -> dict:
    """clip needs: quote, reasons, start, end, peak. text = everything said in the clip.
    Series parts (clip["part"], clip["parts"]) get 'Part 2' in every title and a pointer to the next part;
    clips over 3 minutes (TikTok mode marathons) drop #shorts, because YouTube would post them as a normal video."""
    name, emoji, cat_tags = detect_category(text, clip.get("reasons") or [])
    quote = (clip.get("quote") or "").strip().strip('"“”')
    peak_late = clip.get("peak") is not None and clip["duration"] > 0 and \
        (clip["peak"] - clip["start"]) / clip["duration"] > 0.45
    source = _source_name(title)
    credit = f"🎥 {uploader}" if uploader else None

    yt: list[str] = []
    if quote:
        yt.append(f"“{_short(quote, 70)}” {emoji}")
    if peak_late:
        yt.append(f"{name}… wait for it {emoji}")
    if rank == 1 and source:
        yt.append(f"Best moment from {source} {emoji}")
    yt.append(f"{name} {emoji}" + (f" | {source}" if source else ""))
    yt = [_short(t, 90) + " #shorts" for t in dict.fromkeys(yt)]

    tt_tags = " ".join(hashtags(title, uploader, cat_tags, ["fyp", "viral"], 6))
    tt: list[str] = []
    if quote:
        tt.append(f"“{_short(quote, 80)}” {emoji}")
    if peak_late:
        tt.append(f"wait for it… {emoji}")
    tt.append(f"{name.lower()} {emoji}" + (f" ({uploader})" if uploader else ""))
    tt = [f"{t} {tt_tags}" for t in dict.fromkeys(tt)]

    ig_tags = " ".join(hashtags(title, uploader, cat_tags, ["reels", "explore", "clips"], 10))
    ig: list[str] = []
    lines = [f"{emoji} {name}"]
    if quote:
        lines.append(f"“{_short(quote, 120)}”")
    if peak_late:
        lines.append("Watch till the end 👀")
    if credit:
        lines.append(credit)
    lines.append("Follow for more clips 🎬")
    ig.append("\n\n".join(lines) + f"\n.\n{ig_tags}")
    short_lines = [f"{name} {emoji}"] + ([credit] if credit else []) + ["Which part got you? 👇"]
    ig.append("\n".join(short_lines) + f"\n.\n{ig_tags}")

    # YouTube description: what happens (only real words), credit + link to the exact moment, hashtags.
    link = None
    if source_url and re.match(r"https?://", source_url):
        t = int((clip.get("start") or 0) + (clip.get("offset") or 0))
        link = source_url + (("&" if "?" in source_url else "?") + f"t={t}s" if "youtu" in source_url else "")
    yt_tags = " ".join(hashtags(title, uploader, cat_tags, ["shorts"], 6))
    desc: list[str] = []
    for hook in ([f"“{_short(quote, 120)}” {emoji}"] if quote else []) + [f"{name} {emoji}"]:
        parts = [hook]
        if peak_late:
            parts.append("Watch till the end 👀")
        if uploader:
            parts.append(f"🎥 Clip from {uploader}" + (f"'s stream: {source}" if source else "'s stream"))
        elif source:
            parts.append(f"🎥 From: {source}")
        if link:
            parts.append(f"Full video: {link}")
        parts.append("Like & subscribe for more clips 🔔")
        desc.append("\n\n".join(parts) + f"\n\n{yt_tags}")

    out = {"category": name, "emoji": emoji, "youtube": yt, "description": list(dict.fromkeys(desc)),
           "tiktok": tt, "instagram": ig, "headlines": headlines(quote, name, emoji, uploader, peak_late),
           "platform": platform}
    return _series_and_length(out, clip, platform)


def part_name(k: int, n: int) -> str:
    return "Final Part" if k == n else f"Part {k}"


def next_part_line(k: int, n: int, platform: str) -> str | None:
    if k >= n:
        return None
    nxt = "the Final Part" if k + 1 == n else f"Part {k + 1}"
    return f"{nxt[0].upper()}{nxt[1:]} on my page 👉" if platform == "tiktok" else f"{nxt[0].upper()}{nxt[1:]} in the next Short 👉"


def _series_and_length(out: dict, clip: dict, platform: str) -> dict:
    k, n = clip.get("part"), clip.get("parts")
    long_video = (clip.get("duration") or 0) > 180
    if long_video:  # over 3 minutes: not a Short any more
        out["youtube"] = [t.replace(" #shorts", "") for t in out["youtube"]]
        out["description"] = [d.replace("#shorts ", "").replace(" #shorts", "") for d in out["description"]]
    if clip.get("kind") == "marathon":
        out["youtube"] = list(dict.fromkeys(out["youtube"] + [
            _short(f"{out['category']} (full clip) {out['emoji']}", 90) + ("" if long_video else " #shorts")]))
    if not (k and n):
        return out
    label = part_name(k, n)
    nxt = next_part_line(k, n, platform)
    tag = "finalpart" if k == n else f"part{k}"

    def titled(t: str) -> str:
        short = t.endswith(" #shorts")
        base = t[: -len(" #shorts")] if short else t
        return _short(f"{base} ({label})", 92) + (" #shorts" if short else "")

    out["youtube"] = [titled(t) for t in out["youtube"]]
    yt_next = next_part_line(k, n, "youtube")  # the description is always read on YouTube
    out["description"] = [f"{label} of {n}" + (f". {yt_next}" if yt_next else " 🏁") + "\n\n" + d
                          for d in out["description"]]
    out["tiktok"] = [f"{label} {'🏁' if k == n else '🎬'} {t}" + (f" {nxt}" if nxt else "") + f" #{tag} #series"
                     for t in out["tiktok"]]
    out["instagram"] = [f"{label} {'🏁' if k == n else '🎬'}\n" + t for t in out["instagram"]]
    return out


def headlines(quote: str, name: str, emoji: str, uploader: str | None, peak_late: bool) -> list[str]:
    """On-video headline ideas in the style trending on Shorts. Words in *stars* get highlighted.
    Built only from the real quote, the kind of moment and the channel name, so nothing is invented."""
    out = []
    if quote:
        q = _short(quote, 46).rstrip("…")
        words = q.split()
        for i, w in enumerate(words):  # highlight the first reaction word
            if re.sub(r"[^a-z]", "", w.lower()) in REACTION_WORDS:
                words[i] = f"*{w}*"
                break
        out.append(f"“{' '.join(words)}” {emoji}")
    if uploader:
        out.append(f"{uploader}'s *{name.lower()}* {emoji}")
    if peak_late:
        out.append(f"{name}… *wait for it* {emoji}")
    out.append(f"*{name}* {emoji}")
    return list(dict.fromkeys(out))


REACTION_WORDS = {"no", "way", "bro", "what", "wait", "run", "omg", "god", "insane", "crazy", "dead", "help",
                  "stop", "never", "cops", "police", "nah", "bruh", "why", "how", "stole", "shot", "caught"}


def build_top(title: str, labels: list[str], uploaders: list[str]) -> dict:
    """Post captions for a Top 5 / Top 10 compilation."""
    clean = re.sub(r"[*]", "", title).strip() or "Top moments"
    names = list(dict.fromkeys(u for u in uploaders if u))
    credit = ("🎥 " + ", ".join(names[:4])) if names else None
    tags_y = hashtags(" ".join([clean] + labels), names[0] if names else None, ["ranking", "top10"], ["shorts"], 5)
    tags_t = hashtags(" ".join([clean] + labels), names[0] if names else None, ["ranking"], ["fyp", "viral"], 6)
    tags_i = hashtags(" ".join([clean] + labels), names[0] if names else None, ["ranking"],
                      ["reels", "explore", "clips"], 10)
    n = len(labels)
    yt = [_short(clean, 85) + " #shorts", _short(f"Ranking {clean}", 85) + " #shorts",
          _short(f"{clean} (best one last 😭)", 90) + " #shorts"]
    tt = [f"{_short(clean, 80)} 🏆 {' '.join(tags_t)}", f"which one was #1 for you? 👇 {' '.join(tags_t)}"]
    lines = [f"🏆 {clean}"] + [f"{n - i}. {lab}" for i, lab in enumerate(reversed(labels)) if lab]
    lines += ([credit] if credit else []) + ["Which one was your #1? 👇"]
    ig = ["\n".join(lines) + f"\n.\n{' '.join(tags_i)}",
          f"🏆 {clean}\n" + (credit + "\n" if credit else "") + f"Follow for more 🎬\n.\n{' '.join(tags_i)}"]
    desc = [f"🏆 {clean}\n\n" + "\n".join(f"#{i + 1} {lab}" for i, lab in enumerate(labels) if lab)
            + (f"\n\n{credit}" if credit else "") + "\n\nWhich one was your #1? Comment below 👇\n\n"
            + " ".join(tags_y)]
    return {"category": "Ranking", "emoji": "🏆", "youtube": list(dict.fromkeys(yt)), "description": desc, "tiktok": tt,
            "instagram": ig, "headlines": [title]}
