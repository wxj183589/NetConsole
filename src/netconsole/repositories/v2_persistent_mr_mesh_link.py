"""Positive native MR command observations in the existing integer History database."""

from contextlib import closing
import json
from dataclasses import dataclass
import sqlite3

from netconsole.core.v2_integer_identity import SourceDeviceKey, require_id
from netconsole.repositories.v2_integer_foundation import (
    _MR_MESH_LINK_CURRENT_DDL,
    _MR_CHANNEL_BUSY_FACTS_DDL, _MR_MESH_LINK_DDL, _MR_RADIO_STATISTICS_FACTS_DDL, _MR_SWITCH_HISTORY_FACTS_DDL, _SCHEMA_VERSION,
)
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite, _no_live_journals
from netconsole.repositories.v2_persistent_collection_tasks import (
    CollectionAdmission, _commit_collection_finish, _prepare_collection_finish, _require_admission_identity,
    _tasks_history_transaction, _tasks_transaction, _transition_collection_task_in_transaction,
    _verify_collection_schema, read_collection_task,
)


_COLUMNS = ("session_id,sequence,ordinal,device_id,address_id,source_id,generation_id,received_ns,"
            "peer_name,peer_mac,bssid,interface,reported_link_state,reported_rssi,radio_mode,reported_online_time,receipt_sha256")
_READ = f"SELECT {_COLUMNS} FROM mr_mesh_link_observations WHERE session_id=? AND sequence=? ORDER BY ordinal"


@dataclass(frozen=True, slots=True)
class IntegerMrMeshTarget:
    site_id: int
    source: SourceDeviceKey
    device_id: int
    address_id: int
    role: str

    def __post_init__(self):
        for value in (self.site_id, self.device_id, self.address_id):
            require_id(value)
        if type(self.source) is not SourceDeviceKey or type(self.role) is not str or self.role not in {"PRIMARY", "BACKUP"}:
            raise ValueError("MR Mesh-Link requires exact integer MR identity and address role")


def current_mr_mesh_address(site: _ReadOnlySite, target: IntegerMrMeshTarget, *, allow_retired: bool = False,
                            observed_at_ns=None) -> str:
    """Resolve an exact enrolled MR address, including old endpoints for historical readback."""
    from netconsole.repositories.v2_persistent_management_address import management_address_is_closed, management_address_role_at

    if type(site) is not _ReadOnlySite or type(target) is not IntegerMrMeshTarget or not site.active() or target.site_id != site.site_id:
        raise PermissionError("MR Mesh-Link site scope is not active")
    key = target.source
    with site.transaction_guard(), closing(site._open("static")) as db:
        db.execute("BEGIN")
        address = db.execute(
            """SELECT a.address,a.role FROM devices d JOIN management_addresses a ON a.device_id=d.device_id
               WHERE d.device_id=? AND d.kind='mr' AND (d.retired=0 OR ?) AND a.address_id=?
               AND ?=(SELECT max(generation_id) FROM source_generations WHERE source_id=?)
               AND EXISTS(SELECT 1 FROM source_device_bindings b WHERE b.device_id=d.device_id
                          AND b.source_id=? AND b.generation_id=? AND b.local_device_id=?)""",
            (target.device_id, allow_retired, target.address_id, key.generation_id, key.source_id,
             key.source_id, key.generation_id, key.local_device_id),
        ).fetchone()
        if address is None or (not allow_retired and management_address_is_closed(db, target.address_id)):
            raise PermissionError("MR Mesh-Link approved address or source scope changed")
        role = address[1] if observed_at_ns is None else management_address_role_at(db, target.address_id, address[1], observed_at_ns)
        if role != target.role:
            raise PermissionError("MR Mesh-Link approved address or source scope changed")
    return address[0]


def read_exact_mr_mesh_task(site: _ReadOnlySite, target: IntegerMrMeshTarget, task_id: int, session_id: int, *,
                            operation="MR_MESH_LINK", allow_retired: bool = False):
    """Read one exact independently approved MR admission, not the site-wide task list."""
    if operation not in {"MR_MESH_LINK", "MR_MESH_SWITCH_HISTORY", "MR_CHANNEL_BUSY", "MR_RADIO_STATISTICS"}:
        raise ValueError("unsupported exact MR operation")
    require_id(task_id)
    require_id(session_id)
    key = target.source
    with site.transaction_guard(), closing(site._open("tasks")) as db:
        task = db.execute(
            """SELECT t.state FROM tasks t JOIN sessions s ON s.task_id=t.task_id
               JOIN collection_admissions ca ON ca.task_id=t.task_id AND ca.session_id=s.session_id
               WHERE t.task_id=? AND s.session_id=? AND s.source_id=? AND s.generation_id=?
                 AND ca.operation=? AND ca.source_id=s.source_id AND ca.generation_id=s.generation_id
                 AND ca.device_id=? AND ca.address_id=? AND ca.role=?""",
            (task_id, session_id, key.source_id, key.generation_id, operation, target.device_id, target.address_id, target.role),
        ).fetchone()
    if task is None:
        raise PermissionError("MR Mesh-Link approved address, generation or task/session scope changed")
    status = read_collection_task(site, task_id)
    if status is None or (status.session_id, status.operation, status.state) != (session_id, operation, task[0]):
        raise PermissionError("MR Mesh-Link task readback changed")
    address = current_mr_mesh_address(site, target, allow_retired=allow_retired,
                                      observed_at_ns=status.completed_at_ns if allow_retired else None)
    return address, status


def current_mr_mesh_scope(
    site: _ReadOnlySite, target: IntegerMrMeshTarget, task_id: int, session_id: int, *, preclaim: bool = False, allow_raw_only: bool = False, operation="MR_MESH_LINK",
) -> tuple[str, str]:
    """Check active native Static and Tasks under the caller-held site guard."""
    address, status = read_exact_mr_mesh_task(site, target, task_id, session_id, operation=operation)
    allowed = {"ADMITTED"} if preclaim else {"DISPATCH_CLAIMED", "RUNNING", "COMPLETED"}
    if allow_raw_only and not preclaim:
        allowed.add("RAW_ONLY")
    if status.state not in allowed:
        raise PermissionError("MR Mesh-Link approved address, generation or task/session scope changed")
    return address, status.state


def _require_mr_device_dispatch_clear(db, *, source_id, generation_id, device_id) -> None:
    pending = db.execute(
        """SELECT 1 FROM collection_admissions ca JOIN tasks t ON t.task_id=ca.task_id
           WHERE ca.source_id=? AND ca.generation_id=? AND ca.device_id=?
             AND ca.operation IN ('MR_MESH_LINK', 'MR_MESH_SWITCH_HISTORY', 'MR_CHANNEL_BUSY', 'MR_RADIO_STATISTICS')
             AND t.state IN ('DISPATCH_CLAIMED', 'RUNNING', 'DRAIN_UNCONFIRMED')
           LIMIT 1""",
        (source_id, generation_id, device_id),
    ).fetchone()
    if pending is not None:
        raise PermissionError("device has an unconfirmed native MR dispatch")


def require_mr_device_dispatch_clear(site: _ReadOnlySite, *, source_id, generation_id, device_id) -> None:
    """Check persistent MR device ownership before creating a local preparation."""
    with site.transaction_guard(), closing(site._open("tasks")) as db:
        _require_mr_device_dispatch_clear(db, source_id=source_id, generation_id=generation_id, device_id=device_id)


def start_mr_mesh_dispatch(site: _ReadOnlySite, admission: CollectionAdmission, *, record_origin=None) -> None:
    """Commit the one-use MR dispatch claim and start together before opening SSH."""
    _require_admission_identity(site, admission)
    if admission.operation not in {"MR_MESH_LINK", "MR_MESH_SWITCH_HISTORY", "MR_CHANNEL_BUSY", "MR_RADIO_STATISTICS"}:
        raise ValueError("unsupported MR dispatch operation")
    with _tasks_transaction(site) as db:
        _require_mr_device_dispatch_clear(db, source_id=admission.source_id,
                                          generation_id=admission.generation_id, device_id=admission.device_id)
        _transition_collection_task_in_transaction(db, admission, "ADMITTED", "DISPATCH_CLAIMED")
        _transition_collection_task_in_transaction(db, admission, "DISPATCH_CLAIMED", "RUNNING")
        if record_origin is not None:
            record_origin(db)


_SWITCH_COLUMNS = ("session_id,sequence,ordinal,device_id,address_id,source_id,generation_id,received_ns,"
                   "peer_name,peer_mac,reported_role,reported_reason,in_rssi,out_rssi,reported_switched_at,reported_active_time,receipt_sha256")
_CHANNEL_BUSY_COLUMNS = (
    "session_id,sequence,ordinal,device_id,address_id,source_id,generation_id,received_ns,radio,row_index,device_time,"
    "ctl_busy,tx_busy,rx_busy,ext_busy,ctl_channel,channel_band,bandwidth_mhz,record_interval_seconds,receipt_sha256")


def _observation_contract(operation):
    if operation == "MR_MESH_LINK":
        return "mr_mesh_link_observations", _MR_MESH_LINK_DDL, _COLUMNS
    if operation == "MR_MESH_SWITCH_HISTORY":
        return "mr_mesh_switch_history_facts", _MR_SWITCH_HISTORY_FACTS_DDL, _SWITCH_COLUMNS
    if operation == "MR_CHANNEL_BUSY":
        return "mr_channel_busy_facts", _MR_CHANNEL_BUSY_FACTS_DDL, _CHANNEL_BUSY_COLUMNS
    if operation == "MR_RADIO_STATISTICS":
        return ("mr_radio_statistics_facts", _MR_RADIO_STATISTICS_FACTS_DDL,
                "session_id,sequence,ordinal,device_id,address_id,source_id,generation_id,received_ns,"
                "radio,raw_line_number,counter,component,value,receipt_sha256")
    raise ValueError("unsupported MR observation operation")


def _qualify(db, site_id, operation="MR_MESH_LINK", *, schema="main"):
    table, ddl, _ = _observation_contract(operation)
    if db.execute(f"SELECT site_id,domain,version FROM {schema}.site_meta LIMIT 2").fetchall() != [(site_id, "history", _SCHEMA_VERSION)]:
        raise ValueError("MR Mesh-Link native History identity mismatch")
    if db.execute(f"SELECT sql FROM {schema}.sqlite_schema WHERE type='table' AND name=?", (table,)).fetchone() != (ddl,) or db.execute(
        f"SELECT 1 FROM {schema}.sqlite_schema WHERE type='trigger' AND tbl_name=?", (table,),
    ).fetchone() is not None:
        raise ValueError("MR Mesh-Link History schema was not independently provisioned")


def _validate_observations(site, rows):
    if not site.active() or not 1 <= len(rows) <= 256 or any(row[:2] != rows[0][:2] for row in rows):
        raise ValueError("MR Mesh-Link publication requires one bounded verified command response")


def _write_observations(db, site, rows, *, operation, schema="main"):
    _qualify(db, site.site_id, operation=operation, schema=schema)
    table, _, columns = _observation_contract(operation)
    table = f"{schema}.{table}"
    select = f"SELECT {columns} FROM {table} WHERE session_id=? AND sequence=? ORDER BY ordinal"
    existing = tuple(db.execute(select, rows[0][:2]))
    expected_by_key = {row[:3]: row for row in rows}
    existing_by_key = {row[:3]: row for row in existing}
    if len(expected_by_key) != len(rows) or len(existing_by_key) != len(existing):
        raise ValueError("MR Mesh-Link response contains duplicate observation identity")
    if any(expected_by_key.get(key) != row for key, row in existing_by_key.items()):
        raise ValueError("MR Mesh-Link immutable response conflicts with earlier observations")
    missing = [row for key, row in expected_by_key.items() if key not in existing_by_key]
    if missing:
        db.executemany(f"INSERT INTO {table} ({columns}) VALUES ({','.join('?' for _ in columns.split(','))})", missing)
    if tuple(db.execute(select, rows[0][:2])) != rows:
        raise ValueError("MR Mesh-Link committed observations differ from exact verified Raw")


def publish_mr_mesh_observations(site, rows, *, operation="MR_MESH_LINK"):
    _validate_observations(site, rows)
    with site.transaction_guard():
        path = site.directory / "history.sqlite3"
        _no_live_journals(path)
        with closing(sqlite3.connect(path.as_uri() + "?mode=rw", uri=True, isolation_level=None, timeout=0)) as db:
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA synchronous=FULL")
            if db.execute("PRAGMA journal_mode").fetchone() != ("delete",):
                raise ValueError("MR Mesh-Link requires rollback-format History")
            db.execute("BEGIN IMMEDIATE")
            try:
                _write_observations(db, site, rows, operation=operation)
                if not site.active():
                    raise PermissionError("MR Mesh-Link collector reservation ended")
                db.execute("COMMIT")
            except BaseException:
                if db.in_transaction:
                    db.execute("ROLLBACK")
                raise
    return len(read_mr_mesh_observations(site, rows, operation=operation))


def commit_terminal_mr_mesh_observations(
    site: _ReadOnlySite, admission: CollectionAdmission, rows: tuple, *,
    raw_receipt_sha256: str, raw_file_id: str, receipt_file_id: str,
    recovering_raw_only: bool = False, include_dynamic: bool = False,
) -> int:
    """Commit exact verified Facts, History index, Tasks and eligible Current together."""
    _validate_observations(site, rows)
    operation = admission.operation
    _observation_contract(operation)
    if any(
        row[0] != admission.session_id or row[3:8] != (
            admission.device_id, admission.address_id, admission.source_id, admission.generation_id, rows[0][7],
        ) or row[-1] != raw_receipt_sha256 for row in rows
    ):
        raise PermissionError("MR Mesh-Link observations differ from the exact admission")
    prepared = _prepare_collection_finish(
        site, admission, outcome="OBSERVED", fact_count=len(rows), raw_receipt_sha256=raw_receipt_sha256,
        raw_file_id=raw_file_id, receipt_file_id=receipt_file_id,
        raw_locator=f"{operation.lower()}/session-{admission.session_id}/{require_id(rows[0][1])}.raw",
        observed_at_ns=rows[0][7],
    )
    prior = "RAW_ONLY" if recovering_raw_only else "RUNNING"
    with _tasks_history_transaction(site, include_dynamic=include_dynamic) as db:
        state = db.execute("SELECT state FROM tasks WHERE task_id=?", (admission.task_id,)).fetchone()
        if state != (prior,):
            raise PermissionError("MR Mesh-Link terminal publication requires the exact prior task")
        if recovering_raw_only and db.execute(
            "SELECT outcome,observed_at_ns,fact_count FROM history_db.collection_history_index WHERE task_id=?",
            (admission.task_id,),
        ).fetchone() != ("RAW_ONLY", rows[0][7], None):
            raise PermissionError("MR Mesh-Link recovery History index changed before promotion")
        _write_observations(db, site, rows, operation=operation, schema="history_db")
        if include_dynamic and operation == "MR_MESH_LINK":
            _publish_mr_mesh_current(
                db, site, admission, rows, raw_receipt_sha256, recovering_raw_only=recovering_raw_only,
            )
        _commit_collection_finish(db, site, admission, **prepared)
    return len(rows)


def _publish_mr_mesh_current(db, site, admission, rows, receipt_sha256, *, recovering_raw_only=False):
    from netconsole.repositories.v2_integer_foundation import _SCHEMA_VERSION, _verify_exact_table

    # A task can pass its initial source check and then finish after the source
    # has been re-enrolled. Keep its verified terminal evidence in Tasks and
    # History, but never let that retired generation become Dynamic Current.
    with closing(site._open("static")) as static:
        current_generation = static.execute(
            "SELECT max(generation_id) FROM source_generations WHERE source_id=?", (admission.source_id,),
        ).fetchone()
    if current_generation != (admission.generation_id,):
        return

    if db.execute("SELECT site_id,domain,version FROM dynamic_db.site_meta LIMIT 2").fetchall() != [
        (site.site_id, "dynamic", _SCHEMA_VERSION),
    ]:
        raise ValueError("MR Mesh-Link Dynamic site identity changed")
    _verify_exact_table(db, "mr_mesh_link_current", _MR_MESH_LINK_CURRENT_DDL,
                        "MR Mesh-Link Dynamic Current", schema="dynamic_db")
    observations = tuple((row[8], row[9], row[10], row[11], row[12], row[13], row[14], row[15]) for row in rows)
    encoded = json.dumps(observations, ensure_ascii=True, separators=(",", ":"), allow_nan=False)
    if len(encoded.encode("utf-8")) > 1024 * 1024:
        raise ValueError("MR Mesh-Link Current observations exceed the bounded projection")
    identity = (admission.device_id, admission.address_id, admission.role)
    current = (*identity, admission.source_id, admission.generation_id, admission.task_id, admission.session_id,
               rows[0][7], receipt_sha256, encoded)
    previous = db.execute(
        "SELECT device_id,address_id,role,source_id,generation_id,task_id,session_id,received_ns,receipt_sha256,observations_json "
        "FROM dynamic_db.mr_mesh_link_current WHERE device_id=? AND address_id=? AND role=?", identity,
    ).fetchone()
    same_generation = previous is not None and previous[3:5] == current[3:5]
    if same_generation and previous != current and previous[7] >= current[7]:
        # An independently verified older Raw-only task belongs in History. Each
        # terminal task and session owns a single receipt for this operation.
        if (recovering_raw_only and previous[7] > current[7]
                and previous[5] != current[5] and previous[6] != current[6]):
            return
        raise ValueError("MR Mesh-Link Current is stale or conflicts at the same receipt time")
    if previous != current:
        db.execute(
            """INSERT INTO dynamic_db.mr_mesh_link_current(
                   device_id,address_id,role,source_id,generation_id,task_id,session_id,received_ns,receipt_sha256,observations_json)
               VALUES (?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(device_id,address_id,role) DO UPDATE SET
                 source_id=excluded.source_id,generation_id=excluded.generation_id,task_id=excluded.task_id,
                 session_id=excluded.session_id,received_ns=excluded.received_ns,receipt_sha256=excluded.receipt_sha256,
                 observations_json=excluded.observations_json""", current,
        )
    if db.execute(
        "SELECT device_id,address_id,role,source_id,generation_id,task_id,session_id,received_ns,receipt_sha256,observations_json "
        "FROM dynamic_db.mr_mesh_link_current WHERE device_id=? AND address_id=? AND role=?", identity,
    ).fetchone() != current:
        raise ValueError("MR Mesh-Link Dynamic Current differs from exact committed observations")


def read_native_mr_mesh_current(site, *, device_id, address_id, role, source_id, generation_id):
    from netconsole.repositories.v2_integer_foundation import _SCHEMA_VERSION, _verify_exact_table
    from netconsole.repositories.v2_persistent_management_address import management_address_is_closed

    device_id, address_id, source_id, generation_id = map(require_id, (device_id, address_id, source_id, generation_id))
    if role not in {"PRIMARY", "BACKUP"} or not site.active():
        raise ValueError("MR Mesh-Link Current requires an exact active target")
    with site.transaction_guard(), closing(site._open("static")) as static, closing(site._open("dynamic")) as dynamic:
        static.execute("PRAGMA trusted_schema=OFF")
        static.execute("BEGIN")
        enrolled = static.execute(
            """SELECT 1 FROM devices d JOIN management_addresses a USING(device_id)
               JOIN source_device_bindings b ON b.device_id=d.device_id
               WHERE d.device_id=? AND d.kind='mr' AND d.retired=0 AND a.address_id=? AND a.role=?
                 AND b.source_id=? AND b.generation_id=?
                 AND b.generation_id=(SELECT max(generation_id) FROM source_generations WHERE source_id=b.source_id)
               LIMIT 2""", (device_id, address_id, role, source_id, generation_id),
        ).fetchall()
        if enrolled != [(1,)] or management_address_is_closed(static, address_id):
            raise PermissionError("MR Mesh-Link Current target or source generation is no longer enrolled")
        if dynamic.execute("SELECT site_id,domain,version FROM site_meta LIMIT 2").fetchall() != [
            (site.site_id, "dynamic", _SCHEMA_VERSION),
        ]:
            raise ValueError("MR Mesh-Link Dynamic site identity changed")
        current_table = dynamic.execute(
            "SELECT 1 FROM sqlite_schema WHERE type='table' AND name='mr_mesh_link_current'",
        ).fetchone()
        if current_table is None:
            row = None
        else:
            _verify_exact_table(dynamic, "mr_mesh_link_current", _MR_MESH_LINK_CURRENT_DDL,
                                "MR Mesh-Link Dynamic Current")
            row = dynamic.execute(
                "SELECT device_id,address_id,role,source_id,generation_id,task_id,session_id,received_ns,receipt_sha256,observations_json "
                "FROM mr_mesh_link_current WHERE device_id=? AND address_id=? AND role=?", (device_id, address_id, role),
            ).fetchone()
    if not site.active():
        raise PermissionError("MR Mesh-Link Current lease ended")
    if row is None or row[3:5] != (source_id, generation_id):
        return None
    try:
        observations = json.loads(row[9])
    except (TypeError, json.JSONDecodeError):
        raise ValueError("MR Mesh-Link Current projection is invalid") from None
    if type(observations) is not list or not observations or any(type(item) is not list or len(item) != 8 for item in observations):
        raise ValueError("MR Mesh-Link Current observation set is invalid")
    return {
        "device_id": row[0], "address_id": row[1], "role": row[2], "source_id": row[3],
        "generation_id": row[4], "task_id": row[5], "session_id": row[6], "received_ns": row[7],
        "receipt_sha256": row[8], "observations": observations,
    }


def read_mr_mesh_current_backfill_candidates(site, *, limit=256):
    """Select the latest successful native command per target for closed-site repair."""
    from netconsole.repositories.v2_persistent_collection_tasks import CollectionHistoryItem

    if type(limit) is not int or not 1 <= limit <= 1000 or not site.active():
        raise ValueError("bounded MR Mesh-Link Current backfill selection required")
    with site.transaction_guard(), closing(site._open("history")) as db:
        _verify_collection_schema(db, "history")
        rows = db.execute(
            "WITH ranked AS ("
            "SELECT task_id,session_id,site_id,operation,source_id,generation_id,device_id,address_id,role,"
            "observed_at_ns,outcome,fact_count,raw_receipt_sha256,raw_file_id,receipt_file_id,raw_locator,"
            "ROW_NUMBER() OVER (PARTITION BY device_id,address_id,role ORDER BY observed_at_ns DESC,task_id DESC) AS rank "
            "FROM collection_history_index WHERE operation='MR_MESH_LINK' AND outcome='OBSERVED') "
            "SELECT task_id,session_id,site_id,operation,source_id,generation_id,device_id,address_id,role,"
            "observed_at_ns,outcome,fact_count,raw_receipt_sha256,raw_file_id,receipt_file_id,raw_locator "
            "FROM ranked WHERE rank=1 ORDER BY device_id,address_id,role LIMIT ?", (limit + 1,),
        ).fetchall()
    if not site.active():
        raise PermissionError("MR Mesh-Link Current backfill lease ended")
    return tuple(CollectionHistoryItem(*row) for row in rows[:limit]), len(rows) > limit


def backfill_mr_mesh_current_from_verified_command(site, item, observations):
    """Backfill one Current row after the caller independently verifies exact Raw."""
    import re
    from types import SimpleNamespace

    if (item.operation != "MR_MESH_LINK" or item.outcome != "OBSERVED" or item.fact_count is None
            or type(observations) is not tuple or len(observations) != item.fact_count
            or not 1 <= len(observations) <= 256):
        raise ValueError("verified MR Mesh-Link terminal facts are required for Current backfill")
    match = re.fullmatch(r"mr_mesh_link/session-([1-9][0-9]*)/([1-9][0-9]*)\.raw", item.raw_locator or "")
    if match is None or int(match[1]) != item.session_id:
        raise ValueError("verified MR Mesh-Link Raw locator is invalid")
    sequence = require_id(int(match[2]))
    rows = tuple((item.session_id, sequence, ordinal, item.device_id, item.address_id, item.source_id,
                  item.generation_id, item.observed_at_ns, *record, item.raw_receipt_sha256)
                 for ordinal, record in enumerate(observations, 1))
    _validate_observations(site, rows)
    task = read_collection_task(site, item.task_id)
    expected = (item.session_id, item.operation, "COMPLETED", "OBSERVED", item.fact_count,
                item.observed_at_ns, item.raw_receipt_sha256)
    if task is None or (task.session_id, task.operation, task.state, task.outcome, task.fact_count,
                        task.completed_at_ns, task.raw_receipt_sha256) != expected:
        raise PermissionError("MR Mesh-Link backfill Task differs from verified History")
    admission = SimpleNamespace(site_id=item.site_id, task_id=item.task_id, session_id=item.session_id,
                                operation=item.operation, source_id=item.source_id, generation_id=item.generation_id,
                                device_id=item.device_id, address_id=item.address_id, role=item.role)
    with _tasks_history_transaction(site, include_dynamic=True) as db:
        indexed = db.execute(
            "SELECT session_id,site_id,operation,source_id,generation_id,device_id,address_id,role,observed_at_ns,"
            "outcome,fact_count,raw_receipt_sha256,raw_file_id,receipt_file_id,raw_locator "
            "FROM history_db.collection_history_index WHERE task_id=?", (item.task_id,),
        ).fetchone()
        if indexed != (item.session_id, item.site_id, item.operation, item.source_id, item.generation_id,
                       item.device_id, item.address_id, item.role, item.observed_at_ns, item.outcome, item.fact_count,
                       item.raw_receipt_sha256, item.raw_file_id, item.receipt_file_id, item.raw_locator):
            raise PermissionError("MR Mesh-Link backfill History changed after Raw verification")
        _write_observations(db, site, rows, operation="MR_MESH_LINK", schema="history_db")
        _publish_mr_mesh_current(db, site, admission, rows, item.raw_receipt_sha256)
    return len(rows)


def read_mr_mesh_observations(site, expected, *, operation="MR_MESH_LINK"):
    table, _, columns = _observation_contract(operation)
    read = f"SELECT {columns} FROM {table} WHERE session_id=? AND sequence=? ORDER BY ordinal"
    if not expected or not site.active():
        raise PermissionError("MR Mesh-Link exact verified observation scope required")
    with site.transaction_guard(), closing(site._open("history")) as db:
        _qualify(db, site.site_id, operation)
        rows = tuple(db.execute(read, expected[0][:2]).fetchall())
    if rows != expected:
        raise ValueError("MR Mesh-Link committed observations differ from exact verified Raw")
    return rows


def index_closed_mr_mesh_raw_only(
    site, admission: CollectionAdmission, *, sequence: int, observed_at_ns: int,
    raw_receipt_sha256: str, raw_file_id: str, receipt_file_id: str, error_code: str,
) -> None:
    """Seal the exact verified original Raw without publishing observations."""
    table, _, _ = _observation_contract(admission.operation)
    sequence = require_id(sequence)
    prepared = _prepare_collection_finish(
        site, admission, outcome="RAW_ONLY", raw_receipt_sha256=raw_receipt_sha256,
        raw_file_id=raw_file_id, receipt_file_id=receipt_file_id, error_code=error_code,
        raw_locator=f"{admission.operation.lower()}/session-{admission.session_id}/{sequence}.raw", observed_at_ns=observed_at_ns,
    )
    with _tasks_history_transaction(site) as db:
        _qualify(db, site.site_id, admission.operation, schema="history_db")
        if db.execute(
            f"SELECT 1 FROM history_db.{table} WHERE session_id=? AND sequence=? LIMIT 1",
            (admission.session_id, sequence),
        ).fetchone() is not None:
            raise ValueError("MR Mesh-Link pending Raw has unexpected committed observations")
        state = db.execute("SELECT state FROM tasks WHERE task_id=?", (admission.task_id,)).fetchone()
        task = db.execute(
            "SELECT outcome,completed_at_ns,fact_count FROM collection_admissions WHERE task_id=?", (admission.task_id,),
        ).fetchone()
        indexed = db.execute(
            "SELECT outcome,observed_at_ns,fact_count FROM history_db.collection_history_index WHERE task_id=?",
            (admission.task_id,),
        ).fetchone()
        if state == ("RAW_ONLY",) and task == indexed == ("RAW_ONLY", observed_at_ns, None):
            return  # The caller still verifies the exact committed Raw before releasing ownership.
        if state != ("RUNNING",) or task != (None, None, None) or indexed is not None:
            raise PermissionError("MR Mesh-Link pending Raw no longer matches an unresolved admission")
        _commit_collection_finish(db, site, admission, **prepared)


def read_native_mesh_history_page(site, *, operation, device_id, address_id, role, source_id, generation_id,
                                start, before, after=None, limit=8, outcome="OBSERVED"):
    """Bounded terminal native command index, ordered by actual Raw receipt."""
    from netconsole.repositories.v2_persistent_collection_tasks import CollectionHistoryItem, _verify_collection_schema
    archive = operation in {"MR_MESH_LINK", "MR_MESH_SWITCH_HISTORY", "MR_CHANNEL_BUSY", "MR_RADIO_STATISTICS"} and outcome is None
    if (operation not in {"MR_MESH_LINK", "AC_MESH_LINK", "MR_MESH_SWITCH_HISTORY", "MR_CHANNEL_BUSY", "MR_RADIO_STATISTICS"} or not site.active()
            or not 1 <= limit <= (50 if archive else 8) or not 0 < start < before):
        raise ValueError("invalid native Mesh-Link history range")
    if not archive and outcome != "OBSERVED" and (operation, outcome) not in {
            ("MR_MESH_SWITCH_HISTORY", "RAW_ONLY"), ("MR_CHANNEL_BUSY", "RAW_ONLY"),
            ("MR_RADIO_STATISTICS", "RAW_ONLY")}:
        raise ValueError("invalid native Mesh-Link history outcome")
    scope = (site.site_id, operation, device_id, address_id, role, source_id, generation_id, start, before)
    where = ("site_id=? AND operation=? AND device_id=? AND address_id=? AND role=? "
             "AND source_id=? AND generation_id=? AND observed_at_ns>=? AND observed_at_ns<?")
    if archive:
        where += " AND outcome IN ('OBSERVED','RAW_ONLY')"
    else:
        where += " AND outcome=?"
        scope += (outcome,)
    with site.transaction_guard(), closing(site._open("history")) as db:
        _verify_collection_schema(db, "history")
        remaining=1000
        def budget():
            nonlocal remaining
            remaining-=1
            return remaining<=0
        db.set_progress_handler(budget, 1000)
        if after is not None:
            if db.execute("SELECT task_id FROM collection_history_index WHERE " + where +
                          " AND (observed_at_ns,task_id)=(?,?) LIMIT 2", (*scope,*after)).fetchall() != [(after[1],)]:
                raise ValueError("Mesh-Link history cursor outside selected range")
            where += " AND (observed_at_ns,task_id)>(?,?)"
            scope += after
        rows = db.execute(
            "SELECT task_id,session_id,site_id,operation,source_id,generation_id,device_id,address_id,role,"
            "observed_at_ns,outcome,fact_count,raw_receipt_sha256,raw_file_id,receipt_file_id,raw_locator "
            "FROM collection_history_index WHERE " + where + " ORDER BY observed_at_ns,task_id LIMIT ?", (*scope,limit+1),
        ).fetchall()
    if not site.active():
        raise PermissionError("Mesh-Link history lease ended")
    return tuple(CollectionHistoryItem(*row) for row in rows[:limit]), len(rows)>limit


def read_latest_native_mesh_history(site, *, operation, device_id, address_id, role, source_id, generation_id,
                                    observed_only=False):
    """One most recent native command, including the latest verified Raw-only result.

    Scan the existing target/time index backwards and fail closed on budget
    exhaustion; never return an older observation as the latest on a partial scan.
    """
    from netconsole.repositories.v2_persistent_collection_tasks import CollectionHistoryItem, _verify_collection_schema
    if (operation not in {"MR_MESH_LINK", "AC_MESH_LINK"} or role not in {"PRIMARY", "BACKUP"} or not site.active()
            or (observed_only and operation != "AC_MESH_LINK")):
        raise ValueError("invalid native Mesh-Link latest target")
    outcome_filter = "outcome='OBSERVED'" if observed_only else "outcome IN ('OBSERVED','RAW_ONLY')"
    with site.transaction_guard(), closing(site._open("history")) as db:
        _verify_collection_schema(db, "history")
        remaining=1000
        def budget():
            nonlocal remaining
            remaining-=1
            return remaining<=0
        db.set_progress_handler(budget,1000)
        row=db.execute(
            "SELECT task_id,session_id,site_id,operation,source_id,generation_id,device_id,address_id,role,"
            "observed_at_ns,outcome,fact_count,raw_receipt_sha256,raw_file_id,receipt_file_id,raw_locator "
            "FROM collection_history_index INDEXED BY collection_history_target_time "
            "WHERE operation=? AND device_id=? AND address_id=? AND site_id=? AND role=? "
            f"AND source_id=? AND generation_id=? AND {outcome_filter} "
            "ORDER BY observed_at_ns DESC,task_id DESC LIMIT 1",
            (operation,device_id,address_id,site.site_id,role,source_id,generation_id),
        ).fetchone()
    if not site.active():
        raise PermissionError("Mesh-Link history lease ended")
    return CollectionHistoryItem(*row) if row is not None else None
