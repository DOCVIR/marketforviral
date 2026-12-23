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
mine=$(git rev-parse HEAD)          # this run's new data, kept safe by its ID
for attempt in 1 2 3 4 5; do
  if ! git pull -q --rebase -X theirs origin main; then
    # Another run saved files at the same time and git can't mix the two
    # (for example one run deleted a chart file that the other changed).
    # Start again from the newest site and lay this run's changed files on top.
    echo "Files clashed with another run - re-applying this run's files on the newest site."
    git rebase --abort
    git fetch -q origin main
    git reset -q --hard origin/main
    git diff -z --name-only --diff-filter=d "$mine~1" "$mine" | xargs -0 -r git checkout "$mine" --
    git diff -z --name-only --diff-filter=D "$mine~1" "$mine" | xargs -0 -r git rm -q --ignore-unmatch --
    if git diff --cached --quiet; then echo "No new data after all - nothing to save."; exit 0; fi
    git commit -q -m "$msg $(TZ=Asia/Kolkata date '+%d %b %Y %H:%M IST')"
  fi
  if git push -q origin HEAD:main; then echo "Saved."; exit 0; fi
  sleep $((attempt * 5))
done
echo "Could not save after 5 tries."
exit 1
