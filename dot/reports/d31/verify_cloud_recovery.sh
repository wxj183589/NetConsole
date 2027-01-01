#!/usr/bin/env bash
# D31: portable, isolated verification of the exact confirmed mainline.
# Does not validate Windows Product, use field devices, or open real databases.
set -euo pipefail
ROOT="$(git -C "$(dirname "$0")" rev-parse --show-toplevel)"
BASE=d6042340c5e1164765ee2ff3b2db423ce50831e4
PYTHON_BIN="${1:?usage: verify_cloud_recovery.sh /absolute/path/to/python3.13}"
cd "$ROOT"
# Permit independent evidence commits, but no changed source/test paths.
git cat-file -e "$BASE^{commit}"
git merge-base --is-ancestor "$BASE" HEAD
git diff --quiet "$BASE" HEAD -- src tests pyproject.toml
git diff --quiet -- src tests pyproject.toml
git diff --cached --quiet -- src tests pyproject.toml
test -z "$(git ls-files --others --exclude-standard -- src tests)"
"$PYTHON_BIN" -c 'import sys; assert sys.version_info >= (3,13), sys.version; print(sys.version)'
export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$ROOT/src"
"$PYTHON_BIN" -m pytest -q -p no:cacheprovider \
  tests/test_v2_ac_resource_batch_observed_recovery.py \
  tests/test_v2_integer_syslog_ingress.py::test_real_socket_pressure_limits_pending_native_group_and_drains_received_workers \
  tests/test_v2_integer_syslog_ingress.py::test_native_tcp_connection_capacity_is_reported_without_claiming_record_loss
