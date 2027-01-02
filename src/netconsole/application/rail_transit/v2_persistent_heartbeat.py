"""Single native Heartbeat Raw slot and independently approved cold History read."""

from contextlib import ExitStack, closing, contextmanager
from dataclasses import dataclass
from hashlib import sha256
from ipaddress import ip_address
import json
from math import isfinite
import re
import sqlite3

from netconsole.application.rail_transit.v2_integer_persistent_collector_lease import (
    ApprovedV2CollectorReservation, _reserve_persistent_v2_collector,
)
from netconsole.application.rail_transit.v2_persistent_raw_pair import (
    _pin_raw_object, _publish_approved_empty_pair,
)
from netconsole.core.ping.fping_v5_models import validate_timed_parser_inputs
from netconsole.core.ping.fping_v5_runner import FPING_OUTPUT_LIMIT
from netconsole.core.runtime_environment import runtime_mode
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.v2_integer_identity import require_id
from netconsole.repositories.v2_integer_foundation import _verify_formal_heartbeat_schema
from netconsole.repositories.v2_persistent_catalog import _no_live_journals, _rollback_header
from netconsole.repositories.v2_persistent_heartbeat_facts import (
    publish_native_heartbeat_fact, read_native_heartbeat_fact, read_native_heartbeat_facts, require_current_heartbeat_target,
)
from netconsole.storage.v2_persistent_bootstrap import pin_persistent_windows_root

_RECEIPT_LIMIT = 4096


@dataclass(frozen=True, slots=True)
class TrustedHeartbeatNativeSlot:
    """Host-approved exact typed target and already existing native objects.

    Not a renderer DTO, run allocator, execution grant or device command.
    """

    reservation: ApprovedV2CollectorReservation
    run_id: int
    sequence: int
    source_id: int
    generation_id: int
    device_id: int
    address_id: int
    role: str
    target: str
    static_file_id: str
    history_file_id: str
    raw_layer_id: str
    directory_id: str
    raw_file_id: str
    receipt_file_id: str

    def __post_init__(self):
        for value in (self.run_id, self.sequence, self.source_id, self.generation_id,
                      self.device_id, self.address_id):
            require_id(value)
        if type(self.reservation) is not ApprovedV2CollectorReservation:
            raise ValueError("independent native Heartbeat reservation required")
        enrollment = self.reservation.enrollment
        identities = (
            self.static_file_id, self.history_file_id, self.raw_layer_id, self.directory_id,
            self.raw_file_id, self.receipt_file_id, self.reservation.guard_file_id,
            enrollment.approved_root_file_id,
        )
        # A secondary site's ordinary parent enrollment already carries its
        # independently validated primary anchor. The actual native collector
        # guard rechecks both markers; fixed operator grant readers remain
        # primary-only. Do not reject a valid admitted secondary slot here.
        if (any(type(value) is not str or re.fullmatch("[0-9a-f]{32}", value) is None for value in identities)
                or len(set(identities)) != len(identities)
                or self.role not in ("PRIMARY", "BACKUP") or type(self.target) is not str):
            raise ValueError("Heartbeat requires distinct approved native objects and exact address role")
        address = ip_address(self.target)
        if str(address) != self.target or address.is_unspecified or address.is_multicast:
            raise ValueError("Heartbeat requires a canonical usable approved address")

    def scope(self):
        return (self.run_id, self.sequence, self.reservation.enrollment.site_id, self.source_id,
                self.generation_id, self.device_id, self.address_id, self.role, self.target)


@dataclass(frozen=True, slots=True)
class HeartbeatNativeSeal:
    """Retain independently: exact Raw and timed receipt seal, not a read grant."""

    raw_sha256: str
    receipt_sha256: str


@dataclass(frozen=True, slots=True)
class TrustedHeartbeatNativeRead:
    """Independently approved cold selection of this pre-existing slot and seal."""

    slot: TrustedHeartbeatNativeSlot
    seal: HeartbeatNativeSeal

    def __post_init__(self):
        if (type(self.slot) is not TrustedHeartbeatNativeSlot or type(self.seal) is not HeartbeatNativeSeal
                or any(type(digest) is not str or re.fullmatch("[0-9a-f]{64}", digest) is None
                       for digest in (self.seal.raw_sha256, self.seal.receipt_sha256))):
            raise ValueError("independently retained exact Heartbeat seal is required")


def _receipt(slot, payload, received_at, timeout_ms):
    validate_timed_parser_inputs(received_at, timeout_ms)
    if type(payload) is not bytes or not 1 <= len(payload) <= FPING_OUTPUT_LIMIT:
        raise ValueError("Heartbeat requires verbatim bounded output")
    digest = sha256(payload).hexdigest()
    body = json.dumps({
        "schema": 1, "kind": "heartbeat-timed-output", "scope": slot.scope(), "size": len(payload),
        "raw_sha256": digest, "received_at": received_at, "timeout_ms": timeout_ms,
    }, sort_keys=True, separators=(",", ":")).encode("ascii")
    return body, HeartbeatNativeSeal(digest, sha256(body).hexdigest())


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate Heartbeat output field")
        result[key] = value
    return result


def _project(slot, payload, stamp, timeout, seal):
    """Only an exact observed response or timeout may become a Fact."""
    try:
        data = json.loads(payload, object_pairs_hook=_unique)
    except (ValueError, UnicodeError, RecursionError):
        return None
    if type(data) is not dict or len(data) != 1:
        return None
    kind, sample = next(iter(data.items()))
    if kind not in {"resp", "timeout"} or type(sample) is not dict or sample.get("host") != slot.target:
        return None
    sequence = sample.get("seq")
    if type(sequence) is not int or not 0 <= sequence <= (1 << 63) - 1:
        return None
    rtt = sample.get("rtt")
    if kind == "resp":
        if type(rtt) not in (int, float) or not 0 <= rtt <= 60000 or not isfinite(rtt):
            return None
    elif "rtt" in sample:
        return None
    return (*slot.scope(), stamp, sequence, "REPLY" if kind == "resp" else "NO_REPLY",
            float(rtt) if kind == "resp" else None, timeout, seal.receipt_sha256)


@contextmanager
def _held(slot, *, writer):
    enrollment = slot.reservation.enrollment
    with (
        _reserve_persistent_v2_collector(slot.reservation, approved_static_file_id=slot.static_file_id) as site,
        pin_persistent_windows_root(enrollment.root) as root,
        ExitStack() as held,
    ):
        if (root.volume_id, root.file_id) != (enrollment.approved_root_volume_id, enrollment.approved_root_file_id):
            raise PermissionError("Heartbeat root differs from operator approval")
        layer = site.directory / "raw"
        capture = layer / "heartbeat"
        folder = capture / f"run-{slot.run_id}"
        _, layer_id = _pin_raw_object(root, layer, held, directory=True)
        _pin_raw_object(root, capture, held, directory=True)
        _, directory_id = _pin_raw_object(root, folder, held, directory=True)
        if (layer_id, directory_id) != (slot.raw_layer_id, slot.directory_id):
            raise PermissionError("Heartbeat Raw directories differ from approved identity")
        history = site.directory / "history.sqlite3"
        handle, identity = root.api.open_checked(
            history, held, directory=False, read_control=True, pinned_index=writer or site.runtime_shared, snapshot_reader=not writer and not site.runtime_shared,
        )
        root.acl.check(handle, protected=False)
        if f"{int(identity.volume):016x}" != root.volume_id or bytes(identity.file_id).hex() != slot.history_file_id:
            raise PermissionError("Heartbeat History differs from independently approved identity")
        with site.transaction_guard():
            _no_live_journals(history)
            length = root.api.snapshot_length(handle, 1 << 50)
            _rollback_header(next(root.api.snapshot_chunks(handle, length), b""))
            with closing(site._open("history")) as db:
                _verify_formal_heartbeat_schema(db)
        yield site, root, folder, history, held


def _cold_project(root, folder, held, slot, seal, *, include_payload=False):
    raw, raw_id = _pin_raw_object(root, folder / f"{slot.sequence}.raw", held)
    receipt, receipt_id = _pin_raw_object(root, folder / f"{slot.sequence}.receipt", held)
    if (raw_id, receipt_id) != (slot.raw_file_id, slot.receipt_file_id):
        raise PermissionError("Heartbeat Raw pair differs from independently approved identity")
    payload = root.api.read_snapshot(raw, root.api.snapshot_length(raw, FPING_OUTPUT_LIMIT))
    body = root.api.read_snapshot(receipt, root.api.snapshot_length(receipt, _RECEIPT_LIMIT))
    metadata = json.loads(body, object_pairs_hook=_unique)
    if type(metadata) is not dict:
        raise ValueError("invalid Heartbeat receipt")
    stamp, timeout = metadata.get("received_at"), metadata.get("timeout_ms")
    canonical, actual = _receipt(slot, payload, stamp, timeout)
    if canonical != body or actual != seal:
        raise ValueError("Heartbeat Raw receipt differs from independently retained seal")
    projection = _project(slot, payload, stamp, timeout, seal)
    return (projection, payload) if include_payload else projection


def _persist_held_heartbeat_slot(
    site, root, folder, history, slot, payload, received_at, timeout_ms, retain=None, *, on_history_busy=None,
):
    """Persist one pair under an already held run/slot reservation."""
    receipt, seal = _receipt(slot, payload, received_at, timeout_ms)
    _publish_approved_empty_pair(
        root, folder, sequence=slot.sequence, raw_file_id=slot.raw_file_id,
        receipt_file_id=slot.receipt_file_id, payload=payload, receipt=receipt,
        payload_limit=FPING_OUTPUT_LIMIT, receipt_limit=_RECEIPT_LIMIT,
    )
    with ExitStack() as pair_readers:
        expected = _cold_project(root, folder, pair_readers, slot, seal)
        if retain is not None and retain(slot, seal) is not True:
            raise ValueError("Heartbeat independent seal retention not confirmed; preserve Raw")
        try:
            rows = publish_native_heartbeat_fact(site, history, slot.scope()[:2], expected)
        except sqlite3.OperationalError as error:
            code = getattr(error, "sqlite_errorcode", None)
            if (retain is not None and on_history_busy is not None
                    and type(code) is int and (code & 0xff) == sqlite3.SQLITE_BUSY):
                on_history_busy(seal, expected)
            raise
    return seal, rows


def _resume_held_heartbeat_history(site, root, folder, history, slot, seal, expected):
    """Recheck the sealed slot and publish only its original Raw projection."""
    require_current_heartbeat_target(site, slot)
    with ExitStack() as pair_readers:
        if _cold_project(root, folder, pair_readers, slot, seal) != expected:
            raise ValueError("Heartbeat retry differs from the original Raw projection")
        return publish_native_heartbeat_fact(site, history, slot.scope()[:2], expected)


def persist_heartbeat_native_slot(slot, payload: bytes, received_at: str, timeout_ms: int):
    """Flush Raw then receipt, verify cold, and commit only exact valid facts."""
    if runtime_mode() is not RuntimeMode.DESKTOP or type(slot) is not TrustedHeartbeatNativeSlot:
        raise PermissionError("Heartbeat requires independently approved Desktop native slot")
    with _held(slot, writer=True) as (site, root, folder, history, _held_pins):
        with site.transaction_guard():
            require_current_heartbeat_target(site, slot)
            return _persist_held_heartbeat_slot(
                site, root, folder, history, slot, payload, received_at, timeout_ms,
            )


def read_heartbeat_native_slot(approval):
    """Independent read: reverify retained seal and one exact committed History row."""
    if runtime_mode() is not RuntimeMode.DESKTOP or type(approval) is not TrustedHeartbeatNativeRead:
        raise PermissionError("Heartbeat requires independent Desktop History approval")
    slot = approval.slot
    with _held(slot, writer=False) as (site, root, folder, _history, held):
        with site.transaction_guard():
            expected = _cold_project(root, folder, held, slot, approval.seal)
            return read_native_heartbeat_fact(site, slot.scope()[:2], expected)


def read_heartbeat_native_slot_raw(approval, approvals=()):
    """Return bytes only when the exact independently approved slot still reconciles."""
    if runtime_mode() is not RuntimeMode.DESKTOP or type(approval) is not TrustedHeartbeatNativeRead:
        raise PermissionError("Heartbeat Raw requires independent Desktop History approval")
    slot = approval.slot
    if type(approvals) is not tuple or not approvals:
        approvals = (approval,)
    if any(type(item) is not TrustedHeartbeatNativeRead for item in approvals):
        raise PermissionError("Heartbeat Raw requires independent Desktop History approvals")
    if approval not in approvals:
        raise PermissionError("Heartbeat Raw target is outside the approved History selection")
    slots = tuple(item.slot for item in approvals)
    first = slots[0]
    keys = (
        "reservation", "run_id", "source_id", "generation_id", "device_id", "address_id", "role", "target",
        "static_file_id", "history_file_id", "raw_layer_id", "directory_id",
    )
    if (
        tuple(slot.sequence for slot in slots) != tuple(sorted({slot.sequence for slot in slots}))
        or any(getattr(slot, key) != getattr(first, key) for slot in slots for key in keys)
    ):
        raise PermissionError("Heartbeat Raw approvals must share one ordered native run")
    with _held(slot, writer=False) as (site, root, folder, _history, held):
        with site.transaction_guard():
            selection = []
            payload = None
            for item in approvals:
                projected = _cold_project(root, folder, held, item.slot, item.seal, include_payload=item is approval)
                expected, item_payload = projected if item is approval else (projected, None)
                selection.append((item.slot.scope()[:2], expected))
                if item is approval:
                    payload = item_payload
            verified = read_native_heartbeat_facts(site, tuple(selection))
            target_rows = verified[tuple(item.slot for item in approvals).index(slot)]
            if target_rows != () or payload is None:
                raise ValueError("Heartbeat Raw differs from its exact approved History projection")
            return payload


def read_heartbeat_native_slots(approvals):
    """Cold-read a bounded exact prior-run selection under one native lease.

    Keep every Raw and receipt pair pinned until the immutable History
    snapshot passes. No writer, cache, scan, or newly inferred approval.
    """
    if (
        runtime_mode() is not RuntimeMode.DESKTOP or type(approvals) is not tuple
        or not 1 <= len(approvals) <= 32
        or any(type(approval) is not TrustedHeartbeatNativeRead for approval in approvals)
    ):
        raise PermissionError("Heartbeat requires independent bounded Desktop History approvals")
    slots = tuple(approval.slot for approval in approvals)
    first = slots[0]
    keys = ("reservation", "run_id", "source_id", "generation_id", "device_id", "address_id",
            "role", "target", "static_file_id", "history_file_id", "raw_layer_id", "directory_id")
    sequences = tuple(slot.sequence for slot in slots)
    if sequences != tuple(sorted(set(sequences))) or any(
        getattr(slot, key) != getattr(first, key) for slot in slots for key in keys
    ):
        raise PermissionError("Heartbeat History approvals must share one ordered native run")
    identities = (
        first.reservation.guard_file_id, first.reservation.enrollment.approved_root_file_id,
        first.static_file_id, first.history_file_id, first.raw_layer_id, first.directory_id,
        *(value for slot in slots for value in (slot.raw_file_id, slot.receipt_file_id)),
    )
    if len(set(identities)) != len(identities):
        raise PermissionError("Heartbeat History slot identities alias")
    with _held(first, writer=False) as (site, root, folder, _history, held):
        with site.transaction_guard():
            selection = tuple(
                (approval.slot.scope()[:2], _cold_project(root, folder, held, approval.slot, approval.seal))
                for approval in approvals
            )
            return read_native_heartbeat_facts(site, selection)
