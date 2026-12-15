"""Render a clip: cut, reframe (vertical 9:16 or original), punch-in zooms, jump cuts, burned-in captions,
and the headline / ranking graphics used by trending Shorts. Every FFmpeg command is an argument list
built from validated numbers and file names the app created itself; nothing user-typed reaches the shell."""
from __future__ import annotations

import re
from pathlib import Path

from app import overlays
from app.media import FFMPEG, run

V_W, V_H = 1080, 1920
FONTS_DIR = overlays.FONTS.resolve()


def _ass_time(t: float) -> str:
    t = max(0.0, t)
    h, rem = divmod(t, 3600)
    m, s = divmod(rem, 60)
    return f"{int(h)}:{int(m):02d}:{s:05.2f}"


def _clean(word: str) -> str:
    return re.sub(r"[{}\\]", "", word).strip()


def chunk_words(words: list[dict], max_words: int = 3, max_chars: int = 16) -> list[list[dict]]:
    chunks: list[list[dict]] = []
    cur: list[dict] = []
    for w in words:
        text = _clean(w["word"])
        if not text:
            continue
        w = {**w, "word": text}
        gap = w["start"] - cur[-1]["end"] if cur else 0
        too_long = len(" ".join(x["word"] for x in cur + [w])) > max_chars
        if cur and (len(cur) >= max_words or gap > 0.5 or too_long or re.search(r"[.!?,]$", cur[-1]["word"])):
            chunks.append(cur)
            cur = []
        cur.append(w)
    if cur:
        chunks.append(cur)
    return chunks


# Caption looks. Colours are ASS (&HBBGGRR).
YEL, GRN, WHT = "&H1AE1FF&", "&H4CE03E&", "&HFFFFFF&"
STYLES = {
    #            font               size words chars upper  mode       text  accent outline box
    "highlight": ("Montserrat Black", 80, 3, 16, True, "karaoke", WHT, YEL, 7, False),  # current word yellow
    "green":     ("Montserrat Black", 86, 3, 16, True, "karaoke", WHT, GRN, 8, False),  # current word green, bigger
    "pop":       ("Montserrat Black", 112, 1, 14, True, "pop", WHT, YEL, 8, False),     # one word at a time
    "streamer":  ("Anton", 140, 2, 14, True, "chunk", WHT, YEL, 9, False),              # big condensed, like "RIGHT?"
    "yellow":    ("Luckiest Guy", 100, 3, 18, False, "chunk", YEL, YEL, 7, False),     # yellow cartoon text
    "clean":     ("Inter", 62, 6, 30, False, "plain", WHT, WHT, 4, False),             # simple subtitles
    "box":       ("Inter", 70, 4, 22, False, "plain", WHT, WHT, 14, True),             # white text on dark box
}
HYPE_WORDS = {"no", "way", "bro", "what", "wait", "go", "run", "omg", "god", "insane", "crazy", "dead", "yo",
              "help", "stop", "never", "cops", "police", "why", "how", "nah", "bruh", "haha", "lol"}


def _is_hype(word: str) -> bool:
    return re.sub(r"[^a-z]", "", word.lower()) in HYPE_WORDS


def build_ass(words: list[dict], width: int, height: int, duration: float, vertical: bool,
              style: str = "highlight", margin_v: int | None = None) -> str:
    fontname, v_size, max_words, max_chars, upper, mode, colour, accent, v_outline, box = \
        STYLES.get(style, STYLES["highlight"])
    size = v_size if vertical else max(26, int(height * v_size / 1300))
    if margin_v is None:
        margin_v = 560 if vertical else int(height * 0.08)
    outline = v_outline if vertical else max(2, int(v_outline * height / 1920))
    back = "&H99000000" if box else "&H64000000"
    header = (
        "[Script Info]\nScriptType: v4.00+\n"
        f"PlayResX: {width}\nPlayResY: {height}\nWrapStyle: 2\nScaledBorderAndShadow: yes\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, "
        "Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, "
        "MarginL, MarginR, MarginV, Encoding\n"
        f"Style: Cap,{fontname},{size},{colour.rstrip('&').replace('&H', '&H00')},&H00FFFFFF,"
        f"{'&H99000000' if box else '&H00000000'},{back},"
        f"-1,0,0,0,100,100,1,0,{3 if box else 1},{outline},{0 if box else 3},2,60,60,{margin_v},1\n\n"
        "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )
    case = (lambda s: s.upper()) if upper else (lambda s: s)
    lines = []
    chunks = chunk_words(words, max_words, max_chars)
    for ci, chunk in enumerate(chunks):
        next_start = chunks[ci + 1][0]["start"] if ci + 1 < len(chunks) else duration
        chunk_end = min(duration, max(chunk[-1]["end"], min(next_start, chunk[-1]["end"] + 0.35)))
        if chunk_end <= chunk[0]["start"]:
            continue
        if mode in ("plain", "chunk"):
            anim = "{\\fscx85\\fscy85\\t(0,80,\\fscx100\\fscy100)}" if mode == "chunk" else ""
            text = anim + " ".join(case(x["word"]) for x in chunk)
            lines.append(f"Dialogue: 0,{_ass_time(chunk[0]['start'])},{_ass_time(chunk_end)},Cap,,0,0,0,,{text}")
            continue
        for wi, w in enumerate(chunk):
            start = w["start"]
            end = chunk[wi + 1]["start"] if wi + 1 < len(chunk) else chunk_end
            if end <= start:
                continue
            if mode == "pop":
                colour_tag = "{\\c" + accent + "}" if _is_hype(w["word"]) else ""
                text = ("{\\fscx60\\fscy60\\t(0,90,\\fscx112\\fscy112)\\t(90,170,\\fscx100\\fscy100)}"
                        + colour_tag + case(w["word"]))
            else:  # karaoke: the word being said lights up
                grow = "\\fscx110\\fscy110" if style == "green" else ""
                text = " ".join(("{\\c" + accent + grow + "}" + case(x["word"]) + "{\\c" + colour
                                 + ("\\fscx100\\fscy100" if grow else "") + "}") if j == wi else case(x["word"])
                                for j, x in enumerate(chunk))
            lines.append(f"Dialogue: 0,{_ass_time(start)},{_ass_time(end)},Cap,,0,0,0,,{text}")
    return header + "\n".join(lines) + "\n"


# ---- emoji in captions ------------------------------------------------------------------------------------

def split_emoji(words: list[dict], duration: float, most: int = 12) -> tuple[list[dict], list[tuple[str, float, float]]]:
    """Takes emoji out of the caption words (the subtitle renderer can only draw them as black-and-white
    outlines, or not at all) and returns them as timed events, shown in colour just above the captions."""
    clean, events = [], []
    for w in words:
        found = "".join(m.group(0) for m in overlays.EMOJI_RE.finditer(w["word"]))
        rest = overlays.EMOJI_RE.sub("", w["word"]).replace("\ufe0f", "").strip()
        if rest:
            clean.append({**w, "word": rest})
        if found and len(events) < most:
            events.append((found, max(0.0, w["start"]), 0.0))
    out = []
    for i, (e, a, _) in enumerate(events):
        nxt = events[i + 1][1] if i + 1 < len(events) else duration
        b = min(duration, a + 1.6, nxt) if nxt > a + 0.2 else min(duration, a + 1.6)
        if b > a:
            out.append((e, round(a, 2), round(b, 2)))
    return clean, out


# ---- jump cuts -------------------------------------------------------------------------------------------

GENTLE = (2.0, 0.6)  # (pause longer than, shrinks to) for marathon and series clips


def pause_cuts(words: list[dict], duration: float, max_pause: float = 1.0, keep_pause: float = 0.3,
               most: int = 12) -> list[tuple[float, float]] | None:
    """Parts of the clip to keep when long pauses are trimmed. Pauses longer than max_pause shrink to
    keep_pause. Needs the transcript (word times, relative to the clip start). None = nothing to trim."""
    if len(words) < 2:
        return None
    gaps = []
    prev = 0.0
    for w in words + [{"start": duration, "end": duration}]:
        if w["start"] - prev > max_pause:
            gaps.append((prev + keep_pause / 2, w["start"] - keep_pause / 2))
        prev = max(prev, w["end"])
    gaps = sorted(sorted(gaps, key=lambda g: g[0] - g[1])[:most])
    if not gaps:
        return None
    keep, pos = [], 0.0
    for a, b in gaps:
        if a - pos > 0.05:
            keep.append((round(pos, 3), round(a, 3)))
        pos = b
    if duration - pos > 0.05:
        keep.append((round(pos, 3), round(duration, 3)))
    return keep or None


def remap(t: float, keep: list[tuple[float, float]] | None) -> float:
    """A time in the clip -> the same moment after the pauses are cut out."""
    if not keep:
        return t
    out = 0.0
    for a, b in keep:
        if t < a:
            return out
        if t <= b:
            return out + t - a
        out += b - a
    return out


def remap_words(words: list[dict], keep) -> list[dict]:
    if not keep:
        return words
    return [{**w, "start": round(remap(w["start"], keep), 3), "end": round(remap(w["end"], keep), 3)}
            for w in words]


# ---- zoom ------------------------------------------------------------------------------------------------

ZOOM = 0.18   # how far a punch-in zooms (18%)


def zoom_expr(times: list[float], fps: int) -> str:
    """Zoom factor per frame: snap in over 0.15 s, hold ~1.8 s, ease back over 0.3 s."""
    t = f"(in/{fps})"
    parts = [f"clip(({t}-{x:.3f})/0.15,0,1)*clip(({x + 2.25:.3f}-{t})/0.3,0,1)" for x in times]
    return f"1+{ZOOM}*(" + "+".join(parts) + ")"


def _zoompan(times: list[float], fps: int, w: int, h: int) -> str:
    z = zoom_expr(times, fps)
    return (f"zoompan=z='{z}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d=1:s={w}x{h}:fps={fps}")


# ---- the render ------------------------------------------------------------------------------------------

def render(src: Path, start: float, end: float, out: Path, fmt: str, layout: str,
           words: list[dict], src_w: int, src_h: int, has_audio: bool, caption_style: str = "highlight", *,
           src_fps: float = 30.0, zooms: list[float] | None = None, cut_pauses: bool | str = False,
           headline: str | None = None, headline_style: str = "none", subtitle: str | None = None,
           rank_list: dict | None = None, badge: int | None = None, uniform: bool = False,
           part_label: str | None = None, end_card: str | None = None, label_tail: float | None = None) -> float:
    """Make one clip. Returns its final length in seconds (shorter than end-start when pauses are cut).
    uniform=True gives every output identical settings (30 fps, stereo 48 kHz) so parts of a Top 10 can be
    joined without re-encoding."""
    duration = end - start
    work = out.parent
    stem = out.stem
    vertical = fmt == "vertical"
    if cut_pauses == "gentle":  # long clips: only real dead air goes (pauses over 2 s shrink to 0.6 s)
        keep = pause_cuts(words, duration, GENTLE[0], GENTLE[1], most=max(12, int(duration // 4)))
    else:
        keep = pause_cuts(words, duration) if cut_pauses else None
    words = remap_words(words, keep)
    zooms = sorted({round(remap(z, keep), 2) for z in (zooms or [])})
    final = remap(duration, keep) if keep else duration
    fps = 30 if uniform or src_fps <= 0 else (60 if src_fps > 45 else 30)
    need_fps = uniform or bool(zooms)

    inputs = ["-ss", f"{start:.3f}", "-t", f"{duration:.3f}", "-i", str(src)]
    chains: list[str] = []
    audio_in = "0:a:0" if has_audio else None
    v = "[0:v]"
    if keep:
        n = len(keep)
        parts = []
        for i, (a, b) in enumerate(keep):
            parts.append(f"[0:v]trim=start={a}:end={b},setpts=PTS-STARTPTS[kv{i}]")
            if has_audio:
                parts.append(f"[0:a:0]atrim=start={a}:end={b},asetpts=PTS-STARTPTS[ka{i}]")
        order = "".join(f"[kv{i}]" + (f"[ka{i}]" if has_audio else "") for i in range(n))
        parts.append(f"{order}concat=n={n}:v=1:a={1 if has_audio else 0}[kv]" + ("[ka]" if has_audio else ""))
        chains += parts
        v = "[kv]"
        audio_in = "[ka]" if has_audio else None
    if need_fps:
        chains.append(f"{v}fps={fps},setsar=1[vf]")
        v = "[vf]"

    fg_h = V_H
    fg_top = 0
    if vertical:
        w, h = V_W, V_H
        if layout == "fill":
            chains.append(f"{v}scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},setsar=1[v1]")
            if zooms:
                chains.append(f"[v1]{_zoompan(zooms, fps, w, h)}[v0]")
            else:
                chains.append("[v1]null[v0]")
        else:  # fit: whole frame in the middle over a blurred, darkened copy
            fg_h = min(V_H, max(2, int(round(V_W * src_h / max(src_w, 1) / 2)) * 2))
            fg_top = (V_H - fg_h) // 2
            fg = f"[fgs]scale={w}:{fg_h},setsar=1"
            if zooms:
                fg += f",{_zoompan(zooms, fps, w, fg_h)}"
            chains.append(
                f"{v}split=2[bgsrc][fgs];"
                f"[bgsrc]scale=270:480:force_original_aspect_ratio=increase,crop=270:480,gblur=sigma=12,"
                f"eq=brightness=-0.12,scale={w}:{h},setsar=1[bg];"
                f"{fg}[fg];[bg][fg]overlay=(W-w)/2:(H-h)/2[v0]")
    else:
        scale = min(1.0, 1920 / max(src_w, 1), 1080 / max(src_h, 1))
        w = max(2, int(src_w * scale) // 2 * 2)
        h = max(2, int(src_h * scale) // 2 * 2)
        chains.append(f"{v}scale={w}:{h},setsar=1" + (f",{_zoompan(zooms, fps, w, h)}" if zooms else "") + "[v0]")

    # Graphics (vertical only): headline at the top, ranking list down the left, a big "#3" pop-up.
    cur = "[v0]"
    files_made: list[Path] = []
    extra_inputs: list[str] = []
    layers: list[tuple[str, str, str]] = []  # (input label, x, y)
    next_input = 1
    caption_margin = None
    if vertical:
        top_y = 150
        if headline and headline_style in ("pop", "bar"):
            png = work / f"{stem}_title.png"
            tw, th = overlays.title_png(headline, png, style=headline_style, subtitle=subtitle)
            files_made.append(png)
            if headline_style == "bar":
                y = max(0, fg_top - th) if layout != "fill" else 140
            else:
                y = max(110, fg_top - th - 20) if layout != "fill" and fg_top - th - 20 >= 110 else 110
            extra_inputs += ["-loop", "1", "-framerate", str(fps), "-t", f"{final:.3f}", "-i", str(png)]
            layers.append((f"[{next_input}:v]", "0", str(y)))
            next_input += 1
            top_y = y + th + 20
        if part_label:  # 'Part 2 🎬' under the headline, the whole clip
            png = work / f"{stem}_part.png"
            final_part = part_label.lower().startswith("final")
            pw, ph = overlays.pill_png(part_label, png, size=58, fill="#FF3B3B" if final_part else "#FFFFFF",
                                       ink="#FFFFFF" if final_part else "#000000")
            files_made.append(png)
            extra_inputs += ["-loop", "1", "-framerate", str(fps), "-t", f"{final:.3f}", "-i", str(png)]
            py = top_y if headline and headline_style in ("pop", "bar") else 150
            layers.append((f"[{next_input}:v]", "(W-w)/2", str(py)))
            next_input += 1
            top_y = py + ph + 10
        if end_card and final > 3:  # 'Part 3 on my page 👉' pops in for the last seconds
            png = work / f"{stem}_next.png"
            ew, eh = overlays.pill_png(end_card, png, size=70, fill="#FFE11A", max_w=920)
            files_made.append(png)
            show = min(2.5, final * 0.3) if label_tail is None else min(label_tail, final)
            st = max(0.0, final - show)
            extra_inputs += ["-loop", "1", "-framerate", str(fps), "-t", f"{final:.3f}", "-i", str(png)]
            chains.append(f"[{next_input}:v]format=rgba,fade=t=in:st={st:.2f}:d=0.2:alpha=1[nxt]")
            ny = (fg_top + fg_h // 2 - eh // 2) if layout != "fill" else (V_H - eh) // 2
            layers.append(("[nxt]", "(W-w)/2", str(max(0, ny))))
            next_input += 1
        if rank_list:
            png = work / f"{stem}_list.png"
            avail = max(300, 1560 - top_y)
            overlays.rank_list_png(int(rank_list["n"]), {int(k): v for k, v in rank_list["labels"].items()},
                                   rank_list.get("current"), png, width=760, height=avail)
            files_made.append(png)
            extra_inputs += ["-loop", "1", "-framerate", str(fps), "-t", f"{final:.3f}", "-i", str(png)]
            layers.append((f"[{next_input}:v]", "36", str(top_y)))
            next_input += 1
            caption_margin = 200
        if badge:
            png = work / f"{stem}_badge.png"
            bw, bh = overlays.badge_png(int(badge), png)
            files_made.append(png)
            show = min(1.4, final)
            extra_inputs += ["-loop", "1", "-framerate", str(fps), "-t", f"{show:.3f}", "-i", str(png)]
            chains.append(f"[{next_input}:v]format=rgba,fade=t=in:st=0:d=0.12:alpha=1,"
                          f"fade=t=out:st={max(0.0, show - 0.35):.2f}:d=0.35:alpha=1[bdg]")
            bx = "W-w-50" if rank_list else "(W-w)/2"
            layers.append(("[bdg]", bx, str(max(0, fg_top + fg_h // 2 - bh // 2) if layout != "fill"
                                            else (V_H - bh) // 2)))
            next_input += 1

    ass_name = f"{stem}.ass"
    words, emoji_events = split_emoji(words, final)
    if emoji_events:
        style = STYLES.get(caption_style, STYLES["highlight"])
        cap_size = style[1] if vertical else max(26, int(h * style[1] / 1300))
        margin = caption_margin if caption_margin is not None else (560 if vertical else int(h * 0.08))
        esize = int(cap_size * 1.25)
        ey = max(0, h - margin - int(cap_size * 1.3) - esize - 10)
        for k, (e, a, b) in enumerate(emoji_events):
            png = work / f"{stem}_emoji{k}.png"
            if not overlays.emoji_png(e, png, esize):
                continue
            files_made.append(png)
            extra_inputs += ["-loop", "1", "-framerate", str(fps), "-t", f"{final:.3f}", "-i", str(png)]
            layers.append((f"[{next_input}:v]", "(W-w)/2", f"{ey}:enable='between(t,{a},{b})'"))
            next_input += 1
    if words:
        (work / ass_name).write_text(build_ass(words, w, h, final, vertical, caption_style, caption_margin),
                                     encoding="utf-8")
        chains.append(f"{cur}subtitles={ass_name}:fontsdir={FONTS_DIR}[vc]")
        cur = "[vc]"
    for i, (lab, x, y) in enumerate(layers):
        chains.append(f"{cur}{lab}overlay={x}:{y}:eof_action=pass:format=auto[ov{i}]")
        cur = f"[ov{i}]"
    chains.append(f"{cur}format=yuv420p[v]")

    a_map = None
    if audio_in:
        if audio_in.startswith("["):
            chains.append(f"{audio_in}aresample=48000,aformat=channel_layouts=stereo[a]")
        else:
            chains.append(f"[{audio_in}]aresample=48000,aformat=channel_layouts=stereo[a]")
        a_map = "[a]"
    elif uniform:  # silent track so every part of a compilation has audio
        extra_inputs += ["-f", "lavfi", "-t", f"{final:.3f}", "-i", "anullsrc=r=48000:cl=stereo"]
        a_map = f"{next_input}:a"
        next_input += 1

    cmd = [FFMPEG, "-hide_banner", "-y", *inputs, *extra_inputs, "-filter_complex", ";".join(chains),
           "-map", "[v]"]
    if a_map:
        cmd += ["-map", a_map, "-c:a", "aac", "-b:a", "160k", "-ar", "48000", "-ac", "2"]
    cmd += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p"]
    cmd += ["-r", str(fps)] if need_fps else ["-fpsmax", "60"]
    cmd += ["-t", f"{final:.3f}", "-movflags", "+faststart", out.name]
    try:
        run(cmd, cwd=work)
    finally:
        (work / ass_name).unlink(missing_ok=True)
        for f in files_made:
            f.unlink(missing_ok=True)
    return round(final, 2)


def concat(parts: list[Path], out: Path) -> None:
    """Join clips rendered with uniform=True, without re-encoding."""
    lst = out.with_suffix(".txt")
    lst.write_text("".join(f"file '{p.name}'\n" for p in parts))
    try:
        run([FFMPEG, "-hide_banner", "-y", "-f", "concat", "-safe", "0", "-i", lst.name, "-c", "copy",
             "-movflags", "+faststart", out.name], cwd=out.parent)
    finally:
        lst.unlink(missing_ok=True)
