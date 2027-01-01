# D37: two previously unexecuted isolated regression nodes

Status: Linux exact-node verification PASS (6 cases). Product, Windows, formal split capability/consumer, writer, first-run and VM gates remain blocked/unverified. No production code changes.

## Mixed store versions (B)
Exact candidate SHA 4c7118075be278383bf4151310f551c70549f787, original test blob 7b632cb7beb41e743067576d1d4ddbea4ff61135, test-file SHA256 0c53a76f7e4f50604633d98e2c06b7233cf94594db628d8413c199278b3cf312.
In isolated Dot worktree, Python 3.13.5:
```
NETCONSOLE_TEST_TASK_ID=dot-d37-mixed-store python -m pytest -q -p no:cacheprovider tests/test_v2_fit_ap_static_split.py::test_split_site_foundation_rejects_old_or_mixed_store_versions
..... [100%]
5 passed in 1.60s
```
Exit 0. Original parametrization covers static, dynamic, tasks, history and all old schema. Actual test opens four isolated SQLite files, changes version for one domain (or all old initialization), rejects verification and asserts database bytes unchanged across rejection plus marker absent. No simulated replacement of file I/O; no formal DB / Product / VM. D29 report explicitly covered 3 other distinct test nodes (4 cases), so this is newly executed coverage, not a repeat.

## Existing ordinary inventory refresh (D / P04)
Exact nc-v2 SHA d6042340c5e1164765ee2ff3b2db423ce50831e4.
Test blob 27dc23e1c36067cbef2d216d6dc8fa991bfd0c3c, SHA256 99a5f963d8ce732fb532531c1b76086d7bab4fa069ccdc2a31d340afe8fa380f.
Consumer blob 40d316ecc174e88b9ea7989450c78588639b7882, SHA256 d19de3326a4f095d8f2a83c8161ec0b2c4c6b45ff765c9f49d99d0bf5c982226.
Linux Node v24.24.0, Vitest 4.1.10, existing independently copied dependencies with exact same renderer pnpm lock blob 5141743adf12677fac2eb7d20d2760b4aa010d54.
```
./node_modules/.bin/vitest run src/views/devices/useDeviceInventory.test.ts --testNamePattern='keeps the last verified device page when a reset refresh fails'
Test Files  1 passed (1)
Tests       1 passed (1)
Duration    700ms
```
Exit 0. Existing mock verifies retained last verified page/error on reset refresh failure. Does not prove v4 mixed-domain rejection or native consumer wiring. No modifications to the other Agent's test or code; no equivalent invented patch. This is a Linux independent run, not permission changes or a workaround on ROG. Original DSH ERR_DLOPEN_DISABLED remains unaltered.

Both original isolated worktrees were clean after test. No original data, formal Schema, ROG workspace, GitHub mainline or VM changed. Do not reopen already completed tasks or claim P04 complete; ROG needs formally approved source capability/consumer link. Report-only evidence is separate from integration candidates.
