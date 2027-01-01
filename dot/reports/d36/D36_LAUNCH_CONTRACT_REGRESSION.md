# D36: independent repair of stale launcher contract assertion

## Scope
Official remote nc-v2: d6042340c5e1164765ee2ff3b2db423ce50831e4.
D35 final source/test isolation candidate: 6046c0355927725318fa78c10b664d5114fd4aba (local byte-identical tree 10b076184ba360ae7105c1eed693eddb5500448b).
D36 is independent of D35 and can be reviewed against nc-v2 directly. No productive code, schema, real data, capability, runtime access, or existing worktree modified.

## Defect and evidence
The existing actual private child fixture at persistent-catalog-launch.test.mjs:1977 explicitly advertises runtime_collection_operations including 'mr-channel-busy'; the exact array assertion at 2112 omits that one operation. The very same fixture validates radio 1–3 and explicit accepted radio 2 and rejected radio 4 after the stale assertion. Formal launcher verifies operation membership; backend v2_persistent_catalog_child.py:2278 announces MR_CHANNEL_BUSY only when provided by actual owner operation. Thus the outdated exact expectation fails before exercising the preexisting positive and negative dispatch checks. It is not a missing runtime feature and removing capability or weakening the assertion would be incorrect.

D36 adds only 'mr-channel-busy' in its exact advertised position to the complete deepEqual array. All other checks unchanged; no skip, filtering, fallback, assertion relaxation or authorization change. Exact one-line patch SHA-256 e8c6c9b3b99898bd906dd343f7c18248ddad56f54568a35523af130b984c2549.

## Actual tests
Linux Node v24.24.0; private synthetic child with real loopback HTTP, not Windows or production data:
- Baseline mainline test `node --test --test-name-pattern='actual private child runtime finite prepare' apps/desktop_electron/scripts/persistent-catalog-launch.test.mjs` 0/1 PASS (exact stale list; existing newly advertised operation present).
- Same exact test after one-line correction 1/1 PASS (~15.34s); exercises through existing credential, start, exact radio rejection, Tasks/Raw proof, cancellation, close assertions.
- Full mainline-based candidate `node --test apps/desktop_electron/scripts/persistent-catalog-launch.test.mjs` 81/81 PASS, exit0, 0 cancelled/skipped.
- Separate isolated combination D35 exact source/test-fix + D36 one-line patch (git apply --check PASS) 85/85 PASS, exit0, 0 cancelled/skipped; no modification of D35 worktree. This resolves the one remaining known failing assertion reported in D35.
- git diff --check PASS.
39035b0b546de3936066ee7778e37b0e46a8c8cd004acc5496a622b9af751352  apps/desktop_electron/scripts/persistent-catalog-launch.test.mjs

ROG review: apply one-line test assertion correction alone; D35 is a separate candidate, still requires formal safe split startup, native capability verification, and actual Product/Windows acceptance. The 81/81 and 85/85 results apply only to these fixed Linux Node contract files, not full product or CI. Do not merge the fixed split combo wholesale.
