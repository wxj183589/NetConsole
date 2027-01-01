# D35 — FIT-AP read-only launcher capability recovery

Status: independent source candidate, TESTED (directional), full regression PARTIAL (one baseline failure), ROG review / mainline / Windows Product NOT VERIFIED.

## Provenance
- Official nc-v2 at check: d6042340c5e1164765ee2ff3b2db423ce50831e4.
- Original fixed verification base: 4abf8b08747c56a63972e0a96a72c5e9759f1823. The three launcher paths are byte-identical between this base and checked nc-v2; the wider split-schema combination is divergent and must NOT be wholesale merged.
- Original reviewed F final unified patch recovered exactly from authorized project handoff, SHA-256 `6b760d0717704303f13f120c82aeeb1e2455a0e6b3679baccc895e3bdb584182`, git apply --check PASS. No original command was executed.
- Exact original local commit 1002ca65536e1e0b21cfa488288b006f2050ab37, tree 6fa1b1950301bd249b9203d88dc58e886e1093b7.
- Follow-up local 10b076184ba360ae7105c1eed693eddb5500448b, tree a32aae24133b77caaa04a8b44cbbfcd0fc8c213d. Only test fixture corrected, production/declaration unchanged.

## Contract
Authenticate current child readiness, exact site/launch, v4 read-only and no write/create metadata; require minimal split listening fields, only validated packaged build metadata permitted as extra. Capability getter repeats authentication and rejects child invalidation before/after the probe (no cached permission or new write API). No Main/IPC/Renderer consumption or formal writer enabled.

## Executed on Linux Node v24.24.0
- Original fixed baseline: `node --test apps/desktop_electron/scripts/persistent-catalog-launch.test.mjs` 80/81 PASS, one FAIL, exit 1. Existing failure: private child finite prepare expected list omits actual `mr-channel-busy`. That remains separate and was not modified.
- Exact recovered patch: four new tests pass; paired with existing writer test, 4/5 pass, one FAIL; full file 53 PASS, 31 FAIL, 1 cancelled (85 total), exit 1. Isolated pair identifies nested global fetch mock leakage from split getter test, unrelated to actual production behavior. Other split tests paired with writer passed. This was a real test-suite regression in the recovered candidate.
- Fix: use already-owned fetch mock's mockImplementation and resetCalls rather than layering context mocks on the same global function; preserve all original negative/scoped/read count assertions and original semantic expectations. Cleanup continues in helper via restore.
- Final focused 5/5 PASS, exit 0 (4 new cases + original writer).
- Final full file 84 PASS, 1 FAIL, 0 cancelled, 85 tests. Same exact preexisting mr-channel-busy assertion, no additional failing test. No assertion weakened/ignored. node --check both JS paths and git diff --check PASS.
- Command: `node --test --test-name-pattern='split capability|split startup|split getter|split negative|writer observation' apps/desktop_electron/scripts/persistent-catalog-launch.test.mjs`.

## Scope and integration
Source files: apps/desktop_electron/scripts/persistent-catalog-launch.mjs, .d.mts and .test.mjs. Source SHA-256:
dc912e90a8e7a9c2bb7117c0917c0980af5b3bc1919c2f59ab4c8e98d9a0ee48  apps/desktop_electron/scripts/persistent-catalog-launch.mjs
7c770c471f1940424d5b70c27e7a315a5baa7b7cf899b609e247517011a51098  apps/desktop_electron/scripts/persistent-catalog-launch.d.mts
597f9de8886bef4e0713c27eaeff48c9c0e9428fb917c8dcda75ce2e5d9f936d  apps/desktop_electron/scripts/persistent-catalog-launch.test.mjs

ROG: review only recovered source and explicit test correction, plus backend split readiness dependency. Do not enable v4 capability or consume it in Product before safe official split startup, authenticated lease/protected CONTROL, and native read-only check. Windows child/build announcement, TS project full check, real GUI, formal producer/writer, actual Product and G2 remain NOT VERIFIED. No formal database, V1 data, VM, other worktrees, mainline or formal schema altered. Branch is not integrated. Do not treat baseline failure as pass.
