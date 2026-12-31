"""Durable Tasks, source bytes and report evidence for local MESH analysis."""

from collections.abc import Callable, Iterator
from contextlib import ExitStack, closing, contextmanager
from hashlib import sha256
import json
import re
import sqlite3
from tempfile import SpooledTemporaryFile
from time import time_ns
from typing import BinaryIO

from fastapi import HTTPException

from netconsole.application.rail_transit.v2_local_mesh_log import (
    LocalMeshLogInspection, MESH_REPORT_MAX_BYTES, _safe_source_name,
)
from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object
from netconsole.application.rail_transit.v2_stopped_site_copy import _write_and_flush_new_file
from netconsole.backend.v2_product_launch_rotation import require_retired_launch_closed
from netconsole.repositories.v2_integer_foundation import _verify_exact_table
from netconsole.repositories.v2_persistent_collection_tasks import _tasks_history_transaction
from netconsole.storage.v2_catalog_operator_receipt import _protected_profile
from netconsole.storage.v2_persistent_bootstrap import pin_persistent_windows_root

_TABLE = "local_mesh_analyses"
_PRE_RETRY_DDL = """CREATE TABLE local_mesh_analyses (
    task_id INTEGER PRIMARY KEY CHECK(task_id > 0),
    session_id INTEGER NOT NULL UNIQUE CHECK(session_id > 0),
    origin_launch_id TEXT NOT NULL CHECK(length(origin_launch_id)=32 AND origin_launch_id NOT GLOB '*[^0-9a-f]*'),
    writer_launch_id TEXT NOT NULL CHECK(length(writer_launch_id)=32 AND writer_launch_id NOT GLOB '*[^0-9a-f]*'),
    source_name TEXT NOT NULL CHECK(length(source_name) BETWEEN 1 AND 240),
    input_format TEXT NOT NULL CHECK(input_format IN ('text','gzip')),
    raw_sha256 TEXT NOT NULL CHECK(length(raw_sha256)=64 AND raw_sha256 NOT GLOB '*[^0-9a-f]*'),
    raw_size INTEGER NOT NULL CHECK(raw_size BETWEEN 1 AND 104857600),
    raw_file_id TEXT CHECK(length(raw_file_id)=32 AND raw_file_id NOT GLOB '*[^0-9a-f]*'),
    directory_id TEXT CHECK(length(directory_id)=32 AND directory_id NOT GLOB '*[^0-9a-f]*'),
    state TEXT NOT NULL CHECK(state IN ('STAGING_RAW','RAW_READY','RAW_ONLY','COMPLETED','CANCELLED','UNCONFIRMED')),
    report_id TEXT UNIQUE CHECK(length(report_id)=32 AND report_id NOT GLOB '*[^0-9a-f]*'),
    report_file_id TEXT CHECK(length(report_file_id)=32 AND report_file_id NOT GLOB '*[^0-9a-f]*'),
    report_json TEXT CHECK(length(report_json) BETWEEN 2 AND 65536),
    failure_code TEXT CHECK(failure_code IN ('INTERRUPTED','PARSE_FAILED','REPORT_FAILED','RAW_UNCONFIRMED')),
    created_at_ns INTEGER NOT NULL CHECK(created_at_ns > 0),
    UNIQUE(raw_sha256,input_format),
    CHECK((raw_file_id IS NULL) = (directory_id IS NULL)),
    CHECK(state NOT IN ('RAW_READY','RAW_ONLY','COMPLETED') OR raw_file_id IS NOT NULL),
    CHECK((state='COMPLETED' AND report_id IS NOT NULL AND report_file_id IS NOT NULL AND report_json IS NOT NULL)
       OR (state<>'COMPLETED' AND report_id IS NULL AND report_file_id IS NULL AND report_json IS NULL))
) STRICT"""
_DDL = _PRE_RETRY_DDL.replace(
    "    UNIQUE(raw_sha256,input_format),",
    """    replacement_task_id INTEGER UNIQUE,
    CHECK(replacement_task_id IS NULL OR (replacement_task_id > task_id
       AND state='CANCELLED' AND failure_code IS 'INTERRUPTED')),""",
)
_DIGEST_INDEX = "local_mesh_active_source"
_DIGEST_INDEX_DDL = f"""CREATE UNIQUE INDEX {_DIGEST_INDEX} ON {_TABLE}(raw_sha256,input_format)
    WHERE replacement_task_id IS NULL"""
_TASK_STATES = {"STAGING_RAW": "RUNNING", "RAW_READY": "RUNNING", "RAW_ONLY": "FAILED",
                "COMPLETED": "COMPLETED", "CANCELLED": "CANCELLED", "UNCONFIRMED": "DRAIN_UNCONFIRMED"}
_BLOCK = 64 * 1024
_DIGEST = re.compile(r"[0-9a-f]{64}")


def _verify_schema(db, *, schema="main", create=False):
    objects = [tuple(row) for row in db.execute(
        f"SELECT type,name,tbl_name,sql FROM {schema}.sqlite_schema "
        "WHERE name IN (?,?) OR (tbl_name=? AND sql IS NOT NULL) ORDER BY type DESC,name",
        (_TABLE, _DIGEST_INDEX, _TABLE),
    )]
    if not objects:
        if not create:
            return None
        _create_retry_schema(db, schema)
        return _DDL
    if objects == [("table", _TABLE, _TABLE, _PRE_RETRY_DDL)]:
        return _PRE_RETRY_DDL
    _verify_exact_table(db, _TABLE, _DDL, "Local MESH History", schema=schema)
    if (len(objects) != 2 or objects[1][:3] != ("index", _DIGEST_INDEX, _TABLE)
            or " ".join((objects[1][3] or "").split()) != " ".join(_DIGEST_INDEX_DDL.split())):
        raise ValueError("Local MESH History source index differs from the V2 contract")
    return _DDL


def _create_retry_schema(db, schema):
    db.execute(_DDL.replace("CREATE TABLE ", f"CREATE TABLE {schema}.", 1))
    db.execute(_DIGEST_INDEX_DDL.replace("CREATE UNIQUE INDEX ", f"CREATE UNIQUE INDEX {schema}.", 1))


def _upgrade_retry_schema(db, schema):
    old = _TABLE + "__before_retry"
    if db.execute(f"SELECT 1 FROM {schema}.sqlite_schema WHERE name=? OR type IN ('trigger','view')", (old,)).fetchone():
        raise ValueError("Local MESH History migration has unreviewed schema objects")
    if db.execute(f"SELECT 1 FROM {schema}.sqlite_schema s, pragma_foreign_key_list(s.name, ?) fk "
                  "WHERE s.type='table' AND lower(fk.[table])=?", (schema, _TABLE)).fetchone():
        raise ValueError("Local MESH History migration has a dependent foreign key")
    db.execute(f"ALTER TABLE {schema}.{_TABLE} RENAME TO {old}")
    _create_retry_schema(db, schema)
    db.execute(f"INSERT INTO {schema}.{_TABLE} SELECT *,NULL FROM {schema}.{old}")
    db.execute(f"DROP TABLE {schema}.{old}")


def _chunks(stream: BinaryIO, check_active: Callable[[], None]) -> Iterator[bytes]:
    stream.seek(0)
    while chunk := stream.read(_BLOCK):
        check_active()
        yield chunk


def _verify_file(root, handle, size, digest, check_active, copy_to=None):
    if root.api.snapshot_length(handle, size) != size:
        raise ValueError("Local MESH evidence size differs")
    found = sha256()
    for chunk in root.api.snapshot_chunks(handle, size):
        check_active()
        found.update(chunk)
        if copy_to is not None:
            copy_to.write(chunk)
    if found.hexdigest() != digest:
        raise ValueError("Local MESH evidence digest differs")


def _create_file(root, target, held):
    handle, identity = root.api.create_empty_raw_slot(target, held)
    root.acl.check(handle, protected=False)
    if f"{int(identity.volume):016x}" != root.volume_id:
        raise ValueError("Local MESH file crossed the approved volume")
    return handle, bytes(identity.file_id).hex()


def _read_file(root, target, identity, size, digest, check_active, copy_to=None):
    with ExitStack() as held:
        handle, found = _pin_raw_object(root, target, held)
        if identity != found:
            raise ValueError("Local MESH file identity differs")
        _verify_file(root, handle, size, digest, check_active, copy_to)


def _read_interrupted_analysis(site, tasks, prior_launch_id):
    with closing(site._open("history")) as history:
        history.execute("PRAGMA trusted_schema=OFF")
        if not _verify_schema(history):
            return None
        history.row_factory = sqlite3.Row
        pending = history.execute(f"SELECT * FROM {_TABLE} WHERE state IN ('STAGING_RAW','RAW_READY') LIMIT 2").fetchall()
        if not pending:
            return None
        if len(pending) != 1 or pending[0]["writer_launch_id"] != prior_launch_id or pending[0]["failure_code"] is not None:
            raise PermissionError("Local MESH pending writer evidence differs")
        row = dict(pending[0])
        if history.execute("SELECT 1 FROM collection_history_index WHERE task_id=?", (row["task_id"],)).fetchone():
            raise PermissionError("Local MESH Task has another History binding")
    LocalMeshLogHistory._check_binding(tasks, row)
    has_exports = tasks.execute(
        "SELECT 1 FROM sqlite_schema WHERE type='table' AND name='product_export_tasks'",
    ).fetchone() is not None
    if tasks.execute("""SELECT
        (SELECT count(*) FROM sessions WHERE task_id=:task) = 1
        AND NOT EXISTS (SELECT 1 FROM tasks WHERE parent_task_id=:task)
        AND NOT EXISTS (SELECT 1 FROM collection_admissions WHERE task_id=:task)
        AND NOT EXISTS (SELECT 1 FROM quick_ping_admissions WHERE session_id=:session)
        AND NOT EXISTS (SELECT 1 FROM parent_task_journals WHERE parent_task_id=:task)
        AND NOT EXISTS (SELECT 1 FROM parent_child_attempts WHERE owner_task_id=:task)
        """ + (" AND NOT EXISTS (SELECT 1 FROM product_export_tasks WHERE task_id=:task)" if has_exports else ""),
        {"task": row["task_id"], "session": row["session_id"]},
    ).fetchone() != (1,):
        raise PermissionError("Local MESH Task has another owner binding")
    return row


def _verify_interrupted_raw(site, root, row, *, flush=False):
    if row["raw_file_id"] is None:
        return False  # Writer stopped before binding the Raw object.
    with ExitStack() as held:
        directory, _ = LocalMeshLogHistory._directory(site, root, row, held)
        raw = directory / "input.raw"
        with ExitStack() as reader:
            handle, identity = _pin_raw_object(root, raw, reader)
            if identity != row["raw_file_id"]:
                raise PermissionError("Local MESH interrupted Raw identity differs")
            size = root.api.snapshot_length(handle, row["raw_size"])
            if row["state"] == "STAGING_RAW" and size < row["raw_size"]:
                return False
            _verify_file(root, handle, row["raw_size"], row["raw_sha256"], lambda: None)
        if flush and row["state"] == "STAGING_RAW":
            with ExitStack() as writer:
                handle, identity = _pin_raw_object(root, raw, writer, write=True)
                if identity != row["raw_file_id"]:
                    raise PermissionError("Local MESH interrupted Raw identity differs before flush")
                _write_and_flush_new_file(handle, ())
            _read_file(root, raw, row["raw_file_id"], row["raw_size"], row["raw_sha256"], lambda: None)
    return True


def verify_interrupted_local_mesh_task(site, tasks, *, prior_launch_id, receipt):
    """Prove an exact pending task while old writer rotation holds DATA exclusion."""
    row = _read_interrupted_analysis(site, tasks, prior_launch_id)
    if row is None:
        return None
    with pin_persistent_windows_root(receipt.root) as root:
        if (root.volume_id, root.file_id) != (receipt.root_volume_id, receipt.root_file_id):
            raise PermissionError("Local MESH recovery DATA root changed")
        _verify_interrupted_raw(site, root, row)
    return row["task_id"]


class LocalMeshLogHistory:
    def __init__(self, runtime):
        self._runtime = runtime

    @contextmanager
    def _read(self, site):
        with site.transaction_guard(), closing(site._open("history")) as history, closing(site._open("tasks")) as tasks:
            history.execute("PRAGMA trusted_schema=OFF")
            tasks.execute("PRAGMA trusted_schema=OFF")
            history.row_factory = sqlite3.Row
            yield history, tasks

    @staticmethod
    def _check_binding(tasks, row):
        task = tasks.execute(
            "SELECT t.state,t.parent_task_id,s.task_id,s.source_id,s.generation_id "
            "FROM tasks t JOIN sessions s USING(task_id) WHERE t.task_id=? AND s.session_id=?",
            (row["task_id"], row["session_id"]),
        ).fetchone()
        if task != (_TASK_STATES[row["state"]], None, row["task_id"], None, None):
            raise ValueError("Local MESH Task/Session evidence differs")

    def _state(self, row):
        if row["writer_launch_id"] != self._runtime.launch_id and row["state"] in {"STAGING_RAW", "RAW_READY"}:
            return "UNCONFIRMED"
        return row["state"]

    def _summary(self, row):
        return {key: row[key] for key in ("origin_launch_id", "source_name", "input_format", "raw_size", "raw_sha256",
                                         "report_id", "failure_code")} | {
            "state": self._state(row), "task_id": str(row["task_id"]), "session_id": str(row["session_id"]),
        }

    def claim_interrupted(self):
        prior = getattr(self._runtime, "recovered_writer_launch_id", None)
        if prior is None:
            return
        with self._runtime.hold_site(exclusive=True) as (site, root, _), site.transaction_guard():
            with closing(site._open("tasks")) as tasks:
                row = _read_interrupted_analysis(site, tasks, prior)
            if row is None:
                return
            if not _verify_interrupted_raw(site, root, row, flush=True):
                self._transition(site, row, "CANCELLED", failure_code="INTERRUPTED")
                return
            # A second abrupt exit must prove this writer against the same task.
            self._transition(site, row, "RAW_READY", writer_launch_id=self._runtime.launch_id)
            return row

    def recover_claimed(self, row, check_active):
        with self._runtime.hold_site() as (site, root, held):
            with SpooledTemporaryFile(max_size=1024 * 1024, prefix="netconsole-mesh-recovery-") as raw:
                try:
                    check_active()
                    directory, _ = self._directory(site, root, row, held)
                    _read_file(root, directory / "input.raw", row["raw_file_id"], row["raw_size"],
                               row["raw_sha256"], check_active, raw)
                except (TimeoutError, HTTPException):
                    self._transition(site, row, "RAW_ONLY", failure_code="INTERRUPTED")
                    raise
                except (OSError, ValueError):
                    self._transition(site, row, "UNCONFIRMED", failure_code="RAW_UNCONFIRMED")
                    raise
                return self._analyze(site, root, row, directory, raw, check_active)

    def page(self, *, before_task: int | None, limit: int) -> dict:
        with self._runtime.hold_site() as (site, _, __), self._read(site) as (db, tasks):
            if not _verify_schema(db):
                return {"items": [], "next_before_task": None}
            where = "" if before_task is None else "WHERE task_id<?"
            values = (limit + 1,) if before_task is None else (before_task, limit + 1)
            rows = db.execute(f"SELECT * FROM {_TABLE} {where} ORDER BY task_id DESC LIMIT ?", values).fetchall()
            for row in rows[:limit]:
                self._check_binding(tasks, row)
            return {"items": [self._summary(row) for row in rows[:limit]],
                    "next_before_task": str(rows[limit - 1]["task_id"]) if len(rows) > limit else None}

    @staticmethod
    def _directory(site, root, row, held, *, create=False):
        raw = site.directory / "raw"
        base = raw / "local_mesh_log"
        target = base / f"session-{row['session_id']}"
        if create:
            base.mkdir(exist_ok=True)
        _, raw_id = _pin_raw_object(root, raw, held, directory=True)
        _, base_id = _pin_raw_object(root, base, held, directory=True)
        if create:
            target.mkdir()
        _, target_id = _pin_raw_object(root, target, held, directory=True)
        if (len({raw_id, base_id, target_id, root.file_id}) != 4
                or not create and target_id != row["directory_id"]):
            raise ValueError("Local MESH Raw directory identity differs")
        return target, target_id

    @staticmethod
    def _transition(site, row, state, **updates):
        with _tasks_history_transaction(site) as db:
            _verify_schema(db, schema="history_db")
            LocalMeshLogHistory._check_binding(db, row)
            db.execute(f"UPDATE history_db.{_TABLE} SET state=?"
                       + "".join(f", {key}=?" for key in updates)
                       + " WHERE task_id=? AND session_id=? AND writer_launch_id=? AND state=?",
                       (state, *updates.values(), row["task_id"], row["session_id"], row["writer_launch_id"], row["state"]))
            if db.execute("SELECT changes()").fetchone() != (1,):
                raise ValueError("Local MESH History transition lost its binding")
            db.execute("UPDATE tasks SET state=? WHERE task_id=? AND state=? AND parent_task_id IS NULL",
                       (_TASK_STATES[state], row["task_id"], _TASK_STATES[row["state"]]))
            if db.execute("SELECT changes()").fetchone() != (1,):
                raise ValueError("Local MESH Task transition lost its binding")
        row.update(state=state, **updates)

    def _cancelled_raw_is_incomplete(self, site, root, row, raw, check_active):
        if row["raw_file_id"] is None:
            return True
        with ExitStack() as held:
            directory, _ = self._directory(site, root, row, held)
            handle, identity = _pin_raw_object(root, directory / "input.raw", held)
            if identity != row["raw_file_id"]:
                raise PermissionError("Local MESH cancelled Raw identity differs")
            size = root.api.snapshot_length(handle, row["raw_size"])
            if size == row["raw_size"]:
                return False
            raw.seek(0)
            for chunk in root.api.snapshot_chunks(handle, size):
                check_active()
                if chunk != raw.read(len(chunk)):
                    raise PermissionError("Local MESH cancelled Raw differs from the submitted prefix")
        return True

    def _admit(self, site, root, raw, *, digest, size, format, name, check_active):
        with _tasks_history_transaction(site) as db:
            legacy = _verify_schema(db, schema="history_db", create=True) == _PRE_RETRY_DDL
            db.row_factory = sqlite3.Row
            found = db.execute(f"SELECT * FROM history_db.{_TABLE} WHERE raw_sha256=? AND input_format=?"
                               + ("" if legacy else " AND replacement_task_id IS NULL"),
                               (digest, format)).fetchone()
            db.row_factory = None
            if found is not None:
                self._check_binding(db, found)
                if found["raw_size"] != size:
                    raise ValueError("Local MESH source identity differs")
                if (found["state"] != "CANCELLED" or found["failure_code"] != "INTERRUPTED"
                        or not self._cancelled_raw_is_incomplete(site, root, found, raw, check_active)):
                    return dict(found), False
            check_active()
            if legacy and found is not None:
                _upgrade_retry_schema(db, "history_db")
            task = db.execute("INSERT INTO tasks(state) VALUES ('RUNNING')").lastrowid
            session = db.execute("INSERT INTO sessions(task_id) VALUES (?)", (task,)).lastrowid
            if found is not None:
                db.execute(f"UPDATE history_db.{_TABLE} SET replacement_task_id=? WHERE task_id=?",
                           (task, found["task_id"]))
            row = {"task_id": task, "session_id": session, "origin_launch_id": self._runtime.launch_id,
                   "writer_launch_id": self._runtime.launch_id,
                   "source_name": _safe_source_name(name), "input_format": format, "raw_sha256": digest,
                   "raw_size": size, "state": "STAGING_RAW", "created_at_ns": time_ns()}
            db.execute(f"INSERT INTO history_db.{_TABLE} ({','.join(row)}) VALUES ({','.join('?' for _ in row)})",
                       tuple(row.values()))
        return row, True

    @staticmethod
    def _result(row):
        result = json.loads(row["report_json"])
        source = result.get("source") if isinstance(result, dict) else None
        if (not isinstance(source, dict) or result.get("report_id") != row["report_id"]
                or source.get("raw_sha256") != row["raw_sha256"] or source.get("raw_size") != row["raw_size"]
                or source.get("name") != row["source_name"] or result.get("report_format") not in ("json", "zip")
                or type(result.get("report_size")) is not int or not 0 < result["report_size"] <= MESH_REPORT_MAX_BYTES
                or not isinstance(result.get("report_sha256"), str) or not _DIGEST.fullmatch(result["report_sha256"])):
            raise ValueError("Local MESH report metadata differs from History")
        return result | {"task_id": str(row["task_id"]), "session_id": str(row["session_id"]),
                         "origin_launch_id": row["origin_launch_id"]}

    def _replay(self, site, root, held, row, check_active, copy_to=None):
        result = self._result(row)
        directory, _ = self._directory(site, root, row, held)
        _read_file(root, directory / "input.raw", row["raw_file_id"], row["raw_size"], row["raw_sha256"], check_active)
        _read_file(root, directory / (row["report_id"] + "." + result["report_format"]), row["report_file_id"],
                   result["report_size"], result["report_sha256"], check_active, copy_to)
        return result

    def get(self, *, task_id=None, report_id=None, check_active, copy_to=None):
        with self._runtime.hold_site() as (site, root, held):
            with self._read(site) as (db, tasks):
                if not _verify_schema(db):
                    return None
                if task_id is not None:
                    row = db.execute(f"SELECT * FROM {_TABLE} WHERE task_id=?", (task_id,)).fetchone()
                else:
                    row = db.execute(f"SELECT * FROM {_TABLE} WHERE report_id=?", (report_id,)).fetchone()
                if row is None:
                    return None
                self._check_binding(tasks, row)
                if row["state"] != "COMPLETED":
                    return self._summary(row) if task_id is not None else None
            return self._replay(site, root, held, row, check_active, copy_to)

    def _sealed_row(self, site, task_id, session_id, origin_launch_id, raw_sha256):
        with self._read(site) as (db, tasks):
            if not _verify_schema(db):
                return None
            row = db.execute(f"SELECT * FROM {_TABLE} WHERE task_id=? AND session_id=? AND origin_launch_id=? "
                             "AND raw_sha256=? AND state IN ('COMPLETED','RAW_ONLY')",
                             (task_id, session_id, origin_launch_id, raw_sha256)).fetchone()
            if row is not None:
                self._check_binding(tasks, row)
                return dict(row)

    def read_raw(self, *, task_id, session_id, origin_launch_id, raw_sha256, check_active, copy_to):
        with self._runtime.hold_site() as (site, root, held):
            row = self._sealed_row(site, task_id, session_id, origin_launch_id, raw_sha256)
            if row is None:
                return None
            directory, _ = self._directory(site, root, row, held)
            _read_file(root, directory / "input.raw", row["raw_file_id"], row["raw_size"], row["raw_sha256"],
                       check_active, copy_to)
            mime = "application/gzip" if row["input_format"] == "gzip" else "application/octet-stream"
            return mime, row["raw_size"], row["raw_sha256"]

    @contextmanager
    def _prior_writer_closed(self, row):
        prior = row["writer_launch_id"]
        runtime = self._runtime
        if prior == runtime.launch_id:
            raise PermissionError("Local MESH writer still belongs to the current launch")
        if runtime.recovered_writer_launch_id == prior:
            yield
            return
        location = runtime._selection.location
        with _protected_profile(location.directory) as control, ExitStack() as held:
            if (control.volume_id, control.file_id) != (location.volume_id, location.file_id):
                raise PermissionError("Local MESH CONTROL identity changed")
            try:
                require_retired_launch_closed(runtime._selection, runtime._receipt, control, held,
                                              launch_id=prior, static_file_id=runtime.pins.static_file_id)
            except (OSError, ValueError) as exc:
                raise PermissionError("Local MESH previous writer closure is unconfirmed") from exc
            yield

    def _capture_raw(self, site, root, held, row, raw, check_active):
        try:
            check_active()
            directory, directory_id = self._directory(site, root, row, held, create=True)
            raw_path = directory / "input.raw"
            with ExitStack() as writer:
                handle, raw_id = _create_file(root, raw_path, writer)
                self._transition(site, row, "STAGING_RAW", raw_file_id=raw_id, directory_id=directory_id)
                _write_and_flush_new_file(handle, _chunks(raw, check_active))
            # Once the writer has closed, finish the single size-bounded
            # verification pass even if the analysis request is cancelled.
            _read_file(root, raw_path, raw_id, row["raw_size"], row["raw_sha256"], lambda: None)
        except (TimeoutError, HTTPException):
            self._transition(site, row, "CANCELLED", failure_code="INTERRUPTED")
            raise
        except Exception:
            self._transition(site, row, "UNCONFIRMED", failure_code="RAW_UNCONFIRMED")
            raise
        try:
            check_active()
        except (TimeoutError, HTTPException):
            self._transition(site, row, "RAW_ONLY", failure_code="INTERRUPTED")
            raise
        self._transition(site, row, "RAW_READY")
        return directory

    def _resume_raw(self, site, root, held, row, check_active, *, copy_to=None):
        state = row["state"]
        if row["raw_file_id"] is None or (state not in {"STAGING_RAW", "RAW_READY"}
                and (state != "RAW_ONLY" or row["failure_code"] not in {"INTERRUPTED", "REPORT_FAILED"})):
            raise ValueError("Local MESH source already has an unconfirmed or non-retryable analysis")
        directory, _ = self._directory(site, root, row, held)
        if state in {"STAGING_RAW", "RAW_READY"}:
            with self._prior_writer_closed(row):
                if state == "STAGING_RAW":
                    with ExitStack() as writer:
                        handle, identity = _pin_raw_object(root, directory / "input.raw", writer, write=True)
                        if identity != row["raw_file_id"]:
                            raise ValueError("Local MESH Raw file identity differs")
                        _write_and_flush_new_file(handle, ())
                _read_file(root, directory / "input.raw", row["raw_file_id"], row["raw_size"], row["raw_sha256"], check_active)
                self._transition(site, row, "RAW_READY", writer_launch_id=self._runtime.launch_id)
        else:
            _read_file(root, directory / "input.raw", row["raw_file_id"], row["raw_size"], row["raw_sha256"],
                       check_active, copy_to)
            check_active()
            self._transition(site, row, "RAW_READY", writer_launch_id=self._runtime.launch_id, failure_code=None)
        return directory

    def retry_sealed(self, *, task_id, session_id, origin_launch_id, raw_sha256, check_active):
        with self._runtime.hold_site() as (site, root, held):
            row = self._sealed_row(site, task_id, session_id, origin_launch_id, raw_sha256)
            if row is None:
                return None
            if row["state"] == "COMPLETED":
                return self._replay(site, root, held, row, check_active)
            if row["failure_code"] not in {"INTERRUPTED", "REPORT_FAILED"}:
                return None
            with SpooledTemporaryFile(max_size=1024 * 1024, prefix="netconsole-mesh-retry-") as raw:
                directory = self._resume_raw(site, root, held, row, check_active, copy_to=raw)
                return self._analyze(site, root, row, directory, raw, check_active)

    def capture(self, raw, *, digest, size, format, name, check_active):
        with self._runtime.hold_site() as (site, root, held):
            row, created = self._admit(site, root, raw, digest=digest, size=size, format=format, name=name,
                                       check_active=check_active)
            if row["state"] == "COMPLETED":
                return self._replay(site, root, held, row, check_active)
            directory = (self._capture_raw(site, root, held, row, raw, check_active) if created
                         else self._resume_raw(site, root, held, row, check_active))
            return self._analyze(site, root, row, directory, raw, check_active)

    def _analyze(self, site, root, row, directory, raw, check_active):
        parsed = False
        try:
            with SpooledTemporaryFile(max_size=1024 * 1024, prefix="netconsole-mesh-analysis-") as content:
                scanner = LocalMeshLogInspection(compressed=row["input_format"] == "gzip", content=content)
                for chunk in _chunks(raw, check_active):
                    scanner.feed(chunk)
                result, report = scanner.analyze_report(
                    expected_sha256=row["raw_sha256"], source_name=row["source_name"], check_active=check_active,
                    evidence={"site_id": str(site.site_id), "task_id": str(row["task_id"]),
                              "session_id": str(row["session_id"]), "origin_launch_id": row["origin_launch_id"],
                              "input_format": row["input_format"]},
                )
            parsed = True
            with report:
                report_path = directory / (result["report_id"] + "." + result["report_format"])
                with ExitStack() as writer:
                    handle, report_id = _create_file(root, report_path, writer)
                    _write_and_flush_new_file(handle, _chunks(report, check_active))
            _read_file(root, report_path, report_id, result["report_size"], result["report_sha256"], check_active)
            check_active()
            self._transition(site, row, "COMPLETED", report_id=result["report_id"], report_file_id=report_id,
                             report_json=json.dumps(result, sort_keys=True, separators=(",", ":")))
        except Exception as exc:
            if isinstance(exc, (TimeoutError, HTTPException)):
                failure = "INTERRUPTED"
            elif parsed or isinstance(exc, (OSError, sqlite3.DatabaseError)):
                failure = "REPORT_FAILED"
            else:
                failure = "PARSE_FAILED"
            self._transition(site, row, "RAW_ONLY", failure_code=failure)
            raise
        return self._result(row)
