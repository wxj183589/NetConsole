# D34 FIT-02: exact split pending-publication guard recovery

The original B candidate was not committed because the formal exclusive checkout was unavailable. This is an independent cloud recovery of the existing two-file delta; it is not a new implementation or an attempt to bypass the denied ROG registration.

- Fixed verification parent: `verification/nc-lowio-a203-bd42d676@4abf8b08747c56a63972e0a96a72c5e9759f1823`.
- Formal mainline at check: `d6042340c5e1164765ee2ff3b2db423ce50831e4`. GitHub compare: fixed parent 3 ahead / 1 behind, merge base `bd42d6764a21394fa7e22b402b2a4fab4e62b523`. **Never merge the whole fixed combination or this audit branch wholesale.**
- Source only: remote `7055e3402b5020e7caa6aa3f3e61d410fd487c2e`, local `27f2e48ac178ed4562081a1911756dde66f00d45`, exact tree `bb9e48c88138f72c86c644dd76c980acc3d28349`.

## Exact original source, not regenerated

The authorised NC team B task handoff contained a literal three-step source replacement and one test transformation (fixed Git bytes and expected hashes). Only those literal substitutions were interpreted; none of the original tool command, loader, or shell was executed. Base blob assertions and candidate blob assertions both matched. No original session logs were uploaded.

| Path | Expected and recovered Git blob | SHA-256 |
|---|---|---|
| `src/netconsole/backend/v2_persistent_catalog_child.py` | `a2423788ee72525b885382244f15cfdd5115b229` | `810f0bd10f87e194ec805428df62d207dc6b1981a58acf9d5c646e6b16f60cc0` |
| `tests/test_v2_split_ordinary_device_boundary.py` | `e10ee9ba7cb2692e7a62c742728a097fb520700b` | `d150faa944d90ce993c3b89b8f14ad879c3968ad7681a4b74d759cf788565737` |

The guard rechecks and pins the original selected operator CONTROL and receipt *inside* the split DATA lease, checks identity and schema, and rejects pending Static publication before a listener can open. It does not enable writes or fall back to v3. The exact existing source/test are preserved in their own commit, report and runner in a separate commit.

## Actual isolated Linux validation

1. Original negative test on the fixed **unmodified** baseline with explicitly verified module path: reached the forbidden listener in `_serve_split_catalog`, expected RED. Original negative test on candidate: **PASS** (pending state observed within the lease and pinned context, startup-blocked response, all pins/lease cleaned up). Run the same exact original test via `python dot/reports/d34/verify_fit_pending_guard.py baseline /absolute/fixed-base-checkout` and `... candidate /absolute/candidate-checkout`; runner asserts the expected original failure message and `_serve_split_catalog -> forbidden` traceback, accepting only pytest's optional `__call__` wrapper frame. No rewritten test assertion. The original direct runner on Windows was never executed by B due its tool error; this is a new real execution.
2. `PYTHONPATH="$PWD/src" NETCONSOLE_TEST_TASK_ID=dot-d34 python -m pytest -q -p no:cacheprovider tests/test_v2_split_ordinary_device_boundary.py`: **5 passed, exit 0, 2.56s, 1 pre-existing dependency deprecation warning.** Three tests use actual isolated native-format SQLite files via the split TEST initializer (ordinary list and configuration target, CSV/XLSX export) and prove four database files unchanged; one exercises the actual read-only product child entry with synthetic lease/listener and in-memory SQLite, verifying authenticated scope and no write capabilities; one is exact pending guard negative (synthetic native CONTROL/lease). Earlier explicit basetemp setup failed before test entry; default project isolated test root fixed it. The baseline pytest reporting hook collided with globally patched Path methods before reporting; direct call with scoped MonkeyPatch context established the actual intended RED. Those failed harness attempts are not counted as product failures or passing tests.

## Remaining boundary

The exact source/payload is now recoverable by SHA and has executed regressions. Formal Windows protected CONTROL pinning, actual native lease acquisition/release, first-run archive and supervised process/GUI, and production write path remain **NOT VERIFIED**. No formal schema, data root, V1, ROG worktree, VM or mainline modification. No deployment approval. ROG should port only the two-file guard delta to the actually approved split combination after checking for supersession, then run native read-only pending marker / no pending / changed selection tests and genuine lease/handle release before opening a listener. Retain current mainline functionality and tests.
