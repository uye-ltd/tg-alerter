# syntax=docker/dockerfile:1
# Dependabot updates only literal images in FROM lines.
FROM python:3.15-alpine3.24@sha256:8dd93c7c85ffa0a934cdbc771f47a0ed90866abb0a0a06ecc3a158764db1d9f1 AS runtime
FROM ghcr.io/astral-sh/uv:0.12.24 AS uv

FROM runtime AS base
COPY --from=uv /uv /uvx /usr/local/bin/
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=0 PYTHONUNBUFFERED=1

# Keep dependency installation cached across source-only changes.
FROM base AS builder
# Alpine keeps only current package versions, so pins would break rebuilds; the image digest fixes the branch.
# hadolint ignore=DL3018
RUN apk add --no-cache build-base
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=bind,source=uv.lock,target=uv.lock \
    --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    uv sync --locked --no-install-project --no-dev
COPY pyproject.toml uv.lock README.md ./
COPY src ./src
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --no-editable

FROM runtime AS production
LABEL org.opencontainers.image.description="Grafana alerts to a Telegram chat" \
      org.opencontainers.image.licenses="MIT"
# Apply Alpine security fixes that the pinned base image does not include yet.
RUN apk upgrade --no-cache
WORKDIR /app
COPY --from=builder /app/.venv /app/.venv
ENV PATH="/app/.venv/bin:$PATH" PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
# Only the builder needs pip; its global vendored packages are absent from production.
RUN rm -rf /usr/local/lib/python3.14/site-packages/pip \
    /usr/local/lib/python3.14/site-packages/pip-*.dist-info \
    && adduser -S -D -u 10001 appuser \
    && mkdir -m 0700 /data \
    && chown 10001 /data
USER 10001
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=3s --start-period=10s \
  CMD ["python", "-c", "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:' + os.getenv('TG_ALERTER_HTTP_PORT', '8000') + '/live', timeout=2)"]
CMD ["python", "-m", "app.main"]
