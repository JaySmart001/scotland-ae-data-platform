FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.13.15 /uv /uvx /usr/local/bin/

# docker-compose mounts the repo over /app at runtime (so code edits show
# up without a rebuild), which would shadow a venv created under /app -
# the mount replaces that path's content with whatever (or nothing) is
# on the host. Placing the venv outside /app keeps it visible regardless
# of what's mounted on top of /app.
ENV UV_PROJECT_ENVIRONMENT=/opt/venv
ENV PATH="/opt/venv/bin:$PATH"

WORKDIR /app

# Dependencies only, so editing application code doesn't invalidate this
# layer. --locked fails the build if uv.lock is out of date with
# pyproject.toml, instead of silently re-resolving different versions.
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-install-project --no-dev

COPY . .
RUN uv sync --locked --no-dev

RUN useradd --create-home --uid 1000 appuser && chown -R appuser:appuser /app /opt/venv
USER appuser
