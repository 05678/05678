#!/usr/bin/env bash
# Commit the charts in OUT_DIR to the 'stats' branch and push it. The README on main shows them from
# there, so publishing never touches the protected main branch. No force push: the history is kept.
# Usage: tools/publish_stats.sh OUT_DIR
set -euo pipefail

[[ $# -eq 1 && -d "$1" ]] || { echo "usage: $0 OUT_DIR" >&2; exit 2; }
out="$(cd "$1" && pwd)"
compgen -G "$out/*.svg" > /dev/null || { echo "publish: no charts in $out" >&2; exit 1; }
repo="$(git rev-parse --show-toplevel)"
cd "$repo"

work="$(mktemp -d)"
branch="stats-publish-$$"
cleanup() {
  cd "$repo"   # the worktree may be the current directory
  git worktree remove --force "$work" > /dev/null 2>&1 || rm -rf "$work"
  git branch -D "$branch" > /dev/null 2>&1 || true
}
trap cleanup EXIT

if git ls-remote --exit-code --heads origin stats > /dev/null; then
  git fetch --quiet --depth=1 origin stats
  git worktree add --quiet -b "$branch" "$work" FETCH_HEAD
else
  git worktree add --quiet --orphan -b "$branch" "$work"
fi

find "$work" -maxdepth 1 -name '*.svg' -delete
cp -- "$out"/*.svg "$work"/
cat > "$work/README.md" <<'EOF'
# stats

Charts for the profile README, generated daily by `.github/workflows/stats.yml` on `main`
(`tools/generate_stats.py`). Do not edit by hand.
EOF

cd "$work"
git add -A
if git diff --cached --quiet; then
  echo "publish: charts unchanged, nothing to push"
  exit 0
fi
git commit --quiet -m "chore(stats): update $(date -u +%Y-%m-%d)"
git push --quiet origin "HEAD:refs/heads/stats"
echo "publish: pushed $(git rev-parse --short HEAD) to stats"
