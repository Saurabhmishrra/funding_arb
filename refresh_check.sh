#!/bin/sh
# Prints CHANGED or UNCHANGED. Lets the scheduled refresh skip a republish
# when the hourly collector has not written a new run yet.
cd "$(dirname "$0")" || exit 1
STATE=out/.last_published
NOW=$(cat snapshots/*.jsonl 2>/dev/null | wc -l | tr -d ' ')
PREV=$(cat "$STATE" 2>/dev/null || echo 0)
mkdir -p out
if [ "$NOW" = "$PREV" ]; then
  echo "UNCHANGED ($NOW rows)"
else
  python3 make_dashboard.py >/dev/null 2>&1 || { echo "GENFAIL"; exit 1; }
  echo "$NOW" > "$STATE"
  echo "CHANGED ($PREV -> $NOW rows)"
fi
