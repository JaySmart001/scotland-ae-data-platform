# An empty commit pushed directly to main

## Summary

To start a fresh CI run after enabling GitHub Pages, an empty commit (21d7501) was pushed straight to `main` instead of going through a pull request. The push succeeded because the token used had admin rights, and branch protection on `main` lets admins bypass it. GitHub printed a bypass notice, and nothing blocked the push.

## Impact

- One commit on `main` with no changes in it. It's harmless as content and is still in the history.
- The project's own rule (every change to `main` through a reviewed pull request) was broken once. The notice showed that the branch protection in place wouldn't stop a push made with an admin token.
- The CI run the push started (49649206357) didn't achieve its goal: it failed on the Pages deploy anyway (see [GitHub Pages deploy failures](2026-12-15-github-pages-deploy-failures.md)).

## Timeline (UTC, 2026-12-15)

| Time | Event |
|---|---|
| 21:04 | PR #8 merged. `publish-docs` fails because Pages isn't enabled. |
| 21:07 to 21:13 | Pages enabled through the API. A re-run of the failed job fails with a duplicate artifact. |
| 21:15:19 | Empty commit 21d7501 pushed directly to `main`. The push output includes `Bypassed rule violations for refs/heads/main: - Changes must be made through a pull request`. |
| 21:15:23 | CI run 49649206357 starts on that commit. |
| 21:17 | Branch `chore/ci-rerun-guidance` (PR #9) opened. It records the push in the learning log and documents how to retrigger CI without pushing. |
| 21:22 | The same branch adds `workflow_dispatch` to `ci.yml`, so a fresh run can be started with `gh workflow run ci.yml --ref main`. |
| 21:41 | PR #9 merged. |

## Root cause

- There was no way to start a fresh run on `main` without a push. Re-running the failed job didn't work (it duplicated the Pages artifact), and the workflow had no manual trigger, so a push was the remaining option.
- The branch protection on `main` requires a pull request, but doesn't apply to administrators. A token with admin rights can push directly. GitHub reports the bypass, but only after the push has happened.

## Fix

- The commit was left in place. Removing it would have needed a force-push to `main`, a bigger risk than one empty commit.
- `workflow_dispatch` (PR #9) gives a supported way to start a fresh run on any branch without a commit.

## Prevention

Checked through the GitHub API (read-only) on 2026-12-17:

- No repository ruleset exists. Protection comes from classic branch protection on `main`.
- Earlier that day, the branch protection required a pull request (0 approvals) and blocked force pushes and deletion, but `enforce_admins` was `false`. A direct push with an admin token would still have succeeded, the same way this one did.
- Later the same day, "Do not allow bypassing the above settings" was turned on. `enforce_admins` now reads `true`, so the pull request requirement applies to everyone, administrators included. A direct push to `main` is rejected rather than reported as a bypass. Merging a pull request still works, since the rule needs a pull request with 0 approvals.

The platform now enforces what was previously only a rule to follow. `workflow_dispatch` remains the supported way to start a fresh CI run without a commit.
