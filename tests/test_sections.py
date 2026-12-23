"""Twitch VODs sorted into gaming, reacting and chatting. The picture model itself is replaced by made-up answers."""
import numpy as np
import pytest

from app import analyze, sections, store, worker
from tests.test_clipper import make_project, sample  # noqa: F401

TWITCH = "https://www.twitch.tv/videos/1"
WORDS = np.load(sections.WORDS)


def _seen(plan, step=30.0):
    """Pictures that match the descriptions of each kind: plan is [(kind, minutes)]. The room stays still, except out."""
    rng = np.random.default_rng(3)
    room = {k: rng.random(2304) for k in sections.KINDS}
    average = np.mean([WORDS[k].astype(np.float32).mean(0) for k in sections.KINDS], 0)
    base = rng.normal(0, 1, 768)
    base /= np.linalg.norm(base)  # what all pictures share; the kinds differ by a few points, as in real streams
    seen, lines = [], []
    for kind, minutes in plan:
        for _ in range(int(minutes * 60 / step)):
            e = WORDS[kind].astype(np.float32).mean(0) - average
            e = base + 0.07 * e / np.linalg.norm(e) + rng.normal(0, 0.0005, 768)
            seen.append(e / np.linalg.norm(e))
            lines.append(rng.random(2304) if kind == "irl" else room[kind] + rng.normal(0, 0.1, 2304))
    times = np.arange(len(seen)) * step + 5
    return times, np.array(seen, np.float32), np.array(lines, np.float32)


def test_a_stream_is_sorted_into_what_was_going_on():
    plan = [("chat", 40), ("react", 60), ("game", 50), ("chat", 20), ("irl", 40)]
    times, seen, lines = _seen(plan)
    chapters = [{"start": 0, "end": 6000, "title": "Just Chatting"}, {"start": 6000, "end": 9000, "title": "Chess"},
                {"start": 9000, "end": 12600, "title": "Just Chatting"}]
    odd = 60  # one picture of a game in the middle of chatting is not a section
    seen[odd] = seen[250]
    found = sections.join(times.tolist(), sections.classify(times, seen, lines, chapters), chapters, 0.0, 12600.0)
    assert [s["kind"] for s in found] == [k for k, _ in plan]
    assert found[2]["label"] == "Chess" and "label" not in found[1]
    assert found[0]["start"] == 0 and found[-1]["end"] == 12600
    assert all(a["end"] == b["start"] for a, b in zip(found, found[1:]))
    for s, at in zip(found[1:], (2400, 6000, 9000, 10200)):
        assert abs(s["start"] - at) <= 60


def test_gaming_is_split_where_the_game_changes():
    chapters = [{"start": 0, "end": 1000, "title": "Fortnite"}, {"start": 1000, "end": 1010, "title": "Just Chatting"},
                {"start": 1010, "end": 3000, "title": "Chess"}]
    got = sections.join([100, 2900], ["game", "game"], chapters, 0, 3000)
    assert [(s["label"], s["start"], s["end"]) for s in got] == [("Fortnite", 0, 1010), ("Chess", 1010, 3000)]
    assert sections.join([10, 20], ["react", "react"], chapters, 0, 3000) == [{"start": 0, "end": 3000, "kind": "react"}]


def test_watching_a_video_filmed_outside_is_still_reacting():
    times, kinds = [50, 150, 250, 350, 5000], ["react", "irl", "react", "chat", "irl"]
    assert [(s["kind"], s["end"]) for s in sections.join(times, kinds, [], 0, 9000)] == [
        ("react", 300), ("chat", 2675), ("irl", 9000)]


def test_without_pictures_twitchs_own_categories_are_used(monkeypatch):
    chapters = [{"start": 0, "end": 600, "title": "Just Chatting"}, {"start": 600, "end": 2000, "title": "Fortnite"},
                {"start": 2000, "end": 3000, "title": "IRL"}]
    monkeypatch.setattr(sections, "look", lambda *a: (chapters, []))
    got = sections.find(TWITCH, 300.0, 2500.0, None, lambda t, p: None)
    assert got["how"] == "chapters"
    assert got["sections"] == [{"start": 300, "end": 600, "kind": "chat"},
                               {"start": 600, "end": 2000, "kind": "game", "label": "Fortnite"},
                               {"start": 2000, "end": 2500, "kind": "irl"}]


def _signals(n, moments):
    db = np.full(n, -32.0, dtype=np.float32) + np.random.default_rng(1).normal(0, 1.5, n).astype(np.float32)
    for m, loud in moments:
        db[m: m + 6] = loud
    return analyze.build_signals(db, 0.0, TALK, [], None)


TALK = {"segments": [{"start": t, "end": t + 7.0, "text": "And that is how it went.", "words": [
    {"start": t + i, "end": t + i + 0.8, "word": w} for i, w in enumerate("well that is how it went.".split())]}
    for t in range(2, 10790, 9)]}
PARTS = [{"start": 0, "end": 900, "kind": "break"}, {"start": 900, "end": 7200, "kind": "game", "label": "Chess"},
         {"start": 7200, "end": 10000, "kind": "react"}, {"start": 10000, "end": 10800, "kind": "chat"}]
# the game is loudest by far; the break screen's music is loud too
LOUD = [(300, -5), *[(m, -6) for m in range(1200, 7000, 500)], (8000, -18), (9000, -18), (10400, -19)]


@pytest.mark.parametrize("mode", ["moments", "marathon"])
def test_every_activity_gets_clips_and_break_screens_get_none(mode):
    sig = _signals(10800, LOUD)

    def kinds(parts):
        got = (analyze.pick_clips(sig, 0, 10800, TALK, 6, 15, 60, sections=parts) if mode == "moments" else
               analyze.pick_marathon(sig, 0, 10800, TALK, 6, sections=parts))
        assert len(got) == 6 and not any("activity" in c for c in got)
        assert all(a["end"] <= b["start"] or b["end"] <= a["start"] for i, a in enumerate(got) for b in got[:i])
        return [sections.at(PARTS, c["start"], c["end"])["kind"] for c in got]

    after = kinds(PARTS)
    assert {"game", "react", "chat"} == set(after) and after.count("game") >= 2
    if mode == "moments":
        assert "chat" not in kinds(None)  # without sections, the game takes them all


def test_listening_covers_every_activity():
    spans = analyze.listen_spans(_signals(10800, LOUD), 0.0, 10800.0, 100.0, 800.0, sections=PARTS)
    where = [sections.at(PARTS, a, b)["kind"] for a, b in spans]
    assert {"game", "react", "chat"} == set(where)


def test_promised_clips_never_exceed_what_was_asked_for():
    on = analyze.activity_seconds(PARTS, 0.0, 10800)
    for count in range(1, 21):
        got = analyze._shares(on, count)
        assert sum(got.values()) <= count and "break" not in got
        assert count < 3 or all(v >= 1 for v in got.values())


def _twitch(path, monkeypatch, url=TWITCH, **settings):
    monkeypatch.setattr(sections, "SHORTEST", 10)
    monkeypatch.setattr(worker, "_transcribe", lambda *a, **k: None)
    pid = make_project(path, clips=2, listen="off", skip_intro=0, max_len=18, min_len=6, **settings)
    store.update(pid, source={**store.get(pid)["source"], "kind": "url", "url": url}, info={"offset": 100.0, "title": "x"})
    return pid


def test_twitch_clips_say_what_was_going_on(sample, monkeypatch):  # noqa: F811
    asked = []

    def find(url, start, end, models, progress):
        asked.append((start, end))
        return {"how": "picture", "step": 15, "sections": [{"start": start, "end": start + 30, "kind": "react"},
                                                          {"start": start + 30, "end": end, "kind": "game", "label": "Chess"}]}

    monkeypatch.setattr(worker, "_find_sections", find)
    pid = _twitch(sample[0], monkeypatch)
    worker.process(pid)
    p = store.get(pid)
    assert p["status"] == "done", p["message"]
    assert asked[0][0] == 100.0 and p["info"]["sections"]["sections"][0]["start"] == 100.0
    for c in p["clips"]:
        middle = (c["start"] + c["end"]) / 2
        assert c["activity"] == ({"kind": "react"} if middle < 30 else {"kind": "game", "label": "Chess"})
    worker.process(pid)
    assert len(asked) == 1  # kept, not looked at again


def test_clips_are_still_made_when_sorting_fails(sample, monkeypatch):  # noqa: F811
    def broken(*a):
        raise OSError("no internet")
    monkeypatch.setattr(worker, "_find_sections", broken)
    pid = _twitch(sample[0], monkeypatch)
    worker.process(pid)
    p = store.get(pid)
    assert p["status"] == "done" and any("Couldn't sort" in n for n in p["notes"])
    assert not any("activity" in c for c in p["clips"])


def test_youtube_is_left_alone(sample, monkeypatch):  # noqa: F811
    monkeypatch.setattr(worker, "_find_sections", lambda *a: pytest.fail("only for Twitch"))
    monkeypatch.setattr(worker.subs, "fetch_youtube", lambda u: None)
    pid = _twitch(sample[0], monkeypatch, "https://www.youtube.com/watch?v=a")
    worker.process(pid)
    p = store.get(pid)
    assert p["status"] == "done" and "sections" not in p["info"] and not any("activity" in c for c in p["clips"])
    assert not sections.is_twitch("https://nottwitch.tv.example.com/videos/1")
