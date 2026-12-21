#!/usr/bin/env bash
# Saves changed website files back to GitHub (so the site updates).
# Usage: bash scripts/save_site.sh "commit message" file1 folder2 ...
# Tries a few times in case the other job saved at the same moment.
msg="$1"; shift
git config user.name  "marketforviral-bot"
git config user.email "actions@users.noreply.github.com"
for f in "$@"; do
  if [ -e "$f" ]; then git add -A "$f"; fi
done
if git diff --cached --quiet; then
  echo "No new data - nothing to save."
  exit 0
fi
git commit -q -m "$msg $(TZ=Asia/Kolkata date '+%d %b %Y %H:%M IST')"
for attempt in 1 2 3 4 5; do
  git pull -q --rebase -X theirs origin main || true
  if git push -q origin HEAD:main; then echo "Saved."; exit 0; fi
  sleep $((attempt * 5))
done
echo "Could not save after 5 tries."
exit 1
