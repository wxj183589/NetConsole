# V2-C03 bounded product Ground wiring

The actual Backend create_app composition may accept one explicitly enrolled
GroundV2Wiring in a TEST process with matching V2 Repository authority and
legacy collection disabled. Only that legacy site name receives the nonstandard
ports; changing site cannot rebind them. The HTTP caller still provides the
expected current site, never a file path, IP, callable or collector configuration.

The product path is GroundUnattendedView execution view → existing Ground
endpoint /start → GroundUnattendedApplicationService → explicit collect-only or
replay ports → bounded C01 engine. STANDARD with no V2 opt-in stays on the old
supervisor. No nonstandard mode falls through to it. The focused integration
fixture uses process-output bytes (fake source and a true pure fping parser,
not ICMP wire), the common scoped TEST FileReceiptSink and the four-domain
repository. COLLECT_ONLY writes the raw receipt before a catalog row and
performs no parser or projection. OFFLINE_REPLAY rechecks exactly those stored
bytes and updates a versioned idempotent TEST projection without invoking the
capture transport. API returns measured stage counters without treating replay
as new acquisition. The fixture exercises both through actual app lifespan and
router and denies cross-site and incorrectly configured runtime.

This step only enables finite request-scoped work (no public arbitrary
transport, no actual target selection or installed default switch). Remaining:
managed job registry/asynchronous start+stop, resource monitoring, production
capture adapters per source, sources with durable task checkpoint/restart and
old UI/device/Windows regression. Do not claim field verification.
