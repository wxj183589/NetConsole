"""Verify a host-approved native switch LLDP Raw receipt and publish current facts."""

from contextlib import ExitStack, closing
from dataclasses import asdict, dataclass
from hashlib import sha256
import json
from ipaddress import ip_address
import re

from netconsole.application.rail_transit.v2_integer_persistent_collector_lease import (
    ApprovedV2CollectorReservation, _reserve_persistent_v2_collector,
)
from netconsole.application.rail_transit.v2_integer_trackside_switch import (
    IntegerTracksideSwitchRequest, _read_current_switch_address, _verified_lldp_list_reply,
)
from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object
from netconsole.core.runtime_environment import runtime_mode
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.v2_integer_identity import require_id
from netconsole.repositories.v2_persistent_catalog import _no_live_journals, _rollback_header
from netconsole.repositories.v2_persistent_switch_lldp import _publish_verified_switch_lldp
from netconsole.storage.v2_persistent_bootstrap import pin_persistent_windows_root

_RAW_LIMIT = 4 * 1024 * 1024
_RECEIPT_LIMIT = 4096


@dataclass(frozen=True, slots=True)
class ApprovedSwitchLldpProjection:
    reservation: ApprovedV2CollectorReservation
    request: IntegerTracksideSwitchRequest
    approved_address: str
    session_id: int
    dynamic_file_id: str
    raw_directory_id: str
    raw_file_id: str
    receipt_file_id: str
    receipt_sha256: str

    def __post_init__(self) -> None:
        require_id(self.session_id)
        ids = (self.dynamic_file_id, self.raw_directory_id, self.raw_file_id, self.receipt_file_id)
        if (
            type(self.request) is not IntegerTracksideSwitchRequest
            or type(self.reservation) is not ApprovedV2CollectorReservation
            or self.request.site_id != self.reservation.enrollment.site_id
            or type(self.approved_address) is not str or "%" in self.approved_address
            or any(type(i) is not str or re.fullmatch("[0-9a-f]{32}", i) is None for i in ids)
            or len(set(ids)) != len(ids) or self.reservation.guard_file_id in ids
            or type(self.receipt_sha256) is not str or re.fullmatch("[0-9a-f]{64}", self.receipt_sha256) is None
        ):
            raise ValueError("Switch LLDP requires exact Desktop scope and native file approvals")
        address = ip_address(self.approved_address)
        if str(address) != self.approved_address or address.is_unspecified or address.is_multicast:
            raise ValueError("Switch LLDP requires an approved canonical endpoint")


def _switch_lldp_receipt(
    request: IntegerTracksideSwitchRequest, address: str, session_id: int, raw: bytes, stamp: int,
) -> bytes:
    return json.dumps({
        "kind": "switch-lldp", "schema": 1, "request": asdict(request), "address": address,
        "session_id": require_id(session_id), "observed_at_ns": require_id(stamp),
        "size": len(raw), "raw_sha256": sha256(raw).hexdigest(),
    }, sort_keys=True, separators=(",", ":")).encode("ascii")


def publish_native_switch_lldp(approval: ApprovedSwitchLldpProjection) -> int:
    """Project only complete positive reported neighbors, not inferred device links."""
    if runtime_mode() is not RuntimeMode.DESKTOP or type(approval) is not ApprovedSwitchLldpProjection:
        raise PermissionError("Switch LLDP requires trusted Desktop projection approval")
    request = approval.request
    enrollment = approval.reservation.enrollment
    with (
        _reserve_persistent_v2_collector(approval.reservation) as site,
        pin_persistent_windows_root(enrollment.root) as root,
        ExitStack() as held,
    ):
        with closing(site._open("static")) as static:
            binding = _read_current_switch_address(static, request)
        if binding != (approval.approved_address,) or (
            root.volume_id, root.file_id
        ) != (enrollment.approved_root_volume_id, enrollment.approved_root_file_id):
            raise PermissionError("Switch LLDP native root or current target differs from approval")

        layer = site.directory / "raw"
        domain = layer / "switch_lldp"
        folder = domain / f"session-{approval.session_id}"
        _pin_raw_object(root, layer, held, directory=True)
        _pin_raw_object(root, domain, held, directory=True)
        _, folder_id = _pin_raw_object(root, folder, held, directory=True)
        raw, raw_id = _pin_raw_object(root, folder / "1.raw", held)
        index, index_id = _pin_raw_object(root, folder / "1.receipt", held)
        if (folder_id, raw_id, index_id) != (approval.raw_directory_id, approval.raw_file_id, approval.receipt_file_id):
            raise ValueError("Switch LLDP native Raw identities differ from approval")
        payload = root.api.read_snapshot(raw, root.api.snapshot_length(raw, _RAW_LIMIT))
        receipt = root.api.read_snapshot(index, root.api.snapshot_length(index, _RECEIPT_LIMIT))
        if not payload or sha256(receipt).hexdigest() != approval.receipt_sha256:
            raise ValueError("Switch LLDP native Raw receipt is empty or unapproved")
        metadata = json.loads(receipt)
        stamp = require_id(metadata.get("observed_at_ns") if type(metadata) is dict else None)
        if receipt != _switch_lldp_receipt(request, approval.approved_address, approval.session_id, payload, stamp):
            raise ValueError("Switch LLDP Raw bytes, timestamp or integer scope do not match receipt")
        rows = _verified_lldp_list_reply(payload.decode("utf-8"))
        if not 1 <= len(rows) <= 1000:
            raise ValueError("Switch LLDP requires bounded positive observations; empty leaves current unchanged")
        neighbors = json.dumps(rows, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
        if len(neighbors) > 1024 * 1024:
            raise ValueError("Switch LLDP exceeds current fact byte limit")

        dynamic = site.directory / "dynamic.sqlite3"
        handle, identity = root.api.open_checked(dynamic, held, directory=False, read_control=True, pinned_index=True)
        root.acl.check(handle, protected=False)
        if f"{int(identity.volume):016x}" != root.volume_id or bytes(identity.file_id).hex() != approval.dynamic_file_id:
            raise ValueError("Switch LLDP native Dynamic differs from approval")
        _no_live_journals(dynamic)
        length = root.api.snapshot_length(handle, 1 << 50)
        _rollback_header(next(root.api.snapshot_chunks(handle, length), b""))
        _publish_verified_switch_lldp(site, (
            request.device_id, request.address_id, request.source_id, request.generation_id,
            stamp, approval.receipt_sha256, neighbors,
        ))
        return len(rows)
