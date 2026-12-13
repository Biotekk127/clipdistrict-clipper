FROM python:3.13-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 \
    DATA_DIR=/data HF_HOME=/data/models PATH=/venv/bin:$PATH

RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg fontconfig fonts-inter fonts-noto-color-emoji \
 && rm -rf /var/lib/apt/lists/* \
 && useradd --create-home --uid 1000 app \
 && mkdir -p /data /venv && chown app:app /data /venv

USER app
COPY --chown=app:app requirements.txt /tmp/requirements.txt
RUN python -m venv /venv && pip install -r /tmp/requirements.txt && chmod +x /venv/bin/deno

WORKDIR /app
COPY --chown=app:app app ./app
COPY --chown=app:app entrypoint.sh ./
USER root
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=90s CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/api/health')"
ENTRYPOINT ["sh", "/app/entrypoint.sh"]
