#!/bin/bash
# Daily Manga Starz + Team X auto-update runner (VPS cron).
# The GitHub Actions version of this lives in
# .github/workflows/mangastarz-autoupdate.yml but could not be pushed
# (the available GitHub tokens lack the `workflow` scope). This runner
# does the same job from the VPS clone: pull, probe the site, and only
# on a clear domain move commit+push the patch, which triggers the
# normal publish CI. Ambiguous failures open/update a GitHub issue.
set -u
REPO=/home/ubuntu/ms-fix/repo
LOG=/home/ubuntu/ms-fix/mangastarz-autoupdate.log
cd "$REPO" || exit 1
{
  echo "=== $(date -u +%FT%TZ) mangastarz-autoupdate"
  git pull --ff-only --quiet || { echo "git pull failed"; exit 1; }
  python3 .github/scripts/check-mangastarz.py --apply
  code=$?
  echo "mangastarz checker exit=$code"
  python3 .github/scripts/check-teamx.py --apply
  teamx_code=$?
  echo "teamx checker exit=$teamx_code"
  if [ "$teamx_code" -ne 0 ]; then code=$teamx_code; fi
  if [ -n "$(git status --porcelain -- src/ar/mangastarz src/ar/teamx)" ]; then
    git add src/ar/mangastarz src/ar/teamx
    git -c user.name=Muse -c user.email=muse@demos.local \
      commit -m "Auto-update extension to new site domain (daily check)"
    git push origin main && echo "patched + pushed; publish CI triggered"
  else
    echo "healthy, nothing to publish"
  fi
  if [ "$code" -ne 0 ]; then
    title="Manga extension auto-check needs attention"
    body="The daily Manga Starz / Team X check on the VPS could not safely auto-patch (checker exit $code). See $LOG on the VPS for the JSON report."
    existing=$(gh issue list --repo Maxofmax20/demos-manga-sources --state open \
      --search "in:title $title" --json number --jq '.[0].number // empty' 2>/dev/null)
    if [ -n "$existing" ]; then
      gh issue comment "$existing" --repo Maxofmax20/demos-manga-sources --body "$body"
    else
      gh issue create --repo Maxofmax20/demos-manga-sources --title "$title" --body "$body"
    fi
  fi
} >> "$LOG" 2>&1
