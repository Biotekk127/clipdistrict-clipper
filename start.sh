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
