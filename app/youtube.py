"""Your YouTube channel: sign-in, how each video did, and which clip each video was made from.

Read-only: the app asks Google for two permissions, see your channel's videos and see its analytics. It can't
upload, edit or delete anything. Everything is kept in data/youtube/ on this computer:

  client.json   your Google app's ID and secret (or set YOUTUBE_CLIENT_ID / YOUTUBE_CLIENT_SECRET)
  token.json    the sign-in Google gave this app
  data.json     the numbers from the last update
  links.json    which YouTube video is which clip
  clips.json    what each clip was made of. Clips are cleaned up after a while, results arrive later, so this stays.

Disconnecting tells Google to cancel the sign-in and deletes the token, the numbers and the links.
"""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import re
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from difflib import SequenceMatcher

from app import kit, store

log = logging.getLogger("clipper.youtube")

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
DATA_API = "https://www.googleapis.com/youtube/v3"
ANALYTICS_API = "https://youtubeanalytics.googleapis.com/v2/reports"
SCOPES = ("https://www.googleapis.com/auth/youtube.readonly", "https://www.googleapis.com/auth/yt-analytics.readonly")

MAX_VIDEOS = 500          # newest uploads that are tracked
SYNC_EVERY_S = 6 * 3600   # YouTube's analytics are days behind anyway
KEEP_DATA_S = 30 * 86400  # numbers that couldn't be refreshed for this long are deleted
STATE_S = 600             # how long a sign-in may take
UNLINKED_DAYS = 120       # clips never matched to a video are forgotten after this
VIDEO_ID = re.compile(r"^[\w-]{11}$")

_lock = threading.RLock()        # guards the files
_sync_lock = threading.Lock()    # one update at a time
_states: dict[str, dict] = {}    # sign-ins under way
_access: dict = {}               # the short-lived access token
_error: str | None = None


class YouTubeError(Exception):
    """A problem worth showing to the user. `reconnect`: only signing in again fixes it."""
    def __init__(self, message: str, reconnect: bool = False):
        super().__init__(message)
        self.reconnect = reconnect


# ---- files ----

def _dir():
    return store.DATA_DIR / "youtube"


def _read(name: str, default):
    with _lock:
        try:
            return json.loads((_dir() / name).read_text())
        except (OSError, ValueError):
            return default


def _write(name: str, value) -> None:
    """Private files: only this user on this computer may read them."""
    with _lock:
        _dir().mkdir(parents=True, exist_ok=True)
        tmp = _dir() / f"{name}.tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as fh:
            json.dump(value, fh)
        tmp.replace(_dir() / name)


# ---- sign-in (OAuth 2.0, authorisation code with PKCE) ----

def client() -> dict | None:
    cid, sec = os.environ.get("YOUTUBE_CLIENT_ID", "").strip(), os.environ.get("YOUTUBE_CLIENT_SECRET", "").strip()
    if cid and sec:
        return {"id": cid, "secret": sec, "from_env": True}
    c = _read("client.json", None)
    return c if c and c.get("id") and c.get("secret") else None


def save_client(cid: str, secret: str) -> None:
    cid, secret = cid.strip(), secret.strip()
    if not cid.endswith(".apps.googleusercontent.com"):
        raise YouTubeError("That doesn't look like a client ID. It ends with .apps.googleusercontent.com")
    if len(secret) < 10 or " " in secret:
        raise YouTubeError("That doesn't look like a client secret.")
    _write("client.json", {"id": cid, "secret": secret})


def connected() -> bool:
    return bool(_read("token.json", {}).get("refresh_token"))


def start_sign_in(redirect_uri: str) -> tuple[str, str]:
    """(Google's address to open, the state that has to come back)."""
    c = client()
    if not c:
        raise YouTubeError("Add your Google client ID and secret first.")
    now, state, verifier = time.time(), secrets.token_urlsafe(32), secrets.token_urlsafe(64)
    with _lock:
        for k in [k for k, v in _states.items() if v["until"] < now]:
            del _states[k]
        _states[state] = {"until": now + STATE_S, "verifier": verifier, "redirect": redirect_uri}
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    q = {"client_id": c["id"], "redirect_uri": redirect_uri, "response_type": "code", "scope": " ".join(SCOPES),
         "access_type": "offline", "prompt": "select_account consent", "state": state,
         "code_challenge": challenge, "code_challenge_method": "S256"}
    return f"{AUTH_URL}?{urllib.parse.urlencode(q)}", state


def finish_sign_in(state: str, code: str) -> None:
    global _error
    with _lock:
        s = _states.pop(state, None)
    if not s or s["until"] < time.time():
        raise YouTubeError("That sign-in took too long or was already used. Try again.")
    c = client()
    if not c:
        raise YouTubeError("The Google client ID is missing.")
    t = _token({"grant_type": "authorization_code", "code": code, "redirect_uri": s["redirect"],
                "code_verifier": s["verifier"], "client_id": c["id"], "client_secret": c["secret"]})
    missing = set(SCOPES) - set((t.get("scope") or "").split())
    if missing or not t.get("refresh_token"):
        _revoke(t.get("refresh_token") or t.get("access_token"))
        raise YouTubeError("Both permissions are needed: your videos and their analytics. Connect again and leave "
                           "both boxes ticked.")
    _access.update({"for": t["refresh_token"], "token": t["access_token"],
                    "until": time.time() + t.get("expires_in", 3600) - 60})
    _write("token.json", {"refresh_token": t["refresh_token"], "at": time.time()})
    _error = None


def disconnect(forget_client: bool = False) -> None:
    global _error
    _revoke(_read("token.json", {}).get("refresh_token"))
    with _lock:
        for name in ("token.json", "data.json", "links.json", *(("client.json",) if forget_client else ())):
            (_dir() / name).unlink(missing_ok=True)
        _access.clear()
        _error = None


def _revoke(token: str | None) -> None:
    if not token:
        return
    try:
        _http(REVOKE_URL, form={"token": token})
    except (YouTubeError, OSError) as e:  # already cancelled, or offline: the local copy is deleted either way
        log.info("Google didn't confirm the sign-out: %s", e)


def _token(form: dict) -> dict:
    return _http(TOKEN_URL, form=form)


def _access_token() -> str:
    c, refresh = client(), _read("token.json", {}).get("refresh_token")
    a = dict(_access)
    if refresh and a.get("for") == refresh and a["until"] > time.time():  # never another account's pass
        return a["token"]
    if not c or not refresh:
        raise YouTubeError("Connect your YouTube channel first.", reconnect=True)
    t = _token({"grant_type": "refresh_token", "refresh_token": refresh, "client_id": c["id"],
                "client_secret": c["secret"]})
    _access.update({"for": refresh, "token": t["access_token"], "until": time.time() + t.get("expires_in", 3600) - 60})
    return t["access_token"]


# ---- talking to Google ----

def _http(url: str, form: dict | None = None, token: str | None = None) -> dict:
    req = urllib.request.Request(url, data=urllib.parse.urlencode(form).encode() if form else None)
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        raise _explain(e.code, e.read()) from None
    except (urllib.error.URLError, TimeoutError) as e:
        raise YouTubeError("Couldn't reach YouTube. Check the internet connection.") from e


def _explain(status: int, body: bytes) -> YouTubeError:
    try:
        j = json.loads(body)
    except ValueError:
        j = {}
    err = j.get("error")
    if isinstance(err, str):  # sign-in problems
        if err == "invalid_grant":
            return YouTubeError("Google ended the sign-in, so connect again. If this happens every 7 days, your Google "
                                "app is still in Testing: publish it under Google Auth Platform → Audience.", True)
        if err in ("invalid_client", "unauthorized_client"):
            return YouTubeError("Google doesn't recognise the client ID or secret. Check both.", True)
        return YouTubeError(f"Google refused the sign-in: {j.get('error_description') or err}", True)
    err = err or {}
    reasons = {x.get("reason") for x in err.get("errors") or []} | {x.get("reason") for x in err.get("details") or []}
    if reasons & {"accessNotConfigured", "SERVICE_DISABLED"}:
        return YouTubeError("Turn on both “YouTube Data API v3” and “YouTube Analytics API” in your Google project, "
                            "wait a minute, then update.")
    if reasons & {"quotaExceeded", "dailyLimitExceeded", "rateLimitExceeded"} or status == 429:
        return YouTubeError("Today's free YouTube quota is used up. It resets at midnight Pacific time.")
    if status == 401:
        return YouTubeError("YouTube no longer accepts the sign-in. Connect again.", True)
    e = YouTubeError(f"YouTube said: {err.get('message') or f'error {status}'}")
    e.status = status
    return e


def _get(url: str, **params) -> dict:
    return _http(f"{url}?{urllib.parse.urlencode(params)}", token=_access_token())


def _report(metrics: str, start: str, **params) -> list[dict]:
    r = _get(ANALYTICS_API, ids="channel==MINE", startDate=start, endDate=date.today().isoformat(), metrics=metrics,
             **params)
    names = [h["name"] for h in r.get("columnHeaders") or []]
    return [dict(zip(names, row)) for row in r.get("rows") or []]


def _optional(metrics: str, start: str, **params) -> list[dict]:
    """Numbers that YouTube doesn't offer for every channel or report. Missing is fine."""
    try:
        return _report(metrics, start, **params)
    except YouTubeError as e:
        if e.reconnect or getattr(e, "status", 0) != 400:
            raise
        log.info("YouTube doesn't offer %s here: %s", metrics, e)
        return []


# ---- the update ----

def _seconds(iso: str) -> int:
    m = re.match(r"^P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?$", iso or "")
    d, h, mi, s = (int(x or 0) for x in m.groups()) if m else (0, 0, 0, 0)
    return d * 86400 + h * 3600 + mi * 60 + s


def _epoch(iso: str) -> float:
    return datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp()


def _fetch() -> dict:
    ch = (_get(f"{DATA_API}/channels", part="snippet,statistics,contentDetails", mine="true").get("items") or [None])[0]
    if not ch:
        raise YouTubeError("This Google account has no YouTube channel. Connect again and pick the right one.", True)
    ids, page = [], ""
    while len(ids) < MAX_VIDEOS:
        r = _get(f"{DATA_API}/playlistItems", part="contentDetails", maxResults=50,
                 playlistId=ch["contentDetails"]["relatedPlaylists"]["uploads"], **({"pageToken": page} if page else {}))
        ids += [i["contentDetails"]["videoId"] for i in r.get("items") or []]
        page = r.get("nextPageToken")
        if not page:
            break
    videos: dict[str, dict] = {}
    for i in range(0, len(ids[:MAX_VIDEOS]), 50):
        for v in _get(f"{DATA_API}/videos", part="snippet,statistics,contentDetails,status",
                      id=",".join(ids[i:i + 50])).get("items") or []:
            sn, st = v["snippet"], v.get("statistics") or {}
            th = sn.get("thumbnails") or {}
            videos[v["id"]] = {
                "id": v["id"], "title": sn["title"], "published": _epoch(sn["publishedAt"]),
                "duration": _seconds(v["contentDetails"].get("duration", "")), "privacy": v["status"]["privacyStatus"],
                "thumb": (th.get("medium") or th.get("default") or {}).get("url"),
                "views": int(st.get("viewCount", 0)), "likes": int(st.get("likeCount", 0)),
                "comments": int(st.get("commentCount", 0))}
    if videos:
        start = datetime.fromtimestamp(min(v["published"] for v in videos.values()), timezone.utc).date().isoformat()
        some = list(videos)
        for i in range(0, len(some), 200):
            by_video = {"dimensions": "video", "filters": "video==" + ",".join(some[i:i + 200]), "maxResults": 200,
                        "sort": "-views"}
            _merge(videos, _report("views,estimatedMinutesWatched,averageViewDuration,averageViewPercentage,"
                                   "subscribersGained,shares", start, **by_video),
                   {"averageViewPercentage": "watched_pct", "averageViewDuration": "watched_s",
                    "estimatedMinutesWatched": "minutes", "subscribersGained": "subs", "shares": "shares"})
            _merge(videos, _optional("views,engagedViews", start, **by_video), {"engagedViews": "engaged"})
            # One row per video and type (a finished stream has views as LIVE_STREAM and as VIDEO_ON_DEMAND).
            types = _optional("views", start, **{**by_video, "dimensions": "video,creatorContentType"})
            for r in sorted(types, key=lambda r: r["views"]):
                if r.get("video") in videos:
                    videos[r["video"]]["type"] = r["creatorContentType"]  # the one with the most views stays
    days = _report("views,estimatedMinutesWatched,subscribersGained", (date.today() - timedelta(days=90)).isoformat(),
                   dimensions="day", sort="day")
    st = ch.get("statistics") or {}
    return {"at": time.time(),
            "channel": {"id": ch["id"], "title": ch["snippet"]["title"],
                        "thumb": ((ch["snippet"].get("thumbnails") or {}).get("default") or {}).get("url"),
                        "subs": None if st.get("hiddenSubscriberCount") else int(st.get("subscriberCount", 0)),
                        "views": int(st.get("viewCount", 0)), "videos": int(st.get("videoCount", 0))},
            "videos": list(videos.values()),
            "days": [{"day": d["day"], "views": d["views"], "minutes": d["estimatedMinutesWatched"],
                      "subs": d["subscribersGained"]} for d in days]}


def _merge(videos: dict, rows: list[dict], names: dict[str, str]) -> None:
    for r in rows:
        if v := videos.get(r.get("video")):
            v.update({mine: r[theirs] for theirs, mine in names.items() if r.get(theirs) is not None})


def sync(wait: bool = False) -> bool:
    """Fetch the numbers and match new videos to clips. False: another update is already running (and wait is off)."""
    global _error
    if not _sync_lock.acquire(blocking=wait):
        return False
    try:
        token = _read("token.json", {}).get("refresh_token")
        d = _fetch()
        with _lock:
            if _read("token.json", {}).get("refresh_token") != token:
                return True  # disconnected (or another account) while this ran: keep nothing
            _write("data.json", d)
        remember_clips()
        auto_link()
        _error = None
    except YouTubeError as e:
        if _read("token.json", {}).get("refresh_token") == token:  # not about an account you've since left
            _error = str(e)
            if e.reconnect:
                _access.clear()
    except Exception:
        log.exception("YouTube update failed")
        _error = "The update failed. The details are in the app's log."
    finally:
        _sync_lock.release()
    return True


def data() -> dict | None:
    return _read("data.json", None) if connected() else None


def status() -> dict:
    c, d = client(), data()
    return {"configured": bool(c), "client_from_env": bool(c and c.get("from_env")), "connected": connected(),
            "channel": (d or {}).get("channel"), "synced_at": (d or {}).get("at"), "syncing": _sync_lock.locked(),
            "error": _error}


def set_error(message: str | None) -> None:
    global _error
    _error = message


def tick() -> None:
    """Every few minutes: note new clips, refresh old numbers, drop numbers that are too old to keep."""
    remember_clips()
    if not connected():
        return
    at = (_read("data.json", None) or {}).get("at", 0)
    if at and time.time() - at > KEEP_DATA_S:
        (_dir() / "data.json").unlink(missing_ok=True)
    if time.time() - at > SYNC_EVERY_S:
        sync()


def _loop() -> None:
    while True:
        try:
            tick()
        except Exception:
            log.exception("YouTube background update failed")
        time.sleep(900)


def start() -> None:
    threading.Thread(target=_loop, name="youtube", daemon=True).start()


# ---- one video, looked up when you open it ----

_details: dict[str, tuple[float, dict]] = {}


def details(vid: str) -> dict:
    """Where viewers left, and where they came from."""
    v = next((x for x in (data() or {}).get("videos", []) if x["id"] == vid), None)
    if not v:
        raise KeyError(vid)
    at, out = _details.get(vid, (0, None))
    if out and time.time() - at < 3600:
        return out
    start_ = datetime.fromtimestamp(v["published"], timezone.utc).date().isoformat()
    only = f"video=={vid}"
    curve = _optional("audienceWatchRatio", start_, dimensions="elapsedVideoTimeRatio", filters=only)
    src = _optional("views", start_, dimensions="insightTrafficSourceType", filters=only, sort="-views")
    out = {"retention": [[r["elapsedVideoTimeRatio"], r["audienceWatchRatio"]] for r in curve],
           "sources": [[r["insightTrafficSourceType"], r["views"]] for r in src]}
    if len(_details) > 200:
        _details.clear()
    _details[vid] = (time.time(), out)
    return out


# ---- which video is which clip ----

def _row(p: dict, c: dict) -> dict:
    s, st, ps = p.get("settings") or {}, c.get("style") or {}, c.get("posts") or {}
    texts = kit.clip_texts(p, c, kit.kit_for(p))
    head = (st.get("headline") or "").replace("*", "").strip()
    style = {"captions": s.get("captions", True), "caption_style": s.get("caption_style"),
             "headline_style": s.get("headline"), **st}
    return {"key": f"{p['id']}:{c['n']}", "project": p["id"], "n": c["n"], "video": p["title"], "made": p["created"],
            "duration": c.get("final_duration") or c["duration"], "score": c.get("score"), "quote": c.get("quote"),
            "features": c.get("features"), "mode": s.get("mode", "moments"), "category": ps.get("category"),
            "caption_style": style["caption_style"] if style["captions"] else "none",
            "headline_style": style["headline_style"], "layout": s.get("layout"), "part": c.get("part"),
            "names": [t for t in dict.fromkeys([texts["title"], *(ps.get("youtube") or []), head, c.get("quote") or "",
                                                p["title"]]) if t]}


def remember_clips() -> None:
    """Note what every finished clip is made of, before the automatic clean-up can remove it."""
    with _lock:
        old = _read("clips.json", {})
        rows = dict(old)
        for p in store.list_projects():
            if p["source"]["kind"] == "top" or p["status"] in store.RUNNING:
                continue
            for c in p.get("clips") or []:
                if c.get("file"):
                    rows[f"{p['id']}:{c['n']}"] = _row(p, c)
        linked = {x.get("key") for x in _read("links.json", {}).values()}
        rows = {k: r for k, r in rows.items() if k in linked or time.time() - r["made"] < UNLINKED_DAYS * 86400}
        if rows != old:
            _write("clips.json", rows)


def clips() -> dict[str, dict]:
    return _read("clips.json", {})


def links() -> dict[str, dict]:
    return _read("links.json", {}) if connected() else {}


def _plain(t: str) -> str:
    t = re.sub(r"#\w+", " ", t.lower())
    return " ".join(re.sub(r"[^\w\s]", " ", t).split())


def match(video: dict, row: dict) -> float:
    """0..1: how sure we are that this YouTube video is this clip. The length has to fit, then the title decides."""
    # YouTube gives whole seconds, rounded either way. A clip can't be posted before it was made.
    if abs(video["duration"] - row["duration"]) > 1.6 or video["published"] < row["made"] - 3600:
        return 0.0
    title = _plain(video["title"])
    best = 0.0
    for name in map(_plain, row["names"]):
        if name and title:
            best = max(best, 1.0 if name == title else SequenceMatcher(None, name, title).ratio())
    return best


SURE, MAYBE, MARGIN = 0.8, 0.45, 0.08


def suggestions(video: dict, rows: list[dict]) -> list[tuple[float, dict]]:
    found = [(s, r) for r in rows if (s := match(video, r)) >= MAYBE]
    return sorted(found, key=lambda x: (-x[0], abs(video["duration"] - x[1]["duration"])))[:3]


def auto_link() -> None:
    """Link only when one clip clearly fits. Anything less certain is offered as a suggestion instead."""
    with _lock:
        have, rows = _read("links.json", {}), clips()
        taken = {x.get("key") for x in have.values()}
        free = [r for k, r in rows.items() if k not in taken]
        want: dict[str, list[tuple[float, str]]] = {}
        for v in (_read("data.json", None) or {}).get("videos", []):
            if v["id"] in have:
                continue
            s = suggestions(v, free)
            if s and s[0][0] >= SURE and (len(s) == 1 or s[0][0] - s[1][0] >= MARGIN or s[0][0] == 1 > s[1][0]):
                want.setdefault(s[0][1]["key"], []).append((s[0][0], v["id"]))
        for key, vids in want.items():
            if len(vids) == 1:  # two videos claiming one clip: let the owner decide
                have[vids[0][1]] = {"key": key, "how": "auto"}
        _write("links.json", have)


def link(vid: str, key: str | None) -> None:
    """The owner's own choice. None means "not one of my clips", so it isn't matched again."""
    with _lock:
        if not any(v["id"] == vid for v in (data() or {}).get("videos", [])):
            raise KeyError(vid)
        if key is not None and key not in clips():
            raise KeyError(key)
        have = {v: x for v, x in _read("links.json", {}).items() if key is None or x.get("key") != key}
        have[vid] = {"key": key, "how": "you"}
        _write("links.json", have)
