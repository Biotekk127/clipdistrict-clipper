"""Upload kit: everything needed to post a video's clips by hand, fast.

One title, description and caption per video, written once from the video (editable), reused for every
clip. Series parts add 'Part 2' and a pointer to the next part. The kit is a zip with the clips named in posting
order, POST-THIS.html (Copy buttons, a posting schedule) and captions.txt.
"""
from __future__ import annotations

import html
import io
import re
import zipfile
from pathlib import Path

from app import posts

SPACING_H = {"series": 6, "marathon": 12, "moments": 8}  # suggested hours between posts


def _strip(t: str) -> str:
    t = t.replace(" #shorts", "")
    t = re.sub(r"\s*\((Part \d+|Final Part)\)", "", t)
    return t.strip()


def default_kit(p: dict) -> dict:
    """The video's one title/description/caption, taken from its best clip's post text, or the user's headline."""
    clips = p.get("clips") or []
    best = min(clips, key=lambda c: c["n"]) if clips else {}
    ps = best.get("posts") or {}
    headline = ((p.get("settings") or {}).get("headline_text") or "").replace("*", "").strip()
    title = headline or _strip((ps.get("youtube") or [p.get("title") or "Clip"])[0])
    desc = (ps.get("description") or [""])[0]
    desc = re.sub(r"^(Part \d+|Final Part) of \d+[^\n]*\n\n", "", desc)
    cap = (ps.get("tiktok") or [""])[0]
    cap = re.sub(r"^(Part \d+|Final Part) \S+ ", "", cap)
    cap = re.sub(r"\s*(The Final Part|Part \d+) on my page 👉", "", cap)
    cap = re.sub(r"\s*#(part\d+|finalpart|series)\b", "", cap).strip()
    return {"title": title[:100], "description": desc[:4500], "caption": cap[:2000]}


def kit_for(p: dict) -> dict:
    return {**default_kit(p), **(p.get("kit") or {})}


def clip_texts(p: dict, c: dict, kit: dict) -> dict:
    """Title, description and caption for one clip: the video's kit text, numbered for a series."""
    s = p.get("settings") or {}
    k, n = c.get("part"), c.get("parts")
    short = (c.get("final_duration") or c.get("duration") or 0) <= posts_shorts_max()
    title, desc, cap = kit["title"], kit["description"], kit["caption"]
    if k and n:
        label = posts.part_name(k, n)
        title = f"{title} ({label})"
        yt_next = posts.next_part_line(k, n, "youtube")
        desc = f"{label} of {n}" + (f". {yt_next}" if yt_next else " 🏁") + "\n\n" + desc
        tt_next = posts.next_part_line(k, n, "tiktok")
        tag = "finalpart" if k == n else f"part{k}"
        cap = f"{label} {'🏁' if k == n else '🎬'} {cap}" + (f" {tt_next}" if tt_next else "") + f" #{tag} #series"
    if short and s.get("platform", "youtube") == "youtube" and "#shorts" not in title:
        title = f"{title} #shorts"
    return {"title": title[:100], "description": desc, "caption": cap}


def posts_shorts_max() -> float:
    return 180.0


def _order(p: dict) -> list[dict]:
    clips = [c for c in p.get("clips") or [] if c.get("file")]
    if (p.get("settings") or {}).get("mode") == "series":
        return sorted(clips, key=lambda c: c.get("part") or c["n"])
    return sorted(clips, key=lambda c: c["n"])  # best first


def _safe(name: str) -> str:
    return re.sub(r"[^\w\- ]+", "", name).strip()[:40] or "video"


def entries(projects: list[dict], clips_dir) -> list[tuple]:
    """(zip name, path, texts, project, clip, hours after the first post) for every finished clip, in posting order."""
    out = []
    hours = 0
    many = len(projects) > 1
    for p in projects:
        kit = kit_for(p)
        mode = (p.get("settings") or {}).get("mode", "moments")
        for c in _order(p):
            f = Path(clips_dir(p["id"])) / c["file"]
            if not f.exists():
                continue
            what = posts.part_name(c["part"], c["parts"]) if c.get("part") else f"Clip {c['n']}"
            name = f"{len(out) + 1:02d} " + (f"{_safe(p['title'])} - " if many else "") + f"{what}.mp4"
            out.append((name, f, clip_texts(p, c, kit), p, c, hours))
            hours += SPACING_H.get(mode, 8)
    return out


def build_zip(projects: list[dict], clips_dir) -> bytes:
    """projects: one video, or a batch. clips_dir(pid) -> folder holding that video's clip files."""
    entries_ = entries(projects, clips_dir)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as z:
        for name, f, *_ in entries_:
            z.write(f, name)
        z.writestr("POST-THIS.html", _html(entries_))
        z.writestr("captions.txt", _txt(entries_))
    return buf.getvalue()


def when(h: int) -> str:
    if h == 0:
        return "Post first"
    d, r = divmod(h, 24)
    return " ".join(x for x in (f"{d} day{'s' if d > 1 else ''}" if d else "", f"{r} h" if r else "") if x) + " after the first"


def _txt(entries) -> str:
    out = []
    for name, _, t, *_rest, h in entries:
        out.append(f"=== {name}  ({when(h)}) ===\n\nYOUTUBE TITLE:\n{t['title']}\n\nYOUTUBE DESCRIPTION:\n"
                   f"{t['description']}\n\nTIKTOK / REELS CAPTION:\n{t['caption']}\n")
    return "\n\n".join(out)


def _html(entries) -> str:
    e = html.escape
    cards = []
    for i, (name, _, t, p, c, h) in enumerate(entries):
        fields = "".join(
            f'<div class="f"><div class="l">{label}<button onclick="cp({i},\'{key}\',this)">Copy</button></div>'
            f'<textarea id="{key}{i}" rows="{rows}">{e(t[key])}</textarea></div>'
            for label, key, rows in (("YouTube title", "title", 2), ("YouTube description", "description", 6),
                                     ("TikTok / Reels caption", "caption", 3)))
        cards.append(f'<section><video src="{e(name)}" controls preload="metadata"></video><div class="b">'
                     f'<h2>{e(name)}</h2><p class="w">🗓 {e(when(h))} · {int(c.get("final_duration") or c["duration"])} s'
                     f'</p>{fields}</div></section>')
    return f"""<!doctype html><html><head><meta charset="utf-8"><title>Upload kit</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
body{{background:#0b0b0d;color:#eee;font:15px/1.45 -apple-system,system-ui,Segoe UI,sans-serif;margin:0;padding:28px}}
h1{{margin:0 0 4px}} .sub{{color:#999;margin:0 0 24px}}
section{{display:flex;gap:20px;background:#151518;border:1px solid #26262b;border-radius:14px;padding:16px;margin-bottom:16px}}
video{{width:200px;aspect-ratio:9/16;background:#000;border-radius:10px;flex:0 0 auto}}
.b{{flex:1;min-width:0}} h2{{font-size:16px;margin:0}} .w{{color:#e6b34a;margin:4px 0 10px}}
.f{{margin-bottom:10px}} .l{{display:flex;justify-content:space-between;color:#aaa;font-size:13px;margin-bottom:4px}}
textarea{{width:100%;box-sizing:border-box;background:#0e0e10;color:#eee;border:1px solid #2c2c31;border-radius:8px;padding:8px;font:inherit}}
button{{background:#c2343b;color:#fff;border:0;border-radius:7px;padding:4px 12px;font-weight:600;cursor:pointer}}
</style></head><body>
<h1>Upload kit · {len(entries)} clip{'s' if len(entries) != 1 else ''}</h1>
<p class="sub">Post them in this order. Files are in this folder, numbered. Tip: YouTube Studio takes up to 15 videos
in one drag and drop; then paste each title and description. Edit any text here before copying.</p>
{''.join(cards)}
<script>
function cp(i,k,b){{const t=document.getElementById(k+i);t.select();
 (navigator.clipboard?navigator.clipboard.writeText(t.value):Promise.reject()).catch(()=>document.execCommand('copy'));
 b.textContent='Copied!';setTimeout(()=>b.textContent='Copy',1200);}}
</script></body></html>"""
