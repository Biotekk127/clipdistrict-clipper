"""Long videos without captions (Twitch VODs): memory stays flat, and only the promising parts are listened to."""
import numpy as np
import pytest

from app import analyze, store, transcribe, worker
from tests.test_clipper import fake_transcript, make_project, sample  # noqa: F401


def _signals(minutes, moments):
    db = np.full(minutes * 60, -32.0, dtype=np.float32) + np.random.default_rng(1).normal(0, 1.5, minutes * 60)
    for m in moments:
        db[m: m + 6] = -8
    return analyze.build_signals(db.astype(np.float32), 0.0, None, [], None)


def test_speech_is_heard_in_pieces_with_nothing_lost_or_repeated(monkeypatch, tmp_path):
    """Each second of fake sound is a beep with silence after it; the fake model hears one word per beep."""
    total = 760
    sound = np.zeros(total * 16000, dtype=np.float32)
    for s in range(total):
        sound[s * 16000 + 1600: s * 16000 + 11200] = 0.5
    sizes, langs = [], []

    def load(path, start=0.0, length=None):
        a = round(start * 16000)
        return sound[a: a + round(length * 16000)]

    class Model:
        def transcribe(self, audio, language=None, **kw):
            sizes.append(len(audio) / 16000), langs.append(language)
            on = np.flatnonzero((audio[1:] > 0) & (audio[:-1] == 0)) / 16000
            off = np.flatnonzero((audio[1:] == 0) & (audio[:-1] > 0)) / 16000
            assert len(on) == len(off)  # no beep is cut in half
            W = type("W", (), {})
            segs = []
            for a, b in zip(on, off):
                w = W(); w.start, w.end, w.word = a, b, " hi"
                g = W(); g.start, g.end, g.text, g.words = a, b, " hi", [w]
                segs.append(g)
            i = W(); i.language, i.language_probability = "en", 0.9
            return iter(segs), i

    monkeypatch.setattr(transcribe, "load_audio", load)
    monkeypatch.setattr(transcribe, "_model", lambda *a: Model())
    seen = []
    tr = transcribe.transcribe(tmp_path / "x", "fast", tmp_path, total, 100.0, seen.append, lambda m: None)
    starts = [g["words"][0]["start"] for g in tr["segments"]]
    assert starts == pytest.approx([100.1 + s for s in range(total)], abs=0.01)
    assert len(sizes) == 3 and max(sizes) <= transcribe.PIECE + transcribe.SLACK
    assert langs == [None, "en", "en"] and seen == sorted(seen) and seen[-1] == 1.0


def test_listens_to_the_big_moments_and_a_bit_of_every_hour():
    moments = [1500, 1900, 9000, 14000]
    spans = analyze.listen_spans(_signals(300, moments), 0.0, 18000.0, 100.0, 1800.0)
    for m in moments:
        assert any(a <= m - 20 and m + 15 <= b for a, b in spans), m
    assert sum(b - a for a, b in spans) <= 1800 + 30 * len(spans)
    assert all(any(h * 3600 <= a < (h + 1) * 3600 for a, _ in spans) for h in range(5))
    assert all(b[0] - a[1] >= 30 for a, b in zip(spans, spans[1:]))


@pytest.mark.parametrize("mode", ["moments", "marathon", "series"])
def test_clips_never_stretch_over_parts_that_were_not_heard(mode):
    sig = _signals(240, [2000, 6000, 11000])
    spans = analyze.listen_spans(sig, 0.0, 14400.0, *worker.LISTEN[mode])
    segs = []
    for a, b in spans:
        t = a + 1
        while t + 4 < b:
            segs.append({"start": t, "end": t + 3, "text": "no way he did that.",
                         "words": [{"start": t + k * 0.6, "end": t + k * 0.6 + 0.5, "word": w}
                                   for k, w in enumerate("no way he did that.".split())]})
            t += 4
    tr = {"segments": segs, "heard": spans}
    sig = analyze.build_signals(sig["db"], 0.0, tr, [], None)
    picks = {"moments": lambda: analyze.pick_clips(sig, 0, 14400, tr, 5, 15, 60),
             "marathon": lambda: analyze.pick_marathon(sig, 0, 14400, tr, 3),
             "series": lambda: analyze.pick_series(sig, 0, 14400, tr)}[mode]()
    assert picks
    for c in picks:
        assert c["end"] - c["start"] <= 181
        assert any(a - 1 <= c["start"] and c["end"] <= b + 1 for a, b in spans), c


@pytest.mark.parametrize("fast", [False, True])
def test_long_twitch_vod_is_listened_to_before_picking(sample, monkeypatch, fast):  # noqa: F811
    path, timings = sample
    full, heard = fake_transcript(timings), []

    def speech(audio, accuracy, models, duration, offset, *a):
        heard.append(duration)
        return {"segments": [g for g in full["segments"] if offset <= g["start"] < offset + duration], "language": "en"}

    monkeypatch.setattr(worker, "_transcribe", speech)
    monkeypatch.setattr(worker, "LONG", 60)
    monkeypatch.setitem(worker.LISTEN, "moments", (30.0, 30.0))
    monkeypatch.setattr(worker.subs, "fetch_youtube", lambda u: pytest.fail("Twitch has no captions to fetch"))
    pid = make_project(path, clips=1, fast=fast, skip_intro=0, max_len=18, min_len=6)
    p = store.get(pid)
    store.update(pid, source={**p["source"], "url": "https://www.twitch.tv/videos/1"})
    worker.process(pid)
    p = store.get(pid)
    assert p["status"] == "done" and p["caption_source"] == "speech", p["notes"]
    assert any("most promising" in n for n in p["notes"])
    assert "just stole our car" in " ".join(w["word"] for w in worker.clip_words(worker._transcript(store.project_dir(pid)), p["clips"][0]))


def test_no_listening_makes_clips_without_captions(sample, monkeypatch):  # noqa: F811
    monkeypatch.setattr(worker, "_transcribe", lambda *a, **k: pytest.fail("must not listen"))
    pid = make_project(sample[0], clips=1, listen="off", skip_intro=0)
    worker.process(pid)
    p = store.get(pid)
    assert p["status"] == "done" and p["caption_source"] is None
    assert any("was off" in n for n in p["notes"])


def test_captions_are_only_asked_for_on_youtube():
    assert worker._is_youtube("https://youtu.be/a") and worker._is_youtube("https://m.youtube.com/watch?v=a")
    assert not worker._is_youtube("https://www.twitch.tv/videos/1")


@pytest.mark.parametrize("kind", ["mpegts", "fmp4"])
def test_part_of_a_twitch_vod_starts_exactly_where_asked(sample, monkeypatch, tmp_path, kind):  # noqa: F811
    """Both kinds of Twitch playlist, including one whose sound Twitch has muted for copyright."""
    import subprocess

    from app import download
    from app.media import locate, probe
    ext = "ts" if kind == "mpegts" else "mp4"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(sample[0]), "-c:v", "libx264", "-preset", "ultrafast",
                    "-g", "20", "-c:a", "aac", "-f", "hls", "-hls_time", "10", "-hls_playlist_type", "vod",
                    "-hls_segment_type", kind, "-hls_fmp4_init_filename", "init.mp4",
                    "-hls_segment_filename", str(tmp_path / f"%d.{ext}"), str(tmp_path / "index.m3u8")], check=True)
    text = (tmp_path / "index.m3u8").read_text().replace(f"\n4.{ext}", f"\n4-unmuted.{ext}")
    (tmp_path / "index.m3u8").write_text(text)
    (tmp_path / f"4.{ext}").rename(tmp_path / f"4-muted.{ext}")
    got = []

    class Ydl:
        def urlopen(self, url):
            got.append(url.rsplit("/", 1)[1])
            return (tmp_path / got[-1]).open("rb")

    out = tmp_path / "part.mp4"
    download._twitch_part(Ydl(), {"url": "https://x/v/index.m3u8"}, out, 33.0, 52.0, True, None)
    assert abs(probe(out)["duration"] - 19) < 0.3
    assert abs(locate(out, sample[0], 33.0) - 33.0) < 0.08
    assert f"0.{ext}" not in got and f"4-muted.{ext}" in got and not list(tmp_path.glob("*.raw"))
    with pytest.raises(download.DownloadError, match="after the end"):
        download._twitch_part(Ydl(), {"url": "https://x/v/index.m3u8"}, out, 9000, 9010, True, None)
