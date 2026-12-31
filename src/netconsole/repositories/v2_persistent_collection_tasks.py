"""Shared Tasks admission and History index for product collectors."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass, replace
from hashlib import sha256
from ipaddress import ip_address
import json
from pathlib import Path
import re
import sqlite3
from time import monotonic, time_ns

from netconsole.core.v2_integer_identity import SQLITE_MAX_ID, require_id
from netconsole.repositories.v2_integer_foundation import (
    _SCHEMA_VERSION, _verify_collection_schema, _COLLECTION_HISTORY_RAW_LOCATOR_DDL,
)
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite, _no_live_journals

_OPERATIONS = frozenset({
    "FIT_AP_OPTICAL", "SWITCH_LLDP", "AC_MESH_LINK", "MR_MESH_LINK", "MR_MESH_SWITCH_HISTORY", "MR_CHANNEL_BUSY", "MR_RADIO_STATISTICS", "HEARTBEAT", "SYSLOG",
    "AC_FIT_AP_RESOURCES", "SWITCH_PORT_INVENTORY", "CONFIG_SNAPSHOT", "DEVICE_DIAGNOSTIC", "QUICK_PING",
    "CONFIG_SAVE_FORCE",
})
_ROLES = frozenset({"PRIMARY", "BACKUP"})
_HEX32 = re.compile(r"[0-9a-f]{32}")
_HEX64 = re.compile(r"[0-9a-f]{64}")
_HOST_CLOSE_CONFIRMED_PREFIX = "HOST_CLOSE_UNCONFIRMED;CONFIRMED_"
_FINITE_MR_RAW_OPERATIONS = frozenset({"MR_MESH_SWITCH_HISTORY", "MR_CHANNEL_BUSY", "MR_RADIO_STATISTICS"})
_NATIVE_SWITCH_RAW_DOMAINS = {"SWITCH_LLDP": "switch_lldp", "SWITCH_PORT_INVENTORY": "switch_port_inventory"}
_COLLECTION_RAW_MAX_BYTES = 4 * 1024 * 1024
_COLLECTION_RECEIPT_MAX_BYTES = 4096
# Syslog segments carry metadata for up to 64 records per receipt.
_COLLECTION_SYSLOG_RECEIPT_MAX_BYTES = 32 * 1024
MAX_NATIVE_HEARTBEAT_SLOTS = 32
_COMMIT_READER_WAIT_SECONDS = 0.5


@dataclass(frozen=True, slots=True)
class CollectionAdmission:
    site_id: int
    task_id: int
    session_id: int
    operation: str
    source_id: int | None
    generation_id: int | None
    device_id: int | None
    address_id: int | None
    role: str | None


@dataclass(frozen=True, slots=True)
class CollectionHistoryItem:
    task_id: int
    session_id: int
    site_id: int
    operation: str
    source_id: int | None
    generation_id: int | None
    device_id: int | None
    address_id: int | None
    role: str | None
    observed_at_ns: int
    outcome: str
    fact_count: int | None
    raw_receipt_sha256: str | None
    raw_file_id: str | None
    receipt_file_id: str | None
    raw_locator: str | None


@dataclass(frozen=True, slots=True)
class CollectionTaskStatus:
    task_id: int
    session_id: int
    operation: str
    state: str
    outcome: str | None
    fact_count: int | None
    completed_at_ns: int | None
    raw_receipt_sha256: str | None = None


def _positive(value: int, label: str) -> int:
    try:
        return require_id(value)
    except ValueError:
        raise ValueError(f"{label} must be a positive integer") from None


def _require_collection_domains(site: _ReadOnlySite, *domains: str) -> None:
    if not isinstance(site, _ReadOnlySite) or not site.active():
        raise ValueError("persistent collection lease is not active")
    if not all(domain in site.domains for domain in domains):
        # A live Static Catalog intentionally owns only Static. Never fall
        # through to opening another domain directly by its filesystem path.
        raise ValueError("persistent collection domain is not admitted by the active lease")
    from netconsole.repositories.v2_fit_ap_static_schema import FIT_AP_SPLIT_SITE_VERSION

    if site.site_schema not in (_SCHEMA_VERSION, FIT_AP_SPLIT_SITE_VERSION):
        raise ValueError("unsupported admitted collection site version")
    if site.site_schema == FIT_AP_SPLIT_SITE_VERSION:
        # Consume only the version carried by the already admitted lease; never
        # discover/upgrade a version from one file or relax a mixed-store site.
        for domain in ("static", "dynamic", "tasks", "history"):
            if domain not in site.domains:
                raise ValueError("split collection requires all four admitted domains")
            with closing(site._open(domain)):
                pass


def _require_collection_read_domains(site, *domains: str) -> None:
    # Verified stopped-copy sites hold manifest-pinned read-only SQLite
    # connection custody and shutdown tracking. They may read, never enter
    # the normal writable collection transaction paths above.
    from netconsole.repositories.v2_integer_site_copy_read import _StoppedCopyReadLease

    if isinstance(site, _ReadOnlySite):
        _require_collection_domains(site, *domains)
        return
    if type(site) is not _StoppedCopyReadLease or not site.active():
        raise ValueError("persistent collection lease is not active")
    if not all(domain in site.domains for domain in domains):
        raise ValueError("persistent collection domain is not admitted by the active lease")


def _validate_scope(
    site: _ReadOnlySite, operation: str, session_id: int | None, source_id: int | None, generation_id: int | None,
    device_id: int | None, address_id: int | None, role: str | None,
) -> tuple[int | None, ...]:
    _require_collection_domains(site, "tasks")
    if operation not in _OPERATIONS:
        raise ValueError("unsupported V2 collection operation")
    if operation == "SYSLOG":
        if any(value is not None for value in (source_id, generation_id, device_id, address_id, role)):
            raise ValueError("site-level Syslog admission cannot carry a device target")
    else:
        if role not in _ROLES or any(value is None for value in (source_id, generation_id, device_id, address_id)):
            raise ValueError("collection admission requires an explicit integer target")
    values = [_positive(site.site_id, "site_id")]
    values.append(None if session_id is None else _positive(session_id, "session_id"))
    values.extend(
        None if value is None else _positive(value, name)
        for value, name in ((source_id, "source_id"), (generation_id, "generation_id"),
                            (device_id, "device_id"), (address_id, "address_id"))
    )
    values.append(role)
    return tuple(values)


def _commit_collection_transaction(
    db: sqlite3.Connection, site: _ReadOnlySite, scope: str, *, wait_for_readers: bool,
) -> None:
    # A rollback-journal reader can block COMMIT after all rows are staged.
    # SQLite leaves a BUSY COMMIT open. Retry that commit without rerunning writes.
    deadline = monotonic() + _COMMIT_READER_WAIT_SECONDS if wait_for_readers else 0.0
    while True:
        if not site.active():
            raise ValueError(f"persistent collection {scope} lease ended before commit")
        try:
            db.execute("COMMIT")
            return
        except sqlite3.OperationalError as error:
            if (not wait_for_readers or getattr(error, "sqlite_errorcode", None) != sqlite3.SQLITE_BUSY
                    or not db.in_transaction):
                raise
            remaining = deadline - monotonic()
            if remaining <= 0:
                raise
            site.closed.wait(min(0.025, remaining))


@contextmanager
def _tasks_transaction(site: _ReadOnlySite, *, wait_for_readers: bool = False) -> Iterator[sqlite3.Connection]:
    with site.transaction_guard():
        _require_collection_domains(site, "tasks")
        path = site.directory / "tasks.sqlite3"
        _no_live_journals(path)
        with closing(sqlite3.connect(path.as_uri() + "?mode=rw", uri=True, isolation_level=None, timeout=0)) as db:
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("PRAGMA synchronous=FULL")
            if db.execute("PRAGMA journal_mode").fetchone() != ("delete",):
                raise ValueError("persistent collection Tasks requires DELETE rollback journal mode")
            if db.execute("SELECT site_id,domain,version FROM site_meta LIMIT 2").fetchall() != [
                (site.site_id, "tasks", site.site_schema),
            ]:
                raise ValueError("persistent collection Tasks identity mismatch")
            db.execute("BEGIN IMMEDIATE")
            try:
                _verify_collection_schema(db, "tasks")
                yield db
                _commit_collection_transaction(db, site, "Tasks", wait_for_readers=wait_for_readers)
            except BaseException:
                if db.in_transaction:
                    db.execute("ROLLBACK")
                raise


@contextmanager
def _tasks_history_transaction(
    site: _ReadOnlySite, *, include_dynamic: bool = False, wait_for_readers: bool = False,
) -> Iterator[sqlite3.Connection]:
    """Commit the shared Tasks/History terminal state as one SQLite unit."""
    with site.transaction_guard():
        _require_collection_domains(site, "tasks", "history")
        tasks_path = site.directory / "tasks.sqlite3"
        history_path = site.directory / "history.sqlite3"
        _no_live_journals(tasks_path)
        _no_live_journals(history_path)
        if include_dynamic:
            _require_collection_domains(site, "dynamic")
            dynamic_path = site.directory / "dynamic.sqlite3"
            _no_live_journals(dynamic_path)
        with closing(sqlite3.connect(tasks_path.as_uri() + "?mode=rw", uri=True, isolation_level=None, timeout=0)) as db:
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("PRAGMA synchronous=FULL")
            if db.execute("PRAGMA journal_mode").fetchone() != ("delete",):
                raise ValueError("persistent collection Tasks requires DELETE rollback journal mode")
            if db.execute("SELECT site_id,domain,version FROM site_meta LIMIT 2").fetchall() != [
                (site.site_id, "tasks", site.site_schema),
            ]:
                raise ValueError("persistent collection Tasks identity mismatch")
            db.execute("ATTACH DATABASE ? AS history_db", (history_path.as_uri() + "?mode=rw",))
            try:
                if db.execute("PRAGMA history_db.journal_mode").fetchone() != ("delete",):
                    raise ValueError("persistent collection History requires DELETE rollback journal mode")
                if db.execute("SELECT site_id,domain,version FROM history_db.site_meta LIMIT 2").fetchall() != [
                    (site.site_id, "history", site.site_schema),
                ]:
                    raise ValueError("persistent collection History identity changed before commit")
                _verify_collection_schema(db, "history", schema="history_db")
                if include_dynamic:
                    # Callers opt in while holding a verified Dynamic pin.
                    # Keep on-disk Tasks as the SQLite main database.
                    db.execute("ATTACH DATABASE ? AS dynamic_db", (dynamic_path.as_uri() + "?mode=rw",))
                    if db.execute("PRAGMA dynamic_db.journal_mode").fetchone() != ("delete",):
                        raise ValueError("persistent collection Dynamic requires DELETE rollback journal mode")
                    if db.execute("SELECT site_id,domain,version FROM dynamic_db.site_meta LIMIT 2").fetchall() != [
                        (site.site_id, "dynamic", site.site_schema),
                    ]:
                        raise ValueError("persistent collection Dynamic identity changed before commit")
                    db.execute("PRAGMA history_db.synchronous=FULL")
                    db.execute("PRAGMA dynamic_db.synchronous=FULL")
                db.execute("BEGIN IMMEDIATE")
                try:
                    _verify_collection_schema(db, "tasks")
                    yield db
                    _commit_collection_transaction(db, site, "Tasks/History", wait_for_readers=wait_for_readers)
                except BaseException:
                    if db.in_transaction:
                        db.execute("ROLLBACK")
                    raise
            finally:
                if not include_dynamic:
                    db.execute("DETACH DATABASE history_db")


def admit_collection_task(
    site: _ReadOnlySite, *, operation: str, session_id: int | None, source_id: int | None, generation_id: int | None,
    device_id: int | None, address_id: int | None, role: str | None, admitted_at_ns: int | None = None,
) -> CollectionAdmission:
    values = _validate_scope(site, operation, session_id, source_id, generation_id, device_id, address_id, role)
    stamp = _positive(time_ns() if admitted_at_ns is None else admitted_at_ns, "admitted_at_ns")
    with _tasks_transaction(site) as db:
        if operation == "CONFIG_SAVE_FORCE" and _has_unresolved_config_save_force(db, values[4]):
            raise PermissionError("an earlier configuration save still requires resolution for this device")
        return _insert_collection_admission(db, values, operation, role, stamp)


def _insert_collection_admission(db, values, operation, role, stamp) -> CollectionAdmission:
    if values[1] is not None and db.execute("SELECT 1 FROM sessions WHERE session_id=?", (values[1],)).fetchone() is not None:
        raise ValueError("collection session_id is already bound")
    task_id = _positive(db.execute("INSERT INTO tasks(state) VALUES ('ADMITTED')").lastrowid, "task_id")
    if values[1] is None:
        session_id = _positive(db.execute(
            "INSERT INTO sessions(task_id,source_id,generation_id) VALUES (?,?,?)",
            (task_id, values[2], values[3]),
        ).lastrowid, "session_id")
    else:
        session_id = values[1]
        db.execute(
            "INSERT INTO sessions(session_id,task_id,source_id,generation_id) VALUES (?,?,?,?)",
            (session_id, task_id, values[2], values[3]),
        )
    db.execute(
        """INSERT INTO collection_admissions(
            task_id,session_id,operation,source_id,generation_id,device_id,address_id,role,admitted_at_ns
        ) VALUES (?,?,?,?,?,?,?,?,?)""",
        (task_id, session_id, operation, values[2], values[3], values[4], values[5], role, stamp),
    )
    return CollectionAdmission(values[0], task_id, session_id, operation, values[2], values[3], values[4], values[5], role)


def admit_running_native_syslog_segment(site: _ReadOnlySite) -> CollectionAdmission:
    """Atomically admit, claim and start this synchronous native Raw writer.

    The caller already owns the admitted site/run and serialized segment.
    The same FULL Tasks transaction commits all lifecycle evidence before
    returning; no Raw file can be allocated using a partly admitted task.
    """
    operation = "SYSLOG"
    values = _validate_scope(site, operation, None, None, None, None, None, None)
    stamp = _positive(time_ns(), "admitted_at_ns")
    with _tasks_transaction(site) as db:
        admission = _insert_collection_admission(db, values, operation, None, stamp)
        _transition_collection_task_in_transaction(db, admission, "ADMITTED", "DISPATCH_CLAIMED")
        _transition_collection_task_in_transaction(db, admission, "DISPATCH_CLAIMED", "RUNNING")
        return admission


def admit_running_native_heartbeat_window(
    site: _ReadOnlySite, *, slot_count: int, source_id: int, generation_id: int,
    device_id: int, address_id: int, role: str, resident_execution=None, run_id: int | None = None,
) -> tuple[CollectionAdmission, ...]:
    """Commit every slot in one preflighted Heartbeat window with its resident origin, if present."""
    from netconsole.repositories.v2_resident_probe_execution import record_resident_probe_admission
    if type(slot_count) is not int or not 1 <= slot_count <= MAX_NATIVE_HEARTBEAT_SLOTS:
        raise ValueError("Heartbeat admission requires a bounded slot count")
    operation = "HEARTBEAT"
    values = _validate_scope(site, operation, None, source_id, generation_id, device_id, address_id, role)
    stamp = _positive(time_ns(), "admitted_at_ns")
    with _tasks_transaction(site) as db:
        admissions = tuple(_insert_collection_admission(db, values, operation, role, stamp) for _ in range(slot_count))
        for sequence, admission in enumerate(admissions, start=1):
            _transition_collection_task_in_transaction(db, admission, "ADMITTED", "DISPATCH_CLAIMED")
            _transition_collection_task_in_transaction(db, admission, "DISPATCH_CLAIMED", "RUNNING")
            if resident_execution is not None:
                record_resident_probe_admission(db, resident_execution, admission, run_id=run_id, slot_number=sequence)
        return admissions


def bind_existing_collection_task(
    site: _ReadOnlySite, *, task_id: int, session_id: int, operation: str,
    source_id: int, generation_id: int, device_id: int, address_id: int, role: str,
    admitted_at_ns: int | None = None,
) -> CollectionAdmission:
    """Attach an already-admitted mature task to the shared collector index."""
    task = _positive(task_id, "task_id")
    values = _validate_scope(site, operation, session_id, source_id, generation_id, device_id, address_id, role)
    stamp = _positive(time_ns() if admitted_at_ns is None else admitted_at_ns, "admitted_at_ns")
    expected = (task, values[1], operation, values[2], values[3], values[4], values[5], role)
    with _tasks_transaction(site, wait_for_readers=operation == "AC_MESH_LINK") as db:
        row = db.execute(
            """SELECT t.task_id,s.session_id,s.source_id,s.generation_id,ca.operation,ca.source_id,
                      ca.generation_id,ca.device_id,ca.address_id,ca.role
               FROM tasks AS t JOIN sessions AS s ON s.task_id=t.task_id
               LEFT JOIN collection_admissions AS ca ON ca.task_id=t.task_id
               WHERE t.task_id=? AND s.session_id=?""", (task, values[1]),
        ).fetchone()
        if row is None or row[:4] != (task, values[1], values[2], values[3]):
            raise ValueError("existing collection task/session scope differs")
        existing = row[4:]
        if existing != (None, None, None, None, None, None) and existing != expected[2:]:
            raise ValueError("existing collection admission scope differs")
        if existing == (None, None, None, None, None, None):
            db.execute(
                """INSERT INTO collection_admissions(
                    task_id,session_id,operation,source_id,generation_id,device_id,address_id,role,admitted_at_ns
                ) VALUES (?,?,?,?,?,?,?,?,?)""",
                (task, values[1], operation, values[2], values[3], values[4], values[5], role, stamp),
            )
    return CollectionAdmission(values[0], task, values[1], operation, values[2], values[3], values[4], values[5], role)


def _require_admission_identity(site: _ReadOnlySite, admission: CollectionAdmission) -> None:
    if type(admission) is not CollectionAdmission or admission.site_id != site.site_id:
        raise ValueError("collection task is outside the active site")
    _positive(admission.site_id, "site_id")
    _positive(admission.task_id, "task_id")
    _positive(admission.session_id, "session_id")
    _validate_scope(
        site, admission.operation, admission.session_id, admission.source_id, admission.generation_id,
        admission.device_id, admission.address_id, admission.role,
    )


def _require_committed_admission(db: sqlite3.Connection, admission: CollectionAdmission) -> None:
    # Check the persisted target and the session's owning task/source inside
    # the transaction. A stale admission must not terminalize another target
    # merely because its integer task ID happens to be valid in this site.
    row = db.execute(
        """SELECT ca.task_id,ca.session_id,ca.operation,ca.source_id,ca.generation_id,
                  ca.device_id,ca.address_id,ca.role,s.task_id,s.source_id,s.generation_id
           FROM collection_admissions AS ca JOIN sessions AS s USING(session_id)
           WHERE ca.task_id=?""", (admission.task_id,),
    ).fetchone()
    if row != (
        admission.task_id, admission.session_id, admission.operation, admission.source_id,
        admission.generation_id, admission.device_id, admission.address_id, admission.role,
        admission.task_id, admission.source_id, admission.generation_id,
    ):
        raise ValueError("collection task scope changed")


def transition_collection_task(site: _ReadOnlySite, admission: CollectionAdmission, *, expected: str, state: str) -> None:
    _require_admission_identity(site, admission)
    if expected not in {"ADMITTED", "DISPATCH_CLAIMED", "RUNNING"} or state not in {
        "DISPATCH_CLAIMED", "RUNNING", "COMPLETED", "RAW_ONLY", "FAILED", "CANCELLED", "DRAIN_UNCONFIRMED",
    }:
        raise ValueError("invalid collection task transition")
    with _tasks_transaction(site) as db:
        _transition_collection_task_in_transaction(db, admission, expected, state)


def _transition_collection_task_in_transaction(db, admission, expected, state) -> None:
    _require_committed_admission(db, admission)
    if db.execute("UPDATE tasks SET state=? WHERE task_id=? AND state=?", (state, admission.task_id, expected)).rowcount != 1:
        raise ValueError("collection task state changed")
    if state == "RUNNING":
        db.execute(
            "UPDATE collection_admissions SET started_at_ns=? WHERE task_id=? AND started_at_ns IS NULL",
            (time_ns(), admission.task_id),
        )

def finish_collection_task(
    site: _ReadOnlySite, admission: CollectionAdmission, *, outcome: str, fact_count: int | None = None,
    raw_receipt_sha256: str | None = None, raw_file_id: str | None = None,
    receipt_file_id: str | None = None, raw_locator: str | None = None, error_code: str | None = None,
    observed_at_ns: int | None = None, advance_task_state: bool = True,
    config_facts: tuple[tuple[str, str, int, int], ...] | None = None, config_raw_sha256: str | None = None,
    wait_for_readers: bool = False,
) -> None:
    prepared = _prepare_collection_finish(
        site, admission, outcome=outcome, fact_count=fact_count,
        raw_receipt_sha256=raw_receipt_sha256, raw_file_id=raw_file_id,
        receipt_file_id=receipt_file_id, raw_locator=raw_locator, error_code=error_code,
        observed_at_ns=observed_at_ns, advance_task_state=advance_task_state,
        config_facts=config_facts, config_raw_sha256=config_raw_sha256,
    )
    with _tasks_history_transaction(site, wait_for_readers=wait_for_readers) as db:
        _commit_collection_finish(db, site, admission, **prepared)


def bind_collection_fit_ap_subject(site, admission, subject) -> None:
    """Bind one exact observed AP without replacing the AC execution endpoint."""
    from netconsole.repositories.v2_persistent_fit_ap_subjects import bind_subject_in_transaction

    _require_admission_identity(site, admission)
    with site.transaction_guard(), _tasks_transaction(site) as db:
        state = db.execute("SELECT state FROM tasks WHERE task_id=?", (admission.task_id,)).fetchone()
        if state is None or state[0] not in {"ADMITTED", "DISPATCH_CLAIMED", "RUNNING"}:
            raise ValueError("AP subjects must be frozen before collection terminalization")
        bind_subject_in_transaction(db, site, admission, subject)


def _prepare_collection_finish(
    site: _ReadOnlySite, admission: CollectionAdmission, *, outcome: str, fact_count: int | None = None,
    raw_receipt_sha256: str | None = None, raw_file_id: str | None = None,
    receipt_file_id: str | None = None, raw_locator: str | None = None, error_code: str | None = None,
    observed_at_ns: int | None = None, advance_task_state: bool = True,
    config_facts: tuple[tuple[str, str, int, int], ...] | None = None, config_raw_sha256: str | None = None,
) -> dict:
    _require_admission_identity(site, admission)
    if outcome not in {"OBSERVED", "RAW_ONLY", "FAILED", "CANCELLED", "DRAIN_UNCONFIRMED", "UNCONFIRMED"}:
        raise ValueError("invalid collection task outcome")
    if fact_count is not None and (type(fact_count) is not int or fact_count < 0):
        raise ValueError("invalid collection fact count")
    if outcome == "UNCONFIRMED" and admission.operation != "CONFIG_SAVE_FORCE":
        raise ValueError("UNCONFIRMED is reserved for an admitted controlled configuration write")
    if admission.operation == "CONFIG_SAVE_FORCE":
        if not advance_task_state:
            raise ValueError("configuration write must finish Tasks and History together")
        if outcome not in {"OBSERVED", "FAILED", "CANCELLED", "UNCONFIRMED"}:
            raise ValueError("configuration write result must preserve its exact outcome")
        if (outcome == "OBSERVED" and fact_count != 0) or (outcome != "OBSERVED" and fact_count is not None):
            raise ValueError("configuration write cannot claim collection Facts")
    for value, pattern, label in (
        (raw_receipt_sha256, _HEX64, "raw receipt digest"),
        (raw_file_id, _HEX32, "raw file identity"), (receipt_file_id, _HEX32, "receipt file identity"),
    ):
        if value is not None and (type(value) is not str or pattern.fullmatch(value) is None):
            raise ValueError(f"invalid {label}")
    raw_binding = (raw_receipt_sha256, raw_file_id, receipt_file_id, raw_locator)
    if outcome == "UNCONFIRMED" and any(value is None for value in raw_binding):
        raise ValueError("UNCONFIRMED configuration write requires retained Raw attempt evidence")
    if admission.operation == "CONFIG_SAVE_FORCE" and outcome == "OBSERVED" and any(
        value is None for value in raw_binding
    ):
        raise ValueError("confirmed configuration write requires committed Raw evidence")
    if admission.operation == "QUICK_PING" and any(value is not None for value in raw_binding):
        raise ValueError("Quick Ping receipts belong to its dedicated completion proof")
    if any(value is not None for value in raw_binding) and any(value is None for value in raw_binding):
        raise ValueError("collection Raw binding must include its receipt, file identities, and locator together")
    if raw_locator is not None and (
        type(raw_locator) is not str or not raw_locator or len(raw_locator) > 255
        or Path(raw_locator).is_absolute() or ".." in Path(raw_locator).parts
    ):
        raise ValueError("invalid Raw locator")
    completed = _positive(time_ns() if observed_at_ns is None else observed_at_ns, "observed_at_ns")
    state = {"OBSERVED": "COMPLETED", "RAW_ONLY": "RAW_ONLY", "FAILED": "FAILED",
             "CANCELLED": "CANCELLED", "DRAIN_UNCONFIRMED": "DRAIN_UNCONFIRMED",
             "UNCONFIRMED": "UNCONFIRMED"}[outcome]
    facts = ()
    if admission.operation == "CONFIG_SNAPSHOT" and outcome == "OBSERVED":
        if (type(config_facts) is not tuple or len(config_facts) != 2 or fact_count != 2
                or type(config_raw_sha256) is not str or not _HEX64.fullmatch(config_raw_sha256)
                or any(value is None for value in (raw_receipt_sha256, raw_file_id, receipt_file_id, raw_locator))
                or any(type(row) is not tuple or len(row) != 4 or type(row[1]) is not str
                       or not _HEX64.fullmatch(row[1]) or type(row[2]) is not int or not 0 < row[2] <= 1024*1024
                       or type(row[3]) is not int or not 0 < row[3] <= row[2] for row in config_facts)
                or tuple(row[0] for row in config_facts) != ("running", "saved")):
            raise ValueError("configuration OBSERVED requires exact two raw-backed configuration Facts")
        facts = config_facts
    elif config_facts is not None or config_raw_sha256 is not None:
        raise ValueError("configuration Facts cannot be supplied to another operation or outcome")
    return dict(outcome=outcome, fact_count=fact_count, raw_receipt_sha256=raw_receipt_sha256,
                raw_file_id=raw_file_id, receipt_file_id=receipt_file_id, raw_locator=raw_locator,
                error_code=error_code, completed=completed, state=state, facts=facts,
                config_raw_sha256=config_raw_sha256, advance_task_state=advance_task_state)


def _commit_collection_finish(db, site, admission, *, outcome, fact_count, raw_receipt_sha256,
                              raw_file_id, receipt_file_id, raw_locator, error_code, completed,
                              state, facts, config_raw_sha256, advance_task_state):
    _require_committed_admission(db, admission)
    if admission.operation != "QUICK_PING" and outcome in {"OBSERVED", "RAW_ONLY", "UNCONFIRMED"} and any(
        value is None
        for value in (raw_receipt_sha256, raw_file_id, receipt_file_id, raw_locator)
    ):
        raise ValueError("successful collection completion requires a committed Raw binding")
    if outcome == "OBSERVED" and fact_count is None:
        raise ValueError("OBSERVED collection completion requires a Facts count")
    existing = db.execute(
        """SELECT task_id,session_id,site_id,operation,source_id,generation_id,device_id,address_id,role,
           observed_at_ns,outcome,fact_count,raw_receipt_sha256,raw_file_id,receipt_file_id,raw_locator
           FROM history_db.collection_history_index WHERE task_id=?""", (admission.task_id,),
    ).fetchone()
    persisted = db.execute(
        """SELECT completed_at_ns,outcome,fact_count,raw_receipt_sha256,raw_file_id,receipt_file_id,raw_locator,error_code
           FROM collection_admissions WHERE task_id=?""", (admission.task_id,),
    ).fetchone()
    if persisted is None:
        raise ValueError("collection admission disappeared before completion")
    receipt_fields = (outcome, fact_count, raw_receipt_sha256, raw_file_id, receipt_file_id, raw_locator)
    if persisted[1] is None:
        if any(value is not None for value in persisted):
            raise ValueError("collection terminal Tasks evidence is incomplete")
    elif existing is not None:
        # Match the old receipt before any RAW_ONLY promotion can update it.
        if persisted[:-1] != existing[9:]:
            raise ValueError("collection terminal Tasks evidence differs from committed History")
    elif persisted[0] is None or persisted[1:-1] != receipt_fields:
        raise ValueError("collection terminal Tasks evidence differs from the requested History receipt")
    else:
        # An exact retry may restore a missing index with the original time.
        completed = persisted[0]
    expected = (
        admission.task_id, admission.session_id, site.site_id, admission.operation,
        admission.source_id, admission.generation_id, admission.device_id, admission.address_id,
        admission.role, completed, *receipt_fields,
    )
    if admission.operation == "CONFIG_SAVE_FORCE" and raw_locator is not None:
        if raw_file_id == receipt_file_id:
            raise ValueError("configuration write Raw file identities must be distinct")
        payload, receipt = _read_committed_collection_raw_pair(site, raw_locator, raw_receipt_sha256)
        _verify_config_save_force_attempt(site, admission, outcome, raw_locator, persisted[0] or completed, payload, receipt)
    if facts:
        from netconsole.repositories.v2_integer_foundation import _verify_exact_table, _CONFIG_SNAPSHOT_FACTS_DDL
        _verify_exact_table(db, "config_snapshot_facts", _CONFIG_SNAPSHOT_FACTS_DDL,
                            "configuration Facts", schema="history_db")
        expected_facts = tuple((
            admission.task_id, admission.session_id, site.site_id, admission.source_id,
            admission.generation_id, admission.device_id, admission.address_id, admission.role,
            completed, row[0], config_raw_sha256, row[1], row[2], row[3],
        ) for row in facts)
        old_facts = tuple(db.execute(
            "SELECT * FROM history_db.config_snapshot_facts WHERE task_id=? ORDER BY config_type", (admission.task_id,),
        ))
        if old_facts and old_facts != tuple(sorted(expected_facts, key=lambda row: row[9])):
            raise ValueError("configuration committed Facts differ from exact Raw")
        if not old_facts:
            db.executemany("INSERT INTO history_db.config_snapshot_facts VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)", expected_facts)
    if existing is None:
        db.execute(
            """INSERT INTO history_db.collection_history_index(
                task_id,session_id,site_id,operation,source_id,generation_id,device_id,address_id,role,
                observed_at_ns,outcome,fact_count,raw_receipt_sha256,raw_file_id,receipt_file_id,raw_locator
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", expected,
        )
    elif existing[0:9] + existing[12:] == expected[0:9] + expected[12:] and existing[10] == "RAW_ONLY" and outcome == "OBSERVED":
        db.execute(
            "UPDATE history_db.collection_history_index SET observed_at_ns=?,outcome='OBSERVED',fact_count=? WHERE task_id=?",
            (completed, fact_count, admission.task_id),
        )
    elif existing[0:9] + existing[10:] != expected[0:9] + expected[10:]:
        raise ValueError("collection History evidence differs from the existing committed row")
    else:
        completed = existing[9]
    resolved_error_code = error_code
    # Terminal error evidence is immutable across idempotent retries. A
    # retry without an error code must never erase the first failure
    # reason, and a different code is a conflicting receipt. RAW_ONLY to
    # OBSERVED promotion follows the same rule so the original evidence
    # remains available to recovery callers.
    if persisted[1] is not None:
        if persisted[-1] is not None and error_code is None:
            resolved_error_code = persisted[-1]
        elif persisted[-1] != error_code:
            raise ValueError("collection terminal error evidence differs")
    if db.execute(
        """UPDATE collection_admissions SET completed_at_ns=?,outcome=?,fact_count=?,raw_receipt_sha256=?,
           raw_file_id=?,receipt_file_id=?,raw_locator=?,error_code=? WHERE task_id=?""",
        (completed, outcome, fact_count, raw_receipt_sha256, raw_file_id, receipt_file_id, raw_locator, resolved_error_code, admission.task_id),
    ).rowcount != 1:
        raise ValueError("collection admission disappeared before completion")
    if admission.operation == "AC_FIT_AP_RESOURCES" and db.execute(
        "SELECT 1 FROM sqlite_schema WHERE name='collection_fit_ap_subjects' AND type='table'"
    ).fetchone():
        from netconsole.repositories.v2_persistent_fit_ap_subjects import copy_subjects_to_history, verify_subject_receipt

        if outcome == "OBSERVED":
            verify_subject_receipt(db, site, admission, raw_locator=raw_locator,
                                  raw_receipt_sha256=raw_receipt_sha256, completed=completed)
        copy_subjects_to_history(db, admission, raw_receipt_sha256=raw_receipt_sha256,
                                 verified=outcome == "OBSERVED")
    if not advance_task_state:
        return
    current = db.execute("SELECT state FROM tasks WHERE task_id=?", (admission.task_id,)).fetchone()
    if current == (state,):
        return
    if current == ("RAW_ONLY",) and state == "COMPLETED":
        if db.execute("UPDATE tasks SET state='COMPLETED' WHERE task_id=? AND state='RAW_ONLY'", (admission.task_id,)).rowcount != 1:
            raise ValueError("collection task RAW_ONLY promotion changed")
        return
    if admission.operation == "QUICK_PING" and current == ("DISPATCH_CLAIMED",) and state == "COMPLETED":
        if db.execute(
            "UPDATE tasks SET state='COMPLETED' WHERE task_id=? AND state='DISPATCH_CLAIMED'",
            (admission.task_id,),
        ).rowcount != 1:
            raise ValueError("Quick Ping task dispatch state changed")
        return
    if current in {("ADMITTED",), ("DISPATCH_CLAIMED",)} and state in {
        "FAILED", "CANCELLED", "DRAIN_UNCONFIRMED",
    }:
        if db.execute(
            "UPDATE tasks SET state=? WHERE task_id=? AND state=?",
            (state, admission.task_id, current[0]),
        ).rowcount != 1:
            raise ValueError("collection task early terminal transition changed")
        return
    if current != ("RUNNING",) or db.execute(
        "UPDATE tasks SET state=? WHERE task_id=? AND state='RUNNING'", (state, admission.task_id),
    ).rowcount != 1:
        raise ValueError("collection task is not running")


@dataclass(frozen=True, slots=True)
class NativeSyslogRawFinalization:
    admission: CollectionAdmission
    fact_count: int
    raw_receipt_sha256: str
    raw_file_id: str
    receipt_file_id: str
    raw_locator: str


NATIVE_SYSLOG_RAW_FINALIZATION_BATCH = 8


def finish_native_syslog_raw_batch(site, entries: tuple[NativeSyslogRawFinalization, ...]):
    """Publish only verified closed Raw segments as a bounded Tasks/History unit.

    The native owner has sealed each pair and verified its closed run marker;
    no Facts claim is made. A failure rolls back this entire bounded group.
    The normal task transition and persisted admission checks are unchanged.
    """
    plans = _prepare_native_syslog_finalization_group(
        site,entries,outcome="RAW_ONLY",limit=NATIVE_SYSLOG_RAW_FINALIZATION_BATCH)
    with _tasks_history_transaction(site) as db:
        for admission,prepared in plans:
            _commit_collection_finish(db,site,admission,**prepared)


def _prepare_native_syslog_finalization_group(site, entries, *, outcome, limit):
    if type(entries) is not tuple or not 1 <= len(entries) <= limit:
        raise ValueError("native Syslog completion group outside the bound")
    plans = []
    prior = None
    ids = set()
    file_ids = set()
    for entry in entries:
        if (type(entry) is not NativeSyslogRawFinalization or type(entry.admission) is not CollectionAdmission
                or entry.admission.operation != "SYSLOG" or type(entry.fact_count) is not int
                or not 1<=entry.fact_count<=64 or type(entry.raw_locator) is not str):
            raise ValueError("native Syslog Raw completion requires exact segment scope")
        match = re.fullmatch(r"(syslog/run-[1-9][0-9]{0,18}-session-[1-9][0-9]{0,18}-stream-[1-9][0-9]{0,18})/([1-9][0-9]{0,18})\.raw", entry.raw_locator)
        if match is None or (prior is not None and (match[1],int(match[2])) != (prior[0],prior[1]+1)):
            raise ValueError("native Syslog Raw completion segments must be consecutive in one run")
        prior=(match[1],int(match[2]))
        if entry.admission.task_id in ids:
            raise ValueError("duplicate native Syslog Raw completion task")
        ids.add(entry.admission.task_id)
        prepared = _prepare_collection_finish(site,entry.admission,outcome=outcome,fact_count=entry.fact_count,
            raw_receipt_sha256=entry.raw_receipt_sha256,raw_file_id=entry.raw_file_id,
            receipt_file_id=entry.receipt_file_id,raw_locator=entry.raw_locator)
        if (not _HEX64.fullmatch(entry.raw_receipt_sha256 or "") or not _HEX32.fullmatch(entry.raw_file_id or "")
                or not _HEX32.fullmatch(entry.receipt_file_id or "") or entry.raw_file_id==entry.receipt_file_id
                or file_ids.intersection((entry.raw_file_id,entry.receipt_file_id))):
            raise ValueError("native Syslog Raw completion identities differ")
        file_ids.update((entry.raw_file_id,entry.receipt_file_id))
        plans.append((entry.admission,prepared))
    return tuple(plans)


def finish_native_syslog_observed_batch(site, entries: tuple[NativeSyslogRawFinalization, ...]):
    """Advance only the exact Raw-only group with previously verified committed Facts."""
    from netconsole.repositories.v2_persistent_syslog_facts import NATIVE_SYSLOG_FACTS_GROUP
    plans = _prepare_native_syslog_finalization_group(
        site,entries,outcome="OBSERVED",limit=NATIVE_SYSLOG_FACTS_GROUP)
    from netconsole.repositories.v2_integer_foundation import _verify_exact_table, _SYSLOG_FACTS_DDL
    with _tasks_history_transaction(site) as db:
        _verify_exact_table(db,"syslog_facts",_SYSLOG_FACTS_DDL,"Syslog Facts",schema="history_db")
        for admission,prepared in plans:
            current=db.execute(
                "SELECT t.state,ca.outcome,ca.fact_count FROM tasks AS t JOIN collection_admissions AS ca USING(task_id) WHERE task_id=?",
                (admission.task_id,),
            ).fetchone()
            prior=db.execute(
                "SELECT outcome,fact_count FROM history_db.collection_history_index WHERE task_id=?",
                (admission.task_id,),
            ).fetchone()
            if current != ("RAW_ONLY","RAW_ONLY",prepared["fact_count"]) or prior != ("RAW_ONLY",prepared["fact_count"]):
                raise ValueError("Syslog observed group requires prior exact Raw-only task")
            match=re.fullmatch(r"syslog/run-(\d+)-session-(\d+)-stream-(\d+)/(\d+)\.raw",prepared["raw_locator"])
            run,session,stream,segment=(_positive(int(value),"Syslog segment locator identity") for value in match.groups())
            # The owner already cold-read exact Facts with original Raw; also
            # require all rows and receipt identity inside the promotion unit.
            count=db.execute(
                """SELECT count(*),sum(CASE WHEN receipt_sha256=? AND run_id=? THEN 1 ELSE 0 END)
                   FROM history_db.syslog_facts WHERE session_id=? AND raw_stream_id=? AND segment_id=?""",
                (prepared["raw_receipt_sha256"],run,session,stream,segment),
            ).fetchone()
            if count != (prepared["fact_count"],prepared["fact_count"]):
                raise ValueError("Syslog observed group committed Facts differ")
            _commit_collection_finish(db,site,admission,**prepared)
    # One independent cold Tasks reader, exact per segment before returning
    # timestamps to the runtime. No uncommitted promotion is reported.
    _require_collection_read_domains(site,"tasks")
    with site.transaction_guard(), closing(site._open("tasks")) as db:
        db.execute("BEGIN")
        _verify_collection_schema(db,"tasks")
        completed=[]
        for admission,prepared in plans:
            row=db.execute(
                "SELECT ca.session_id,ca.operation,t.state,ca.outcome,ca.fact_count,ca.completed_at_ns "
                "FROM collection_admissions AS ca JOIN tasks AS t USING(task_id) WHERE ca.task_id=?",
                (admission.task_id,),
            ).fetchone()
            if row != (admission.session_id,"SYSLOG","COMPLETED","OBSERVED",prepared["fact_count"],prepared["completed"]):
                raise ValueError("Syslog observed group cold Tasks readback unconfirmed")
            completed.append(row[-1])
    if not site.active():
        raise ValueError("Syslog observed group Tasks lease ended during query")
    return tuple(completed)


def confirm_collection_drain(
    site: _ReadOnlySite, admission: CollectionAdmission, *, confirmed_at_ns: int, wait_for_readers: bool = False,
) -> int:
    """Trusted owner proved a previously uncertain actual native SSH exit.

    Resolve only that exact failed task. Preserve Raw references and the
    original observation/completion timestamp; original close failure and
    its later confirmation remain durable in the admission error_code.
    No Facts or successful outcome can be manufactured by this transition.
    """
    _require_admission_identity(site, admission)
    confirmed_at_ns = _positive(confirmed_at_ns, "confirmed_at_ns")
    prefix = _HOST_CLOSE_CONFIRMED_PREFIX
    with _tasks_history_transaction(site, wait_for_readers=wait_for_readers) as db:
        _require_committed_admission(db, admission)
        current = db.execute(
            """SELECT t.state,ca.outcome,ca.completed_at_ns,ca.fact_count,
               ca.raw_receipt_sha256,ca.raw_file_id,ca.receipt_file_id,ca.raw_locator,ca.error_code
               FROM collection_admissions ca JOIN tasks t USING(task_id) WHERE ca.task_id=?""",
            (admission.task_id,),
        ).fetchone()
        history = db.execute(
            """SELECT task_id,session_id,site_id,operation,source_id,generation_id,device_id,address_id,role,
               outcome,observed_at_ns,fact_count,raw_receipt_sha256,raw_file_id,receipt_file_id,raw_locator
               FROM history_db.collection_history_index WHERE task_id=?""", (admission.task_id,),
        ).fetchone()
        expected_scope = (admission.task_id,admission.session_id,site.site_id,admission.operation,
            admission.source_id,admission.generation_id,admission.device_id,admission.address_id,admission.role)
        if (current is None or history is None or history[:9] != expected_scope or history[9:] != current[1:8]
                or current[2] is None or confirmed_at_ns < current[2] or current[3] is not None):
            raise ValueError("exact uncertain drain evidence differs from durable task/history")
        if current[:2] == ("FAILED","FAILED") and type(current[8]) is str and current[8].startswith(prefix):
            prior = current[8][len(prefix):]
            if not re.fullmatch(r"[1-9][0-9]{0,18}",prior) or int(prior) < current[2]:
                raise ValueError("existing drain-resolution evidence invalid")
            return _positive(int(prior), "prior_confirmed_at_ns")
        if current[:2] != ("DRAIN_UNCONFIRMED","DRAIN_UNCONFIRMED") or current[8] != "HOST_CLOSE_UNCONFIRMED":
            raise PermissionError("drain confirmation requires the original native close failure")
        proof = prefix + str(confirmed_at_ns)
        if db.execute("UPDATE tasks SET state='FAILED' WHERE task_id=? AND state='DRAIN_UNCONFIRMED'",
                      (admission.task_id,)).rowcount != 1:
            raise ValueError("uncertain task changed before drain confirmation")
        if db.execute("UPDATE collection_admissions SET outcome='FAILED',error_code=? WHERE task_id=? AND outcome='DRAIN_UNCONFIRMED'",
                      (proof,admission.task_id)).rowcount != 1:
            raise ValueError("uncertain admission changed before drain confirmation")
        if db.execute("UPDATE history_db.collection_history_index SET outcome='FAILED' WHERE task_id=? AND outcome='DRAIN_UNCONFIRMED'",
                      (admission.task_id,)).rowcount != 1:
            raise ValueError("uncertain History changed before drain confirmation")
        return confirmed_at_ns


_COLLECTION_TASK_STATUS_SELECT = (
    "SELECT ca.task_id,ca.session_id,ca.operation,t.state,ca.outcome,ca.fact_count,ca.completed_at_ns,"
    "ca.raw_receipt_sha256,ca.raw_file_id,ca.receipt_file_id,ca.raw_locator,ca.source_id,ca.generation_id,"
    "t.task_id,s.task_id,s.source_id,s.generation_id "
    "FROM collection_admissions AS ca LEFT JOIN tasks AS t ON t.task_id=ca.task_id "
    "LEFT JOIN sessions AS s ON s.session_id=ca.session_id"
)


def _collection_task_status(row) -> CollectionTaskStatus:
    if row[13:] != (row[0], row[0], row[11], row[12]):
        raise ValueError("persisted task session ownership differs")
    state, outcome, completed = row[3], row[4], row[6]
    raw_digest, raw_file_id, receipt_file_id, raw_locator = row[7:11]
    expected_outcome = {
        "COMPLETED": "OBSERVED", "RAW_ONLY": "RAW_ONLY", "FAILED": "FAILED",
        "CANCELLED": "CANCELLED", "DRAIN_UNCONFIRMED": "DRAIN_UNCONFIRMED",
        "UNCONFIRMED": "UNCONFIRMED",
    }.get(state)
    raw_binding = (raw_digest, raw_file_id, receipt_file_id, raw_locator)
    if state == "UNCONFIRMED" and (row[2] != "CONFIG_SAVE_FORCE" or row[5] is not None
                                      or any(value is None for value in raw_binding)):
        raise ValueError("unconfirmed Tasks row lacks exact configuration write attempt evidence")
    if expected_outcome is None:
        if outcome is not None or completed is not None or any(value is not None for value in raw_binding):
            raise ValueError("nonterminal collection Tasks row contains terminal evidence")
    elif outcome != expected_outcome or type(completed) is not int or completed <= 0:
        raise ValueError("collection Tasks terminal state differs from its persisted outcome")
    if any(value is not None for value in raw_binding) and (
        any(value is None for value in raw_binding)
        or type(raw_digest) is not str or _HEX64.fullmatch(raw_digest) is None
        or any(type(value) is not str or _HEX32.fullmatch(value) is None for value in (raw_file_id, receipt_file_id))
        or raw_file_id == receipt_file_id
        or type(raw_locator) is not str or not raw_locator or len(raw_locator) > 255
        or Path(raw_locator).is_absolute() or ".." in Path(raw_locator).parts
    ):
        raise ValueError("collection Tasks Raw receipt binding is incomplete or invalid")
    return CollectionTaskStatus(*row[:8])


def read_collection_task(site: _ReadOnlySite, task_id: int) -> CollectionTaskStatus | None:
    _require_collection_read_domains(site, "tasks")
    task_id = _positive(task_id, "task_id")
    with site.transaction_guard(), closing(site._open("tasks")) as db:
        db.execute("BEGIN")
        _verify_collection_schema(db, "tasks")
        row = db.execute(
            _COLLECTION_TASK_STATUS_SELECT + " WHERE ca.task_id=?",
            (task_id,),
        ).fetchone()
    if not site.active():
        raise ValueError("persistent collection Tasks lease ended during query")
    if row is None:
        return None
    return _collection_task_status(row)


def read_collection_tasks(site: _ReadOnlySite, task_ids: tuple[int,...] | list[int]) -> dict[int,CollectionTaskStatus]:
    """One bounded, exact-ID Tasks snapshot; no implicit history scan/cache.

    The current optical view can have 64 retained owners and 64 candidate
    preparation records before applying its 64-row display bound. Missing IDs
    remain absent, never synthesized from scheduler or previous snapshots.
    """
    _require_collection_read_domains(site,"tasks")
    if type(task_ids) not in (tuple,list) or len(task_ids)>128:
        raise ValueError("bounded collection Tasks identity set required")
    ids=tuple(_positive(task_id,"task_id") for task_id in task_ids)
    if len(set(ids))!=len(ids):
        raise ValueError("collection Tasks identities must be unique")
    if not ids:
        return {}
    with site.transaction_guard(),closing(site._open("tasks")) as db:
        db.execute("BEGIN")
        _verify_collection_schema(db,"tasks")
        placeholders=",".join("?" for _ in ids)
        rows=db.execute(_COLLECTION_TASK_STATUS_SELECT+f" WHERE ca.task_id IN ({placeholders})",ids).fetchall()
    if not site.active():
        raise ValueError("persistent collection Tasks lease ended during query")
    result = {row[0]: _collection_task_status(row) for row in rows}
    if len(result)!=len(rows) or not set(result)<=set(ids):
        raise ValueError("collection Tasks snapshot differs from exact identity set")
    return result


def require_heartbeat_device_drained(site: _ReadOnlySite, device_id: int) -> None:
    """Keep the exact device fenced across addresses, sources and generations."""
    _require_collection_domains(site, "tasks")
    device_id = _positive(device_id, "device_id")
    with site.transaction_guard(), closing(site._open("tasks")) as db:
        db.execute("BEGIN")
        _verify_collection_schema(db, "tasks")
        blocked = db.execute(
            """SELECT 1 FROM collection_admissions AS ca
               LEFT JOIN tasks AS t ON t.task_id=ca.task_id
               LEFT JOIN sessions AS s ON s.session_id=ca.session_id
               WHERE ca.operation='HEARTBEAT' AND ca.device_id=? AND (
                    t.state IS NULL OR t.state NOT IN ('COMPLETED','RAW_ONLY','FAILED','CANCELLED')
                    OR s.task_id IS NOT ca.task_id OR s.source_id IS NOT ca.source_id
                    OR s.generation_id IS NOT ca.generation_id OR ca.completed_at_ns IS NULL
                    OR ca.outcome IS NOT CASE t.state
                        WHEN 'COMPLETED' THEN 'OBSERVED' ELSE t.state END
                    OR (t.state IN ('COMPLETED','RAW_ONLY') AND (
                        ca.fact_count IS NOT CASE t.state WHEN 'COMPLETED' THEN 1 ELSE 0 END
                        OR ca.raw_receipt_sha256 IS NULL
                        OR ca.raw_file_id IS NULL OR ca.receipt_file_id IS NULL OR ca.raw_locator IS NULL
                    ))
               ) LIMIT 1""", (device_id,),
        ).fetchone()
    if not site.active() or blocked is not None:
        raise RuntimeError("Heartbeat previous device window drain unconfirmed")


def _has_unresolved_config_save_force(db, device_id):
    return db.execute(
        """SELECT 1 FROM collection_admissions AS ca LEFT JOIN tasks AS t USING(task_id)
           WHERE ca.operation='CONFIG_SAVE_FORCE' AND ca.device_id=?
             AND (t.state IS NULL OR t.state IN ('ADMITTED','DISPATCH_CLAIMED','RUNNING','UNCONFIRMED')
                  OR ca.outcome='UNCONFIRMED' OR ca.outcome IS NULL)
           LIMIT 1""",
        (device_id,),
    ).fetchone() is not None


def has_unresolved_config_save_force(site: _ReadOnlySite, device_id: int) -> bool:
    """Check the exact device, including any management address and generation."""
    device_id = _positive(device_id, "device_id")
    _require_collection_read_domains(site, "tasks")
    with site.transaction_guard(), closing(site._open("tasks")) as db:
        db.execute("BEGIN")
        _verify_collection_schema(db, "tasks")
        unresolved = _has_unresolved_config_save_force(db, device_id)
    if not site.active():
        raise ValueError("configuration save Tasks lease ended")
    return unresolved


def read_unfinished_collection_admissions_page(
    site: _ReadOnlySite, *, operation: str, after_task_id: int = 0, limit: int = 128,
) -> tuple[CollectionAdmission, ...]:
    """Read exact, unfinished admissions for fenced recovery.

    Callers must hold the operation's native exclusive guard before paging. A
    row with partial terminal evidence or a mismatched session is a conflict,
    so the complete page fails closed instead of manufacturing an admission.
    """
    _require_collection_read_domains(site, "tasks")
    if operation not in _OPERATIONS or type(after_task_id) is not int or after_task_id < 0:
        raise ValueError("invalid collection recovery cursor or operation")
    if type(limit) is not int or not 1 <= limit <= 128:
        raise ValueError("collection recovery page limit is outside its bound")
    with site.transaction_guard(), closing(site._open("tasks")) as db:
        db.execute("BEGIN")
        _verify_collection_schema(db, "tasks")
        rows = db.execute(
            """SELECT ca.task_id,ca.session_id,ca.operation,ca.source_id,ca.generation_id,
                      ca.device_id,ca.address_id,ca.role,t.state,ca.outcome,ca.fact_count,
                      ca.completed_at_ns,ca.raw_receipt_sha256,ca.raw_file_id,ca.receipt_file_id,
                      ca.raw_locator,ca.error_code,s.task_id,s.source_id,s.generation_id
               FROM collection_admissions AS ca JOIN tasks AS t USING(task_id)
               JOIN sessions AS s ON s.session_id=ca.session_id
               WHERE ca.operation=? AND t.state IN ('ADMITTED', 'DISPATCH_CLAIMED', 'RUNNING') AND ca.task_id>?
               ORDER BY ca.task_id LIMIT ?""",
            (operation, after_task_id, limit),
        ).fetchall()
    if not site.active():
        raise ValueError("persistent collection recovery lease ended during query")
    result = []
    for row in rows:
        (task_id, session_id, actual_operation, source_id, generation_id, device_id, address_id, role,
         state, outcome, fact_count, completed_at_ns, raw_receipt_sha256, raw_file_id, receipt_file_id,
         raw_locator, error_code, session_task_id, session_source_id, session_generation_id) = row
        if (state not in {"ADMITTED", "DISPATCH_CLAIMED", "RUNNING"}
                or outcome is not None or fact_count is not None or completed_at_ns is not None
                or any(value is not None for value in
                       (raw_receipt_sha256, raw_file_id, receipt_file_id, raw_locator, error_code))
                or (session_task_id, session_source_id, session_generation_id)
                != (task_id, source_id, generation_id)):
            raise PermissionError("unfinished collection admission has conflicting terminal or session evidence")
        result.append(CollectionAdmission(
            site.site_id, task_id, session_id, actual_operation, source_id, generation_id,
            device_id, address_id, role,
        ))
    return tuple(result)


def read_pending_heartbeat_recovery_page(site, *, source_id, generation_id, before_session_id):
    """Walk exact pending local Tasks by session ID, with no dependency on History coverage."""
    _require_collection_domains(site, "tasks")
    identity_scope = (require_id(source_id), require_id(generation_id))
    query_params = (*identity_scope, *identity_scope)
    cursor = ""
    if before_session_id is not None:
        cursor = " AND s.session_id < ?"
        query_params = (*query_params, require_id(before_session_id))
    with site.transaction_guard(), closing(site._open("tasks")) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        _verify_collection_schema(db, "tasks")
        rows = db.execute(
            """SELECT s.session_id,s.task_id,s.source_id,s.generation_id,ca.source_id,ca.generation_id,
                      ca.device_id,ca.address_id,ca.role,t.state,ca.outcome,ca.fact_count,ca.completed_at_ns,
                      ca.raw_receipt_sha256,ca.raw_file_id,ca.receipt_file_id,ca.raw_locator,ca.error_code
               FROM sessions AS s
               JOIN collection_admissions AS ca ON ca.session_id=s.session_id AND ca.task_id=s.task_id
               JOIN tasks AS t ON t.task_id=s.task_id
               WHERE ((ca.source_id=? AND ca.generation_id=?) OR (s.source_id=? AND s.generation_id=?))
                 AND ca.operation='HEARTBEAT' AND t.state='RUNNING'"""
            + cursor + " ORDER BY s.session_id DESC LIMIT 33", query_params,
        ).fetchall()
    if not site.active():
        raise PermissionError("Heartbeat recovery Tasks lease ended")
    page = rows[:32]
    for row in page:
        (session_id, task_id, session_source, session_generation, admission_source, admission_generation,
         device_id, address_id, role, state, outcome, fact_count, completed_at_ns, receipt_sha256,
         raw_file_id, receipt_file_id, raw_locator, error_code) = row
        if (state != "RUNNING" or (session_source, session_generation) != identity_scope
                or (admission_source, admission_generation) != identity_scope
                or any(value is not None for value in
                       (outcome, fact_count, completed_at_ns, receipt_sha256, raw_file_id,
                        receipt_file_id, raw_locator, error_code))
                or type(device_id) is not int or device_id <= 0
                or type(address_id) is not int or address_id <= 0
                or role not in _ROLES):
            raise PermissionError("Heartbeat recovery admission has partial terminal or mismatched identity evidence")
    return tuple(row[:2] + row[6:9] for row in page), rows[31][0] if len(rows) > 32 else None


def read_collection_task_summary(site: _ReadOnlySite, task_id: int) -> CollectionTaskStatus | None:
    """Use the Tasks-only exact status checks without exposing Raw metadata."""
    status = read_collection_task(site, task_id)
    return None if status is None else replace(status, raw_receipt_sha256=None)


def _require_raw_tasks_history_binding(site: _ReadOnlySite, item: CollectionHistoryItem) -> str | None:
    """Check the persisted Tasks and session owner of one closed History row."""
    _require_collection_read_domains(site, "tasks")
    with site.transaction_guard(), closing(site._open("tasks")) as db:
        db.execute("BEGIN")
        _verify_collection_schema(db, "tasks")
        task = db.execute(
            """SELECT ca.session_id,ca.operation,ca.source_id,ca.generation_id,ca.device_id,ca.address_id,ca.role,
               s.task_id,s.source_id,s.generation_id,t.state,ca.completed_at_ns,ca.outcome,ca.fact_count,
               ca.raw_receipt_sha256,ca.raw_file_id,ca.receipt_file_id,ca.raw_locator,ca.error_code
               FROM collection_admissions AS ca JOIN tasks AS t USING(task_id)
               JOIN sessions AS s ON s.session_id=ca.session_id WHERE ca.task_id=?""",
            (item.task_id,),
        ).fetchone()
    expected_state = {
        "OBSERVED": "COMPLETED",
        "RAW_ONLY": "RAW_ONLY",
        "FAILED": "FAILED",
        "CANCELLED": "CANCELLED",
        "DRAIN_UNCONFIRMED": "DRAIN_UNCONFIRMED",
        "UNCONFIRMED": "UNCONFIRMED",
    }.get(item.outcome)
    if not site.active() or expected_state is None or task is None or task[:-1] != (
        item.session_id, item.operation, item.source_id, item.generation_id, item.device_id, item.address_id, item.role,
        item.task_id, item.source_id, item.generation_id, expected_state, item.observed_at_ns, item.outcome,
        item.fact_count, item.raw_receipt_sha256, item.raw_file_id, item.receipt_file_id, item.raw_locator,
    ):
        raise PermissionError("collection Raw Tasks/History terminal binding differs")
    return task[-1]


def read_closed_collection_task(site: _ReadOnlySite, task_id: int) -> CollectionTaskStatus | None:
    """Read terminal Tasks only when its committed History row agrees exactly."""
    _require_collection_read_domains(site, "tasks", "history")
    task_id = _positive(task_id, "task_id")
    with site.transaction_guard():
        for attempt in range(2):
            status = read_collection_task(site, task_id)
            if status is None or status.state not in {
                "COMPLETED", "RAW_ONLY", "FAILED", "CANCELLED", "DRAIN_UNCONFIRMED", "UNCONFIRMED",
            }:
                return status
            if status.operation != "QUICK_PING" and status.state in {"COMPLETED", "RAW_ONLY"} and (
                    status.outcome != ("OBSERVED" if status.state == "COMPLETED" else "RAW_ONLY")
                    or status.raw_receipt_sha256 is None):
                raise ValueError("successful collection Tasks status lacks its committed Raw receipt")
            try:
                item = read_collection_history_task(site, task_id)
                if item is None:
                    raise ValueError("terminal collection Tasks row has no committed History row")
                _require_raw_tasks_history_binding(site, item)
            except (ValueError, PermissionError):
                if attempt == 0:
                    continue
                raise
            if (status.task_id, status.session_id, status.operation, status.state, status.outcome, status.fact_count,
                    status.completed_at_ns, status.raw_receipt_sha256) != (
                    item.task_id, item.session_id, item.operation,
                    {"OBSERVED": "COMPLETED", "RAW_ONLY": "RAW_ONLY", "FAILED": "FAILED",
                     "CANCELLED": "CANCELLED", "DRAIN_UNCONFIRMED": "DRAIN_UNCONFIRMED",
                     "UNCONFIRMED": "UNCONFIRMED"}.get(item.outcome),
                    item.outcome, item.fact_count, item.observed_at_ns, item.raw_receipt_sha256,
            ):
                if attempt == 0:
                    continue
                raise ValueError("terminal collection Tasks status differs from committed History")
            return status
        raise ValueError("terminal collection Tasks and History changed during read")


def read_collection_history(
    site: _ReadOnlySite, *, operation: str, device_id: int | None, address_id: int | None,
    after_observed_at_ns: int = 0, before_observed_at_ns: int | None = None, limit: int = 100,
    after_task_id: int | None = None, collection_id: int | None = None, role: str | None = None,
    include_lookahead: bool = False, receipt_sha256: str | None = None,
) -> tuple[CollectionHistoryItem, ...]:
    _require_collection_read_domains(site, "history")
    if operation not in _OPERATIONS:
        raise ValueError("invalid collection History scope")
    if receipt_sha256 is not None and (type(receipt_sha256) is not str or not _HEX64.fullmatch(receipt_sha256)):
        raise ValueError("invalid collection History receipt digest")
    if role is not None and role not in _ROLES:
        raise ValueError("invalid collection History role")
    if collection_id is not None:
        collection_id = _positive(collection_id, "collection_id")
    if operation == "SYSLOG":
        if device_id is not None or address_id is not None:
            raise ValueError("site-level Syslog History cannot carry a device target")
    elif device_id is None or address_id is None:
        raise ValueError("device History requires an integer device target")
    else:
        device_id, address_id = _positive(device_id, "device_id"), _positive(address_id, "address_id")
    if type(after_observed_at_ns) is not int:
        raise ValueError("after_observed_at_ns must be an integer timestamp")
    after_observed_at_ns = _positive(after_observed_at_ns, "after_observed_at_ns") if after_observed_at_ns else 0
    if after_task_id is not None:
        after_task_id = _positive(after_task_id, "after_task_id")
        if not after_observed_at_ns:
            raise ValueError("collection History cursor requires an observed timestamp")
    before = None if before_observed_at_ns is None else _positive(before_observed_at_ns, "before_observed_at_ns")
    if before is not None and before <= after_observed_at_ns:
        raise ValueError("invalid collection History time window")
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("bounded collection History page required")
    with site.transaction_guard(), closing(site._open("history")) as db:
        db.execute("BEGIN")
        _verify_collection_schema(db, "history")
        clauses = ["operation=?", "observed_at_ns>=?"]
        args: list[object] = [operation, after_observed_at_ns]
        if collection_id is not None:
            clauses.append("session_id=?")
            args.append(collection_id)
        if operation != "SYSLOG":
            clauses[1:1] = ["device_id=?", "address_id=?"]
            args[1:1] = [device_id, address_id]
        else:
            clauses[1:1] = ["device_id IS NULL", "address_id IS NULL"]
        if role is not None:
            clauses.append("role=?")
            args.append(role)
        if receipt_sha256 is not None:
            clauses.append("raw_receipt_sha256=?")
            args.append(receipt_sha256)
        if before is not None:
            clauses.append("observed_at_ns<?")
            args.append(before)
        if after_task_id is not None:
            # Preserve the existing inclusive lower time bound for the initial
            # page. An exact previously committed row is required for a
            # continuation; seek strictly after its composite index key.
            cursor = (after_observed_at_ns, after_task_id)
            if db.execute(
                "SELECT site_id FROM collection_history_index WHERE " + " AND ".join(clauses)
                + " AND (observed_at_ns,task_id)=(?,?) LIMIT 2", (*args, *cursor),
            ).fetchall() != [(site.site_id,)]:
                raise ValueError("collection History cursor is outside the committed selected scope")
            clauses.append("(observed_at_ns,task_id)>(?,?)")
            args.extend(cursor)
        query_limit = limit + 1 if include_lookahead else limit
        rows = db.execute(
            "SELECT task_id,session_id,site_id,operation,source_id,generation_id,device_id,address_id,role,"
            "observed_at_ns,outcome,fact_count,raw_receipt_sha256,raw_file_id,receipt_file_id,raw_locator "
            "FROM collection_history_index WHERE " + " AND ".join(clauses)
            + " ORDER BY observed_at_ns,task_id LIMIT ?", (*args, query_limit),
        ).fetchall()
    if not site.active():
        raise ValueError("persistent collection History lease ended during query")
    items = tuple(CollectionHistoryItem(*row) for row in rows)
    if any(item.site_id != site.site_id for item in items):
        raise ValueError("collection History row differs from the active site")
    return items


def read_latest_collection_history(
    site: _ReadOnlySite, *, operation: str, device_id: int, address_id: int, role: str | None = None,
) -> CollectionHistoryItem | None:
    """Read the exact newest terminal item for one enrolled collection target."""
    _require_collection_read_domains(site, "history", "tasks")
    if operation not in _OPERATIONS or operation == "SYSLOG":
        raise ValueError("device collection History operation required")
    device_id, address_id = _positive(device_id, "device_id"), _positive(address_id, "address_id")
    if role is not None and role not in _ROLES:
        raise ValueError("invalid collection History role")
    clauses = ["operation=?", "device_id=?", "address_id=?"]
    args: list[object] = [operation, device_id, address_id]
    if role is not None:
        clauses.append("role=?")
        args.append(role)
    with site.transaction_guard(), closing(site._open("history")) as db:
        db.execute("BEGIN")
        _verify_collection_schema(db, "history")
        row = db.execute(
            "SELECT task_id,session_id,site_id,operation,source_id,generation_id,device_id,address_id,role,"
            "observed_at_ns,outcome,fact_count,raw_receipt_sha256,raw_file_id,receipt_file_id,raw_locator "
            "FROM collection_history_index WHERE " + " AND ".join(clauses)
            + " ORDER BY observed_at_ns DESC,task_id DESC LIMIT 1", args,
        ).fetchone()
    if not site.active():
        raise ValueError("persistent collection lease ended during latest History query")
    if row is None:
        return None
    item = CollectionHistoryItem(*row)
    validate_collection_history_tasks_binding(site, (item,))
    return item


def validate_collection_history_tasks_binding(site: _ReadOnlySite, items: tuple[CollectionHistoryItem, ...]) -> None:
    """Fail closed when a public History page disagrees with its Tasks owner."""
    _require_collection_read_domains(site, "history", "tasks")
    if not items:
        return
    if any(type(item) is not CollectionHistoryItem or item.site_id != site.site_id for item in items):
        raise PermissionError("collection History page contains an item outside its site")
    task_ids = tuple(item.task_id for item in items)
    if len(set(task_ids)) != len(task_ids):
        raise PermissionError("collection History page contains duplicate task identities")
    placeholders = ",".join("?" for _ in task_ids)
    with site.transaction_guard(), closing(site._open("tasks")) as db:
        db.execute("BEGIN")
        _verify_collection_schema(db, "tasks")
        rows = db.execute(
            "SELECT ca.task_id,ca.session_id,ca.operation,ca.source_id,ca.generation_id,ca.device_id,ca.address_id,"
            "ca.role,t.state,ca.completed_at_ns,ca.outcome,ca.fact_count,ca.raw_receipt_sha256,ca.raw_file_id,"
            "ca.receipt_file_id,ca.raw_locator,s.task_id,s.source_id,s.generation_id "
            "FROM collection_admissions AS ca JOIN tasks AS t USING(task_id) "
            "JOIN sessions AS s ON s.session_id=ca.session_id WHERE ca.task_id IN (" + placeholders + ")",
            task_ids,
        ).fetchall()
    if not site.active() or len(rows) != len(items):
        raise PermissionError("collection History page Tasks rows are incomplete")
    by_task = {row[0]: row[1:] for row in rows}
    expected_states = {
        "OBSERVED": "COMPLETED", "RAW_ONLY": "RAW_ONLY", "FAILED": "FAILED",
        "CANCELLED": "CANCELLED", "DRAIN_UNCONFIRMED": "DRAIN_UNCONFIRMED",
        "UNCONFIRMED": "UNCONFIRMED",
    }
    for item in items:
        raw_binding = (item.raw_receipt_sha256, item.raw_file_id, item.receipt_file_id, item.raw_locator)
        if item.operation == "QUICK_PING":
            if item.outcome != "OBSERVED" or item.fact_count != 3 or any(value is not None for value in raw_binding):
                raise PermissionError("Quick Ping History must use its dedicated multi-receipt proof")
        elif item.outcome in {"OBSERVED", "RAW_ONLY", "UNCONFIRMED"}:
            if item.outcome == "UNCONFIRMED" and (item.operation != "CONFIG_SAVE_FORCE" or item.fact_count is not None):
                raise PermissionError("unconfirmed configuration write lacks exact attempt scope")
            if (type(item.raw_receipt_sha256) is not str or _HEX64.fullmatch(item.raw_receipt_sha256) is None
                    or any(type(value) is not str or _HEX32.fullmatch(value) is None
                           for value in (item.raw_file_id, item.receipt_file_id))
                    or item.raw_file_id == item.receipt_file_id
                    or type(item.raw_locator) is not str or not item.raw_locator
                    or len(item.raw_locator) > 255 or Path(item.raw_locator).is_absolute()
                    or ".." in Path(item.raw_locator).parts):
                raise PermissionError("collection History page terminal Raw binding is incomplete or invalid")
        elif any(value is not None for value in raw_binding):
            if (any(value is None for value in raw_binding)
                    or type(item.raw_receipt_sha256) is not str
                    or _HEX64.fullmatch(item.raw_receipt_sha256) is None
                    or any(type(value) is not str or _HEX32.fullmatch(value) is None
                           for value in (item.raw_file_id, item.receipt_file_id))
                    or item.raw_file_id == item.receipt_file_id
                    or type(item.raw_locator) is not str or not item.raw_locator
                    or len(item.raw_locator) > 255 or Path(item.raw_locator).is_absolute()
                    or ".." in Path(item.raw_locator).parts):
                raise PermissionError("collection History page terminal Raw binding is incomplete or invalid")
        if by_task.get(item.task_id) != (
            item.session_id, item.operation, item.source_id, item.generation_id, item.device_id, item.address_id,
            item.role, expected_states.get(item.outcome), item.observed_at_ns, item.outcome, item.fact_count,
            item.raw_receipt_sha256, item.raw_file_id, item.receipt_file_id, item.raw_locator,
            item.task_id, item.source_id, item.generation_id,
        ):
            raise PermissionError("collection History page Tasks binding differs")


def _read_bounded(path: Path, limit: int) -> bytes:
    # Checking length only after read_bytes() allows damaged or replaced
    # files to allocate arbitrarily large memory before rejection. Read at
    # most one byte beyond the contract, even if the file grows concurrently.
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError("collection History Raw evidence exceeds its byte limit")
    return data


def read_collection_history_task(site: _ReadOnlySite, task_id: int) -> CollectionHistoryItem | None:
    """Read only the exact indexed task, including terminal rows without Raw."""
    _require_collection_read_domains(site, "history")
    task_id = _positive(task_id, "task_id")
    with site.transaction_guard(), closing(site._open("history")) as db:
        db.execute("BEGIN")
        _verify_collection_schema(db, "history")
        row = db.execute(
            "SELECT task_id,session_id,site_id,operation,source_id,generation_id,device_id,address_id,role,"
            "observed_at_ns,outcome,fact_count,raw_receipt_sha256,raw_file_id,receipt_file_id,raw_locator "
            "FROM collection_history_index WHERE task_id=?", (task_id,),
        ).fetchone()
    if not site.active():
        raise ValueError("persistent collection History lease ended during query")
    if row is None:
        return None
    item = CollectionHistoryItem(*row)
    if item.site_id != site.site_id:
        raise ValueError("collection History row differs from the active site")
    return item



def read_completed_heartbeat_raw_binding(
    site: _ReadOnlySite, *, run_id: int, sequence: int, source_id: int, generation_id: int,
    device_id: int, address_id: int, role: str, receipt_sha256: str,
) -> CollectionHistoryItem:
    """Resolve one exact committed slot under the held native History/Tasks guard.

    Fresh schemas have the exact locator index. Existing native stores require
    explicit stopped maintenance; keep their fallback work bounded.
    """
    _require_collection_read_domains(site, "history", "tasks")
    for value in (run_id, sequence, source_id, generation_id, device_id, address_id):
        require_id(value)
    if role not in _ROLES or type(receipt_sha256) is not str or not _HEX64.fullmatch(receipt_sha256):
        raise ValueError("invalid exact Heartbeat Raw selection")
    locator = f"heartbeat/run-{run_id}/{sequence}.raw"
    return _read_completed_raw_binding(
        site, operation="HEARTBEAT", locator=locator, source_id=source_id, generation_id=generation_id,
        device_id=device_id,address_id=address_id,role=role,fact_count=1,receipt_sha256=receipt_sha256,
    )


def read_imported_heartbeat_binding(site, *, run_id, sequence, source_id, generation_id, device_id, address_id, role, receipt_sha256):
    """Identify only an exact mapped machine-return slot, never a native fallback."""
    _require_collection_read_domains(site, "history", "tasks")
    if sequence != 1:
        return None
    with closing(site._open("history")) as db:
        _verify_collection_schema(db, "history")
        saved = db.execute(
            "SELECT raw_locator,raw_receipt_sha256 FROM collection_history_index "
            "WHERE session_id=? AND operation='HEARTBEAT' LIMIT 2",(require_id(run_id),),
        ).fetchall()
    if len(saved) != 1 or type(saved[0][0]) is not str or not saved[0][0].startswith("machine-transfer/") or saved[0][1] != receipt_sha256:
        return None
    locator = saved[0][0]
    if re.fullmatch(r"machine-transfer/[a-f0-9]{16}-[1-9][0-9]{0,18}\.raw",locator) is None:
        raise ValueError("imported Heartbeat locator invalid")
    return _read_completed_raw_binding(site,operation="HEARTBEAT",locator=locator,source_id=source_id,
              generation_id=generation_id,device_id=device_id,address_id=address_id,role=role,fact_count=1,
              receipt_sha256=receipt_sha256)


def read_completed_syslog_raw_binding(site, *, run_id, session_id, raw_stream_id, segment_id, fact_count, receipt_sha256):
    _require_collection_read_domains(site, "history", "tasks")
    for value in (run_id, session_id, raw_stream_id, segment_id):
        require_id(value)
    if type(fact_count) is not int or not 1 <= fact_count <= 64 or type(receipt_sha256) is not str or not _HEX64.fullmatch(receipt_sha256):
        raise ValueError("invalid exact Syslog segment selection")
    return _read_completed_raw_binding(
        site, operation="SYSLOG", locator=f"syslog/run-{run_id}-session-{session_id}-stream-{raw_stream_id}/{segment_id}.raw",
        source_id=None,generation_id=None,device_id=None,address_id=None,role=None,
        fact_count=fact_count,receipt_sha256=receipt_sha256,
    )


def read_syslog_finalization_binding(site, *, locator, fact_count, receipt_sha256):
    """Exact native Syslog slot, including already durable RAW_ONLY history."""
    _require_collection_read_domains(site, "tasks", "history")
    if (type(locator) is not str or re.fullmatch(r"syslog/run-[1-9][0-9]{0,18}-session-[1-9][0-9]{0,18}-stream-[1-9][0-9]{0,18}/[1-9][0-9]{0,18}\.raw", locator) is None
            or type(fact_count) is not int or not 1 <= fact_count <= 64
            or type(receipt_sha256) is not str or not _HEX64.fullmatch(receipt_sha256)):
        raise ValueError("exact native Syslog finalization binding required")
    return _read_completed_raw_binding(
        site, operation="SYSLOG", locator=locator, source_id=None, generation_id=None,
        device_id=None, address_id=None, role=None, fact_count=fact_count,
        receipt_sha256=receipt_sha256, allow_raw_only=True,
    )


def read_native_syslog_raw_only_runs(site, *, before_run_id=None, limit=4):
    """Bounded numeric-run keyset discovery, not a recovery grant by locator."""
    _require_collection_read_domains(site, "history")
    if type(limit) is not int or not 1 <= limit <= 4:
        raise ValueError("Syslog recovery run page outside bound")
    if before_run_id is not None:
        before_run_id=require_id(before_run_id)
    # Numeric extraction is only a paging hint. Every returned candidate's
    # full locator and ordinary equal integer scope are checked below.
    expression="CAST(substr(raw_locator,12,instr(raw_locator,'-session-')-12) AS INTEGER)"
    with site.transaction_guard(), closing(site._open("history")) as db:
        _verify_collection_schema(db, "history")
        work = 0
        def bounded():
            nonlocal work
            work += 1
            return int(work > 2000 or not site.active())
        db.set_progress_handler(bounded, 1000)
        try:
            rows=db.execute(
                f"""SELECT {expression} AS run_number, MIN(raw_locator)
                    FROM collection_history_index WHERE operation='SYSLOG'
                    AND device_id IS NULL AND address_id IS NULL AND outcome='RAW_ONLY'
                    AND raw_locator LIKE 'syslog/run-%'
                    AND (? IS NULL OR {expression} < ?)
                    GROUP BY run_number ORDER BY run_number DESC LIMIT ?""",
                (before_run_id,before_run_id,limit+1)).fetchall()
        finally:
            db.set_progress_handler(None, 0)
    candidates=[]
    for number,locator in rows[:limit]:
        match=re.fullmatch(r"syslog/run-([1-9][0-9]{0,18})-session-([1-9][0-9]{0,18})-stream-([1-9][0-9]{0,18})/[1-9][0-9]{0,18}\.raw",locator or "")
        if (match is None or len(set(match.groups()))!=1 or type(number) is not int
                or not 0<number<=SQLITE_MAX_ID or int(match[1])!=number):
            # Do not infer an ordinary allocation from ambiguous locators.
            candidates.append((number,None))
        else:
            candidates.append((number,require_id(number)))
    more=len(rows)>limit
    before=rows[limit-1][0] if more else None
    if before is not None:
        before=require_id(before)
    return tuple(candidates),before


def read_failed_optical_raw_binding(site, *, admission:CollectionAdmission, locator:str,
                                    receipt_sha256:str, raw_file_id:str, receipt_file_id:str) -> CollectionHistoryItem:
    """Index-only check of one previously verified FAILED native optical Raw.

    The caller retains the independently pinned original admission/receipt.
    This never reads Raw bytes or permits a failed record in normal return/
    observation paths. Actual replay must still verify the physical pair.
    """
    _require_collection_read_domains(site,"tasks","history")
    if (type(admission) is not CollectionAdmission or admission.site_id!=site.site_id
        or admission.operation!="FIT_AP_OPTICAL" or admission.role not in _ROLES
        or type(locator) is not str or re.fullmatch(r"fit_ap_optical/session-[1-9][0-9]{0,18}/[1-9][0-9]{0,18}\.raw",locator) is None
        or not locator.startswith(f"fit_ap_optical/session-{admission.session_id}/")
        or type(receipt_sha256) is not str or not _HEX64.fullmatch(receipt_sha256)
        or any(type(value) is not str or not _HEX32.fullmatch(value) for value in (raw_file_id,receipt_file_id))
        or raw_file_id==receipt_file_id):
        raise ValueError("exact failed native optical Raw selection required")
    item=_read_completed_raw_binding(site,operation=admission.operation,locator=locator,
        source_id=admission.source_id,generation_id=admission.generation_id,device_id=admission.device_id,
        address_id=admission.address_id,role=admission.role,fact_count=None,receipt_sha256=receipt_sha256,allow_failed_optical=True)
    if (item.task_id,item.session_id,item.raw_file_id,item.receipt_file_id)!=(admission.task_id,admission.session_id,raw_file_id,receipt_file_id):
        raise PermissionError("failed optical Raw differs from original owner admission")
    return item


def _is_confirmed_native_close(observed_at_ns, error_code):
    if (type(observed_at_ns) is not int or type(error_code) is not str
            or not error_code.startswith(_HOST_CLOSE_CONFIRMED_PREFIX)):
        return False
    confirmed_at = error_code[len(_HOST_CLOSE_CONFIRMED_PREFIX):]
    return bool(re.fullmatch(r"[1-9][0-9]{0,18}", confirmed_at)) and observed_at_ns <= int(confirmed_at) <= SQLITE_MAX_ID


def _is_confirmed_failed_ac_raw(session_id, locator, fact_count, observed_at_ns, error_code):
    return (fact_count is None and locator == f"ac_fit_ap_resources/session-{session_id}/1.raw"
            and _is_confirmed_native_close(observed_at_ns, error_code))


def _require_confirmed_failed_ac_raw(site: _ReadOnlySite, item: CollectionHistoryItem) -> None:
    error_code = _require_raw_tasks_history_binding(site, item)
    if (item.outcome != "FAILED" or item.role not in _ROLES or item.raw_file_id == item.receipt_file_id
            or not _is_confirmed_failed_ac_raw(
                item.session_id, item.raw_locator, item.fact_count, item.observed_at_ns, error_code)):
        raise PermissionError("failed AC resource Raw requires the original native close confirmation")


def _is_confirmed_failed_config_raw(session_id, locator, fact_count, observed_at_ns, error_code):
    return (fact_count is None and locator == f"config_snapshot/session-{session_id}/1.raw"
            and _is_confirmed_native_close(observed_at_ns, error_code))


def _require_confirmed_failed_online_mr_raw(db, item, error_code, *, raw, receipt):
    from netconsole.repositories.v2_integer_foundation import _mr_online_session_schema_ready

    if not _mr_online_session_schema_ready(db):
        raise PermissionError("failed Online MR Raw requires the original native close confirmation")
    owned = db.execute(
        """SELECT s.address FROM mr_online_session_rounds AS r
           JOIN mr_online_sessions AS s USING (online_session_id)
           WHERE r.task_id=? AND r.session_id=? AND r.confirmed=1
             AND (s.device_id,s.address_id,s.role)=(?,?,?)""",
        (item.task_id, item.session_id, item.device_id, item.address_id, item.role),
    ).fetchone()
    if owned is None:
        raise PermissionError("failed Online MR Raw requires its confirmed original session round")
    _require_failed_online_mr_evidence(item, error_code, owned[0], raw=raw, receipt=receipt)


def _require_failed_online_mr_evidence(item, error_code, address, *, raw, receipt):
    """Verify native drain and Raw proof for an independently bound Online MR round."""
    if item.operation != "MR_MESH_LINK" or type(address) is not str:
        raise PermissionError("failed Online MR Raw requires its original Mesh-Link round")
    _require_failed_mr_evidence(item, error_code, raw=raw, receipt=receipt, address=address)


def _require_failed_mr_evidence(item, error_code, *, raw, receipt, address=None):
    from netconsole.application.rail_transit.v2_persistent_mr_mesh_link import mr_command_contract

    if ((item.outcome, item.fact_count) != ("FAILED", None) or item.role not in _ROLES
            or not _is_confirmed_native_close(item.observed_at_ns, error_code)
            or sha256(receipt).hexdigest() != item.raw_receipt_sha256):
        raise PermissionError("failed MR Raw requires the original native close confirmation")
    metadata = json.loads(receipt)
    if not isinstance(metadata, dict):
        raise PermissionError("failed MR Raw requires the original command receipt")
    target = metadata.get("target")
    source = target.get("source") if isinstance(target, dict) else None
    if not isinstance(source, dict):
        raise PermissionError("failed MR Raw requires the original command receipt")
    radio = None
    if item.operation in {"MR_CHANNEL_BUSY", "MR_RADIO_STATISTICS"}:
        command_name = "channelbusy" if item.operation == "MR_CHANNEL_BUSY" else "statistics"
        match = re.fullmatch(rf"display ar5drv ([123]) {command_name}", metadata.get("command", ""))
        if match is None:
            raise PermissionError("failed MR Raw requires its original radio command")
        radio = int(match[1])
    domain, kind, command, _ = mr_command_contract(item.operation, radio)
    if item.raw_locator != f"{domain}/session-{item.session_id}/1.raw":
        raise PermissionError("failed MR Raw requires its original native slot")
    if address is None:
        address = metadata.get("address")
        if type(address) is not str or "%" in address:
            raise PermissionError("failed MR Raw requires its original endpoint")
        endpoint = ip_address(address)
        if str(endpoint) != address or endpoint.is_unspecified or endpoint.is_multicast or address == "255.255.255.255":
            raise PermissionError("failed MR Raw endpoint is invalid")
    expected = {
        "schema": 1, "kind": kind, "command": command,
        "task_id": item.task_id, "session_id": item.session_id, "sequence": 1,
        "address": address, "received_ns": item.observed_at_ns,
        "size": len(raw), "raw_sha256": sha256(raw).hexdigest(),
        "target": {
            "site_id": item.site_id, "device_id": item.device_id,
            "address_id": item.address_id, "role": item.role,
            "source": {"source_id": item.source_id, "generation_id": item.generation_id,
                       "local_device_id": require_id(source.get("local_device_id"))},
        },
    }
    if receipt != json.dumps(expected, sort_keys=True, separators=(",", ":")).encode("ascii"):
        raise PermissionError("failed MR Raw receipt differs from original capture identity")


def _read_completed_raw_binding(site, *, operation, locator, source_id, generation_id, device_id, address_id, role, fact_count, receipt_sha256, allow_raw_only=False, allow_failed_optical=False, allow_cancelled=False, allow_failed_config=False, failed_mr_raw=None, allow_failed_switch=False):
    allow_failed_mr = failed_mr_raw is not None
    allow_failed = allow_failed_optical or allow_failed_config or allow_failed_mr or allow_failed_switch
    if allow_cancelled and (operation=="SYSLOG" or fact_count is not None or allow_raw_only or allow_failed):
        raise ValueError("cancelled Raw binding requires independently completed cancellation without Facts")
    if allow_failed_optical and (operation!="FIT_AP_OPTICAL" or fact_count is not None or allow_raw_only):
        raise ValueError("failed Raw binding is restricted to native optical without Facts")
    if allow_failed_config and (operation != "CONFIG_SNAPSHOT" or fact_count is not None or allow_raw_only):
        raise ValueError("failed configuration Raw binding requires native capture without Facts")
    if allow_failed_mr and (operation not in _FINITE_MR_RAW_OPERATIONS | {"MR_MESH_LINK"}
                            or fact_count is not None or allow_raw_only):
        raise ValueError("failed MR Raw binding requires native capture without Facts")
    if allow_failed_switch and (operation not in _NATIVE_SWITCH_RAW_DOMAINS or fact_count is not None or allow_raw_only):
        raise ValueError("failed switch Raw binding requires native capture without Facts")
    with site.transaction_guard(), closing(site._open("history")) as db:
        db.execute("BEGIN")
        _verify_collection_schema(db, "history")
        raw_index = db.execute(
            "SELECT type,tbl_name,sql FROM sqlite_schema WHERE name='collection_history_raw_locator'",
        ).fetchone()
        if raw_index is not None and (raw_index[:2] != ("index", "collection_history_index")
                or " ".join((raw_index[2] or "").split()) != " ".join(_COLLECTION_HISTORY_RAW_LOCATOR_DDL.split())):
            raise ValueError("History Raw locator index differs from canonical V2 contract")
        work = 0

        def bound_work():
            nonlocal work
            work += 1
            return int(work > 2000 or not site.active())

        db.set_progress_handler(bound_work, 1000)
        try:
            columns = (
                "task_id,session_id,site_id,operation,source_id,generation_id,device_id,address_id,role,"
                "observed_at_ns,outcome,fact_count,raw_receipt_sha256,raw_file_id,receipt_file_id,raw_locator"
            )
            if raw_index is not None:
                # A canonical locator must identify one committed slot across
                # the entire site, not only within the selected target.
                rows = db.execute(
                    f"SELECT {columns} FROM collection_history_index INDEXED BY collection_history_raw_locator "
                    "WHERE raw_locator=? LIMIT 2", (locator,),
                ).fetchall()
            else:
                # Existing native roots remain readable within the bounded
                # work budget until explicitly stopped/backed-up maintenance.
                rows = db.execute(
                    f"SELECT {columns} FROM collection_history_index INDEXED BY collection_history_target_time "
                    "WHERE operation=? AND device_id IS ? AND address_id IS ? AND raw_locator=? LIMIT 2",
                    (operation, device_id, address_id, locator),
                ).fetchall()
        finally:
            db.set_progress_handler(None, 0)
    if len(rows) != 1:
        raise PermissionError("exact unique committed Raw/History binding required")
    item = CollectionHistoryItem(*rows[0])
    if (
        (item.site_id, item.operation, item.source_id, item.generation_id, item.device_id, item.address_id,
         item.role, item.fact_count, item.raw_receipt_sha256)
        != (site.site_id, operation, source_id, generation_id, device_id, address_id, role, fact_count, receipt_sha256)
        or item.outcome not in ({"CANCELLED"} if allow_cancelled else {"FAILED"} if allow_failed else {"OBSERVED","RAW_ONLY"} if allow_raw_only else {"OBSERVED"})
        or any(type(value) is not str or not _HEX32.fullmatch(value) for value in (item.raw_file_id, item.receipt_file_id))
        or item.raw_file_id == item.receipt_file_id
    ):
        raise PermissionError("committed Raw provenance differs")
    with site.transaction_guard(), closing(site._open("tasks")) as db:
        db.execute("BEGIN")
        _verify_collection_schema(db, "tasks")
        task = db.execute(
            "SELECT ca.session_id,ca.operation,ca.source_id,ca.generation_id,ca.device_id,ca.address_id,ca.role,"
            "t.state,ca.completed_at_ns,ca.outcome,ca.fact_count,ca.raw_receipt_sha256,ca.raw_file_id,ca.receipt_file_id,ca.raw_locator,"
            "s.task_id,s.source_id,s.generation_id,ca.error_code FROM collection_admissions ca "
            "JOIN tasks t ON t.task_id=ca.task_id JOIN sessions s ON s.session_id=ca.session_id "
            "WHERE ca.task_id=? LIMIT 2",
            (item.task_id,),
        ).fetchall()
        if len(task) != 1 or task[0][:-1] != (
            item.session_id,item.operation,item.source_id,item.generation_id,item.device_id,item.address_id,item.role,
            "CANCELLED" if allow_cancelled else "FAILED" if allow_failed else "RAW_ONLY" if item.outcome=="RAW_ONLY" else "COMPLETED",
            item.observed_at_ns,item.outcome,item.fact_count,
            item.raw_receipt_sha256,item.raw_file_id,item.receipt_file_id,item.raw_locator,
            item.task_id,item.source_id,item.generation_id,
        ) or not site.active():
            raise PermissionError("committed Tasks and History binding differs")
        if allow_failed_config and not _is_confirmed_failed_config_raw(
            item.session_id, item.raw_locator, item.fact_count, item.observed_at_ns, task[0][-1],
        ):
            raise PermissionError("failed configuration Raw requires the committed native close confirmation")
        if allow_failed_mr:
            raw, receipt = failed_mr_raw
            if operation == "MR_MESH_LINK":
                _require_confirmed_failed_online_mr_raw(db, item, task[0][-1], raw=raw, receipt=receipt)
            else:
                _require_failed_mr_evidence(item, task[0][-1], raw=raw, receipt=receipt)
        if allow_failed_switch and not _is_confirmed_native_close(item.observed_at_ns, task[0][-1]):
            raise PermissionError("failed switch Raw requires the committed native close confirmation")
    return item


def _read_committed_collection_raw_pair(site, locator, digest, *, syslog=False):
    raw_root = site.directory.resolve() / "raw"
    if raw_root.resolve() != raw_root:
        raise ValueError("collection History Raw layer is redirected")
    raw_relative = Path(locator)
    if raw_relative.is_absolute() or ".." in raw_relative.parts:
        raise ValueError("collection History Raw locator is outside the site Raw layer")
    raw_path = raw_root / raw_relative
    if not raw_path.is_relative_to(raw_root) or raw_path.resolve() != raw_path or not raw_path.is_file():
        raise ValueError("collection History Raw locator is outside the site Raw layer")
    receipt_path = raw_path.with_suffix(".receipt")
    if (not receipt_path.is_relative_to(raw_root) or receipt_path.resolve() != receipt_path
            or not receipt_path.is_file()):
        raise ValueError("collection History Raw receipt is missing or redirected")
    receipt_limit = (_COLLECTION_SYSLOG_RECEIPT_MAX_BYTES if syslog
                     else _COLLECTION_RECEIPT_MAX_BYTES)
    receipt = _read_bounded(receipt_path, receipt_limit)
    if sha256(receipt).hexdigest() != digest:
        raise ValueError("collection History Raw receipt digest differs")
    payload = _read_bounded(raw_path, _COLLECTION_RAW_MAX_BYTES)
    if not site.active():
        raise ValueError("persistent collection History lease ended during Raw read")
    return payload, receipt


def _verify_config_save_force_attempt(site, admission, outcome, locator, completed, payload, receipt):
    from netconsole.application.rail_transit.v2_config_save_force import (
        classify_save_force_response, verify_save_force_intent, verify_save_force_raw_pair,
    )

    root = f"config_save_force/session-{admission.session_id}"
    attempt_locator = f"{root}/1.raw"
    if locator not in {attempt_locator, f"{root}/2.raw"}:
        raise ValueError("configuration write Raw locator differs from the exact attempt scope")

    if locator == attempt_locator:
        _, stamp = verify_save_force_intent(payload, receipt, admission)
        if outcome == "OBSERVED" or stamp != completed:
            raise ValueError("a prepared command cannot certify a saved configuration")
        return
    reply, stamp = verify_save_force_raw_pair(payload, receipt, admission, phase="RESPONSE_RECEIVED")
    digest = reply.get("attempt_receipt_sha256")
    if (stamp != completed or type(digest) is not str or _HEX64.fullmatch(digest) is None
            or outcome not in {"OBSERVED", "UNCONFIRMED"}):
        raise ValueError("configuration write result disagrees with exact Raw response evidence")
    original, original_receipt = _read_committed_collection_raw_pair(site, attempt_locator, digest)
    attempt, _ = verify_save_force_intent(original, original_receipt, admission)
    if classify_save_force_response(reply, attempt, original_receipt) != outcome:
        raise ValueError("configuration write outcome differs from exact Raw response evidence")


def _require_confirmed_failed_switch_raw(site, item, payload, receipt):
    domain = _NATIVE_SWITCH_RAW_DOMAINS[item.operation]
    if item.raw_locator != f"{domain}/session-{item.session_id}/1.raw" or item.role not in _ROLES:
        raise PermissionError("failed switch Raw requires its original native slot and role")
    verified = _read_completed_raw_binding(
        site, operation=item.operation, locator=item.raw_locator, source_id=item.source_id,
        generation_id=item.generation_id, device_id=item.device_id, address_id=item.address_id,
        role=item.role, fact_count=item.fact_count, receipt_sha256=item.raw_receipt_sha256,
        allow_failed_switch=True,
    )
    if verified != item:
        raise PermissionError("failed switch Raw original binding changed")
    verify_native_switch_raw_receipt(item, payload, receipt)


def verify_native_switch_raw_receipt(item, payload, receipt) -> str:
    """Check the original native switch envelope and return its capture endpoint."""
    metadata = json.loads(receipt)
    if item.operation == "SWITCH_LLDP":
        from netconsole.application.rail_transit.v2_integer_trackside_switch import IntegerTracksideSwitchRequest
        from netconsole.application.rail_transit.v2_persistent_switch_lldp import _switch_lldp_receipt

        scope = metadata.get("request")
        address = metadata.get("address")
        if type(scope) is not dict or type(address) is not str or "%" in address:
            raise PermissionError("failed switch LLDP Raw requires its original request and endpoint")
        canonical = ip_address(address)
        if str(canonical) != address or canonical.is_unspecified or canonical.is_multicast or address == "255.255.255.255":
            raise PermissionError("failed switch LLDP Raw endpoint is invalid")
        request = IntegerTracksideSwitchRequest(
            item.site_id, item.source_id, item.generation_id, scope.get("local_device_id"),
            item.device_id, item.address_id, item.role,
        )
        expected = _switch_lldp_receipt(
            request, address, item.session_id, payload, item.observed_at_ns, vendor=metadata.get("vendor", "H3C"),
        )
    else:
        from netconsole.application.rail_transit.v2_persistent_switch_port_capture import _receipt
        from netconsole.application.rail_transit.v2_persistent_switch_ports import IntegerSwitchPortCapture

        envelope = json.loads(payload)
        scope = envelope.get("scope") if type(envelope) is dict else None
        if type(scope) is not dict or scope != metadata.get("capture"):
            raise PermissionError("failed switch port Raw requires its original capture scope")
        target = IntegerSwitchPortCapture(
            item.site_id, item.source_id, item.generation_id, item.device_id, item.address_id,
            scope.get("approved_address"), vendor=scope.get("vendor", "H3C"),
        )
        address = target.approved_address
        expected = _receipt(target, item.session_id, payload, item.observed_at_ns)
    if receipt != expected:
        raise PermissionError("failed switch Raw receipt differs from its committed capture")
    return address


def read_collection_raw_evidence(site: _ReadOnlySite, task_id: int) -> tuple[CollectionHistoryItem, bytes, bytes]:
    """Read one indexed Raw payload and its digest-verified committed receipt."""
    item = read_collection_history_task(site, task_id)
    if item is None:
        raise LookupError("collection History task was not indexed")
    if item.raw_locator is None or item.raw_receipt_sha256 is None:
        raise LookupError("collection History has no committed Raw evidence")
    if item.operation == "FIT_AP_OPTICAL" and item.outcome == "FAILED":
        # The stopped/cold History route can operate without a mounted owner.
        # It still must not bypass the original durable Tasks receipt.
        admission = CollectionAdmission(item.site_id,item.task_id,item.session_id,item.operation,
            item.source_id,item.generation_id,item.device_id,item.address_id,item.role)
        indexed = read_failed_optical_raw_binding(site,admission=admission,locator=item.raw_locator,
            receipt_sha256=item.raw_receipt_sha256,raw_file_id=item.raw_file_id,receipt_file_id=item.receipt_file_id)
        if indexed != item:
            raise PermissionError("cold failed optical Raw binding changed")
    payload, receipt = _read_committed_collection_raw_pair(
        site, item.raw_locator, item.raw_receipt_sha256, syslog=item.operation == "SYSLOG",
    )
    if item.operation == "SYSLOG" and not item.raw_locator.startswith("machine-transfer/"):
        from netconsole.application.rail_transit.v2_persistent_syslog_segment import verify_indexed_native_syslog_segment

        verify_indexed_native_syslog_segment(
            site_id=item.site_id, locator=item.raw_locator, fact_count=item.fact_count,
            receipt_sha256=item.raw_receipt_sha256, raw=payload, receipt=receipt,
        )
        return item, payload, receipt
    metadata = json.loads(receipt)
    if item.operation == "SYSLOG":
        if not isinstance(metadata, dict) or metadata.get("raw_sha256") != sha256(payload).hexdigest():
            raise ValueError("collection History Syslog payload differs from its receipt")
        return item, payload, receipt
    expected_kind = {
        "FIT_AP_OPTICAL": "fit-ap-optical", "SWITCH_LLDP": "switch-lldp",
        "AC_MESH_LINK": "ac-mesh-link-v9", "MR_MESH_LINK": "mr-mesh-link-command",
        "MR_MESH_SWITCH_HISTORY": "mr-mesh-switch-history-command",
        "MR_CHANNEL_BUSY": "mr-channel-busy-command",
        "MR_RADIO_STATISTICS": "mr-radio-statistics-command",
        "HEARTBEAT": "heartbeat-timed-output",
        "AC_FIT_AP_RESOURCES": "ac-fit-ap-resources",
        "SWITCH_PORT_INVENTORY": "switch-port-inventory",
        "CONFIG_SNAPSHOT": "config-snapshot",
        "DEVICE_DIAGNOSTIC": "device-diagnostic",
        "CONFIG_SAVE_FORCE": "config-save-force-attempt",
    }[item.operation]
    if not isinstance(metadata, dict) or metadata.get("kind") != expected_kind or metadata.get("raw_sha256") != sha256(payload).hexdigest():
        raise ValueError("collection History Raw payload differs from its receipt")
    if item.operation == "CONFIG_SAVE_FORCE":
        _verify_config_save_force_attempt(site, item, item.outcome, item.raw_locator, item.observed_at_ns, payload, receipt)
    if item.operation == "AC_FIT_AP_RESOURCES" and not item.raw_locator.startswith("machine-transfer/"):
        capture = metadata.get("capture")
        expected_capture = {
            "site_id": item.site_id,
            "source_id": item.source_id,
            "generation_id": item.generation_id,
            "ac_id": item.device_id,
            "address_id": item.address_id,
            "role": item.role,
        }
        if (
            type(metadata.get("schema")) is not int
            or metadata["schema"] != 1
            or type(metadata.get("session_id")) is not int
            or metadata["session_id"] != item.session_id
            or type(metadata.get("observed_at_ns")) is not int
            or metadata["observed_at_ns"] != item.observed_at_ns
            or type(metadata.get("size")) is not int
            or metadata["size"] != len(payload)
            or item.raw_locator != f"ac_fit_ap_resources/session-{item.session_id}/1.raw"
            or type(capture) is not dict
            or any(
                type(capture.get(field)) is not int or capture[field] != value
                for field, value in expected_capture.items() if field != "role"
            )
            or type(capture.get("role")) is not str
            or capture["role"] != item.role
        ):
            raise ValueError("native AC resource Raw receipt differs from its committed collection binding")
    return item, payload, receipt


def read_collection_raw(site: _ReadOnlySite, task_id: int) -> tuple[CollectionHistoryItem, bytes]:
    """Read one indexed Raw payload without changing the existing caller contract."""
    item, payload, _receipt = read_collection_raw_evidence(site, task_id)
    return item, payload


def read_exact_persisted_task_raw(site, task_id:int, session_id:int, receipt_sha256:str) -> tuple[CollectionHistoryItem,bytes]:
    """Selected cold task, exact receipt and original stable ownership."""
    item, payload, _ = read_exact_persisted_task_raw_evidence(site, task_id, session_id, receipt_sha256)
    return item, payload


def read_exact_persisted_task_raw_evidence(
    site, task_id: int, session_id: int, receipt_sha256: str,
) -> tuple[CollectionHistoryItem, bytes, bytes]:
    """Read the payload and receipt of a selected task with original stable ownership."""
    item,payload,receipt=read_collection_raw_evidence(site,task_id)
    if (item.site_id,item.task_id,item.session_id,item.raw_receipt_sha256)!=(site.site_id,task_id,session_id,receipt_sha256):
        raise PermissionError("persisted Raw task/receipt scope changed")
    if item.operation=="SYSLOG":
        raise PermissionError("Syslog requires its exact segment proof reader")
    if item.outcome == "FAILED" and item.operation in _NATIVE_SWITCH_RAW_DOMAINS:
        _require_confirmed_failed_switch_raw(site, item, payload, receipt)
        return item, payload, receipt
    if (item.operation, item.outcome) == ("AC_FIT_AP_RESOURCES", "FAILED"):
        _require_confirmed_failed_ac_raw(site, item)
        return item, payload, receipt
    if item.operation == "CONFIG_SAVE_FORCE":
        _require_raw_tasks_history_binding(site, item)
        return item, payload, receipt
    if (item.operation, item.outcome, item.fact_count) == ("HEARTBEAT", "DRAIN_UNCONFIRMED", None):
        _require_raw_tasks_history_binding(site, item)
        return item, payload, receipt
    if item.outcome == "FAILED" and item.operation in _FINITE_MR_RAW_OPERATIONS | {"MR_MESH_LINK"}:
        _require_failed_mr_raw_binding(site, item, payload, receipt)
        return item, payload, receipt
    if item.outcome=="FAILED" and item.operation=="FIT_AP_OPTICAL":
        verified=read_failed_optical_raw_binding(site,
            admission=CollectionAdmission(item.site_id,item.task_id,item.session_id,item.operation,item.source_id,item.generation_id,item.device_id,item.address_id,item.role),
            locator=item.raw_locator,receipt_sha256=receipt_sha256,raw_file_id=item.raw_file_id,receipt_file_id=item.receipt_file_id)
    else:
        failed_config = (item.operation, item.outcome) == ("CONFIG_SNAPSHOT", "FAILED")
        if failed_config and receipt != json.dumps({
            "kind": "config-snapshot", "raw_sha256": sha256(payload).hexdigest(),
            "observed_at_ns": item.observed_at_ns, "task_id": task_id, "session_id": session_id,
        }, sort_keys=True, separators=(",", ":")).encode("ascii"):
            raise PermissionError("failed configuration Raw receipt scope differs")
        verified=_read_completed_raw_binding(site,operation=item.operation,locator=item.raw_locator,
            source_id=item.source_id,generation_id=item.generation_id,device_id=item.device_id,address_id=item.address_id,
              role=item.role,fact_count=item.fact_count,receipt_sha256=receipt_sha256,
              allow_raw_only=item.outcome!="CANCELLED" and not failed_config,
              allow_cancelled=item.outcome=="CANCELLED",allow_failed_config=failed_config)
    if verified!=item:
        raise PermissionError("persisted Raw original binding changed")
    return item, payload, receipt


def _require_failed_mr_raw_binding(site, item, payload, receipt):
    verified = _read_completed_raw_binding(
        site, operation=item.operation, locator=item.raw_locator, source_id=item.source_id,
        generation_id=item.generation_id, device_id=item.device_id, address_id=item.address_id,
        role=item.role, fact_count=item.fact_count, receipt_sha256=item.raw_receipt_sha256,
        failed_mr_raw=(payload, receipt),
    )
    if verified != item:
        raise PermissionError("persisted Raw original binding changed")


def read_closed_collection_raw(
    site: _ReadOnlySite, task_id: int, *, require_failed_switch_proof: bool = False,
) -> tuple[CollectionHistoryItem, bytes]:
    """Return closed History Raw only when its original Tasks binding agrees."""
    with site.transaction_guard():
        item, payload, receipt = read_collection_raw_evidence(site, task_id)
        if require_failed_switch_proof and item.outcome == "FAILED" and item.operation in _NATIVE_SWITCH_RAW_DOMAINS:
            _require_confirmed_failed_switch_raw(site, item, payload, receipt)
        elif item.operation == "AC_FIT_AP_RESOURCES" and item.outcome in {"FAILED", "DRAIN_UNCONFIRMED"}:
            _require_confirmed_failed_ac_raw(site, item)
        elif item.outcome == "FAILED" and item.operation in _FINITE_MR_RAW_OPERATIONS:
            _require_failed_mr_raw_binding(site, item, payload, receipt)
        else:
            _require_raw_tasks_history_binding(site, item)
    return item, payload


def read_persisted_task_page(site, *, operation=None, state=None, before_session_id=None, limit=50,
                             time_kind=None, from_at=None, before_at=None, device_id=None, address_id=None,
                             target_role=None, verify_interrupted_syslog=None):
    """Read a bounded page from the existing Tasks owner, not live run state."""
    from netconsole.repositories.v2_integer_foundation import _verify_formal_quick_ping_schema
    from netconsole.core.v2_history_index_scope import history_epoch_millis

    if time_kind is None:
        if from_at is not None or before_at is not None:
            raise ValueError("task time selection requires an explicit time kind")
        window = None
    else:
        if time_kind not in {"ADMITTED", "COMPLETED", "QUICK_PING_PROBE"} or from_at is None or before_at is None:
            raise ValueError("complete task time selection required")
        # The same exact offset-aware millisecond parser as the History owner.
        # Compare task nanoseconds directly rather than rounding to a date.
        lower, upper = (history_epoch_millis(value) * 1_000_000 for value in (from_at, before_at))
        if not 0 <= lower < upper <= (1 << 63)-1:
            raise ValueError("invalid half-open task time range")
        window = (lower, upper)

    _require_collection_read_domains(site, "tasks", "static")
    operations = _OPERATIONS | {"QUICK_PING"}
    states = {"ADMITTED", "DISPATCH_CLAIMED", "PREPARATION_ABANDONED", "RUNNING",
              "COMPLETED", "RAW_ONLY", "FAILED", "CANCELLED", "DRAIN_UNCONFIRMED", "UNCONFIRMED"}
    if operation is not None and operation not in operations:
        raise ValueError("unknown task operation")
    if state is not None and state not in states:
        raise ValueError("unknown persisted task state")
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("bounded task page required")
    if before_session_id is not None:
        _positive(before_session_id, "before_session_id")
    if device_id is not None:
        _positive(device_id, "device_id")
    if address_id is not None:
        _positive(address_id, "address_id")
    address_scope_without_role = (
        address_id is not None and target_role is None and operation in _NATIVE_SWITCH_RAW_DOMAINS
    )
    if target_role is not None and (address_id is None or target_role not in _ROLES):
        raise ValueError("exact device/address/role scope required")
    if address_id is not None and (device_id is None or (target_role is None and not address_scope_without_role)):
        raise ValueError("exact device/address/role scope required")
    items = []
    qp_targets = []
    raw_candidates = {}
    interrupted_syslog_candidates = set()
    from netconsole.repositories.v2_persistent_quick_ping_admission import AdmittedQuickPing, QuickPingAdmission
    from netconsole.repositories.v2_persistent_quick_ping_facts import read_task_page_quick_ping_facts

    _require_collection_read_domains(site, "history")
    with site.transaction_guard(), closing(site._open("tasks")) as db:
        db.execute("BEGIN")
        _verify_collection_schema(db, "tasks")
        qp = db.execute("SELECT 1 FROM sqlite_schema WHERE name='quick_ping_admissions'").fetchone()
        if qp:
            _verify_formal_quick_ping_schema(db, "tasks")
        # Seek the session primary key; bound work before joins and filters.
        where = "" if before_session_id is None else "WHERE session_id < ?"
        args = () if before_session_id is None else (before_session_id,)
        qp_columns = "q.admission_id,q.device_id,q.address_id,q.role" if qp else "NULL,NULL,NULL,NULL"
        qp_join = "LEFT JOIN quick_ping_admissions q USING(session_id)" if qp else ""
        rows = db.execute(
            "WITH picked AS (SELECT session_id,task_id,source_id,generation_id FROM sessions "
            + where + " ORDER BY session_id DESC LIMIT ?) "
            "SELECT p.session_id,p.task_id,p.source_id,p.generation_id,t.state,"
            "c.task_id,c.operation,c.source_id,c.generation_id,c.device_id,c.address_id,c.role,"
            "c.admitted_at_ns,c.completed_at_ns,c.outcome,c.fact_count,c.raw_receipt_sha256,c.raw_file_id,c.receipt_file_id,c.raw_locator,c.error_code," + qp_columns +
            " FROM picked p LEFT JOIN tasks t ON t.task_id=p.task_id "
            "LEFT JOIN collection_admissions c USING(session_id) " + qp_join +
            " ORDER BY p.session_id DESC", (*args, limit + 1),
        ).fetchall()
        for row in rows[:limit]:
            sid, tid, source, generation, persisted, ct, op, cs, cg, device, address, role, admitted, completed, outcome, facts, receipt, raw_file, receipt_file, locator, error_code, qi, qd, qa, qr = row
            if ct is None and qi is None:
                continue
            if persisted not in states:
                raise ValueError("invalid persisted task ownership")
            if qi is not None:
                if ct is not None and (
                    (ct, cs, cg, op, device, address, role)
                    != (tid, source, generation, "QUICK_PING", qd, qa, qr)
                ):
                    raise ValueError("invalid persisted task ownership")
                op, device, address, role = "QUICK_PING", qd, qa, qr
                if source is None or generation is None:
                    raise ValueError("missing Quick Ping source identity")
            elif tid != ct or (source, generation) != (cs, cg) or op not in _OPERATIONS:
                raise ValueError("persisted task/session identity mismatch")
            if (operation is not None and op != operation) or (state is not None and persisted != state):
                continue
            if (device_id is not None and device != device_id) or (address_id is not None and address != address_id):
                continue
            if (target_role is not None and role != target_role) or (address_scope_without_role and role not in _ROLES):
                continue
            items.append(dict(session_id=sid, task_id=tid, operation=op, state=persisted,
                              source_id=source, generation_id=generation, device_id=device,
                              address_id=address, role=role,
                              admitted_at_ns=None if op == "QUICK_PING" else admitted,
                              completed_at_ns=None if op == "QUICK_PING" else completed,
                              outcome=outcome, fact_count=facts, raw_receipt_sha256=None))
            failed_raw = (persisted, outcome) == ("FAILED", "FAILED") and (
                op == "FIT_AP_OPTICAL" or op == "CONFIG_SNAPSHOT" and raw_file != receipt_file
                and _is_confirmed_failed_config_raw(sid, locator, facts, completed, error_code)
                or op == "AC_FIT_AP_RESOURCES" and role in _ROLES and raw_file != receipt_file
                and _is_confirmed_failed_ac_raw(sid, locator, facts, completed, error_code)
                or op in _NATIVE_SWITCH_RAW_DOMAINS and facts is None and role in _ROLES
                and raw_file != receipt_file and locator == f"{_NATIVE_SWITCH_RAW_DOMAINS[op]}/session-{sid}/1.raw"
                and _is_confirmed_native_close(completed, error_code)
                or op in _FINITE_MR_RAW_OPERATIONS and facts is None and role in _ROLES
                and raw_file != receipt_file and locator == f"{op.lower()}/session-{sid}/1.raw"
                and _is_confirmed_native_close(completed, error_code)
            )
            unconfirmed_save = (op, persisted, outcome, facts) == (
                "CONFIG_SAVE_FORCE", "UNCONFIRMED", "UNCONFIRMED", None,
            )
            unconfirmed_heartbeat = (op, persisted, outcome, facts) == (
                "HEARTBEAT", "DRAIN_UNCONFIRMED", "DRAIN_UNCONFIRMED", None,
            )
            interrupted_syslog = verify_interrupted_syslog is not None and (op, persisted, outcome, error_code) == (
                "SYSLOG", "DRAIN_UNCONFIRMED", "DRAIN_UNCONFIRMED", "SYSLOG_WRITER_INTERRUPTED",
            )
            has_raw_candidate = (unconfirmed_save or unconfirmed_heartbeat or interrupted_syslog or failed_raw
                                 or (persisted, outcome) in {("COMPLETED", "OBSERVED"), ("RAW_ONLY", "RAW_ONLY")}
                                 or op != "SYSLOG" and facts is None and (persisted, outcome) == ("CANCELLED", "CANCELLED"))
            if (ct is not None and has_raw_candidate
                    and completed is not None and _HEX64.fullmatch(receipt or "") and _HEX32.fullmatch(raw_file or "")
                    and _HEX32.fullmatch(receipt_file or "") and bool(locator)):
                raw_candidates[tid]=(sid,site.site_id,op,source,generation,device,address,role,completed,outcome,facts,receipt,raw_file,receipt_file,locator)
                if interrupted_syslog:
                    interrupted_syslog_candidates.add(tid)
            if qi is not None and persisted == "COMPLETED":
                qp_targets.append((AdmittedQuickPing(site.site_id, qi, tid, sid),
                                   QuickPingAdmission(site.site_id, qi, source, generation, device, address, role)))
        # Current labels are descriptive only, not historical snapshots or remapping.
        targets = tuple(dict.fromkeys((item["device_id"], item["address_id"], item["role"])
                                      for item in items if item["device_id"] is not None))
        labels = {}
        if targets:
            with closing(site._open("static")) as static:
                static.execute("BEGIN")
                labels = {(d, a, r): (name, address) for d, a, r, name, address in static.execute(
                    "WITH picked(device_id,address_id,role) AS (VALUES "
                    + ",".join("(?,?,?)" for _ in targets) + ") "
                    "SELECT p.device_id,p.address_id,p.role,d.name,a.address FROM picked p "
                    "LEFT JOIN devices d ON d.device_id=p.device_id LEFT JOIN management_addresses a "
                    "ON a.device_id=p.device_id AND a.address_id=p.address_id AND a.role=p.role",
                    tuple(value for target in targets for value in target),
                )}
        for item in items:
            name, address = labels.get((item["device_id"], item["address_id"], item["role"]), (None, None))
            item.update(device_name=name, current_address=address)
    # Exact bounded index evidence; never read all Raw files while listing.
    if raw_candidates:
        with site.transaction_guard(), closing(site._open("history")) as history:
            history.execute("BEGIN")
            _verify_collection_schema(history,"history")
            matches={row[0]:row[1:] for row in history.execute(
                "SELECT task_id,session_id,site_id,operation,source_id,generation_id,device_id,address_id,role,"
                "observed_at_ns,outcome,fact_count,raw_receipt_sha256,raw_file_id,receipt_file_id,raw_locator "
                "FROM collection_history_index WHERE task_id IN ("+",".join("?" for _ in raw_candidates)+")",
                tuple(raw_candidates),
            )}
        for item in items:
            key=item["task_id"]
            if key in raw_candidates and matches.get(key)==raw_candidates[key]:
                if key in interrupted_syslog_candidates and not verify_interrupted_syslog(CollectionHistoryItem(key, *raw_candidates[key])):
                    continue
                item["raw_receipt_sha256"]=raw_candidates[key][11]
    qp_evidence = read_task_page_quick_ping_facts(site, qp_targets)
    matched, unknown_time_count = [], 0
    for item in items:
        evidence = qp_evidence.get(item["session_id"]) if item["operation"] == "QUICK_PING" else None
        item.update(first_probe_received_at=None, last_probe_received_at=None, quick_ping_fact_evidence=None)
        if item["operation"] == "QUICK_PING" and item["state"] == "COMPLETED":
            item["fact_count"] = None
            item["quick_ping_fact_evidence"] = "UNAVAILABLE"
            if evidence is not None:
                count, first, last, _probe_times, capture_launch, source_id, generation_id = evidence
                item.update(fact_count=count, first_probe_received_at=first, last_probe_received_at=last,
                            quick_ping_fact_evidence="COMMITTED_HISTORY",
                            quick_ping_capture_launch_id=capture_launch,
                            quick_ping_source_id=source_id, quick_ping_generation_id=generation_id)
        if window is not None:
            if time_kind == "QUICK_PING_PROBE":
                # Match actual probe timestamps (not a first/last interval
                # which could span a gap with no sampled evidence).
                times = None if evidence is None else tuple(history_epoch_millis(stamp)*1_000_000 for stamp in evidence[3])
            else:
                stamp = item["admitted_at_ns" if time_kind == "ADMITTED" else "completed_at_ns"]
                times = None if stamp is None else (stamp,)
            if times is None:
                unknown_time_count += 1
                continue
            if not any(window[0] <= value < window[1] for value in times):
                continue
        matched.append(item)
    if not site.active():
        raise ValueError("persistent Tasks lease ended during query")
    return matched, rows[limit-1][0] if len(rows) > limit else None, unknown_time_count


def has_unfinished_syslog_admission(site, *, admitted_from_ns):
    """Detect a possible unbound segment during the original resident ownership interval."""
    _require_collection_read_domains(site, "tasks")
    stamp = _positive(admitted_from_ns, "resident Syslog admission time")
    with site.transaction_guard(), closing(site._open("tasks")) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        _verify_collection_schema(db, "tasks")
        pending = db.execute(
            """SELECT 1 FROM collection_admissions c JOIN tasks t USING(task_id)
               WHERE c.operation='SYSLOG' AND c.admitted_at_ns>=?
                 AND (c.outcome IS NULL OR t.state IN ('ADMITTED','DISPATCH_CLAIMED','RUNNING'))
               LIMIT 1""", (stamp,),
        ).fetchone()
    if not site.active():
        raise PermissionError("Syslog unfinished admission lease ended")
    return pending is not None


def read_native_syslog_abandoned_prefix(site,run_id):
    """Read a contiguous already-terminal unsealed segment prefix as a paging hint.

    A process may exit after committing a RAW_ONLY batch and before publishing
    its independent close proof. Include that batch and DRAIN_UNCONFIRMED rows
    only when Tasks and History match exactly. The prefix is a paging hint.
    """
    _require_collection_read_domains(site,"tasks","history")
    run_id=require_id(run_id)
    prefix=f"syslog/run-{run_id}-session-{run_id}-stream-{run_id}/"
    upper=prefix[:-1]+"0"
    with site.transaction_guard(),closing(site._open("tasks")) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        path=site.directory/"history.sqlite3"
        _no_live_journals(path)
        db.execute("ATTACH DATABASE ? AS history_db",(path.as_uri()+"?mode=ro",))
        if db.execute("SELECT site_id,domain,version FROM history_db.site_meta LIMIT 2").fetchall()!=[(site.site_id,"history",_SCHEMA_VERSION)]:
            raise ValueError("Syslog abandoned-prefix History scope changed")
        _verify_collection_schema(db,"tasks")
        _verify_collection_schema(db,"history",schema="history_db")
        index=db.execute("SELECT type,tbl_name,sql FROM history_db.sqlite_schema WHERE name='collection_history_raw_locator'").fetchone()
        if index is not None and (index[:2]!=("index","collection_history_index") or
            " ".join((index[2] or "").split())!=" ".join(_COLLECTION_HISTORY_RAW_LOCATOR_DDL.split())):
            raise ValueError("Syslog abandoned-prefix locator index differs")
        source="history_db.collection_history_index AS h"+(" INDEXED BY collection_history_raw_locator" if index is not None else "")
        work=0
        def bounded():
            nonlocal work
            work+=1
            return int(work>2000 or not site.active())
        db.set_progress_handler(bounded,1000)
        try:
            counts=db.execute(f"""WITH scoped AS (
                SELECT h.*,CAST(substr(raw_locator,?,length(raw_locator)-?-4) AS INTEGER) AS segment
                FROM {source} WHERE h.raw_locator>=? AND h.raw_locator<?
                  AND h.operation='SYSLOG' AND h.outcome IN ('RAW_ONLY','DRAIN_UNCONFIRMED')
              ), verified AS (
                SELECT h.segment FROM scoped h JOIN collection_admissions ca ON ca.task_id=h.task_id
                JOIN tasks t ON t.task_id=ca.task_id JOIN sessions s ON s.session_id=ca.session_id
                WHERE h.segment>0 AND h.raw_locator=?||CAST(h.segment AS TEXT)||'.raw'
                  AND h.site_id=? AND h.source_id IS NULL AND h.generation_id IS NULL
                  AND h.device_id IS NULL AND h.address_id IS NULL AND h.role IS NULL
                  AND s.task_id=h.task_id AND s.source_id IS NULL AND s.generation_id IS NULL
                  AND ca.session_id=h.session_id AND ca.operation=h.operation AND ca.outcome=h.outcome
                  AND ca.source_id IS NULL AND ca.generation_id IS NULL AND ca.device_id IS NULL
                  AND ca.address_id IS NULL AND ca.role IS NULL
                  AND ca.completed_at_ns=h.observed_at_ns AND ca.fact_count=h.fact_count
                  AND ca.raw_locator=h.raw_locator AND ca.raw_receipt_sha256=h.raw_receipt_sha256
                  AND ca.raw_file_id=h.raw_file_id AND ca.receipt_file_id=h.receipt_file_id
                  AND length(h.raw_receipt_sha256)=64 AND length(h.raw_file_id)=32
                  AND length(h.receipt_file_id)=32 AND h.fact_count BETWEEN 1 AND 64
                  AND t.state=h.outcome
              )
              SELECT (SELECT count(*) FROM scoped),count(*),count(DISTINCT segment),min(segment),max(segment)
              FROM verified""",(len(prefix)+1,len(prefix),prefix,upper,prefix,site.site_id)).fetchone()
        finally:
            db.set_progress_handler(None,0)
        if not site.active():
            raise PermissionError("Syslog abandoned-prefix lease ended")
        if counts is None:
            raise ValueError("Syslog abandoned-prefix query unavailable")
        total,matched,distinct,first,last=counts
        return last if total and total==matched==distinct==last and first==1 else 0
