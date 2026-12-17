# Agent notes

Shared working log for every AI tool and session in this repo. Stable rules live in `AGENTS.md`. Short, dated,
signed entries; never secrets, personal data or names of private work.

## Active Work

- None.

## Key Decisions & Pitfalls

- 2026-12-17 (Claude Code): the owner removed the "Where I work" chart; organization names, descriptions and
  avatars are no longer fetched.
- 2026-12-17 (Claude Code): the owner asked for only what GitHub's profile does not show, drawn wider: the
  calendar chart, yearly totals and the organization count are gone; charts are 848 px wide.
- 2026-12-17 (Claude Code): the owner chose to name the three organizations (BlockStorm, A Kenyér,
  StormSolutions) and show per-owner stats; private repositories stay unnamed, and there are no repository counts.
- 2026-12-17 (Claude Code): daily updates through a read-only GitHub App (one secret, no expiry) rather than
  fine-grained tokens (four secrets, yearly expiry). Charts go to the `stats` branch so `main` keeps its protection.
- 2026-12-17 (Claude Code): repositories other people shared with the account are left out (the App cannot reach
  them); the contribution calendar still counts that work.
- 2026-12-17 (Claude Code): the App `05678-profile-stats` (owned by `05678`, contents and metadata read-only, no
  webhook) was made with GitHub's manifest flow: the return code is valid for one hour and can be exchanged once,
  so the key went from `POST /app-manifests/{code}/conversions` straight into `STATS_APP_PRIVATE_KEY`. Nobody
  holds a copy; to rotate it, follow `docs/setup.md`.

## Recent Handoffs

- 2026-12-17 (Claude Code): daily updates are live. App installed on `05678`, `blockstormhu`, `akenyer` and
  `stormsolutionshu` (all repositories); `STATS_APP_CLIENT_ID` set; the first `Stats` run succeeded and matched
  the local run (1,027 contributions, 644 commits).
- 2026-12-17 (Claude Code): redesign ready. Until the App is set up (`docs/setup.md`), the charts on `stats` come
  from a local run and do not update.
