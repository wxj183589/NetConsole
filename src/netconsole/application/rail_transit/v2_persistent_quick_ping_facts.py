"""Controlled Quick Ping admission, completed-probe projection and readback."""

from contextlib import ExitStack, closing, contextmanager
from dataclasses import asdict, dataclass
from hashlib import sha256
from ipaddress import ip_address
import json
from math import isfinite
from sqlite3 import DatabaseError, OperationalError, SQLITE_BUSY
from time import sleep
from types import SimpleNamespace
import re

from netconsole.application.rail_transit.v2_integer_persistent_collector_lease import (
    ApprovedV2CollectorReservation, TrustedQuickPingApproval, TrustedQuickPingDispatchApproval,
    _reserve_persistent_v2_collector,
)
from netconsole.application.rail_transit.v2_persistent_quick_ping_raw import (
    PersistentQuickPingRawReceipt, TrustedQuickPingRawSlot, _cold_verified_slot, canonical_quick_ping_receipt,
    FPING_OUTPUT_LIMIT, _MAX_RECEIPT,
)
from netconsole.application.rail_transit.v2_persistent_quick_ping_runner import (
    BoundedQuickPingRawRun, QuickPingStopped, QuickPingTimedOut,
    _owned_cancel_evidence, _owned_terminal_evidence, _owner_confirmed_exit_status,
)
from netconsole.repositories.v2_integer_foundation import _verify_formal_quick_ping_schema
from netconsole.repositories.v2_persistent_catalog import _no_live_journals, _rollback_header
from netconsole.repositories.v2_persistent_quick_ping_admission import (
    AdmittedQuickPing, QuickPingAdmission, _abandon_preparation_under_held_pins, _admit_many_under_held_pins,
    _require_claimed_raw_scope, _require_completed_facts_scope, read_exact_quick_ping_task_state,
)
from netconsole.repositories.v2_persistent_quick_ping_facts import (
    PublishedQuickPingFact, _facts_content_sha256, _mark_exact_quick_ping_complete, _mark_quick_ping_complete,
    _publish_verified_facts, _quick_ping_recovery_candidates, _read_published_facts,
    _read_quick_ping_completion_evidence, read_quick_ping_completion_evidence,
)
from netconsole.repositories.v2_persistent_collection_tasks import CollectionAdmission, finish_collection_task
from netconsole.storage.v2_persistent_bootstrap import pin_persistent_windows_root
from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object


@dataclass(frozen=True, slots=True)
class TrustedQuickPingPreparationApproval:
    """Held only by the authenticated host for an explicit admission action.

    Preparing does not grant execution, enroll a new site or mint authority.
    """

    scope: TrustedQuickPingApproval
    static_file_id: str
    history_file_id: str
    approved_address: str

    def __post_init__(self) -> None:
        if (
            type(self.scope) is not TrustedQuickPingApproval
            or any(type(value) is not str or re.fullmatch("[0-9a-f]{32}", value) is None
                   for value in (self.static_file_id, self.history_file_id))
            or len({self.static_file_id, self.history_file_id, self.scope.tasks_file_id,
                    self.scope.reservation.guard_file_id}) != 4
            or type(self.approved_address) is not str
        ):
            raise ValueError("Quick Ping preparation requires independently approved storage and address")
        address = ip_address(self.approved_address)
        if str(address) != self.approved_address or address.is_unspecified or address.is_multicast:
            raise ValueError("Quick Ping preparation requires a usable canonical approved address")


@dataclass(frozen=True, slots=True)
class TrustedQuickPingFactsApproval:
    """Independent host approval of the exact session, launch and History file."""

    start: TrustedQuickPingDispatchApproval
    launch_id: str
    history_file_id: str
    slots: tuple[TrustedQuickPingRawSlot, ...]

    def __post_init__(self) -> None:
        values = (self.launch_id, self.history_file_id)
        if (
            type(self.start) is not TrustedQuickPingDispatchApproval
            or any(type(value) is not str or re.fullmatch("[0-9a-f]{32}", value) is None for value in values)
            or type(self.slots) is not tuple or not 4 <= len(self.slots) <= 8
            or any(type(slot) is not TrustedQuickPingRawSlot or slot.start != self.start for slot in self.slots)
            or tuple(slot.sequence for slot in self.slots) != tuple(range(1, len(self.slots) + 1))
            or len({slot.directory_id for slot in self.slots}) != 1
            or len({file for slot in self.slots for file in (slot.raw_file_id, slot.receipt_file_id)}) != 2 * len(self.slots)
        ):
            raise ValueError("Quick Ping Facts requires explicitly approved detached History and Raw slots")
        address = ip_address(self.start.approved_address)
        if address.is_unspecified or address.is_multicast:
            raise ValueError("Quick Ping Facts requires a usable approved IP target")


@dataclass(frozen=True, slots=True)
class TrustedQuickPingCompletedReadApproval:
    """Independent Host selection of one historical run; no execution or Raw grant."""

    reservation: ApprovedV2CollectorReservation
    static_file_id: str
    tasks_file_id: str
    history_file_id: str
    request: QuickPingAdmission
    admitted: AdmittedQuickPing
    prior_launch_id: str
    expected_facts_sha256: str

    def __post_init__(self) -> None:
        file_ids = (self.static_file_id, self.tasks_file_id, self.history_file_id)
        if (
            type(self.reservation) is not ApprovedV2CollectorReservation
            or type(self.request) is not QuickPingAdmission
            or type(self.admitted) is not AdmittedQuickPing
            or self.reservation.enrollment.site_id != self.request.site_id
            or (self.admitted.site_id, self.admitted.admission_id) != (self.request.site_id, self.request.admission_id)
            or any(type(value) is not str or re.fullmatch("[0-9a-f]{32}", value) is None
                   for value in (*file_ids, self.prior_launch_id))
            or len({*file_ids, self.reservation.guard_file_id}) != 4
            or type(self.expected_facts_sha256) is not str
            or re.fullmatch("[0-9a-f]{64}", self.expected_facts_sha256) is None
        ):
            raise ValueError("Quick Ping completed read requires exact independently approved prior-run evidence")


@dataclass(frozen=True, slots=True)
class PublishedQuickPingCompletion:
    """Owner-produced completion result, not itself a history access grant."""

    admitted: AdmittedQuickPing
    launch_id: str
    facts_sha256: str
    probes: int


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Quick Ping parsed output contains duplicate fields")
        result[key] = value
    return result


def _facts_rows(approval, run, records, exit_status: int) -> tuple[tuple, ...]:
    claim = run.claim
    a, target = claim.admitted, claim.approved_target
    # Raw arrival order, including the summary, participates in the digest.
    run_digest = sha256("".join(item.receipt_sha256 for item in run.receipts).encode("ascii")).hexdigest()
    frames = {}
    replies = 0
    summary = False
    diagnostics = False
    for (payload, stamp, _timeout), receipt in zip(records, run.receipts, strict=True):
        if not payload.lstrip().startswith(b"{"):
            diagnostics |= bool(payload.strip())
            continue
        data = json.loads(payload, object_pairs_hook=_unique)
        if type(data) is not dict or len(data) != 1:
            raise ValueError("invalid Quick Ping JSON output")
        kind, sample = next(iter(data.items()))
        if summary or type(sample) is not dict or sample.get("host") != claim.address:
            raise ValueError("invalid Quick Ping record or target")
        if kind in {"resp", "timeout"}:
            seq = sample.get("seq")
            if type(seq) is not int or not 0 <= seq < 3 or seq in frames:
                raise ValueError("invalid or duplicate Quick Ping probe sequence")
            rtt = sample.get("rtt")
            if kind == "resp":
                if type(rtt) not in {float, int} or not 0 <= rtt <= 60_000 or not isfinite(rtt):
                    raise ValueError("invalid Quick Ping response RTT")
                replies += 1
            elif "rtt" in sample:
                raise ValueError("Quick Ping timeout cannot provide RTT")
            frames[seq] = (
                a.session_id, seq, a.site_id, a.task_id, target.source_id, target.generation_id,
                target.device_id, target.address_id, target.role, stamp,
                "REPLY" if kind == "resp" else "NO_REPLY", float(rtt) if kind == "resp" else None,
                receipt.receipt_sha256, run_digest, approval.launch_id,
            )
        elif kind == "summary":
            expected = (("xmt", 3), ("rcv", replies), ("loss", 100 * (3 - replies) // 3))
            if len(frames) != 3 or any(type(sample.get(key)) is not int or sample[key] != value
                                       for key, value in expected):
                raise ValueError("Quick Ping summary does not match the three probe outcomes")
            summary = True
        else:
            raise ValueError("unrecognized Quick Ping JSON output")
    # For this single-target command, fping 5.5 exits 1 only when the host
    # has no replies. The exit code alone is never used as loss evidence;
    # a run with diagnostics is also ambiguous when recording any loss.
    if not summary or exit_status != int(replies == 0) or (replies != 3 and diagnostics):
        raise ValueError("Quick Ping Facts requires complete matching probe, summary and exit evidence")
    return tuple(frames[seq] for seq in range(3))


def publish_completed_quick_ping_facts(
    approval: TrustedQuickPingFactsApproval, run: BoundedQuickPingRawRun, *, current_launch_id: str,
) -> int:
    """Publish one proven run and return the verified probe count."""
    return publish_verified_quick_ping_completion(approval, run, current_launch_id=current_launch_id).probes


def _is_sqlite_busy(error: OperationalError) -> bool:
    code = getattr(error, "sqlite_errorcode", None)
    return type(code) is int and (code & 0xff) == SQLITE_BUSY


def publish_verified_quick_ping_completion(
    approval: TrustedQuickPingFactsApproval, run: BoundedQuickPingRawRun, *, current_launch_id: str,
) -> PublishedQuickPingCompletion:
    """Return evidence computed from the verified Raw projection after both durable commits."""
    exit_status = _owner_confirmed_exit_status(run)
    if (
        type(approval) is not TrustedQuickPingFactsApproval or exit_status not in {0, 1}
        or current_launch_id != approval.launch_id
        or run.claim.admitted != approval.start.approved_admission
        or run.claim.approved_target != approval.start.scope.approved_request
        or run.claim.address != approval.start.approved_address
        or type(run.receipts) is not tuple or not 4 <= len(run.receipts) <= len(approval.slots)
        or any(type(item) is not PersistentQuickPingRawReceipt for item in run.receipts)
        or tuple(item.sequence for item in run.receipts) != tuple(range(1, len(run.receipts) + 1))
    ):
        raise ValueError("Quick Ping complete run proof differs from current trusted launch")
    scope = approval.start.scope
    with _held_quick_ping_history(scope.reservation, scope.tasks_file_id, approval.history_file_id, writer=True) as (site, root, held, history):
        _require_claimed_raw_scope(site, run.claim)
        records = []
        for index, slot in enumerate(approval.slots):
            expected = run.receipts[index] if index < len(run.receipts) else None
            record = _cold_verified_slot(root, slot, site.directory, held, run.claim, expected)
            if record is not None:
                records.append(record)
        rows = _facts_rows(approval, run, records, exit_status)
        proof = json.dumps({
            "kind": "netconsole-v2-quick-ping-native-completion", "schema": 1,
            "admitted": asdict(run.claim.admitted), "target": asdict(run.claim.approved_target),
            "address": run.claim.address, "launch_id": approval.launch_id, "exit_status": exit_status,
            "directory_id": approval.slots[0].directory_id,
            "slots": [[slot.sequence, slot.raw_file_id, slot.receipt_file_id] for slot in approval.slots],
            "receipts": [asdict(item) for item in run.receipts],
        }, sort_keys=True, separators=(",", ":")).encode("ascii")
        admitted, target = run.claim.admitted, run.claim.approved_target
        try:
            _publish_verified_facts(site, history, admitted.session_id, rows, proof=proof)
        except OperationalError as exc:
            if not _is_sqlite_busy(exc):
                raise
            # The repository rolls back any open transaction. Keep the same
            # pinned Raw and owner proof for one bounded retry.
            sleep(0.05)
            with site.transaction_guard():
                _require_claimed_raw_scope(site, run.claim)
                _publish_verified_facts(site, history, admitted.session_id, rows, proof=proof)
        try:
            _mark_quick_ping_complete(site, run.claim)
        except OperationalError as exc:
            if not _is_sqlite_busy(exc):
                raise
            # The failed Tasks transaction has rolled back. Give a reader one
            # short opportunity to release its lock while we still hold Raw.
            sleep(0.05)
            with site.transaction_guard():
                _require_claimed_raw_scope(site, run.claim)
                saved_target, _, saved_rows, saved_proof = _read_quick_ping_completion_evidence(
                    site, task_id=admitted.task_id, session_id=admitted.session_id,
                    launch_id=approval.launch_id, expected_state="DISPATCH_CLAIMED",
                )
                if (saved_target, saved_rows, saved_proof) != (target, rows, proof):
                    raise ValueError("Quick Ping committed History changed before terminal retry")
                _mark_quick_ping_complete(site, run.claim)
        facts_digest = _facts_content_sha256(rows)
        _require_completed_facts_scope(site, target, admitted)
        _read_published_facts(site, admitted, target, approval.launch_id, expected_facts_sha256=facts_digest)
        return PublishedQuickPingCompletion(admitted, approval.launch_id, facts_digest, len(rows))


def read_enrolled_quick_ping_completion(site, root, held, *, task_id, session_id, capture_launch_id, include_raw=False, include_origin=False):
    """Cold-reconcile an original completed run, not a new execution grant."""
    if not site.active() or not {"static", "tasks", "history"}.issubset(site.domains):
        raise PermissionError("enrolled Quick Ping replay requires native site and domain pins")
    target, probes, rows, payload = read_quick_ping_completion_evidence(
        site, task_id=task_id, session_id=session_id, launch_id=capture_launch_id,
    )
    proof = json.loads(payload, object_pairs_hook=_unique)
    if type(proof) is dict and proof.get("kind") == "netconsole-v2-quick-ping-machine-return":
        from netconsole.application.rail_transit.v2_machine_transfer import verify_imported_quick_ping_completion
        imported=verify_imported_quick_ping_completion(site,root,held,target=target,probes=probes,rows=rows,proof_body=payload,task_id=task_id,session_id=session_id)
        result=imported if include_raw else imported[:3]
        return (result,"MACHINE_RETURN") if include_origin else result
    admitted = AdmittedQuickPing(site.site_id, target.admission_id, task_id, session_id)
    address, raw_pairs = _verify_native_quick_ping_completion(
        site, root, held, admitted, target, rows, payload, proof, capture_launch_id, include_raw=include_raw,
    )
    result=(target, probes, address, rows, payload, raw_pairs) if include_raw else (target, probes, address)
    return (result,"NATIVE_CAPTURE") if include_origin else result


def _verify_native_quick_ping_completion(
    site, root, held, admitted, target, rows, payload, proof, capture_launch_id, *, include_raw=False,
):
    keys = {"kind","schema","admitted","target","address","launch_id","exit_status","directory_id","slots","receipts"}
    if (type(proof) is not dict or set(proof) != keys
            or json.dumps(proof, sort_keys=True, separators=(",", ":")).encode("ascii") != payload
            or proof["kind"] != "netconsole-v2-quick-ping-native-completion" or type(proof["schema"]) is not int
            or proof["schema"] != 1 or proof["admitted"] != asdict(admitted) or proof["target"] != asdict(target)
            or proof["launch_id"] != capture_launch_id or type(proof["exit_status"]) is not int
            or proof["exit_status"] not in {0,1}):
        raise PermissionError("Quick Ping persisted completion proof scope differs")
    address = ip_address(proof["address"])
    if str(address) != proof["address"] or address.is_unspecified or address.is_multicast:
        raise ValueError("Quick Ping completion proof address invalid")
    slots, receipts = proof["slots"], proof["receipts"]
    if type(slots) is not list or type(receipts) is not list or not 4 <= len(receipts) <= len(slots) <= 8:
        raise ValueError("bounded Quick Ping completion proof required")
    ids = [proof["directory_id"], root.file_id]
    for i, slot in enumerate(slots, 1):
        if type(slot) is not list or len(slot) != 3 or type(slot[0]) is not int or slot[0] != i:
            raise ValueError("invalid Quick Ping completion slot sequence")
        ids.extend(slot[1:])
    if any(type(identity) is not str or not re.fullmatch("[a-f0-9]{32}", identity) for identity in ids) or len(set(ids)) != len(ids):
        raise ValueError("Quick Ping completion native identities alias")
    # Runtime already pins the Raw layer; pin the exact captured directory and
    # each original pair, including the unused tail. Never infer probe data.
    capture = site.directory / "raw" / "quick_ping"
    folder = capture / f"task-{admitted.task_id}-session-{admitted.session_id}"
    _pin_raw_object(root, capture, held, directory=True)
    if _pin_raw_object(root, folder, held, directory=True)[1] != proof["directory_id"]:
        raise PermissionError("Quick Ping completion directory identity changed")
    records = []
    verified_receipts = []
    raw_pairs = []
    for sequence, raw_id, receipt_id in slots:
        raw, actual_raw = _pin_raw_object(root, folder / f"{sequence}.raw", held)
        receipt, actual_receipt = _pin_raw_object(root, folder / f"{sequence}.receipt", held)
        if (actual_raw, actual_receipt) != (raw_id, receipt_id):
            raise PermissionError("Quick Ping completion Raw pair identity changed")
        size = root.api.snapshot_length(raw, FPING_OUTPUT_LIMIT)
        receipt_size = root.api.snapshot_length(receipt, _MAX_RECEIPT)
        if sequence > len(receipts):
            if size or receipt_size:
                raise ValueError("Quick Ping unconfirmed Raw tail")
            continue
        raw_body = root.api.read_snapshot(raw, size)
        receipt_body = root.api.read_snapshot(receipt, receipt_size)
        meta = json.loads(receipt_body, object_pairs_hook=_unique)
        if type(meta) is not dict:
            raise ValueError("invalid original Quick Ping receipt")
        stamp, timeout = meta.get("received_at"), meta.get("timeout_ms")
        canonical, seal = canonical_quick_ping_receipt(sequence, admitted, target, str(address), raw_body, stamp, timeout)
        if canonical != receipt_body or asdict(seal) != receipts[sequence-1]:
            raise ValueError("Quick Ping receipt differs from persisted native completion proof")
        records.append((raw_body, stamp, timeout))
        verified_receipts.append(seal)
        if include_raw:
            raw_pairs.append((sequence, stamp, raw_body, receipt_body))
    # Reuse the exact existing projector without creating a trusted dispatch or
    # in-process owner proof. Exit status comes only from the durable native
    # owner evidence committed with the original Facts.
    projection = SimpleNamespace(
        claim=SimpleNamespace(admitted=admitted, approved_target=target, address=str(address)),
        receipts=tuple(verified_receipts),
    )
    if _facts_rows(SimpleNamespace(launch_id=capture_launch_id), projection, records, proof["exit_status"]) != rows or not site.active():
        raise ValueError("Quick Ping original Raw projection differs from committed Facts")
    return str(address), tuple(raw_pairs)


def recover_local_quick_ping_completions(site, root, *, source_id, generation_id, current_launch_id):
    """Repair exact prior native completions under the selected site's exclusive guard."""
    if site.runtime_shared or not site.active() or not {"static", "tasks", "history"}.issubset(site.domains):
        raise PermissionError("Quick Ping recovery requires exclusive native site scope")
    recovered = unconfirmed = 0
    cursor = None
    while True:
        candidates, cursor = _quick_ping_recovery_candidates(
            site, source_id=source_id, generation_id=generation_id, current_launch_id=current_launch_id,
            before_session_id=cursor, limit=32,
        )
        for task_id, session_id, launch_id in candidates:
            try:
                with ExitStack() as raw_pins:
                    target, _, rows, payload = _read_quick_ping_completion_evidence(
                        site, task_id=task_id, session_id=session_id, launch_id=launch_id, expected_state="DISPATCH_CLAIMED",
                    )
                    if (target.source_id, target.generation_id) != (source_id, generation_id):
                        raise PermissionError("Quick Ping recovery source scope differs")
                    admitted = AdmittedQuickPing(site.site_id, target.admission_id, task_id, session_id)
                    proof = json.loads(payload, object_pairs_hook=_unique)
                    _verify_native_quick_ping_completion(site, root, raw_pins, admitted, target, rows, payload, proof, launch_id)
                    try:
                        _mark_exact_quick_ping_complete(site, admitted, target)
                    except OperationalError as exc:
                        if not _is_sqlite_busy(exc):
                            raise
                        # The Tasks transaction rolled back. Keep the original Raw pinned while the reader drains.
                        sleep(0.05)
                        saved_target, _, saved_rows, saved_payload = _read_quick_ping_completion_evidence(
                            site, task_id=task_id, session_id=session_id, launch_id=launch_id,
                            expected_state="DISPATCH_CLAIMED",
                        )
                        if (saved_target, saved_rows, saved_payload) != (target, rows, payload):
                            raise ValueError("Quick Ping committed History changed before recovery retry")
                        _mark_exact_quick_ping_complete(site, admitted, target)
            except (OSError, ValueError, RuntimeError, TypeError, DatabaseError):
                unconfirmed += 1
            else:
                recovered += 1
        if cursor is None:
            return recovered, unconfirmed


@contextmanager
def _held_quick_ping_history(
    reservation: ApprovedV2CollectorReservation, tasks_file_id: str, history_file_id: str, *, writer: bool,
    static_file_id: str | None = None,
):
    enrollment = reservation.enrollment
    with (
        _reserve_persistent_v2_collector(
            reservation, approved_tasks_file_id=tasks_file_id, approved_static_file_id=static_file_id,
        ) as site,
        pin_persistent_windows_root(enrollment.root) as root,
        ExitStack() as held,
    ):
        if (root.volume_id, root.file_id) != (enrollment.approved_root_volume_id, enrollment.approved_root_file_id):
            raise ValueError("Quick Ping History root differs from operator receipt")
        history = site.directory / "history.sqlite3"
        handle, identity = root.api.open_checked(
            history, held, directory=False, read_control=True, pinned_index=writer or site.runtime_shared, snapshot_reader=not (writer or site.runtime_shared),
        )
        root.acl.check(handle, protected=False)
        if (
            f"{int(identity.volume):016x}" != root.volume_id
            or bytes(identity.file_id).hex() != history_file_id
            or history_file_id in {tasks_file_id, reservation.guard_file_id}
        ):
            raise ValueError("Quick Ping History differs from independently approved identity")
        with site.transaction_guard():
            _no_live_journals(history)
            length = root.api.snapshot_length(handle, 1 << 50)
            _rollback_header(next(root.api.snapshot_chunks(handle, length), b""))
        yield site, root, held, history


def _require_history_schema(site) -> None:
    with site.transaction_guard(), closing(site._open("history")) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        _verify_formal_quick_ping_schema(db, "history")


def prepare_persistent_quick_ping(approval: TrustedQuickPingPreparationApproval) -> AdmittedQuickPing:
    """Consume one approved admission ID, never claim, create Raw, or launch."""
    return prepare_persistent_quick_ping_batch((approval,))[0]


def prepare_persistent_quick_ping_batch(
    approvals: tuple[TrustedQuickPingPreparationApproval, ...],
) -> tuple[AdmittedQuickPing, ...]:
    """Atomically consume independently approved Quick Ping admissions without launching probes."""
    if type(approvals) is not tuple or not approvals or any(
        type(approval) is not TrustedQuickPingPreparationApproval for approval in approvals
    ):
        raise ValueError("explicit trusted Quick Ping preparation approvals are required")
    first = approvals[0]
    authority = (first.scope.reservation, first.scope.tasks_file_id, first.static_file_id, first.history_file_id)
    if any(
        (approval.scope.reservation, approval.scope.tasks_file_id,
         approval.static_file_id, approval.history_file_id) != authority
        for approval in approvals[1:]
    ):
        raise ValueError("Quick Ping batch approvals must share the same pinned site files")
    requests = tuple(approval.scope.approved_request for approval in approvals)
    if len({request.admission_id for request in requests}) != len(requests):
        raise ValueError("Quick Ping batch approval IDs must be unique")
    with _held_quick_ping_history(
        first.scope.reservation, first.scope.tasks_file_id, first.history_file_id, writer=False,
        static_file_id=first.static_file_id,
    ) as (site, _, _held, _history):
        _require_history_schema(site)
        return _admit_many_under_held_pins(
            site, tuple((request, approval.approved_address) for request, approval in zip(requests, approvals)),
        )


def abandon_persistent_quick_ping_preparation(
    approval: TrustedQuickPingPreparationApproval, admitted: AdmittedQuickPing,
) -> bool:
    """Host only: abandon an exact pre-grant preparation without reusing IDs.

    Call only when the host knows no execution grant was published. An unknown
    publication outcome must remain untouched for independent reconciliation.
    Partial Raw and all prior History are preserved, never inspected here.
    """
    if type(approval) is not TrustedQuickPingPreparationApproval or type(admitted) is not AdmittedQuickPing:
        raise ValueError("explicit trusted Quick Ping preparation and admitted receipt required")
    scope = approval.scope
    # Abandonment depends on the original independently approved Tasks file,
    # guard and Static identity. Do not make the failure record depend on the
    # continued availability of History or the mutable device/address binding.
    with _reserve_persistent_v2_collector(
        scope.reservation, approved_tasks_file_id=scope.tasks_file_id, approved_static_file_id=approval.static_file_id,
    ) as site:
        return _abandon_preparation_under_held_pins(site, scope.approved_request, admitted)


def require_ready_quick_ping_facts(approval: TrustedQuickPingFactsApproval) -> None:
    """Check the approved published schema before starting a Desktop collector."""
    if type(approval) is not TrustedQuickPingFactsApproval:
        raise ValueError("independent Quick Ping History approval is required")
    scope = approval.start.scope
    with _held_quick_ping_history(scope.reservation, scope.tasks_file_id, approval.history_file_id, writer=False) as (site, _, _held, _history):
        _require_history_schema(site)


def read_persisted_quick_ping_task_state(approval: TrustedQuickPingFactsApproval) -> str:
    """Observe Tasks without touching History, Raw slots or launching a process."""
    if type(approval) is not TrustedQuickPingFactsApproval:
        raise PermissionError("independent current Quick Ping approval is required")
    start = approval.start
    with _reserve_persistent_v2_collector(
        start.scope.reservation, approved_tasks_file_id=start.scope.tasks_file_id,
    ) as site:
        return read_exact_quick_ping_task_state(site, start.scope.approved_request, start.approved_admission)


def finish_stopped_quick_ping(
    approval: TrustedQuickPingFactsApproval, stopped: QuickPingStopped, *, retry: bool = False,
) -> None:
    """Commit exact owner-confirmed cancellation while retaining verified Raw."""
    if type(approval) is not TrustedQuickPingFactsApproval or type(stopped) is not QuickPingStopped:
        raise PermissionError("trusted Quick Ping stop evidence is required")
    evidence = _owned_cancel_evidence(stopped)
    if evidence is None:
        return
    _finish_incomplete_quick_ping(approval, evidence, outcome="CANCELLED", retry=retry)


def finish_timed_out_quick_ping(
    approval: TrustedQuickPingFactsApproval, timed_out: QuickPingTimedOut,
) -> None:
    """Persist failure only after rechecking the owner-confirmed Raw prefix."""
    if type(approval) is not TrustedQuickPingFactsApproval or type(timed_out) is not QuickPingTimedOut:
        raise PermissionError("trusted Quick Ping timeout evidence is required")
    evidence = _owned_terminal_evidence(timed_out)
    if evidence is None or not evidence.receipts:
        raise PermissionError("verified Quick Ping timeout requires retained Raw")
    _finish_incomplete_quick_ping(approval, evidence, outcome="FAILED", retry=True,
                                error_code="QUICK_PING_NATIVE_DEADLINE")


def _finish_incomplete_quick_ping(approval, evidence, *, outcome, retry, error_code=None):
    claim, receipts = evidence.claim, evidence.receipts
    start = approval.start
    admitted = start.approved_admission
    request = start.scope.approved_request
    if (claim.admitted != admitted or claim.approved_target != request
            or claim.address != start.approved_address):
        raise PermissionError("Quick Ping terminal claim differs from its exact approval")
    if (len(receipts) > len(approval.slots)
            or any(type(item) is not PersistentQuickPingRawReceipt for item in receipts)
            or tuple(item.sequence for item in receipts) != tuple(range(1, len(receipts) + 1))):
        raise PermissionError("Quick Ping terminal receipt sequence differs from reserved Raw slots")
    with _held_quick_ping_history(
        start.scope.reservation, start.scope.tasks_file_id, approval.history_file_id, writer=True,
    ) as (site, root, held, _history):
        # A retry may follow a commit whose result was lost. Cold verification
        # and the terminal transaction must still match the original result.
        already_finished = retry and read_exact_quick_ping_task_state(site, request, admitted) == outcome
        if not already_finished:
            _require_claimed_raw_scope(site, claim)
        by_sequence = {item.sequence: item for item in receipts}
        for slot in approval.slots:
            _cold_verified_slot(root, slot, site.directory, held, claim, by_sequence.get(slot.sequence))
        admission = CollectionAdmission(
            admitted.site_id, admitted.task_id, admitted.session_id, "QUICK_PING",
            request.source_id, request.generation_id, request.device_id, request.address_id, request.role,
        )
        finish_collection_task(site, admission, outcome=outcome, error_code=error_code)


def read_published_quick_ping_facts(approval: TrustedQuickPingFactsApproval) -> tuple[PublishedQuickPingFact, ...]:
    """Cold read of one prior approved launch; no spawn, writes, or new Raw verification."""
    if type(approval) is not TrustedQuickPingFactsApproval:
        raise ValueError("independent Quick Ping History approval is required")
    admitted, request = approval.start.approved_admission, approval.start.scope.approved_request
    scope = approval.start.scope
    with _held_quick_ping_history(scope.reservation, scope.tasks_file_id, approval.history_file_id, writer=False) as (site, _, _held, _history):
        _require_completed_facts_scope(site, request, admitted)
        result = _read_published_facts(site, admitted, request, approval.launch_id)
        _require_completed_facts_scope(site, request, admitted)
        return result



def read_completed_quick_ping_history(
    approval: TrustedQuickPingCompletedReadApproval,
) -> tuple[PublishedQuickPingFact, ...]:
    """Open one independently approved prior run without an execution or Raw grant."""
    if type(approval) is not TrustedQuickPingCompletedReadApproval:
        raise PermissionError("independent completed Quick Ping History read approval is required")
    with _held_quick_ping_history(
        approval.reservation, approval.tasks_file_id, approval.history_file_id, writer=False,
        static_file_id=approval.static_file_id,
    ) as (site, _, _held, _history):
        _require_completed_facts_scope(site, approval.request, approval.admitted)
        result = _read_published_facts(
            site, approval.admitted, approval.request, approval.prior_launch_id,
            expected_facts_sha256=approval.expected_facts_sha256,
        )
        _require_completed_facts_scope(site, approval.request, approval.admitted)
        return result


def read_approved_quick_ping_raw(approval, probe_sequence: int, receipt_sha256: str) -> bytes:
    """Read one Raw probe only after its exact approved completion is cold-verified."""
    if type(probe_sequence) is not int or probe_sequence not in (0, 1, 2):
        raise PermissionError("Quick Ping Raw sequence is outside the completed probe set")
    if type(receipt_sha256) is not str or re.fullmatch("[a-f0-9]{64}", receipt_sha256) is None:
        raise PermissionError("Quick Ping Raw receipt identity is invalid")
    if type(approval) is TrustedQuickPingFactsApproval:
        reservation = approval.start.scope.reservation
        tasks_file_id = approval.start.scope.tasks_file_id
        static_file_id = None
        history_file_id = approval.history_file_id
        admitted = approval.start.approved_admission
        target = approval.start.scope.approved_request
        capture_launch_id = approval.launch_id
        expected_facts_sha256 = None
    elif type(approval) is TrustedQuickPingCompletedReadApproval:
        reservation = approval.reservation
        tasks_file_id = approval.tasks_file_id
        static_file_id = approval.static_file_id
        history_file_id = approval.history_file_id
        admitted = approval.admitted
        target = approval.request
        capture_launch_id = approval.prior_launch_id
        expected_facts_sha256 = approval.expected_facts_sha256
    else:
        raise PermissionError("independent Quick Ping Raw approval is required")
    with _held_quick_ping_history(
        reservation, tasks_file_id, history_file_id, writer=False, static_file_id=static_file_id,
    ) as (site, root, held, _history):
        _require_completed_facts_scope(site, target, admitted)
        facts = _read_published_facts(
            site, admitted, target, capture_launch_id, expected_facts_sha256=expected_facts_sha256,
        )
        fact = facts[probe_sequence]
        if fact.receipt_sha256 != receipt_sha256:
            raise PermissionError("Quick Ping Raw receipt differs from approved Facts")
        verified, origin = read_enrolled_quick_ping_completion(
            site, root, held, task_id=admitted.task_id, session_id=admitted.session_id,
            capture_launch_id=capture_launch_id, include_raw=True, include_origin=True,
        )
        if origin != "NATIVE_CAPTURE":
            raise PermissionError("Quick Ping Raw origin is not a native capture")
        completed_target, completed_facts, _address, _rows, _proof, raw_pairs = verified
        if completed_target != target or completed_facts != facts:
            raise ValueError("Quick Ping Raw completion differs from independently approved History")
        return _select_verified_quick_ping_raw(raw_pairs, receipt_sha256)


def _select_verified_quick_ping_raw(raw_pairs, receipt_sha256: str) -> bytes:
    """Select one cold-verified Raw pair by its committed receipt identity."""
    matches = [
        raw for _slot_sequence, _stamp, raw, receipt in raw_pairs
        if type(receipt) is bytes and sha256(receipt).hexdigest() == receipt_sha256
    ]
    if len(matches) != 1:
        raise ValueError("Quick Ping Raw receipt was not uniquely cold-verified")
    return matches[0]
