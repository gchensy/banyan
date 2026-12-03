# syntax=docker/dockerfile:1
# Banyan in one process on one port: the exported UI, /api/v1 and (later) /mcp (docs/13 §3).
#
#   docker build -t banyan .
#   docker run -d --name banyan -p 127.0.0.1:8010:8010 -v banyan-data:/data banyan
#
# No keys to generate first: they are created in /data/secrets.env on first start and read back on
# every later start, so a container recreated on the same volume still decrypts stored tokens.
# --build-arg WITH_FFMPEG=1 adds ffprobe, which fills in video width, height and duration; without
# it those fields stay empty and the image stays small.

ARG PYTHON_IMAGE=python:3.12-slim

# 1. The static export of web/ (docs/10 §10).
FROM node:22-slim AS web-builder
ENV NEXT_TELEMETRY_DISABLED=1
WORKDIR /web
COPY web/package.json web/pnpm-lock.yaml ./
# The pnpm that package.json pins in "packageManager", installed with npm rather than corepack,
# which is leaving Node.
RUN npm install --global --no-fund --no-audit "$(node -p 'require("./package.json").packageManager')" \
    && pnpm install --frozen-lockfile
COPY web/ ./
RUN pnpm build

# 2. The backend and its dependencies in a virtualenv, at the path it keeps in the runtime image.
FROM ${PYTHON_IMAGE} AS py-builder
COPY --from=ghcr.io/astral-sh/uv:0.11.26 /uv /bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/app/.venv
WORKDIR /src
COPY backend/pyproject.toml backend/uv.lock backend/README.md ./
# Dependencies first, in their own layer: they change far less often than the code.
RUN uv sync --locked --no-dev --no-install-project
COPY backend/banyan ./banyan
RUN uv sync --locked --no-dev --no-editable

# 3. Runtime: Python, the virtualenv and the export. No Node, no build tools.
FROM ${PYTHON_IMAGE} AS runtime
ARG WITH_FFMPEG=0
RUN if [ "$WITH_FFMPEG" = 1 ]; then \
        apt-get update && apt-get install -y --no-install-recommends ffmpeg && rm -rf /var/lib/apt/lists/*; \
    fi \
    && useradd --system --user-group --uid 10001 --home-dir /app --no-create-home --shell /usr/sbin/nologin banyan \
    && mkdir /data && chown banyan:banyan /data
COPY --from=py-builder /app/.venv /app/.venv
COPY --from=web-builder /web/out /app/web
COPY LICENSE THIRD_PARTY_NOTICES.md /app/
# BANYAN_HOST is 0.0.0.0 only so that port publishing reaches it; publish to 127.0.0.1 or put a
# reverse proxy in front (docs/13 §7). The default BANYAN_ALLOWED_HOSTS (127.0.0.1, localhost,
# [::1], any port) is what a browser sends for -p 8010:8010, and what the health check sends.
ENV PATH=/app/.venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    BANYAN_DATA_DIR=/data \
    BANYAN_WEB_DIR=/app/web \
    BANYAN_HOST=0.0.0.0 \
    BANYAN_PORT=8010 \
    BANYAN_RUN_WORKER=true
# Not /data: Settings reads a .env from the working directory, and the volume is not the place for one.
WORKDIR /app
USER banyan
VOLUME /data
EXPOSE 8010
# No --start-interval: older engines reject it. Engine 25+ checks every 5 s during the start period
# anyway; older ones run the first check after the 30 s interval.
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
    CMD ["python", "-c", "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:%s/api/v1/health' % os.environ['BANYAN_PORT'], timeout=4)"]
ENTRYPOINT ["banyan"]
CMD ["serve"]
