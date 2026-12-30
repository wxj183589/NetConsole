"""Raw-first persistence wrapper for one approved switch-port capture."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import ExitStack, closing, contextmanager
from dataclasses import dataclass
from hashlib import sha256
import json
import re
from threading import Event

from netconsole.application.rail_transit.v2_integer_persistent_collector_lease import (
    ApprovedV2CollectorReservation, _reserve_persistent_v2_collector,
)
from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object, _publish_approved_empty_pair
from netconsole.application.rail_transit.v2_persistent_switch_ports import (
    H3cSwitchPortSession, IntegerSwitchPortCapture, capture_h3c_switch_ports, parse_switch_port_outputs, _capture_commands, _capture_scope, _reject_cli_error, _raw_envelope,
)
from netconsole.core.runtime_environment import runtime_mode
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample
from netconsole.core.v2_integer_identity import require_id
from netconsole.repositories.v2_persistent_catalog import _no_live_journals
from netconsole.repositories.v2_persistent_collection_tasks import CollectionAdmission
from netconsole.repositories.v2_persistent_switch_ports import commit_terminal_switch_port_snapshot, read_switch_port_facts
from netconsole.storage.v2_persistent_bootstrap import pin_persistent_windows_root

_RAW_LIMIT = 4 * 1024 * 1024
_RECEIPT_LIMIT = 4096
_HEX32 = re.compile(r"[0-9a-f]{32}")


@dataclass(frozen=True, slots=True)
class ApprovedSwitchPortSlot:
    reservation: ApprovedV2CollectorReservation
    target: IntegerSwitchPortCapture
    session_id: int
    dynamic_file_id: str
    raw_directory_id: str
    raw_file_id: str
    receipt_file_id: str
    static_file_id: str

    def __post_init__(self) -> None:
        require_id(self.session_id)
        ids = (self.dynamic_file_id, self.raw_directory_id, self.raw_file_id, self.receipt_file_id, self.static_file_id)
        if (
            type(self.reservation) is not ApprovedV2CollectorReservation
            or type(self.target) is not IntegerSwitchPortCapture
            or self.target.site_id != self.reservation.enrollment.site_id
            or any(type(value) is not str or _HEX32.fullmatch(value) is None for value in ids)
            or len(set(ids)) != len(ids) or self.reservation.guard_file_id in ids
        ):
            raise ValueError("switch port capture requires exact independent native files")


@dataclass(frozen=True, slots=True)
class ApprovedSwitchPortProjection(ApprovedSwitchPortSlot):
    observed_at_ns: int
    raw_sha256: str
    receipt_sha256: str
    raw_payload: bytes
    ports: tuple[dict[str, object | None], ...]

    def __post_init__(self) -> None:
        ApprovedSwitchPortSlot.__post_init__(self)
        require_id(self.observed_at_ns)
        if (
            type(self.raw_payload) is not bytes or not 1 <= len(self.raw_payload) <= _RAW_LIMIT
            or type(self.raw_sha256) is not str or not re.fullmatch(r"[0-9a-f]{64}", self.raw_sha256)
            or sha256(self.raw_payload).hexdigest() != self.raw_sha256
            or type(self.receipt_sha256) is not str or not re.fullmatch(r"[0-9a-f]{64}", self.receipt_sha256)
            or type(self.ports) is not tuple
        ):
            raise ValueError("switch port capture projection is invalid")


@dataclass(frozen=True, slots=True)
class SwitchPortRawWitness:
    observed_at_ns: int
    receipt_sha256: str


class SwitchPortRawOnly(RuntimeError):
    def __init__(self, witness):
        super().__init__("switch port Raw retained without complete projection")
        self.witness = witness


def _pin_folder(root, site, slot, held):
    layer = site.directory / "raw"
    domain = layer / "switch_port_inventory"
    folder = domain / f"session-{slot.session_id}"
    _pin_raw_object(root, layer, held, directory=True)
    _pin_raw_object(root, domain, held, directory=True)
    _, folder_id = _pin_raw_object(root, folder, held, directory=True)
    if folder_id != slot.raw_directory_id:
        raise ValueError("switch port Raw directory differs from approval")
    return folder


def _read_switch_port_pair(root, site, slot, held):
    folder = _pin_folder(root, site, slot, held)
    raw, raw_id = _pin_raw_object(root, folder / "1.raw", held)
    receipt, receipt_id = _pin_raw_object(root, folder / "1.receipt", held)
    if (raw_id, receipt_id) != (slot.raw_file_id, slot.receipt_file_id):
        raise ValueError("switch port Raw identities differ from approval")
    return (
        root.api.read_snapshot(raw, root.api.snapshot_length(raw, _RAW_LIMIT)),
        root.api.read_snapshot(receipt, root.api.snapshot_length(receipt, _RECEIPT_LIMIT)),
    )


def _receipt(target: IntegerSwitchPortCapture, session_id: int, payload: bytes, observed_at_ns: int) -> bytes:
    return json.dumps({
        "kind": "switch-port-inventory", "schema": 1, "capture": _capture_scope(target),
        "session_id": require_id(session_id), "observed_at_ns": require_id(observed_at_ns),
        "size": len(payload), "raw_sha256": sha256(payload).hexdigest(),
    }, sort_keys=True, separators=(",", ":")).encode("ascii")


def _read_current_address(site, target: IntegerSwitchPortCapture) -> str:
    from netconsole.repositories.v2_persistent_management_address import management_address_is_closed

    with site.transaction_guard(), closing(site._open("static")) as static:
        static.execute("BEGIN")
        if management_address_is_closed(static, target.address_id):
            raise LookupError("switch port target is no longer current")
        row = static.execute(
            """SELECT a.address FROM management_addresses AS a JOIN devices AS d USING(device_id)
               WHERE a.address_id=? AND a.device_id=? AND d.kind='switch' AND d.retired=0""",
            (target.address_id, target.device_id),
        ).fetchone()
    if row is None or type(row[0]) is not str:
        raise LookupError("switch port target is not enrolled")
    return row[0]


@contextmanager
def _held_switch_port_capture_scope(slot: ApprovedSwitchPortSlot):
    if runtime_mode() is not RuntimeMode.DESKTOP or type(slot) is not ApprovedSwitchPortSlot:
        raise PermissionError("switch port capture requires independent Desktop approval")
    enrollment = slot.reservation.enrollment
    with (
        _reserve_persistent_v2_collector(slot.reservation, approved_static_file_id=slot.static_file_id) as site,
        pin_persistent_windows_root(enrollment.root) as root,
        ExitStack() as held,
    ):
        if _read_current_address(site, slot.target) != slot.target.approved_address or (
            root.volume_id, root.file_id
        ) != (enrollment.approved_root_volume_id, enrollment.approved_root_file_id):
            raise PermissionError("switch port current Static target differs from approval")
        folder = _pin_folder(root, site, slot, held)
        _publish_approved_empty_pair(root, folder, sequence=1, raw_file_id=slot.raw_file_id,
                                     receipt_file_id=slot.receipt_file_id,
                                     payload=None, receipt=None, payload_limit=_RAW_LIMIT,
                                     receipt_limit=_RECEIPT_LIMIT)
        yield root, site, held, folder


def capture_approved_switch_ports(
    slot: ApprovedSwitchPortSlot, *, session: H3cSwitchPortSession,
    budget: ResourceBudget, sample: Callable[[], ResourceSample], stop: Event,
) -> ApprovedSwitchPortProjection:
    with _held_switch_port_capture_scope(slot) as (root, _, __, folder):
        witness = None
        def persist(payload, stamp):
            nonlocal witness
            receipt = _receipt(slot.target, slot.session_id, payload, stamp)
            _publish_approved_empty_pair(root, folder, sequence=1, raw_file_id=slot.raw_file_id,
                                         receipt_file_id=slot.receipt_file_id,
                                         payload=payload, receipt=receipt,
                                         payload_limit=_RAW_LIMIT, receipt_limit=_RECEIPT_LIMIT)
            witness = SwitchPortRawWitness(stamp, sha256(receipt).hexdigest())
        try:
            capture = capture_h3c_switch_ports(
                slot.target, session=session, budget=budget, sample=sample, stop=stop, persist_raw=persist,
            )
        except BaseException as exc:
            if witness is not None:
                raise SwitchPortRawOnly(witness) from exc
            raise
        if witness is None or witness.observed_at_ns != capture.observed_at_ns:
            raise ValueError("switch port Raw receipt was not confirmed")
        return ApprovedSwitchPortProjection(
            slot.reservation, slot.target, slot.session_id, slot.dynamic_file_id,
            slot.raw_directory_id, slot.raw_file_id, slot.receipt_file_id, slot.static_file_id,
            capture.observed_at_ns, capture.raw_sha256, witness.receipt_sha256,
            capture.raw_payload, capture.ports,
        )


def publish_approved_switch_ports(
    projection: ApprovedSwitchPortProjection, *, admission: CollectionAdmission, stop: Event | None = None,
) -> int:
    if runtime_mode() is not RuntimeMode.DESKTOP or type(projection) is not ApprovedSwitchPortProjection:
        raise PermissionError("switch port projection requires trusted Desktop approval")
    target = projection.target
    if type(admission) is not CollectionAdmission or (
        admission.site_id, admission.operation, admission.session_id, admission.source_id,
        admission.generation_id, admission.device_id, admission.address_id,
    ) != (
        target.site_id, "SWITCH_PORT_INVENTORY", projection.session_id, target.source_id,
        target.generation_id, target.device_id, target.address_id,
    ):
        raise PermissionError("switch port receipt differs from the exact collection admission")
    enrollment = projection.reservation.enrollment
    with (
        _reserve_persistent_v2_collector(projection.reservation, approved_static_file_id=projection.static_file_id) as site,
        pin_persistent_windows_root(enrollment.root) as root,
        ExitStack() as held,
    ):
        if _read_current_address(site, projection.target) != projection.target.approved_address or (
            root.volume_id, root.file_id
        ) != (enrollment.approved_root_volume_id, enrollment.approved_root_file_id):
            raise PermissionError("switch port current Static target differs from approval")
        payload, receipt = _read_switch_port_pair(root, site, projection, held)
        if payload != projection.raw_payload or sha256(payload).hexdigest() != projection.raw_sha256:
            raise ValueError("switch port Raw payload differs from capture witness")
        if sha256(receipt).hexdigest() != projection.receipt_sha256 or receipt != _receipt(
            projection.target, projection.session_id, payload, projection.observed_at_ns,
        ):
            raise ValueError("switch port Raw receipt differs from capture witness")
        dynamic = site.directory / "dynamic.sqlite3"
        handle, identity = root.api.open_checked(dynamic, held, directory=False, read_control=True, pinned_index=True)
        root.acl.check(handle, protected=False)
        if f"{int(identity.volume):016x}" != root.volume_id or bytes(identity.file_id).hex() != projection.dynamic_file_id:
            raise ValueError("switch port Dynamic differs from approval")
        with site.transaction_guard():
            _no_live_journals(dynamic)
        ports = _reparse_switch_port_raw(target, projection.observed_at_ns, payload)
        if ports != projection.ports:
            raise ValueError("switch port capture projection differs from retained Raw")
        return commit_terminal_switch_port_snapshot(
            site, admission,
            observed_at_ns=projection.observed_at_ns, evidence=projection.raw_sha256,
            ports=ports, raw_receipt_sha256=projection.receipt_sha256,
            raw_file_id=projection.raw_file_id, receipt_file_id=projection.receipt_file_id, stop=stop,
        )


def _reparse_switch_port_raw(target, stamp, payload):
    body = json.loads(payload)
    commands = body.get("commands") if type(body) is dict else None
    expected_commands = _capture_commands(target)
    if type(commands) is not list or len(commands) != len(expected_commands):
        raise ValueError("switch port retained Raw is not a complete observation")
    outputs = {}
    for command, entry in zip(expected_commands, commands, strict=True):
        if type(entry) is not dict or entry.get("command") != command or type(entry.get("output")) is not str:
            raise ValueError("switch port Raw command sequence differs")
        _reject_cli_error(command, entry["output"], target.vendor)
        outputs[command] = entry["output"]
    if _raw_envelope(target, stamp, outputs) != payload:
        raise ValueError("switch port retained Raw scope/digest differs")
    return parse_switch_port_outputs(outputs, vendor=target.vendor)


def verify_switch_port_readback(site, target, task_id, session_id, stamp, payload, count):
    ports = _reparse_switch_port_raw(target, stamp, payload)
    expected = {
        "task_id": task_id, "session_id": session_id, "site_id": target.site_id,
        "device_id": target.device_id, "address_id": target.address_id, "source_id": target.source_id,
        "generation_id": target.generation_id, "observed_at_ns": str(stamp),
        "evidence": sha256(payload).hexdigest(), "items": list(ports),
    }
    if count != len(ports) or read_switch_port_facts(site, task_id=task_id) != expected:
        raise ValueError("switch port immutable Facts differ from retained Raw")


__all__ = ["ApprovedSwitchPortSlot", "ApprovedSwitchPortProjection", "capture_approved_switch_ports", "publish_approved_switch_ports"]
