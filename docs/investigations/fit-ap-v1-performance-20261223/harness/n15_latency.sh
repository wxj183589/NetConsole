#!/bin/sh
# usage: n15_latency.sh ROOT ATTEMPTS PORT
# N15 frequency with non-zero switch/AC latency. Each attempt is cancelled after 75 s:
# the AC persist + AP Identity rebuild and the whole switch branch finish before that.
HARNESS=$(cd "$(dirname "$0")" && pwd)
ROOT=$1
i=1
while [ "$i" -le "$2" ]; do
  timeout 900 "${PYTHON:-python}" "$HARNESS/drive.py" --root "$ROOT" --label n15lat --concurrency 20 --fresh-copy \
    --timeout 800 --port "$3" --cancel-after 75 --env NC_FAKE_SW_CMD_MS=2000 --env NC_FAKE_AC_CMD_MS=2000 \
    --env NC_FAKE_CONNECT_MS=500 --env NC_FAKE_JITTER_PCT=50 > "$ROOT/n15lat-$i.json" 2>&1
  today=$(date -u +%Y-%m-%d)
  logs=$(cat "$ROOT"/run-n15lat/data/runtime/logs/app*.log | grep "^$today")
  race=$(echo "$logs" | grep -c "AC_COLLECT_FAILED.*sources changed")
  locked=$(echo "$logs" | grep -c "AP_IDENTITY_INDEX_REBUILT_UNDER_WRITE_LOCK")
  echo "attempt $i race=$race locked_rebuild=$locked"
  rm -rf "$ROOT/run-n15lat/data"
  i=$((i + 1))
done
