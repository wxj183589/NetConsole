# D40 — Scheduler reservation cancellation and admission regression probe
Baseline: `d6042340c5e1164765ee2ff3b2db423ce50831e4` (Scheduler blob `5922fdfee894dd4a63b4ed5a4e16501c68099e17`, SHA-256 `0ea8b11d7483c79a1fb3cd6a15c1cfb5658f7ae0bc08acc231fc4b56f76c0ee6`). No production changes.

This is a distinct executable acceptance probe for C203's reservation seam, not another Mesh Event race or a native timing test. The real Scheduler worker enters an injected reservation callback, held by a deterministic Event barrier. Three other threads call exact pending cancellation, unrelated admission and budget observation. The condition's nonblocking acquisition is checked during the barrier; the fixture releases it after three bounded 0.20 s observation intervals. A simulated lease and two harmless callbacks replace native SSH. No database, device, socket, credentials, or Windows native permission operation.

```sh
PYTHONPATH="$PWD/src" python dot/reports/d40/probe_reservation_boundary.py
PYTHONPATH="$PWD/src" python dot/reports/d40/probe_reservation_boundary.py --require-responsive
```

Observed on cloud Linux/Python 3.13.5: characterization exits 0; future responsiveness gate exits 1 at `reservation holds Scheduler condition`. While the reservation is stalled, cancel, unrelated submit and snapshot all wait; after the injected ~0.60 s barrier the old ticket has already been claimed, pending cancellation returns false and the original synthetic Owner executes once. The independent callback executes once, lease release count 1 and final four budget counters zero. Exact JSON observations in measurements.jsonl. The injected delay is not physical SSH or NTFS performance. The future gate requires cancellation and unrelated submission/snapshot to respond during the stalled reservation, original pending ticket cancelled before claim, no original Owner callback, exactly one eventual lease release and no leaked budget. Bounds are probe-time, not a Product SLA.

ROG should use this as an initial RED regression when implementing the authorized two-stage reservation seam: snapshot exact ticket inside the Scheduler condition, perform actual reservation off-lock, recheck the exact ticket/generation and capacity before claim, release losing lease off-lock. Already claimed work must be separately drained; the probe does not establish strict C203 journal attribution, native handle release, runtime shutdown or Windows Product acceptance.
