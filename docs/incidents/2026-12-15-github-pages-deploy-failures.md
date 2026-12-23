# GitHub Pages deploy failures on main

## Summary

The `publish-docs` job, which deploys the dbt docs to GitHub Pages from `main`, has failed in three different ways:

1. Pages wasn't switched on for the repository yet.
2. Re-running the failed job inside the same workflow run uploaded a second `github-pages` artifact, and `actions/deploy-pages` refuses to choose between two.
3. Since then, the deploy has failed intermittently straight after a successful upload, because the artifact the job had just uploaded wasn't yet listed for the run.

All three are fixed. The third was fixed by a pause before the deploy plus one retry, which held for five consecutive merges to `main` without the retry being needed.

## Impact

- The published dbt docs stayed on an older commit until the next successful deploy. The longest gap was from the PR #11 merge (2026-12-15 22:44) to a manual run at 2026-12-16 06:10.
- `main` showed a red CI badge after each failed merge, even though the `build` job (lint, tests, dbt build) passed every time. Only `publish-docs` failed.
- Of the 11 Pages deploys from the PR #9 merge to the PR #18 merge, 4 failed with failure mode 3: after the PR #11, #12, #14 and #17 merges.
- One empty commit was pushed straight to `main` to retrigger a deploy. That's a separate incident: [push to main](2026-12-15-empty-commit-pushed-to-main.md).

## Timeline (UTC)

| Time | Run | Event |
|---|---|---|
| 2026-12-15 21:04 | 49647106990, attempt 1 | PR #8 merged. `deploy-pages` fails at 21:07:10 with `Failed to create deployment (status: 404) ... Ensure GitHub Pages has been enabled`. |
| 21:07 to 21:13 | | Pages is enabled through the API. Exact time not recorded; it's inferred from attempt 2 getting past the 404. |
| 21:13 | 49647106990, attempt 2 | The failed job is re-run. It fails with `Multiple artifacts named "github-pages" were unexpectedly found for this workflow run. Artifact count is 2.` |
| 21:15 | 49649206357 | An empty commit pushed to `main` starts a new run. Attempt 1 fails at 21:17:40 with `No artifacts named "github-pages" were found`. A re-run (attempt 2, 21:19) fails with the duplicate-artifact error again. |
| 21:22 | | PR #9 adds `workflow_dispatch` to `ci.yml`, so a fresh run can be started without a push, plus a comment explaining why re-running the job doesn't work. |
| 21:41 | 49654312548 | PR #9 merged. First successful deploy. |
| 22:44 | 49666432119 | PR #11 merged. Deploy fails at 22:46:54: upload finalised, then `Found 1 artifact(s)` and `No artifacts named "github-pages"`. |
| 2026-12-16 05:59 | 49730961079 | PR #12 merged. Same failure at 06:01:54. |
| 06:08 | 49732210140 | Manual `workflow_dispatch` run. Deploy succeeds at 06:10. |
| 2026-12-17 05:02 | 49980450091 | PR #14 merged. Same failure at 05:05:48. The next merge (PR #15, 05:47) deploys successfully. |
| 07:02 | 49997174443 | PR #17 merged. Same failure at 07:05:34. The PR #18 merge (08:01) deploys successfully. |

## Root cause

1. **Pages not enabled.** Pages needs a one-time setting (Source: GitHub Actions) that a workflow can't make for itself. It had been documented as a manual step, but it hadn't been done before the first merge.
2. **Duplicate artifact on re-run.** A re-run of the job inside an existing workflow run runs `upload-pages-artifact` again, adding a second artifact with the same name to the run. `deploy-pages@v4` fails when more than one `github-pages` artifact exists.
3. **Artifact not yet listed.** In every failure of this kind, `upload-pages-artifact` logs `Artifact github-pages.zip successfully finalized`, and about 0.4 to 0.7 seconds later `deploy-pages` lists the run's artifacts and finds only one (the `dbt-docs` build artifact). In the successful runs, the same lookup about 0.8 seconds after the upload finds both. Inference: the artifact list GitHub returns lags just behind a finished upload, and the deploy sometimes asks too soon. The action's own error message suggests the same ("Please re-run the deployment at a later time"). This hasn't been confirmed with GitHub.

## Fix

- Failure mode 1: Pages enabled (2026-12-15, between 21:07 and 21:13).
- Failure mode 2: `workflow_dispatch` added (PR #9). The way to retry a failed deploy is a new run (`gh workflow run ci.yml --ref main`), never a re-run of the old one. A comment in `ci.yml` records why.
- Failure mode 3: fixed by a 10-second pause before the deploy and one retry, in PR #21, after it held for five consecutive merges (below). Before it, each failure was cleared by the next merge or a fresh `workflow_dispatch` run.

## Prevention

- Failure modes 1 and 2 have not recurred since PR #9.
- Failure mode 3 has not recurred in five consecutive `main` deploys since the pause and retry went in (below). If it does, a red `publish-docs` on `main` with a green `build` job means the docs are stale, not that the code is broken, and this write-up gets reopened.

## Mitigation and how it was proven

`publish-docs` now waits 10 seconds after `upload-pages-artifact` before `deploy-pages` looks the artifact up. If the deploy still fails, the job waits another 30 seconds and runs `deploy-pages` once more. Both happen within the same job, so the artifact is uploaded only once and the duplicate-artifact failure (failure mode 2) can't come back. The retry step logs a warning, so a deploy that only succeeded on the second try is still visible.

The mitigation only runs on `main`, so it can only be proven there. Each `main` deploy after it merges is recorded below. It counts as having held after five consecutive merges deploy successfully, with whether the retry was needed noted for each one. If the first attempt keeps failing and only the retry saves it, the 10-second pause is too short, even though the deploy succeeds.

| Merge | Run | First attempt | Retry needed | Result |
|---|---|---|---|---|
| #21 (`52f5398`) | [50010870756](https://github.com/JaySmart001/scotland-ae-data-platform/actions/runs/50010870756) | succeeded | no | deployed |
| #22 (`378337e`) | [50248851490](https://github.com/JaySmart001/scotland-ae-data-platform/actions/runs/50248851490) | succeeded | no | deployed |
| #23 (`0f0dcb5`) | [51041224443](https://github.com/JaySmart001/scotland-ae-data-platform/actions/runs/51041224443) | succeeded | no | deployed |
| #24 (`8ee25ad`) | [51094462354](https://github.com/JaySmart001/scotland-ae-data-platform/actions/runs/51094462354) | succeeded | no | deployed |
| #25 (`031a94c`) | [51172612343](https://github.com/JaySmart001/scotland-ae-data-platform/actions/runs/51172612343) | succeeded | no | deployed |

Five consecutive merges deployed on the first attempt, and the retry never ran, so the 10-second pause on its own was enough each time. On that basis failure mode 3 is marked fixed. Two limits on that: the root cause is still an inference, not confirmed with GitHub, and at the earlier failure rate (4 in 11) five successes in a row would happen by chance about one time in ten. The retry stays in place, and its warning would show if the first attempt starts failing again.
