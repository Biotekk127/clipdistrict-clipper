"""Automatic clean-up, so downloads never fill the disk.

What takes space, biggest first: the full downloaded videos (source.*), then finished clips. The rules, run every
few minutes and before every new download:

1. Leftovers from interrupted downloads (*.part, *.ytdl, temp files) and old Top-list uploads are removed.
2. Downloaded full videos of finished link projects are removed after `keep_downloads_h` hours. Clips stay, and
   Adjust / Redo still work: they re-download just the piece they need.
3. Whole videos (their clips included) are removed `delete_after_days` days after they were made (0 = never).
4. Over the storage limit, or when the disk is nearly full: downloaded videos go first (oldest first), then
   uploaded source videos, then whole finished videos, oldest first, until there's room.

Nothing that is being worked on is ever touched, and the speech model is never deleted.
"""
from __future__ import annotations

import json
import logging
import shutil
import threading
import time
from pathlib import Path

from app import store

log = logging.getLogger("clipper.cleanup")

GB = 1024 ** 3
DEFAULTS = {"enabled": True, "keep_downloads_h": 24, "delete_after_days": 14, "max_gb": 20}
CHOICES = {"keep_downloads_h": (1, 24, 72, 168), "delete_after_days": (0, 3, 7, 14, 30),
           "max_gb": (0, 5, 10, 20, 50, 100)}
MIN_FREE_GB = 3          # keep at least this much of the disk free
EVERY_S = 600            # how often the automatic clean-up runs
LEFTOVER_AGE_S = 3 * 3600
UPLOAD_AGE_S = 3 * 86400

_lock = threading.Lock()
_last: dict = {}


def _file() -> Path:
    return store.DATA_DIR / "cleanup.json"


def settings() -> dict:
    try:
        saved = json.loads(_file().read_text())
    except (OSError, ValueError):
        saved = {}
    out = dict(DEFAULTS)
    for k, v in saved.items():
        if k == "enabled":
            out[k] = bool(v)
        elif k in CHOICES and v in CHOICES[k]:
            out[k] = v
    return out


def save_settings(new: dict) -> dict:
    s = {**settings(), **new}
    store.DATA_DIR.mkdir(parents=True, exist_ok=True)
    _file().write_text(json.dumps(s))
    return s


def size_of(path: Path) -> int:
    if path.is_file():
        return path.stat().st_size
    total = 0
    for f in path.rglob("*"):
        try:
            if f.is_file():
                total += f.stat().st_size
        except OSError:
            pass
    return total


def usage() -> dict:
    videos = size_of(store.PROJECTS) if store.PROJECTS.exists() else 0
    uploads = size_of(store.UPLOADS) if store.UPLOADS.exists() else 0
    models = size_of(store.MODELS) if store.MODELS.exists() else 0
    disk = shutil.disk_usage(store.DATA_DIR)
    return {"videos": videos + uploads, "models": models, "total": videos + uploads + models,
            "free": disk.free, "disk": disk.total}


def _idle(p: dict) -> bool:
    return p["status"] not in store.RUNNING


def _age(p: dict) -> float:
    """Seconds since the project was last worked on."""
    f = store.project_dir(p["id"]) / "project.json"
    try:
        return time.time() - max(p.get("created", 0), f.stat().st_mtime)
    except OSError:
        return time.time() - p.get("created", 0)


def _sources(d: Path) -> list[Path]:
    """The big re-downloadable files: the full video and fast-mode clip pieces."""
    return [f for f in list(d.glob("source.*")) + list(d.glob("part_*")) if f.is_file()]


def _rm(files: list[Path]) -> int:
    freed = 0
    for f in files:
        try:
            n = f.stat().st_size
            f.unlink()
            freed += n
        except OSError:
            pass
    return freed


def _drop_project(p: dict) -> int:
    d = store.project_dir(p["id"])
    n = size_of(d)
    store.delete(p["id"])
    return n


def expires_at(p: dict, s: dict | None = None) -> float | None:
    """When a finished video (and its clips) will be removed automatically, or None."""
    s = s or settings()
    if not s["enabled"] or not s["delete_after_days"] or not _idle(p):
        return None
    f = store.project_dir(p["id"]) / "project.json"
    try:
        last = max(p.get("created", 0), f.stat().st_mtime)
    except OSError:
        last = p.get("created", 0)
    return last + s["delete_after_days"] * 86400


def run(reason: str = "auto", need_bytes: int = 0, force: bool = False) -> dict:
    """One clean-up pass. need_bytes: room wanted right now (before a download). Returns what was freed."""
    s = settings()
    if not s["enabled"] and not force:
        return {"freed": 0, "removed_videos": 0, "removed_downloads": 0, "skipped": True}
    with _lock:
        freed = removed_videos = removed_downloads = 0
        now = time.time()
        projects = store.list_projects()
        busy_batches = {p["source"].get("batch") for p in projects if not _idle(p) and p["source"].get("batch")}

        # 1. leftovers
        for p in projects:
            if not _idle(p):
                continue
            d = store.project_dir(p["id"])
            junk = [f for pat in ("*.part", "*.ytdl", "*.tmp", "*.temp.*", "clips/*_hook.mp4", "clips/*_main.mp4")
                    for f in d.glob(pat) if f.is_file() and now - f.stat().st_mtime > LEFTOVER_AGE_S]
            freed += _rm(junk)
        if store.UPLOADS.exists():
            for u in store.UPLOADS.iterdir():
                try:
                    if u.is_dir() and now - u.stat().st_mtime > UPLOAD_AGE_S:
                        freed += size_of(u)
                        shutil.rmtree(u, ignore_errors=True)
                except OSError:
                    pass

        # 2. downloaded full videos of finished link projects
        for p in projects:
            if _idle(p) and p["source"]["kind"] == "url" and _age(p) > s["keep_downloads_h"] * 3600:
                files = _sources(store.project_dir(p["id"]))
                if files:
                    freed += _rm(files)
                    removed_downloads += 1

        # 3. old videos
        if s["delete_after_days"]:
            for p in list(projects):
                if (_idle(p) and p["source"].get("batch") not in busy_batches
                        and _age(p) > s["delete_after_days"] * 86400):
                    freed += _drop_project(p)
                    removed_videos += 1
                    projects.remove(p)

        # 4. over the limit or the disk is nearly full: free space, oldest first
        def short() -> bool:
            u = usage()
            over = s["max_gb"] and u["total"] > s["max_gb"] * GB
            low = u["free"] < MIN_FREE_GB * GB + need_bytes
            return bool(over or low)

        if short():
            oldest = sorted((p for p in projects if _idle(p) and p["source"].get("batch") not in busy_batches),
                            key=lambda p: -_age(p))
            for kind in ("url", "upload"):  # downloads first: they can be fetched again
                for p in oldest:
                    if not short():
                        break
                    if p["source"]["kind"] != kind:
                        continue
                    files = _sources(store.project_dir(p["id"]))
                    if files:
                        freed += _rm(files)
                        removed_downloads += 1
                        if kind == "upload":
                            try:
                                store.update(p["id"], notes=(p.get("notes") or []) + [
                                    "The uploaded video was removed to free space. The clips are kept; to change "
                                    "them, add the video again."])
                            except KeyError:
                                pass
            for p in oldest:  # still short: whole finished videos, oldest first (never the newest one)
                if not short() or p is oldest[-1]:
                    break
                freed += _drop_project(p)
                removed_videos += 1

        result = {"freed": freed, "removed_videos": removed_videos, "removed_downloads": removed_downloads,
                  "at": now, "reason": reason}
        if freed:
            log.info("clean-up (%s) freed %.1f MB: %d downloads, %d videos", reason, freed / 1e6,
                     removed_downloads, removed_videos)
            _last.clear()
            _last.update(result)
        return result


def last() -> dict:
    return dict(_last)


def start() -> None:
    def loop():
        time.sleep(30)
        while True:
            try:
                run("auto")
            except Exception:  # never let the clean-up stop the app
                log.exception("clean-up failed")
            time.sleep(EVERY_S)
    threading.Thread(target=loop, name="cleanup", daemon=True).start()
