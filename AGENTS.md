# AGENTS.md

## Project

The GitHub profile README of `05678` (this repository is `05678/05678`, public). The README on `main` is a fixed
page of chart images; the charts themselves live on the `stats` branch and are regenerated daily by
`.github/workflows/stats.yml` with `tools/generate_stats.py`. Never edit the `stats` branch by hand.

## What may be public

- **Named:** the account and the featured organizations (`ORGS` in `tools/generate_stats.py`: BlockStorm,
  A Kenyér, StormSolutions), their public names, descriptions and avatars, and per-owner totals.
- **Counted, never named:** private repositories. Their names, descriptions, paths, branches, commit messages and
  contents must never appear in any chart or file of this repository, including docs, tests and commit messages.
  Neither may other people's logins, the owner's real name or email, or the terms in the `PRIVATE_TERMS` secret.
- No repository counts per owner.

The generator enforces this: before writing, it checks its output and every other file git would publish against
the live names of all private repositories, other accounts' logins, `PRIVATE_TERMS` (env) and
`~/.config/github-profile/private-terms.txt`. A match writes nothing and names only the file, never the term.
Never weaken this check, print the terms, or move them into the repository.

## Commands

| What | Command |
|---|---|
| Generate the charts locally (uses the `gh` login) | `python3 -I tools/generate_stats.py` → `out/` |
| Unit tests (also check README ↔ charts) | `python3 -I tools/test_generate_stats.py` |
| Shell lint | `shellcheck -S warning tools/*.sh` |
| Look at a chart | `rsvg-convert out/overview-dark.svg -o /tmp/overview.png` |
| Publish charts by hand (normally CI does it) | `tools/publish_stats.sh out` |
| Run the daily job now | `gh workflow run stats.yml -R 05678/05678` |

Standard library only; ask before adding any dependency or third-party service (badges, stats cards).

## Architecture

- `tools/github_api.py`: read-only API client (timeouts, retries for GETs and GraphQL queries, errors that never
  carry query strings).
- `tools/techdetect.py`: technologies from file lists and manifests; only technology names leave it.
- `tools/generate_stats.py`: fetch per owner, compute, render five charts in dark and light, privacy check, write.
- `tools/publish_stats.sh`: commits the charts to `stats` through a temporary worktree (no force push).
- Adding a chart: add it to `CHARTS` and `render_all`, then to `README.md` (the tests compare them).
- The README shows only what GitHub's own profile page does not (no contribution calendar, yearly totals or
  organization count). Charts are drawn `WIDTH` (848) px wide, the README's width on a desktop, and the
  README gives them no width so GitHub scales them down on narrower screens.
- Adding an organization: add it to `ORGS`, install the App on it (`docs/setup.md`), add a token step to
  `stats.yml`.

## CI and secrets

- `tests.yml`: every push except to `stats`; no tokens. Its job is the required check on `main`.
- `stats.yml`: daily and by hand, only from `main`; skipped while the `STATS_APP_CLIENT_ID` repository variable
  is unset. Runs in the `stats` environment (deployments allowed from `main` only), which holds the
  `STATS_APP_PRIVATE_KEY` and `PRIVATE_TERMS` secrets; mints read-only installation tokens per owner; may push
  only to `stats`. Its log is public: never print counts of repositories or terms. Setup and rotation:
  `docs/setup.md`.
- Any change to `stats.yml` or the generator goes through a pull request: they handle the App's key.

## Workflow

- `main` is protected: pull request only, its head commit needs a green `Unit tests and published files` check
  (from the push run), linear history, no force pushes; this applies to admins too.
- Commits use the account's noreply address (`git config user.email` in this clone), never a personal email.
- Branches `<type>/<short-kebab-summary>`, Conventional Commits, squash merge into `main`.

## Gotchas

- Private contributions reach the API only as daily totals, so the overview and activity charts count all work,
  while commits, languages and technologies come from the four owners' repositories (repositories other people
  shared with the account are not counted: the App cannot reach them).
- The contribution calendar API takes at most one year per query; the generator asks year by year.
- GitHub shows SVGs through an image proxy: no scripts, links or web fonts; avatars are embedded as data URIs.
- The README shows the charts from `raw.githubusercontent.com`, cached for a few minutes.
