# Pinned to the Debian release, not just slim: the Microsoft apt
# repository below is per release, so an unannounced base image move
# (bookworm to trixie already happened once) would break the driver install.
FROM python:3.12-slim-trixie

# Microsoft ODBC Driver 18, for the SQL Server dbt target and the copy
# step (ADR 0013). packages-microsoft-prod.deb installs the signing key
# and source list for this Debian release (the trixie repository is
# signed with a newer key than the old microsoft.asc). curl is only
# needed to fetch it, so it's removed again in the same layer.
RUN apt-get update \
    && apt-get install -y --no-install-recommends curl ca-certificates \
    && curl -fsSL -o /tmp/packages-microsoft-prod.deb \
        https://packages.microsoft.com/config/debian/13/packages-microsoft-prod.deb \
    && dpkg -i /tmp/packages-microsoft-prod.deb \
    && rm /tmp/packages-microsoft-prod.deb \
    && apt-get update \
    # libgssapi-krb5-2 by name: the driver links against it, but with
    # --no-install-recommends nothing pulls it in, and unixODBC then reports
    # the driver library itself as "file not found".
    && ACCEPT_EULA=Y apt-get install -y --no-install-recommends msodbcsql18 unixodbc libgssapi-krb5-2 \
    && apt-get purge -y curl \
    && apt-get autoremove -y \
    && rm -rf /var/lib/apt/lists/*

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
