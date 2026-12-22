"""Projects live as folders on disk: data/projects/<id>/project.json plus media files."""
from __future__ import annotations

import json
import os
import re
import shutil
import threading
import time
import uuid
from pathlib import Path

DATA_DIR = Path(os.environ.get("DATA_DIR", "./data")).resolve()
PROJECTS = DATA_DIR / "projects"
MODELS = DATA_DIR / "models"
UPLOADS = DATA_DIR / "uploads"  # videos added straight to a Top list
ID_RE = re.compile(r"^[a-f0-9]{12}$")
RUNNING = {"queued", "downloading", "preparing", "transcribing", "analyzing", "rendering"}

_lock = threading.RLock()

DEFAULT_SETTINGS = {
    "clips": 0, "min_len": 15, "max_len": 60, "format": "vertical", "layout": "fit",
    "captions": True, "caption_style": "highlight", "accuracy": "fast", "range_start": None, "range_end": None,
    "headline": "pop", "headline_text": None, "zoom": True, "cut_pauses": False, "focus": "streamer", "skip_intro": 30,
    "fast": False, "platform": "youtube", "mode": "moments", "listen": "auto", "parts": 0, "part_len": "normal",
}


def init() -> None:
    PROJECTS.mkdir(parents=True, exist_ok=True)
    MODELS.mkdir(parents=True, exist_ok=True)
    UPLOADS.mkdir(parents=True, exist_ok=True)
    # Anything that was mid-way when the app stopped can't resume: mark it so the user can retry.
    for p in list_projects():
        if p["status"] in RUNNING:
            update(p["id"], status="failed", message="Stopped because the app was restarted. Click Retry.")


def project_dir(pid: str) -> Path:
    if not ID_RE.match(pid):
        raise KeyError(pid)
    return PROJECTS / pid


def upload_dir(uid: str) -> Path:
    if not ID_RE.match(uid):
        raise KeyError(uid)
    return UPLOADS / uid


def create(source: dict, settings: dict) -> dict:
    pid = uuid.uuid4().hex[:12]
    d = project_dir(pid)
    (d / "clips").mkdir(parents=True)
    proj = {
        "id": pid, "created": time.time(), "status": "queued", "message": "Waiting to start",
        "progress": 0.0, "source": source, "settings": settings, "title": source.get("title") or "Untitled",
        "info": {}, "clips": [], "notes": [], "error": None,
    }
    save(proj)
    return proj


def save(proj: dict) -> None:
    with _lock:
        d = project_dir(proj["id"])
        tmp = d / "project.json.tmp"
        tmp.write_text(json.dumps(proj, indent=1))
        tmp.replace(d / "project.json")


def get(pid: str) -> dict:
    with _lock:
        f = project_dir(pid) / "project.json"
        if not f.exists():
            raise KeyError(pid)
        return json.loads(f.read_text())


def update(pid: str, **fields) -> dict:
    with _lock:
        proj = get(pid)
        proj.update(fields)
        save(proj)
        return proj


def list_projects() -> list[dict]:
    out = []
    if not PROJECTS.exists():
        return out
    for d in PROJECTS.iterdir():
        f = d / "project.json"
        if ID_RE.match(d.name) and f.exists():
            try:
                out.append(json.loads(f.read_text()))
            except (OSError, ValueError):
                continue
    return sorted(out, key=lambda p: p["created"], reverse=True)


def delete(pid: str) -> None:
    with _lock:
        shutil.rmtree(project_dir(pid), ignore_errors=True)
