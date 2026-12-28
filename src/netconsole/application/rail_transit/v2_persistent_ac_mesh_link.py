"""Approved single native AC Mesh-Link response, published only after Raw verification."""

from collections.abc import Callable
from contextlib import ExitStack, contextmanager
from dataclasses import asdict, dataclass
from hashlib import sha256
from ipaddress import ip_address
import json
import re
from threading import Event
from time import time_ns
from typing import Protocol

from netconsole.application.rail_transit.v2_integer_persistent_collector_lease import (
    ApprovedV2CollectorReservation, _reserve_persistent_v2_collector,
)
from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object, _publish_approved_empty_pair
from netconsole.core.runtime_environment import runtime_mode
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample, decide_pressure
from netconsole.core.v2_integer_identity import SQLITE_MAX_ID, require_id
from netconsole.repositories.v2_persistent_ac_mesh_link import (
    IntegerAcMeshTarget, commit_closed_ac_mesh_observations, current_ac_mesh_address, exact_ac_mesh_task_state,
    index_closed_ac_mesh_raw_only, publish_ac_mesh_observations, read_ac_mesh_observations,
)
from netconsole.repositories.v2_persistent_catalog import _no_live_journals, _rollback_header
from netconsole.repositories.v2_persistent_collection_tasks import bind_existing_collection_task, finish_collection_task
from netconsole.services.ac.mesh_link_v2 import C08_MESH_V9, needs_mesh_v5_fallback
from netconsole.services.vehicle_mr_online import H3CComwareV9VehicleMrMeshLinkParser
from netconsole.storage.v2_persistent_bootstrap import pin_persistent_windows_root

_MAX_RAW = 4 * 1024 * 1024
_MAX_RECEIPT = 4096
_MAC = re.compile(r"(?:[0-9a-f]{2}:){5}[0-9a-f]{2}", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class AcMeshSlot:
    """Exact Host-only integer endpoint, pre-provisioned storage and response IDs."""

    reservation: ApprovedV2CollectorReservation
    target: IntegerAcMeshTarget
    address: str
    task_id: int
    session_id: int
    sequence: int
    static_file_id: str
    tasks_file_id: str
    history_file_id: str
    directory_id: str
    raw_file_id: str
    receipt_file_id: str

    def __post_init__(self):
        identities = (self.static_file_id, self.tasks_file_id, self.history_file_id, self.directory_id, self.raw_file_id, self.receipt_file_id)
        if (type(self.reservation) is not ApprovedV2CollectorReservation or type(self.target) is not IntegerAcMeshTarget
            or self.target.site_id != self.reservation.enrollment.site_id or type(self.address) is not str
            or "%" in self.address or len(set(identities)) != len(identities)
            or any(type(value) is not str or not re.fullmatch("[0-9a-f]{32}", value) for value in identities)
            or self.reservation.guard_file_id in identities):
            raise ValueError("AC Mesh-Link requires independent site, target and native file approval")
        ip = ip_address(self.address)
        if str(ip) != self.address or ip.is_unspecified or ip.is_multicast or self.address == "255.255.255.255":
            raise ValueError("AC Mesh-Link requires a usable canonical management IP")
        require_id(self.task_id)
        require_id(self.session_id)
        require_id(self.sequence)


@dataclass(frozen=True, slots=True)
class AcMeshProjection:
    slot: AcMeshSlot
    receipt_sha256: str
    received_ns: int

    def __post_init__(self):
        if type(self.slot) is not AcMeshSlot or type(self.receipt_sha256) is not str or not re.fullmatch("[0-9a-f]{64}", self.receipt_sha256):
            raise ValueError("AC Mesh-Link requires independently retained exact Raw receipt")
        require_id(self.received_ns)


class AcMeshAnalysisDeferred(RuntimeError):
    """Captured Raw is durable; positive observation publication remains pending."""

    def __init__(self, projection: AcMeshProjection):
        super().__init__("AC Mesh-Link analysis deferred; preserve verified Raw")
        self.projection = projection


class AcMeshHostSession(Protocol):
    @property
    def host(self) -> str: ...
    def send_command_timing(self, command_string: str, *, read_timeout: float, last_read: float,
                            strip_prompt: bool, strip_command: bool) -> str: ...


def _require_scope(slot):
    if runtime_mode() is not RuntimeMode.DESKTOP or type(slot) is not AcMeshSlot:
        raise PermissionError("AC Mesh-Link requires trusted Desktop Host approval")


@contextmanager
def _held_scope(slot, *, capture=False, allow_raw_only=False):
    _require_scope(slot)
    enrollment = slot.reservation.enrollment
    with (_reserve_persistent_v2_collector(
            slot.reservation, approved_static_file_id=slot.static_file_id, approved_tasks_file_id=slot.tasks_file_id,
          ) as site,
          pin_persistent_windows_root(enrollment.root) as root, ExitStack() as held):
        if current_ac_mesh_address(site, slot.target) != slot.address or (
            root.volume_id, root.file_id) != (enrollment.approved_root_volume_id, enrollment.approved_root_file_id):
            raise PermissionError("AC Mesh-Link approved target or current source generation changed")
        state = exact_ac_mesh_task_state(site, slot.target, slot.task_id, slot.session_id)
        allowed_states = {"DISPATCH_CLAIMED", "RUNNING"} if capture else {"DISPATCH_CLAIMED", "RUNNING", "COMPLETED"}
        if allow_raw_only and not capture:
            allowed_states.add("RAW_ONLY")
        if state not in allowed_states:
            raise PermissionError("AC Mesh-Link task lifecycle does not permit this operation")
        layer = site.directory / "raw"
        domain = layer / "ac_mesh_link"
        folder = domain / f"session-{slot.session_id}"
        _pin_raw_object(root, layer, held, directory=True)
        _pin_raw_object(root, domain, held, directory=True)
        _, identity = _pin_raw_object(root, folder, held, directory=True)
        if identity != slot.directory_id:
            raise PermissionError("AC Mesh-Link Raw directory differs from approval")
        yield site, root, folder, held, state


def _receipt(slot, payload, received_ns):
    return json.dumps({
        "kind": "ac-mesh-link-v9", "schema": 1, "target": asdict(slot.target),
        "address": slot.address, "task_id": slot.task_id, "session_id": slot.session_id, "sequence": slot.sequence,
        "command": C08_MESH_V9, "received_ns": require_id(received_ns),
        "size": len(payload), "raw_sha256": sha256(payload).hexdigest(),
    }, sort_keys=True, separators=(",", ":")).encode("ascii")


def capture_ac_mesh(slot: AcMeshSlot, *, session: AcMeshHostSession, budget: ResourceBudget,
                    sample: Callable[[], ResourceSample], stop: Event) -> AcMeshProjection:
    """Existing host-owned session only; no credentials, arbitrary command or connection creation."""
    if type(budget) is not ResourceBudget or type(stop) is not Event or not callable(sample):
        raise ValueError("AC Mesh-Link requires typed resource and cancellation evidence")
    with _held_scope(slot, capture=True) as (_site, root, folder, _held, _state):
        if getattr(session, "host", None) != slot.address:
            raise PermissionError("AC Mesh-Link host session differs from approved endpoint")

        def publish(payload, receipt):
            _publish_approved_empty_pair(
                root, folder, sequence=slot.sequence, raw_file_id=slot.raw_file_id, receipt_file_id=slot.receipt_file_id,
                payload=payload, receipt=receipt, payload_limit=_MAX_RAW, receipt_limit=_MAX_RECEIPT,
            )

        publish(None, None)
        if stop.is_set() or not decide_pressure(sample(), budget).may_start_capture:
            raise InterruptedError("AC Mesh-Link stopped or resource budget unavailable")
        response = session.send_command_timing(C08_MESH_V9, read_timeout=12, last_read=2, strip_prompt=False, strip_command=False)
        received_ns = time_ns()
        if type(response) is not str or not 1 <= len(response) <= _MAX_RAW:
            raise ValueError("empty or oversized AC Mesh-Link response")
        payload = response.encode("utf-8", errors="strict")
        if len(payload) > _MAX_RAW:
            raise ValueError("oversized AC Mesh-Link response bytes")
        receipt = _receipt(slot, payload, received_ns)
        # Even a racing stop after receiving output must first persist that output.
        publish(payload, receipt)
        return AcMeshProjection(slot, sha256(receipt).hexdigest(), received_ns)


def parse_native_ac_mesh_rows(payload):
    """Pure positive native V9 observations, with literal (not inferred) clock."""
    text = payload.decode("utf-8", errors="strict")
    if needs_mesh_v5_fallback(text):
        raise ValueError("AC Mesh-Link V9 command did not return usable text; preserve Raw")
    parsed = H3CComwareV9VehicleMrMeshLinkParser().parse(text)
    if parsed.parse_status != "OK" or not 1 <= len(parsed.links) <= 256:
        # This slice is positive observations only, not a completeness/current-state claim.
        raise ValueError("AC Mesh-Link no bounded positive V9 observations; preserve Raw")
    # The mature parser may fill an absent calendar date from the local clock.
    # Do not publish that inferred date. Preserve only the literal reported line.
    clock = None
    for line in text.splitlines():
        if re.match(r"^\s*AP\s+name\s*:", line, re.IGNORECASE):
            break
        if re.match(r"^\s*\d{1,2}:\d{2}:\d{2}\b", line):
            clock = line.strip()
            if len(clock) > 256:
                raise ValueError("AC Mesh-Link reported device clock outside supported bound")
            break
    result = []
    for link in parsed.links:
        if (not 1 <= len(link.local_ap_name) <= 256 or len(link.peer_name) > 256
            or not isinstance(link.peer_mac, str) or _MAC.fullmatch(link.peer_mac) is None
            or not isinstance(link.local_mac, str) or _MAC.fullmatch(link.local_mac) is None
            or not 1 <= len(link.status) <= 40 or type(link.rx_packets) is not int or type(link.tx_packets) is not int
            or min(link.rx_packets, link.tx_packets) < 0 or max(link.rx_packets, link.tx_packets) > SQLITE_MAX_ID
            or link.rssi is not None and not -256 <= link.rssi <= 256):
            raise ValueError("AC Mesh-Link positive observation outside supported bounds; preserve Raw")
        result.append((clock, link.local_ap_name, link.peer_name, link.peer_mac, link.local_mac,
                       link.status, link.rssi, link.rx_packets, link.tx_packets))
    return tuple(result)


def _rows(projection, payload, received_ns):
    slot = projection.slot
    return tuple((slot.session_id,slot.sequence,ordinal,slot.target.ac_id,slot.target.address_id,
        slot.target.source.source_id,slot.target.source.generation_id,received_ns,*record,projection.receipt_sha256)
        for ordinal,record in enumerate(parse_native_ac_mesh_rows(payload),1))


@contextmanager
def _verified_response(projection, *, write, allow_raw_only=False):
    if type(projection) is not AcMeshProjection:
        raise PermissionError("AC Mesh-Link approved closed response required")
    slot = projection.slot
    with _held_scope(slot, allow_raw_only=allow_raw_only) as (site, root, folder, held, state):
        raw, raw_id = _pin_raw_object(root, folder / f"{slot.sequence}.raw", held)
        receipt_handle, receipt_id = _pin_raw_object(root, folder / f"{slot.sequence}.receipt", held)
        if (raw_id, receipt_id) != (slot.raw_file_id, slot.receipt_file_id):
            raise PermissionError("AC Mesh-Link native Raw files differ from approval")
        payload = root.api.read_snapshot(raw, root.api.snapshot_length(raw, _MAX_RAW))
        receipt = root.api.read_snapshot(receipt_handle, root.api.snapshot_length(receipt_handle, _MAX_RECEIPT))
        if not payload or sha256(receipt).hexdigest() != projection.receipt_sha256:
            raise ValueError("AC Mesh-Link Raw receipt is empty or changed")
        fields = json.loads(receipt)
        stamp = require_id(fields.get("received_ns") if type(fields) is dict else None)
        if stamp != projection.received_ns or receipt != _receipt(slot, payload, stamp):
            raise ValueError("AC Mesh-Link Raw bytes or exact scope changed")
        history = site.directory / "history.sqlite3"
        handle, identity = root.api.open_checked(history, held, directory=False, read_control=True,
                                                 pinned_index=site.runtime_shared or write and state in {'DISPATCH_CLAIMED', 'RUNNING'},
                                                 snapshot_reader=not site.runtime_shared and (not write or state == 'COMPLETED'))
        root.acl.check(handle, protected=False)
        if f"{int(identity.volume):016x}" != root.volume_id or bytes(identity.file_id).hex() != slot.history_file_id:
            raise PermissionError("AC Mesh-Link native History differs from approval")
        with site.transaction_guard():
            _no_live_journals(history)
            _rollback_header(next(root.api.snapshot_chunks(handle, root.api.snapshot_length(handle, 1 << 50)), b""))
        yield site, payload, stamp, state


def publish_ac_mesh(projection: AcMeshProjection, *, stop: Event, finalize_closed_task: bool = False) -> int:
    if type(stop) is not Event:
        raise ValueError("AC Mesh-Link requires typed stop signal")
    with _verified_response(projection, write=True) as (site, payload, stamp, state):
        rows = _rows(projection, payload, stamp)
        if stop.is_set():
            raise AcMeshAnalysisDeferred(projection)
        slot = projection.slot
        admission = bind_existing_collection_task(
            site, task_id=slot.task_id, session_id=slot.session_id, operation="AC_MESH_LINK",
            source_id=slot.target.source.source_id, generation_id=slot.target.source.generation_id,
            device_id=slot.target.ac_id, address_id=slot.target.address_id, role=slot.target.role,
        )
        if finalize_closed_task:
            return commit_closed_ac_mesh_observations(
                site, admission, rows, raw_receipt_sha256=projection.receipt_sha256,
                raw_file_id=slot.raw_file_id, receipt_file_id=slot.receipt_file_id,
            )
        # A completed task is immutable: verify previously committed facts on retry.
        if state == "COMPLETED":
            count = len(read_ac_mesh_observations(site, rows))
            finish_collection_task(
                site, admission, outcome="OBSERVED", fact_count=count,
                raw_receipt_sha256=projection.receipt_sha256, raw_file_id=slot.raw_file_id,
                receipt_file_id=slot.receipt_file_id,
                raw_locator=f"ac_mesh_link/session-{slot.session_id}/{slot.sequence}.raw",
                observed_at_ns=rows[0][7], advance_task_state=False,
            )
            return count
        count = publish_ac_mesh_observations(site, rows)
        finish_collection_task(
            site, admission, outcome="OBSERVED", fact_count=count,
            raw_receipt_sha256=projection.receipt_sha256, raw_file_id=slot.raw_file_id,
            receipt_file_id=slot.receipt_file_id,
            raw_locator=f"ac_mesh_link/session-{slot.session_id}/{slot.sequence}.raw",
            observed_at_ns=rows[0][7], advance_task_state=False,
        )
        return count


def retry_closed_ac_mesh_index(projection: AcMeshProjection, *, error_code: str) -> None:
    """Verify the original closed response and index it without publishing observations."""
    with _verified_response(projection, write=True, allow_raw_only=True) as (site, _, stamp, _state):
        slot = projection.slot
        admission = bind_existing_collection_task(
            site, task_id=slot.task_id, session_id=slot.session_id, operation="AC_MESH_LINK",
            source_id=slot.target.source.source_id, generation_id=slot.target.source.generation_id,
            device_id=slot.target.ac_id, address_id=slot.target.address_id, role=slot.target.role,
        )
        index_closed_ac_mesh_raw_only(
            site, admission, sequence=slot.sequence, observed_at_ns=stamp,
            raw_receipt_sha256=projection.receipt_sha256, raw_file_id=slot.raw_file_id,
            receipt_file_id=slot.receipt_file_id, error_code=error_code,
        )


def run_ac_mesh(slot: AcMeshSlot, *, session: AcMeshHostSession, budget: ResourceBudget,
                sample: Callable[[], ResourceSample], stop: Event) -> tuple[AcMeshProjection, int]:
    """Capture once, prioritizing confirmed Raw over optional analysis under pressure."""
    projection = capture_ac_mesh(slot, session=session, budget=budget, sample=sample, stop=stop)
    if stop.is_set() or not decide_pressure(sample(), budget).may_start_analysis:
        raise AcMeshAnalysisDeferred(projection)
    return projection, publish_ac_mesh(projection, stop=stop)


def read_ac_mesh(projection: AcMeshProjection):
    """Read only the exact verified and committed response, never rescan a site."""
    with _verified_response(projection, write=False) as (site, payload, stamp, _state):
        return read_ac_mesh_observations(site, _rows(projection, payload, stamp))


def verify_ac_mesh_completion(projection: AcMeshProjection) -> int:
    """Verify the shared task owner's completion and exact committed observations.

    This read does not change task state and confers no new dispatch or History
    grant. The separately approved owner must have completed the existing task.
    """
    with _verified_response(projection, write=False) as (site, payload, stamp, state):
        rows = _rows(projection, payload, stamp)
        if state != "COMPLETED":
            raise PermissionError("AC Mesh-Link task owner has not completed the exact task")
        return len(read_ac_mesh_observations(site, rows))
