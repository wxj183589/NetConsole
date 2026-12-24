#!/bin/sh
# usage: run_slow.sh ROOT CONC PORT [SRC]
# Slow-device scenario: FIT-AP session ~30 s (3 cmds x 10 s), switch ~40 s (4 x 10 s),
# AC 2 s per command, +/-20% jitter. ROOT is a directory seeded with seed_site.py.
HARNESS=$(cd "$(dirname "$0")" && pwd)
timeout 3000 "${PYTHON:-python}" "$HARNESS/drive.py" --root "$1" --label "slow-c$2" --concurrency "$2" \
  --fresh-copy --timeout 2900 --port "$3" ${4:+--src "$4"} \
  --env NC_FAKE_AP_CMD_MS=10000 --env NC_FAKE_SW_CMD_MS=10000 --env NC_FAKE_AC_CMD_MS=2000 \
  --env NC_FAKE_JITTER_PCT=20 --env NC_FAKE_CONNECT_MS=500 > "$1/slow-c$2.json" 2>&1
echo "DONE $1 c$2"
