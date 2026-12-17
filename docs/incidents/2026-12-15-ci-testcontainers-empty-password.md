# CI-only testcontainers failure from an empty POSTGRES_PASSWORD

## Summary

When CI was first added (PR #8), the integration tests failed on every GitHub Actions run, but never locally. testcontainers' throwaway Postgres container died within a second of starting. The cause was an environment variable collision: the workflow set `POSTGRES_PASSWORD` at job level for a different Postgres, and while the repository secret behind it was unset, it resolved to an empty string. testcontainers reads that same variable as its default password, so its container started with an empty superuser password, which the official image refuses.

## Impact

- CI on the `ci/github-actions` branch was red for about 1 hour 23 minutes (18:30 to 19:53 UTC on 2026-12-15), across 9 pushes.
- PR #8 couldn't be merged until it was fixed. Nothing reached `main`, and no data or deployed service was affected.
- Several changes went after the wrong cause (the Ryuk reaper, image pull timing, resource pressure) before the real one was found.

## Timeline (UTC, 2026-12-15)

| Time | Event |
|---|---|
| 18:30 | First CI run on PR #8 (run 49615672058). The pytest step fails: the testcontainers Postgres never becomes ready. |
| 18:38 to 19:02 | Further pushes, each followed by the same failure: a workflow hardening change (7d71581), pinning Python 3.12 (7ff8592), then two fixes aimed at the failure from its exit code 137: disabling the Ryuk reaper (0e4b134) and pre-pulling `postgres:16` (db94c10). |
| 19:10 to 19:37 | Diagnostic commits (725b7a6, b13fb02, 9304079, 49c243c). A plain `docker run postgres:16` works. `docker events` shows the container's main process exiting under a second after start. A script that grabs `docker logs` as soon as the container exists captures the real Postgres startup error. |
| 19:53 | Fix 57beb96: pass `username`, `password` and `dbname` to `PostgresContainer(...)` explicitly. pytest passes for the first time (run 49632677991). The run then stalls waiting for the warehouse Postgres, which had the same empty password, and is cancelled at 20:04. |
| 20:12 | b1e76fd adds a step that fails the job straight away if any required secret is empty. Run 49636676113 fails at that step after about 10 seconds. |
| 20:21 | The four `CI_*` repository secrets are created (timestamps 20:21:28 to 20:21:30, from the secrets API). |
| 20:22 | Run 49638561664 passes the secrets check, pytest and the Postgres health check. It fails later on an unrelated issue (a bare `python` in the Makefile). |

## Root cause

`testcontainers.postgres.PostgresContainer` defaults its password to `os.environ.get("POSTGRES_PASSWORD", "test")`. `ci.yml` sets `POSTGRES_PASSWORD: ${{ secrets.CI_POSTGRES_PASSWORD }}` at job level, for the Docker Compose warehouse Postgres. Until the secret existed, that expression evaluated to an empty string, and `os.environ.get` only uses its default when a key is missing, not when it's empty. The official `postgres` image refuses to initialise with an empty superuser password, so the container exited immediately. testcontainers removed it before its logs could be read, which left only an exit code and a readiness timeout to go on.

The failure never appeared locally, because no shell had `POSTGRES_PASSWORD` set to an empty value.

## Fix

- 57beb96: the test fixture passes its own username, password and database name to `PostgresContainer`, so it no longer depends on any ambient environment variable.
- b1e76fd: a "Check required secrets are set" step fails the job in seconds, naming any secret that's missing or empty.
- The four repository secrets were created at 20:21.

## Prevention

- The secrets check (still the first step in `ci.yml`) turns this class of failure into an immediate, named error.
- Test fixtures pass their connection settings explicitly rather than inheriting them.
- When a container dies before it's ready, read its own logs before changing anything else. In this incident, the earlier fix attempts were based on the exit code alone. The method that worked is recorded in `learning_log.md`.
