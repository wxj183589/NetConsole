"""Single pre-provisioned formal Windows Quick Ping Raw receipt slot."""

from contextlib import ExitStack
from dataclasses import asdict, dataclass
from hashlib import sha256
import json
import re

from netconsole.application.rail_transit.v2_integer_persistent_bootstrap import _write_marker_handle
from netconsole.application.rail_transit.v2_integer_persistent_collector_lease import (
    TrustedQuickPingDispatchApproval, _reserve_persistent_v2_collector,
)
from netconsole.application.rail_transit.v2_persistent_raw_pair import (
    _pin_raw_object, _publish_approved_empty_pair,
)
from netconsole.core.ping.fping_v5_models import validate_timed_parser_inputs
from netconsole.core.ping.fping_v5_runner import FPING_OUTPUT_LIMIT
from netconsole.repositories.v2_persistent_quick_ping_admission import (
    ClaimedQuickPingDispatch, _require_claimed_raw_scope,
)
from netconsole.storage.v2_persistent_bootstrap import pin_persistent_windows_root

_MAX_SEQUENCE = 8
_MAX_RECEIPT = 4096


@dataclass(frozen=True, slots=True)
class TrustedQuickPingRawSlot:
    """Independent operator pins for a fixed, already-existing empty pair."""

    start: TrustedQuickPingDispatchApproval
    sequence: int
    directory_id: str
    raw_file_id: str
    receipt_file_id: str

    def __post_init__(self) -> None:
        identities = (self.directory_id, self.raw_file_id, self.receipt_file_id)
        if (
            type(self.start) is not TrustedQuickPingDispatchApproval
            or type(self.sequence) is not int or not 1 <= self.sequence <= _MAX_SEQUENCE
            or any(type(value) is not str or re.fullmatch("[0-9a-f]{32}", value) is None for value in identities)
            or len(set(identities)) != 3
        ):
            raise ValueError("explicit distinct Windows Raw slot identities are required")


@dataclass(frozen=True, slots=True)
class PersistentQuickPingRawReceipt:
    sequence: int
    size: int
    raw_sha256: str
    receipt_sha256: str


def _pin_slot_directory(root, slot, directory, held):
    raw_layer = directory / "raw"
    capture_layer = raw_layer / "quick_ping"
    admitted = slot.start.approved_admission
    scoped = capture_layer / f"task-{admitted.task_id}-session-{admitted.session_id}"
    _pin_raw_object(root, raw_layer, held, directory=True)
    _pin_raw_object(root, capture_layer, held, directory=True)
    _, directory_id = _pin_raw_object(root, scoped, held, directory=True)
    if directory_id != slot.directory_id:
        raise ValueError("Quick Ping capture directory differs from approved identity")
    return scoped


def _publish_pair(root, slot: TrustedQuickPingRawSlot, directory, payload: bytes | None, receipt: bytes | None) -> None:
    with ExitStack() as held:
        scoped = _pin_slot_directory(root, slot, directory, held)
        _publish_approved_empty_pair(
            root, scoped, sequence=slot.sequence,
            raw_file_id=slot.raw_file_id, receipt_file_id=slot.receipt_file_id,
            payload=payload, receipt=receipt, payload_limit=FPING_OUTPUT_LIMIT, receipt_limit=_MAX_RECEIPT,
            write_and_flush=_write_marker_handle,
        )


def persist_quick_ping_raw(
    slot: TrustedQuickPingRawSlot, claim: ClaimedQuickPingDispatch,
    payload: bytes, received_at: str, timeout_ms: int,
) -> PersistentQuickPingRawReceipt:
    """Synchronously persist verbatim timed output, before any parser sees it.

    No files are created, and an occupied or partially written slot is never
    repaired or overwritten. Receipt success qualifies this slot only; it is
    not a capture-seal, process, drain, power-loss or Facts guarantee.
    """
    receipt, result = _timed_receipt(slot, claim, payload, received_at, timeout_ms)
    scope = slot.start.scope
    enrollment = scope.reservation.enrollment
    with _reserve_persistent_v2_collector(scope.reservation, approved_tasks_file_id=scope.tasks_file_id) as site:
        _require_claimed_raw_scope(site, claim)
        with pin_persistent_windows_root(enrollment.root) as root:
            if (root.volume_id, root.file_id) != (enrollment.approved_root_volume_id, enrollment.approved_root_file_id):
                raise ValueError("Quick Ping Raw root differs from approved enrollment")
            _publish_pair(root, slot, site.directory, payload, receipt)
    return result


def _timed_receipt(
    slot: TrustedQuickPingRawSlot, claim: ClaimedQuickPingDispatch,
    payload: bytes, received_at: str, timeout_ms: int,
) -> tuple[bytes, PersistentQuickPingRawReceipt]:
    if (
        type(slot) is not TrustedQuickPingRawSlot or type(claim) is not ClaimedQuickPingDispatch
        or claim.admitted != slot.start.approved_admission or claim.approved_target != slot.start.scope.approved_request
        or claim.address != slot.start.approved_address
        or type(payload) is not bytes or not 1 <= len(payload) <= FPING_OUTPUT_LIMIT
    ):
        raise ValueError("Quick Ping Raw requires the independently approved bounded output slot")
    return canonical_quick_ping_receipt(slot.sequence, claim.admitted, claim.approved_target,
                                        claim.address, payload, received_at, timeout_ms)


def canonical_quick_ping_receipt(sequence, admitted, target, address, payload, received_at, timeout_ms):
    """Pure canonical receipt codec shared by verified writer and cold replay."""
    if type(sequence) is not int or not 1 <= sequence <= _MAX_SEQUENCE or type(payload) is not bytes or not 1 <= len(payload) <= FPING_OUTPUT_LIMIT:
        raise ValueError("invalid bounded Quick Ping receipt input")
    validate_timed_parser_inputs(received_at, timeout_ms)
    raw_digest = sha256(payload).hexdigest()
    receipt = json.dumps({
        "schema": 1, "kind": "quick-ping-timed-output", "sequence": sequence,
        "admitted": asdict(admitted), "target": asdict(target),
        "address": address, "size": len(payload), "raw_sha256": raw_digest,
        "received_at": received_at, "timeout_ms": timeout_ms,
    }, sort_keys=True, separators=(",", ":")).encode("ascii")
    return receipt, PersistentQuickPingRawReceipt(sequence, len(payload), raw_digest, sha256(receipt).hexdigest())


def _cold_verified_slot(root, slot, directory, held, claim, receipt):
    scoped = _pin_slot_directory(root, slot, directory, held)
    raw, raw_id = _pin_raw_object(root, scoped / f"{slot.sequence}.raw", held)
    index, receipt_id = _pin_raw_object(root, scoped / f"{slot.sequence}.receipt", held)
    if (raw_id, receipt_id) != (slot.raw_file_id, slot.receipt_file_id):
        raise ValueError("Quick Ping cold Raw files differ from operator receipt")
    raw_size = root.api.snapshot_length(raw, FPING_OUTPUT_LIMIT)
    index_size = root.api.snapshot_length(index, _MAX_RECEIPT)
    if receipt is None:
        if raw_size or index_size:
            raise ValueError("Quick Ping has unconfirmed Raw after the last receipt")
        return None
    payload = root.api.read_snapshot(raw, raw_size)
    index_bytes = root.api.read_snapshot(index, index_size)
    meta = json.loads(index_bytes)
    if not isinstance(meta, dict):
        raise ValueError("Quick Ping Raw receipt metadata is invalid")
    packed, evidence = _timed_receipt(slot, claim, payload, meta.get("received_at"), meta.get("timeout_ms"))
    if packed != index_bytes or evidence != receipt:
        raise ValueError("Quick Ping Raw cold readback differs from complete run evidence")
    return payload, meta["received_at"], meta["timeout_ms"]
