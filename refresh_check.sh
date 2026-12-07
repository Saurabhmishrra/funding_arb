#!/bin/sh
# Prints CHANGED, UNCHANGED or GENFAIL. Lets the scheduled refresh skip a
# republish when the hourly collector has not written a new run yet.
#
# The default run regenerates the page and records the new checksum in
# out/.pending_publish. Only `--mark-published`, called after a successful
# publish, moves it to out/.last_published, so a failed publish is retried.
cd "$(dirname "$0")" || exit 1
STATE=out/.last_published
PENDING=out/.pending_publish
mkdir -p out

if [ "$1" = "--mark-published" ]; then
  if [ -f "$PENDING" ]; then
    mv "$PENDING" "$STATE"
    echo "MARKED"
    exit 0
  fi
  echo "NOTHING PENDING"
  exit 1
fi

if [ -n "$1" ]; then
  echo "UNKNOWN ARGUMENT: $1" >&2
  exit 2
fi

NOW=$(cat snapshots/*.jsonl snapshots/latest-run.json 2>/dev/null | cksum | awk '{print $1 ":" $2}')
PREV=$(cat "$STATE" 2>/dev/null || echo 0)
if [ "$NOW" = "$PREV" ]; then
  echo "UNCHANGED (checksum:bytes $NOW)"
else
  python3 make_dashboard.py >/dev/null 2>&1 || { echo "GENFAIL"; exit 1; }
  echo "$NOW" > "$PENDING"
  echo "CHANGED (checksum:bytes $PREV -> $NOW)"
fi
