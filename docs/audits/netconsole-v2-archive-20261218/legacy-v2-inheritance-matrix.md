# Legacy fixes to NetConsole V2 inheritance matrix

Status is intentionally conservative. A legacy PASS is not promoted to V2 inherited PASS unless the V2 source, call chain and acceptance boundary are directly evidenced.

| Legacy scope | Legacy result | V2 modules | Inheritance | Risk |
|---|---|---|---|---|
| NC-FIELD-013 | PASS_WITH_EVIDENCE_CAVEATS | M09; M14 | PARTIAL | V2 C evidence is not a product cutover or field acceptance |
| NC-FIELD-014 | PASS_WITH_EVIDENCE_CAVEATS | M09; M14; M19 | PARTIAL | 184 AP first-load, slow disk and cancellation fault injection not rerun in V2 |
| NC-FIELD-015 | PASS | M02; M03; M09 | UNVERIFIED | No direct V2 C call-chain evidence for console target-field behavior |
| NC-FIELD-016 | PASS_WITH_EVIDENCE_CAVEATS | M10; M13; M14; M19 | PARTIAL | Real abnormal-power-loss recovery is not verified |
| NC-FIELD-017 | PARTIAL | M10; M14; M18; M34 | PARTIAL | 8/24-hour stability, A-to-B-to-A and FPS remain open |
| NC-FIELD-018/019 | PASS / PASS_WITH_EVIDENCE_CAVEATS | M01; M04; M05; M06; M20 | PARTIAL | Stable identity and engineering association need direct V2 reader/API reconciliation |
| NC-FIELD-020/021/023/025 | PASS_WITH_EVIDENCE_CAVEATS | M15; M16; M18; M23; M34 | PARTIAL | Installation, oversized history and conflict samples remain open |
| NC-FIELD-022 | PASS_WITH_EVIDENCE_CAVEATS | M15; M17 | PARTIAL | Interrupted snapshot caveat remains |
| NC-FIELD-024 | PASS_WITH_EVIDENCE_CAVEATS | M13; M14; M16 | PARTIAL | No batch rewrite of real DB and no full source migration |
| NC-FIELD-026 | PASS_WITH_EVIDENCE_CAVEATS | M13; M19; M23 | PARTIAL | V2 export scope and all-source query parity not proven |
| NC-FIELD-027 | PARTIAL | M11; M14; M19; M34 | PARTIAL | Large continuous history and quantified resource release remain open |
| NC-FIELD-068 | PASS | M04; M05; M09; M20; M23 | PARTIAL | No direct V2 product switch; no hardcoded site is an inherited invariant, not a migration proof |
| NC-FIELD-069 | PASS | M06; M09; M20; M23 | PARTIAL | V2 C ledger explicitly says product export and multi-computer exchange are not switched |
| Legacy AP optical canonical fixes | PASS in legacy scope | M07; M09; M23; M34 | PARTIAL | AP-side and switch-side measurements must remain separate; V2 direct parity not proven |

## Summary

Rows: 14
PARTIAL: 13
UNVERIFIED: 

No row is marked INHERITED. The V2-C evidence package and the 34-module ledger explicitly retain old paths and isolate new paths; direct inheritance requires later module-by-module call-chain and acceptance evidence.