# Incidents

Write-ups of things that went wrong while building this project, each with a summary, impact, timeline, root cause, fix and prevention. They're blameless and stick to what git history, CI runs and the learning log show. Anything inferred is labelled. All times are UTC.

| Date | Incident | Status |
|---|---|---|
| 2026-12-15 | [CI-only testcontainers failure from an empty POSTGRES_PASSWORD](2026-12-15-ci-testcontainers-empty-password.md) | Fixed |
| 2026-12-15 | [The image's virtual environment hidden by the repository bind mount](2026-12-15-docker-venv-shadowed-by-bind-mount.md) | Fixed |
| 2026-12-15 | [An empty commit pushed directly to main](2026-12-15-empty-commit-pushed-to-main.md) | Fixed: branch protection on `main` now applies to administrators |
| 2026-12-15 onwards | [GitHub Pages deploy failures on main](2026-12-15-github-pages-deploy-failures.md) | Fixed. The intermittent artifact lookup failure was fixed by a pause and one retry, proven over five consecutive `main` deploys |
| 2026-12-16 | [The change-check watermark that never moved for republished resources](2026-12-16-change-check-watermark.md) | Fixed |
| 2026-12-17 | [SQL Server image corrupted while the disk was full](2026-12-17-sqlserver-image-corrupted-on-full-disk.md) | Fixed |
