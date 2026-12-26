#!/usr/bin/env bash
# Keeps one open issue per app while it cannot be built, and closes it once it can.
set -euo pipefail
title="Build problem: $APP"
number=$(gh issue list -R "$GITHUB_REPOSITORY" --state open --search "in:title \"$title\"" \
  --json number,title --jq "[.[] | select(.title == \"$title\")][0].number // empty")

if [[ "$STATUS" == success && "$WAITING" != true ]]; then
  if [[ -n "$number" ]]; then
    gh issue close "$number" -R "$GITHUB_REPOSITORY" --comment "Building again: $RUN"
  fi
  exit 0
fi
[[ -n "$number" ]] && exit 0  # already reported, stay quiet

if [[ "$WAITING" == true ]]; then
  reason="The newest patches need an app version that no source has yet. The newest build that could be made stays available, and this updates by itself once the file appears. The maintainer can speed it up: see docs/maintaining.md, \"Adding a stock APK\"."
else
  reason="The build failed. The last working release is still available."
fi
{
  printf '%s\n\nRun: %s\n\n```\n' "$reason" "$RUN"
  tail -n 40 build.log 2>/dev/null | cut -c1-400 || true
  printf '```\n'
} > issue.md
gh issue create -R "$GITHUB_REPOSITORY" --title "$title" --body-file issue.md
