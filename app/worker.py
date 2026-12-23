"""Background workers: two videos are worked on at a time (one can download while another renders)."""
from __future__ import annotations

import json
import logging
import queue
import threading
import time
import traceback
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlparse

from app import analyze, captions, cleanup, posts, sections, store, subs
from app.download import DownloadError, fetch, fetch_audio, fetch_section
from app.media import MediaError, extract_speech_audio, locate, probe, thumbnail
from app.render import concat, render

log = logging.getLogger("clipper")
_q: queue.Queue = queue.Queue()
WORKERS = 2          # videos worked on at the same time
FAST_PARALLEL = 3    # clips of one video downloaded/made at the same time in fast mode
PAD = 4.0            # fast mode: extra seconds downloaded around each clip, so it can be nudged later
SHORTS_MAX = analyze.SHORTS_MAX
LONG = 40 * 60       # without captions, videos longer than this are listened to only around their best moments
LISTEN = {"moments": (100.0, 30 * 60), "marathon": (420.0, 45 * 60), "series": (1200.0, 60 * 60)}  # window, total
COLD_OPEN = (1.0, 1.8)  # marathon hook: seconds before and after the biggest moment, shown first
PART_EMOJI = ["🎬", "👀", "🔥", "😳", "🤯", "💀"]
_speech_lock = threading.Lock()  # one speech model, used by one job at a time

# Replaced in tests; the real one lives in app.transcribe.
def _transcribe(*args, **kwargs):
    from app.transcribe import transcribe
    return transcribe(*args, **kwargs)


def _find_sections(*args, **kwargs):  # replaced in tests: the real one asks Twitch
    return sections.find(*args, **kwargs)


def _speech(*args, **kwargs):
    with _speech_lock:
        return _transcribe(*args, **kwargs)


def submit(kind: str, pid: str, **payload) -> None:
    _q.put((kind, pid, payload))


def start() -> None:
    for i in range(WORKERS):
        threading.Thread(target=_loop, name=f"clip-worker-{i}", daemon=True).start()


def _loop() -> None:
    while True:
        kind, pid, payload = _q.get()
        try:
            if kind == "process":
                process(pid)
            elif kind == "rerender":
                rerender(pid, **payload)
            elif kind == "compile":
                compile_top(pid)
        except KeyError:
            pass  # project deleted while queued
        except Exception as e:  # never let one bad video stop the worker
            log.error("job failed: %s", traceback.format_exc())
            try:
                msg = str(e) if isinstance(e, (DownloadError, MediaError)) else f"Something went wrong: {e}"
                store.update(pid, status="failed", message=msg, error=msg)
            except KeyError:
                pass
        finally:
            _q.task_done()


def _status(pid: str, status: str, message: str, progress: float | None = None) -> None:
    fields = {"status": status, "message": message}
    if progress is not None:
        fields["progress"] = round(max(0.0, min(1.0, progress)), 3)
    store.update(pid, **fields)


def parse_time(value) -> float | None:
    """'1:02:03', '62:03', '3723' -> seconds."""
    if value in (None, ""):
        return None
    parts = str(value).strip().split(":")
    if len(parts) > 3 or not all(p.strip().replace(".", "", 1).isdigit() for p in parts):
        raise ValueError(f"Couldn't read the time '{value}'. Use h:mm:ss, like 1:05:30.")
    secs = 0.0
    for p in parts:
        secs = secs * 60 + float(p)
    return secs


def process(pid: str) -> None:
    proj = store.get(pid)
    d = store.project_dir(pid)
    s = proj["settings"]
    fast = bool(s.get("fast"))
    is_url = proj["source"]["kind"] == "url"
    rs, re_ = parse_time(s.get("range_start")), parse_time(s.get("range_end"))
    if rs is not None and re_ is not None and re_ <= rs:
        raise MediaError("The 'to' time must be after the 'from' time.")
    for f in (d / "clips").glob("*"):
        f.unlink()
    for f in d.glob("part_*"):
        f.unlink()
    store.update(pid, clips=[], notes=[], error=None, progress=0.0)

    # 1. Get the video. Fast mode only downloads the sound to find the moments, then just the clips' video.
    src = _source(d)
    scan = src or (_audio(d) if fast else None)  # the file the moments are found in
    offset = 0.0  # where the downloaded file starts within the original video
    info = proj.get("info") or {}
    if is_url and not scan:
        try:  # make room first, so a full disk never slows down or breaks the download
            cleanup.run("before download", need_bytes=(300 if fast else 3000) * 1024 ** 2)
        except Exception as e:
            log.warning("clean-up before download failed: %s", e)
        what = "Downloading the sound (fast mode)" if fast else "Downloading video"
        _status(pid, "downloading", what, 0)
        section = (rs or 0.0, re_ if re_ is not None else float("inf")) if (rs is not None or re_ is not None) else None
        get = fetch_audio if fast else fetch
        got = get(proj["source"]["url"], d, lambda p: _status(pid, "downloading", what, p if p is not None else None),
                  section)
        scan = got.pop("path")
        src = None if fast else scan
        offset = (rs or 0.0) if section else 0.0
        info = {**got, "offset": offset}
        store.update(pid, title=got["title"], info=info)
    elif is_url:
        offset = float(info.get("offset") or 0.0)
    if not scan or not scan.exists():
        raise MediaError("The source video is missing. Delete this project and add the video again.")

    _status(pid, "preparing", "Reading video", 0)
    meta = probe(scan, need_video=src is not None)
    store.update(pid, media=meta)
    # Analysis range in the downloaded file's own timeline.
    lo, hi = 0.0, meta["duration"]
    if proj["source"]["kind"] == "upload":
        lo = min(max(0.0, rs or 0.0), hi)
        hi = min(hi, re_) if re_ is not None else hi
        if hi - lo < s["min_len"]:
            raise MediaError("The selected part of the video is shorter than the minimum clip length.")
    # Skip the intro (starting soon screens, "what's up chat"): never clip the first N seconds of a long video.
    skip = float(s.get("skip_intro", 30) or 0)
    if skip and rs is None and hi - lo > skip * 3 + 60:
        lo += skip
        notes_intro = f"Skipped the first {int(skip)} seconds (intro)."
    else:
        notes_intro = None
    duration = hi - lo
    if duration < 5:
        raise MediaError("This video is too short to clip.")

    # Twitch only: which parts are gaming, reacting and chatting.
    section_notes: list[str] = []
    parts = _sections_for(pid, proj["source"].get("url") if is_url else None, info, offset, meta["duration"],
                          section_notes)

    # 2. What's being said. In order: a transcript the user pasted (their manual backup), YouTube's own
    #    captions (fetched automatically, free), then free local speech recognition. If all fail, keep going
    #    with audio and visual signals only. Fast mode runs speech recognition on the chosen clips only.
    transcript, source = None, None
    notes = [notes_intro] if notes_intro else []
    notes += section_notes
    if fast:
        notes.append("Fast mode: only the sound was scanned and only the clips' video was downloaded.")
    user_tf = d / "transcript_user.json"
    if user_tf.exists():
        transcript = subs.to_file_time(json.loads(user_tf.read_text()), offset, lo, hi)
        source = "pasted" if transcript else None
        if not transcript:
            notes.append("The transcript you pasted doesn't cover this part of the video, so it wasn't used.")
    if transcript is None and is_url and _is_youtube(proj["source"]["url"]):  # Twitch has no captions to ask for
        _status(pid, "transcribing", "Getting YouTube's captions", 0)
        try:
            yt = subs.fetch_youtube(proj["source"]["url"])
            transcript = subs.to_file_time(yt, offset, lo, hi) if yt else None
            source = yt["source"] if transcript else None
        except Exception as e:
            log.warning("caption fetch failed: %s", e)
    speech_later = listen_first = False
    listen = s.get("listen", "auto")
    if transcript is None and meta["has_audio"] and listen == "off":
        notes.append("Speech recognition was off, so clips were picked from the sound and picture, without captions.")
    elif transcript is None and meta["has_audio"] and listen == "auto" and duration > LONG:
        listen_first = True  # needs the loudness first: see step 3
    elif transcript is None and meta["has_audio"] and fast:
        speech_later = bool(s.get("captions", True))
    elif transcript is None and meta["has_audio"]:
        try:
            audio = d / "speech.opus"
            extract_speech_audio(scan, audio, lo, hi)
            transcript = _speech(audio, s.get("accuracy", "fast"), store.MODELS, duration, lo,
                                 lambda p: _status(pid, "transcribing", "Transcribing speech", p),
                                 lambda m: _status(pid, "transcribing", m, 0))
            audio.unlink(missing_ok=True)
            source = "speech" if transcript and transcript.get("segments") else None
        except Exception as e:  # model download failed, no internet, etc.
            log.warning("transcription failed: %s", e)
            notes.append("No captions were found for this video and speech couldn't be transcribed, so clips were "
                         "picked from audio and on-screen action only, and have no captions. Paste the video's "
                         "transcript below to add captions. " + _short(e))
    elif transcript is None:
        notes.append("This video has no audio track, so clips were picked from on-screen action only.")

    # 3. Find the best moments
    _status(pid, "analyzing", "Finding the best moments", 0.2)
    db = analyze.loudness_per_second(scan, lo, hi) if meta["has_audio"] else analyze.np.full(int(duration) + 1, -90.0)
    _status(pid, "analyzing", "Finding the best moments", 0.5)
    scenes = [] if fast else analyze.scene_changes(scan, lo, hi)  # scene scanning decodes the whole video
    heat = [{**h, "start": h["start"] - offset, "end": h["end"] - offset} for h in info.get("heatmap") or []]
    sig = analyze.build_signals(db, lo, transcript, scenes, heat or None)
    if info.get("heatmap"):
        notes.append("Used YouTube's \"most replayed\" data for this video.")
    from app import learn
    tuned = learn.tune()
    if tuned:
        known = learn.summary()
        what = [f"your {known['ratings']} ratings"] if known["active"] else []
        what += [f"{known['results']} clips you posted on YouTube"] if known["results_active"] else []
        notes.append(f"Clip picking used what it learned from {' and '.join(what)}.")
    mode, platform, focus = s.get("mode", "moments"), s.get("platform", "youtube"), s.get("focus", "streamer")
    if listen_first:
        transcript, source = _listen_to_best(pid, d, scan, sig, lo, hi, mode, focus, tuned, s, notes, parts)
        sig = analyze.build_signals(db, lo, transcript, scenes, heat or None)
        _status(pid, "analyzing", "Finding the best moments", 0.8)
    if mode == "marathon":
        count = auto_marathon(duration) if int(s["clips"]) <= 0 else int(s["clips"])
        cap = analyze.MARATHON_MAX.get(platform, SHORTS_MAX)
        if platform == "youtube":
            cap -= COLD_OPEN[0] + COLD_OPEN[1] + 1  # room for the cold open, so it stays a Short (3 min max)
        picks = analyze.pick_marathon(sig, lo, hi, transcript, count, cap, focus, tuned, sections=parts)
    elif mode == "series":
        picks = analyze.pick_series(sig, lo, hi, transcript, int(s.get("parts") or 0), s.get("part_len", "normal"),
                                    focus, tuned)
    else:
        count = auto_count(duration) if int(s["clips"]) <= 0 else int(s["clips"])
        max_len = min(float(s["max_len"]), SHORTS_MAX) if platform == "youtube" else float(s["max_len"])
        picks = analyze.pick_clips(sig, lo, hi, transcript, count, float(s["min_len"]), max_len, focus, tuned,
                                   parts)
    if not picks:
        raise MediaError("Couldn't find any clip-worthy moments. Try a longer video or shorter clip lengths.")

    if speech_later:  # fast mode: captions for just the chosen clips
        transcript, source = _speech_for(pid, d, scan, picks, s, notes)
    if transcript:
        (d / "transcript.json").write_text(json.dumps(transcript))
        notes.insert(0, CAPTION_SOURCES.get(source, "Captions ready."))
    else:
        (d / "transcript.json").unlink(missing_ok=True)
    store.update(pid, caption_source=source)

    # 4. Show the ranked moments right away, then make each clip.
    title = info.get("title") or ""  # uploads: file names make poor titles/hashtags, so leave them out
    clips = []
    for i, c in enumerate(picks, 1):
        clip = {"n": i, **c, "offset": offset, "file": None}
        if part := sections.at(parts, c["start"], c["end"]):
            clip["activity"] = {k: part[k] for k in ("kind", "label") if k in part}
        clip["posts"] = posts.build(clip, text_between(transcript, c["start"], c["end"]), title,
                                    info.get("uploader"), rank=i, source_url=info.get("webpage_url"),
                                    platform=s.get("platform", "youtube"))
        clip["style"] = default_style(s, clip)
        clips.append(clip)
    store.update(pid, clips=clips, notes=notes)
    proj = store.get(pid)
    if fast:
        _make_parallel(pid, d, proj, s, transcript, clips)
    else:
        for i, clip in enumerate(clips, 1):
            _status(pid, "rendering", f"Making clip {i} of {len(clips)}", (i - 1) / len(clips))
            _render_one(d, *_clip_source(proj, d, clip), s, transcript, clip)
            store.update(pid, clips=clips)
    if not (d / "thumb.jpg").exists():
        try:
            f, shift, _ = _clip_source(proj, d, clips[0])
            thumbnail(f, picks[0]["peak"] - shift, d / "thumb.jpg")
        except (MediaError, DownloadError):
            pass
    store.update(pid, status="done", message=f"{len(clips)} clips ready", progress=1.0, notes=notes)


def _make_parallel(pid: str, d: Path, proj: dict, s: dict, transcript: dict | None, clips: list[dict]) -> None:
    """Fast mode: download and make several clips at once. Each job works on its own copy of the clip."""
    lock = threading.Lock()
    done = [0]
    _status(pid, "rendering", f"Making {len(clips)} clips at once", 0)

    def one(clip: dict) -> None:
        c = dict(clip)
        _render_one(d, *_clip_source(proj, d, c), s, transcript, c)
        with lock:
            clip.update(c)
            done[0] += 1
            store.update(pid, clips=clips, message=f"Made {done[0]} of {len(clips)} clips",
                         progress=round(done[0] / len(clips), 3))

    with ThreadPoolExecutor(FAST_PARALLEL) as pool:
        for f in [pool.submit(one, c) for c in clips]:
            f.result()  # re-raise the first failure


def _is_youtube(url: str) -> bool:
    host = (urlparse(url).hostname or "").lower()
    return host == "youtu.be" or host.endswith(("youtube.com", "youtube-nocookie.com"))


def _sections_for(pid: str, url: str | None, info: dict, offset: float, duration: float, notes: list[str]) -> list[dict]:
    """Twitch only: the stream sorted into gaming, reacting and chatting, in the downloaded file's own time. Kept with
    the project, so finding clips again doesn't look again. Never stops the clips from being made."""
    if not url or not sections.is_twitch(url) or duration < sections.SHORTEST:
        return []
    got = info.get("sections")
    if not got or got["how"] != "picture":  # not looked at yet, or it didn't work last time
        try:
            got = _find_sections(url, offset, offset + duration, store.MODELS,
                                 lambda text, p: _status(pid, "preparing", text, p))
        except Exception as e:
            log.warning("couldn't sort the stream into sections: %s", e)
            got = {"sections": [], "how": "none"}
        store.update(pid, info={**info, "sections": got})
    if got["how"] == "picture":
        notes.append("Sorted the stream into gaming, reacting and chatting by looking at a frame every "
                     f"{round(got['step'])} seconds.")
    elif got["sections"]:
        notes.append("Couldn't look at the picture of this stream, so its sections come from the categories set on Twitch. "
                     "Those can't tell reacting from chatting. Use \"Find clips again\" to look again.")
    else:
        notes.append("Couldn't sort this stream into gaming, reacting and chatting. Use \"Find clips again\" to try again.")
    return [{**s, "start": s["start"] - offset, "end": s["end"] - offset} for s in got["sections"]]


def _listen_to_best(pid: str, d: Path, scan: Path, sig: dict, lo: float, hi: float, mode: str, focus: str,
                    tuned: dict | None, s: dict, notes: list[str], parts: list[dict] | None = None):
    """Long streams: find the promising stretches by sound and picture, then run speech recognition on those, so the
    final pick knows what was said. Hearing every word of a 6-hour stream takes far longer and finds little more."""
    width, budget = LISTEN.get(mode, LISTEN["moments"])
    if mode == "moments":
        width = max(width, float(s["max_len"]) * 1.6)
        budget = max(budget, 3 * width * int(s["clips"]))  # about three candidates for each clip asked for
    spans = analyze.listen_spans(sig, lo, hi, width, min(budget, hi - lo), focus, tuned, parts)
    transcript, source = _speech_spans(pid, d, scan, spans, s, notes, "Listening to the best parts",
                                       "so clips were picked from the sound and picture only, and have no captions")
    if transcript:
        transcript["heard"] = spans
        notes.append(f"Long video: listened to the {round(sum(b - a for a, b in spans) / 60)} most promising of its "
                     f"{round((hi - lo) / 60)} minutes.")
    return transcript, source


def _speech_for(pid: str, d: Path, scan: Path, picks: list[dict], s: dict, notes: list[str]):
    """Fast mode: run speech recognition on each chosen clip (plus a little either side) instead of the whole
    video. Returns (transcript, source)."""
    spans = sorted((max(0.0, p["start"] - 1.0), p["end"] + 1.0) for p in picks)
    return _speech_spans(pid, d, scan, spans, s, notes, "Transcribing the clips", "so the clips have no captions")


def _speech_spans(pid: str, d: Path, scan: Path, spans: list[tuple[float, float]], s: dict, notes: list[str],
                  doing: str, result: str):
    """Speech recognition on some stretches of the video. Returns (transcript, source)."""
    segs: list[dict] = []
    language = None
    try:
        total = sum(b - a for a, b in spans)
        done = 0.0
        for k, (a, b) in enumerate(spans, 1):
            text = f"{doing} ({k} of {len(spans)})"
            audio = d / "speech.opus"
            extract_speech_audio(scan, audio, a, b)
            t = _speech(audio, s.get("accuracy", "fast"), store.MODELS, b - a, a,
                        lambda p, done=done, w=b - a, text=text: _status(pid, "transcribing", text,
                                                                         (done + p * w) / max(total, 1e-6)),
                        lambda m, k=k, text=text: _status(pid, "transcribing",
                                                         m if k == 1 and m.startswith("Loading") else text))
            audio.unlink(missing_ok=True)
            segs += [g for g in (t or {}).get("segments") or [] if not segs or g["start"] >= segs[-1]["end"] - 0.01]
            language = language or (t or {}).get("language")
            done += b - a
    except Exception as e:
        log.warning("transcription failed: %s", e)
        notes.append("No captions were found for this video and speech couldn't be transcribed, "
                     f"{result}. Paste the video's transcript below to add captions. " + _short(e))
        return None, None
    return ({"segments": segs, "language": language}, "speech") if segs else (None, None)


CAPTION_SOURCES = {
    "pasted": "Captions come from the transcript you pasted.",
    "youtube": "Captions come from the video's own YouTube captions.",
    "youtube-auto": "Captions come from YouTube's automatic captions for this video.",
    "speech": "Captions come from free speech recognition on your computer.",
}


def default_style(s: dict, clip: dict) -> dict:
    heads = (clip.get("posts") or {}).get("headlines") or []
    long_form = s.get("mode") in ("marathon", "series")
    st = {"captions": bool(s.get("captions", True)), "caption_style": s.get("caption_style", "highlight"),
          "headline_style": s.get("headline", "pop"),
          "headline": (s.get("headline_text") or "").strip() or (heads[0] if heads else ""),
          "zoom": bool(s.get("zoom", True)),
          # long clips keep moving: pauses are cut unless the user turns it off for a clip
          "cut_pauses": True if s.get("cut_pauses") else ("gentle" if long_form else False),
          "cold_open": s.get("mode") == "marathon"}
    k, n = clip.get("part"), clip.get("parts")
    if k and n:
        st["part_label"] = "Final Part 🏁" if k == n else f"Part {k} {PART_EMOJI[(k - 1) % len(PART_EMOJI)]}"
        st["end_card"] = posts.next_part_line(k, n, s.get("platform", "youtube"))
    return st


def clip_words(transcript: dict | None, clip: dict) -> list[dict]:
    """Caption words for the clip, times relative to its start. Uses the user's edited captions if any."""
    if clip.get("words") is not None:
        return [{"start": round(w["start"] - clip["start"], 3), "end": round(w["end"] - clip["start"], 3),
                 "word": w["word"]} for w in clip["words"]
                if w["start"] >= clip["start"] - 0.05 and w["end"] <= clip["end"] + 0.05]
    return analyze.words_between(transcript, clip["start"], clip["end"])


def _render_one(d: Path, src: Path, shift: float, meta: dict, s: dict, transcript: dict | None,
                clip: dict) -> None:
    """shift: where `src` starts in the project's timeline (0 for a full video, the section start in fast mode)."""
    out = d / "clips" / f"clip_{clip['n']}.mp4"
    st = {**default_style(s, clip), **(clip.get("style") or {})}
    words = clip_words(transcript, clip) if st["captions"] else []
    t0 = time.time()
    common = dict(src_fps=meta.get("fps") or 30, headline=st["headline"], headline_style=st["headline_style"])
    main_kw = dict(zooms=clip.get("zooms") if st["zoom"] else None, cut_pauses=st["cut_pauses"],
                   part_label=st.get("part_label"), end_card=st.get("end_card"))
    peak = clip.get("peak")
    hook = None
    if st.get("cold_open") and peak is not None and clip["end"] - clip["start"] >= 40 and peak - clip["start"] >= 5:
        hook = (max(clip["start"], peak - COLD_OPEN[0]), min(clip["end"], peak + COLD_OPEN[1]))
    if hook is None:
        final = render(src, clip["start"] - shift, clip["end"] - shift, out, s["format"], s["layout"], words,
                       meta["width"], meta["height"], meta["has_audio"], st["caption_style"], **common, **main_kw)
    else:
        # Cold open: the biggest moment plays first ("⏪"), then the clip from the start. Both parts are made
        # with identical settings so they join without re-encoding.
        hook_out, main_out = out.with_name(out.stem + "_hook.mp4"), out.with_name(out.stem + "_main.mp4")
        hook_words = clip_words(transcript, {**clip, "start": hook[0], "end": hook[1]}) if st["captions"] else []
        try:
            a = render(src, hook[0] - shift, hook[1] - shift, hook_out, s["format"], s["layout"], hook_words,
                       meta["width"], meta["height"], meta["has_audio"], st["caption_style"], **common,
                       uniform=True, end_card="⏪ Rewind", label_tail=0.9)
            b = render(src, clip["start"] - shift, clip["end"] - shift, main_out, s["format"], s["layout"], words,
                       meta["width"], meta["height"], meta["has_audio"], st["caption_style"], **common,
                       **main_kw, uniform=True)
            concat([hook_out, main_out], out)
            final = round(a + b, 3)
        finally:
            hook_out.unlink(missing_ok=True)
            main_out.unlink(missing_ok=True)
        clip["cold_open"] = round(hook[1] - hook[0], 2)
    thumbnail(out, min(2.0, final / 2), out.with_suffix(".jpg"))
    clip["file"] = out.name
    clip["final_duration"] = final
    clip["version"] = int(time.time())
    clip["render_seconds"] = round(time.time() - t0, 1)


def _source(d: Path) -> Path | None:
    return next((f for f in d.glob("source.*") if f.suffix not in (".part", ".ytdl")), None)


def _audio(d: Path) -> Path | None:
    return next((f for f in d.glob("audio.*") if f.suffix not in (".part", ".ytdl")), None)


def _clip_source(proj: dict, d: Path, clip: dict) -> tuple[Path, float, dict]:
    """The video file a clip is cut from, where that file starts in the project's timeline, and its details.
    Fast mode keeps a short piece of video per clip, downloading (or re-downloading) it when needed."""
    full = _source(d)
    if full:
        return full, 0.0, (proj.get("media") if (proj.get("media") or {}).get("width") else None) or probe(full)
    if proj["source"]["kind"] != "url":
        raise MediaError("The source video is missing. Delete this project and add the video again.")
    sec = clip.get("section") or {}
    old = d / sec["file"] if sec.get("file") else None
    if old and old.exists() and sec["start"] <= clip["start"] + 0.01 and sec["end"] >= clip["end"] - 0.01:
        return old, float(sec["start"]), sec["media"]
    offset = float((proj.get("info") or {}).get("offset") or 0.0)
    a, b = max(0.0, clip["start"] - PAD), clip["end"] + PAD
    path = fetch_section(proj["source"]["url"], d, f"part_{clip['n']}_{uuid.uuid4().hex[:6]}", a + offset, b + offset)
    audio = _audio(d)
    found = locate(path, audio, a) if audio else None  # match the sound, so captions land on the right frame
    start = found if found is not None else a
    meta = probe(path)
    if start > clip["start"] + 0.01 or start + meta["duration"] < clip["end"] - 0.01:
        path.unlink(missing_ok=True)
        raise MediaError("The downloaded piece of video didn't cover this clip. Click Redo to try again.")
    if old and old != path:
        old.unlink(missing_ok=True)
    clip["section"] = {"file": path.name, "start": start, "end": round(start + meta["duration"], 3), "media": meta}
    return path, start, meta


def _transcript(d: Path) -> dict | None:
    tf = d / "transcript.json"
    return json.loads(tf.read_text()) if tf.exists() else None


def rerender(pid: str, n: int, start: float | None = None, end: float | None = None,
             style: dict | None = None, caption_text: str | None = None) -> None:
    proj = store.get(pid)
    d = store.project_dir(pid)
    clips = proj["clips"]
    clip = next(c for c in clips if c["n"] == n)
    transcript = _transcript(d)
    if start is not None and end is not None:
        old_start = clip["start"]
        clip.update(start=round(start, 2), end=round(end, 2), duration=round(end - start, 2))
        # Keep the zooms on the same moments of the video.
        clip["zooms"] = [round(z + old_start - clip["start"], 2) for z in clip.get("zooms") or []
                         if 1.0 <= z + old_start - clip["start"] <= clip["duration"] - 2.5]
        text = text_between(transcript, clip["start"], clip["end"])
        if clip.get("quote") and clip["quote"].rstrip("…") not in text:
            clip["quote"] = quote_from(transcript, clip["start"], clip["end"])
        style_before = clip.get("style") or {}
        clip["posts"] = posts.build(clip, text, (proj.get("info") or {}).get("title") or "",
                                    (proj.get("info") or {}).get("uploader"), rank=clip["n"],
                                    source_url=(proj.get("info") or {}).get("webpage_url"),
                                    platform=proj["settings"].get("platform", "youtube"))
        clip["style"] = style_before
    if style:
        clip["style"] = {**default_style(proj["settings"], clip), **(clip.get("style") or {}), **style}
    if caption_text is not None:
        base = clip.get("words")
        if base is None:
            base = [{**w, "start": w["start"] + clip["start"], "end": w["end"] + clip["start"]}
                    for w in analyze.words_between(transcript, clip["start"], clip["end"])]
        else:
            base = [w for w in base if clip["start"] - 0.05 <= w["start"] and w["end"] <= clip["end"] + 0.05]
        clip["words"] = captions.retime(base, caption_text) if base else None
    _status(pid, "rendering", f"Updating clip {n}", 0.5)
    _render_one(d, *_clip_source(proj, d, clip), proj["settings"], transcript, clip)
    store.update(pid, clips=clips, status="done", message=f"{len(clips)} clips ready", progress=1.0)


# ---- Top 5 / Top 10 compilations -------------------------------------------------------------------------

def _resolve_item(item: dict, max_sec: float, accuracy: str, want_words: bool) -> dict:
    """Where an item's footage comes from: a clip made earlier, or an uploaded file."""
    if item["kind"] == "clip":
        p = store.get(item["project"])
        d = store.project_dir(p["id"])
        clip = next((c for c in p["clips"] if c["n"] == int(item["n"])), None)
        if not clip:
            raise MediaError("One of the clips in this list was deleted. Remove it from the list and try again.")
        src, shift, meta = _clip_source(p, d, dict(clip))
        start, end = clip["start"], clip["end"]
        if end - start > max_sec:  # keep the big moment in
            peak = clip.get("peak", start)
            start = max(start, min(peak - 0.55 * max_sec, end - max_sec))
            end = start + max_sec
        part = {**clip, "start": start, "end": end}
        words = clip_words(_transcript(d), part) if want_words else []
        zooms = [round(z + clip["start"] - start, 2) for z in clip.get("zooms") or []
                 if 1.0 <= z + clip["start"] - start <= (end - start) - 2.5]
        return {"src": src, "meta": meta, "start": start - shift, "end": end - shift, "words": words,
                "zooms": zooms, "uploader": (p.get("info") or {}).get("uploader")}
    up = store.upload_dir(item["id"])
    src = _source(up)
    if not src:
        raise MediaError("One of the uploaded videos is missing. Remove it from the list and add it again.")
    meta = probe(src)
    start, end = 0.0, meta["duration"]
    transcript = _transcript(up)
    if want_words and transcript is None and meta["has_audio"]:
        try:
            audio = up / "speech.opus"
            extract_speech_audio(src, audio, 0, meta["duration"])
            transcript = _speech(audio, accuracy, store.MODELS, meta["duration"], 0, lambda p: None,
                                     lambda m: None)
            audio.unlink(missing_ok=True)
            (up / "transcript.json").write_text(json.dumps(transcript))
        except Exception as e:
            log.warning("transcription failed: %s", e)
    zooms: list[float] = []
    if meta["duration"] > max_sec + 1:  # long file: use its best part
        db = analyze.loudness_per_second(src, 0, meta["duration"])
        sig = analyze.build_signals(db, 0, transcript, analyze.scene_changes(src, 0, meta["duration"]), None)
        picks = analyze.pick_clips(sig, 0, meta["duration"], transcript, 1, min(max_sec, max(5, max_sec * 0.5)),
                                   max_sec)
        if picks:
            start, end, zooms = picks[0]["start"], picks[0]["end"], picks[0]["zooms"]
        else:
            end = max_sec
    elif meta["has_audio"]:
        db = analyze.loudness_per_second(src, 0, meta["duration"])
        sig = analyze.build_signals(db, 0, transcript, [], None)
        zooms = analyze.zoom_moments(sig, 0, start, end, transcript)
    words = analyze.words_between(transcript, start, end) if want_words else []
    return {"src": src, "meta": meta, "start": start, "end": end, "words": words, "zooms": zooms, "uploader": None}


def compile_top(pid: str) -> None:
    proj = store.get(pid)
    d = store.project_dir(pid)
    s = proj["settings"]
    items = proj["items"]
    n = len(items)
    for f in (d / "clips").glob("*"):
        f.unlink()
    store.update(pid, error=None, progress=0.0, output=None)
    order = list(range(n, 0, -1)) if s.get("order", "countdown") == "countdown" else list(range(1, n + 1))
    parts: list[Path] = []
    revealed: dict[int, str] = {}
    uploaders = []
    for step, rank in enumerate(order, 1):
        item = items[rank - 1]
        _status(pid, "rendering", f"Making #{rank} ({step} of {n})", (step - 1) / (n + 1))
        r = _resolve_item(item, float(s["max_seconds"]), s.get("accuracy", "fast"), bool(s.get("captions", True)))
        uploaders.append(r["uploader"])
        revealed[rank] = item.get("label") or ""
        out = d / "clips" / f"part_{step:02d}.mp4"
        render(r["src"], r["start"], r["end"], out, "vertical", s.get("layout", "fit"), r["words"],
               r["meta"]["width"], r["meta"]["height"], r["meta"]["has_audio"], s.get("caption_style", "yellow"),
               src_fps=r["meta"].get("fps") or 30, zooms=r["zooms"] if s.get("zoom", True) else None,
               cut_pauses=bool(s.get("cut_pauses", False)), headline=s.get("title") or None,
               headline_style="pop", subtitle=s.get("subtitle") or None,
               rank_list={"n": n, "labels": {k: v or " " for k, v in revealed.items()}, "current": rank},
               badge=rank, uniform=True)
        parts.append(out)
    _status(pid, "rendering", "Putting it together", n / (n + 1))
    final = d / "clips" / "top.mp4"
    concat(parts, final)
    for p in parts:
        p.unlink(missing_ok=True)
    meta = probe(final)
    thumbnail(final, min(3.0, meta["duration"] / 2), d / "thumb.jpg")
    out = {"file": final.name, "duration": round(meta["duration"], 2), "version": int(time.time()),
           "posts": posts.build_top(s.get("title") or "", [i.get("label") or "" for i in items], uploaders)}
    store.update(pid, output=out, status="done", message=f"Your Top {n} is ready", progress=1.0)


def auto_marathon(duration: float) -> int:
    """Long clips: about one per 15 minutes of video, 1 to 5."""
    return max(1, min(5, round(duration / 900)))


def auto_count(duration: float) -> int:
    """About one clip per 4.5 minutes: 45 min -> 10 clips. At least 3, at most 20."""
    return max(3, min(20, round(duration / 270)))


def _segs_between(transcript: dict | None, start: float, end: float) -> list[dict]:
    if not transcript:
        return []
    return [s for s in transcript.get("segments", []) if s["end"] > start and s["start"] < end]


def text_between(transcript: dict | None, start: float, end: float) -> str:
    return " ".join(s["text"] for s in _segs_between(transcript, start, end))


def quote_from(transcript: dict | None, start: float, end: float) -> str | None:
    segs = _segs_between(transcript, start, end)
    if not segs:
        return None
    best = max(segs, key=lambda s: (len(analyze.hype_hits(s["text"])), len(s["text"])))["text"].strip()
    return (best[:80].rsplit(" ", 1)[0] + "…") if len(best) > 80 else best or None


def _short(e: Exception) -> str:
    text = str(e).strip().splitlines()[-1] if str(e).strip() else type(e).__name__
    if any(k in text.lower() for k in ("hub", "huggingface", "snapshot", "connection", "resolve", "403", "timed out")):
        return "(The free speech model couldn't be downloaded. Check your internet connection, then click Redo.)"
    return f"({text[:160]})"
