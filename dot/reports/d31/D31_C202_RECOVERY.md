# D31 / C202 exact candidate recovery

Base nc-v2: `d6042340c5e1164765ee2ff3b2db423ce50831e4`.
Parent on the independent Dot branch: `da3e3f25e44a7151e3ea23e2eb6609ab12220d91`.

The original C202 in-memory candidate and its independent 3/3 result were located in the authorized NC team's durable subagent history (2027-01-01 17:20:03 UTC+08). The two original files were recovered via literal substitutions against the pinned Git source; the original command and test replay were **not** executed. Both recovered files independently match the original verified full Git blob and SHA-256 exactly:

| Path | Git blob | SHA-256 |
|---|---|---|
| src/netconsole/backend/v2_product_ac_resource_batch.py | da5612900bcf0ab4eb0a64ef331f02d889edcf39 | 713fd11076faadb68128bd7120311e51112f202d101a64cff2b9b0c2b5ff3b78 |
| tests/test_v2_ac_resource_batch_observed_recovery.py | 542fc277861077a1bc79806d4721968e8671a221 | e199762cbb288ffd48734d3c81dace54897cb890c368f60addb604fc6c5bbaa4 |

Exact change: retry verification of a completed OBSERVED AC batch row when its original evidence read failed after drain, preserving the original owner and exact task/session/source/generation/device/address/role/outcome/count/receipt. Do not dispatch another acquisition. Original candidate and tests are preserved byte-for-byte; no additional production edits.

Independent Linux cloud validation in an isolated checkout, Python 3.13.5:

- Base production imported explicitly from the untouched sibling checkout: the new exact test fails as expected, with 0 recovery reads instead of 2. A prior pytest cross-worktree invocation was not counted because it did not independently pin the imported production module.
- Candidate: `python -m pytest -q -p no:cacheprovider tests/test_v2_ac_resource_batch_observed_recovery.py tests/test_v2_product_ac_resource_batch.py tests/test_v2_product_collection_batch_isolation.py tests/test_v2_product_fit_ap_optical_parent_drain.py`: **42 passed, 7 subtests passed, 1 dependency deprecation warning**, 59.98 seconds, exit 0.
- `git diff --check`: PASS. Original candidate file hashes unchanged.

No real device or official database was accessed, no VM or Windows Product test was run, no formal Schema or mainline ref was modified. This is a reviewed-candidate handoff for ROG, not a claim of integrated or field-verified behavior. ROG must review recovery/readback semantics, concurrent group replacement, and native Product acceptance before integration.
