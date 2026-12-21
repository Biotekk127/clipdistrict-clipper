#!/bin/sh
# Start ClipDistrict Clipper (macOS / Linux). Needs Docker Desktop running.
set -e
cd "$(dirname "$0")"
if ! docker info >/dev/null 2>&1; then
  echo "Docker isn't running. Open Docker Desktop, wait for 'Engine running', then run this again."; exit 1
fi
# The earlier, bigger ClipDistrict Studio used the same port. Stop it (nothing is deleted).
if docker ps --format '{{.Names}}' | grep -q '^clipdistrict-caddy-1$'; then
  echo "Stopping the old ClipDistrict Studio so this one can use port 8080..."
  docker compose -p clipdistrict stop >/dev/null 2>&1 || true
fi
mkdir -p data
# Owner password: asked once, kept only in .env on this computer (never uploaded to GitHub).
if ! grep -qs '^APP_PASSWORD=..*' .env; then
  echo ""
  echo "Choose an owner password. The app will ask for it before anyone can use it."
  echo "(Leave it empty and press Enter to run without a password.)"
  while :; do
    printf "Owner password: "; stty -echo 2>/dev/null || true; read -r pw; stty echo 2>/dev/null || true; echo ""
    [ -z "$pw" ] && break
    case "$pw" in *\'*) echo "Please don't use the ' character."; continue ;; esac
    printf "Type it again: "; stty -echo 2>/dev/null || true; read -r pw2; stty echo 2>/dev/null || true; echo ""
    [ "$pw" = "$pw2" ] && break
    echo "They didn't match. Try again."
  done
  if [ -n "$pw" ]; then
    touch .env && chmod 600 .env
    grep -v '^APP_PASSWORD=' .env > .env.tmp 2>/dev/null || true
    printf "APP_PASSWORD='%s'\n" "$pw" >> .env.tmp && mv .env.tmp .env && chmod 600 .env
    echo "Saved. To change it later, edit APP_PASSWORD in the .env file here and run this again."
  fi
  unset pw pw2
fi
echo "Building and starting (the first time takes a few minutes)..."
docker compose up -d --build
# Each update leaves the previous app image behind (about 1.5 GB). Remove those leftovers; nothing else is touched.
docker image prune -f >/dev/null 2>&1 || true
echo "Waiting for the app..."
i=0
until curl -fsS "http://localhost:${PORT:-8080}/api/health" >/dev/null 2>&1; do
  i=$((i+1)); [ $i -gt 120 ] && { echo "Still not up. See: docker compose logs"; exit 1; }; sleep 2
done
echo ""
echo "ClipDistrict Clipper is running: http://localhost:${PORT:-8080}"
command -v open >/dev/null && open "http://localhost:${PORT:-8080}" || true
