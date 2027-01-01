# D33 C202 stop/readback boundary candidate (independent)

- Formal `nc-v2` at start: `d6042340c5e1164765ee2ff3b2db423ce50831e4` (not changed).
- Prior exact recovery: `3096ae7d3648126ac0f072b8126036b489bad7ad`; D32 reproduction parent `73072d52a422d29ab0eb0232a7bcb8871407725c`.
- Source-only remote commit `fa6d89695a18fa7f07931b104a043c2dcb2031be`, local source commit `7a171791067fdc5177cef79569f4d2fc3ca2fbe2`, exact tree `9542b6f213d9322cb35706c12fc84efefa638c7e`. ROG should review the precise code diff against current mainline (including prerequisite C202) rather than merge the whole audit branch.

## Actual changes

- Batch physical `recover_drain` excludes already-drained optional evidence retries; runtime and Ground stop use it. Product shutdown closes optional readback admission; `shutdown_drained` still returns false until any *already in-flight* readback exits. No background workers or detached I/O are introduced.
- Explicit current-batch `recover` retains the existing scoped stop API and exact source/session/operation/generation/receipt verification. Retry at most one pending item per call; nonblocking retry lock avoids repeated concurrent attempts, and a failed item rotates fairly. Other pending rows remain unconfirmed. Physical parked drain still follows the existing ownership recovery path, never promoted by a successful optional read.
- A reason marker identifies only eligible C202 pending rows. Mature AC renderer exposes an explicit one-record retry for a known terminal batch, using the existing authenticated scope; no collection restart, no API/IPC/schema changes. Existing History links remain available.

## Reproduction and validation

Old fixed D32 source, explicit import path: new shutdown regression failed as expected (`40 == 0`, exit 1). Fixed candidate Python 3.13.5, `PYTHONPATH="$PWD/src" python -m pytest -q -p no:cacheprovider` on:

- `tests/test_v2_ac_resource_batch_drain_boundary.py`
- `tests/test_v2_ac_resource_batch_observed_recovery.py`
- `tests/test_v2_product_ac_resource_batch.py`
- `tests/test_v2_product_collection_batch_isolation.py`
- `tests/test_v2_product_fit_ap_optical_parent_drain.py`
- `tests/test_v2_product_runtime_ac_resources.py::test_ac_batch_stop_does_not_return_or_cancel_a_successor`
- `tests/test_v2_product_runtime_ac_resources.py::test_ground_ac_resource_cycle_exact_admission_observation_and_stop`
- `tests/test_v2_product_runtime_ac_resources.py::test_runtime_ac_batch_exact_addresses_raw_facts_and_cold_reparse`

**50 passed, 7 subtests passed, 1 existing dependency deprecation warning, exit 0 (68.23s).** Covers exact/mismatched identity, failed retry rotation, concurrent in-flight readback, explicit retry after partial, actual isolated native-shaped data paths and successor protection. No field devices accessed. Renderer `vitest run src/views/ac-management/AcManagementView.behavior.test.ts --reporter=dot`: **56 passed, exit 0**, existing component-stub warnings. Explicit retry test verifies same batch/site/launch, no collection restart, receipt only after success. Type check `NODE_OPTIONS=--max-old-space-size=4096 vue-tsc -b --pretty false`: exit 0. First default 2GiB heap ran out of memory; no source change or weakened check to recover. No installer build.

Same isolated synthetic 40 x 180ms read injection: `PYTHONPATH="$PWD/src" python dot/reports/d33/probe_c202_drain_boundary.py` exit 0, values in `measurement.jsonl`. One explicit read ~0.180s, zero optional reads during shutdown/poll, both less than 0.0001s in this fixture. The failed case retained all 40 unconfirmed records; success verified one and retained 39. This is a deterministic injected owner-boundary experiment, **not physical storage or Windows Product timing**.

## Remaining gates

- A single already-started slow read may still delay *confirmed product exit*; shutdown does not claim completion while it is in flight. Physical parked-owner recovery may still require native I/O; no claim of an absolute wall-clock bound for every stop. Explicit user retry can last as long as that one verified read.
- C202's in-memory batch retry queue remains launch/current-batch scoped. A subsequent batch/exit can replace that transient queue; persisted exact History/Raw/Facts remain unaffected by this change. Durable prior-batch retry and native cold-read UX need separate review; no claim that D33 implements durable retry for every history row. The renderer only offers retry where the actual pending reason marker was earned. No fake recovery or synthetic G2.
- ROG needs native managed stop with actual slow/unavailable evidence, actual process exit, no late start/write, exact persistent history read, and full source review. Product/Windows/field verification remains NOT VERIFIED. Independent candidate only, no production DB or schema changes, no mainline integration.
