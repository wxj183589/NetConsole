# Product host approvals and Quick Ping admission

The first-party Windows V2 product source launcher selects
`netconsole.backend.v2_persistent_product_child` and sets Desktop mode itself.
The packaged Electron launcher selects the package-owned
`NetConsoleBackend.exe --v2-product-child` entrypoint and sets
`NETCONSOLE_RUNTIME_MODE=desktop-packaged`; it never invokes a source module or
accepts a caller-selected Backend path.
The legacy and standalone read-only Catalog launchers do not inherit this
mode or construct a product collector. Product selection requires the fixed
protected operator profile. Direct receipt hand-offs and roster alternatives
do not get a product collector.

The fixed primary Catalog receipt directory may contain one separately
provisioned `product-quick-ping-approval.json`. This is not a renderer DTO,
nor is it created by starting the application. The protected native reader
pins the directory's identity, validates the file's ACL, and requires a
bounded canonical JSON object with precisely these fields:

- `kind`: `netconsole-v2-product-quick-ping-approval`; `schema`: integer 1.
- `site_id`: exact decimal string from the primary enrollment; `root_volume_id`,
  `root_file_id`, and `ready_marker_sha256`: exact primary receipt witnesses.
- `static_file_id`, `guard_file_id`, `tasks_file_id`, `history_file_id` and
  `raw_directory_id`: distinct, existing native file or directory IDs.
- `admission_id`, `source_id`, `generation_id`, `device_id`, `address_id`,
  `task_id`, and `session_id`: canonical V2 wire IDs for an existing admitted
  task; `role` and `approved_address`: exact approved management role and IP.
- `slots`: four to eight ordered pairs of distinct pre-provisioned Raw file
  and receipt file IDs, numbered by the existing task/session Raw contract.

The secure reader never discovers, creates, or exports an authorization.
The product first binds the receipt to the current launch, and only switches
to the independently pinned Static-only reader when the grant checks out.
This separates the Catalog's Windows read pins from the collector's Tasks
and History files. An explicit authenticated start rechecks the original
grant before constructing the native Quick Ping application, which validates
the actual admission, current Static target, guard, and Raw objects. The
existing one-shot dispatch transaction still prevents replay. No receipt or
collector can be installed through the Catalog API, stdin DTO, environment,
or UI. Missing or rejected grants leave the full read-only Catalog intact.

Receipt issuance, native slot provisioning, and acceptance on a real field
device are separate work and are not implied by either launch path. A Syslog
receipt remains a separate owner-approved set of operator settings and requires
its own first-party durable owner.

## Completed Quick Ping readback

The authenticated product GET `/api/v2/integer/quick-ping/history` accepts
`site_id`, `launch_id`, `task_id`, and `session_id` for the exact task already
approved by the Host. The request cannot provide a database path, another
target, or a new grant. The reader rechecks the grant, uses the existing
read-only pinned Tasks/History reader, and refuses incomplete tasks rather
than treating them as empty history. The response returns probe sequence,
receive time, outcome, and nullable RTT, not internal receipt hashes.
This does not start or retry a collector or reverify Raw.

When `prior_launch_id` is supplied, the current `launch_id` still binds the
authenticated product launch. That request can read only the exact prior run
selected by a separate `product-quick-ping-history-approval.json` in the
native protected operator control directory. Its distinct purpose, enrollment,
original launch, task/session and committed Facts digest are checked; it
does not grant collection. Removing the issued read approval revokes subsequent reads. Prior-run requests
can optionally supply `limit` (1–3) or `after_probe_sequence` (0–2, exclusive);
the response then includes `has_more` and the numeric `next_cursor` (or null).
Each page verifies all committed Facts for the exact run before slicing, so
paging never hides tampering in a row outside the requested page.

Completed Quick Ping tasks also appear in the shared persistent Tasks page. The
page joins the dedicated Quick Ping admission to the common task/session
identity and projects only a bounded committed Facts summary. It reports the
probe count and first/last receive times when all three probe Facts and their
completion evidence agree. Missing or inconsistent Facts are reported as
unavailable. The shared History index records task outcome and Facts count,
while Raw receipt and locator fields remain empty because one Quick Ping run
owns multiple probe receipts. The existing exact-run Quick Ping reader remains
responsible for its three probe results and completion witness.

Existing enrolled sites expose the shared Tasks/History capability only when
their closed schema can be verified as a supported prior contract. A local
operator selects the explicit “启用Quick Ping 统一历史（一次性数据库升级）”
Main action and chooses a separate backup parent. The child must close cleanly
before the external site backup and atomic schema upgrade are accepted. New
sites start with the current shared schema. This upgrade does not admit a task,
start Quick Ping, or copy the complete data root.
A local Windows operator can preview the exact completed scope with
`python -m netconsole.backend.v2_product_quick_ping_history_approve --preview-history`,
then run `--stage-history` and type `STAGE HISTORY`. This cold-verifies the
independent owner completion witness and all three committed Facts (including
their original receipt/run digest provenance), shows the original source and
address role/ID, and creates only a new 15-minute issuance intent and empty
output slot. It does not infer the original target from current Static or
reopen Raw. Then run `--confirm-history` and type `APPROVE HISTORY`.
The confirm command requires a separately staged
`product-quick-ping-history-issuance.json` and a distinct
`product-quick-ping-completion-witness.json` in the protected operator
directory, plus a pre-created, identified empty output slot. The issuance record carries
the original owner-produced completion digest and the exact source, task,
session, launch, and storage identity, plus the destination and a short
authorization window. The product Host can separately persist its verified
completion witness after drain into a slot independently authorized by
`product-quick-ping-completion-intent.json`; the witness by itself grants no
read access. The issuance command matches both records, shows the scope,
requires explicit local confirmation, verifies the completed Tasks/History,
then flushes and reads back only the read-only approval. It never
reconstructs a witness from mutable database rows, creates a collection grant
or overwrites a nonempty slot. Tests exercise product-level close/reopen
with persistent synthetic SQLite data, the actual witness writer and issuer,
and emulated native authority. This is not Windows restart acceptance.

## Explicit operator preparation (Windows source and installed product)

The first-party executable module `netconsole.backend.v2_product_quick_ping_prepare`
accepts `--preview-intent`, `--stage-intent`, `--inspect-intent`, `--verify-intent`, or `--confirm-prepare`
from an interactive Windows console. In the installed/unpacked product directory the same operator logic is
available without Python, from a native Windows console:

```powershell
.\resources\backend\NetConsoleBackend.exe --v2-quick-ping-prepare --preview-intent
.\resources\backend\NetConsoleBackend.exe --v2-quick-ping-prepare --stage-intent
.\resources\backend\NetConsoleBackend.exe --v2-quick-ping-prepare --inspect-intent
.\resources\backend\NetConsoleBackend.exe --v2-quick-ping-prepare --verify-intent
.\resources\backend\NetConsoleBackend.exe --v2-quick-ping-prepare --confirm-prepare
```

The frozen entry validates its exact product bundle and requires interactive input
and output. It rejects additional arguments, runtime/storage test selectors,
DATA/runtime/project root overrides and ambient production-write permission.
It does not start the product child or select a target automatically.
It obtains the current user's Roaming AppData from the Windows Known Folder API,
not an environment override. Inspection checks the protected
intent and pinned unused grant slot read-only; it does not open operational
data, issue an approval, or start collection. Verification additionally opens
the quiescent enrolled site under the existing native collector guard without
changing its contents. It checks the actual Static, Tasks, History and Raw
identities, validates History schema and the current non-retired Static device
address, role, source and generation, and verifies the bundled fping executable
and DLL under native checked handles. It does not admit a task, allocate Raw or
execute fping.
All commands show the exact
approved site, root, device, management-address ID/role/IP, admission, source,
generation, Raw slot count and expiry (Unix UTC). Preparation shows the freshly
validated held scope and requires the operator to type `PREPARE`. It preflights
the DATA inputs before the prompt; admission then performs its own existing
exact checks. Preparation does not run Quick Ping. Read-only CLI status `INTENT_INSPECTED_DATA_NOT_VERIFIED`
is not sufficient for preparation; `READY_FOR_EXPLICIT_PREPARE` means the
independently approved intent, native DATA and pinned bundled-tool checks passed
at that instant. A failed tool check reports `TOOLS_UNCONFIRMED`.
Preparation still rechecks the current intent and requires explicit confirmation.
An expired intent, invalid/mismatched scope, unconfirmed/occupied grant slot,
or unconfirmed/mismatched DATA blocks preparation. A missing intent is reported
as absent or unavailable only after the protected selection and receipt have
been validated; failures do not print paths, record contents or exception detail.

Close any open V2 product session first so its read-only leases do not block
the native preparation transaction. An independent owner must first stage or install
`product-quick-ping-preparation.json` and the pinned empty
`product-quick-ping-approval.json` file in the protected primary receipt
directory. The preparation record uses the fields above except task ID,
session ID, Raw task directory ID and slot pairs; it adds the independently
pinned Raw layer ID (`raw_layer_id`), empty grant file ID (`grant_file_id`),
4–8 `slot_count`, and integer UTC Unix seconds `issued_at_unix` and
`expires_at_unix` (maximum one hour). Its exact kind is
`netconsole-v2-product-quick-ping-preparation`.

The preparation command holds the protected intent and exact empty output
file, consumes one approved Tasks admission, then provisions the fixed Raw
pairs. It publishes a complete canonical grant only after both operations
succeed and the intent is still current. It never overwrites an occupied
grant or retries an uncertain publication. A failed step may leave Tasks or
Raw evidence for operator reconciliation. The separately authenticated V2
product start is still necessary to run the grant; only its matching typed
History grant can yield task/session IDs to the renderer.

If an admitted preparation fails before publication is attempted and the same
protected output handle still proves an empty grant, the operator preparation
marks that exact pending admission `PREPARATION_ABANDONED`. Partial Raw files
and allocated identities remain for reconciliation. If publication may have
been attempted, or the grant or abandonment cannot be verified, preserve
the pending evidence; never automatically reuse the grant or identifiers.

After the native site guard confirms the site has stopped, a verified
abandoned Quick Ping preparation permits the read-only SQLite health check.
The check requires its original Tasks and Static identities to agree and
rejects conflicting History evidence. It leaves all rows and Raw files in
place and grants no permission to dispatch, resume or write.

### Independent authorization dependency

Catalog enrollment and selection prove where the approved site is, not who
may ping which address. The local console offers `--preview-intent` and
`--stage-intent` for an operator to explicitly enter an unused admission ID,
existing source/generation, device and management-address IDs, role, literal
IP and 4–8 Raw slots. The fixed primary enrollment is selected only by the
protected OS-known profile. Preview opens existing closed DATA read-only and
checks the exact current source/device binding, address and unused admission,
formal History/Tasks schemas, independent root and Static/Tasks/History/Raw
identities, and an existing empty collector guard. Nothing is created during
preview. Staging repeats these checks, shows the exact scope, and requires the
operator to type `CONFIRM INTENT`. It keeps the selection, receipt and DATA
pins held, rechecks before writing, and only creates a new empty protected
CONTROL grant slot and a 15-minute preparation intent using exclusive native
CREATE_NEW, flush and readback. Both must be absent; partial/occupied evidence
is preserved, never reused. An empty slot is **not** an execution grant.
`--verify-intent` and the separately confirmed `--confirm-prepare` are still
required before the product may consume an execution grant.

A fresh/imported Catalog does not imply source/generation/device bindings:
Static base snapshot projections exclude those collection identities. Sites
without a separately owner-provisioned empty collector guard or the required
current source binding fail closed (`COLLECTOR_GUARD_ABSENT` or
`CURRENT_STATIC_TARGET_OR_SOURCE_BINDING_UNAVAILABLE`). An already consumed
admission also fails closed. This workflow never creates those DATA objects
or guesses source/device identities. They require a distinct operator DATA
provisioning workflow. Selecting a site or clicking Start does not substitute
for either approval, and renderer input must never synthesize it.

The Windows native CONTROL fixture in
`tests/test_v2_product_quick_ping_native_control.py` requires `NETCONSOLE_TEST_WINDOWS_CONTROL=1` and
`NETCONSOLE_TEST_WINDOWS_CONTROL_DIR` pointing to a new, task-owned absolute
`nc-v2-native-control-*` child of the workspace `temp` directory. Leave pytest
`--basetemp` in its normal TEST tree; the fixture creates and removes only
its separate CONTROL directory. It uses isolated
owner-only control files, the real native reader/writer, and synthetic DATA
callbacks. The named TEST-role rejection also runs without this opt-in path.
This is control-boundary validation only, not evidence of a real issuer,
collector, operational data root, or product acceptance.

## Prior-run Syslog History read authority

Only trusted local Host provisioning may stage the fixed
`catalog-control/product-syslog-history-approval.json` under the protected
primary Catalog selection. Its kind is
`netconsole-v2-product-syslog-history-approval`, schema 1. The record must be
authorized independently of collection and of the existence of Raw/Facts.
It names the original capture launch, run/session/Raw-stream/segment, exact
first sequence and count (1–64), settings revision, enrolled site root and
Static snapshot, independent guard/Raw/Static/History file identities, and
the volume/file identity of the fixed `catalog-control/syslog-evidence`
profile. It cannot supply a path. Scope IDs use the canonical integer wire
encoding; the base grant site ID follows the protected Catalog grant format.

`bind_product_syslog_history(selection, receipt, current_launch_id)` returns
a typed read-only reader or no authority. It does not read the active
collection grant. Removing or changing the read record refuses subsequent
queries on a bound listener. The authenticated product route requires the
current Catalog launch and exact original scope; each page verifies one
bounded closed Raw segment and its existing History Facts. It does not
publish Facts, scan the run or start a listener. This reader is not an
operator command for creating a production grant.

## Bounded native Heartbeat Host approval and slot evidence

The independent local operator must provide the fixed
`catalog-control/product-heartbeat-native-run-approval.json` (kind
`netconsole-v2-product-heartbeat-native-run-approval`, schema 1). It has no
path field and is valid only for the exact current primary Catalog launch,
root, READY marker and Static snapshot. The record contains canonical
integer run/source/generation/device/address IDs, role, literal target,
period/timeout/window (1–60000 ms), exact DATA guard/Static/History/Raw-layer
and run-directory native identities, and 1–32 ordered `[raw_file_id,
receipt_file_id]` pairs for already provisioned empty slots. The separate
fixed `catalog-control/heartbeat-evidence` directory is independently
identified by volume/file ID and must be a protected CONTROL profile, not
DATA. Allocation is not performed by this consumer.

`bind_product_heartbeat_factory` binds the fixed record or returns no
authority. Nothing starts on binding. Explicit start retains the protected
grant handle and evidence directory identity across native DATA admission
and acquisition. After preflight of all slots, a single immutable
`heartbeat-site-<site>-run-<run>-consumed.proof` is written with CREATE_NEW
before subprocess dispatch; it proves consumed intent, not process launch
or success. It prevents reusing that run even across launches under the
same retained CONTROL profile. Each accepted slot has a separate
`heartbeat-<launch>-<run>-<sequence>.proof`, binding exact grant digest,
Raw/receipt IDs and their digests. Native flush and verified readback under
CONTROL are required before History projection; partial or existing proofs
are never overwritten. A capture grant or retained slot proof is not an
independent historical read grant.

The bounded owner stops at its finite observation capacity or elapsed
window. This does not certify unseen subprocess output or a complete
continuous Heartbeat task. No renderer input issues approval, changes the
scope or grants a subsequent run. The managed product child forwards only the verified primary Host
factory with its exact live-Static enrollment, so the Catalog does not
pin the peer writer's History as a read-only snapshot. Conflicting
collector Static pins do not widen Heartbeat authority. The authenticated
`/api/v2/integer/heartbeat` routes accept only current `site_id` and
`launch_id`: GET `status`, `readback` and `facts`, POST `start` (202)
and `stop`. No POST payload is accepted; GET never constructs or starts
a native owner. Current-run readback exposes only synchronously verified
business facts, not Raw, proof digests or authority, and rechecks the
fixed grant after drain. Revocation does not suppress stop/cleanup.
Closing or switching the owned Catalog signals stop and never announces
a confirmed close when Heartbeat ownership is unconfirmed. The separate
independent operator provisioning mechanism and prior-history read
authorization remain prerequisites rather than self-issued grants.

### Managed child shutdown ownership

After private parent shutdown/EOF the managed Catalog child cancels admission
and stops the HTTP server. A bounded drain probe observes the same owned
Quick Ping, Heartbeat and Syslog owners under their lifecycle locks. While
any owner's native exit/drain remains unknown, the child keeps its actual
Catalog context, process budget and held native reservations; it retries
only cleanup, never dispatches another run. Pending is silent on stdout:
the parent can time out observationally and retry its wait without resending
shutdown or introducing an invalid protocol event. Only positively confirmed
clean drain and successful context cleanup permit the exact `closed` event
and exit code 0. When native Syslog positively releases ingress and file
ownership but fails durable finalization, it remains a failed shutdown
(exit 1 without `closed`), not an indefinitely retained idle process or a
successful seal. Unknown child ownership is not converted into an exit
witness. External force-termination or power loss are not solved by this
in-process retention mechanism.

### Independently staged native launch (Heartbeat and Syslog)

A protected primary Catalog operator may independently stage
`catalog-control/product-native-launch-intent.json` before opening the
product. The canonical v1 JSON has exactly the fields `kind` (value
`netconsole-v2-product-native-launch-intent`), `schema` (integer 1),
`site_id` (decimal string), `root_volume_id`, `root_file_id`,
`ready_marker_sha256`, `static_snapshot_sha256`, `launch_id` (fresh
nonzero lowercase 32-hex), `issued_at_unix` and `expires_at_unix`
(integer UTC seconds, at most 900 seconds apart). The same independent
operator must separately provision the precise collector grant naming this
launch and its approved DATA/native run identities. This module does not
issue or provision either grant.

Only the product child consumes the intent by creating
`product-native-launch-<launch_id>-consumed.proof` in that exact protected
CONTROL profile, with native CREATE_NEW, flush and exact readback before
selecting the effective launch. An occupied, incomplete, non-current,
wrong-site or invalid intent cannot select a launch. Missing or rejected
intent retains the ordinary parent-created random launch and disables
launch-bound Heartbeat/Syslog; independently staged Quick Ping and prior
History approvals retain their existing distinct semantics. Additive
sites cannot claim the primary launch. The private product listening event
contains both the original `requested_launch_id` correlation and verified
effective `launch_id`; the parent checks the correlation before using the
effective launch for authenticated readiness, scope and actions.
No renderer input selects the effective launch or proves authorization.
No listener or device acquisition is started by ticket consumption.
Restart requires a freshly independently approved intent; retain consumed
proofs even for failed startup. Expiry limits selection, not the later
lifetime of separate collector grants; their independent rechecks still
apply.

To create this **launch identity only** without hand-writing a file, the
enrolled Windows operator can use the native console command:

- Source: `python -m netconsole.backend.v2_product_native_launch_prepare --confirm-prepare`
- Installed backend, from an interactive console:
  `NetConsoleBackend.exe --v2-native-launch-prepare --confirm-prepare`

The tool resolves the current Windows Known Folder, checks the independently
protected Catalog selection and exact READY receipt, holds their original
native files throughout review, generates a fresh random 128-bit launch ID
and displays the site, ID and 900-second validity. Type `PREPARE` only if
that is the intended site and ID. The 900-second window begins at staging.
Only then does the tool CREATE_NEW, flush and verify the exact fixed ticket.
It will refuse any existing ticket, including expired, consumed or partial
tickets, and any occupied proof for the generated ID. It never removes,
overwrites or silently renews a ticket. An independent operator must archive
or resolve prior ticket evidence separately before another staging attempt;
retain consumption proofs. No data-root override, piped input, TEST mode,
renderer approval or additional command-line fields are accepted. This
command does not issue a Heartbeat/Syslog/Quick Ping grant or start the
product; the independent collector-specific approval is still required.

### First local collector source

A fresh primary V2 bootstrap now creates and verifies the empty native
`.netconsole-v2-collector.guard` before READY, and confirms that its
physical identity and the site directory survive the no-replace publish.
The empty file is a local exclusion object, not a collector grant; the
existing stopped-site-copy path excludes it.

For a separately enrolled original primary site, the native Windows
operator can register the *first* source and one explicitly chosen device
mapping from an interactive source checkout (or the installed console backend):

```powershell
python -m netconsole.backend.v2_product_collector_source_prepare --confirm-register --source-name "Local collector" --device-id 11 --local-device-id 4
NetConsoleBackend.exe --v2-collector-source-prepare --confirm-register --source-name "Local collector" --device-id 11 --local-device-id 4
```

Close NetConsole first. Replace the example IDs with the exact operator
chosen local source number and current V2 device ID; neither is inferred.
Review the native root, site, Static and existing guard identity (or its
absence), device name/type and actual management address roles/IDs, then
type `REGISTER` to commit. The tool only admits an unused site (empty
collector identity tables, no previously allocated source ID, empty peer
Dynamic/Tasks/History stores and empty Raw/Facts/Derived/Archive).
An existing site missing the guard may create it exactly once with exclusive
native creation and explicit confirmation under the same verified scope.
An existing empty guard is exclusively pinned, never replaced. Static
source, generation 1 and the exact device mapping are committed together
with SQLite FULL and cold readback; no grant or device operation occurs.
No existing source set, history, nonempty guard or unknown site is repaired
or overwritten. The result reports the allocated integer source/generation
and native guard/Static/site identities for later independent approval.
This is a minimum first-binding path, not general multi-device source
administration or multi-computer merge.

### Syslog-only product live Static scope

A consumed native launch ticket plus the independently protected Syslog
revision and complete native run grant permits the first-party Host to bind
a typed Syslog factory without opening DATA or starting a listener. The
grant independently identifies the exact primary site, root, Static,
History, Raw layer, collector guard, run/session/stream and separate
evidence profile. Missing or malformed native grant leaves Syslog
unavailable, even if a revision-only record exists. The Catalog opens only
the exact read-only Static scope, avoiding a read-share pin that would block
the native writer's independent History/Raw work. Quick Ping, Heartbeat and
Syslog may coexist only on precisely matching Static scope; existing Quick
Ping/Heartbeat priority is retained and conflicting Syslog authority is
declined. Status can construct a dormant owner, but only the explicit
authenticated start/reopen action starts listeners. Revalidation checks the
same protected native grant and saved settings before starting.

Current native product stop emits independently retained closed Raw
evidence. The existing bounded Host-only segment projection and the
separately approved prior History reader can project/read exact Facts;
product capture stop does not yet automatically schedule that projection.
A GET remains read-only and cannot be repurposed to publish Facts.

### Heartbeat local operator bounded-run preparation

Close the product and independently stage the primary site's unconsumed
native launch ticket. The site must already have the collector guard, current
source generation and explicit device binding; the confirmed operator
does not infer a device from its integer number or discover the network.
The local console command is
`python -m netconsole.backend.v2_product_heartbeat_prepare --prepare-evidence|--preview-run|--confirm-run`
(use exactly one mode). The installed backend's corresponding command is
`NetConsoleBackend.exe --v2-heartbeat-prepare <mode>` when its fixed
entrypoint dispatch is included.

- `--prepare-evidence`: after typing `CREATE EVIDENCE`, create only the
  fixed new owner-protected `heartbeat-evidence` CONTROL child. Refuse
  existing/partial directories and never change their ACL.
- `--preview-run`: explicitly enter unused run ID, current source and
  generation, device and management-address IDs, PRIMARY/BACKUP role,
  exact literal IP, 1–32 Raw slots, period, timeout and observation window
  (at most 60 seconds). Verify protected enrollment, unconsumed launch,
  target and data identity, unused History/Raw/CONTROL scope and bundled
  tool bytes. No grant or DATA file is written.
- `--confirm-run`: recheck the same exact scope, display it and require
  typed `APPROVE HEARTBEAT`. Hold the exclusive existing collector guard
  throughout. Exclusively create the run directory and each empty Raw/
  receipt pair, native flush/readback and keep identities pinned through
  exact CONTROL grant publication. No listener or fping process is started.
  Any failure preserves allocated or partial evidence; never overwrite,
  adopt or rerun the same occupied identity.

This authorizes one finite observation window only. It does not authorize
continuous unattended capture, another run, prior History access or automatic
collection at startup. Actual execution independently verifies and consumes
the exact prepared ticket and run, then requires the existing explicit
authenticated product Start action.

### Heartbeat prior-run read approval preparation

After the original run has drained and its retained native proofs are
available, an independent operator may stage a new unconsumed native
launch ticket for a distinct read audience. The original collector grant
is not required and is **not** converted into read authority. From the
local console, use

```powershell
python -m netconsole.backend.v2_product_heartbeat_history_prepare --preview-history
python -m netconsole.backend.v2_product_heartbeat_history_prepare --confirm-history
```

The corresponding frozen backend command is
`NetConsoleBackend.exe --v2-heartbeat-history-prepare <mode>` when its
fixed entrypoint is included. Enter the original capture launch, integer
run ID and explicitly selected ascending comma-separated retained slot
numbers (1–32). The operator sees the exact new audience launch and
original run/source/generation/device/address role and IP, plus the
number of simultaneously verified Fact and Raw-only slots. These original
identities come from the retained hash-verified timed Raw receipt, never a
guess from current Static (a device/address may since have changed or been
retired). The immutable consumed proof and each selected retained seal
must match, and current native site/guard/Static/History/Raw identities
remain pinned while the existing cold projector verifies the entire
selected scope against History. Expected Facts missing from History do
not become Raw-only. No History or Raw file is created, rewritten or
repaired by this command.

At `--confirm-history`, type `APPROVE HISTORY` after review. Only a new
fixed separately protected read grant is written via CREATE_NEW, native
flush and exact readback. A consumed/expired audience ticket, occupied
grant, missing/tampered proof, Raw or History mismatch, or unconfirmed
verification is a refusal; preserve existing evidence. It authorizes
only those exact retained slots for that distinct audience launch, not
any current capture, new device, publication or collection.
