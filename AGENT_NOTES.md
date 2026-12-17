# Agent notes

Shared working log for every AI tool and session in this repo. Stable rules live in `AGENTS.md`. Short, dated,
signed entries; never secrets, personal data or names of private work.

## Active Work

- 2026-12-17 (Claude Code): GitHub App for the daily `Stats` job. **Blocked on the owner**, paused. State:
  - Done: PR #3 merged (redesign live, charts on `stats` from a local run); `stats` environment (deployments from
    `main` only) with the `PRIVATE_TERMS` secret; org memberships public; `Stats` workflow enabled but skipped
    while the `STATS_APP_CLIENT_ID` variable is unset.
  - Not done: the App. A manifest-flow page (name `05678-profile-stats`, contents and metadata read-only, no
    webhook, public so it can be installed on the orgs, redirect to `https://github.com/05678/05678`) was opened
    in the owner's browser; the owner reported creating it, but no App with that name exists (checked
    anonymously and as the owner), and no return address (`?code=...&state=...`) was received. The manifest
    page lived in a temporary folder: regenerate it if needed (the values above are the whole manifest).
  - Next: the owner checks <https://github.com/settings/apps>.
    - App listed: get its exact name; the owner generates a private key there and stores it with
      `gh secret set STATS_APP_PRIVATE_KEY -R 05678/05678 --env stats < key.pem` (then deletes the file).
    - Nothing listed: rerun the manifest flow and have the owner paste the return address within an hour; exchange
      the code with `POST /app-manifests/{code}/conversions` and pipe the `pem` straight into that secret (never
      print it).
    - Then: the owner installs the App on `05678`, `blockstormhu`, `akenyer`, `stormsolutionshu` (All
      repositories); set the `STATS_APP_CLIENT_ID` variable last; `gh workflow run stats.yml`; compare the run's
      numbers with the local run of 2026-12-17 (about 1,011 contributions, 635 commits: BlockStorm 306,
      A Kenyér 77, StormSolutions 15, personal 237).

## Key Decisions & Pitfalls

- 2026-12-17 (Claude Code): the owner chose to name the three organizations (BlockStorm, A Kenyér,
  StormSolutions) and show per-owner stats; private repositories stay unnamed, and there are no repository counts.
- 2026-12-17 (Claude Code): daily updates through a read-only GitHub App (one secret, no expiry) rather than
  fine-grained tokens (four secrets, yearly expiry). Charts go to the `stats` branch so `main` keeps its protection.
- 2026-12-17 (Claude Code): repositories other people shared with the account are left out (the App cannot reach
  them); the contribution calendar still counts that work.

## Recent Handoffs

- 2026-12-17 (Claude Code): paused for the owner; see Active Work for the GitHub App's state and next steps.
- 2026-12-17 (Claude Code): redesign ready. Until the App is set up (`docs/setup.md`), the charts on `stats` come
  from a local run and do not update.
