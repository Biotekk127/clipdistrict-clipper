"""ClipDistrict Clipper: paste a YouTube/Twitch link or upload a video, get the best clips."""
from __future__ import annotations

import base64
import hmac
import io
import json
import logging
import os
import shutil
import threading
import uuid
import zipfile
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, model_validator

from app import auth, cleanup, insights, kit, learn, store, subs, worker, youtube
from app.download import DownloadError, validate_url
from app.media import MediaError, probe, thumbnail

logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"), format="%(asctime)s %(levelname)s %(message)s")
STATIC = Path(__file__).parent / "static"
VIDEO_EXT = {".mp4", ".mov", ".mkv", ".webm", ".flv", ".ts", ".m4v", ".avi"}
# Optional settings for running on a server (all off by default; see .env.example):
APP_PASSWORD = os.environ.get("APP_PASSWORD", "")          # set it to require a password for the whole app
APP_USER = os.environ.get("APP_USER", "clipdistrict")
MAX_UPLOAD_MB = int(os.environ.get("MAX_UPLOAD_MB", "0") or 0)  # 0 = no limit


@asynccontextmanager
async def lifespan(_: FastAPI):
    store.init()
    worker.start()
    cleanup.start()
    youtube.start()
    yield


app = FastAPI(title="ClipDistrict Clipper", lifespan=lifespan, docs_url=None, redoc_url=None)


def _password_ok(header: str) -> bool:
    if not header.lower().startswith("basic "):
        return False
    try:
        user, _, pw = base64.b64decode(header[6:]).decode("utf-8").partition(":")
    except (ValueError, UnicodeDecodeError):
        return False
    return hmac.compare_digest(user.encode(), APP_USER.encode()) & hmac.compare_digest(pw.encode(), APP_PASSWORD.encode())


@app.middleware("http")
async def guard(request: Request, call_next):
    # 1. Changes may only come from this app's own page. Without this, any website open in the same browser
    #    could send requests to the app (cross-site request forgery).
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        origin = request.headers.get("origin") or request.headers.get("referer")
        if origin:
            from urllib.parse import urlparse
            if urlparse(origin).netloc != request.headers.get("host", ""):
                return JSONResponse({"detail": "Request from another website blocked."}, status_code=403)
    # 2. Owner password (APP_PASSWORD): everything except the sign-in screen needs the owner signed in.
    path = request.url.path
    if APP_PASSWORD and path not in OPEN_PATHS and not _signed_in(request):
        if path.startswith("/api/"):
            return JSONResponse({"detail": "Sign in required."}, status_code=401)
        return RedirectResponse("/login", status_code=303)
    return await call_next(request)


# The sign-in screen's own logo and fonts load before you sign in. They are public files that ship with the app.
# Google sends you back to /api/youtube/callback. Browsers leave the sign-in cookie out when another site sends you
# somewhere, so that address is open; it only accepts the one-time code of a sign-in the owner just started.
OPEN_PATHS = {"/api/health", "/login", "/api/login", "/logo.svg", "/fonts/geist.woff2", "/api/youtube/callback"}


def _signed_in(request: Request) -> bool:
    if auth.token_ok(request.cookies.get(auth.COOKIE), APP_PASSWORD):
        return True
    return _password_ok(request.headers.get("authorization", ""))  # scripts (curl -u) can still use the password


def _client_addr(request: Request) -> str:
    # Behind Caddy the real address is the last one Caddy added; directly, it's the connecting address.
    fwd = request.headers.get("x-forwarded-for", "")
    return fwd.split(",")[-1].strip() if fwd else (request.client.host if request.client else "unknown")


def _https(request: Request) -> bool:
    return request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"


class Login(BaseModel):
    password: str = Field(..., max_length=500)


@app.get("/login")
def login_page():
    if not APP_PASSWORD:
        return RedirectResponse("/", status_code=303)
    return FileResponse(STATIC / "login.html", headers={"Cache-Control": "no-store"})


@app.post("/api/login")
def login(body: Login, request: Request):
    if not APP_PASSWORD:
        return {"ok": True}
    addr = _client_addr(request)
    if auth.too_many_fails(addr):
        raise HTTPException(429, "Too many wrong passwords. Wait 15 minutes and try again.")
    if not auth.password_matches(body.password, APP_PASSWORD):
        auth.record_fail(addr)
        raise HTTPException(401, "Wrong password.")
    auth.clear_fails(addr)
    secure = _https(request)
    r = JSONResponse({"ok": True})
    r.set_cookie(auth.COOKIE, auth.make_token(APP_PASSWORD), max_age=auth.SESSION_DAYS * 86400,
                 httponly=True, samesite="strict", secure=secure, path="/")
    return r


@app.post("/api/logout")
def logout():
    r = JSONResponse({"ok": True})
    r.delete_cookie(auth.COOKIE, path="/")
    return r


@app.get("/api/session")
def session():
    return {"locked": bool(APP_PASSWORD)}


def _save_upload(file: UploadFile, dest: Path) -> None:
    """Copy an upload to disk, stopping at MAX_UPLOAD_MB."""
    limit = MAX_UPLOAD_MB * 1024 * 1024
    done = 0
    try:
        with dest.open("wb") as fh:
            while chunk := file.file.read(4 * 1024 * 1024):
                done += len(chunk)
                if limit and done > limit:
                    raise HTTPException(413, f"That file is bigger than the {MAX_UPLOAD_MB} MB limit.")
                fh.write(chunk)
    except BaseException:
        dest.unlink(missing_ok=True)
        raise


CAPTION_STYLES = Literal["highlight", "green", "pop", "streamer", "yellow", "clean", "box"]


class Settings(BaseModel):
    clips: int = Field(0, ge=0, le=20)  # 0 = automatic, based on video length
    min_len: float = Field(15, ge=5, le=180)
    max_len: float = Field(60, ge=10, le=300)
    platform: Literal["youtube", "tiktok"] = "youtube"
    mode: Literal["moments", "marathon", "series"] = "moments"
    parts: int = Field(0, ge=0, le=6)  # Part series: how many parts (0 = automatic, 3-5)
    part_len: Literal["short", "normal", "long"] = "normal"
    format: Literal["vertical", "original"] = "vertical"
    layout: Literal["fit", "fill"] = "fit"
    captions: bool = True
    caption_style: CAPTION_STYLES = "highlight"
    headline: Literal["none", "pop", "bar"] = "pop"
    headline_text: str | None = Field(None, max_length=140)
    zoom: bool = True
    cut_pauses: bool = False
    focus: Literal["streamer", "action"] = "streamer"
    skip_intro: int = Field(30, ge=0, le=900)
    fast: bool = False  # download only the sound to scan, then only each clip's video; clips made in parallel
    accuracy: Literal["fast", "accurate"] = "fast"
    listen: Literal["auto", "all", "off"] = "auto"  # without captions: the best parts of a long video, all, or none
    range_start: str | None = Field(None, max_length=12)
    range_end: str | None = Field(None, max_length=12)

    @model_validator(mode="after")
    def check(self):
        if self.max_len < self.min_len:
            raise ValueError("Longest clip length must be at least the shortest length.")
        if self.platform == "youtube" and self.max_len > worker.SHORTS_MAX:
            raise ValueError("YouTube Shorts can be at most 3 minutes, so the longest clip can be 180 seconds. "
                             "Switch to TikTok mode for longer clips.")
        if self.parts == 1:
            raise ValueError("A series needs at least 2 parts.")
        for v in (self.range_start, self.range_end):
            if v:
                worker.parse_time(v)
        return self


class FromLink(BaseModel):
    url: str = Field(..., max_length=2000)
    settings: Settings = Settings()


MAX_BATCH = 5
BATCH_CLIPS = 3  # clips per link when "How many clips" is Auto


class Batch(BaseModel):
    urls: list[str] = Field(..., min_length=1, max_length=MAX_BATCH)
    settings: Settings = Settings(fast=True)


class KitText(BaseModel):
    title: str = Field(..., max_length=100)
    description: str = Field("", max_length=4500)
    caption: str = Field("", max_length=2000)


class ClipStyle(BaseModel):
    captions: bool | None = None
    caption_style: CAPTION_STYLES | None = None
    headline: str | None = Field(None, max_length=140)
    headline_style: Literal["none", "pop", "bar"] | None = None
    zoom: bool | None = None
    cut_pauses: bool | Literal["gentle"] | None = None  # "gentle": long clips, only real dead air is cut
    cold_open: bool | None = None                       # start with a short preview of the best moment


class Adjust(BaseModel):
    start: float | None = Field(None, ge=0)
    end: float | None = Field(None, gt=0)
    style: ClipStyle | None = None
    caption_text: str | None = Field(None, max_length=20000)


class PastedTranscript(BaseModel):
    text: str = Field(..., min_length=1, max_length=3_000_000)


class Vote(BaseModel):
    vote: Literal[-1, 0, 1]


class TopItem(BaseModel):
    kind: Literal["clip", "file"]
    project: str | None = Field(None, pattern=r"^[a-f0-9]{12}$")
    n: int | None = Field(None, ge=1, le=100)
    id: str | None = Field(None, pattern=r"^[a-f0-9]{12}$")
    label: str = Field("", max_length=40)

    @model_validator(mode="after")
    def check(self):
        if self.kind == "clip" and (not self.project or not self.n):
            raise ValueError("A clip item needs its project and clip number.")
        if self.kind == "file" and not self.id:
            raise ValueError("A file item needs its upload id.")
        return self


class TopList(BaseModel):
    title: str = Field("", max_length=120)
    subtitle: str = Field("", max_length=60)
    order: Literal["countdown", "ascending"] = "countdown"
    captions: bool = True
    caption_style: CAPTION_STYLES = "yellow"
    max_seconds: float = Field(20, ge=5, le=90)
    layout: Literal["fit", "fill"] = "fit"
    zoom: bool = True
    cut_pauses: bool = False
    accuracy: Literal["fast", "accurate"] = "fast"
    items: list[TopItem] = Field(..., min_length=2, max_length=15)


def _get(pid: str) -> dict:
    try:
        return store.get(pid)
    except KeyError:
        raise HTTPException(404, "Project not found")


_tcache: dict[str, tuple[float, dict | None]] = {}


def _transcript_cached(pid: str) -> dict | None:
    f = store.project_dir(pid) / "transcript.json"
    if not f.exists():
        return None
    m = f.stat().st_mtime
    if pid not in _tcache or _tcache[pid][0] != m:
        _tcache.clear()
        _tcache[pid] = (m, worker._transcript(f.parent))
    return _tcache[pid][1]


def _public(p: dict) -> dict:
    """Adds each clip's caption words as editable text."""
    p["has_pasted_transcript"] = (store.project_dir(p["id"]) / "transcript_user.json").exists()
    if p["source"]["kind"] != "top" and p.get("clips"):
        tr = _transcript_cached(p["id"])
        for c in p["clips"]:
            c["caption_text"] = " ".join(w["word"].strip() for w in worker.clip_words(tr, c))
        posted = {v["clip"]["n"]: v for v in insights.videos() if v["clip"] and v["clip"]["project"] == p["id"]}
        for c in p["clips"]:
            if v := posted.get(c["n"]):
                c["youtube"] = {k: v.get(k) for k in ("id", "views", "likes", "watched_pct", "times", "published")}
    return p


class StorageSettings(BaseModel):
    enabled: bool | None = None
    keep_downloads_h: Literal[1, 24, 72, 168] | None = None
    delete_after_days: Literal[0, 3, 7, 14, 30] | None = None
    max_gb: Literal[0, 5, 10, 20, 50, 100] | None = None


def _storage() -> dict:
    return {"settings": cleanup.settings(), "usage": cleanup.usage(), "last": cleanup.last()}


@app.get("/api/storage")
def storage():
    return _storage()


@app.put("/api/storage")
def storage_settings(body: StorageSettings):
    cleanup.save_settings({k: v for k, v in body.model_dump().items() if v is not None})
    return _storage()


@app.post("/api/storage/clean")
def storage_clean():
    r = cleanup.run("now", force=True)
    return {**_storage(), "result": r}


@app.get("/api/health")
def health():
    return {"ok": True, "ffmpeg": bool(shutil.which(os.environ.get("FFMPEG_BIN", "ffmpeg")))}


@app.get("/api/projects")
def list_projects():
    return [{k: p.get(k) for k in ("id", "title", "status", "message", "progress", "created", "source", "error")}
            | {"clip_count": len(p.get("clips") or []), "thumb": _thumb(p)} for p in store.list_projects()]


def _thumb(p: dict) -> str | None:
    if (store.project_dir(p["id"]) / "thumb.jpg").exists():
        return f"/api/projects/{p['id']}/thumb.jpg"
    return (p.get("info") or {}).get("thumbnail")


@app.post("/api/projects")
def from_link(body: FromLink):
    try:
        url = validate_url(body.url)
    except DownloadError as e:
        raise HTTPException(400, str(e))
    proj = store.create({"kind": "url", "url": url, "title": url}, body.settings.model_dump())
    worker.submit("process", proj["id"])
    return proj


@app.post("/api/batch")
def from_links(body: Batch):
    """Up to 5 links at once. Each becomes its own video (with its own page); they share a batch id."""
    urls: list[str] = []
    for i, u in enumerate(body.urls, 1):
        if not u.strip():
            continue
        try:
            u = validate_url(u)
        except DownloadError as e:
            raise HTTPException(400, f"Link {i}: {e}")
        if u not in urls:
            urls.append(u)
    if not urls:
        raise HTTPException(400, "Paste at least one link.")
    s = body.settings.model_dump()
    if "fast" not in body.settings.model_fields_set:
        s["fast"] = True  # several links: fast mode unless asked otherwise
    if s["clips"] <= 0:
        s["clips"] = BATCH_CLIPS if s["mode"] == "moments" else 1  # marathon: 1 long clip; series: 1 series
    bid = uuid.uuid4().hex[:12]
    ids = []
    for i, u in enumerate(urls):
        proj = store.create({"kind": "url", "url": u, "title": u, "batch": bid, "batch_index": i}, s)
        worker.submit("process", proj["id"])
        ids.append(proj["id"])
    return {"id": bid, "projects": ids}


def _batch(bid: str) -> list[dict]:
    if not store.ID_RE.match(bid):
        raise HTTPException(404, "Batch not found")
    ps = [p for p in store.list_projects() if p["source"].get("batch") == bid]
    if not ps:
        raise HTTPException(404, "Batch not found")
    return sorted(ps, key=lambda p: p["source"].get("batch_index", 0))


@app.get("/api/batch/{bid}")
def get_batch(bid: str):
    return {"id": bid, "projects": [{**_public(p), "thumb": _thumb(p)} for p in _batch(bid)]}


@app.get("/api/batch/{bid}/zip")
def zip_batch(bid: str):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as z:
        for i, p in enumerate(_batch(bid), 1):
            d = store.project_dir(p["id"]) / "clips"
            for c in p.get("clips") or []:
                f = d / (c.get("file") or "")
                if c.get("file") and f.exists():
                    z.write(f, f"{i}_{_safe(p['title'])}_clip{c['n']}.mp4")
    buf.seek(0)
    return StreamingResponse(buf, media_type="application/zip",
                             headers={"Content-Disposition": 'attachment; filename="clipdistrict_batch.zip"'})


@app.post("/api/projects/upload")
def from_upload(file: UploadFile = File(...), settings: str = Form("{}")):
    try:
        s = Settings.model_validate_json(settings or "{}")
    except ValueError as e:
        raise HTTPException(400, f"Invalid options: {e}")
    name = Path(file.filename or "video.mp4").name
    ext = Path(name).suffix.lower()
    if ext not in VIDEO_EXT:
        raise HTTPException(400, "That doesn't look like a video file (use MP4, MOV, MKV, WEBM, FLV or TS).")
    proj = store.create({"kind": "upload", "filename": name, "title": Path(name).stem}, s.model_dump())
    dest = store.project_dir(proj["id"]) / f"source{ext}"
    try:
        _save_upload(file, dest)
    except HTTPException:
        store.delete(proj["id"])
        raise
    worker.submit("process", proj["id"])
    return proj


@app.get("/api/projects/{pid}")
def get_project(pid: str):
    p = _get(pid)
    return {**_public(p), "expires_at": cleanup.expires_at(p)}


@app.post("/api/projects/{pid}/retry")
def retry(pid: str):
    p = _get(pid)
    if p["status"] in store.RUNNING:
        raise HTTPException(409, "This video is already being processed.")
    store.update(pid, status="queued", message="Waiting to start", progress=0.0, error=None)
    worker.submit("compile" if p["source"]["kind"] == "top" else "process", pid)
    return {"ok": True}


@app.delete("/api/projects/{pid}")
def delete_project(pid: str):
    p = _get(pid)
    if p["status"] in store.RUNNING and p["status"] != "queued":
        raise HTTPException(409, "Wait for this video to finish (or fail) before deleting it.")
    store.delete(pid)
    return {"ok": True}


@app.post("/api/projects/{pid}/clips/{n}/adjust")
def adjust(pid: str, n: int, body: Adjust):
    p = _get(pid)
    if p["status"] in store.RUNNING:
        raise HTTPException(409, "Wait until the current work on this video finishes.")
    clip = next((c for c in p.get("clips") or [] if c["n"] == n), None)
    if not clip:
        raise HTTPException(404, "Clip not found")
    payload: dict = {"n": n}
    if body.start is not None or body.end is not None:
        if body.start is None or body.end is None:
            raise HTTPException(400, "Give both a start and an end time.")
        dur = (p.get("media") or {}).get("duration") or 1e9
        if body.end > dur + 0.01 or body.end - body.start < 3 or body.end - body.start > 600:
            raise HTTPException(400, "Clips must be between 3 seconds and 10 minutes long, inside the video.")
        payload.update(start=body.start, end=min(body.end, dur))
    if body.style:
        payload["style"] = body.style.model_dump(exclude_none=True)
    if body.caption_text is not None:
        payload["caption_text"] = body.caption_text
    store.update(pid, status="queued", message=f"Updating clip {n}")
    worker.submit("rerender", pid, **payload)
    return {"ok": True}


@app.post("/api/projects/{pid}/transcript")
def paste_transcript(pid: str, body: PastedTranscript):
    """Plan B for captions: the user pastes the video's transcript (YouTube's "Show transcript" text, .srt or
    .vtt). It's lined up with the video by its timestamps and the clips are made again with captions."""
    p = _get(pid)
    if p["source"]["kind"] == "top":
        raise HTTPException(400, "Add transcripts to the original videos, not to a Top list.")
    if p["status"] in store.RUNNING:
        raise HTTPException(409, "Wait until the current work on this video finishes.")
    try:
        tr = subs.from_pasted(body.text)
    except ValueError as e:
        raise HTTPException(400, str(e))
    (store.project_dir(pid) / "transcript_user.json").write_text(json.dumps(tr))
    store.update(pid, status="queued", message="Adding captions from your transcript", progress=0.0, error=None)
    worker.submit("process", pid)
    return {"ok": True, "lines": len(tr["segments"]), "first": tr["segments"][0]["start"],
            "last": tr["segments"][-1]["end"]}


@app.delete("/api/projects/{pid}/transcript")
def remove_transcript(pid: str):
    _get(pid)
    (store.project_dir(pid) / "transcript_user.json").unlink(missing_ok=True)
    return {"ok": True}


@app.post("/api/projects/{pid}/clips/{n}/feedback")
def feedback(pid: str, n: int, body: Vote):
    """👍 / 👎 on a clip. The clip picker learns from these (see app/learn.py)."""
    with store._lock:
        p = _get(pid)
        if p["status"] in store.RUNNING:
            raise HTTPException(409, "Wait until this video finishes, then rate its clips.")
        clip = next((c for c in p.get("clips") or [] if c["n"] == n), None)
        if not clip:
            raise HTTPException(404, "Clip not found")
        learn.record(pid, n, body.vote, clip.get("features"), p["settings"].get("focus", "streamer"))
        clip["vote"] = body.vote
        store.save(p)
    return learn.summary()


@app.get("/api/learning")
def learning():
    return learn.summary()


@app.delete("/api/learning")
def reset_learning():
    store.DATA_DIR.joinpath("feedback.json").unlink(missing_ok=True)
    return learn.summary()


# ---- YouTube: how posted videos did (app/youtube.py, app/insights.py) ----

YT_COOKIE = "cd_youtube"


class GoogleClient(BaseModel):
    id: str = Field(..., max_length=300)
    secret: str = Field(..., max_length=300)


class ClipLink(BaseModel):
    key: str | None = Field(None, pattern=r"^[a-f0-9]{12}:\d{1,3}$")  # "<project>:<clip>", or None: not one of my clips


def _redirect_uri(request: Request) -> str:
    return f"{'https' if _https(request) else 'http'}://{request.headers.get('host', '')}/api/youtube/callback"


@app.get("/api/youtube")
def youtube_status(request: Request):
    return {**youtube.status(), "redirect_uri": _redirect_uri(request)}


@app.put("/api/youtube/client")
def youtube_client(body: GoogleClient, request: Request):
    if youtube.connected():
        raise HTTPException(409, "Disconnect the channel first.")
    try:
        youtube.save_client(body.id, body.secret)
    except youtube.YouTubeError as e:
        raise HTTPException(400, str(e))
    return youtube_status(request)


@app.post("/api/youtube/connect")
def youtube_connect(request: Request):
    try:
        url, state = youtube.start_sign_in(_redirect_uri(request))
    except youtube.YouTubeError as e:
        raise HTTPException(400, str(e))
    r = JSONResponse({"url": url})
    # Ties the sign-in to this browser: a link made by someone else can't connect their channel here.
    r.set_cookie(YT_COOKIE, state, max_age=youtube.STATE_S, httponly=True, samesite="lax", secure=_https(request),
                 path="/api/youtube")
    return r


@app.get("/api/youtube/callback")
def youtube_callback(request: Request, state: str = "", code: str = "", error: str = ""):
    if not state or not hmac.compare_digest(state.encode(), request.cookies.get(YT_COOKIE, "").encode()):
        raise HTTPException(400, "This sign-in wasn't started from this browser. Open the Performance page and try again.")
    try:
        if error or not code:
            raise youtube.YouTubeError("You closed Google's window before allowing access."
                                       if error == "access_denied" else f"Google said: {error[:100] or 'no code'}")
        youtube.finish_sign_in(state, code)
        threading.Thread(target=youtube.sync, args=(True,), daemon=True).start()  # after any update still running
    except youtube.YouTubeError as e:
        youtube.set_error(str(e))
    # A page that moves on by itself, not a redirect: then the browser sends the owner's sign-in cookie again.
    r = HTMLResponse('<!doctype html><meta charset="utf-8"><meta http-equiv="refresh" content="0;url=/#/performance">'
                     '<title>ClipDistrict</title><body style="background:#090b10">', headers={"Cache-Control": "no-store"})
    r.delete_cookie(YT_COOKIE, path="/api/youtube")
    return r


@app.post("/api/youtube/sync")
def youtube_sync(request: Request):
    if not youtube.connected():
        raise HTTPException(409, "Connect your YouTube channel first.")
    threading.Thread(target=youtube.sync, daemon=True).start()
    return {**youtube_status(request), "syncing": True}


@app.delete("/api/youtube")
def youtube_disconnect(request: Request, forget_client: bool = False):
    youtube.disconnect(forget_client)
    return youtube_status(request)


@app.get("/api/performance")
def performance(tz: str = ""):
    return insights.report(tz[:60])


@app.get("/api/performance/{vid}")
def performance_video(vid: str):
    try:
        return youtube.details(vid)
    except KeyError:
        raise HTTPException(404, "That video isn't in your channel's list.")
    except youtube.YouTubeError as e:
        raise HTTPException(502, str(e))


@app.put("/api/performance/{vid}/clip")
def performance_link(vid: str, body: ClipLink):
    try:
        youtube.link(vid, body.key)
    except KeyError:
        raise HTTPException(404, "That video or clip isn't known any more.")
    return {"ok": True}


@app.get("/api/preview/headline.png")
def headline_preview(text: str = "", style: Literal["pop", "bar"] = "pop"):
    """Exactly how a headline will look on the video."""
    from fastapi import Response

    from app import overlays
    text = text.strip()[:140]
    if not text:
        raise HTTPException(400, "No text")
    buf = io.BytesIO()
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        f = Path(tmp) / "h.png"
        overlays.title_png(text, f, style=style)
        buf.write(f.read_bytes())
    return Response(buf.getvalue(), media_type="image/png", headers={"Cache-Control": "max-age=300"})


@app.get("/api/projects/{pid}/thumb.jpg")
def project_thumb(pid: str):
    f = store.project_dir(pid) / "thumb.jpg" if store.ID_RE.match(pid) else None
    if not f or not f.exists():
        raise HTTPException(404)
    return FileResponse(f)


@app.get("/api/projects/{pid}/clips/{name}")
def clip_file(pid: str, name: str, download: bool = False):
    p = _get(pid)
    stem, _, ext = name.rpartition(".")
    ok_clip = stem.startswith("clip_") and stem[5:].isdigit()
    if ext not in ("mp4", "jpg") or not (ok_clip or stem == "top"):
        raise HTTPException(404)
    f = store.project_dir(pid) / "clips" / name
    if not f.exists():
        raise HTTPException(404)
    if download and ext == "mp4":
        suffix = "" if stem == "top" else f"_clip{stem[5:]}"
        return FileResponse(f, media_type="video/mp4", filename=f"{_safe(p['title'])}{suffix}.mp4")
    return FileResponse(f)


@app.get("/api/projects/{pid}/zip")
def zip_clips(pid: str):
    p = _get(pid)
    d = store.project_dir(pid) / "clips"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as z:
        for c in p.get("clips") or []:
            f = d / c.get("file", "")
            if c.get("file") and f.exists():
                z.write(f, f"{_safe(p['title'])}_clip{c['n']}.mp4")
    buf.seek(0)
    return StreamingResponse(buf, media_type="application/zip",
                             headers={"Content-Disposition": f'attachment; filename="{_safe(p["title"])}_clips.zip"'})


@app.get("/api/projects/{pid}/kit")
def get_kit(pid: str):
    p = _get(pid)
    return {**kit.kit_for(p), "custom": bool(p.get("kit")),
            "clips": [{"file": name, "when": kit.when(h), "n": c["n"], "part": c.get("part"), **t}
                      for name, _, t, _, c, h in kit.entries([p], lambda i: store.project_dir(i) / "clips")]}


@app.put("/api/projects/{pid}/kit")
def save_kit(pid: str, body: KitText):
    _get(pid)
    store.update(pid, kit=body.model_dump())
    return get_kit(pid)


@app.delete("/api/projects/{pid}/kit")
def reset_kit(pid: str):
    _get(pid)
    store.update(pid, kit=None)
    return get_kit(pid)


def _kit_response(projects: list[dict], name: str):
    if not any(c.get("file") for p in projects for c in p.get("clips") or []):
        raise HTTPException(409, "No clips are ready yet.")
    data = kit.build_zip(projects, lambda pid: store.project_dir(pid) / "clips")
    return Response(data, media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="{name}_upload_kit.zip"'})


@app.get("/api/projects/{pid}/kit.zip")
def kit_zip(pid: str):
    p = _get(pid)
    return _kit_response([p], _safe(p["title"]))


@app.get("/api/batch/{bid}/kit.zip")
def batch_kit_zip(bid: str):
    return _kit_response(_batch(bid), "clipdistrict_batch")


@app.get("/api/clips")
def all_clips():
    """Every finished clip, for picking what goes into a Top list."""
    out = []
    for p in store.list_projects():
        if p["source"]["kind"] == "top":
            continue
        for c in p.get("clips") or []:
            if c.get("file"):
                out.append({"project": p["id"], "project_title": p["title"], "n": c["n"], "score": c["score"],
                            "quote": c.get("quote"), "duration": c["duration"], "version": c.get("version"),
                            "category": (c.get("posts") or {}).get("category"),
                            "thumb": f"/api/projects/{p['id']}/clips/clip_{c['n']}.jpg?v={c.get('version', 0)}"})
    return out


@app.post("/api/top/files")
def top_file(file: UploadFile = File(...)):
    name = Path(file.filename or "video.mp4").name
    ext = Path(name).suffix.lower()
    if ext not in VIDEO_EXT:
        raise HTTPException(400, "That doesn't look like a video file (use MP4, MOV, MKV, WEBM, FLV or TS).")
    uid = uuid.uuid4().hex[:12]
    d = store.upload_dir(uid)
    d.mkdir(parents=True)
    src = d / f"source{ext}"
    try:
        _save_upload(file, src)
    except HTTPException:
        shutil.rmtree(d, ignore_errors=True)
        raise
    try:
        meta = probe(src)
        thumbnail(src, min(2.0, meta["duration"] / 2), d / "thumb.jpg")
    except MediaError:
        shutil.rmtree(d, ignore_errors=True)
        raise HTTPException(400, f"Couldn't read {name} as a video.")
    return {"id": uid, "name": name, "duration": round(meta["duration"], 1), "thumb": f"/api/top/files/{uid}/thumb.jpg"}


@app.get("/api/top/files/{uid}/thumb.jpg")
def top_file_thumb(uid: str):
    try:
        f = store.upload_dir(uid) / "thumb.jpg"
    except KeyError:
        raise HTTPException(404)
    if not f.exists():
        raise HTTPException(404)
    return FileResponse(f)


@app.post("/api/top")
def make_top(body: TopList):
    for it in body.items:
        if it.kind == "clip":
            p = _get(it.project)
            if not any(c["n"] == it.n and c.get("file") for c in p.get("clips") or []):
                raise HTTPException(400, f"Clip {it.n} of \"{p['title']}\" isn't available any more.")
        elif not store.upload_dir(it.id).exists():
            raise HTTPException(400, "One of the uploaded videos is missing. Add it again.")
    settings = body.model_dump(exclude={"items"})
    n = len(body.items)
    title = body.title.replace("*", "").strip() or f"Top {n}"
    proj = store.create({"kind": "top", "title": title}, settings)
    store.update(proj["id"], items=[i.model_dump() for i in body.items])
    worker.submit("compile", proj["id"])
    return proj


def _safe(title: str) -> str:
    keep = "".join(ch if ch.isalnum() or ch in " -_" else "" for ch in title).strip()
    return (keep[:60] or "clips").replace(" ", "_")


class FreshStatic(StaticFiles):
    """The interface is split into modules, so browsers must check for changes (cheap: usually a 304). Otherwise an
    update could mix old and new files."""
    def file_response(self, *args, **kwargs):
        r = super().file_response(*args, **kwargs)
        r.headers["Cache-Control"] = "no-cache"
        return r


app.mount("/", FreshStatic(directory=STATIC, html=True), name="static")
