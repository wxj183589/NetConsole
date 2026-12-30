"""Admit one expressly approved Quick Ping task; never execute a probe."""

from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from ipaddress import ip_address
import sqlite3
from time import time_ns

from netconsole.core.v2_integer_identity import require_id
from netconsole.repositories.v2_integer_foundation import (
    _DEVICE_DIAGNOSTIC_MR_SWITCH_QUICK_PING_ADMISSION_DDL,
    _DEVICE_DIAGNOSTIC_MR_SWITCH_QUICK_PING_CHANNEL_BUSY_ADMISSION_DDL,
    _DEVICE_DIAGNOSTIC_QUICK_PING_ADMISSION_DDL,
    _DEVICE_DIAGNOSTIC_QUICK_PING_CHANNEL_BUSY_ADMISSION_DDL,
    _MR_SWITCH_QUICK_PING_ADMISSION_DDL,
    _MR_SWITCH_QUICK_PING_CHANNEL_BUSY_ADMISSION_DDL,
    _QUICK_PING_ADMISSION_DDL,
    _QUICK_PING_CHANNEL_BUSY_ADMISSION_DDL,
    _quick_ping_runtime_origin_schema_ready,
    _verify_collection_schema,
    _verify_formal_quick_ping_schema,
    _with_config_save_force,
    _with_mr_radio_statistics,
)
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite, _no_live_journals
from netconsole.repositories.v2_persistent_collection_tasks import CollectionAdmission
from netconsole.repositories.v2_persistent_management_address import management_address_is_closed
from netconsole.storage.v2_catalog_operator_receipt import _hex


@dataclass(frozen=True, slots=True)
class QuickPingAdmission:
    site_id: int
    admission_id: int
    source_id: int
    generation_id: int
    device_id: int
    address_id: int
    role: str

    def __post_init__(self) -> None:
        for item in (self.site_id, self.admission_id, self.source_id, self.generation_id, self.device_id, self.address_id):
            require_id(item)
        if type(self.role) is not str or self.role not in {"PRIMARY", "BACKUP"}:
            raise ValueError("Quick Ping admission requires an explicit address role")


@dataclass(frozen=True, slots=True)
class AdmittedQuickPing:
    site_id: int
    admission_id: int
    task_id: int
    session_id: int

    def __post_init__(self) -> None:
        for item in (self.site_id, self.admission_id, self.task_id, self.session_id):
            require_id(item)


@dataclass(frozen=True, slots=True)
class ClaimedQuickPingDispatch:
    """A consumed start approval, not a process handle or proof of startup."""

    admitted: AdmittedQuickPing
    approved_target: QuickPingAdmission
    address: str


def _current_target_address(site: _ReadOnlySite, request: QuickPingAdmission) -> str | None:
    with site.transaction_guard(), closing(site._open("static")) as db:
        db.execute("BEGIN")
        row = db.execute(
            """SELECT a.address FROM management_addresses AS a JOIN devices AS d USING(device_id)
               WHERE a.address_id=? AND d.device_id=? AND a.role=? AND d.retired=0
                 AND ?=(SELECT max(generation_id) FROM source_generations JOIN sources USING(source_id) WHERE source_id=?)
                 AND EXISTS (SELECT 1 FROM source_device_bindings
                             WHERE source_id=? AND generation_id=? AND device_id=d.device_id)
               LIMIT 1""",
            (request.address_id, request.device_id, request.role,
             request.generation_id, request.source_id, request.source_id, request.generation_id),
        ).fetchone()
        return row[0] if row is not None and not management_address_is_closed(db, request.address_id) else None


def _unused_quick_ping_admission(site: _ReadOnlySite, request: QuickPingAdmission) -> bool:
    """Preview an explicit ID under held read pins; only admission consumes it."""
    if not site.active() or site.site_id != request.site_id:
        raise ValueError("Quick Ping admission preview is not scoped to this site")
    with site.transaction_guard(), closing(site._open("tasks")) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        _verify_formal_quick_ping_schema(db, "tasks")
        return db.execute(
            "SELECT 1 FROM quick_ping_admissions WHERE admission_id=?", (request.admission_id,),
        ).fetchone() is None


@contextmanager
def _admission_transaction(site: _ReadOnlySite) -> Iterator[sqlite3.Connection]:
    """Private SQL boundary. The caller owns native root/Static/Tasks/guard pins."""
    with site.transaction_guard():
        if not site.active():
            raise ValueError("Quick Ping storage lease is not active")
        tasks = site.directory / "tasks.sqlite3"
        _no_live_journals(tasks)
        with closing(sqlite3.connect(tasks.as_uri() + "?mode=rw", uri=True, isolation_level=None, timeout=0)) as db:
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("PRAGMA synchronous=FULL")
            if db.execute("PRAGMA journal_mode").fetchone() != ("delete",):
                raise ValueError("Quick Ping admission requires DELETE rollback journal mode")
            db.execute("BEGIN IMMEDIATE")
            try:
                if db.execute("SELECT site_id,domain,version FROM site_meta LIMIT 2").fetchall() != [
                    (site.site_id, "tasks", 3),
                ]:
                    raise ValueError("Quick Ping admission Tasks identity mismatch")
                _verify_formal_quick_ping_schema(db, "tasks")
                if db.execute(
                    "SELECT 1 FROM sqlite_schema WHERE type='trigger' AND tbl_name IN ('tasks','sessions')",
                ).fetchone():
                    raise ValueError("Quick Ping admission cannot execute Tasks triggers")
                yield db
                db.execute("COMMIT")
            except BaseException:
                if db.in_transaction:
                    db.execute("ROLLBACK")
                raise


def _admit_under_held_pins(
    site: _ReadOnlySite, request: QuickPingAdmission, *, approved_address: str | None = None,
    runtime_launch_id: str | None = None, resident_execution=None,
) -> AdmittedQuickPing:
    return _admit_many_under_held_pins(
        site, ((request, approved_address),), runtime_launch_id=runtime_launch_id,
        resident_execution=resident_execution,
    )[0]


def _admit_many_under_held_pins(
    site: _ReadOnlySite, requests: tuple[tuple[QuickPingAdmission, str | None], ...], *,
    runtime_launch_id: str | None = None, resident_execution=None,
) -> tuple[AdmittedQuickPing, ...]:
    if not site.active() or not requests:
        raise ValueError("Quick Ping batch admission requires an active site and at least one target")
    if runtime_launch_id is not None and (not _hex(runtime_launch_id, 32) or runtime_launch_id == "0" * 32):
        raise ValueError("Quick Ping admission requires a valid runtime launch identity")
    if resident_execution is not None and runtime_launch_id != resident_execution.intent.launch_id:
        raise PermissionError("Quick Ping execution differs from its runtime launch")
    admission_ids = tuple(request.admission_id for request, _ in requests)
    if len(set(admission_ids)) != len(admission_ids):
        raise ValueError("Quick Ping batch admission IDs must be unique")
    for request, approved_address in requests:
        if request.site_id != site.site_id:
            raise ValueError("approved Quick Ping target is not current in this site")
        current = _current_target_address(site, request)
        if current is None or (approved_address is not None and str(ip_address(current)) != approved_address):
            raise ValueError("approved Quick Ping target or address is not current in this site")
    with _admission_transaction(site) as db:
        if runtime_launch_id is not None:
            _quick_ping_runtime_origin_schema_ready(db, create=True)
        for admission_id in admission_ids:
            if db.execute("SELECT 1 FROM quick_ping_admissions WHERE admission_id=?", (admission_id,)).fetchone():
                raise ValueError("Quick Ping approval was already consumed")
        admitted = []
        for request, _ in requests:
            task_id = require_id(db.execute("INSERT INTO tasks(state) VALUES ('ADMITTED')").lastrowid)
            session_id = require_id(db.execute(
                "INSERT INTO sessions(task_id,source_id,generation_id) VALUES (?,?,?)",
                (task_id, request.source_id, request.generation_id),
            ).lastrowid)
            db.execute(
                "INSERT INTO quick_ping_admissions VALUES (?,?,?,?,?)",
                (request.admission_id, session_id, request.device_id, request.address_id, request.role),
            )
            # Older V2 sites retain their dedicated Quick Ping lifecycle until
            # the explicit stopped-site History capability is approved. New or
            # upgraded sites also bind this same task into shared collection
            # Tasks atomically with its dedicated admission.
            row = db.execute(
                "SELECT sql FROM sqlite_schema WHERE type='table' AND name='collection_admissions'",
            ).fetchone()
            quick_ping_contracts = (
                _QUICK_PING_ADMISSION_DDL,
                _MR_SWITCH_QUICK_PING_ADMISSION_DDL,
                _QUICK_PING_CHANNEL_BUSY_ADMISSION_DDL,
                _MR_SWITCH_QUICK_PING_CHANNEL_BUSY_ADMISSION_DDL,
                _DEVICE_DIAGNOSTIC_QUICK_PING_ADMISSION_DDL,
                _DEVICE_DIAGNOSTIC_MR_SWITCH_QUICK_PING_ADMISSION_DDL,
                _DEVICE_DIAGNOSTIC_QUICK_PING_CHANNEL_BUSY_ADMISSION_DDL,
                _DEVICE_DIAGNOSTIC_MR_SWITCH_QUICK_PING_CHANNEL_BUSY_ADMISSION_DDL,
            )
            if row is not None and any(
                " ".join(row[0].split()) == " ".join(contract.split())
                for base in quick_ping_contracts
                for contract in (base, _with_config_save_force(base), _with_mr_radio_statistics(_with_config_save_force(base)))
            ):
                db.execute(
                    """INSERT INTO collection_admissions(
                        task_id,session_id,operation,source_id,generation_id,device_id,address_id,role,admitted_at_ns
                    ) VALUES (?,?,'QUICK_PING',?,?,?,?,?,?)""",
                    (task_id,session_id,request.source_id,request.generation_id,request.device_id,
                     request.address_id,request.role,require_id(time_ns())),
                )
            elif resident_execution is not None:
                raise ValueError("Resident Quick Ping requires a shared collection admission")
            if runtime_launch_id is not None:
                db.execute(
                    "INSERT INTO quick_ping_runtime_origins(task_id,session_id,launch_id) VALUES (?,?,?)",
                    (task_id, session_id, runtime_launch_id),
                )
            if resident_execution is not None:
                from netconsole.repositories.v2_resident_probe_execution import record_resident_probe_admission

                collection = CollectionAdmission(
                    site.site_id, task_id, session_id, "QUICK_PING", request.source_id, request.generation_id,
                    request.device_id, request.address_id, request.role,
                )
                record_resident_probe_admission(db, resident_execution, collection)
            admitted.append(AdmittedQuickPing(site.site_id, request.admission_id, task_id, session_id))
    return tuple(admitted)


def _claim_dispatch_under_held_pins(
    site: _ReadOnlySite, request: QuickPingAdmission, admitted: AdmittedQuickPing, approved_address: str,
) -> ClaimedQuickPingDispatch:
    if (
        not site.active() or request.site_id != site.site_id
        or (admitted.site_id, admitted.admission_id) != (request.site_id, request.admission_id)
    ):
        raise ValueError("Quick Ping dispatch does not belong to this site")
    address = _current_target_address(site, request)
    if address is None or str(ip_address(address)) != approved_address:
        raise ValueError("approved Quick Ping dispatch address is not current")
    with _admission_transaction(site) as db:
        if _exact_task_state(db, request, admitted) != "ADMITTED":
            raise ValueError("Quick Ping dispatch already consumed or admitted scope differs")
        updated = db.execute(
            "UPDATE tasks SET state='DISPATCH_CLAIMED' WHERE task_id=? AND state='ADMITTED'",
            (admitted.task_id,),
        ).rowcount
        if updated != 1:
            raise ValueError("Quick Ping dispatch state is no longer current")
    return ClaimedQuickPingDispatch(admitted, request, approved_address)


def _require_task_site(site: _ReadOnlySite, request: QuickPingAdmission, admitted: AdmittedQuickPing) -> None:
    if (site.site_id, request.site_id, request.admission_id) != (
        admitted.site_id, admitted.site_id, admitted.admission_id,
    ):
        raise ValueError("Quick Ping admission belongs to another site")


def _exact_task_state(db, request: QuickPingAdmission, admitted: AdmittedQuickPing) -> str | None:
    row = db.execute(
        """SELECT t.state, t.task_id, s.session_id, s.source_id, s.generation_id,
                  a.device_id, a.address_id, a.role
           FROM quick_ping_admissions AS a JOIN sessions AS s USING(session_id)
           JOIN tasks AS t USING(task_id) WHERE a.admission_id=?""",
        (admitted.admission_id,),
    ).fetchone()
    if row is None or row[1:] != (
        admitted.task_id, admitted.session_id, request.source_id, request.generation_id,
        request.device_id, request.address_id, request.role,
    ):
        return None
    return row[0]


def read_runtime_quick_ping_preparation_page(site: _ReadOnlySite, launch_id: str, after_task_id: int):
    """Read bounded candidates with a durable origin belonging to this site's retired launch."""
    with site.transaction_guard(), closing(site._open("tasks")) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("BEGIN")
        _verify_formal_quick_ping_schema(db, "tasks")
        if not _quick_ping_runtime_origin_schema_ready(db):
            return []
        return db.execute(
            """SELECT o.task_id,o.session_id,a.admission_id,s.source_id,s.generation_id,a.device_id,a.address_id,a.role
               FROM quick_ping_runtime_origins o JOIN tasks t ON t.task_id=o.task_id
               LEFT JOIN sessions s ON s.session_id=o.session_id AND s.task_id=o.task_id
               LEFT JOIN quick_ping_admissions a ON a.session_id=s.session_id
               WHERE o.launch_id=? AND o.task_id>? AND t.state IN ('ADMITTED','DISPATCH_CLAIMED')
               ORDER BY o.task_id LIMIT 128""",
            (launch_id, after_task_id),
        ).fetchall()


def _require_runtime_preparation_scope(db, request, admitted, launch_id):
    if not _quick_ping_runtime_origin_schema_ready(db) or db.execute(
        "SELECT session_id,launch_id FROM quick_ping_runtime_origins WHERE task_id=?", (admitted.task_id,),
    ).fetchone() != (admitted.session_id, launch_id):
        raise ValueError("Quick Ping preparation origin differs from the retired launch")
    if db.execute("SELECT session_id FROM sessions WHERE task_id=? LIMIT 2", (admitted.task_id,)).fetchall() != [
        (admitted.session_id,),
    ]:
        raise ValueError("Quick Ping preparation has conflicting Task sessions")
    if db.execute("SELECT 1 FROM sqlite_schema WHERE name='collection_admissions'").fetchone() is None:
        return
    _verify_collection_schema(db, "tasks")
    rows = db.execute(
        """SELECT task_id,session_id,operation,source_id,generation_id,device_id,address_id,role,
                  COALESCE(started_at_ns,completed_at_ns,outcome,fact_count,raw_receipt_sha256,raw_file_id,
                           receipt_file_id,raw_locator,error_code) IS NULL
           FROM collection_admissions WHERE task_id=? OR session_id=?""",
        (admitted.task_id, admitted.session_id),
    ).fetchall()
    if rows != [(
        admitted.task_id, admitted.session_id, "QUICK_PING", request.source_id, request.generation_id,
        request.device_id, request.address_id, request.role, 1,
    )]:
        raise ValueError("Quick Ping preparation has missing or conflicting shared admission evidence")


def _abandon_preparation_under_held_pins(
    site: _ReadOnlySite, request: QuickPingAdmission, admitted: AdmittedQuickPing, *,
    recovered_launch_id: str | None = None,
) -> bool:
    _require_task_site(site, request, admitted)
    with _admission_transaction(site) as db:
        state = _exact_task_state(db, request, admitted)
        if state == "PREPARATION_ABANDONED":
            return False
        if state != "ADMITTED":
            raise ValueError("Quick Ping can only abandon the exact unclaimed preparation")
        if recovered_launch_id is not None:
            _require_runtime_preparation_scope(db, request, admitted, recovered_launch_id)
        if db.execute(
            "UPDATE tasks SET state='PREPARATION_ABANDONED' WHERE task_id=? AND state='ADMITTED'",
            (admitted.task_id,),
        ).rowcount != 1:
            raise ValueError("Quick Ping preparation state changed")
        return True


def read_exact_quick_ping_task_state(
    site: _ReadOnlySite, request: QuickPingAdmission, admitted: AdmittedQuickPing,
) -> str:
    """Read the exact persisted Tasks state under independently held native pins."""
    _require_task_site(site, request, admitted)
    if not site.active():
        raise ValueError("Quick Ping task read requires an active lease")
    with site.transaction_guard(), closing(site._open("tasks")) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        _verify_formal_quick_ping_schema(db, "tasks")
        state = _exact_task_state(db, request, admitted)
    if state not in {"ADMITTED", "DISPATCH_CLAIMED", "COMPLETED", "CANCELLED", "FAILED", "PREPARATION_ABANDONED"}:
        raise ValueError("Quick Ping persisted task state is missing or invalid")
    return state


def _require_task_scope(
    site: _ReadOnlySite, request: QuickPingAdmission, admitted: AdmittedQuickPing, state: str,
) -> None:
    _require_task_site(site, request, admitted)
    with site.transaction_guard(), closing(site._open("tasks")) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        _verify_formal_quick_ping_schema(db, "tasks")
        actual_state = _exact_task_state(db, request, admitted)
    if actual_state != state:
        label = {"ADMITTED": "pending", "DISPATCH_CLAIMED": "durably claimed", "COMPLETED": "completed"}[state]
        raise ValueError(f"Quick Ping requires the exact {label} task")


def _require_pending_raw_scope(
    site: _ReadOnlySite, admitted: AdmittedQuickPing, request: QuickPingAdmission, approved_address: str,
) -> None:
    """Check the exact pending consent before creating any native Raw slots."""
    _require_task_scope(site, request, admitted, "ADMITTED")
    address = _current_target_address(site, request)
    if address is None or str(ip_address(address)) != approved_address:
        raise ValueError("Quick Ping Raw target or address is not current")


def _require_claimed_raw_scope(site: _ReadOnlySite, claim: ClaimedQuickPingDispatch) -> None:
    """Read-only check under the same reservation, never changes task state."""
    address = _current_target_address(site, claim.approved_target)
    if address is None or str(ip_address(address)) != claim.address:
        raise ValueError("Quick Ping Raw target is not current")
    _require_task_scope(site, claim.approved_target, claim.admitted, "DISPATCH_CLAIMED")


def _require_completed_facts_scope(site: _ReadOnlySite, request: QuickPingAdmission, admitted: AdmittedQuickPing) -> None:
    """Read one prior completed admission without consulting current mutable Static."""
    _require_task_scope(site, request, admitted, "COMPLETED")
