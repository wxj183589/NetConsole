"""Atomic V2 Current and History publication for device software versions."""

import re
import sqlite3
from contextlib import closing
from threading import Event

from netconsole.core.v2_integer_identity import require_id
from netconsole.repositories import v2_persistent_collection_tasks as collection_tasks
from netconsole.repositories.v2_integer_foundation import (
    _DEVICE_SOFTWARE_VERSION_CURRENT_DDL,
    _DEVICE_SOFTWARE_VERSION_FACTS_DDL,
    _SCHEMA_VERSION,
)

from netconsole.repositories.v2_persistent_management_address import management_address_is_closed

_HEX64 = re.compile(r"[0-9a-f]{64}")
_FACT_COLUMNS = frozenset({
    "task_id", "session_id", "site_id", "device_id", "address_id", "source_id",
    "generation_id", "role", "observed_at_ns", "evidence", "software_version",
    "software_major", "software_release",
})
_CURRENT_COLUMNS = _FACT_COLUMNS - {"task_id", "session_id", "site_id"}


def _qualify(db: sqlite3.Connection, site_id: int, table: str, domain: str) -> None:
    store_domain = ("history" if table == "device_software_version_facts" else "dynamic")
    if db.execute(f"SELECT site_id,domain,version FROM {domain}.site_meta LIMIT 2").fetchall() != [
        (site_id, store_domain, _SCHEMA_VERSION),
    ]:
        raise ValueError("device software version store identity mismatch")
    expected = (_DEVICE_SOFTWARE_VERSION_CURRENT_DDL if table == "device_software_version_current"
                else _DEVICE_SOFTWARE_VERSION_FACTS_DDL)
    actual = db.execute(
        f"SELECT sql FROM {domain}.sqlite_schema WHERE type='table' AND name=?", (table,),
    ).fetchone()
    if actual != (expected,):
        raise ValueError("device software version store requires the exact V2 schema")
    columns = {str(row[1]) for row in db.execute(f"PRAGMA {domain}.table_info({table})")}
    required = _CURRENT_COLUMNS if table == "device_software_version_current" else _FACT_COLUMNS
    if not required <= columns:
        raise ValueError("device software version store columns differ")


def _target_current(site, admission) -> None:
    with closing(site._open("static")) as static:
        static.execute("BEGIN")
        if management_address_is_closed(static, admission.address_id):
            raise PermissionError("device software version target is no longer current")
        target = static.execute(
            """SELECT 1 FROM devices AS d JOIN management_addresses AS a USING(device_id)
               WHERE d.device_id=? AND d.kind IN ('switch','ac','mr') AND d.retired=0
                 AND a.address_id=? AND a.role=?""",
            (admission.device_id, admission.address_id, admission.role),
        ).fetchone()
        binding = static.execute(
            """SELECT 1 FROM source_device_bindings AS b
               JOIN sources AS s USING(source_id)
               WHERE b.device_id=? AND b.source_id=? AND b.generation_id=?
                 AND b.generation_id=(SELECT max(generation_id) FROM source_generations WHERE source_id=b.source_id)
               LIMIT 1""",
            (admission.device_id, admission.source_id, admission.generation_id),
        ).fetchone()
    if target is None or binding is None:
        raise PermissionError("device software version target or source generation is no longer current")


def _write(db, admission, *, site_id: int, observed_at_ns: int, evidence: str, software_version: str,
           software_major: str | None, software_release: str | None) -> None:
    fact = (admission.task_id, admission.session_id, site_id, admission.device_id, admission.address_id,
            admission.source_id, admission.generation_id, admission.role, observed_at_ns, evidence,
            software_version, software_major, software_release)
    current = fact[3:]
    old_fact = db.execute(
        "SELECT * FROM history_db.device_software_version_facts WHERE task_id=?", (admission.task_id,),
    ).fetchone()
    if old_fact is not None and old_fact != fact:
        raise ValueError("device software version task already has a different immutable Fact")
    old_current = db.execute(
        "SELECT * FROM dynamic_db.device_software_version_current WHERE device_id=? AND address_id=?",
        (admission.device_id, admission.address_id),
    ).fetchone()
    if old_current is not None and old_current != current and observed_at_ns <= old_current[5]:
        raise ValueError("device software version Current is stale or conflicts at the same timestamp")
    if old_fact is None:
        db.execute(
            "INSERT INTO history_db.device_software_version_facts VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)", fact,
        )
    if old_current is None:
        db.execute(
            "INSERT INTO dynamic_db.device_software_version_current VALUES(?,?,?,?,?,?,?,?,?,?)", current,
        )
    elif old_current != current:
        db.execute(
            """UPDATE dynamic_db.device_software_version_current SET source_id=?,generation_id=?,role=?,
               observed_at_ns=?,evidence=?,software_version=?,software_major=?,software_release=?
               WHERE device_id=? AND address_id=?""",
            (*current[2:], *current[:2]),
        )
    if (db.execute("SELECT * FROM history_db.device_software_version_facts WHERE task_id=?",
                   (admission.task_id,)).fetchone() != fact
            or db.execute("SELECT * FROM dynamic_db.device_software_version_current WHERE device_id=? AND address_id=?",
                          (admission.device_id, admission.address_id)).fetchone() != current):
        raise ValueError("device software version publication differs from its exact Raw projection")


def commit_device_software_version_snapshot(
    site, admission: collection_tasks.CollectionAdmission, *, observed_at_ns: int, evidence: str,
    software_version: str, software_major: str | None, software_release: str | None,
    raw_receipt_sha256: str, raw_file_id: str, receipt_file_id: str, stop: Event | None = None,
) -> None:
    if (not site.active() or admission.operation != "DEVICE_DIAGNOSTIC"
            or admission.role not in {"PRIMARY", "BACKUP"}):
        raise ValueError("software version publication requires an exact active device diagnostic")
    stamp = require_id(observed_at_ns)
    text = software_version.strip() if type(software_version) is str else ""
    major = software_major.strip() if type(software_major) is str else None
    release = software_release.strip() if type(software_release) is str else None
    if (not text or len(text) > 512 or major is not None and not 1 <= len(major) <= 32
            or release is not None and not 1 <= len(release) <= 64
            or type(evidence) is not str or _HEX64.fullmatch(evidence) is None
            or type(raw_receipt_sha256) is not str or _HEX64.fullmatch(raw_receipt_sha256) is None
            or type(raw_file_id) is not str or re.fullmatch(r"[a-f0-9]{32}", raw_file_id) is None
            or type(receipt_file_id) is not str or re.fullmatch(r"[a-f0-9]{32}", receipt_file_id) is None
            or raw_file_id == receipt_file_id):
        raise ValueError("device software version Fact requires bounded exact Raw evidence")
    prepared = collection_tasks._prepare_collection_finish(
        site, admission, outcome="OBSERVED", fact_count=1, raw_receipt_sha256=raw_receipt_sha256,
        raw_file_id=raw_file_id, receipt_file_id=receipt_file_id,
        raw_locator=f"device_diagnostic/session-{admission.session_id}/1.raw", observed_at_ns=stamp,
    )
    with site.transaction_guard():
        _target_current(site, admission)
        with collection_tasks._tasks_history_transaction(site, include_dynamic=True) as db:
            if db.execute("SELECT state FROM tasks WHERE task_id=?", (admission.task_id,)).fetchone() != ("RUNNING",):
                raise PermissionError("software version publication requires the exact running Task")
            _qualify(db, site.site_id, "device_software_version_facts", "history_db")
            _qualify(db, site.site_id, "device_software_version_current", "dynamic_db")
            _write(db, admission, site_id=site.site_id, observed_at_ns=stamp, evidence=evidence,
                   software_version=text, software_major=major, software_release=release)
            collection_tasks._commit_collection_finish(db, site, admission, **prepared)
            if stop is not None and stop.is_set():
                raise InterruptedError("device software version stopped before terminal commit")


def read_device_software_version_current(site, *, device_id: int, address_id: int) -> dict[str, object]:
    if not site.active():
        raise ValueError("device software version read lease ended")
    device_id, address_id = require_id(device_id), require_id(address_id)
    with site.transaction_guard(), closing(site._open("static")) as static:
        static.execute("BEGIN")
        if management_address_is_closed(static, address_id):
            raise LookupError("device software version target is no longer current")
        target = static.execute(
            """SELECT a.role FROM devices AS d JOIN management_addresses AS a USING(device_id)
               WHERE d.device_id=? AND d.kind IN ('switch','ac','mr') AND d.retired=0 AND a.address_id=?""",
            (device_id, address_id),
        ).fetchone()
        if target is None:
            raise LookupError("device software version target is not enrolled")
        with closing(site._open("dynamic")) as dynamic:
            _qualify(dynamic, site.site_id, "device_software_version_current", "main")
            row = dynamic.execute(
                "SELECT device_id,address_id,source_id,generation_id,role,observed_at_ns,evidence,software_version,software_major,software_release"
                " FROM device_software_version_current WHERE device_id=? AND address_id=?",
                (device_id, address_id),
            ).fetchone()
            if row is None or row[4] != target[0]:
                return {"status": "absent", "device_id": device_id, "address_id": address_id,
                        "observed_at_ns": None, "software_version": None, "software_major": None,
                        "software_release": None, "evidence": None}
            binding = static.execute(
                """SELECT 1 FROM source_device_bindings WHERE device_id=? AND source_id=? AND generation_id=?
                   AND generation_id=(SELECT max(generation_id) FROM source_generations WHERE source_id=source_device_bindings.source_id)
                   LIMIT 1""", (device_id, row[2], row[3]),
            ).fetchone()
    if binding is None:
        return {"status": "absent", "device_id": device_id, "address_id": address_id,
                "observed_at_ns": None, "software_version": None, "software_major": None,
                "software_release": None, "evidence": None}
    if type(row[6]) is not str or _HEX64.fullmatch(row[6]) is None:
        raise ValueError("stored device software version Raw evidence digest is invalid")
    return {"status": "observed", "device_id": row[0], "address_id": row[1],
            "source_id": row[2], "generation_id": row[3], "role": row[4],
            "observed_at_ns": str(require_id(row[5])), "evidence": row[6],
            "software_version": row[7], "software_major": row[8], "software_release": row[9]}


def read_device_software_version_fact(site, *, task_id: int) -> dict[str, object]:
    if not site.active():
        raise ValueError("device software version History lease ended")
    task_id = require_id(task_id)
    with site.transaction_guard(), closing(site._open("history")) as history:
        _qualify(history, site.site_id, "device_software_version_facts", "main")
        row = history.execute(
            "SELECT * FROM device_software_version_facts WHERE task_id=?", (task_id,),
        ).fetchone()
    if row is None:
        raise LookupError("device software version History Fact was not indexed")
    return {"task_id": row[0], "session_id": row[1], "site_id": row[2], "device_id": row[3],
            "address_id": row[4], "source_id": row[5], "generation_id": row[6], "role": row[7],
            "observed_at_ns": str(require_id(row[8])), "evidence": row[9],
            "software_version": row[10], "software_major": row[11], "software_release": row[12]}


def read_device_software_version_history(
    site, *, device_id: int, address_id: int, after: tuple[int, int] | None = None, limit: int = 20,
) -> tuple[tuple[dict[str, object], ...], tuple[int, int] | None]:
    """Read a bounded, stable page of immutable software-version Facts."""
    if not site.active():
        raise ValueError("device software version History lease ended")
    device_id, address_id = require_id(device_id), require_id(address_id)
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("device software version History page limit is invalid")
    if after is not None and (type(after) is not tuple or len(after) != 2):
        raise ValueError("device software version History cursor is invalid")
    with site.transaction_guard(), closing(site._open("history")) as history:
        _qualify(history, site.site_id, "device_software_version_facts", "main")
        parameters: tuple[int, ...] = (device_id, address_id)
        cursor_clause = ""
        if after is not None:
            cursor_clause = " AND (h.observed_at_ns, h.task_id) < (?, ?)"
            parameters += (require_id(after[0]), require_id(after[1]))
        rows = history.execute(
            """SELECT h.task_id,h.session_id,h.site_id,h.device_id,h.address_id,h.source_id,h.generation_id,
                      h.role,h.observed_at_ns,f.evidence,f.software_version,f.software_major,f.software_release,
                      h.raw_receipt_sha256,h.fact_count
               FROM collection_history_index AS h INDEXED BY collection_history_target_time
               LEFT JOIN device_software_version_facts AS f
                 ON (f.task_id,f.session_id,f.site_id,f.device_id,f.address_id,f.source_id,f.generation_id,
                     f.role,f.observed_at_ns) =
                    (h.task_id,h.session_id,h.site_id,h.device_id,h.address_id,h.source_id,h.generation_id,
                     h.role,h.observed_at_ns)
               WHERE h.operation='DEVICE_DIAGNOSTIC' AND h.device_id=? AND h.address_id=? AND h.outcome='OBSERVED'"""
            + cursor_clause + " ORDER BY h.observed_at_ns DESC,h.task_id DESC LIMIT ?",
            (*parameters, limit + 1),
        ).fetchall()
    more = len(rows) > limit
    rows = rows[:limit]
    for row in rows:
        if (row[2] != site.site_id or row[14] != 1 or not row[10]
                or not _HEX64.fullmatch(row[9] or "") or not _HEX64.fullmatch(row[13] or "")):
            raise ValueError("device software version Fact differs from committed History evidence")
    items = tuple({
        "task_id": row[0], "session_id": row[1], "site_id": row[2], "device_id": row[3],
        "address_id": row[4], "source_id": row[5], "generation_id": row[6], "role": row[7],
        "observed_at_ns": str(require_id(row[8])), "evidence": row[9],
        "software_version": row[10], "software_major": row[11], "software_release": row[12],
        "raw_receipt_sha256": row[13],
    } for row in rows)
    next_cursor = (rows[-1][8], rows[-1][0]) if more and rows else None
    return items, next_cursor


__all__ = [
    "commit_device_software_version_snapshot", "read_device_software_version_current",
    "read_device_software_version_fact", "read_device_software_version_history",
]
