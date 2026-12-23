"""Verify a host-approved native switch LLDP Raw receipt and publish current facts."""

from collections.abc import Callable
from contextlib import ExitStack, closing, contextmanager
from dataclasses import asdict, dataclass, field
from hashlib import sha256
import json
from ipaddress import ip_address
import re
from threading import Event
from time import time_ns

from netconsole.application.rail_transit.v2_integer_persistent_collector_lease import (
    ApprovedV2CollectorReservation, _reserve_persistent_v2_collector,
)
from netconsole.application.rail_transit.v2_integer_trackside_switch import (
    IntegerTracksideSwitchRequest, _LLDP_COMMAND, _read_current_switch_address, _verified_lldp_list_reply,
)
from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object, _publish_approved_empty_pair
from netconsole.core.runtime_environment import runtime_mode
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample, decide_pressure
from netconsole.core.v2_integer_identity import require_id
from netconsole.repositories.v2_persistent_catalog import _no_live_journals, _rollback_header
from netconsole.repositories.v2_persistent_switch_lldp import _publish_verified_switch_lldp
from netconsole.storage.v2_persistent_bootstrap import pin_persistent_windows_root

_RAW_LIMIT = 4 * 1024 * 1024
_RECEIPT_LIMIT = 4096


@dataclass(frozen=True, slots=True)
class ApprovedSwitchLldpSlot:
    """Independently approved target and existing native Raw pair."""

    reservation: ApprovedV2CollectorReservation
    request: IntegerTracksideSwitchRequest
    approved_address: str
    session_id: int
    dynamic_file_id: str
    raw_directory_id: str
    raw_file_id: str
    receipt_file_id: str
    static_file_id: str | None = field(default=None, kw_only=True)

    def __post_init__(self) -> None:
        require_id(self.session_id)
        ids = (self.dynamic_file_id, self.raw_directory_id, self.raw_file_id, self.receipt_file_id)
        if self.static_file_id is not None:
            ids += (self.static_file_id,)
        if (
            type(self.request) is not IntegerTracksideSwitchRequest
            or type(self.reservation) is not ApprovedV2CollectorReservation
            or self.request.site_id != self.reservation.enrollment.site_id
            or type(self.approved_address) is not str or "%" in self.approved_address
            or any(type(i) is not str or re.fullmatch("[0-9a-f]{32}", i) is None for i in ids)
            or len(set(ids)) != len(ids) or self.reservation.guard_file_id in ids
        ):
            raise ValueError("Switch LLDP requires exact Desktop scope and native file approvals")
        address = ip_address(self.approved_address)
        if (
            str(address) != self.approved_address or address.is_unspecified or address.is_multicast
            or self.approved_address == "255.255.255.255"
        ):
            raise ValueError("Switch LLDP requires an approved canonical endpoint")



@dataclass(frozen=True, slots=True)
class ApprovedSwitchLldpProjection(ApprovedSwitchLldpSlot):
    """The exact approved native Raw receipt returned after verified capture."""

    receipt_sha256: str
    observed_at_ns: int | None = field(default=None, kw_only=True)

    def __post_init__(self) -> None:
        ApprovedSwitchLldpSlot.__post_init__(self)
        if type(self.receipt_sha256) is not str or re.fullmatch("[0-9a-f]{64}", self.receipt_sha256) is None:
            raise ValueError("Switch LLDP projection requires an exact receipt digest")
        if self.observed_at_ns is not None:
            require_id(self.observed_at_ns)


def _pin_switch_lldp_folder(root, site, approval, held):
    layer = site.directory / "raw"
    domain = layer / "switch_lldp"
    folder = domain / f"session-{approval.session_id}"
    _pin_raw_object(root, layer, held, directory=True)
    _pin_raw_object(root, domain, held, directory=True)
    _, folder_id = _pin_raw_object(root, folder, held, directory=True)
    if folder_id != approval.raw_directory_id:
        raise ValueError("Switch LLDP native Raw directory differs from approval")
    return folder


@contextmanager
def _held_switch_capture_scope(approval: ApprovedSwitchLldpSlot):
    enrollment = approval.reservation.enrollment
    kwargs = {} if approval.static_file_id is None else {"approved_static_file_id": approval.static_file_id}
    with (
        _reserve_persistent_v2_collector(approval.reservation, **kwargs) as site,
        pin_persistent_windows_root(enrollment.root) as root,
        ExitStack() as held,
    ):
        with site.transaction_guard(), closing(site._open("static")) as static:
            binding = _read_current_switch_address(static, approval.request)
        if binding != (approval.approved_address,) or (
            root.volume_id, root.file_id
        ) != (enrollment.approved_root_volume_id, enrollment.approved_root_file_id):
            raise PermissionError("Switch LLDP native root or current target differs from approval")
        folder = _pin_switch_lldp_folder(root, site, approval, held)
        if approval.static_file_id is not None:
            _pin_switch_dynamic(root, site, approval, held)

        def persist(payload, receipt):
            _publish_approved_empty_pair(
                root, folder, sequence=1, raw_file_id=approval.raw_file_id,
                receipt_file_id=approval.receipt_file_id, payload=payload, receipt=receipt,
                payload_limit=_RAW_LIMIT, receipt_limit=_RECEIPT_LIMIT,
            )

        persist(None, None)
        yield persist


def _pin_switch_dynamic(root, site, approval, held):
    dynamic = site.directory / "dynamic.sqlite3"
    handle, identity = root.api.open_checked(dynamic, held, directory=False, read_control=True, pinned_index=True)
    root.acl.check(handle, protected=False)
    if f"{int(identity.volume):016x}" != root.volume_id or bytes(identity.file_id).hex() != approval.dynamic_file_id:
        raise ValueError("Switch LLDP native Dynamic differs from approval")
    with site.transaction_guard():
        _no_live_journals(dynamic)
        length = root.api.snapshot_length(handle, 1 << 50)
        _rollback_header(next(root.api.snapshot_chunks(handle, length), b""))


def capture_native_switch_lldp(
    approval: ApprovedSwitchLldpSlot, *, session, budget: ResourceBudget,
    sample: Callable[[], ResourceSample], stop: Event,
) -> ApprovedSwitchLldpProjection:
    """Collect one LLDP reply using an already-open Host-owned H3C session.

    No connections are opened or closed here. Verified Raw and receipt are
    written before returning a witness, even if stop arrives during the read.
    """
    if (
        runtime_mode() is not RuntimeMode.DESKTOP or type(approval) is not ApprovedSwitchLldpSlot
        or getattr(session, "host", None) != approval.approved_address
        or not callable(getattr(session, "send_command_timing", None))
    ):
        raise PermissionError("Switch LLDP capture requires an approved Desktop H3C session")
    if type(budget) is not ResourceBudget or type(stop) is not Event or not callable(sample):
        raise ValueError("Switch LLDP capture requires typed resource evidence and stop signal")
    if stop.is_set():
        raise InterruptedError("Switch LLDP cancelled before capture")
    with _held_switch_capture_scope(approval) as persist:
        if stop.is_set():
            raise InterruptedError("Switch LLDP cancelled before capture")
        if not decide_pressure(sample(), budget).may_start_capture:
            raise RuntimeError("Switch LLDP capture held by resource budget")
        if stop.is_set():
            raise InterruptedError("Switch LLDP cancelled before capture")
        if session.host != approval.approved_address:
            raise PermissionError("Switch LLDP session no longer matches its approved endpoint")
        output = session.send_command_timing(
            _LLDP_COMMAND, read_timeout=12, last_read=2, strip_prompt=False, strip_command=False,
        )
        if type(output) is not str or not 1 <= len(output) <= _RAW_LIMIT:
            raise ValueError("Switch LLDP response is not bounded decoded text")
        payload = output.encode("utf-8", errors="strict")
        if len(payload) > _RAW_LIMIT:
            raise ValueError("Switch LLDP response exceeds its byte limit")
        observed_at_ns = time_ns()
        receipt = _switch_lldp_receipt(
            approval.request, approval.approved_address, approval.session_id, payload, observed_at_ns,
        )
        persist(payload, receipt)
        return ApprovedSwitchLldpProjection(
            approval.reservation, approval.request, approval.approved_address, approval.session_id,
            approval.dynamic_file_id, approval.raw_directory_id, approval.raw_file_id,
            approval.receipt_file_id, sha256(receipt).hexdigest(), static_file_id=approval.static_file_id,
            observed_at_ns=observed_at_ns,
        )


def _switch_lldp_receipt(
    request: IntegerTracksideSwitchRequest, address: str, session_id: int, raw: bytes, stamp: int,
) -> bytes:
    return json.dumps({
        "kind": "switch-lldp", "schema": 1, "request": asdict(request), "address": address,
        "session_id": require_id(session_id), "observed_at_ns": require_id(stamp),
        "size": len(raw), "raw_sha256": sha256(raw).hexdigest(),
    }, sort_keys=True, separators=(",", ":")).encode("ascii")


class NativeSwitchLldpParseFailure(ValueError):
    """Verified durable Raw cannot be interpreted as a complete known LLDP table."""


def publish_native_switch_lldp(approval: ApprovedSwitchLldpProjection) -> int:
    """Project only complete framed reported neighbors, including an explicit zero."""
    if runtime_mode() is not RuntimeMode.DESKTOP or type(approval) is not ApprovedSwitchLldpProjection:
        raise PermissionError("Switch LLDP requires trusted Desktop projection approval")
    request = approval.request
    enrollment = approval.reservation.enrollment
    kwargs = {} if approval.static_file_id is None else {"approved_static_file_id": approval.static_file_id}
    with (
        _reserve_persistent_v2_collector(approval.reservation, **kwargs) as site,
        pin_persistent_windows_root(enrollment.root) as root,
        ExitStack() as held,
    ):
        with site.transaction_guard(), closing(site._open("static")) as static:
            binding = _read_current_switch_address(static, request)
        if binding != (approval.approved_address,) or (
            root.volume_id, root.file_id
        ) != (enrollment.approved_root_volume_id, enrollment.approved_root_file_id):
            raise PermissionError("Switch LLDP native root or current target differs from approval")

        folder = _pin_switch_lldp_folder(root, site, approval, held)
        raw, raw_id = _pin_raw_object(root, folder / "1.raw", held)
        index, index_id = _pin_raw_object(root, folder / "1.receipt", held)
        if (raw_id, index_id) != (approval.raw_file_id, approval.receipt_file_id):
            raise ValueError("Switch LLDP native Raw identities differ from approval")
        payload = root.api.read_snapshot(raw, root.api.snapshot_length(raw, _RAW_LIMIT))
        receipt = root.api.read_snapshot(index, root.api.snapshot_length(index, _RECEIPT_LIMIT))
        if not payload or sha256(receipt).hexdigest() != approval.receipt_sha256:
            raise ValueError("Switch LLDP native Raw receipt is empty or unapproved")
        metadata = json.loads(receipt)
        stamp = require_id(metadata.get("observed_at_ns") if type(metadata) is dict else None)
        if (approval.observed_at_ns is not None and stamp != approval.observed_at_ns) or receipt != _switch_lldp_receipt(request, approval.approved_address, approval.session_id, payload, stamp):
            raise ValueError("Switch LLDP Raw bytes, timestamp or integer scope do not match receipt")
        try:
            rows = _verified_lldp_list_reply(payload.decode("utf-8"))
            if len(rows) > 1000:
                raise ValueError("Switch LLDP exceeds bounded verified observations")
            neighbors = json.dumps(rows, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
            if len(neighbors) > 1024 * 1024:
                raise ValueError("Switch LLDP exceeds current fact byte limit")
        except ValueError as exc:
            raise NativeSwitchLldpParseFailure(str(exc)) from exc

        _pin_switch_dynamic(root, site, approval, held)
        _publish_verified_switch_lldp(site, (
            request.device_id, request.address_id, request.source_id, request.generation_id,
            stamp, approval.receipt_sha256, neighbors,
        ))
        return len(rows)
