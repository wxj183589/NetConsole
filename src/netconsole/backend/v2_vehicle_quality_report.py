"""Generate an exact vehicle probe report in caller-owned V2 staging."""

from contextlib import ExitStack, closing
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from hashlib import sha256
import json
from pathlib import Path
import re

from netconsole.application.rail_transit.v2_persistent_history_index import _require_enrolled_history_target
from netconsole.backend.v2_persistent_vehicle_history import (
    _assignment_status,
    _read_assignment,
    _read_fact,
    _read_overlapping_assignments,
)
from netconsole.core.v2_history_index_scope import HistoryIndexSelection, history_epoch_millis, history_utc_millis
from netconsole.core.v2_integer_identity import require_id
from netconsole.repositories.v2_persistent_history_index import HistoryIndexItem, _read_page
from netconsole.services.export.export_job import CancelCallback, check_export_cancelled


_DAY_MS = 86_400_000
_REPORT_MAX_ROWS = 10_000
_REPORT_MAX_BYTES = 16 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class _ProbeSnapshot:
    scope: HistoryIndexSelection
    assignments: tuple[dict, ...]
    observations: tuple[HistoryIndexItem, ...]
    frozen_at: str


def _freeze_history(site, *, vehicle_id, assignment_id, kind, received_from, received_before, expected_assignment):
    # Freeze the bounded metadata set before any Raw I/O. New inserts cannot
    # appear behind a cursor once evidence verification has started.
    with site.transaction_guard():
        assignment = _read_assignment(site, vehicle_id=vehicle_id, assignment_id=assignment_id)
        if assignment is None:
            raise ValueError("精确车辆地址分配不可用")
        if expected_assignment is not None and any(assignment[key] != value for key, value in expected_assignment.items()):
            raise ValueError("车辆地址分配已变化，请重新选择")
        start = max(received_from, assignment["effective_from"])
        before = min(received_before, assignment["effective_until"] or received_before)
        if start >= before:
            raise ValueError("查询时间与车辆地址分配的有效时段没有交集")
        device_id, address_id, role = (assignment[key] for key in ("device_id", "address_id", "role"))
        scope = HistoryIndexSelection(kind, device_id, address_id, role, start, before)
        _require_enrolled_history_target(site, device_id, address_id, role)
        assignments = _read_overlapping_assignments(
            site, device_id=device_id, address_id=address_id, role=role, received_from=start, received_before=before,
        )
        with closing(site._open("history")) as db:
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("BEGIN")
            observations, more = _read_page(db, site.site_id, scope, None, _REPORT_MAX_ROWS)
        if more:
            raise ValueError(f"车辆质量导出超过 {_REPORT_MAX_ROWS} 条观测，请缩小时间范围")
        if not site.active():
            raise PermissionError("Vehicle History approval ended during snapshot read")
        frozen_at = datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        return _ProbeSnapshot(scope, assignments, observations, frozen_at)


def _history_rows(site, root, snapshot, *, vehicle_id, should_cancel):
    quick_ping_cache = {} if snapshot.scope.kind == "QUICK_PING" else None
    for item in snapshot.observations:
        check_export_cancelled(should_cancel)
        with ExitStack() as held:
            if quick_ping_cache is None:
                fact = _read_fact(site, root, held, item, kind=snapshot.scope.kind)
            else:
                fact = _read_fact(
                    site, root, held, item, kind=snapshot.scope.kind, quick_ping_cache=quick_ping_cache,
                )
        location = _assignment_status(
            snapshot.assignments, vehicle_id=vehicle_id, device_id=item.device_id,
            address_id=item.address_id, role=item.role, received_at=item.received_utc,
        )
        yield item, location, fact


def prepare_vehicle_quality_snapshot(
    runtime, snapshot_path: Path, *, vehicle_id: int, assignment_id: int, kind: str,
    received_from: str, received_before: str, expected_assignment: dict | None = None,
    should_cancel: CancelCallback | None = None,
) -> str:
    """Write verified observations in private staging for the separate Export Worker."""
    require_id(vehicle_id)
    require_id(assignment_id)
    start, before = history_utc_millis(received_from), history_utc_millis(received_before)
    if kind == "CROSS_SOURCE":
        from netconsole.backend.v2_cross_source_vehicle_quality import prepare_cross_source_snapshot
        return prepare_cross_source_snapshot(
            runtime, snapshot_path, vehicle_id=vehicle_id, assignment_id=assignment_id,
            received_from=start, received_before=before, expected_assignment=expected_assignment,
            should_cancel=should_cancel,
        )
    if (
        kind not in ("QUICK_PING", "HEARTBEAT") or (start, before) != (received_from, received_before)
        or not 0 < history_epoch_millis(before) - history_epoch_millis(start) <= 31 * _DAY_MS
    ):
        raise ValueError("exact probe kind and bounded half-open UTC Vehicle History range required")
    if not snapshot_path.is_absolute():
        raise ValueError("Vehicle History snapshot path must be absolute")

    site_id = require_id(runtime.enrollment.site_id)
    if re.fullmatch(r"[0-9a-f]{32}", runtime.launch_id) is None:
        raise PermissionError("Vehicle History report needs the exact active Catalog launch")
    selection = dict(site_id=site_id, launch_id=runtime.launch_id, vehicle_id=vehicle_id, assignment_id=assignment_id,
                     kind=kind, received_from=start, received_before=before)
    with runtime.hold_site() as (site, root, _):
        if site.site_id != site_id:
            raise PermissionError("Vehicle History site does not match report admission")
        check_export_cancelled(should_cancel)
        snapshot = _freeze_history(site, vehicle_id=vehicle_id, assignment_id=assignment_id, kind=kind,
                                   received_from=start, received_before=before, expected_assignment=expected_assignment)
        window = dict(received_from=snapshot.scope.received_from, received_before=snapshot.scope.received_before,
                      frozen_at=snapshot.frozen_at)
        rows = [(asdict(item), location, fact) for item, location, fact in
                _history_rows(site, root, snapshot, vehicle_id=vehicle_id, should_cancel=should_cancel)]
        payload = json.dumps({"selection": selection, "window": window, "rows": rows},
                             ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
        if len(payload) > _REPORT_MAX_BYTES:
            raise ValueError("车辆质量证据超过 16 MiB，请缩小时间范围")
        check_export_cancelled(should_cancel)
        created = False
        try:
            with snapshot_path.open("xb") as output:
                created = True
                output.write(payload)
            check_export_cancelled(should_cancel)
            if not site.active():
                raise PermissionError("Vehicle History approval ended before staging completed")
        except BaseException:
            if created:
                snapshot_path.unlink(missing_ok=True)
            raise
    return sha256(payload).hexdigest()
