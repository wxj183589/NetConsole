# V2-C01 collection coordination contract

This is the protocol-neutral bounded engine; it is not a transport driver. The
protocol adapter supplies acquisition and enforces native per-read limits.
The product wiring will supply the durable data sink, parser, and idempotent
projection; no default legacy path is switched by this module.

| Mode | Acquisition | Confirmed Raw writes | Parser and projection |
| --- | --- | --- | --- |
| STANDARD | explicit adapter, finite plan | required before parse | required (synchronous first slice; async C11 follows) |
| COLLECT_ONLY | explicit adapter, finite plan | required | refuses these capabilities |
| OFFLINE_REPLAY | forbidden | no writes to original Raw | requires known durable rows from a scoped replay reader |

Every job has a bounded source/stream, positive sequence window, cooperative
stop token, deadline and admission slot. At most one accepted response is
held by the engine per slot, plus bounded parser/adapter prerequisites. Fixed
budget defaults are not product device-safety limits or measurements. No
internal queue; admission returns BUSY. Retry only explicit recoverable errors
before a response is received, and never advances the sequence for a retry.
The stored format and role are supplied by the adapter: decoded text, captured
wire frames and historical records are distinct. Per-response receipt must
match its exact observation and site-scoped content hash.

Once an adapter returns a complete bounded response, stop/deadline is observed
after confirming that response's persistence. A storage failure is explicit
and prevents advancing to the next command; the caller is responsible for
durable stop/sealing log and retry/resume. A parser failure cannot undo the raw
receipt and does not imply that the network failed. The offline reader must
revalidate persisted authority, binding and payload before yielding; the
engine checks content/identity, scope and increasing sequence again, and the
projector must key by observation and parser version in its local transaction.

Current tests cover ordering, exclusion, mode capability denial, byte limits,
clock/sequence boundaries, exact digest, cancellation, retries and concurrent
admission. No device connection and no direct production or installed runtime
dispatch. Required later: a supervised C11 queue, actual protocol entrypoint
wiring, explicit GAP metadata, runtime resource telemetry and product E2E.
