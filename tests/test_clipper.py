import json
import os
import subprocess
import time
from pathlib import Path

import pytest

os.environ.setdefault("DATA_DIR", "/tmp/clipper-test-data")

from app import analyze, store, worker  # noqa: E402
from app.render import build_ass, chunk_words  # noqa: E402
from tests.sample import fake_transcript, make  # noqa: E402


@pytest.fixture(scope="session")
def sample(tmp_path_factory):
    return make(tmp_path_factory.mktemp("s") / "sample.mp4")


@pytest.fixture(autouse=True)
def fresh_store(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DATA_DIR", tmp_path)
    monkeypatch.setattr(store, "PROJECTS", tmp_path / "projects")
    monkeypatch.setattr(store, "MODELS", tmp_path / "models")
    monkeypatch.setattr(store, "UPLOADS", tmp_path / "uploads")
    store.init()


def ffprobe(path: Path) -> dict:
    return json.loads(subprocess.run(["ffprobe", "-v", "error", "-print_format", "json", "-show_streams",
                                      "-show_format", str(path)], capture_output=True, text=True, check=True).stdout)


def no_model(*a, **k):
    raise RuntimeError("model download blocked (test)")


def make_project(sample_path: Path, **settings) -> str:
    s = {**store.DEFAULT_SETTINGS, **settings}
    p = store.create({"kind": "upload", "filename": "sample.mp4", "title": "sample"}, s)
    (store.project_dir(p["id"]) / "source.mp4").write_bytes(sample_path.read_bytes())
    return p["id"]


def test_parse_time():
    assert worker.parse_time("1:02:03") == 3723
    assert worker.parse_time("62:03") == 3723
    assert worker.parse_time("90") == 90
    assert worker.parse_time("") is None
    with pytest.raises(ValueError):
        worker.parse_time("1h30")


def test_caption_chunks_never_drop_words():
    words = [{"start": i * 0.3, "end": i * 0.3 + 0.25, "word": w}
             for i, w in enumerate("no way bro he just stole our car oh my god".split())]
    chunks = chunk_words(words)
    assert [w["word"] for c in chunks for w in c] == [w["word"] for w in words]
    assert all(len(c) <= 3 for c in chunks)
    ass = build_ass([{"start": 0, "end": 0.4, "word": "{\\evil}hi"}], 1080, 1920, 2.0, True)
    assert "\\evil" not in ass and "HI" in ass


def test_fallback_without_speech_model_finds_the_loud_moment(sample, monkeypatch):
    path, timings = sample
    monkeypatch.setattr(worker, "_transcribe", no_model)
    pid = make_project(path, clips=2)
    worker.process(pid)
    p = store.get(pid)
    assert p["status"] == "done", p
    assert any("couldn't be transcribed" in n for n in p["notes"])
    loud = (timings[4]["start"], timings[6]["end"])
    best = p["clips"][0]
    assert best["start"] <= loud[1] and best["end"] >= loud[0], (best, loud)
    assert any("loud" in r.lower() or "action" in r.lower() for r in best["reasons"]), best["reasons"]
    f = store.project_dir(pid) / "clips" / best["file"]
    info = ffprobe(f)
    v = next(s for s in info["streams"] if s["codec_type"] == "video")
    a = next(s for s in info["streams"] if s["codec_type"] == "audio")
    assert (v["width"], v["height"]) == (1080, 1920) and v["codec_name"] == "h264" and a["codec_name"] == "aac"
    assert abs(float(v["duration"]) - best["duration"]) < 0.6
    assert 15 <= best["duration"] <= 60


def test_with_transcript_snaps_to_sentences_and_quotes_real_words(sample, monkeypatch):
    path, timings = sample
    tr = fake_transcript(timings)
    monkeypatch.setattr(worker, "_transcribe", lambda *a, **k: tr)
    pid = make_project(path, clips=3, format="original")
    worker.process(pid)
    p = store.get(pid)
    assert p["status"] == "done", p
    best = p["clips"][0]
    loud = (timings[4]["start"], timings[6]["end"])
    assert best["start"] <= loud[0] + 0.5 and best["end"] >= loud[1] - 0.5, (best, loud)
    starts = [t["start"] for t in timings]
    assert min(abs(best["start"] - s) for s in starts) < 0.4, "clip should start at a sentence"
    assert best["quote"] and any(best["quote"].rstrip("…") in t["text"] for t in timings)
    assert any("Reaction words" in r for r in best["reasons"]), best["reasons"]
    v = next(s for s in ffprobe(store.project_dir(pid) / "clips" / best["file"])["streams"] if s["codec_type"] == "video")
    assert (v["width"], v["height"]) == (1920, 1080)
    # non-overlapping
    cl = sorted(p["clips"], key=lambda c: c["start"])
    assert all(a["end"] <= b["start"] for a, b in zip(cl, cl[1:]))


def test_captions_are_burned_in(sample, monkeypatch, tmp_path):
    """Render the same moment with and without captions; the caption area must differ."""
    path, timings = sample
    tr = fake_transcript(timings)
    monkeypatch.setattr(worker, "_transcribe", lambda *a, **k: tr)
    frames = {}
    for caps in (True, False):
        pid = make_project(path, clips=1, captions=caps)
        worker.process(pid)
        clip = store.get(pid)["clips"][0]
        at = timings[5]["start"] + 0.8 - clip["start"]
        img = tmp_path / f"f{caps}.gray"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", f"{at:.2f}", "-i",
                        str(store.project_dir(pid) / "clips" / clip["file"]), "-frames:v", "1",
                        "-vf", "crop=1080:240:0:1180,scale=270:60,format=gray", "-f", "rawvideo", str(img)], check=True)
        frames[caps] = img.read_bytes()
    diff = sum(abs(a - b) for a, b in zip(frames[True], frames[False])) / len(frames[True])
    assert diff > 4, f"caption region looks identical (mean diff {diff:.1f})"


def test_link_download_uses_section_offset_and_heatmap(sample, monkeypatch):
    """yt-dlp is replaced by a fake that 'downloads' the sample, as a 2-minute section starting at 1:00:00."""
    path, timings = sample
    import app.worker as w

    def fake_fetch(url, dest, on_progress, section):
        assert section == (3600.0, 3720.0)
        on_progress(0.5)
        out = dest / "source.mp4"
        out.write_bytes(path.read_bytes())
        loud = timings[5]["start"]
        return {"path": out, "title": "Test VOD", "uploader": "tester", "duration": 9000, "thumbnail": None,
                "webpage_url": "https://www.youtube.com/watch?v=test", "site": "Youtube",
                "heatmap": [{"start": 3600 + loud - 5, "end": 3600 + loud + 10, "value": 1.0}]}

    monkeypatch.setattr(w, "fetch", fake_fetch)
    monkeypatch.setattr(w, "_transcribe", no_model)
    monkeypatch.setattr(w.subs, "fetch_youtube", lambda url: None)  # this video has no captions
    s = {**store.DEFAULT_SETTINGS, "clips": 2, "range_start": "1:00:00", "range_end": "1:02:00"}
    p = store.create({"kind": "url", "url": "https://www.youtube.com/watch?v=test", "title": "x"}, s)
    w.process(p["id"])
    p = store.get(p["id"])
    assert p["status"] == "done", p
    assert p["title"] == "Test VOD" and p["info"]["offset"] == 3600
    assert any("most replayed" in n for n in p["notes"])
    best = p["clips"][0]
    assert best["offset"] == 3600
    assert any("most replayed" in r for r in best["reasons"]), best["reasons"]


def test_download_errors_are_friendly():
    from app.download import DownloadError, friendly, validate_url
    assert "sign-in" in friendly("ERROR: Sign in to confirm you're not a bot")
    assert "internet" in friendly("Unable to download API page: Failed to resolve 'www.youtube.com'")
    assert "subscriber-only" in friendly("ERROR: This video is only available for subscribers")
    with pytest.raises(DownloadError):
        validate_url("javascript:alert(1)")
    assert validate_url(" https://youtu.be/abc ") == "https://youtu.be/abc"


def test_api_upload_adjust_zip_delete(sample, monkeypatch):
    from fastapi.testclient import TestClient

    from app.main import app
    path, timings = sample
    monkeypatch.setattr(worker, "_transcribe", lambda *a, **k: fake_transcript(timings))
    with TestClient(app) as c:
        assert c.get("/").status_code == 200 and "ClipDistrict" in c.get("/").text
        assert c.post("/api/projects", json={"url": "not a link"}).status_code == 400
        assert c.post("/api/projects", json={"url": "https://youtu.be/x", "settings": {"min_len": 50, "max_len": 20}}).status_code == 422
        bad = c.post("/api/projects/upload", files={"file": ("notes.txt", b"hello", "text/plain")})
        assert bad.status_code == 400
        with path.open("rb") as fh:
            r = c.post("/api/projects/upload", files={"file": ("my clip.mp4", fh, "video/mp4")},
                       data={"settings": json.dumps({"clips": 2})})
        assert r.status_code == 200, r.text
        pid = r.json()["id"]
        # The leftover "Test VOD" project from another test isn't here: fresh store per test.
        for _ in range(240):
            p = c.get(f"/api/projects/{pid}").json()
            if p["status"] in ("done", "failed"):
                break
            time.sleep(0.5)
        assert p["status"] == "done", p
        assert c.get("/api/projects").json()[0]["clip_count"] == 2
        clip = p["clips"][0]
        dl = c.get(f"/api/projects/{pid}/clips/{clip['file']}?download=1")
        assert dl.status_code == 200 and dl.headers["content-type"] == "video/mp4"
        assert c.get(f"/api/projects/{pid}/clips/../project.json").status_code == 404
        assert c.get("/api/projects/../../etc/passwd").status_code == 404
        r = c.post(f"/api/projects/{pid}/clips/{clip['n']}/adjust", json={"start": clip["start"] + 1, "end": clip["end"] - 1})
        assert r.status_code == 200, r.text
        for _ in range(240):
            p = c.get(f"/api/projects/{pid}").json()
            if p["status"] == "done":
                break
            time.sleep(0.5)
        new = next(x for x in p["clips"] if x["n"] == clip["n"])
        assert abs(new["duration"] - (clip["duration"] - 2)) < 0.05 and new["version"] >= clip["version"]
        z = c.get(f"/api/projects/{pid}/zip")
        assert z.status_code == 200 and z.content[:2] == b"PK"
        assert c.delete(f"/api/projects/{pid}").status_code == 200
        assert c.get(f"/api/projects/{pid}").status_code == 404


def test_auto_clip_count():
    assert worker.auto_count(45 * 60) == 10
    assert worker.auto_count(60) == 3
    assert worker.auto_count(8 * 3600) == 20


def test_post_captions_use_only_real_words():
    from app import posts
    clip = {"quote": "No way! Bro he just stole our car!", "reasons": ["Sudden loud reaction (shouting or laughing)"],
            "start": 10.0, "end": 40.0, "duration": 30.0, "peak": 30.0}
    text = "Wait who is that guy? No way! Bro he just stole our car! Call the cops, this is a police chase now"
    out = posts.build(clip, text, "GTA RP Bank Heist gone wrong", "Sample Streamer", rank=1)
    assert out["category"] == "Police chase"
    assert all(t.endswith("#shorts") and len(t) <= 100 for t in out["youtube"])
    assert any("No way! Bro he just stole our car!" in t for t in out["youtube"])
    assert any("wait for it" in t for t in out["youtube"])  # peak is late in the clip
    assert "#GTARP" in out["tiktok"][0] and "#SampleStreamer" in out["tiktok"][0] and "#fyp" in out["tiktok"][0]
    assert "🎥 Sample Streamer" in out["instagram"][0] and "#reels" in out["instagram"][0]
    # Without a transcript: no quote, no invented words, falls back to what the audio showed.
    bare = posts.build({**clip, "quote": None, "peak": 12.0}, "", "IMG_1234", None, rank=2)
    assert bare["category"] == "Crazy reaction"
    assert not any("“" in t for t in bare["youtube"] + bare["tiktok"] + bare["instagram"])
    assert not any("IMG" in t for t in bare["youtube"])


@pytest.mark.parametrize("style", ["highlight", "green", "pop", "streamer", "yellow", "clean", "box"])
def test_caption_styles_never_drop_words(style):
    words = [{"start": i * 0.3, "end": i * 0.3 + 0.25, "word": w}
             for i, w in enumerate("no way bro he just stole our car oh my god".split())]
    ass = build_ass(words, 1080, 1920, 4.0, True, style)
    shown = " ".join(l.split(",,0,0,0,,", 1)[1] for l in ass.splitlines() if l.startswith("Dialogue"))
    plain = __import__("re").sub(r"\{[^}]*\}", "", shown).lower()
    for w in words:
        assert w["word"] in plain


def test_ranked_moments_and_captions_exist_before_rendering(sample, monkeypatch):
    path, timings = sample
    monkeypatch.setattr(worker, "_transcribe", lambda *a, **k: fake_transcript(timings))
    seen = []
    real = worker._render_one

    def spy(d, src, shift, meta, s, transcript, clip):
        p = store.get(d.name)
        seen.append([(c["n"], c["file"], bool(c.get("posts"))) for c in p["clips"]])
        real(d, src, shift, meta, s, transcript, clip)

    monkeypatch.setattr(worker, "_render_one", spy)
    pid = make_project(path, clips=0, caption_style="pop")  # auto asks for 3; an 80 s video fits 2-3
    worker.process(pid)
    p = store.get(pid)
    assert p["status"] == "done" and 2 <= len(p["clips"]) <= 3
    assert seen[0] == [(c["n"], None, True) for c in p["clips"]], seen[0]
    assert all(c["file"] for c in p["clips"])
    assert [c["score"] for c in p["clips"]] == sorted((c["score"] for c in p["clips"]), reverse=True)
    best = p["clips"][0]["posts"]
    assert best["youtube"] and best["tiktok"] and best["instagram"]


def wait_done(c, pid, statuses=("done", "failed"), tries=480):
    for _ in range(tries):
        p = c.get(f"/api/projects/{pid}").json()
        if p["status"] in statuses:
            return p
        time.sleep(0.5)
    return p


def test_clips_never_cut_a_conversation(sample, monkeypatch):
    """Every clip starts and ends in a pause: no sentence is cut in half at either end."""
    path, timings = sample
    tr = fake_transcript(timings)
    sig = analyze.build_signals(analyze.loudness_per_second(path, 0, 80), 0, tr, [], None)
    dur = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0",
                                str(path)], capture_output=True, text=True).stdout)
    picks = analyze.pick_clips(sig, 0, dur, tr, 3, 15, 60)
    assert picks
    for c in picks:
        for seg in tr["segments"]:
            assert not (seg["start"] < c["start"] - 0.05 and seg["end"] > c["start"] + 0.05), ("cuts in", c, seg)
            assert not (seg["start"] < c["end"] - 0.05 and seg["end"] > c["end"] + 0.05), ("cuts out", c, seg)
        assert len(c["zooms"]) <= 3 and all(b - a >= 5 for a, b in zip(c["zooms"], c["zooms"][1:]))
    # the whole "wait... no way... get him" exchange stays together in the best clip
    best = picks[0]
    assert best["start"] <= timings[4]["start"] and best["end"] >= timings[6]["end"]


def test_pause_cuts_and_remap():
    from app.render import pause_cuts, remap
    words = [{"start": 0.2, "end": 0.6, "word": "a"}, {"start": 3.0, "end": 3.4, "word": "b"},
             {"start": 3.5, "end": 3.9, "word": "c"}]
    keep = pause_cuts(words, 6.0)
    assert keep and keep[0][0] == 0.0
    assert remap(3.0, keep) < 1.0  # the 2.4 s pause shrank to 0.3 s
    assert remap(6.0, keep) < 6.0 - 3
    assert pause_cuts(words[:1], 6.0) is None


def test_retime_keeps_real_timing():
    from app.captions import retime
    old = [{"start": i, "end": i + 0.8, "word": w} for i, w in enumerate("no way bro he stole car".split())]
    new = retime(old, "NO WAY bro, he really stole our car!")
    assert [w["word"] for w in new] == "NO WAY bro, he really stole our car!".split()
    assert new[0]["start"] == 0 and new[-1]["end"] <= 5.8 + 1e-6
    assert all(a["start"] <= b["start"] for a, b in zip(new, new[1:]))


def test_title_graphics(tmp_path):
    from PIL import Image

    from app import overlays
    w, h = overlays.title_png("Ranking the *best* moments 😭", tmp_path / "t.png", subtitle="(best one last 💀)")
    assert w == 1080 and 100 < h < 700
    im = Image.open(tmp_path / "t.png")
    assert im.mode == "RGBA" and im.getbbox()
    w, h = overlays.title_png("Time when he felt true fear 😨", tmp_path / "b.png", style="bar")
    assert Image.open(tmp_path / "b.png").getpixel((5, 5))[:3] == (255, 255, 255)
    overlays.rank_list_png(10, {10: "Forgot to check", 9: "The mile"}, 9, tmp_path / "l.png", height=1100)
    overlays.badge_png(3, tmp_path / "g.png")
    assert Image.open(tmp_path / "l.png").getbbox() and Image.open(tmp_path / "g.png").getbbox()


def test_zoom_jumpcut_headline_and_caption_edit(sample, monkeypatch):
    from fastapi.testclient import TestClient

    from app.main import app
    path, timings = sample
    monkeypatch.setattr(worker, "_transcribe", lambda *a, **k: fake_transcript(timings))
    pid = make_project(path, clips=1, cut_pauses=True, zoom=True, headline="pop", caption_style="streamer")
    worker.process(pid)
    clip = store.get(pid)["clips"][0]
    assert clip["style"]["headline"] and clip["style"]["caption_style"] == "streamer"
    v = next(s for s in ffprobe(store.project_dir(pid) / "clips" / clip["file"])["streams"] if s["codec_type"] == "video")
    assert (v["width"], v["height"]) == (1080, 1920)
    assert abs(float(v["duration"]) - clip["final_duration"]) < 0.3
    assert clip["final_duration"] < clip["duration"] - 1, "long pauses should have been cut"
    with TestClient(app) as c:
        p = c.get(f"/api/projects/{pid}").json()
        text = p["clips"][0]["caption_text"]
        assert "stole our car" in text
        fixed = text.replace("stole our car", "STOLE OUR CAR")
        r = c.post(f"/api/projects/{pid}/clips/1/adjust",
                   json={"caption_text": fixed, "style": {"headline": "He *stole* the car 😭", "headline_style": "bar",
                                                          "cut_pauses": False}})
        assert r.status_code == 200, r.text
        p = wait_done(c, pid, ("done", "failed"))
        new = p["clips"][0]
        assert p["status"] == "done", p
        assert "STOLE OUR CAR" in new["caption_text"] and new["style"]["headline_style"] == "bar"
        assert abs(new["final_duration"] - new["duration"]) < 0.3  # pauses kept now
        assert c.post(f"/api/projects/{pid}/clips/1/adjust", json={"style": {"caption_style": "comic sans"}}).status_code == 422


def test_top_list_compilation(sample, monkeypatch):
    """Two clips from a video plus one uploaded file become one ranked 9:16 video."""
    from fastapi.testclient import TestClient

    from app.main import app
    path, timings = sample
    monkeypatch.setattr(worker, "_transcribe", lambda *a, **k: fake_transcript(timings))
    pid = make_project(path, clips=2)
    worker.process(pid)
    clips = store.get(pid)["clips"]
    assert len(clips) == 2
    with TestClient(app) as c:
        assert len(c.get("/api/clips").json()) == 2
        with path.open("rb") as fh:
            up = c.post("/api/top/files", files={"file": ("my moment.mp4", fh, "video/mp4")})
        assert up.status_code == 200, up.text
        assert c.post("/api/top/files", files={"file": ("x.mp4", b"not a video", "video/mp4")}).status_code == 400
        assert c.get(up.json()["thumb"]).status_code == 200
        body = {"title": "Top 3 *craziest* moments", "subtitle": "(best one last 😭)", "max_seconds": 10,
                "items": [{"kind": "clip", "project": pid, "n": clips[0]["n"], "label": "Stolen car"},
                          {"kind": "file", "id": up.json()["id"], "label": "Uploaded"},
                          {"kind": "clip", "project": pid, "n": clips[1]["n"], "label": "Calm drive"}]}
        assert c.post("/api/top", json={**body, "items": body["items"][:1]}).status_code == 422
        r = c.post("/api/top", json=body)
        assert r.status_code == 200, r.text
        tid = r.json()["id"]
        p = wait_done(c, tid)
        assert p["status"] == "done", p
        out = p["output"]
        f = store.project_dir(tid) / "clips" / out["file"]
        info = ffprobe(f)
        v = next(s for s in info["streams"] if s["codec_type"] == "video")
        a = next(s for s in info["streams"] if s["codec_type"] == "audio")
        assert (v["width"], v["height"]) == (1080, 1920) and a["codec_name"] == "aac"
        assert 24 <= float(info["format"]["duration"]) <= 31  # three parts of up to 10 s
        assert out["posts"]["youtube"][0].endswith("#shorts")
        assert c.get(f"/api/projects/{tid}/clips/top.mp4?download=1").status_code == 200
        assert c.post(f"/api/projects/{tid}/retry").status_code == 200
        assert wait_done(c, tid)["status"] == "done"


def _fake_sig(n=200):
    import numpy as np
    z = lambda: np.zeros(n, dtype=np.float32)
    return {"t": np.arange(n, dtype=np.float32), "db": np.full(n, -30, np.float32), "loud": z(), "spike": z(),
            "speech": z(), "hype": z(), "scene": z(), "heat": None, "react": z()}


def test_streamer_focus_prefers_the_person_over_game_noise():
    """An explosion with nobody talking (40-60 s) vs. the streamer laughing and shouting (130-150 s)."""
    sig = _fake_sig()
    segs = []
    for k, t in enumerate(range(100, 170, 4)):
        segs.append({"start": t, "end": t + 3, "text": "no way bro that is insane!" if 128 <= t <= 150 else "okay so",
                     "words": [{"start": t + 0.5 * i, "end": t + 0.5 * i + 0.4, "word": w}
                               for i, w in enumerate("okay so".split())]})
    sig["db"][40:60] = -8.0     # the explosion is loud
    sig["db"][100:170] = -20.0  # talking
    sig["loud"][40:60] = 1.0
    sig["spike"][40:60] = 1.0
    sig["scene"][40:60] = 1.0
    sig["loud"][130:150] = 0.6
    sig["spike"][130:150] = 0.6
    sig["speech"][100:170] = 0.6
    sig["hype"][128:153] = 0.9
    sig["react"][130:150] = 0.8
    tr = {"segments": segs}
    best = analyze.pick_clips(sig, 0, 200, tr, 1, 15, 60, focus="streamer")[0]
    assert best["start"] >= 95, best
    game = analyze.pick_clips(sig, 0, 200, tr, 1, 15, 60, focus="action")[0]
    assert game["start"] < 60, game
    assert set(best["features"]) >= {"react", "hype", "speech"}


def test_ratings_teach_the_picker(monkeypatch, tmp_path):
    from app import learn
    assert learn.tune() is None
    liked = {"react": 0.9, "hype": 0.8, "speech": 0.7, "spike": 0.3, "loud": 0.3, "scene": 0.1}
    disliked = {"react": 0.0, "hype": 0.1, "speech": 0.1, "spike": 0.9, "loud": 0.9, "scene": 0.9}
    for i in range(3):
        learn.record("aaaaaaaaaaaa", i, 1, liked, "streamer")
        learn.record("bbbbbbbbbbbb", i, -1, disliked, "streamer")
    t = learn.tune()
    assert t["react"] > 1.5 and t["scene"] < 0.7
    w = analyze.weights(True, False, "streamer", t)
    assert abs(sum(w.values()) - 1) < 1e-6 and w["react"] > analyze.weights(True, False)["react"]
    learn.record("aaaaaaaaaaaa", 0, 0, None, "streamer")  # un-rate
    assert learn.summary()["ratings"] == 5


def test_youtube_description_and_intro_skip(sample, monkeypatch):
    from app import posts
    clip = {"quote": "No way! Bro he just stole our car!", "reasons": [], "start": 100.0, "end": 130.0,
            "duration": 30.0, "peak": 120.0, "offset": 3600}
    out = posts.build(clip, "No way bro he just stole our car", "GTA RP night", "Agent0", 1,
                      source_url="https://www.youtube.com/watch?v=abc")
    d = out["description"][0]
    assert "No way! Bro he just stole our car!" in d and "t=3700s" in d and "Agent0" in d and "#shorts" in d
    # A long video never gets a clip from its first 30 seconds.
    path, timings = sample
    long = path.parent / "long.mp4"
    if not long.exists():
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-stream_loop", "2", "-i", str(path), "-c", "copy",
                        str(long)], check=True)
    monkeypatch.setattr(worker, "_transcribe", no_model)
    pid = make_project(long, clips=4, skip_intro=30)
    worker.process(pid)
    p = store.get(pid)
    assert p["status"] == "done", p
    assert all(c["start"] >= 30 for c in p["clips"]) and any("intro" in n for n in p["notes"])


def test_transcribe_passes_decoded_audio_not_a_file(sample, monkeypatch, tmp_path):
    """faster-whisper must get samples decoded by FFmpeg, so its PyAV-based decoder is never used
    (newer PyAV releases removed an option it passes: 'unexpected keyword argument metadata_errors')."""
    import numpy as np

    from app import transcribe as tmod
    path, _ = sample
    seen = {}

    class FakeModel:
        def transcribe(self, audio, **kw):
            seen["audio"] = audio
            return iter([]), type("I", (), {"language": "en"})()

    monkeypatch.setattr(tmod, "_model", lambda name, d: FakeModel())
    out = tmod.transcribe(path, "fast", tmp_path, 80, 0, lambda p: None, lambda m: None)
    assert out["segments"] == []
    assert isinstance(seen["audio"], np.ndarray) and seen["audio"].dtype == np.float32
    assert 70 * 16000 < seen["audio"].size < 90 * 16000


def test_emoji_in_captions_become_colour_overlays(sample, tmp_path):
    from app.render import render, split_emoji
    words = [{"start": 0.2, "end": 1.0, "word": "BRO"}, {"start": 1.0, "end": 2.0, "word": "😭💀"},
             {"start": 2.0, "end": 3.0, "word": "no way🔥"}]
    clean, events = split_emoji(words, 4.0)
    assert [w["word"] for w in clean] == ["BRO", "no way"]
    assert [e[0] for e in events] == ["😭💀", "🔥"] and events[0][2] <= events[1][1]
    path, _ = sample
    out = tmp_path / "e.mp4"
    render(path, 40, 44, out, "vertical", "fit", words, 1920, 1080, True, "streamer")
    assert next(s for s in ffprobe(out)["streams"] if s["codec_type"] == "video")["height"] == 1920


def _json3_from(timings, offset=0.0):
    """YouTube's automatic-caption format (json3) for the sample's lines, word-timed like the real thing."""
    events = []
    for t in timings:
        words = t["text"].split()
        step = (t["end"] - t["start"]) / len(words)
        segs = [{"utf8": ("" if i == 0 else " ") + w, **({"tOffsetMs": int(i * step * 1000)} if i else {})}
                for i, w in enumerate(words)]
        events.append({"tStartMs": int((t["start"] + offset) * 1000), "dDurationMs": int((t["end"] - t["start"]) * 1000),
                       "segs": segs})
        events.append({"tStartMs": int((t["end"] + offset) * 1000), "dDurationMs": 10, "aAppend": 1,
                       "segs": [{"utf8": "\n"}]})
    return {"events": events}


def _caption_region(f, at, tmp_path, name):
    img = tmp_path / f"{name}.gray"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", f"{at:.2f}", "-i", str(f), "-frames:v", "1", "-vf",
                    "crop=1080:240:0:1180,scale=270:60,format=gray", "-f", "rawvideo", str(img)], check=True)
    return img.read_bytes()


def test_youtube_captions_are_used_first(sample, monkeypatch, tmp_path):
    """A link with YouTube captions: no speech model needed. Section starts at 1:00:00, captions are in
    the original video's time, so they must be shifted to line up."""
    from app import subs
    path, timings = sample
    import app.worker as w

    def fake_fetch(url, dest, on_progress, section):
        out = dest / "source.mp4"
        out.write_bytes(path.read_bytes())
        return {"path": out, "title": "Streamer reacts", "uploader": "Sample Streamer", "duration": 9000, "thumbnail": None,
                "webpage_url": url, "site": "Youtube", "heatmap": []}

    monkeypatch.setattr(w, "fetch", fake_fetch)
    monkeypatch.setattr(w, "_transcribe", lambda *a, **k: pytest.fail("speech model must not run"))
    monkeypatch.setattr(w.subs, "fetch_youtube",
                        lambda url: {**subs.from_json3(_json3_from(timings, 3600)), "source": "youtube-auto"})
    s = {**store.DEFAULT_SETTINGS, "clips": 2, "range_start": "1:00:00", "range_end": "1:02:00",
         "headline": "none", "zoom": False}
    p = store.create({"kind": "url", "url": "https://www.youtube.com/watch?v=test", "title": "x"}, s)
    w.process(p["id"])
    p = store.get(p["id"])
    assert p["status"] == "done", p
    assert p["caption_source"] == "youtube-auto" and "automatic captions" in p["notes"][0]
    best = p["clips"][0]
    assert best["start"] <= timings[5]["start"] <= best["end"]
    assert "stole our car" in (best["quote"] or "")
    words = w.clip_words(w._transcript(store.project_dir(p["id"])), best)
    assert "stole" in [x["word"] for x in words]
    k = next(x for x in words if x["word"] == "stole")
    real = timings[5]["start"] - best["start"]
    assert abs(k["start"] - real) < 2.5, (k, real)  # lined up with the real speech


def test_pasted_transcript_adds_captions(sample, monkeypatch, tmp_path):
    """Plan B: no captions and no speech model; the user pastes YouTube's 'Show transcript' text."""
    from fastapi.testclient import TestClient

    from app.main import app
    path, timings = sample
    monkeypatch.setattr(worker, "_transcribe", no_model)
    pid = make_project(path, clips=1, headline="none", zoom=False)
    worker.process(pid)
    p = store.get(pid)
    assert p["caption_source"] is None and not p["clips"][0].get("quote")
    before = tmp_path / "before.mp4"
    import shutil; shutil.copy(store.project_dir(pid) / "clips" / p["clips"][0]["file"], before)

    def stamp(t):
        return f"{int(t // 60)}:{int(t % 60):02d}"
    pasted = "\n".join(f"{stamp(t['start'])}\n{int(t['start'])} seconds\n{t['text']}" for t in timings)
    with TestClient(app) as c:
        assert c.post(f"/api/projects/{pid}/transcript", json={"text": "no times here at all"}).status_code == 400
        r = c.post(f"/api/projects/{pid}/transcript", json={"text": pasted})
        assert r.status_code == 200 and r.json()["lines"] == len(timings), r.text
        p = wait_done(c, pid)
        assert p["status"] == "done" and p["caption_source"] == "pasted" and p["has_pasted_transcript"]
        clip = p["clips"][0]
        assert clip["quote"] and any(clip["quote"].rstrip("…") in t["text"] for t in timings)
        assert "stole our car" in clip["caption_text"]
        at = timings[5]["start"] + 0.8 - clip["start"]
        after = store.project_dir(pid) / "clips" / clip["file"]
        a, b = _caption_region(before, at, tmp_path, "b"), _caption_region(after, at, tmp_path, "a")
        diff = sum(abs(x - y) for x, y in zip(a, b)) / len(a)
        assert diff > 4, f"captions should now be burned in (diff {diff:.1f})"
        assert c.delete(f"/api/projects/{pid}/transcript").status_code == 200
        assert not c.get(f"/api/projects/{pid}").json()["has_pasted_transcript"]


def test_headline_written_before_clipping_goes_on_every_clip(sample, monkeypatch):
    from fastapi.testclient import TestClient

    from app.main import app
    path, timings = sample
    monkeypatch.setattr(worker, "_transcribe", lambda *a, **k: fake_transcript(timings))
    pid = make_project(path, clips=2, headline="bar", headline_text="Streamer *loses it* 😭")
    worker.process(pid)
    clips = store.get(pid)["clips"]
    assert clips and all(c["style"]["headline"] == "Streamer *loses it* 😭" and c["style"]["headline_style"] == "bar"
                         for c in clips)
    with TestClient(app) as c:
        r = c.get("/api/preview/headline.png", params={"text": "Streamer *loses it* 😭", "style": "pop"})
        assert r.status_code == 200 and r.content[:4] == b"\x89PNG"
        assert c.get("/api/preview/headline.png", params={"text": "x", "style": "comic"}).status_code == 422
        bad = c.post("/api/projects", json={"url": "https://youtu.be/x", "settings": {"headline_text": "x" * 200}})
        assert bad.status_code == 422


# ---- several links + fast mode --------------------------------------------------------------------------

def _fake_youtube(monkeypatch, path, timings, calls):
    """Fakes yt-dlp for fast mode: the sound is the sample's audio, and each 'section' is cut from the sample
    0.4 s EARLIER than asked (as real downloads can be), which the sound matching must correct."""
    import app.worker as w

    def fake_audio(url, dest, on_progress, section):
        calls.append(("audio", url))
        out = dest / "audio.m4a"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(path), "-vn", "-c:a", "aac", str(out)], check=True)
        return {"path": out, "title": f"Video {url[-1]}", "uploader": "tester", "duration": 80, "thumbnail": None,
                "webpage_url": url, "site": "Youtube", "heatmap": []}

    def fake_section(url, dest, stem, start, end):
        calls.append(("section", round(start, 2), round(end, 2)))
        out = dest / f"{stem}.mp4"
        s0 = max(0.0, start - 0.4)
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", f"{s0:.3f}", "-t", f"{end - s0:.3f}", "-i", str(path),
                        "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", str(out)], check=True)
        return out

    def must_not(*a, **k):
        raise AssertionError("fast mode must not download the whole video or scan it for scene changes")

    monkeypatch.setattr(w, "fetch_audio", fake_audio)
    monkeypatch.setattr(w, "fetch_section", fake_section)
    monkeypatch.setattr(w, "fetch", must_not)
    monkeypatch.setattr(w.analyze, "scene_changes", must_not)
    monkeypatch.setattr(w.subs, "fetch_youtube", lambda url: None)


def test_fast_mode_downloads_only_sound_and_clip_pieces(sample, monkeypatch):
    from app.media import locate
    path, timings = sample
    calls, spoken = [], []
    _fake_youtube(monkeypatch, path, timings, calls)
    full = fake_transcript(timings)

    def fake_speech(audio, accuracy, models, duration, offset, *a):
        spoken.append((round(offset, 2), round(duration, 2)))  # only the clips should be transcribed
        segs = [g for g in full["segments"] if g["start"] >= offset and g["end"] <= offset + duration]
        return {"segments": segs, "language": "en"}

    monkeypatch.setattr(worker, "_transcribe", fake_speech)
    s = {**store.DEFAULT_SETTINGS, "clips": 2, "fast": True, "skip_intro": 0}
    p = store.create({"kind": "url", "url": "https://www.youtube.com/watch?v=a", "title": "x"}, s)
    worker.process(p["id"])
    p = store.get(p["id"])
    assert p["status"] == "done", p
    d = store.project_dir(p["id"])
    assert not list(d.glob("source.*")) and list(d.glob("audio.*"))
    assert [c[0] for c in calls].count("section") == 2
    assert len(spoken) == 2 and sum(dur for _, dur in spoken) < 80  # not the whole video
    assert p["caption_source"] == "speech" and any("Fast mode" in n for n in p["notes"])
    for c in p["clips"]:
        info = ffprobe(d / "clips" / c["file"])
        v = next(x for x in info["streams"] if x["codec_type"] == "video")
        assert (v["width"], v["height"]) == (1080, 1920)
        sec = c["section"]
        asked = max(0.0, c["start"] - worker.PAD)
        assert abs(sec["start"] - max(0.0, asked - 0.4)) < 0.05, (sec, asked)  # the early cut was found
        # The finished clip's sound sits exactly where the clip says it starts in the original.
        assert abs(locate(d / "clips" / c["file"], path, c["start"]) - c["start"]) < 0.06
        assert c["posts"]["youtube"]

    # Nudging a clip past its downloaded piece fetches a new piece; nudging inside it doesn't.
    c = p["clips"][0]
    n_sections = [x[0] for x in calls].count("section")
    worker.rerender(p["id"], c["n"], c["start"] + 1, c["end"] - 1)
    assert [x[0] for x in calls].count("section") == n_sections
    worker.rerender(p["id"], c["n"], max(0.0, c["start"] - 6), c["end"])
    assert [x[0] for x in calls].count("section") == n_sections + 1
    q = store.get(p["id"])
    assert q["status"] == "done" and len(list(d.glob("part_1_*"))) == 1  # the old piece was removed


def test_fast_mode_upload_skips_scene_scan_and_whole_video_speech(sample, monkeypatch):
    path, timings = sample
    spoken = []
    full = fake_transcript(timings)

    def fake_speech(audio, accuracy, models, duration, offset, *a):
        spoken.append(duration)
        return {"segments": [g for g in full["segments"] if offset <= g["start"] < offset + duration], "language": "en"}

    def must_not(*a, **k):
        raise AssertionError("fast mode must not scan for scene changes")

    monkeypatch.setattr(worker, "_transcribe", fake_speech)
    monkeypatch.setattr(worker.analyze, "scene_changes", must_not)
    pid = make_project(path, clips=2, fast=True, skip_intro=0)
    worker.process(pid)
    p = store.get(pid)
    assert p["status"] == "done", p
    assert len(p["clips"]) == 2 and all(c["file"] for c in p["clips"])
    assert len(spoken) == 2 and max(spoken) < 70


def test_batch_of_links(sample, monkeypatch):
    from fastapi.testclient import TestClient

    from app.main import app
    path, timings = sample
    calls = []
    _fake_youtube(monkeypatch, path, timings, calls)
    monkeypatch.setattr(worker, "_transcribe", lambda *a, **k: fake_transcript(timings))
    urls = [f"https://www.youtube.com/watch?v={c}" for c in "abc"]
    with TestClient(app) as c:
        too_many = c.post("/api/batch", json={"urls": urls * 2})
        assert too_many.status_code == 422
        bad = c.post("/api/batch", json={"urls": [urls[0], "not a link"]})
        assert bad.status_code == 400 and "Link 2" in bad.json()["detail"]
        r = c.post("/api/batch", json={"urls": urls + [urls[0]], "settings": {"skip_intro": 0}})  # duplicate dropped
        assert r.status_code == 200, r.text
        b = r.json()
        assert len(b["projects"]) == 3
        for pid in b["projects"]:
            assert wait_done(c, pid)["status"] == "done"
        got = c.get(f"/api/batch/{b['id']}").json()
        ps = got["projects"]
        assert [p["source"]["url"] for p in ps] == urls  # in the order they were pasted
        assert all(p["settings"]["fast"] and p["settings"]["clips"] == 3 for p in ps)
        counts = [len(p["clips"]) for p in ps]
        assert all(1 <= n <= 3 for n in counts), counts  # the 80 s sample may not hold 3 separate moments
        assert all(k["file"] for p in ps for k in p["clips"])
        z = c.get(f"/api/batch/{b['id']}/zip")
        assert z.status_code == 200
        import io
        import zipfile
        names = zipfile.ZipFile(io.BytesIO(z.content)).namelist()
        assert len(names) == sum(counts) and names[0].startswith("1_")
        assert c.get("/api/batch/000000000000").status_code == 404


# ---------- marathon, part series, platforms, upload kit ----------

def _long_signals(seed):
    from tests.sample import fake_long
    tr, db = fake_long(seed=seed)
    return tr, db, analyze.build_signals(db, 0, tr, [], None)


def _inside_a_line(tr, t):
    return any(s["start"] + 0.05 < t < s["end"] - 0.05 for s in tr["segments"])


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_marathon_clips_are_long_capped_and_never_cut_mid_sentence(seed):
    tr, db, sig = _long_signals(seed)
    yt = analyze.pick_marathon(sig, 30, len(db), tr, 3, max_len=180)
    assert yt
    for c in yt:
        assert 60 <= c["duration"] <= 180, c
        assert c["start"] >= 30 and c["kind"] == "marathon"
        assert not _inside_a_line(tr, c["start"]) and not _inside_a_line(tr, c["end"])
    assert [c["score"] for c in yt] == sorted([c["score"] for c in yt], reverse=True)
    for a in yt:  # separate clips don't overlap
        for b in yt:
            assert a is b or a["end"] <= b["start"] or b["end"] <= a["start"]
    tt = analyze.pick_marathon(sig, 30, len(db), tr, 3, max_len=240)
    assert all(60 <= c["duration"] <= 240 for c in tt)


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_series_parts_are_back_to_back_and_in_story_order(seed):
    tr, db, sig = _long_signals(seed)
    parts = analyze.pick_series(sig, 30, len(db), tr, parts=0, part_len="normal")
    assert 3 <= len(parts) <= 5
    for i, c in enumerate(parts, 1):
        assert c["part"] == i and c["parts"] == len(parts) and c["kind"] == "series"
        assert 40 <= c["duration"] <= 110, c
        assert not _inside_a_line(tr, c["start"]) and not _inside_a_line(tr, c["end"])
    for a, b in zip(parts, parts[1:]):
        # The next part picks up where the last one stopped: nothing said in between is left out
        # (a silent stretch between parts may be skipped).
        assert b["start"] >= a["end"]
        assert not any(a["end"] < sg["start"] < b["start"] - 0.3 for sg in tr["segments"]), (a, b)
    four = analyze.pick_series(sig, 30, len(db), tr, parts=4, part_len="short")
    assert len(four) == 4 and all(c["duration"] <= 90 for c in four)


def test_post_text_numbers_parts_and_follows_the_platform():
    from app import posts

    def mk(platform, dur, part=None, parts=None):
        clip = {"quote": "no way bro he stole the car", "reasons": ["Big reaction"], "start": 100.0,
                "end": 100.0 + dur, "peak": 110.0, "duration": dur}
        if part:
            clip.update(part=part, parts=parts)
        return posts.build(clip, "no way bro he stole the car", "Streamer reacts", "Sample Streamer", 1,
                           "https://www.youtube.com/watch?v=abc", platform=platform)
    p2 = mk("tiktok", 70, 2, 3)
    assert "(Part 2)" in p2["youtube"][0]
    assert p2["tiktok"][0].startswith("Part 2") and "on my page 👉" in p2["tiktok"][0] and "#part2" in p2["tiktok"][0]
    assert p2["description"][0].startswith("Part 2 of 3") and "next Short" in p2["description"][0]
    last = mk("youtube", 70, 3, 3)
    assert "(Final Part)" in last["youtube"][0] and all("#shorts" in t for t in last["youtube"])
    assert all("#shorts" not in t for t in mk("tiktok", 200)["youtube"])
    assert posts.next_part_line(1, 3, "youtube") == "Part 2 in the next Short 👉"
    assert posts.next_part_line(3, 3, "tiktok") is None


def _rgb(f, at, crop, tmp_path, name):
    import numpy as np
    img = tmp_path / f"{name}.rgb"
    w, h, x, y = crop
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", f"{at:.2f}", "-i", str(f), "-frames:v", "1", "-vf",
                    f"crop={w}:{h}:{x}:{y},format=rgb24", "-f", "rawvideo", str(img)], check=True)
    return np.frombuffer(img.read_bytes(), np.uint8).reshape(h, w, 3).astype(int)


def test_part_label_and_next_part_card_are_drawn(sample, tmp_path):
    from app import media
    from app.render import render
    path, _ = sample
    m = media.probe(path)
    kw = dict(fmt="vertical", layout="fit", words=[], src_w=m["width"], src_h=m["height"], has_audio=True)
    plain, part = tmp_path / "plain.mp4", tmp_path / "part.mp4"
    render(path, 10, 30, plain, **kw)
    dur = render(path, 10, 30, part, **kw, part_label="Part 1 🎬", end_card="Part 2 on my page 👉")
    label = (1080, 110, 0, 140)
    diff = abs(_rgb(part, 3, label, tmp_path, "a") - _rgb(plain, 3, label, tmp_path, "b")).mean()
    assert diff > 15, diff  # the white 'Part 1' pill is there the whole time
    mid = (1080, 300, 0, 810)
    changed = lambda at: (abs(_rgb(part, at, mid, tmp_path, "c") - _rgb(plain, at, mid, tmp_path, "d")).sum(2)  # noqa: E731
                          > 60).mean()
    assert changed(dur - 0.6) > 0.08, changed(dur - 0.6)  # 'Part 2 on my page 👉' at the end
    assert changed(3) < 0.01                                 # and not before


def test_3d_emoji_are_used_with_a_fallback(tmp_path):
    from app import overlays
    assert overlays.EMOJI3D.is_dir() and len(list(overlays.EMOJI3D.glob("*.png"))) > 150
    assert (overlays.EMOJI3D / "LICENSE").exists()
    assert overlays.emoji_key("😭") and (overlays.EMOJI3D / f"{overlays.emoji_key('😭')}.png").exists()
    for e in ("😭", "👍🏽", "🫠", "🏁"):  # bundled, a skin tone (falls back to the base emoji), maybe missing
        im = overlays.emoji_image(e, 120)
        assert im is not None and im.size[1] >= 100, e
    w, h = overlays.pill_png("Final Part 🏁", tmp_path / "p.png")
    assert w > h > 40


def test_series_marathon_and_upload_kit_end_to_end(sample, monkeypatch, tmp_path):
    import io
    import zipfile

    from fastapi.testclient import TestClient

    from app.main import app
    path, timings = sample
    monkeypatch.setattr(worker, "_transcribe", lambda *a, **k: fake_transcript(timings))
    # A Part series for TikTok from the 80-second sample: 2+ short parts, back to back, labelled.
    pid = make_project(path, mode="series", platform="tiktok", part_len="short", skip_intro=0, clips=0)
    worker.process(pid)
    p = store.get(pid)
    assert p["status"] == "done", p.get("error")
    parts = sorted(p["clips"], key=lambda c: c["part"])
    assert len(parts) >= 2 and [c["part"] for c in parts] == list(range(1, len(parts) + 1))
    assert parts[0]["style"]["part_label"].startswith("Part 1") and parts[-1]["style"]["part_label"] == "Final Part 🏁"
    assert parts[0]["style"]["end_card"].endswith("on my page 👉") and not parts[-1]["style"].get("end_card")
    assert "#part1" in parts[0]["posts"]["tiktok"][0]
    for c in parts:
        info = ffprobe(store.project_dir(pid) / "clips" / c["file"])
        v = next(s for s in info["streams"] if s["codec_type"] == "video")
        assert (v["width"], v["height"], v["codec_name"]) == (1080, 1920, "h264")

    # A YouTube marathon: one long clip with the cold open in front.
    mid = make_project(path, mode="marathon", platform="youtube", skip_intro=0, clips=1)
    worker.process(mid)
    m = store.get(mid)
    assert m["status"] == "done", m.get("error")
    [mc] = m["clips"]
    assert mc["duration"] >= 40 and mc["style"]["cold_open"] and mc.get("cold_open")
    real = float(ffprobe(store.project_dir(mid) / "clips" / mc["file"])["format"]["duration"])
    assert real <= 180 and abs(real - mc["final_duration"]) < 0.5, (real, mc)  # final length includes the cold open
    assert 2.0 <= mc["cold_open"] <= 3.0

    with TestClient(app) as c:
        # YouTube mode won't make anything longer than a Short
        bad = c.post("/api/projects", json={"url": "https://youtu.be/x", "settings": {"platform": "youtube", "max_len": 240}})
        assert bad.status_code == 422 and "180" in bad.text
        ok = c.post("/api/projects", json={"url": "https://youtu.be/x", "settings": {"platform": "tiktok", "max_len": 240,
                                                                                    "clips": 1}})
        assert ok.status_code == 200
        c.delete(f"/api/projects/{ok.json()['id']}")

        k = c.get(f"/api/projects/{pid}/kit").json()
        assert k["title"] and not k["custom"] and len(k["clips"]) == len(parts)
        assert [x["file"] for x in k["clips"]][:2] == ["01 Part 1.mp4", "02 Part 2.mp4" if len(parts) > 2 else "02 Final Part.mp4"]
        assert k["clips"][0]["when"] == "Post first"
        r = c.put(f"/api/projects/{pid}/kit", json={"title": "Streamer can't stop laughing 😭", "description": "Credit: Streamer",
                                                    "caption": "he lost it 💀 #streamer"})
        assert r.status_code == 200 and r.json()["custom"]
        k = r.json()["clips"]
        assert k[0]["title"].startswith("Streamer can't stop laughing 😭 (Part 1)")
        assert k[-1]["title"].startswith("Streamer can't stop laughing 😭 (Final Part)")
        assert all("#shorts" not in x["title"] for x in k)  # TikTok mode
        assert k[0]["caption"].startswith("Part 1") and "he lost it 💀 #streamer" in k[0]["caption"]
        z = c.get(f"/api/projects/{pid}/kit.zip")
        assert z.status_code == 200
        zf = zipfile.ZipFile(io.BytesIO(z.content))
        names = zf.namelist()
        assert names[0] == "01 Part 1.mp4" and "POST-THIS.html" in names and "captions.txt" in names
        assert len([n for n in names if n.endswith(".mp4")]) == len(parts)
        page = zf.read("POST-THIS.html").decode()
        assert "Streamer can&#x27;t stop laughing" in page and "Copy" in page and "01 Part 1.mp4" in page
        assert "he lost it 💀 #streamer" in zf.read("captions.txt").decode()
        assert c.delete(f"/api/projects/{pid}/kit").json()["custom"] is False
        assert c.get(f"/api/projects/{mid}/kit").json()["clips"][0]["file"] == "01 Clip 1.mp4"
        empty = make_project(path)
        assert c.get(f"/api/projects/{empty}/kit.zip").status_code == 409


def test_batch_clip_count_follows_the_clip_type(monkeypatch):
    from fastapi.testclient import TestClient

    from app.main import app
    monkeypatch.setattr(worker, "submit", lambda *a, **k: None)
    urls = ["https://www.youtube.com/watch?v=a", "https://www.youtube.com/watch?v=b"]
    with TestClient(app) as c:
        for mode, want in (("moments", 3), ("marathon", 1), ("series", 1)):
            b = c.post("/api/batch", json={"urls": urls, "settings": {"mode": mode, "platform": "tiktok"}}).json()
            ps = [c.get(f"/api/projects/{pid}").json() for pid in b["projects"]]
            assert all(p["settings"]["clips"] == want and p["settings"]["mode"] == mode and p["settings"]["fast"]
                       for p in ps), mode
        assert c.post("/api/batch", json={"urls": urls, "settings": {"mode": "series", "parts": 1}}).status_code == 422


# ---------- automatic clean-up ----------

def _project_with_files(kind="url", status="done", age_h=0.0, source_mb=1, **extra):
    from app import cleanup  # noqa: F401
    src = {"kind": kind, "title": "t", **({"url": "https://youtu.be/x"} if kind == "url" else {"filename": "a.mp4"}), **extra}
    p = store.create(src, dict(store.DEFAULT_SETTINGS))
    d = store.project_dir(p["id"])
    (d / "source.mp4").write_bytes(b"\0" * source_mb * 1024 * 1024)
    (d / "audio.m4a").write_bytes(b"\0" * 1000)
    (d / "clips" / "clip_1.mp4").write_bytes(b"\0" * 5000)
    store.update(p["id"], status=status, clips=[{"n": 1, "file": "clip_1.mp4", "start": 0.0, "end": 20.0, "duration": 20.0}])
    t = time.time() - age_h * 3600
    os.utime(d / "project.json", (t, t))
    p = json.loads((d / "project.json").read_text())
    p["created"] = t
    (d / "project.json").write_text(json.dumps(p))
    os.utime(d / "project.json", (t, t))
    return p["id"]


def test_cleanup_removes_old_downloads_and_old_videos_but_never_busy_ones(monkeypatch):
    from app import cleanup
    cleanup.save_settings({"enabled": True, "keep_downloads_h": 24, "delete_after_days": 14, "max_gb": 0})
    fresh = _project_with_files(age_h=1)
    day_old = _project_with_files(age_h=30)
    upload_old = _project_with_files(kind="upload", age_h=30)
    ancient = _project_with_files(age_h=24 * 20)
    busy = _project_with_files(status="rendering", age_h=24 * 20)
    r = cleanup.run("test")
    d = store.project_dir
    assert (d(fresh) / "source.mp4").exists()                       # too new
    assert not (d(day_old) / "source.mp4").exists()                 # download gone after a day...
    assert (d(day_old) / "clips" / "clip_1.mp4").exists() and (d(day_old) / "audio.m4a").exists()  # ...clips kept
    assert (d(upload_old) / "source.mp4").exists()                  # an upload can't be fetched again: kept
    assert not d(ancient).exists()                                  # older than 14 days: removed
    assert (d(busy) / "source.mp4").exists()                        # being worked on: never touched
    assert r["removed_videos"] == 1 and r["removed_downloads"] == 2 and r["freed"] > 2 * 1024 * 1024
    assert cleanup.expires_at(store.get(fresh)) > time.time() + 13 * 86400
    assert cleanup.expires_at(store.get(busy)) is None
    cleanup.save_settings({"enabled": False})
    assert cleanup.run("test")["skipped"] and cleanup.expires_at(store.get(fresh)) is None


def test_cleanup_frees_space_when_over_the_limit(monkeypatch):
    from app import cleanup
    cleanup.save_settings({"enabled": True, "keep_downloads_h": 168, "delete_after_days": 0, "max_gb": 5})
    monkeypatch.setattr(cleanup, "GB", 1024 * 1024)  # pretend 1 "GB" is 1 MB so the test stays small
    monkeypatch.setattr(cleanup, "MIN_FREE_GB", 0)
    old_upload = _project_with_files(kind="upload", age_h=50, source_mb=2)
    old_link = _project_with_files(age_h=40, source_mb=2)
    mid = _project_with_files(age_h=30, source_mb=2)
    new = _project_with_files(age_h=1, source_mb=2)
    assert cleanup.usage()["total"] > 5 * 1024 * 1024
    r = cleanup.run("test")
    d = store.project_dir
    assert cleanup.usage()["total"] <= 5 * 1024 * 1024, cleanup.usage()
    assert not (d(old_link) / "source.mp4").exists()   # downloads go first, oldest first
    assert (d(old_upload) / "source.mp4").exists()     # uploads only if that wasn't enough
    assert d(new).exists() and d(mid).exists()          # no whole video had to go
    assert r["removed_videos"] == 0


def test_storage_api(monkeypatch):
    from fastapi.testclient import TestClient

    from app.main import app
    with TestClient(app) as c:
        s = c.get("/api/storage").json()
        assert s["settings"]["enabled"] and s["usage"]["free"] > 0
        r = c.put("/api/storage", json={"keep_downloads_h": 1, "max_gb": 10})
        assert r.status_code == 200 and r.json()["settings"]["keep_downloads_h"] == 1
        assert c.put("/api/storage", json={"max_gb": 7}).status_code == 422
        pid = _project_with_files(age_h=2)
        r = c.post("/api/storage/clean").json()
        assert r["result"]["removed_downloads"] == 1 and not (store.project_dir(pid) / "source.mp4").exists()
        assert c.get(f"/api/projects/{pid}").json()["expires_at"]


def test_cleanup_last_resort_removes_oldest_videos_but_keeps_the_newest(monkeypatch):
    from app import cleanup
    cleanup.save_settings({"enabled": True, "keep_downloads_h": 168, "delete_after_days": 0, "max_gb": 5})
    monkeypatch.setattr(cleanup, "GB", 64 * 1024)  # 5 "GB" = 320 KB: smaller than all the clips together
    monkeypatch.setattr(cleanup, "MIN_FREE_GB", 0)
    ids = [_project_with_files(age_h=h, source_mb=1) for h in (50, 40, 30, 20)]
    for pid in ids:  # big clips that can't be re-downloaded
        (store.project_dir(pid) / "clips" / "clip_1.mp4").write_bytes(b"\0" * 200 * 1024)
    r = cleanup.run("test")
    alive = [store.project_dir(pid).exists() for pid in ids]
    assert alive[-1] and not alive[0] and r["removed_videos"] >= 1, alive
    assert cleanup.usage()["total"] <= 5 * 64 * 1024 or alive == [False, False, False, True]


# ---------- server hardening ----------

def test_links_are_limited_to_youtube_and_twitch(monkeypatch):
    from app.download import DownloadError, validate_url
    for ok in ("https://www.youtube.com/watch?v=a", "https://youtu.be/a", "https://m.youtube.com/shorts/a",
               "https://www.twitch.tv/videos/123", "https://clips.twitch.tv/x"):
        assert validate_url(ok) == ok
    for bad in ("http://169.254.169.254/latest/meta-data", "http://localhost:8000/api/health", "https://evil.com/youtube.com",
                "https://youtube.com.evil.com/x", "file:///etc/passwd"):
        with pytest.raises(DownloadError):
            validate_url(bad)
    monkeypatch.setenv("LINK_HOSTS", "vimeo.com")
    assert validate_url("https://vimeo.com/1")
    monkeypatch.setenv("ALLOW_ANY_LINK", "1")
    assert validate_url("https://example.org/v.mp4")
    monkeypatch.setenv("DISABLE_LINKS", "1")   # uploads-only servers (public demos)
    with pytest.raises(DownloadError, match="turned off"):
        validate_url("https://www.youtube.com/watch?v=a")


def test_other_websites_cannot_send_requests(monkeypatch):
    from fastapi.testclient import TestClient

    from app.main import app
    with TestClient(app) as c:
        r = c.post("/api/storage/clean", headers={"Origin": "https://evil.example"})
        assert r.status_code == 403
        assert c.post("/api/storage/clean", headers={"Origin": "http://testserver"}).status_code == 200
        assert c.post("/api/storage/clean").status_code == 200  # no Origin header (e.g. curl): allowed
        assert c.get("/api/projects", headers={"Origin": "https://evil.example"}).status_code == 200  # reads: no change


def test_optional_password_and_upload_limit(sample, monkeypatch):
    import base64

    from fastapi.testclient import TestClient

    from app import main
    monkeypatch.setattr(main, "APP_PASSWORD", "s3cret-demo")
    monkeypatch.setattr(main, "MAX_UPLOAD_MB", 1)
    monkeypatch.setattr(worker, "submit", lambda *a, **k: None)
    auth = {"Authorization": "Basic " + base64.b64encode(b"clipdistrict:s3cret-demo").decode()}
    wrong = {"Authorization": "Basic " + base64.b64encode(b"clipdistrict:nope").decode()}
    with TestClient(main.app) as c:
        assert c.get("/api/health").status_code == 200           # health checks still work
        r = c.get("/", follow_redirects=False)                    # the app page sends you to the sign-in screen
        assert r.status_code == 303 and r.headers["location"] == "/login"
        assert "www-authenticate" not in r.headers               # no browser pop-up
        assert c.get("/api/projects", headers=wrong).status_code == 401
        assert c.get("/api/projects", headers=auth).status_code == 200
        path, _ = sample
        r = c.post("/api/projects/upload", headers=auth, files={"file": ("big.mp4", b"\0" * (2 * 1024 * 1024))})
        assert r.status_code == 413
        assert c.get("/api/projects", headers=auth).json() == []  # nothing half-saved
        r = c.post("/api/projects/upload", headers=auth, files={"file": ("small.mp4", b"\0" * 1000)})
        assert r.status_code == 200


def test_owner_sign_in_screen(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient

    from app import auth, main
    monkeypatch.setattr(main, "APP_PASSWORD", "Owner-Pass!9")
    monkeypatch.setattr(auth, "_fails", {})
    with TestClient(main.app) as c:
        page = c.get("/login")
        assert page.status_code == 200 and "Owner sign-in" in page.text
        assert "Owner-Pass" not in page.text                     # the password is never sent to the browser
        assert c.get("/css/app.css", follow_redirects=False).status_code == 303
        assert c.get("/js/main.js", follow_redirects=False).status_code == 303
        # Only the sign-in screen's own logo and fonts load before signing in.
        assert c.get("/logo.svg").status_code == 200 and c.get("/fonts/geist.woff2").status_code == 200
        assert c.get("/fonts/Geist-OFL.txt", follow_redirects=False).status_code == 303
        assert c.get("/api/projects").status_code == 401
        assert c.post("/api/login", json={"password": "wrong"}).status_code == 401
        r = c.post("/api/login", json={"password": "Owner-Pass!9"})
        assert r.status_code == 200
        cookie = r.headers["set-cookie"]
        assert "HttpOnly" in cookie and "SameSite=strict" in cookie and "Owner-Pass" not in cookie
        assert c.get("/api/projects").status_code == 200        # signed in by the cookie
        assert c.get("/").status_code == 200 and "ClipDistrict" in c.get("/").text
        assert c.get("/api/session").json() == {"locked": True}
        # A changed password signs every browser out.
        monkeypatch.setattr(main, "APP_PASSWORD", "New-Pass!1")
        assert c.get("/api/projects").status_code == 401
        monkeypatch.setattr(main, "APP_PASSWORD", "Owner-Pass!9")
        assert c.get("/api/projects").status_code == 200
        c.post("/api/logout")
        assert c.get("/api/projects").status_code == 401
        # Forged or expired cookies don't work.
        c.cookies.set(auth.COOKIE, "9999999999.deadbeef")
        assert c.get("/api/projects").status_code == 401
        c.cookies.set(auth.COOKIE, auth.make_token("Owner-Pass!9", now=0))
        assert c.get("/api/projects").status_code == 401
        # Guessing is slowed down: after 5 wrong passwords, even the right one waits.
        c.cookies.clear()
        for _ in range(5):
            assert c.post("/api/login", json={"password": "guess"}).status_code == 401
        assert c.post("/api/login", json={"password": "Owner-Pass!9"}).status_code == 429


def test_no_password_means_no_sign_in(monkeypatch):
    from fastapi.testclient import TestClient

    from app import main
    monkeypatch.setattr(main, "APP_PASSWORD", "")
    with TestClient(main.app) as c:
        assert c.get("/api/projects").status_code == 200
        assert c.get("/login", follow_redirects=False).headers["location"] == "/"
        assert c.get("/api/session").json() == {"locked": False}


def test_editor_can_save_a_long_clip(sample, monkeypatch):
    """The editor sends cold_open and cut_pauses="gentle" for long clips. Both must reach the renderer."""
    from fastapi.testclient import TestClient

    from app import main
    monkeypatch.setattr(main, "APP_PASSWORD", "")
    sent = {}
    monkeypatch.setattr(main.worker, "submit", lambda kind, pid, **kw: sent.update(kw))
    with TestClient(main.app) as c:
        pid = make_project(sample[0], mode="marathon")
        store.update(pid, status="done", clips=[{"n": 1, "start": 0.0, "end": 45.0, "score": 80, "duration": 45.0}])
        r = c.post(f"/api/projects/{pid}/clips/1/adjust", json={"style": {"cut_pauses": "gentle", "cold_open": False}})
        assert r.status_code == 200, r.text
    assert sent["style"] == {"cut_pauses": "gentle", "cold_open": False}


def test_interface_files_are_complete_and_never_go_stale(monkeypatch):
    import re

    from fastapi.testclient import TestClient

    from app import main
    from app.render import STYLES
    monkeypatch.setattr(main, "APP_PASSWORD", "")
    with TestClient(main.app) as c:
        page = c.get("/")
        assert page.headers["cache-control"] == "no-cache"
        for path in re.findall(r'(?:src|href)="(/[^"]+)"', page.text):
            assert c.get(path).status_code == 200, path
        js = {f.name: f.read_text() for f in (main.STATIC / "js").glob("*.js")}
        for name, text in js.items():
            for dep in re.findall(r'from "\./([\w.]+)"', text):
                assert dep in js, f"{name} imports {dep}"
            for icon in re.findall(r'icon\("([\w-]+)"\)', text):
                assert f'id="i-{icon}"' in page.text, f"{name} uses the icon {icon}"
        for style in STYLES:  # every caption style has a picture in the picker
            assert c.get(f"/img/captions/{style}.webp").status_code == 200
