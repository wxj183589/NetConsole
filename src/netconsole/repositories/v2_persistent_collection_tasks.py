"""Shared Tasks admission and History index for product collectors."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3
from time import time_ns

from netconsole.core.v2_integer_identity import require_id
from netconsole.repositories.v2_integer_foundation import (
    _SCHEMA_VERSION, _verify_collection_schema, _COLLECTION_HISTORY_RAW_LOCATOR_DDL,
)
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite, _no_live_journals

_OPERATIONS = frozenset({
    "FIT_AP_OPTICAL", "SWITCH_LLDP", "AC_MESH_LINK", "MR_MESH_LINK", "HEARTBEAT", "SYSLOG",
    "AC_FIT_AP_RESOURCES", "SWITCH_PORT_INVENTORY", "CONFIG_SNAPSHOT",
})
_ROLES = frozenset({"PRIMARY", "BACKUP"})
_HEX32 = re.compile(r"[0-9a-f]{32}")
_HEX64 = re.compile(r"[0-9a-f]{64}")
_COLLECTION_RAW_MAX_BYTES = 4 * 1024 * 1024
_COLLECTION_RECEIPT_MAX_BYTES = 4096
# Syslog segments carry metadata for up to 64 records per receipt.
_COLLECTION_SYSLOG_RECEIPT_MAX_BYTES = 32 * 1024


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


@contextmanager
def _tasks_transaction(site: _ReadOnlySite) -> Iterator[sqlite3.Connection]:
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
                (site.site_id, "tasks", _SCHEMA_VERSION),
            ]:
                raise ValueError("persistent collection Tasks identity mismatch")
            db.execute("BEGIN IMMEDIATE")
            try:
                _verify_collection_schema(db, "tasks")
                yield db
                if not site.active():
                    raise ValueError("persistent collection Tasks lease ended before commit")
                db.execute("COMMIT")
            except BaseException:
                if db.in_transaction:
                    db.execute("ROLLBACK")
                raise


@contextmanager
def _tasks_history_transaction(site: _ReadOnlySite, *, include_dynamic: bool = False) -> Iterator[sqlite3.Connection]:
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
                (site.site_id, "tasks", _SCHEMA_VERSION),
            ]:
                raise ValueError("persistent collection Tasks identity mismatch")
            db.execute("ATTACH DATABASE ? AS history_db", (history_path.as_uri() + "?mode=rw",))
            try:
                if db.execute("PRAGMA history_db.journal_mode").fetchone() != ("delete",):
                    raise ValueError("persistent collection History requires DELETE rollback journal mode")
                if db.execute("SELECT site_id,domain,version FROM history_db.site_meta LIMIT 2").fetchall() != [
                    (site.site_id, "history", _SCHEMA_VERSION),
                ]:
                    raise ValueError("persistent collection History identity changed before commit")
                _verify_collection_schema(db, "history", schema="history_db")
                if include_dynamic:
                    # Callers opt in while holding a verified Dynamic pin.
                    # Keep on-disk Tasks as the SQLite main database.
                    db.execute("ATTACH DATABASE ? AS dynamic_db", (dynamic_path.as_uri() + "?mode=rw",))
                    if db.execute("PRAGMA dynamic_db.journal_mode").fetchone() != ("delete",):
                        raise ValueError("persistent collection Dynamic requires DELETE rollback journal mode")
                    db.execute("PRAGMA history_db.synchronous=FULL")
                    db.execute("PRAGMA dynamic_db.synchronous=FULL")
                db.execute("BEGIN IMMEDIATE")
                try:
                    _verify_collection_schema(db, "tasks")
                    yield db
                    if not site.active():
                        raise ValueError("persistent collection Tasks/History lease ended before commit")
                    db.execute("COMMIT")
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
        admission = _insert_collection_admission(db, values, operation, role, stamp)
    return admission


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
    with _tasks_transaction(site) as db:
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
) -> None:
    prepared = _prepare_collection_finish(
        site, admission, outcome=outcome, fact_count=fact_count,
        raw_receipt_sha256=raw_receipt_sha256, raw_file_id=raw_file_id,
        receipt_file_id=receipt_file_id, raw_locator=raw_locator, error_code=error_code,
        observed_at_ns=observed_at_ns, advance_task_state=advance_task_state,
        config_facts=config_facts, config_raw_sha256=config_raw_sha256,
    )
    with _tasks_history_transaction(site) as db:
        _commit_collection_finish(db, site, admission, **prepared)


def _prepare_collection_finish(
    site: _ReadOnlySite, admission: CollectionAdmission, *, outcome: str, fact_count: int | None = None,
    raw_receipt_sha256: str | None = None, raw_file_id: str | None = None,
    receipt_file_id: str | None = None, raw_locator: str | None = None, error_code: str | None = None,
    observed_at_ns: int | None = None, advance_task_state: bool = True,
    config_facts: tuple[tuple[str, str, int, int], ...] | None = None, config_raw_sha256: str | None = None,
) -> dict:
    _require_admission_identity(site, admission)
    if outcome not in {"OBSERVED", "RAW_ONLY", "FAILED", "CANCELLED", "DRAIN_UNCONFIRMED"}:
        raise ValueError("invalid collection task outcome")
    if fact_count is not None and (type(fact_count) is not int or fact_count < 0):
        raise ValueError("invalid collection fact count")
    for value, pattern, label in (
        (raw_receipt_sha256, _HEX64, "raw receipt digest"),
        (raw_file_id, _HEX32, "raw file identity"), (receipt_file_id, _HEX32, "receipt file identity"),
    ):
        if value is not None and (type(value) is not str or pattern.fullmatch(value) is None):
            raise ValueError(f"invalid {label}")
    raw_binding = (raw_receipt_sha256, raw_file_id, receipt_file_id, raw_locator)
    if any(value is not None for value in raw_binding) and any(value is None for value in raw_binding):
        raise ValueError("collection Raw binding must include its receipt, file identities, and locator together")
    if raw_locator is not None and (
        type(raw_locator) is not str or not raw_locator or len(raw_locator) > 255
        or Path(raw_locator).is_absolute() or ".." in Path(raw_locator).parts
    ):
        raise ValueError("invalid Raw locator")
    completed = _positive(time_ns() if observed_at_ns is None else observed_at_ns, "observed_at_ns")
    state = {"OBSERVED": "COMPLETED", "RAW_ONLY": "RAW_ONLY", "FAILED": "FAILED",
             "CANCELLED": "CANCELLED", "DRAIN_UNCONFIRMED": "DRAIN_UNCONFIRMED"}[outcome]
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
    if outcome in {"OBSERVED", "RAW_ONLY"} and any(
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
    if not advance_task_state:
        return
    current = db.execute("SELECT state FROM tasks WHERE task_id=?", (admission.task_id,)).fetchone()
    if current == (state,):
        return
    if current == ("RAW_ONLY",) and state == "COMPLETED":
        if db.execute("UPDATE tasks SET state='COMPLETED' WHERE task_id=? AND state='RAW_ONLY'", (admission.task_id,)).rowcount != 1:
            raise ValueError("collection task RAW_ONLY promotion changed")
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


def confirm_collection_drain(site: _ReadOnlySite, admission: CollectionAdmission, *, confirmed_at_ns: int) -> int:
    """Trusted owner proved a previously uncertain actual native SSH exit.

    Resolve only that exact failed task. Preserve Raw references and the
    original observation/completion timestamp; original close failure and
    its later confirmation remain durable in the admission error_code.
    No Facts or successful outcome can be manufactured by this transition.
    """
    _require_admission_identity(site, admission)
    confirmed_at_ns = _positive(confirmed_at_ns, "confirmed_at_ns")
    prefix = "HOST_CLOSE_UNCONFIRMED;CONFIRMED_"
    with _tasks_history_transaction(site) as db:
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


def read_collection_task(site: _ReadOnlySite, task_id: int) -> CollectionTaskStatus | None:
    _require_collection_read_domains(site, "tasks")
    task_id = _positive(task_id, "task_id")
    with site.transaction_guard(), closing(site._open("tasks")) as db:
        db.execute("BEGIN")
        _verify_collection_schema(db, "tasks")
        row = db.execute(
            """SELECT ca.task_id,ca.session_id,ca.operation,t.state,ca.outcome,ca.fact_count,ca.completed_at_ns,
                      ca.raw_receipt_sha256,ca.raw_file_id,ca.receipt_file_id,ca.raw_locator,ca.source_id,ca.generation_id,
                      t.task_id,s.task_id,s.source_id,s.generation_id
               FROM collection_admissions AS ca LEFT JOIN tasks AS t ON t.task_id=ca.task_id
               LEFT JOIN sessions AS s ON s.session_id=ca.session_id WHERE ca.task_id=?""",
            (task_id,),
        ).fetchone()
    if not site.active():
        raise ValueError("persistent collection Tasks lease ended during query")
    if row is None:
        return None
    if row[13:] != (row[0], row[0], row[11], row[12]):
        raise ValueError("persisted task session ownership differs")
    state, outcome, completed = row[3], row[4], row[6]
    raw_digest, raw_file_id, receipt_file_id, raw_locator = row[7:11]
    expected_outcome = {
        "COMPLETED": "OBSERVED", "RAW_ONLY": "RAW_ONLY", "FAILED": "FAILED",
        "CANCELLED": "CANCELLED", "DRAIN_UNCONFIRMED": "DRAIN_UNCONFIRMED",
    }.get(state)
    raw_binding = (raw_digest, raw_file_id, receipt_file_id, raw_locator)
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


def read_collection_task_summary(site: _ReadOnlySite, task_id: int) -> CollectionTaskStatus | None:
    """Read a task summary only when the durable session ownership agrees."""
    _require_collection_read_domains(site, "tasks")
    task_id = _positive(task_id, "task_id")
    with site.transaction_guard(), closing(site._open("tasks")) as db:
        db.execute("BEGIN")
        _verify_collection_schema(db, "tasks")
        row = db.execute(
            """SELECT ca.task_id,ca.session_id,ca.operation,t.state,ca.outcome,ca.fact_count,ca.completed_at_ns,
                      ca.source_id,ca.generation_id,t.task_id,s.task_id,s.source_id,s.generation_id
               FROM collection_admissions AS ca LEFT JOIN tasks AS t ON t.task_id=ca.task_id
               LEFT JOIN sessions AS s ON s.session_id=ca.session_id WHERE ca.task_id=?""",
            (task_id,),
        ).fetchone()
    if not site.active():
        raise ValueError("persistent collection Tasks lease ended during query")
    if row is None:
        return None
    if row[9:] != (task_id, task_id, row[7], row[8]):
        raise ValueError("persisted task session ownership differs")
    return CollectionTaskStatus(*row[:7])


def read_pending_heartbeat_recovery_page(site, *, source_id, generation_id, before_session_id):
    """Walk exact pending local Tasks by session ID, without relying on History coverage."""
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


def _require_raw_tasks_history_binding(site: _ReadOnlySite, item: CollectionHistoryItem) -> None:
    """Check the persisted Tasks and session owner of one closed History row."""
    _require_collection_read_domains(site, "tasks")
    with site.transaction_guard(), closing(site._open("tasks")) as db:
        db.execute("BEGIN")
        _verify_collection_schema(db, "tasks")
        task = db.execute(
            """SELECT ca.session_id,ca.operation,ca.source_id,ca.generation_id,ca.device_id,ca.address_id,ca.role,
               s.task_id,s.source_id,s.generation_id,t.state,ca.completed_at_ns,ca.outcome,ca.fact_count,
               ca.raw_receipt_sha256,ca.raw_file_id,ca.receipt_file_id,ca.raw_locator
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
    }.get(item.outcome)
    if not site.active() or expected_state is None or task != (
        item.session_id, item.operation, item.source_id, item.generation_id, item.device_id, item.address_id, item.role,
        item.task_id, item.source_id, item.generation_id, expected_state, item.observed_at_ns, item.outcome,
        item.fact_count, item.raw_receipt_sha256, item.raw_file_id, item.receipt_file_id, item.raw_locator,
    ):
        raise PermissionError("collection Raw Tasks/History terminal binding differs")


def read_closed_collection_task(site: _ReadOnlySite, task_id: int) -> CollectionTaskStatus | None:
    """Read terminal Tasks only when its committed History row agrees exactly."""
    _require_collection_read_domains(site, "tasks", "history")
    task_id = _positive(task_id, "task_id")
    with site.transaction_guard():
        status = read_collection_task(site, task_id)
        if status is None or status.state not in {
            "COMPLETED", "RAW_ONLY", "FAILED", "CANCELLED", "DRAIN_UNCONFIRMED",
        }:
            return status
        if status.state in {"COMPLETED", "RAW_ONLY"} and (
                status.outcome != ("OBSERVED" if status.state == "COMPLETED" else "RAW_ONLY")
                or status.raw_receipt_sha256 is None):
            raise ValueError("successful collection Tasks status lacks its committed Raw receipt")
        item = read_collection_history_task(site, task_id)
        if item is None:
            raise ValueError("terminal collection Tasks row has no committed History row")
        _require_raw_tasks_history_binding(site, item)
        if (status.task_id, status.session_id, status.operation, status.state, status.outcome, status.fact_count,
                status.completed_at_ns, status.raw_receipt_sha256) != (
                item.task_id, item.session_id, item.operation,
                {"OBSERVED": "COMPLETED", "RAW_ONLY": "RAW_ONLY", "FAILED": "FAILED",
                 "CANCELLED": "CANCELLED", "DRAIN_UNCONFIRMED": "DRAIN_UNCONFIRMED"}.get(item.outcome),
                item.outcome, item.fact_count, item.observed_at_ns, item.raw_receipt_sha256,
        ):
            raise ValueError("terminal collection Tasks status differs from committed History")
        return status


def read_collection_history(
    site: _ReadOnlySite, *, operation: str, device_id: int | None, address_id: int | None,
    after_observed_at_ns: int = 0, before_observed_at_ns: int | None = None, limit: int = 100,
    after_task_id: int | None = None, collection_id: int | None = None,
    include_lookahead: bool = False,
) -> tuple[CollectionHistoryItem, ...]:
    _require_collection_read_domains(site, "history")
    if operation not in _OPERATIONS:
        raise ValueError("invalid collection History scope")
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
    }
    for item in items:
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


def read_latest_native_syslog_raw_only_run(site):
    """Bounded candidate discovery, never a recovery or grant by filename."""
    _require_collection_read_domains(site, "history")
    with site.transaction_guard(), closing(site._open("history")) as db:
        _verify_collection_schema(db, "history")
        work = 0
        def bounded():
            nonlocal work
            work += 1
            return int(work > 2000 or not site.active())
        db.set_progress_handler(bounded, 1000)
        try:
            rows = db.execute("SELECT raw_locator FROM collection_history_index WHERE operation='SYSLOG' "
                "AND device_id IS NULL AND address_id IS NULL AND outcome='RAW_ONLY' "
                "AND raw_locator LIKE 'syslog/run-%' ORDER BY observed_at_ns DESC,task_id DESC LIMIT 1").fetchall()
        finally:
            db.set_progress_handler(None, 0)
    if not rows:
        return None
    match = re.fullmatch(r"syslog/run-([1-9][0-9]{0,18})-session-([1-9][0-9]{0,18})-stream-([1-9][0-9]{0,18})/[1-9][0-9]{0,18}\.raw", rows[0][0] or "")
    if match is None or len(set(match.groups())) != 1:
        raise ValueError("native Syslog recovery candidate differs from runtime identity")
    return require_id(int(match[1]))


def _read_completed_raw_binding(site, *, operation, locator, source_id, generation_id, device_id, address_id, role, fact_count, receipt_sha256, allow_raw_only=False):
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
        or item.outcome not in ({"OBSERVED","RAW_ONLY"} if allow_raw_only else {"OBSERVED"})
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
            "s.task_id,s.source_id,s.generation_id FROM collection_admissions ca "
            "JOIN tasks t ON t.task_id=ca.task_id JOIN sessions s ON s.session_id=ca.session_id "
            "WHERE ca.task_id=? LIMIT 2",
            (item.task_id,),
        ).fetchall()
    if task != [(
        item.session_id,item.operation,item.source_id,item.generation_id,item.device_id,item.address_id,item.role,
        "RAW_ONLY" if item.outcome=="RAW_ONLY" else "COMPLETED",item.observed_at_ns,item.outcome,item.fact_count,
        item.raw_receipt_sha256,item.raw_file_id,item.receipt_file_id,item.raw_locator,
        item.task_id,item.source_id,item.generation_id,
    )] or not site.active():
        raise PermissionError("committed Tasks and History binding differs")
    return item


def read_collection_raw_evidence(site: _ReadOnlySite, task_id: int) -> tuple[CollectionHistoryItem, bytes, bytes]:
    """Read one indexed Raw payload and its digest-verified committed receipt."""
    item = read_collection_history_task(site, task_id)
    if item is None:
        raise LookupError("collection History task was not indexed")
    if item.raw_locator is None or item.raw_receipt_sha256 is None:
        raise LookupError("collection History has no committed Raw evidence")
    raw_root = site.directory.resolve() / "raw"
    if raw_root.resolve() != raw_root:
        raise ValueError("collection History Raw layer is redirected")
    raw_relative = Path(item.raw_locator)
    if raw_relative.is_absolute() or ".." in raw_relative.parts:
        raise ValueError("collection History Raw locator is outside the site Raw layer")
    raw_path = raw_root / raw_relative
    if not raw_path.is_relative_to(raw_root) or raw_path.resolve() != raw_path or not raw_path.is_file():
        raise ValueError("collection History Raw locator is outside the site Raw layer")
    receipt_path = raw_path.with_suffix(".receipt")
    if (not receipt_path.is_relative_to(raw_root) or receipt_path.resolve() != receipt_path
            or not receipt_path.is_file()):
        raise ValueError("collection History Raw receipt is missing or redirected")
    receipt_limit = (_COLLECTION_SYSLOG_RECEIPT_MAX_BYTES if item.operation == "SYSLOG"
                     else _COLLECTION_RECEIPT_MAX_BYTES)
    receipt = _read_bounded(receipt_path, receipt_limit)
    if sha256(receipt).hexdigest() != item.raw_receipt_sha256:
        raise ValueError("collection History Raw receipt digest differs")
    payload = _read_bounded(raw_path, _COLLECTION_RAW_MAX_BYTES)
    if not site.active():
        raise ValueError("persistent collection History lease ended during Raw read")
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
        "HEARTBEAT": "heartbeat-timed-output",
        "AC_FIT_AP_RESOURCES": "ac-fit-ap-resources",
        "SWITCH_PORT_INVENTORY": "switch-port-inventory",
        "CONFIG_SNAPSHOT": "config-snapshot",
    }[item.operation]
    if not isinstance(metadata, dict) or metadata.get("kind") != expected_kind or metadata.get("raw_sha256") != sha256(payload).hexdigest():
        raise ValueError("collection History Raw payload differs from its receipt")
    if item.operation == "SWITCH_PORT_INVENTORY" and not item.raw_locator.startswith("machine-transfer/"):
        _require_native_switch_port_receipt_binding(item, metadata, len(payload))
    return item, payload, receipt


def _require_native_switch_port_receipt_binding(item: CollectionHistoryItem, metadata: dict, size: int) -> None:
    """The native writer records the admitted capture scope in each receipt."""
    capture = metadata.get("capture")
    scope = {
        "site_id": item.site_id, "source_id": item.source_id, "generation_id": item.generation_id,
        "device_id": item.device_id, "address_id": item.address_id,
    }
    fields = {"session_id": item.session_id, "observed_at_ns": item.observed_at_ns, "size": size}
    if (
        item.raw_locator != f"switch_port_inventory/session-{item.session_id}/1.raw"
        or type(capture) is not dict
        or any(type(capture.get(key)) is not int or capture[key] != value for key, value in scope.items())
        or any(type(metadata.get(key)) is not int or metadata[key] != value for key, value in fields.items())
    ):
        raise PermissionError("native switch port Raw receipt binding differs from indexed capture")


def read_collection_raw(site: _ReadOnlySite, task_id: int) -> tuple[CollectionHistoryItem, bytes]:
    """Read one indexed Raw payload without changing the existing caller contract."""
    item, payload, _receipt = read_collection_raw_evidence(site, task_id)
    return item, payload


def read_closed_collection_raw(site: _ReadOnlySite, task_id: int) -> tuple[CollectionHistoryItem, bytes]:
    """Return closed History Raw only when its original Tasks binding agrees."""
    with site.transaction_guard():
        item, payload, _receipt = read_collection_raw_evidence(site, task_id)
        _require_raw_tasks_history_binding(site, item)
    return item, payload


def read_persisted_task_page(site, *, operation=None, state=None, before_session_id=None, limit=50,
                             time_kind=None, from_at=None, before_at=None):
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
              "COMPLETED", "RAW_ONLY", "FAILED", "CANCELLED", "DRAIN_UNCONFIRMED"}
    if operation is not None and operation not in operations:
        raise ValueError("unknown task operation")
    if state is not None and state not in states:
        raise ValueError("unknown persisted task state")
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("bounded task page required")
    if before_session_id is not None:
        _positive(before_session_id, "before_session_id")
    items = []
    qp_targets = []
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
            "c.admitted_at_ns,c.completed_at_ns,c.outcome,c.fact_count," + qp_columns +
            " FROM picked p LEFT JOIN tasks t ON t.task_id=p.task_id "
            "LEFT JOIN collection_admissions c USING(session_id) " + qp_join +
            " ORDER BY p.session_id DESC", (*args, limit + 1),
        ).fetchall()
        for row in rows[:limit]:
            sid, tid, source, generation, persisted, ct, op, cs, cg, device, address, role, admitted, completed, outcome, facts, qi, qd, qa, qr = row
            if ct is None and qi is None:
                continue
            if persisted not in states or (ct is not None and qi is not None):
                raise ValueError("invalid persisted task ownership")
            if qi is not None:
                op, device, address, role = "QUICK_PING", qd, qa, qr
                if source is None or generation is None:
                    raise ValueError("missing Quick Ping source identity")
            elif tid != ct or (source, generation) != (cs, cg) or op not in _OPERATIONS:
                raise ValueError("persisted task/session identity mismatch")
            if (operation is not None and op != operation) or (state is not None and persisted != state):
                continue
            items.append(dict(session_id=sid, task_id=tid, operation=op, state=persisted, device_id=device,
                              address_id=address, role=role, admitted_at_ns=admitted, completed_at_ns=completed,
                              outcome=outcome, fact_count=facts))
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
    qp_evidence = read_task_page_quick_ping_facts(site, qp_targets)
    matched, unknown_time_count = [], 0
    for item in items:
        evidence = qp_evidence.get(item["session_id"]) if item["operation"] == "QUICK_PING" else None
        item.update(first_probe_received_at=None, last_probe_received_at=None, quick_ping_fact_evidence=None)
        if item["operation"] == "QUICK_PING" and item["state"] == "COMPLETED":
            item["quick_ping_fact_evidence"] = "UNAVAILABLE"
            if evidence is not None:
                count, first, last, _probe_times = evidence
                item.update(fact_count=count, first_probe_received_at=first, last_probe_received_at=last,
                            quick_ping_fact_evidence="COMMITTED_HISTORY")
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
