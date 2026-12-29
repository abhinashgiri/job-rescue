# Job Rescue in server mode. Build from the repository root:
#   docker build -f deploy/Dockerfile -t jobrescue .
# This image has not been built or run by its authors; see deploy/README.md.
FROM python:3.12-slim-bookworm

# Playwright adds Chromium's own libraries further down. tzdata makes the variable TZ work;
# libatomic1 is needed by the Node program inside the Playwright package.
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      gosu libatomic1 openbox tini tzdata x11vnc xvfb \
      fonts-liberation fonts-noto-cjk fonts-noto-color-emoji fonts-noto-core \
 && rm -rf /var/lib/apt/lists/*

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PLAYWRIGHT_BROWSERS_PATH=/opt/ms-playwright

WORKDIR /app
COPY requirements.txt ./
RUN pip install -r requirements.txt \
 && python -m playwright install --with-deps chromium \
 && chmod -R a+rX /opt/ms-playwright \
 && rm -rf /var/lib/apt/lists/*

COPY jobrescue ./jobrescue
COPY deploy/entrypoint.sh /usr/local/bin/jobrescue-entrypoint
RUN chmod 755 /usr/local/bin/jobrescue-entrypoint \
 && useradd --create-home --uid 10001 app \
 && install -d -o app -g app -m 700 /data

# There is no keychain in a container, so secrets go to /data/secrets.json.
ENV JOBRESCUE_MODE=server \
    JOBRESCUE_HOME=/data \
    JOBRESCUE_NO_KEYRING=1 \
    JOBRESCUE_CHROMIUM_NO_SANDBOX=1 \
    JOBRESCUE_STARTUP_CHECK=1 \
    DISPLAY=:99

# Mount a persistent volume at /data. There is deliberately no VOLUME line: some hosts
# (Railway among them) refuse to build a Dockerfile that has one.
EXPOSE 8787

HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
  CMD ["python", "-c", "import os, urllib.request as r; r.urlopen('http://127.0.0.1:' + os.environ.get('PORT', '8787') + '/api/health', timeout=4)"]

# No USER line: the entrypoint starts as root only to hand /data to `app`, then drops to it.
ENTRYPOINT ["tini", "--", "jobrescue-entrypoint"]
