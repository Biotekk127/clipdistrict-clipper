# ClipDistrict: Docker Deployment

There are two configurations. Both build from the same source.

| | Local (`docker-compose.yml`) | Production (`docker-compose.production.yml`) |
|---|---|---|
| Who it's for | One person on their own computer | A public server, demo or hosted service |
| Dockerfile | `Dockerfile` | `Dockerfile.production` (fully pinned with `requirements.lock`) |
| Reachable at | `http://localhost:8080`, this computer only | `https://<DOMAIN>` through Caddy |
| HTTPS | No (not needed on localhost) | Yes, automatic Let's Encrypt certificates |
| Owner password | Asked once by `start.sh` (optional) | `APP_PASSWORD` (strongly recommended) |
| Data | `./data` folder | Docker named volume `clipper-data` |
| Downloader updates | yt-dlp self-updates at start | Off. Update by rebuilding |
| Restart policy | `unless-stopped` | `always` |
| Logs | Docker default | json-file, 10 MB × 5 per container |

## Services
- **clipper**: Python 3.13, FastAPI/Uvicorn on port 8000 inside the container, FFmpeg and faster-whisper.
  - Starts as root only to fix ownership of `/data`, then drops to UID 1000 (`entrypoint.sh`).
  - Health check: `GET /api/health` (returns `{"ok":true,"ffmpeg":true}`).
  - In production it has **no published port**; only Caddy can reach it.
- **caddy** (production only): `caddy:2.10-alpine`, ports 80/443 (TCP and UDP for HTTP/3).
  - Redirects HTTP to HTTPS, adds HSTS, nosniff, X-Frame-Options and Referrer-Policy headers, compresses responses,
    allows uploads up to 8 GB and 30-minute requests.
  - Starts only once the app is healthy.

There is **no database server** and no Redis/queue container. Data is JSON plus media files on the volume, and jobs
run in a worker pool inside the app (see `TECHNICAL_ARCHITECTURE.md`).

## Requirements
- Docker Engine 24+ with the Compose v2 plugin (or Docker Desktop).
- x86-64 or ARM64 (Apple Silicon, Graviton). All Python wheels exist for both.
- Server: **2 vCPU / 4 GB RAM minimum** (4 vCPU / 8 GB recommended for long videos), and 40 GB+ disk.
- Production: a domain name with an A/AAAA record pointing at the server, and ports 80 and 443 open.

## Local start
```bash
sh start.sh                    # or: docker compose up -d --build
```
Open http://localhost:8080. Stop with `docker compose down`; data stays in `./data`.

## Production start
```bash
cp .env.example .env
# edit .env: DOMAIN=clips.yourdomain.com and APP_PASSWORD=<openssl rand -base64 18>
docker compose -f docker-compose.production.yml up -d --build
docker compose -f docker-compose.production.yml ps        # both services "healthy"/"running"
```
Open `https://<DOMAIN>` and enter `APP_PASSWORD` on the owner sign-in screen. Caddy gets the
certificate on the first request; that can take up to a minute.

**Stop / start / update**
```bash
docker compose -f docker-compose.production.yml stop        # stop (keeps data)
docker compose -f docker-compose.production.yml start
git pull && docker compose -f docker-compose.production.yml up -d --build   # update
```

## Configuration (`.env`)
| Variable | Default | Meaning |
|---|---|---|
| `DOMAIN` | (required in production) | Domain for HTTPS |
| `APP_PASSWORD` | empty | Owner password. Shows a sign-in screen; signed-in browsers stay signed in for 30 days; 5 wrong tries in 15 min from one address are blocked. Empty means no password |
| `APP_USER` | `clipdistrict` | User name for scripts that use HTTP Basic (`curl -u clipdistrict:PASSWORD`) |
| `MAX_UPLOAD_MB` | 4096 in the example (0 = no limit) | Largest upload |
| `LINK_HOSTS` | empty | Extra sites allowed for links (comma-separated) |
| `ALLOW_ANY_LINK` | 0 | 1 lifts the link allowlist (not advised on servers) |
| `DISABLE_LINKS` | 0 | 1 turns links off (uploads only); recommended for public demos |
| `AUTO_UPDATE_DOWNLOADER` | 0 in production | 1 updates yt-dlp from PyPI at every start |
| `LOG_LEVEL` | INFO | DEBUG / INFO / WARNING |
| `PORT` | 8080 | Local compose only |

No other secrets exist. **Never commit `.env`**; it's already in `.gitignore` and `.dockerignore`.

## Persistent data
| Volume | Holds | Back up? |
|---|---|---|
| `clipper-data` (`/data`) | `projects/` (each video's `project.json`, source media, clips), `uploads/`, `models/` (Whisper cache), `feedback.json`, `cleanup.json` | Yes, except `models/`, which re-downloads |
| `caddy-data` | TLS certificates and keys | Optional (Caddy re-issues them) |
| `caddy-config` | Caddy runtime config | No |

The built-in clean-up deletes downloaded source videos after 1 day and whole projects after 14 days by default
(configurable in the Storage panel). This keeps the disk from filling.

## Backup and restore
```bash
# backup (small: skip the model cache)
docker run --rm -v clipdistrict-production_clipper-data:/data -v "$PWD":/b alpine \
  tar czf /b/clipdistrict-data-$(date +%F).tgz --exclude=./models -C /data .
# restore
docker compose -f docker-compose.production.yml stop clipper
docker run --rm -v clipdistrict-production_clipper-data:/data -v "$PWD":/b alpine \
  sh -c "cd /data && tar xzf /b/clipdistrict-data-YYYY-MM-DD.tgz"
docker compose -f docker-compose.production.yml start clipper
```

## Logs and troubleshooting
```bash
docker compose -f docker-compose.production.yml logs -f clipper
docker compose -f docker-compose.production.yml logs caddy | grep -i -E "error|certificate"
```
| Symptom | Cause / fix |
|---|---|
| Caddy can't get a certificate | DNS doesn't point at the server yet, or port 80/443 is blocked |
| "Sign in to confirm you're not a bot" for YouTube links | YouTube blocks many data-center IPs. Use uploads, or run on a residential connection |
| Links stopped working | yt-dlp is out of date. Rebuild with a newer pin, or set `AUTO_UPDATE_DOWNLOADER=1` |
| No captions | The Whisper model couldn't download (needs huggingface.co once), or the video has no speech |
| Jobs marked "Stopped because the app was restarted" | Jobs don't survive restarts. Click Retry |

## Reproducibility
`requirements.lock` pins every Python package (51 lines, made with `pip freeze` in a clean venv). The base image is
`python:3.13-slim-bookworm`; pin it by digest if byte-for-byte rebuilds matter. Debian packages follow bookworm
security updates.
