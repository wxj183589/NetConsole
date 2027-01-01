# D43 — synthetic child process evidence capture

Baseline: GitHub `nc-v2@d6042340c5e1164765ee2ff3b2db423ce50831e4`, verified identical through GitHub compare. The inspected fixed candidate is `4c7118075be278383bf4151310f551c70549f787`; `tests/test_v2_fit_ap_split_product_start.py` Git blob `57fb1b9f4769f83611836b3a9585d0274b9b6925`. No candidate, production source, Schema or original data was modified.

## Concrete gap and use

The candidate's `create()` captures stdout and stderr only into a transient CompletedProcess. Its `run()` captures stdout only, parses lines in a daemon thread without reporting parse failures to the test, and kills a still-running child in `finally`. The imported `control_temp` fixture always removes its owned directory. Pytest's basetemp retention cannot preserve that directory.

This independent helper creates a fresh per-step directory under a caller-authorized, private, persistent evidence root **outside the disposable test fixture**. It records raw stdout/stderr independently during the run, PID, actual return code, timeout/forced kill, protocol-error count and reader-completion status. It never stores stdin, command arguments or the environment. Malformed JSON or early EOF reaches the caller rather than leaving it to time out. No overwrite of an existing label is allowed. Files are synthetic in the tests; real subprocess output may contain sensitive material, so the private evidence directory must not be pushed or shared without review.

For an authorized future native test, the existing fixture owner can integrate the helper as follows (illustration only; not a Windows execution or a production patch):

* Give each first creation, repeated creation, read-only child launch, and mixed-version refusal its own unique label. For first creation use `json_events=False`, send the existing wire bytes, close stdin, wait with the original bound, assert the existing return code, then read the captured outputs if needed.
* For a managed process use `json_events=True`, send the existing wire bytes, consume the exact existing events, perform the original authenticated API assertions, send shutdown, wait and require actual code 0 and the exact closed event. The context manager records failure even when an assertion or event read fails. A forced kill, incomplete reader or malformed event is not clean success.
* While the CONTROL fixture is still owned, and before its cleanup, call `snapshot_manifest()` for the explicitly selected synthetic files to save their relative paths, sizes and SHA-256 outside CONTROL. This is a **hash manifest**, not a copy or substitute for missing original bytes. It refuses absolute/parent paths, symlinks and overwriting a manifest.
* Keep all existing original assertions. The native test owner must independently integrate and verify the wrapper, actual private storage/ACL, process ownership, exact authorized paths and any required full artifact preservation before running native tests. The helper does not preserve the CONTROL directory, does not change ACL or fixture cleanup, does not secure a Windows output root, and does not supervise descendants. It assumes bounded synthetic child output and trusted private paths; it is not a generic production log sink. An incomplete or timed-out capture must remain failed/not verified. A real child raw/stderr output could contain data not suitable for GitHub.

## Actual test verification

Linux Dot isolated checkout; Python 3.13 from the existing Dot venv. No network or device communication, no VM, no Product, no Windows CONTROL, no native lease, no formal database, no original evidence. Command:

```
PYTHONDONTWRITEBYTECODE=1 ../dot-d31-python/bin/python -B dot/reports/d43/test_evidence_capture.py -v
```

8 synthetic standard-library cases PASS:

1. Exact normal listening event plus non-UTF8 stderr capture; PID/exit/readers recorded.
2. Nonzero exit 7 retains exact stdout/stderr bytes.
3. Malformed stdout JSON reaches caller with evidence.
4. Early EOF is a protocol failure, not a timeout.
5. Timeout kills only the child launched by this helper and preserves partial output; receipt is not clean exit.
6. Duplicate label and traversal label rejected; existing evidence untouched.
7. Explicit fixture hash persists after synthetic fixture teardown; no fixture bytes copied.
8. Non-JSON stderr is captured independently and does not break a valid stdout event.

**Status:** synthetic utility tested, no Windows native / CONTROL / Product acceptance. No original 16 artifacts recovered; no official nc-v2 integration or product repair. The next action belongs to the authorized native test owner; this is a small reusable test tool for that work.
