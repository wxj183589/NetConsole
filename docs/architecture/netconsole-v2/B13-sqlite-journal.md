# V2-B13 synthetic journal/lock experiment

This opt-in Linux TEST probe makes one exclusive temporary database per journal mode, in its own child process. It opens no existing database, writes no real data, and leaves Shadow and product journaling at their existing defaults. It compares SQLite DELETE/FULL vs WAL/FULL, not durability-normal vs durability-relaxed. The scalar tuple (id, value, tag) and item order are identical. 128 idle and 128 overlapping batch samples per mode, 128 rows per batch. Alternating phases share the growing DB and a dedicated read-only connection pins each old snapshot for 12 ms starting at the writer’s commit phase. WAL auto-checkpointing is **deliberately disabled** to exercise backlog/reclaim explicitly, not to model a product checkpoint policy.

Reproduce from the checkout with an absolute test DataRoot outside the probe's private scratch tree:

```bash
export PYTHONPATH="$PWD/src:$PWD"
export NETCONSOLE_RUNTIME_MODE=test NETCONSOLE_ALLOW_PRODUCTION_WRITE=0
export NETCONSOLE_DATA_ROOT=/tmp/nc-b13-unrelated-test-root
python scripts/dev/b13_sqlite_journal_probe.py --rounds 128 --batch 128 --hold-ms 12
python -m pytest -q tests/test_b13_sqlite_journal_probe.py
```

Raw metrics: [B13-sqlite-journal-results.json](B13-sqlite-journal-results.json). Linux x86-64 cloud, 9 reported CPUs, SQLite 3.46.1. Numbers are one POSIX local run and not Windows, live DataRoot, field collection, or production acceptance.

| Metric | DELETE/FULL | WAL/FULL |
|---|---:|---:|
| Idle commit P50 / P95 / P99 (ms) | 1.62 / 2.38 / 3.03 | 0.95 / 2.06 / 3.24 |
| 12 ms held-reader commit P50 / P95 / P99 (ms) | 20.53 / 22.25 / 23.69 | 0.94 / 1.91 / 2.95 |
| Held-reader full batch P50 / P95 / P99 (ms) | 20.84 / 22.61 / 24.12 | 1.23 / 2.49 / 3.31 |
| Write phase elapsed incl. reader harness (s) | 3.20 | 2.14 |
| Approx. rows/s incl. reader harness | 10,239 | 15,335 |
| Write phase CPU (ms, process incl. reader threads) | 410.10 | 443.39 |
| Worker peak RSS (KiB, excludes recovery child) | 21,736 | 21,896 |
| Largest observed journal file (bytes, sampled at batch boundaries) | 12,824 rollback journal | 5,693,872 WAL + 32,768 SHM |
| Closed DB file (bytes; no sidecars) | 2,543,616 | 2,543,616 |

The commit measurements include lock scheduling, sync, journal handling and return overhead; they are not pure wait numbers. In the separate competing-writer probe with a 20 ms configured timeout, both modes returned `SQLITE_BUSY` in 12/12 attempts; median busy waits were 20.49 and 20.48 ms, respectively. No P95/P99 is reported for 12 requests. WAL therefore avoided the reader-induced commit wait in this case but did not solve competing writers.

With the WAL reader pinned, TRUNCATE took 24.62 ms and returned (busy=1, WAL=1382 frames, checkpointed=1382 frames), i.e. copying frames did not permit truncation. After release, TRUNCATE completed in 0.65 ms with (0,0,0), reducing the 5,693,872-byte WAL to 0. Nominal file sizes are not allocated filesystem blocks or end-to-end write amplification.

Every row and typed field matched: 32,768 rows in both modes, SHA-256 `65b25490de675be86d7ee5df56f0b78ec935fa0f85f39b245ffa6d2cef60d19f`. For each mode, a worker exited with `os._exit(77)` after committing 128 rows and inserting another 128 without commit; reopen verified the committed batch, discarded the tail, found no integrity error, and reproduced identical full-content SHA-256 `1463ec9ba4f9f2ba57ff61227c4333aaf66706bbb1580ff81818f11b2b85a729`. A process exit is not simulated power loss.

**Decision:** retain DELETE/FULL in the default Shadow path. WAL remains a measured candidate only for actual long-reader overlap, with independent checkpoint/WAL-storage budget, read lifespan, writer contention, native Windows, export/backup and crash/power-loss verification. No production tuning inferred from this synthetic run.
