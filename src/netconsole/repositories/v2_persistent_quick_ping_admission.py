"""Admit one expressly approved Quick Ping task; never execute a probe."""

from contextlib import closing
from dataclasses import dataclass
import re
import sqlite3

from netconsole.core.v2_integer_identity import require_id
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite, _no_live_journals

# Opt-in schema contract, never created by the execution path.
_QUICK_PING_ADMISSION_DDL = """CREATE TABLE quick_ping_admissions (
    admission_id INTEGER PRIMARY KEY CHECK(admission_id > 0),
    session_id INTEGER NOT NULL UNIQUE REFERENCES sessions(session_id),
    device_id INTEGER NOT NULL CHECK(device_id > 0),
    address_id INTEGER NOT NULL CHECK(address_id > 0),
    role TEXT NOT NULL CHECK(role IN ('PRIMARY','BACKUP'))
) STRICT"""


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


def _target_is_current(site: _ReadOnlySite, request: QuickPingAdmission) -> bool:
    with closing(site._open("static")) as db:
        return db.execute(
            """SELECT 1 FROM management_addresses AS a JOIN devices AS d USING(device_id)
               WHERE a.address_id=? AND d.device_id=? AND a.role=? AND d.retired=0
                 AND ?=(SELECT max(generation_id) FROM source_generations JOIN sources USING(source_id) WHERE source_id=?)
                 AND EXISTS (SELECT 1 FROM source_device_bindings
                             WHERE source_id=? AND generation_id=? AND device_id=d.device_id)
               LIMIT 1""",
            (request.address_id, request.device_id, request.role,
             request.generation_id, request.source_id, request.source_id, request.generation_id),
        ).fetchone() is not None


def _admit_under_held_pins(site: _ReadOnlySite, request: QuickPingAdmission) -> AdmittedQuickPing:
    """Private SQL boundary. The caller owns native root/Static/Tasks/guard pins."""
    if not site.active() or request.site_id != site.site_id or not _target_is_current(site, request):
        raise ValueError("approved Quick Ping target is not current in this site")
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
            schema = db.execute(
                "SELECT sql FROM sqlite_schema WHERE type='table' AND name='quick_ping_admissions'",
            ).fetchone()
            # Exact opt-in schema, ignoring SQL whitespace only. No migration and
            # no schema side effect, even when an older Tasks file is approved.
            if schema is None or re.sub(r"\s+", " ", schema[0]) != re.sub(r"\s+", " ", _QUICK_PING_ADMISSION_DDL):
                raise ValueError("Quick Ping admission schema has not been independently provisioned")
            if db.execute(
                "SELECT 1 FROM sqlite_schema WHERE type='trigger' AND tbl_name IN ('tasks','sessions','quick_ping_admissions')",
            ).fetchone():
                raise ValueError("Quick Ping admission cannot execute Tasks triggers")
            if db.execute("SELECT 1 FROM quick_ping_admissions WHERE admission_id=?", (request.admission_id,)).fetchone():
                raise ValueError("Quick Ping approval was already consumed")
            task_id = require_id(db.execute("INSERT INTO tasks(state) VALUES ('ADMITTED')").lastrowid)
            session_id = require_id(db.execute(
                "INSERT INTO sessions(task_id,source_id,generation_id) VALUES (?,?,?)",
                (task_id, request.source_id, request.generation_id),
            ).lastrowid)
            db.execute(
                "INSERT INTO quick_ping_admissions VALUES (?,?,?,?,?)",
                (request.admission_id, session_id, request.device_id, request.address_id, request.role),
            )
            db.execute("COMMIT")
        except BaseException:
            if db.in_transaction:
                db.execute("ROLLBACK")
            raise
    return AdmittedQuickPing(site.site_id, request.admission_id, task_id, session_id)
