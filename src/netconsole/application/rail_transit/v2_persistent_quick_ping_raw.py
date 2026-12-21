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


def _pin_raw_object(root, path, stack, *, directory=False, write=False) -> tuple[int, str]:
    handle, identity = root.api.open_checked(
        path, stack, directory=directory, read_control=True, raw_writer=write,
        snapshot_reader=not directory and not write,
    )
    root.acl.check(handle, protected=False)
    if f"{int(identity.volume):016x}" != root.volume_id:
        raise ValueError("Quick Ping Raw slot crossed its approved volume")
    return handle, bytes(identity.file_id).hex()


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
        raw = scoped / f"{slot.sequence}.raw"
        index = scoped / f"{slot.sequence}.receipt"
        with ExitStack() as receipt_hold:
            with ExitStack() as raw_hold:
                raw_handle, raw_id = _pin_raw_object(root, raw, raw_hold, write=True)
                receipt_handle, receipt_id = _pin_raw_object(root, index, receipt_hold, write=True)
                if (raw_id, receipt_id) != (slot.raw_file_id, slot.receipt_file_id):
                    raise ValueError("Quick Ping Raw files differ from approved identities")
                if root.api.snapshot_length(raw_handle, 1) != 0 or root.api.snapshot_length(receipt_handle, 1) != 0:
                    raise ValueError("Quick Ping Raw slot is occupied or incomplete; preserve evidence")
                if payload is None:
                    return
                if receipt is None:
                    raise ValueError("Quick Ping Raw payload requires a receipt body")
                _write_marker_handle(raw_handle, payload)

            # Reopen the exact flushed raw file before publishing the receipt.
            raw_reader, opened_id = _pin_raw_object(root, raw, held)
            if opened_id != raw_id or root.api.read_snapshot(
                raw_reader, root.api.snapshot_length(raw_reader, len(payload)),
            ) != payload:
                raise ValueError("Quick Ping flushed Raw readback mismatch")
            _write_marker_handle(receipt_handle, receipt)

        receipt_reader, opened_id = _pin_raw_object(root, index, held)
        if opened_id != receipt_id or root.api.read_snapshot(
            receipt_reader, root.api.snapshot_length(receipt_reader, _MAX_RECEIPT),
        ) != receipt:
            raise ValueError("Quick Ping flushed receipt readback mismatch")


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
    validate_timed_parser_inputs(received_at, timeout_ms)
    raw_digest = sha256(payload).hexdigest()
    receipt = json.dumps({
        "schema": 1, "kind": "quick-ping-timed-output", "sequence": slot.sequence,
        "admitted": asdict(claim.admitted), "target": asdict(claim.approved_target),
        "address": claim.address, "size": len(payload), "raw_sha256": raw_digest,
        "received_at": received_at, "timeout_ms": timeout_ms,
    }, sort_keys=True, separators=(",", ":")).encode("ascii")
    return receipt, PersistentQuickPingRawReceipt(
        slot.sequence, len(payload), raw_digest, sha256(receipt).hexdigest(),
    )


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
