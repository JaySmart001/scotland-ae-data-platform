# The image's virtual environment hidden by the repository bind mount

## Summary

The shared image built its Python virtual environment at `/app/.venv`. Docker Compose bind-mounts the repository over `/app` at runtime, so code edits show up without a rebuild. The mount replaced everything under `/app`, including the venv the image had just built, so containers started through `docker compose run` couldn't see the project's dependencies. `docker build` and a plain `docker run` without the mount both looked fine.

## Impact

- From the PR #2 merge (2026-12-14 23:20 UTC) to the PR #5 merge (2026-12-15 12:50 UTC), the image on `main` had its venv at `/app/.venv`. Any `docker compose run` of the `ingestion` or `dbt` service during that time would get the host's `.venv` (or nothing) in place of the image's.
- Inferred: nothing on `main` depended on running those services through Compose before PR #5, which is where the problem surfaced, so no run that mattered was affected. Not otherwise confirmed.
- It was caught during development, before PR #5 merged.

## Timeline (UTC)

| Time | Event |
|---|---|
| 2026-12-14 22:30 to 23:20 | PR #2 adds the Dockerfile (`uv sync` building `/app/.venv`, `PATH` pointing at it) and Compose services that mount `.:/app`. Merged 23:20. |
| 2026-12-15, during PR #5 | The first `docker compose run` of the ingestion code fails to find its dependencies. Exact time not recorded. |
| 2026-12-15 12:11 | 05925c7 sets `UV_PROJECT_ENVIRONMENT=/opt/venv` and puts `/opt/venv/bin` on `PATH`. |
| 2026-12-15 12:50 | PR #5 merged. |

## Root cause

Two reasonable choices conflicted. Building the venv inside the project directory is `uv`'s default. Mounting the live checkout over the project directory is a common development setup. A bind mount replaces the whole target path at container start, so anything the image put under `/app`, the venv included, is hidden. Neither `docker build` nor `docker run <image>` exercises the mount, so both passed.

## Fix

05925c7 moved the venv outside the mounted path: `ENV UV_PROJECT_ENVIRONMENT=/opt/venv` and `ENV PATH="/opt/venv/bin:$PATH"`, with a comment in the Dockerfile explaining why.

## Prevention

- The Dockerfile comment records the constraint where the next change would be made.
- Changes to the image are verified through the path that's actually used (`docker compose run`, `make` targets), not with `docker build` alone. That rule applies to anything a bind mount covers. The same shape of problem came up twice more: a build-time `chown` that the mount also hid (CI, PR #8), and file ownership across a UID boundary on Linux runners. Both are in `learning_log.md`.
