"""Durable Product Task and Artifact binding for vehicle quality XLSX."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import closing
from dataclasses import asdict, dataclass
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3
from time import time_ns

from netconsole.core.v2_history_index_scope import history_epoch_millis, history_utc_millis
from netconsole.core.v2_integer_identity import require_id
from netconsole.repositories.v2_config_snapshot_schema import _digest, _integrity, _verify_stopped_backup
from netconsole.repositories.v2_integer_foundation import _STORES, _verify_exact_table, _verify_vehicle_assignment_schema
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.repositories.v2_persistent_collection_tasks import _require_collection_domains, _tasks_transaction

_TASK_TYPE = "VEHICLE_QUALITY_XLSX"
_OWNER = "VEHICLE_QUALITY_REPORT"
_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
_NAME = "车辆通信质量报告.xlsx"
_HEX32 = re.compile(r"[0-9a-f]{32}", re.ASCII)
_HEX64 = re.compile(r"[0-9a-f]{64}", re.ASCII)
_MAX_BYTES = 16 * 1024 * 1024
_MAX_ROWS = 10_000
_TRANSITIONS = {
    ("ADMITTED", "RUNNING"), ("ADMITTED", "FAILED"), ("ADMITTED", "CANCELLED"),
    ("RUNNING", "FAILED"), ("RUNNING", "CANCEL_REQUESTED"), ("RUNNING", "DRAIN_UNCONFIRMED"),
    ("CANCEL_REQUESTED", "CANCELLED"), ("CANCEL_REQUESTED", "DRAIN_UNCONFIRMED"),
}
_STATES = {state for pair in _TRANSITIONS for state in pair} | {"COMPLETED"}
_TASKS_DDL = _STORES["tasks"].partition(";")[0]

_EXPORT_TASK_DDL = """CREATE TABLE product_export_tasks (
    task_id INTEGER PRIMARY KEY REFERENCES tasks(task_id),
    site_id INTEGER NOT NULL CHECK(site_id > 0),
    owner TEXT NOT NULL CHECK(owner='VEHICLE_QUALITY_REPORT'),
    task_type TEXT NOT NULL CHECK(task_type='VEHICLE_QUALITY_XLSX'),
    origin_launch_id TEXT NOT NULL CHECK(length(origin_launch_id)=32),
    request_key TEXT NOT NULL CHECK(length(request_key)=32),
    request_json TEXT NOT NULL CHECK(length(request_json) BETWEEN 2 AND 4096),
    state TEXT NOT NULL CHECK(state IN ('ADMITTED','RUNNING','CANCEL_REQUESTED','COMPLETED',
        'FAILED','CANCELLED','DRAIN_UNCONFIRMED')),
    artifact_id INTEGER UNIQUE CHECK(artifact_id IS NULL OR artifact_id > 0),
    display_name TEXT,
    media_type TEXT,
    relative_path TEXT,
    size_bytes INTEGER CHECK(size_bytes BETWEEN 1 AND 16777216),
    sha256 TEXT,
    row_count INTEGER CHECK(row_count BETWEEN 0 AND 10000),
    created_at_ns INTEGER NOT NULL CHECK(created_at_ns > 0),
    updated_at_ns INTEGER NOT NULL CHECK(updated_at_ns >= created_at_ns),
    UNIQUE(origin_launch_id,request_key),
    CHECK((state='COMPLETED' AND artifact_id IS NOT NULL AND artifact_id=task_id
        AND display_name IS NOT NULL AND display_name='车辆通信质量报告.xlsx'
        AND media_type IS NOT NULL AND media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
        AND relative_path IS NOT NULL AND relative_path='artifacts/vehicle-quality/' || task_id || '.xlsx'
        AND size_bytes IS NOT NULL AND sha256 IS NOT NULL AND length(sha256)=64 AND row_count IS NOT NULL)
       OR (state<>'COMPLETED' AND artifact_id IS NULL AND display_name IS NULL AND media_type IS NULL
        AND relative_path IS NULL AND size_bytes IS NULL AND sha256 IS NULL AND row_count IS NULL))
) STRICT"""


@dataclass(frozen=True, slots=True)
class VehicleQualityExportRequest:
    vehicle_id: int
    assignment_id: int
    device_id: int
    address_id: int
    role: str
    effective_from: str
    effective_until: str | None
    kind: str
    received_from: str
    received_before: str

    def __post_init__(self) -> None:
        for value in (self.vehicle_id, self.assignment_id, self.device_id, self.address_id):
            require_id(value)
        if type(self.role) is not str or self.role not in {"PRIMARY", "BACKUP"}:
            raise ValueError("exact vehicle assignment role required")
        if type(self.kind) is not str or self.kind not in {"QUICK_PING", "HEARTBEAT", "CROSS_SOURCE"}:
            raise ValueError("exact vehicle quality report kind required")
        for value in (self.effective_from, self.received_from, self.received_before):
            if history_utc_millis(value) != value:
                raise ValueError("vehicle quality request times must be canonical UTC milliseconds")
        if self.effective_until is not None and history_utc_millis(self.effective_until) != self.effective_until:
            raise ValueError("vehicle assignment end must be canonical UTC milliseconds")
        if self.effective_until is not None and self.effective_until <= self.effective_from:
            raise ValueError("vehicle assignment interval must be non-empty")
        span = history_epoch_millis(self.received_before) - history_epoch_millis(self.received_from)
        if not 0 < span <= 31 * 86_400_000:
            raise ValueError("vehicle quality receive window must be at most 31 days")
        if (self.received_before <= self.effective_from
                or self.effective_until is not None and self.effective_until <= self.received_from):
            raise ValueError("vehicle quality receive window does not overlap the assignment")


@dataclass(frozen=True, slots=True)
class VehicleQualityArtifact:
    task_id: int
    artifact_id: int
    display_name: str
    media_type: str
    relative_path: str
    size_bytes: int
    sha256: str
    row_count: int


@dataclass(frozen=True, slots=True)
class VehicleQualityExportTask:
    task_id: int
    site_id: int
    owner: str
    task_type: str
    origin_launch_id: str
    request: VehicleQualityExportRequest
    state: str
    created_at_ns: int
    updated_at_ns: int
    artifact: VehicleQualityArtifact | None


def _request_json(request: VehicleQualityExportRequest) -> str:
    return json.dumps(asdict(request), sort_keys=True, separators=(",", ":"))


def _check_product_export_tasks_schema(db: sqlite3.Connection, *, create: bool = False) -> bool:
    _verify_exact_table(db, "tasks", _TASKS_DDL, "Product base Tasks")
    objects = db.execute(
        "SELECT type,name FROM sqlite_schema WHERE name='product_export_tasks' "
        "OR (tbl_name='product_export_tasks' AND sql IS NOT NULL)",
    ).fetchall()
    if not objects:
        if not create:
            return False
        db.execute(_EXPORT_TASK_DDL)
    elif objects != [("table", "product_export_tasks")]:
        raise ValueError("Product Export Tasks has an unsupported schema object")
    _verify_exact_table(db, "product_export_tasks", _EXPORT_TASK_DDL, "Product Export Tasks")
    return True


def vehicle_quality_export_schema_ready(site: _ReadOnlySite) -> bool:
    _require_collection_domains(site, "tasks")
    with site.transaction_guard(), closing(site._open("tasks")) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("BEGIN")
        ready = _check_product_export_tasks_schema(db)
        if not site.active():
            raise ValueError("Product Tasks lease ended during schema check")
    return ready


def upgrade_stopped_vehicle_quality_export_schema(
    site: _ReadOnlySite, *, backup_root: Path, recheck_stopped: Callable[[], bool],
) -> None:
    """Install the additive extension after verified stopped-site backup."""
    _require_collection_domains(site, "tasks")
    if site.runtime_shared or not callable(recheck_stopped) or recheck_stopped() is not True:
        raise PermissionError("stopped Product Export Tasks schema maintenance required")
    path = site.directory / "tasks.sqlite3"
    backup = backup_root / path.name
    _verify_stopped_backup(path, backup)
    with _tasks_transaction(site) as db:
        if _digest(path) != _digest(backup):
            raise PermissionError("stopped Product Tasks source changed")
        _check_product_export_tasks_schema(db, create=True)
        _integrity(db, "main")
        if recheck_stopped() is not True:
            raise PermissionError("stopped Product Tasks maintenance pin changed before commit")
    if not vehicle_quality_export_schema_ready(site):
        raise ValueError("Product Export Tasks schema readback failed")


def _verify_frozen_assignment(site: _ReadOnlySite, request: VehicleQualityExportRequest) -> None:
    with closing(site._open("static")) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        if db.execute(
            "SELECT 1 FROM sqlite_schema WHERE type='table' AND name='vehicle_device_address_assignments'",
        ).fetchone() is None:
            raise ValueError("Vehicle address assignment schema is unavailable")
        _verify_vehicle_assignment_schema(db)
        rows = db.execute(
            "SELECT assignment_id,vehicle_id,device_id,address_id,role,effective_from,effective_until "
            "FROM vehicle_device_address_assignments WHERE assignment_id=? AND vehicle_id=? LIMIT 2",
            (request.assignment_id, request.vehicle_id),
        ).fetchall()
    expected = (request.assignment_id, request.vehicle_id, request.device_id, request.address_id,
                request.role, request.effective_from, request.effective_until)
    if rows != [expected]:
        raise ValueError("Vehicle quality request differs from the exact Static assignment")


def _validate_token(value: str, label: str) -> None:
    if type(value) is not str or _HEX32.fullmatch(value) is None:
        raise ValueError(f"exact Product {label} required")


def _select_task(db: sqlite3.Connection, site_id: int, task_id: int) -> VehicleQualityExportTask | None:
    row = db.execute(
        "SELECT e.site_id,e.owner,e.task_type,e.origin_launch_id,e.request_key,e.request_json,e.state,"
        "e.created_at_ns,e.updated_at_ns,e.artifact_id,e.display_name,e.media_type,e.relative_path,"
        "e.size_bytes,e.sha256,e.row_count,t.state,t.parent_task_id "
        "FROM product_export_tasks e LEFT JOIN tasks t USING(task_id) WHERE e.task_id=?", (task_id,),
    ).fetchone()
    if row is None:
        return None
    (stored_site, owner, task_type, origin, request_key, request_json, state, created, updated, artifact_id,
     name, media_type, relative_path, size, digest, count, task_state, parent_id) = row
    if ((stored_site, owner, task_type) != (site_id, _OWNER, _TASK_TYPE)
            or state not in _STATES or task_state != state or parent_id is not None):
        raise ValueError("persisted Product export Task binding differs")
    _validate_token(origin, "origin launch")
    _validate_token(request_key, "request key")
    require_id(created)
    if require_id(updated) < created:
        raise ValueError("persisted Product export timestamps differ")
    request = VehicleQualityExportRequest(**json.loads(request_json))
    if _request_json(request) != request_json:
        raise ValueError("persisted Product export request is not canonical")
    artifact = None
    if state == "COMPLETED":
        if ((artifact_id, name, media_type, relative_path) != (
                task_id, _NAME, _MEDIA_TYPE, vehicle_quality_artifact_locator(task_id))
                or not _valid_receipt(size, digest, count)):
            raise ValueError("persisted Product Artifact metadata differs from its Task")
        artifact = VehicleQualityArtifact(task_id, artifact_id, name, media_type, relative_path, size, digest, count)
    elif any(value is not None for value in (artifact_id, name, media_type, relative_path, size, digest, count)):
        raise ValueError("only completed Product export Tasks may bind an Artifact")
    return VehicleQualityExportTask(task_id, site_id, owner, task_type, origin, request,
                                    state, created, updated, artifact)


def _origin_task(db: sqlite3.Connection, site: _ReadOnlySite, task_id: int, launch_id: str) -> VehicleQualityExportTask:
    if not _check_product_export_tasks_schema(db):
        raise LookupError("Product export Task was not admitted")
    task = _select_task(db, site.site_id, task_id)
    if task is None or task.origin_launch_id != launch_id:
        raise LookupError("Product export Task was not admitted by this launch")
    return task


def create_vehicle_quality_export_task(
    site: _ReadOnlySite, *, launch_id: str, request_key: str, request: VehicleQualityExportRequest,
) -> VehicleQualityExportTask:
    """Freeze one exact Static assignment and allocate a native positive Task ID."""
    _require_collection_domains(site, "static", "tasks")
    _validate_token(launch_id, "launch")
    _validate_token(request_key, "request key")
    if type(request) is not VehicleQualityExportRequest:
        raise ValueError("frozen vehicle quality request required")
    with _tasks_transaction(site) as db:
        if not _check_product_export_tasks_schema(db):
            raise ValueError("Product Export Tasks schema requires explicit maintenance provisioning")
        duplicate = db.execute(
            "SELECT task_id FROM product_export_tasks WHERE origin_launch_id=? AND request_key=?",
            (launch_id, request_key),
        ).fetchone()
        if duplicate is not None:
            prior = _select_task(db, site.site_id, duplicate[0])
            if prior is None or prior.request != request:
                raise ValueError("Product export request key belongs to a different request")
            return prior
        _verify_frozen_assignment(site, request)
        stamp = time_ns()
        task_id = require_id(db.execute("INSERT INTO tasks(state) VALUES ('ADMITTED')").lastrowid)
        db.execute(
            "INSERT INTO product_export_tasks(task_id,site_id,owner,task_type,origin_launch_id,request_key,"
            "request_json,state,created_at_ns,updated_at_ns) VALUES (?,?,?,?,?,?,?,'ADMITTED',?,?)",
            (task_id, site.site_id, _OWNER, _TASK_TYPE, launch_id, request_key, _request_json(request), stamp, stamp),
        )
        return VehicleQualityExportTask(task_id, site.site_id, _OWNER, _TASK_TYPE, launch_id, request,
                                        "ADMITTED", stamp, stamp, None)


def _update_task_state(db: sqlite3.Connection, task_id: int, expected: str, state: str) -> None:
    if db.execute(
        "UPDATE tasks SET state=? WHERE task_id=? AND parent_task_id IS NULL AND state=?", (state, task_id, expected),
    ).rowcount != 1:
        raise ValueError("Product export Task state changed")


def transition_vehicle_quality_export_task(
    site: _ReadOnlySite, task_id: int, *, launch_id: str, expected: str, state: str,
) -> None:
    """Claim execution, record cancel intent, or record a non-publishing outcome."""
    _require_collection_domains(site, "tasks")
    require_id(task_id)
    _validate_token(launch_id, "origin launch")
    if (expected, state) not in _TRANSITIONS:
        raise ValueError("invalid Product export Task transition")
    with _tasks_transaction(site) as db:
        task = _origin_task(db, site, task_id, launch_id)
        if task.state != expected:
            raise ValueError("Product export Task state changed")
        _update_task_state(db, task_id, expected, state)
        db.execute("UPDATE product_export_tasks SET state=?,updated_at_ns=? WHERE task_id=?",
                   (state, max(time_ns(), task.updated_at_ns), task_id))


def vehicle_quality_artifact_locator(task_id: int) -> str:
    return f"artifacts/vehicle-quality/{require_id(task_id)}.xlsx"


def _valid_receipt(size: int, digest: str, count: int) -> bool:
    return (type(size) is int and 0 < size <= _MAX_BYTES and type(digest) is str and _HEX64.fullmatch(digest) is not None
            and type(count) is int and 0 <= count <= _MAX_ROWS)


def publish_vehicle_quality_export_artifact(
    site: _ReadOnlySite, task_id: int, *, launch_id: str, worker_exit_code: int | None,
    relative_path: str, artifact_bytes: bytes, size_bytes: int, sha256_hex: str, row_count: int,
) -> VehicleQualityArtifact:
    """Commit a confirmed worker result and Artifact after verifying its bytes.

    The runtime caller holds the originating launch and obtains the bounded bytes
    from the pinned, Task-owned file at relative_path. It owns file placement and
    must keep that file pinned through commit. The repository owns database state.
    """
    _require_collection_domains(site, "static", "tasks")
    require_id(task_id)
    _validate_token(launch_id, "origin launch")
    if type(worker_exit_code) is not int or worker_exit_code != 0:
        raise ValueError("Product export requires confirmed successful worker exit")
    if type(relative_path) is not str or relative_path != vehicle_quality_artifact_locator(task_id):
        raise ValueError("Product Artifact path differs from the exact Task locator")
    if (not _valid_receipt(size_bytes, sha256_hex, row_count) or type(artifact_bytes) is not bytes
            or len(artifact_bytes) != size_bytes or sha256(artifact_bytes).hexdigest() != sha256_hex):
        raise ValueError("Product Artifact bytes differ from the worker receipt")
    artifact = VehicleQualityArtifact(task_id, task_id, _NAME, _MEDIA_TYPE, relative_path,
                                      size_bytes, sha256_hex, row_count)
    with _tasks_transaction(site) as db:
        task = _origin_task(db, site, task_id, launch_id)
        if task.state == "COMPLETED" and task.artifact == artifact:
            return artifact
        if task.state != "RUNNING":
            raise ValueError("Product export Task cannot publish from its current state")
        _verify_frozen_assignment(site, task.request)
        _update_task_state(db, task_id, "RUNNING", "COMPLETED")
        db.execute(
            "UPDATE product_export_tasks SET state='COMPLETED',artifact_id=?,display_name=?,media_type=?,"
            "relative_path=?,size_bytes=?,sha256=?,row_count=?,updated_at_ns=? WHERE task_id=?",
            (task_id, _NAME, _MEDIA_TYPE, relative_path, size_bytes, sha256_hex, row_count,
             max(time_ns(), task.updated_at_ns), task_id),
        )
    return artifact


def read_vehicle_quality_export_task(site: _ReadOnlySite, task_id: int) -> VehicleQualityExportTask | None:
    """Read the exact Task under a current Catalog lease, including after restart."""
    _require_collection_domains(site, "tasks")
    require_id(task_id)
    with site.transaction_guard(), closing(site._open("tasks")) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("BEGIN")
        task = _select_task(db, site.site_id, task_id) if _check_product_export_tasks_schema(db) else None
        if not site.active():
            raise ValueError("Product Tasks lease ended during export read")
    return task


def read_vehicle_quality_artifact(site: _ReadOnlySite, *, task_id: int, artifact_id: int) -> VehicleQualityArtifact | None:
    """Resolve a completed binding only for the exact Task and Artifact pair."""
    require_id(artifact_id)
    task = read_vehicle_quality_export_task(site, task_id)
    if task is None or task.artifact is None or task.artifact.artifact_id != artifact_id:
        return None
    return task.artifact


def settle_prior_vehicle_quality_exports(site: _ReadOnlySite, launch_id: str) -> None:
    """Fence interrupted exports without replaying jobs or adopting partial files."""
    _require_collection_domains(site, "tasks")
    _validate_token(launch_id, "launch")
    with _tasks_transaction(site) as db:
        if not _check_product_export_tasks_schema(db):
            return
        rows = db.execute(
            "SELECT task_id FROM product_export_tasks WHERE origin_launch_id<>? "
            "AND state IN ('ADMITTED','RUNNING','CANCEL_REQUESTED') ORDER BY task_id LIMIT 2", (launch_id,),
        ).fetchall()
        if len(rows) > 1:
            raise ValueError("multiple unsettled Product export Tasks")
        for (task_id,) in rows:
            task = _select_task(db, site.site_id, task_id)
            target = "FAILED" if task.state == "ADMITTED" else "DRAIN_UNCONFIRMED"
            _update_task_state(db, task_id, task.state, target)
            db.execute("UPDATE product_export_tasks SET state=?,updated_at_ns=? WHERE task_id=?",
                       (target, max(time_ns(), task.updated_at_ns), task_id))


def page_vehicle_quality_export_tasks(site: _ReadOnlySite, *, before_task_id: int | None = None):
    """Read the most recent 20 exports and a stable descending cursor."""
    _require_collection_domains(site, "tasks")
    if before_task_id is not None:
        require_id(before_task_id)
    with site.transaction_guard(), closing(site._open("tasks")) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("BEGIN")
        if not _check_product_export_tasks_schema(db):
            return (), None
        where = "site_id=?" if before_task_id is None else "site_id=? AND task_id<?"
        args = (site.site_id,) if before_task_id is None else (site.site_id, before_task_id)
        keys = db.execute(f"SELECT task_id FROM product_export_tasks WHERE {where} ORDER BY task_id DESC LIMIT 21",
                          args).fetchall()
        items = tuple(_select_task(db, site.site_id, task_id) for (task_id,) in keys[:20])
        if not site.active():
            raise ValueError("Product Tasks lease ended during export read")
        return items, keys[19][0] if len(keys) > 20 else None
