# D32 C202 stop timing: synthetic owner-boundary reproduction

- Candidate: `3096ae7d3648126ac0f072b8126036b489bad7ad`; mainline at execution: `d6042340c5e1164765ee2ff3b2db423ce50831e4`.
- Independent Linux cloud worktree, Python 3.13.5; no device access, databases, native SSH, Product or Windows startup.
- Only recovery owner readback is simulated. Actual `ProductAcResourceBatch.stop/recover` and `ProductRuntimeAcResourceCoordinator.request_shutdown/shutdown_drained` execute unchanged. All synthetic owners are already drained; `_prepared` is empty. Fixed 180ms per read is an injected delay, **not** an observed storage latency or a prediction of field timing.

Run in candidate checkout:

```sh
PYTHONPATH="$PWD/src" python dot/reports/d32/probe_c202_stop_latency.py
```

Observed exit 0 (all assertions passed):

| Scenario | request_shutdown | shutdown_drained poll | readback calls request/poll | pending after shutdown |
|---|---:|---:|---:|---:|
| 0 pending | 0.0000s | 0.0000s | 0/0 | 0 |
| 40 successful reads | 7.2066s | 0.0000s | 40/0 | 0 |
| 40 unavailable reads | 7.2062s | 7.2060s | 40/40 | 40 |

All unavailable rows remain `readback_unconfirmed`; no fabricated evidence or dispatch. Both requests exceeded the 6.5s desktop-side wait observed in the source investigation, in this deliberately injected scenario. The repeated poll retries every unavailable row synchronously. This reproduces sequential amplification and repeated-poll latency at the real coordinator/batch call boundary; it does not prove actual disk latency, Electron exit, native stop or overall Product failure. No production code changed in this delivery.

ROG review recommendation: treat optional, already-drained evidence readback separately from physical drain, using bounded admission/work and truthful unresolved state; do not merely increase the desktop timeout or drop the original proof. Preserve exact identity/receipt checks and ensure no post-shutdown writes. Validate with a managed native entry, measured slow/failed evidence, no repeated full scan per poll, and exact recovery of the original observed result. C202 independent source recovery is complete; formal integration remains blocked pending this review and native acceptance.
