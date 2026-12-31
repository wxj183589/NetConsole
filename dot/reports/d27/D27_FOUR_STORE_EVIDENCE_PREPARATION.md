# D27 four-store / Raw cold-read evidence preparation — PARTIAL

Baseline nc-v2 f9793b009c5f3bbf9c318e599ef88728ff4c0c2d, checked at 05:00 UTC+08; previous 09ed2b29bce626da5a249059bfe5f73dd9ff9c53, 2 commits, fast-forward. No changes to production source or databases; no site activity and no real Product evidence.

## Mainline incremental verified result

- 672782ac57253df008353f312afe80d71edc7de8 (04:47:38, mengyou; codex-B): new Deep MR single-session gate contract and tests.
- f9793b009c5f3bbf9c318e599ef88728ff4c0c2d (04:53:58, mengyou; codex-B): exact dispatch and stop evidence binding. Work unit, reserved probe/MR task-session, stop ID, owner monotonic time, ready vs authorized vs confirmed dispatch; late dispatch cannot cancel stop, no-dispatch requires positive exact evidence.
- Total two changed files: src/netconsole/backend/v2_product_deep_mr_contract.py and tests/test_v2_product_deep_mr_contract.py (gate + targeted tests; no FIT-AP DDL or Repo/Schema change).
- The module docstring explicitly says not installed by Product runtime. git grep DeepMrSessionGate on this SHA found only definition and tests. No formal Owner/Scheduler/Task/Raw/Facts/History product wiring established by these commits. Treat as contract progress, not Product lifecycle verified.
- On ROG isolated worktree: default Python 3.10 import failed because enum.StrEnum is not available. Switched to already installed Python 3.13 without updating dependencies or configuration. Command: set PYTHONPATH to isolated worktree src, PYTHONDONTWRITEBYTECODE=1, py -3.13 -m unittest discover -s tests -p test_v2_product_deep_mr_contract.py -v. Actual 13/13 PASS exit 0. No real device or Product.
- NC control interface unreachable; no new task dispatch; ROG remains sole production controller. Follow-up wiring to actual owner/independent Core readback and cold evidence should be checked against current assignments before any task proposal.

## Reuse instead of duplicate Schema or QA machinery

| Stage | Existing mechanism at pinned ref | D27 action / boundary |
|---|---|---|
| Real typed Static preparation | D23_prepare_adaptation.py (a3af64c987f07492dbf06881fe9121d77da8a443) | Reuse D23 prepared real sanitized 193/1633 topology; exact formal candidate export, no guessed IDs |
| Four-store integrity, site/domain and typed references | D23_cold_read.py modes snapshot/verify; exact actual mappings, ap_owner, read-only immutable, no sidecars | Reuse D23 report, not new DDL |
| Raw bytes/receipt/Facts/History after cold read | Existing tests/test_v2_persistent_raw_pair.py; product runtime Syslog / Quick Ping recovery / Heartbeat / optical / MR tests | D27 offline binding. Input must be independently supplied from ROG candidate run; exact digest across before/after typed scope and actual artifact files |
| Stop/drain and owner lifecycle | New Deep MR contract tests; existing test_v2_online_mr_cold_round_recovery.py; test_v2_product_runtime_resident_switch_syslog_recovery.py | Targeted existing tests and actual Product lifecycle evidence required. Synthetic tests alone do not prove release |
| Windows/Electron installed and live site | ROG-provided owner/scheduler/Task/Raw/Facts/Current/History process evidence | No product run by Dot; WAIT actual safe isolated candidate/run |
| Production gate | scripts/maintenance/produce_production_current_head_evidence.py coordinates canonical producers with existing gates | Do not execute against production; defer formal gate to ROG |

## D27 tool and evidence boundary

D27_EVIDENCE_BINDING.py consumes only a named offline bundle within a newly designated independent VLAB D27 child directory, pinned 40-char candidate SHA. It refuses links/reparse/hardlinks, unsafe basename paths, duplicate JSON keys, wrong typed site/scope, missing/mismatched four distinct store digests, duplicate stores, active sidecars, Raw digest mismatch, mismatching closed/reopened receipt/Facts/History export hashes, task/session or typed observer mismatch. It requires the D23 isolated cold-read result and binds the four file bytes to its digest declarations, without running SQL again. ROG supplies independently attested exports; checker does not infer semantic equality beyond exact evidence hashes, and must not be treated as authority for new IDs. Whole export hashes must be defined on the same canonical sorted projection, not entire mutable DB byte identity across Product runs. If the actual candidate needs different formats, explicit adapter after schema and contract approval; do not silently manufacture fields.

D27_SYNTHETIC_TEST.py creates only its own new isolated dummy SQLite/files. 9/9 assertions passed twice (initial fixture and reproducible checked-in script): valid same integer DEVICE/FIT_AP typed roles accepted but remains NOT_VERIFIED; wrong candidate, cross-site, wrong kind, task, Raw hash, path traversal, duplicate file, WAL sidecar refused. All evidence here is synthetic. No raw field data or private manifests included. A successful D27 result is OFFLINE_ARTIFACT_BINDING_PASS / PRODUCT_NOT_VERIFIED.

## Remaining gates

D26 still WAIT_SCHEMA_CANDIDATE; no real FIT-AP split candidate on nc-v2. D27 reusable preparation is complete, actual Product/Windows/field evidence unavailable. ROG must give exact source/build/instance provenance, valid four-store schema/typed reference contract, formal independent evidence of authorized isolated acquisition and real receipts, Current/Facts/History before and restart readback, actual stop/drain/ownership release, process and handles verification. D28 G0 19/G1 21/G2 0; no new genuine sample received. No promotion of G2 or RC1.
