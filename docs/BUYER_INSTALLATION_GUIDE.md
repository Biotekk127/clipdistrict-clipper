# ClipDistrict: Buyer Installation Guide

This guide assumes you have only this package and a computer or server with Docker. You don't need the seller's
computer, accounts or credentials; none exist.

## What was tested (20 Dec 2026)
In a fresh directory, a clean clone of the acquisition branch was built from scratch on a Linux x86-64 machine with
Docker 29.9 (Compose v5.7). It used the production stack (app + Caddy HTTPS, `DOMAIN=localhost`, a generated password).

| Check | Result |
|---|---|
| Clone / extract | ✅ |
| Docker build (`Dockerfile.production`, pinned dependencies) | ✅ about 1.5 min |
| Containers start; app becomes healthy | ✅ `{"ok":true,"ffmpeg":true}` |
| HTTPS, and HTTP → HTTPS redirect | ✅ (308) |
| Password: none → 401, wrong → 401, right → 200 | ✅ |
| App port not reachable from the host (only Caddy) | ✅ |
| Security headers (HSTS, nosniff, X-Frame-Options) | ✅ |
| Upload a sample video → clips made | ✅ 2 clips, 1080×1920 H.264 + AAC (FFprobe) |
| Upload kit download | ✅ zip, 4 files |
| Cross-site request blocked; internal-network link rejected | ✅ 403 / rejected |
| Stop / start: data persists | ✅ 1 video, 2 clips still there after `down` / `up` |
| Full automated test suite from the clean clone (fresh venv from `requirements.txt` + lock) | ✅ **53 passed** (14.5 min) |

**Not tested in the clean environment** (the test machine blocks these hosts):
- real YouTube/Twitch downloads
- real YouTube caption fetching
- the first Whisper model download from huggingface.co (so that run had no speech captions)

These all work on the seller's Mac. Check them on your own machine with step 5 below.

The test environment needed one sandbox-only change unrelated to the product: its outbound proxy requires a custom
certificate, which was injected through a separate build file that is **not** shipped. On a normal machine or
server, the shipped files work as they are.

## 1. Requirements
- Docker Desktop (Mac/Windows) or Docker Engine 24+ with the Compose plugin (Linux).
- 4 GB RAM free (8 GB recommended), 20 GB+ disk.
- Internet the first time (Docker images, Python packages, the Whisper model).

## 2. Get the code
```bash
# from the bundle in SOURCE_CODE/
git clone clipdistrict-clipper.bundle clipdistrict && cd clipdistrict && git checkout acquisition-prep
# or unzip SOURCE_CODE/clipdistrict-clipper-source.zip and cd into it
```

## 3a. Run locally (simplest)
```bash
sh start.sh            # Mac/Linux; or: docker compose up -d --build
```
Open http://localhost:8080. The first build takes about 3–10 minutes.

## 3b. Run on a server with HTTPS
```bash
cp .env.example .env
nano .env              # DOMAIN=clips.example.com, APP_PASSWORD=<openssl rand -base64 18>
docker compose -f docker-compose.production.yml up -d --build
```
Point the domain's DNS A record at the server first, and open ports 80 and 443. See `DOCKER_DEPLOYMENT.md`.

## 4. First test (2 minutes)
1. Open the app (sign in if you set a password).
2. **Upload file** → choose `DEMO/sample-video.mp4` → **Get clips**.
3. Within about a minute the ranked moments appear, then the finished clips. Play one, then try **Download**,
   **Adjust**, **Captions & look** and **Upload kit**.

## 5. Check the network features (on your machine)
1. Paste a YouTube link to a video you own or have permission to use. Check that it downloads and that captions
   appear (YouTube captions or Whisper).
2. If downloads fail with a "bot" message on a cloud server, that's YouTube blocking data-center IPs: use uploads, or
   run from a home connection.

## 6. Run the automated tests (optional)
```bash
python3.13 -m venv .venv && .venv/bin/pip install -r requirements.txt -c requirements.lock pytest httpx
DATA_DIR=/tmp/clip-test .venv/bin/python -m pytest -q tests      # about 15 min on 2 CPUs; needs ffmpeg installed
```

## 7. Stop, update and back up
See `DOCKER_DEPLOYMENT.md` (stop/start, `git pull && … up -d --build`, volume backup commands).

## Help
Everything is in this package. If you get a support period from the seller, send questions with
`docker compose logs --tail 200` output.
