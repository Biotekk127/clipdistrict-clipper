"""A stand-in for Google's sign-in and the YouTube APIs, so the connection can be tested without an account.
It checks what the real one checks: client secret, redirect address, one-time codes and PKCE."""
from __future__ import annotations

import base64
import hashlib
import json
import random
import threading
import time
from datetime import date, datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlencode, urlparse

CLIENT = {"id": "test.apps.googleusercontent.com", "secret": "test-secret-value"}


class Google:
    def __init__(self, videos: list[dict]):
        self.videos, self.codes, self.revoked, self.refresh_ok, self.calls = videos, {}, [], True, []
        self.scope = None      # set to grant fewer permissions than asked
        self.no_engaged = False
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def send(self, code, body, headers=()):
                self.send_response(code)
                for k, v in headers:
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(json.dumps(body).encode())

            def do_GET(self):
                u = urlparse(self.path)
                outer.calls.append(self.path)
                q = {k: v[0] for k, v in parse_qs(u.query).items()}
                if u.path == "/auth":
                    code = f"code{len(outer.codes)}"
                    outer.codes[code] = q
                    self.send(302, {}, [("Location", f"{q['redirect_uri']}?{urlencode({'state': q['state'], 'code': code})}")])
                elif self.headers.get("Authorization") != "Bearer access":
                    self.send(401, {"error": {"message": "no"}})
                else:
                    self.send(*outer.api(u.path, q))

            def do_POST(self):
                form = {k: v[0] for k, v in parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode()).items()}
                self.send(*(outer.token(form) if self.path == "/token" else outer.revoke(form)))

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.base = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def use(self, yt, setattr_=setattr):
        for name, path in (("AUTH_URL", "/auth"), ("TOKEN_URL", "/token"), ("REVOKE_URL", "/revoke"),
                           ("DATA_API", "/data"), ("ANALYTICS_API", "/reports")):
            setattr_(yt, name, self.base + path)

    def token(self, f):
        if f["client_secret"] != CLIENT["secret"] or f["client_id"] != CLIENT["id"]:
            return 401, {"error": "invalid_client"}
        if f["grant_type"] == "refresh_token":
            return (200, {"access_token": "access", "expires_in": 3600}) if self.refresh_ok else (400, {"error": "invalid_grant"})
        q = self.codes.pop(f["code"], None)
        digest = base64.urlsafe_b64encode(hashlib.sha256(f["code_verifier"].encode()).digest()).rstrip(b"=").decode()
        if not q or q["code_challenge"] != digest or q["redirect_uri"] != f["redirect_uri"]:
            return 400, {"error": "invalid_grant"}
        return 200, {"access_token": "access", "refresh_token": "refresh", "expires_in": 3600, "scope": self.scope or q["scope"]}

    def revoke(self, f):
        self.revoked.append(f["token"])
        return 200, {}

    def api(self, path, q):
        if path == "/data/channels":
            return 200, {"items": [{"id": "UC1", "snippet": {"title": "Night Shift Clips", "thumbnails": {}},
                                    "statistics": {"subscriberCount": "4210", "viewCount": "912000", "videoCount": str(len(self.videos))},
                                    "contentDetails": {"relatedPlaylists": {"uploads": "UU1"}}}]}
        if path == "/data/playlistItems":
            i = int(q.get("pageToken", 0))
            out = {"items": [{"contentDetails": {"videoId": v["id"]}} for v in self.videos[i:i + 50]]}
            return 200, out | ({"nextPageToken": str(i + 50)} if i + 50 < len(self.videos) else {})
        if path == "/data/videos":
            want = q["id"].split(",")
            assert len(want) <= 50
            return 200, {"items": [self.item(v) for v in self.videos if v["id"] in want]}
        if path == "/reports":
            return self.report(q)
        return 404, {"error": {"message": "unknown"}}

    @staticmethod
    def item(v):
        s = v["duration"]
        iso = f"PT{s // 60}M{s % 60}S" if s >= 60 else f"PT{s}S"
        return {"id": v["id"], "snippet": {"title": v["title"], "thumbnails": {},
                                           "publishedAt": datetime.fromtimestamp(v["published"], timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")},
                "contentDetails": {"duration": iso}, "status": {"privacyStatus": v.get("privacy", "public")},
                "statistics": {"viewCount": str(v["views"]), "likeCount": str(v["views"] // 20), "commentCount": "3"}}

    def report(self, q):
        metrics = q["metrics"].split(",")
        if "engagedViews" in metrics and self.no_engaged:
            return 400, {"error": {"message": "The query is not supported."}}
        dim = q["dimensions"]
        if dim == "video,creatorContentType":
            want = q["filters"].removeprefix("video==").split(",")
            rows = [{"video": v["id"], "creatorContentType": v.get("type", "SHORTS"), "views": v["views"]} for v in self.videos if v["id"] in want]
        elif dim == "video":
            want = q["filters"].removeprefix("video==").split(",")
            rows = [{"video": v["id"], "views": v["views"], "estimatedMinutesWatched": v["views"] // 3, "averageViewDuration": 20,
                     "averageViewPercentage": v["watched"], "subscribersGained": v["views"] // 400, "shares": v["views"] // 90,
                     "engagedViews": int(v["views"] * .7)} for v in self.videos if v["id"] in want]
        elif dim == "day":
            r = random.Random(4)
            rows = [{"day": (date.today() - timedelta(days=90 - i)).isoformat(), "views": int((900 + i * 25) * r.uniform(.6, 1.6)),
                     "estimatedMinutesWatched": 400 + i * 5, "subscribersGained": 4 + i // 12} for i in range(88)]
        elif dim == "elapsedVideoTimeRatio":
            rows = [{dim: round(i / 100, 2), "audienceWatchRatio": round(1.12 - .22 * min(1, i / 8) - .25 * i / 100 - (.2 if i > 60 else 0), 3)}
                    for i in range(1, 101)]
        else:
            rows = [{dim: k, "views": n} for k, n in (("SHORTS", 8200), ("YT_SEARCH", 900), ("SUBSCRIBER", 640), ("EXT_URL", 210))]
        cols = [*dim.split(","), *metrics]
        return 200, {"columnHeaders": [{"name": c} for c in cols], "rows": [[r[c] for c in cols] for r in rows]}


def sample_channel(n: int = 48) -> tuple[list[dict], dict]:
    """Videos where 20-35 s Shorts and strong reactions really do better, and the clips some of them were made from."""
    r, videos, clips = random.Random(11), [], {}
    lines = ["He walked straight into it", "Nobody saw that coming", "Chat called it first", "This boss fight broke me",
             "The worst parking job ever", "Wait for the landing", "I should have saved", "That door was not locked"]
    for i in range(n):
        dur = r.choice([14, 27, 31, 24, 44, 52, 58])
        good = 20 <= dur < 35
        react = r.uniform(.6, .95) if (hit := r.random() < .45) else r.uniform(.05, .35)
        views = int(900 * 2 ** (r.gauss(0, .7) + (1.3 if good else 0) + (1.1 if hit else 0)))
        pub = time.time() - (i * 2.3 + 1) * 86400 + r.uniform(-9, 9) * 3600
        v = {"id": f"vid{i:08d}", "title": f"{lines[i % 8]} ({i}){' 😱' if i % 3 else ''} #shorts", "published": pub, "duration": dur,
             "views": views, "watched": round(58 + (12 if good else 0) + (9 if hit else 0) + r.gauss(0, 6), 1)}
        videos.append(v)
        if i % 2 == 0:
            pid = f"{i:012x}"
            clips[f"{pid}:1"] = {"key": f"{pid}:1", "project": pid, "n": 1, "video": "Late night stream", "made": pub - 7200,
                                 "duration": dur + r.uniform(-.4, .4), "score": round(60 + react * 35), "quote": lines[i % 8],
                                 "features": {"react": react, "hype": .3, "speech": r.uniform(.2, .8), "spike": .4, "loud": .5, "scene": 0},
                                 "mode": "moments", "category": r.choice(["Funny", "Crazy reaction"]), "caption_style": r.choice(["highlight", "pop"]),
                                 "headline_style": "pop", "layout": "fit", "part": None, "names": [v["title"]]}
    videos.append({**videos[0], "id": "privatevid0", "privacy": "private", "title": "Draft"})
    return videos, clips
