"""Projection of independently witnessed native MR command Raw into History.

No command dispatch or grant issuance is provided here: the existing trusted
Host must independently pin the exact endpoint, task and completed Raw pair.
"""

from contextlib import ExitStack, contextmanager
from dataclasses import asdict, dataclass
from hashlib import sha256
from ipaddress import ip_address
import json
import re

from netconsole.application.rail_transit.v2_integer_persistent_collector_lease import (
    ApprovedV2CollectorReservation, _reserve_persistent_v2_collector,
)
from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object
from netconsole.core.runtime_environment import runtime_mode
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.v2_integer_identity import require_id
from netconsole.repositories.v2_persistent_catalog import _no_live_journals, _rollback_header
from netconsole.repositories.v2_persistent_collection_tasks import (
    bind_existing_collection_task, read_collection_history_task, transition_collection_task,
)
from netconsole.repositories.v2_persistent_mr_mesh_link import (
    IntegerMrMeshTarget, commit_terminal_mr_mesh_observations, current_mr_mesh_scope, index_closed_mr_mesh_raw_only,
    read_mr_mesh_observations,
)
from netconsole.repositories.v2_persistent_mr_channel_busy import commit_channel_busy_observations
from netconsole.services.online_mr.v2_native_mesh_projection import MR_MESH_COMMAND, MAX_MR_MESH_RAW, parse_native_mr_mesh_rows
from netconsole.services.online_mr.v2_native_mr_radio_statistics import (
    MR_RADIO_SCOPED_OPERATIONS, MR_RADIO_STATISTICS, native_mr_radio_statistics_command, parse_native_mr_radio_statistics,
)
from netconsole.storage.v2_persistent_bootstrap import pin_persistent_windows_root

from netconsole.services.online_mr.v2_native_switch_history_projection import MR_SWITCH_HISTORY_COMMAND, parse_native_mr_switch_history

_RECEIPT_LIMIT = 4096


def mr_command_contract(operation, radio=None):
    if operation == "MR_MESH_LINK":
        return "mr_mesh_link", "mr-mesh-link-command", MR_MESH_COMMAND, parse_native_mr_mesh_rows
    if operation == "MR_MESH_SWITCH_HISTORY":
        return "mr_mesh_switch_history", "mr-mesh-switch-history-command", MR_SWITCH_HISTORY_COMMAND, parse_native_mr_switch_history
    if operation == "MR_CHANNEL_BUSY":
        from netconsole.services.online_mr.v2_native_channel_busy_projection import parse_native_channel_busy_rows
        if type(radio) is not int or radio not in (1, 2, 3):
            raise ValueError("native Channel Busy requires exact radio scope")
        return "mr_channel_busy", "mr-channel-busy-command", f"display ar5drv {radio} channelbusy", parse_native_channel_busy_rows
    if operation == MR_RADIO_STATISTICS:
        return ("mr_radio_statistics", "mr-radio-statistics-command", native_mr_radio_statistics_command(radio),
                parse_native_mr_radio_statistics)
    raise ValueError("unsupported native MR command")


@dataclass(frozen=True, slots=True)
class ApprovedMrMeshRawSlot:
    reservation: ApprovedV2CollectorReservation
    target: IntegerMrMeshTarget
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
    operation: str = "MR_MESH_LINK"
    radio: int | None = None

    def __post_init__(self):
        mr_command_contract(self.operation, self.radio)
        if self.operation not in MR_RADIO_SCOPED_OPERATIONS and self.radio is not None:
            raise ValueError("radio scope is only accepted by radio-scoped native MR commands")
        identities = (self.static_file_id, self.tasks_file_id, self.history_file_id, self.directory_id,
                      self.raw_file_id, self.receipt_file_id)
        if (type(self.reservation) is not ApprovedV2CollectorReservation or type(self.target) is not IntegerMrMeshTarget
            or self.target.site_id != self.reservation.enrollment.site_id or type(self.address) is not str
            or "%" in self.address or len(set(identities)) != len(identities)
            or any(type(value) is not str or not re.fullmatch("[0-9a-f]{32}", value) for value in identities)
            or self.reservation.guard_file_id in identities):
            raise ValueError("MR Mesh-Link requires exact independent native scope and file identities")
        endpoint = ip_address(self.address)
        if str(endpoint) != self.address or endpoint.is_unspecified or endpoint.is_multicast or self.address == "255.255.255.255":
            raise ValueError("MR Mesh-Link requires an approved usable canonical address")
        for value in (self.task_id, self.session_id, self.sequence):
            require_id(value)


@dataclass(frozen=True, slots=True)
class ApprovedMrMeshProjection:
    slot: ApprovedMrMeshRawSlot
    receipt_sha256: str
    received_ns: int | None = None

    def __post_init__(self):
        if (type(self.slot) is not ApprovedMrMeshRawSlot or type(self.receipt_sha256) is not str
            or not re.fullmatch("[0-9a-f]{64}", self.receipt_sha256)):
            raise ValueError("MR Mesh-Link independently retained receipt witness required")
        if self.received_ns is not None:
            require_id(self.received_ns)


def canonical_mr_mesh_receipt(slot: ApprovedMrMeshRawSlot, payload: bytes, received_ns: int) -> bytes:
    """Exact wire contract for a future approved producer, not a receipt issuer."""
    if type(slot) is not ApprovedMrMeshRawSlot or type(payload) is not bytes or not 1 <= len(payload) <= MAX_MR_MESH_RAW:
        raise ValueError("MR Mesh-Link bounded command output required")
    _, kind, command, _ = mr_command_contract(slot.operation, slot.radio)
    return json.dumps({
        "kind": kind, "schema": 1, "target": asdict(slot.target),
        "address": slot.address, "task_id": slot.task_id, "session_id": slot.session_id, "sequence": slot.sequence,
        "command": command, "received_ns": require_id(received_ns),
        "size": len(payload), "raw_sha256": sha256(payload).hexdigest(),
    }, sort_keys=True, separators=(",", ":")).encode("ascii")


def _pin_approved_mr_raw_pair(site, root, held, slot):
    domain_name, _, _, _ = mr_command_contract(slot.operation, slot.radio)
    raw_layer = site.directory / "raw"
    domain = raw_layer / domain_name
    folder = domain / f"session-{slot.session_id}"
    _pin_raw_object(root, raw_layer, held, directory=True)
    _pin_raw_object(root, domain, held, directory=True)
    _, directory_id = _pin_raw_object(root, folder, held, directory=True)
    raw, raw_id = _pin_raw_object(root, folder / f"{slot.sequence}.raw", held)
    receipt, receipt_id = _pin_raw_object(root, folder / f"{slot.sequence}.receipt", held)
    if (directory_id, raw_id, receipt_id) != (slot.directory_id, slot.raw_file_id, slot.receipt_file_id):
        raise PermissionError("MR Mesh-Link Raw directory or files differ from approved identities")
    return raw, receipt


@contextmanager
def _held_verified_mr_raw(approval, *, publish, allow_raw_only):
    if runtime_mode() is not RuntimeMode.DESKTOP or type(approval) is not ApprovedMrMeshProjection:
        raise PermissionError("MR Mesh-Link requires an independently approved exact Desktop Raw receipt")
    slot = approval.slot
    enrollment = slot.reservation.enrollment
    with (
        _reserve_persistent_v2_collector(slot.reservation, approved_static_file_id=slot.static_file_id,
                                         approved_tasks_file_id=slot.tasks_file_id) as site,
        pin_persistent_windows_root(enrollment.root) as root,
        ExitStack() as held,
    ):
        address, task_state = current_mr_mesh_scope(
            site, slot.target, slot.task_id, slot.session_id, allow_raw_only=allow_raw_only, operation=slot.operation,
        )
        if address != slot.address or (root.volume_id, root.file_id) != (
            enrollment.approved_root_volume_id, enrollment.approved_root_file_id,
        ):
            raise PermissionError("MR Mesh-Link approved root or management address changed")
        raw, receipt_handle = _pin_approved_mr_raw_pair(site, root, held, slot)
        payload = root.api.read_snapshot(raw, root.api.snapshot_length(raw, MAX_MR_MESH_RAW))
        receipt = root.api.read_snapshot(receipt_handle, root.api.snapshot_length(receipt_handle, _RECEIPT_LIMIT))
        if not payload or sha256(receipt).hexdigest() != approval.receipt_sha256:
            raise ValueError("MR Mesh-Link Raw receipt empty or changed")
        fields = json.loads(receipt)
        received = require_id(fields.get("received_ns") if type(fields) is dict else None)
        if ((approval.received_ns is not None and approval.received_ns != received)
            or receipt != canonical_mr_mesh_receipt(slot, payload, received)):
            raise ValueError("MR Mesh-Link Raw bytes or exact task/session/command receipt changed")
        history = site.directory / "history.sqlite3"
        write = publish and task_state in {"DISPATCH_CLAIMED", "RUNNING", "RAW_ONLY"}
        handle, identity = root.api.open_checked(history, held, directory=False, read_control=True,
                                                 pinned_index=write or site.runtime_shared, snapshot_reader=not write and not site.runtime_shared)
        root.acl.check(handle, protected=False)
        if f"{int(identity.volume):016x}" != root.volume_id or bytes(identity.file_id).hex() != slot.history_file_id:
            raise PermissionError("MR Mesh-Link native History differs from approval")
        with site.transaction_guard():
            _no_live_journals(history)
            _rollback_header(next(root.api.snapshot_chunks(handle, root.api.snapshot_length(handle, 1 << 50)), b""))
        yield site, payload, received, task_state


@contextmanager
def _held_verified_mr_observations(approval, *, publish, allow_raw_only=False):
    with _held_verified_mr_raw(approval, publish=publish, allow_raw_only=allow_raw_only) as (
        site, payload, received, task_state,
    ):
        slot = approval.slot
        _, _, _, parse = mr_command_contract(slot.operation, slot.radio)
        # Only complete one-command table observations are accepted. The
        # captured command has no device clock field; no calendar or time zone
        # is inferred from received_ns and the parser never produces radio=1.
        try:
            if slot.operation == "MR_CHANNEL_BUSY":
                rows = tuple((
                    slot.session_id, slot.sequence, ordinal, slot.target.device_id, slot.target.address_id,
                    slot.target.source.source_id, slot.target.source.generation_id, received, row.radio, row.row_index,
                    row.device_time, row.ctl_busy, row.tx_busy, row.rx_busy, row.ext_busy, row.ctl_channel,
                    row.channel_band, row.bandwidth_mhz, row.record_interval_seconds, approval.receipt_sha256,
                ) for ordinal, row in enumerate(parse(payload, radio=slot.radio), 1))
            else:
                rows = tuple((
                    slot.session_id, slot.sequence, ordinal, slot.target.device_id, slot.target.address_id,
                    slot.target.source.source_id, slot.target.source.generation_id, received,
                    *record, approval.receipt_sha256,
                ) for ordinal, record in enumerate(
                    parse(payload, radio=slot.radio) if slot.operation == MR_RADIO_STATISTICS else parse(payload), 1,
                ))
        except ValueError:
            if slot.operation != "MR_CHANNEL_BUSY":
                raise
            rows = ()
        yield site, rows, task_state


def project_mr_mesh(approval: ApprovedMrMeshProjection, *, finalize_closed_task: bool = False) -> int:
    """Publish exact positive observations, or verify immutable completed-task retry."""
    with _held_verified_mr_observations(approval, publish=True) as (site, rows, state):
        slot = approval.slot
        admission = bind_existing_collection_task(
            site, task_id=slot.task_id, session_id=slot.session_id, operation=slot.operation,
            source_id=slot.target.source.source_id, generation_id=slot.target.source.generation_id,
            device_id=slot.target.device_id, address_id=slot.target.address_id, role=slot.target.role,
        )
        if slot.operation == "MR_CHANNEL_BUSY" and not rows:
            index_closed_mr_mesh_raw_only(
                site, admission, sequence=slot.sequence, observed_at_ns=require_id(approval.received_ns),
                raw_receipt_sha256=approval.receipt_sha256, raw_file_id=slot.raw_file_id,
                receipt_file_id=slot.receipt_file_id,
                error_code="CHANNEL_BUSY_RESPONSE_UNRECOGNIZED",
            )
            return 0
        if slot.operation == "MR_CHANNEL_BUSY":
            return commit_channel_busy_observations(
                site, admission, rows, raw_receipt_sha256=approval.receipt_sha256,
                raw_file_id=slot.raw_file_id, receipt_file_id=slot.receipt_file_id, sequence=slot.sequence,
            )
        if finalize_closed_task:
            if state == "COMPLETED":
                _require_indexed_mr_recovery(site, approval, rows, state)
                return len(read_mr_mesh_observations(site, rows, operation=slot.operation))
            return commit_terminal_mr_mesh_observations(
                site, admission, rows, raw_receipt_sha256=approval.receipt_sha256,
                raw_file_id=slot.raw_file_id, receipt_file_id=slot.receipt_file_id,
                include_dynamic=slot.operation == "MR_MESH_LINK",
            )
        if state == "COMPLETED":
            _require_indexed_mr_recovery(site, approval, rows, state)
            read_mr_mesh_observations(site, rows, operation=slot.operation)
            return len(rows)
        if state == "DISPATCH_CLAIMED":
            transition_collection_task(site, admission, expected="DISPATCH_CLAIMED", state="RUNNING")
        return commit_terminal_mr_mesh_observations(
            site, admission, rows, raw_receipt_sha256=approval.receipt_sha256,
            raw_file_id=slot.raw_file_id, receipt_file_id=slot.receipt_file_id,
            include_dynamic=slot.operation == "MR_MESH_LINK",
        )


def read_mr_mesh(approval: ApprovedMrMeshProjection):
    """Read exact verified, committed command observations without scanning other runs."""
    with _held_verified_mr_observations(approval, publish=False) as (site, rows, _state):
        if approval.slot.operation == "MR_CHANNEL_BUSY":
            from netconsole.repositories.v2_persistent_mr_channel_busy import read_channel_busy_observations
            return read_channel_busy_observations(site, rows)
        return read_mr_mesh_observations(site, rows, operation=approval.slot.operation)



def retry_closed_mr_mesh_index(approval: ApprovedMrMeshProjection, *, operation: str, error_code: str) -> None:
    """Reverify the original command and seal its pending Raw index only."""
    with _held_verified_mr_raw(approval, publish=True, allow_raw_only=True) as (site, _, _, _):
        slot = approval.slot
        admission = bind_existing_collection_task(
            site, task_id=slot.task_id, session_id=slot.session_id, operation=operation,
            source_id=slot.target.source.source_id, generation_id=slot.target.source.generation_id,
            device_id=slot.target.device_id, address_id=slot.target.address_id, role=slot.target.role,
        )
        index_closed_mr_mesh_raw_only(
            site, admission, sequence=slot.sequence, observed_at_ns=require_id(approval.received_ns),
            raw_receipt_sha256=approval.receipt_sha256, raw_file_id=slot.raw_file_id,
            receipt_file_id=slot.receipt_file_id, error_code=error_code,
        )


def _require_indexed_mr_recovery(site, approval, rows, state):
    slot = approval.slot
    target = slot.target
    key = target.source
    if state not in {"RAW_ONLY", "COMPLETED"}:
        raise PermissionError("MR Mesh-Link recovery requires an exact prior terminal task")
    item = read_collection_history_task(site, slot.task_id)
    expected = (
        slot.task_id, slot.session_id, target.site_id, slot.operation, key.source_id, key.generation_id,
        target.device_id, target.address_id, target.role, rows[0][7], approval.receipt_sha256,
        slot.raw_file_id, slot.receipt_file_id, f"{mr_command_contract(slot.operation, slot.radio)[0]}/session-{slot.session_id}/{slot.sequence}.raw",
    )
    if item is None or (
        item.task_id, item.session_id, item.site_id, item.operation, item.source_id, item.generation_id,
        item.device_id, item.address_id, item.role, item.observed_at_ns, item.raw_receipt_sha256,
        item.raw_file_id, item.receipt_file_id, item.raw_locator,
    ) != expected or (item.outcome, item.fact_count) != (
        ("RAW_ONLY", None) if state == "RAW_ONLY" else ("OBSERVED", len(rows))
    ):
        raise PermissionError("MR Mesh-Link recovery differs from the committed exact Raw History index")


def preview_mr_mesh_raw_only(approval: ApprovedMrMeshProjection) -> tuple[str, int]:
    """Verify prior Raw/index under independent pins, no publication or task change."""
    with _held_verified_mr_observations(approval, publish=False, allow_raw_only=True) as (site, rows, state):
        _require_indexed_mr_recovery(site, approval, rows, state)
        if state == "COMPLETED":
            read_mr_mesh_observations(site, rows, operation=approval.slot.operation)
        return state, len(rows)


def promote_mr_mesh_raw_only(approval: ApprovedMrMeshProjection) -> int:
    """Recover exact retained MR Raw into Facts, never reissue a capture.

    The independently approved slot and receipt must match the committed prior
    RAW_ONLY index, including precise receive time and file identities. A
    partially completed prior attempt may verify identical observations and
    finish the existing Tasks/History transaction; no alternate IDs are made.
    """
    with _held_verified_mr_observations(approval, publish=True, allow_raw_only=True) as (site, rows, state):
        _require_indexed_mr_recovery(site, approval, rows, state)
        slot = approval.slot
        if state == "COMPLETED":
            return len(read_mr_mesh_observations(site, rows, operation=approval.slot.operation))
        admission = bind_existing_collection_task(
            site, task_id=slot.task_id, session_id=slot.session_id, operation=slot.operation,
            source_id=slot.target.source.source_id, generation_id=slot.target.source.generation_id,
            device_id=slot.target.device_id, address_id=slot.target.address_id, role=slot.target.role,
        )
        return commit_terminal_mr_mesh_observations(
            site, admission, rows, raw_receipt_sha256=approval.receipt_sha256,
            raw_file_id=slot.raw_file_id, receipt_file_id=slot.receipt_file_id, recovering_raw_only=True,
            include_dynamic=slot.operation == "MR_MESH_LINK",
        )
