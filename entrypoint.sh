#!/bin/sh
# Starts as root only to make sure the data folder is writable, then runs as the 'app' user.
if [ "$(id -u)" = "0" ]; then
  mkdir -p /data
  [ "$(stat -c %u /data)" = "1000" ] || chown -R 1000:1000 /data 2>/dev/null || true
  exec setpriv --reuid=1000 --regid=1000 --init-groups sh /app/entrypoint.sh
fi
# YouTube changes often; keeping the downloader current keeps links working.
if [ "${AUTO_UPDATE_DOWNLOADER:-1}" = "1" ]; then
  echo "Checking for downloader updates..."
  timeout 90 pip install -q --upgrade "yt-dlp[default]" >/dev/null 2>&1 || echo "Downloader update skipped (offline?)"
fi
exec uvicorn app.main:app --host 0.0.0.0 --port 8000
