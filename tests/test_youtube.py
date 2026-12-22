"""The YouTube connection, scoring, and what the clip picker takes from it."""
import json
import stat
import time
from datetime import timezone
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient

from app import insights, learn, main, store, youtube
from tests.fake_google import CLIENT, Google, sample_channel


@pytest.fixture
def google(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DATA_DIR", tmp_path)
    monkeypatch.setattr(store, "PROJECTS", tmp_path / "projects")
    monkeypatch.setattr(main, "APP_PASSWORD", "")
    monkeypatch.setattr(youtube, "start", lambda: None)
    for k in ("YOUTUBE_CLIENT_ID", "YOUTUBE_CLIENT_SECRET"):
        monkeypatch.delenv(k, raising=False)
    youtube._access.clear(), youtube._details.clear(), youtube._states.clear()
    youtube.set_error(None)
    videos, clips = sample_channel()
    g = Google(videos)
    g.use(youtube, monkeypatch.setattr)
    store.init()
    youtube._write("clips.json", clips)
    yield g
    g.server.shutdown()


def sign_in(c, g, follow=True):
    assert c.put("/api/youtube/client", json=CLIENT).status_code == 200
    url = c.post("/api/youtube/connect").json()["url"]
    q = {k: v[0] for k, v in parse_qs(urlparse(url).query).items()}
    g.codes["c1"] = q
    return c.get("/api/youtube/callback", params={"state": q["state"], "code": "c1"}) if follow else q


def wait_sync():
    for _ in range(100):
        if youtube._read("data.json", None) and not youtube._sync_lock.locked():
            return
        time.sleep(0.05)
    raise AssertionError(youtube._error)


def test_connect_update_and_disconnect(google):
    with TestClient(main.app) as c:
        s = c.get("/api/youtube").json()
        assert (s["configured"], s["connected"]) == (False, False) and s["redirect_uri"].endswith("/api/youtube/callback")
        assert c.put("/api/youtube/client", json={"id": "nope", "secret": "x" * 20}).status_code == 400
        assert sign_in(c, google).status_code == 200
        wait_sync()
        s = c.get("/api/youtube")
        assert s.json()["channel"]["title"] == "Night Shift Clips" and s.json()["error"] is None
        assert CLIENT["secret"] not in s.text and "refresh" not in s.text  # secrets never reach the page
        for f in ("client.json", "token.json"):
            assert stat.S_IMODE((store.DATA_DIR / "youtube" / f).stat().st_mode) == 0o600
        r = c.get("/api/performance", params={"tz": "America/New_York"}).json()
        assert len(r["videos"]) == 49 and r["videos"][0]["watched_pct"] and r["videos"][0]["engaged"]
        assert sum(bool(v["clip"]) for v in r["videos"]) == 24  # every clip found its video, and only its own
        d = c.get("/api/performance/vid00000004").json()
        assert len(d["retention"]) == 100 and d["sources"][0][0] == "SHORTS"
        assert c.get("/api/performance/doesntexist").status_code == 404
        assert c.delete("/api/youtube").json()["connected"] is False
        assert google.revoked == ["refresh"]
        assert not {"token.json", "data.json", "links.json"} & {f.name for f in (store.DATA_DIR / "youtube").iterdir()}
        assert learn.summary()["results"] == 0


def test_sign_in_only_from_the_browser_that_started_it(google):
    with TestClient(main.app) as c:
        q = sign_in(c, google, follow=False)
        with TestClient(main.app) as other:
            assert other.get("/api/youtube/callback", params={"state": q["state"], "code": "c1"}).status_code == 400
        assert not youtube.connected()
        assert c.get("/api/youtube/callback", params={"state": q["state"], "code": "c1"}).status_code == 200
        assert youtube.connected()
        c.cookies.set("cd_youtube", q["state"], path="/api/youtube")  # a used sign-in can't be replayed
        c.get("/api/youtube/callback", params={"state": q["state"], "code": "c1"})
        assert "already used" in youtube._error


def test_sign_in_with_an_owner_password(google, monkeypatch):
    monkeypatch.setattr(main, "APP_PASSWORD", "hunter22")
    with TestClient(main.app) as c:
        for path in ("/api/youtube", "/api/performance"):
            assert c.get(path).status_code == 401
        assert c.post("/api/youtube/connect").status_code == 401
        assert c.get("/api/youtube/callback", params={"state": "x", "code": "y"}).status_code == 400


def test_needs_both_permissions(google):
    google.scope = youtube.SCOPES[0]
    with TestClient(main.app) as c:
        sign_in(c, google)
        s = c.get("/api/youtube").json()
    assert not s["connected"] and "both boxes" in s["error"] and google.revoked


def test_expired_sign_in_says_how_to_fix_it(google):
    with TestClient(main.app) as c:
        sign_in(c, google)
        wait_sync()
        google.refresh_ok = False
        youtube._access.clear()
        youtube.sync()
        s = c.get("/api/youtube").json()
        assert "Testing" in s["error"] and s["channel"]  # the last numbers stay visible


def test_missing_optional_numbers_are_fine(google):
    google.no_engaged = True
    with TestClient(main.app) as c:
        sign_in(c, google)
        wait_sync()
        assert youtube._error is None and "engaged" not in youtube.data()["videos"][0]


def test_old_numbers_are_deleted(google, monkeypatch):
    with TestClient(main.app) as c:
        sign_in(c, google)
        wait_sync()
    d = youtube._read("data.json", None)
    youtube._write("data.json", {**d, "at": time.time() - 31 * 86400})
    monkeypatch.setattr(youtube, "sync", lambda: None)
    youtube.tick()
    assert youtube.data() is None


def test_matching_is_careful(google):
    v = {"id": "a" * 11, "title": "No way he did that 😱 #shorts", "duration": 24, "published": 2000.0}
    row = {"key": "k", "duration": 23.6, "made": 1000.0, "names": ["No way he did that 😱 #shorts"]}
    assert youtube.match(v, row) == 1.0
    assert youtube.match(v, {**row, "duration": 27.0}) == 0      # another length: another clip
    assert youtube.match(v, {**row, "made": 90000.0}) == 0        # posted before it existed
    assert youtube.match({**v, "title": "My holiday in Spain"}, row) < youtube.SURE
    # Two clips that fit equally well: ask instead of guessing.
    youtube._write("token.json", {"refresh_token": "x"})
    youtube._write("data.json", {"videos": [v]})
    youtube._write("clips.json", {"p:1": {**row, "key": "p:1"}, "p:2": {**row, "key": "p:2"}})
    youtube.auto_link()
    assert youtube.links() == {}
    youtube.link(v["id"], "p:2")
    assert youtube.links()[v["id"]] == {"key": "p:2", "how": "you"}
    youtube.link(v["id"], None)
    youtube.auto_link()
    assert youtube.links()[v["id"]]["key"] is None  # "not my clip" is remembered


def _v(i, views, dur=30, age=10.0, pct=60.0, **kw):
    return {"id": f"v{i}", "title": "t", "duration": dur, "views": views, "watched_pct": pct, "privacy": "public",
            "published": time.time() - age * 86400, **kw}


def test_scores_compare_with_similar_videos():
    vs = insights.score([_v(0, 4000), *[_v(i, 1000, age=10 + i) for i in range(1, 9)], _v(9, 9, age=1), _v(10, 5, dur=900)])
    assert vs[0]["times"] == pytest.approx(4, abs=0.02) and vs[0]["result"] == pytest.approx(0.6, abs=0.01)
    assert vs[1]["times"] == 1 and vs[1]["result"] == 0
    assert vs[9]["result"] is None and vs[10]["result"] is None  # too new; no long videos to compare with
    assert insights.score([_v(i, 100) for i in range(3)])[0]["times"] is None


def test_scores_use_engaged_views_and_the_real_type():
    # Plain views jumped when YouTube changed how it counts; engaged views didn't.
    vs = insights.score([_v(i, 5000 if i < 3 else 1000, age=10 + i, engaged=900) for i in range(8)])
    assert all(v["times"] == 1 for v in vs)
    vs = insights.score([_v(0, 10, dur=90, type="VIDEO_ON_DEMAND"), _v(1, 10, dur=90, type="SHORTS"), _v(2, 10, dur=90)])
    assert [v["kind"] for v in vs] == ["long", "short", "short"]


def test_patterns_find_the_real_one_and_stay_quiet_on_noise():
    import random
    r = random.Random(2)
    good = insights.score([_v(i, int(1000 * 2 ** (r.gauss(0, .5) + (1.5 if i % 2 else 0))), dur=30 if i % 2 else 50, age=5 + i) for i in range(40)])
    p = insights.patterns(good, timezone.utc)
    assert p[0]["id"] == "length" and p[0]["groups"][0]["name"] == "20–35 s" and p[0]["clear"]
    assert insights.suggested_settings(p) == {"min_len": 20, "max_len": 35}
    same = insights.score([_v(i, 1000, dur=30 if i % 2 else 50, age=5 + i) for i in range(40)])
    assert insights.patterns(same, timezone.utc) == []


def test_picker_learns_from_results(google):
    from app.analyze import SIGNALS
    base = dict.fromkeys(SIGNALS, 0.5)
    rows = [{"features": {**base, "react": .9 if i % 2 else .1}, "result": .6 if i % 2 else -.6} for i in range(12)]
    t = learn.from_results(rows)
    assert t["react"] > 1.5 and t["speech"] == pytest.approx(1)
    assert 1 < learn.from_results(rows[:6])["react"] < t["react"]  # fewer results pull more gently
    assert learn.from_results(rows[:4]) is None
    assert learn.tune() is None  # nothing rated, nothing posted: the default picker
    with TestClient(main.app) as c:
        sign_in(c, google)
        wait_sync()
        s = c.get("/api/learning").json()
    assert s["results_active"] and not s["active"] and s["tune"]["react"] > 1.2
    learn.record("a" * 12, 1, 1, {**base, "react": 0.0}, "streamer")  # ratings still need three
    assert learn.from_ratings() is None


def test_clips_are_remembered_after_clean_up(google):
    pid = store.create({"kind": "upload", "title": "My stream"}, dict(store.DEFAULT_SETTINGS))["id"]
    store.update(pid, status="done", clips=[{"n": 1, "start": 0, "end": 20, "duration": 20.0, "score": 80, "file": "clip_1.mp4",
                                             "features": {"react": .5}, "quote": "no way"}])
    youtube.remember_clips()
    store.delete(pid)
    youtube.remember_clips()
    row = youtube.clips()[f"{pid}:1"]
    assert row["features"] == {"react": .5} and "My stream" in row["names"]
    json.dumps(row)


def test_switching_accounts_never_uses_the_old_accounts_pass(google):
    with TestClient(main.app) as c:
        sign_in(c, google)
        wait_sync()
        youtube._access.update({"for": "someone else", "token": "theirs"})
        assert youtube._access_token() == "access"
