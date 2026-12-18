# E16: first trackside optical update and SQLite contention

**Decision:** remove one duplicate optical-current lookup from the existing AP write transaction. No schema change, cache, retry, timeout change, or product index is included. The reported field/Windows first-update slowdown (T02) is **not** diagnosed or closed.

## Actual product paths

- `TracksideApBusinessView.vue` “更新全部光衰” → `startTracksideApUpdate` → `POST /api/rail-transit/trackside-ap-business/update` → registered `trackside_ap_optical_update` → `run_trackside_ap_optical_update` → existing switch and FIT-AP workers and repositories.
- The Linux TEST ran the **registered handler** with parsed H3C CLI fixtures for one switch, one AC and 16 FIT-APs. Only the connection transport was simulated. It did not invoke the POST's production subprocess with fake transport. Initial, post-collection and lock-held reads used the actual ASGI `/rows` and `/issues` routes. Frontend regressions cover the existing button and request wiring, not a Windows/Electron launch.
- Confirmed independent persistence: the switch DOM read back `-6.10 dBm` and AP DOM `-17.10 dBm`; 16 current AP results were actually in SQLite. Native and legacy history modes were exercised, without migrating any existing business database. To isolate one writer timeout without consuming the FIT-AP failure path, the simulated AC refresh in the deadline case waits until the writer lock is released.

## What caused work and what caused waiting

1. **Cold product snapshot:** an already initialized isolated database was read once either without a preceding table view or after the user-visible page had loaded. The colder path opened repositories and built the snapshot; a populated page made the registered job's snapshot a much smaller revision check (209→16 profiled statements in the measured cold-then-repeat job on the same native-history fixture). No `Database.initialize`, schema/index creation, or DB conversion ran in the job. First observations may additionally check whether legacy history exists and insert native initial samples. This SQL was not removed.
2. **Independent SQLite WAL writer:** at the exact `device_optical_retention_meta` INSERT in switch optical persistence, another connection acquired `BEGIN IMMEDIATE`. An independent read still returned the prior committed switch DOM while the INSERT was blocked. Releasing the lock allowed the unchanged writer to finish and both endpoints to read back. Holding it beyond the unchanged 10,000 ms busy timeout returned `SQLITE_BUSY` (about 10 s on the measured statement), produced `FAILED / TRACKSIDE_PERSISTENCE_FAILED`, and did not turn the missing switch sample into a successful write. The later FIT-AP sampling still produced its own measurement. Both old lookup and new lookup exercised these conditions; the update does not eliminate real writer contention.
3. **Duplicate current rows in the AP transaction:** for an AP with an authorized engineering association, treatment and lifecycle previously read and decoded the same ordered current rows twice while the AP writer was already holding SQLite. Lifecycle now receives the already-read rows only when the same SQLite transaction is still active and the exact site, AP identity and AP UUID are unchanged. The two reads had no intervening write. It still checks engineering membership and the lifecycle table. An autocommit caller or differing legacy identity performs the original separate lookup. The public lifecycle method independently reads rows as before. On the 16-AP fixture this removed 16 SELECTs (32 → 16) on both first and subsequent jobs. This is a deterministic SQL-count result, not a claim of a particular task speedup.

## Complete data comparison

Two fresh copies of the same byte-for-byte SQLite checkpoint were fed the same six explicit AP and switch observations. The old behavior arm forced the previous lifecycle SELECT; both arms used the actual repository and product read APIs. Fixture clocks for snapshot, snapshot age and timing and fixture-generated event/snapshot IDs were fixed so no response fields were excluded. Exact JSON equality covers six full `/rows` bodies, six `/issues` bodies and six wrong-site 409 bodies, plus complete rows (with IDs and clocks) in the six persisted optical tables. Cases include initial attenuation, duplicate value at a newer time, late older observation, timeout, recovery at explicit zero, and recurrence. The successful pairs preserved independent switch/AP timestamps, unchanged treatment event status, and no fabricated value when absent. A separate regression proves the legacy-identity and autocommit rereads.

## Index experiment, not enabled

The existing `(ap_identity=? OR ap_uuid=?)` lookup uses only a site prefix and scans that site's current rows; merely adding `(site_id, ap_uuid)` was no solution in SQLite's query plan. On 5,005 synthetic rows, it still sampled about 3.529M VM steps across 100 calls. A **TEST-only** disjoint `UNION ALL` plus that index sampled about 32.9k VM steps: the two branches each seek on their own key, preserve the old `updated_at,id` order and do not repeat a row which matches both branches. Four matching complete rows, including two equal-time candidates, and the projected two endpoints were identical; an equal identity at a second site was excluded. The fixture measured another 139,264 allocated page bytes and 2.9–16.6 ms to create the index in two separate one-off runs. The paired 5,000 synthetic indexed-column updates were rolled back (not durable commit/write throughput). A later explicit maintenance candidate must benchmark concurrent reads and writers, commit/WAL/space costs, migration/rollback and Windows; dropping the provisional index released pages to the freelist, not necessarily back to the OS. There is no production index/SQL rewiring, no DDL on the first update, and no dependency on the experimental result for this change.

## Reproduce (Linux TEST)

From the project root with managed test dependencies:

```sh
export NETCONSOLE_RUNTIME_MODE=test NETCONSOLE_ALLOW_PRODUCTION_WRITE=0 NETCONSOLE_COLLECTION_MODE=disabled
export PYTHONPATH="$PWD/src"
python -m pytest -q -s tests/test_v2e_trackside_optical_first_write.py
python -m pytest -q tests/test_optical_retention.py tests/test_ap_optical_treatment_event_history.py \
  tests/test_v2d_trackside_switch_admission.py tests/test_trackside_ap_web.py tests/test_ac_management.py \
  -k 'optical or writer or switch_admission'
python scripts/architecture/run_all.py
```

Validation: 10 E16 scenarios, 96 existing targeted Python and 78 Vue/API tests; architecture guards 12/12 and Ruff passed in isolated TEST. Phase wall times are single-sample instrumentation, thread CPU/wall values are separate and concurrent stages must not be added. The companion JSON is a measurement receipt; these are not RSS, P95/P99, Windows, physical-site or production results. For T02, collect Windows first/repeat per-stage timing and SQLite error code/operation/local writer trace and compare the duration of external/device transport, schema/startup and storage without changing retry/settings or exposing field data.
