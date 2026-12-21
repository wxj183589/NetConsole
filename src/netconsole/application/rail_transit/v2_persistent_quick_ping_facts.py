"""Controlled completed-success projection. No production caller or schema initialization."""

from contextlib import ExitStack
from dataclasses import dataclass
from hashlib import sha256
from ipaddress import ip_address
import json
from math import isfinite
import re

from netconsole.application.rail_transit.v2_integer_persistent_collector_lease import (
    TrustedQuickPingDispatchApproval, _reserve_persistent_v2_collector,
)
from netconsole.application.rail_transit.v2_persistent_quick_ping_raw import (
    PersistentQuickPingRawReceipt, TrustedQuickPingRawSlot, _cold_verified_slot,
)
from netconsole.application.rail_transit.v2_persistent_quick_ping_runner import (
    BoundedQuickPingRawRun, _owner_confirmed_zero_exit,
)
from netconsole.repositories.v2_persistent_catalog import _no_live_journals, _rollback_header
from netconsole.repositories.v2_persistent_quick_ping_admission import _require_claimed_raw_scope
from netconsole.repositories.v2_persistent_quick_ping_facts import _mark_quick_ping_complete, _publish_verified_facts
from netconsole.storage.v2_persistent_bootstrap import pin_persistent_windows_root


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


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Quick Ping parsed output contains duplicate fields")
        result[key] = value
    return result


def _facts_rows(approval, run, records) -> tuple[tuple, ...]:
    claim = run.claim
    a, target = claim.admitted, claim.approved_target
    # Order and every receipt hash (including diagnostics and summary) are
    # preserved in provenance, but only actual response frames become Facts.
    run_digest = sha256("".join(item.receipt_sha256 for item in run.receipts).encode("ascii")).hexdigest()
    frames = []
    summary = False
    for (payload, stamp, _timeout), receipt in zip(records, run.receipts, strict=True):
        if not payload.lstrip().startswith(b"{"):
            continue
        data = json.loads(payload, object_pairs_hook=_unique)
        if type(data) is not dict:
            raise ValueError("invalid Quick Ping JSON output")
        if "resp" in data:
            sample = data["resp"]
            if (
                summary or data.keys() != {"resp"} or type(sample) is not dict
                or sample.get("host") != claim.address or type(sample.get("seq")) is not int
                or sample["seq"] != len(frames) or type(sample.get("rtt")) not in {float, int}
                or not 0 <= sample["rtt"] <= 60_000 or not isfinite(sample["rtt"])
            ):
                raise ValueError("invalid ordered Quick Ping response")
            frames.append((
                a.session_id, sample["seq"], a.site_id, a.task_id, target.source_id, target.generation_id,
                target.device_id, target.address_id, target.role, stamp, float(sample["rtt"]),
                receipt.receipt_sha256, run_digest, approval.launch_id,
            ))
        elif "summary" in data:
            claimed = data["summary"]
            if (
                summary or data.keys() != {"summary"} or type(claimed) is not dict or len(frames) != 3
                or claimed.get("host") != claim.address or type(claimed.get("xmt")) is not int
                or type(claimed.get("rcv")) is not int or (claimed["xmt"], claimed["rcv"]) != (3, 3)
            ):
                raise ValueError("Quick Ping summary does not confirm all three responses")
            summary = True
        elif "timeout" in data:
            raise ValueError("Quick Ping all-success Facts cannot accept timeout evidence")
    if not summary or len(frames) != 3:
        raise ValueError("Quick Ping Facts requires complete checked response/summary output")
    return tuple(frames)


def publish_completed_quick_ping_facts(
    approval: TrustedQuickPingFactsApproval, run: BoundedQuickPingRawRun, *, current_launch_id: str,
) -> int:
    """Verify complete native run proof, project History, then publish Tasks last."""
    if (
        type(approval) is not TrustedQuickPingFactsApproval or not _owner_confirmed_zero_exit(run)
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
    enrollment = scope.reservation.enrollment
    with (
        _reserve_persistent_v2_collector(scope.reservation, approved_tasks_file_id=scope.tasks_file_id) as site,
        pin_persistent_windows_root(enrollment.root) as root,
        ExitStack() as held,
    ):
        if (root.volume_id, root.file_id) != (enrollment.approved_root_volume_id, enrollment.approved_root_file_id):
            raise ValueError("Quick Ping History root differs from operator receipt")
        _require_claimed_raw_scope(site, run.claim)
        history = site.directory / "history.sqlite3"
        handle, identity = root.api.open_checked(history, held, directory=False, read_control=True, pinned_index=True)
        root.acl.check(handle, protected=False)
        if (
            f"{int(identity.volume):016x}" != root.volume_id
            or bytes(identity.file_id).hex() != approval.history_file_id
            or approval.history_file_id in {scope.tasks_file_id, scope.reservation.guard_file_id}
        ):
            raise ValueError("Quick Ping History differs from independently approved identity")
        _no_live_journals(history)
        length = root.api.snapshot_length(handle, 1 << 50)
        _rollback_header(next(root.api.snapshot_chunks(handle, length), b""))
        records = []
        for index, slot in enumerate(approval.slots):
            expected = run.receipts[index] if index < len(run.receipts) else None
            record = _cold_verified_slot(root, slot, site.directory, held, run.claim, expected)
            if record is not None:
                records.append(record)
        rows = _facts_rows(approval, run, records)
        _publish_verified_facts(site, history, run.claim.admitted.session_id, rows)
        _mark_quick_ping_complete(site, run.claim.admitted.task_id)
        return len(rows)
