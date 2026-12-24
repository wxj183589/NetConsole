"""V2 Current and History projection for one AC FIT-AP resource snapshot."""

from __future__ import annotations

from contextlib import closing, nullcontext
from datetime import datetime
import json
import re
import sqlite3

from netconsole.core.v2_integer_identity import require_id
from netconsole.repositories.v2_integer_foundation import (
    _FIT_AP_RESOURCE_CURRENT_DDL, _FIT_AP_RESOURCE_FACTS_DDL, _SCHEMA_VERSION,
)
from netconsole.repositories.v2_persistent_catalog import _no_live_journals, _ReadOnlySite

_HEX64 = re.compile(r"[0-9a-f]{64}")
_MAX_RESOURCES_BYTES = 4 * 1024 * 1024


def _resources_json(resources: object) -> str:
    if type(resources) is not list or any(type(row) is not dict for row in resources):
        raise ValueError("FIT-AP resource snapshot must be a list of objects")
    try:
        encoded = json.dumps(resources, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError):
        raise ValueError("FIT-AP resource snapshot is not JSON-safe") from None
    if not 2 <= len(encoded.encode("utf-8")) <= _MAX_RESOURCES_BYTES:
        raise ValueError("FIT-AP resource snapshot exceeds its bounded size")
    return encoded


def _evidence(value: str) -> str:
    if type(value) is not str or _HEX64.fullmatch(value) is None:
        raise ValueError("FIT-AP resource snapshot requires a SHA-256 evidence digest")
    return value


def _qualify(
    db: sqlite3.Connection, site_id: int, domain: str, table: str, ddl: str, *, schema: str = "main",
) -> None:
    if schema not in {"main", "dynamic_db"}:
        raise ValueError("FIT-AP resource schema is not supported")
    if db.execute(f"SELECT site_id,domain,version FROM {schema}.site_meta LIMIT 2").fetchall() != [
        (site_id, domain, _SCHEMA_VERSION),
    ] or db.execute(
        f"SELECT sql FROM {schema}.sqlite_schema WHERE type='table' AND name=?", (table,),
    ).fetchone() != (ddl,) or db.execute(
        f"SELECT 1 FROM {schema}.sqlite_schema WHERE type='trigger' AND tbl_name=?", (table,),
    ).fetchone():
        raise ValueError(f"FIT-AP resource {domain} schema is not independently provisioned")


def _require_target(static: sqlite3.Connection, ac_id: int, address_id: int) -> None:
    if static.execute(
        """SELECT 1 FROM devices d JOIN management_addresses a USING(device_id)
           WHERE d.device_id=? AND d.kind='ac' AND d.retired=0 AND a.address_id=?""",
        (require_id(ac_id), require_id(address_id)),
    ).fetchone() is None:
        raise LookupError("AC resource target is not enrolled")


def _has_current_source(static: sqlite3.Connection, ac_id: int, source_id: int, generation_id: int) -> bool:
    return static.execute(
        """SELECT 1 FROM source_device_bindings b JOIN sources USING(source_id)
           WHERE b.device_id=? AND b.source_id=? AND b.generation_id=?
             AND b.generation_id=(SELECT max(generation_id) FROM source_generations WHERE source_id=b.source_id)
           LIMIT 1""", (ac_id, require_id(source_id), require_id(generation_id)),
    ).fetchone() is not None


def _ac_transaction_guard(site):
    return site.transaction_guard() if isinstance(site, _ReadOnlySite) else nullcontext()


def _target(site, ac_id: int, address_id: int, source_id: int, generation_id: int) -> None:
    with _ac_transaction_guard(site), closing(site._open("static")) as static:
        static.execute("BEGIN")
        _require_target(static, ac_id, address_id)
        if not _has_current_source(static, ac_id, source_id, generation_id):
            raise PermissionError("AC resource source generation is not current")


def publish_fit_ap_resource_snapshot(
    site, *, task_id: int, session_id: int, ac_id: int, address_id: int,
    source_id: int, generation_id: int, observed_at_ns: int, evidence: str,
    resources: object,
) -> int:
    """Publish one complete snapshot to Dynamic and its immutable History fact.

    The caller must already hold the approved V2 collector lease and must finish
    the shared Tasks/History index only after both projections read back.
    """
    if not site.active():
        raise ValueError("FIT-AP resource Dynamic lease ended")
    site_id = require_id(site.site_id)
    task_id, session_id = require_id(task_id), require_id(session_id)
    ac_id, address_id = require_id(ac_id), require_id(address_id)
    source_id, generation_id = require_id(source_id), require_id(generation_id)
    observed_at_ns = require_id(observed_at_ns)
    evidence = _evidence(evidence)
    payload = _resources_json(resources)
    with _ac_transaction_guard(site):
        _target(site, ac_id, address_id, source_id, generation_id)
        history_path = site.directory / "history.sqlite3"
        dynamic_path = site.directory / "dynamic.sqlite3"
        _no_live_journals(history_path)
        _no_live_journals(dynamic_path)
        history_row = (task_id, session_id, site_id, ac_id, address_id, source_id, generation_id,
                       observed_at_ns, evidence, payload)
        with closing(sqlite3.connect(history_path.as_uri() + "?mode=rw", uri=True, isolation_level=None, timeout=0)) as db:
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA synchronous=FULL")
            if db.execute("PRAGMA journal_mode").fetchone() != ("delete",):
                raise ValueError("FIT-AP resource History requires DELETE rollback journal mode")
            db.execute("ATTACH DATABASE ? AS dynamic_db", (dynamic_path.as_uri() + "?mode=rw",))
            try:
                _qualify(db, site_id, "history", "fit_ap_resource_facts", _FIT_AP_RESOURCE_FACTS_DDL)
                _qualify(
                    db, site_id, "dynamic", "fit_ap_resource_current", _FIT_AP_RESOURCE_CURRENT_DDL,
                    schema="dynamic_db",
                )
                if db.execute("PRAGMA dynamic_db.journal_mode").fetchone() != ("delete",):
                    raise ValueError("FIT-AP resource Dynamic requires DELETE rollback journal mode")
                db.execute("BEGIN IMMEDIATE")
                prior_fact = db.execute(
                    "SELECT task_id,session_id,site_id,ac_id,address_id,source_id,generation_id,observed_at_ns,evidence,resources_json "
                    "FROM fit_ap_resource_facts WHERE task_id=?", (task_id,),
                ).fetchone()
                if prior_fact is not None and prior_fact != history_row:
                    if prior_fact[7] >= observed_at_ns:
                        raise ValueError("FIT-AP resource Current is stale or conflicts at the same timestamp")
                    raise ValueError("FIT-AP resource History evidence differs from the existing task")
                prior_current = db.execute(
                    "SELECT ac_id,address_id,source_id,generation_id,observed_at_ns,evidence,resources_json "
                    "FROM dynamic_db.fit_ap_resource_current WHERE ac_id=? AND address_id=?", (ac_id, address_id),
                ).fetchone()
                current_row = (ac_id, address_id, source_id, generation_id, observed_at_ns, evidence, payload)
                if (
                    prior_current is not None and prior_current != current_row
                    and (prior_current[4] >= observed_at_ns or (
                        source_id == prior_current[2] and generation_id < prior_current[3]
                    ))
                ):
                    raise ValueError("FIT-AP resource Current is stale or conflicts at the same timestamp")
                if prior_current != current_row:
                    db.execute(
                        """INSERT INTO dynamic_db.fit_ap_resource_current
                           (observation_id,ac_id,address_id,source_id,generation_id,observed_at_ns,evidence,resources_json)
                           VALUES (NULL,?,?,?,?,?,?,?)
                           ON CONFLICT(ac_id,address_id) DO UPDATE SET source_id=excluded.source_id,
                             generation_id=excluded.generation_id,observed_at_ns=excluded.observed_at_ns,
                             evidence=excluded.evidence,resources_json=excluded.resources_json""",
                        current_row,
                    )
                if prior_fact is None:
                    db.execute(
                        """INSERT INTO fit_ap_resource_facts
                           (observation_id,task_id,session_id,site_id,ac_id,address_id,source_id,generation_id,
                            observed_at_ns,evidence,resources_json)
                           VALUES (NULL,?,?,?,?,?,?,?,?,?,?)""", history_row,
                    )
                db.execute("COMMIT")
            except BaseException:
                if db.in_transaction:
                    db.execute("ROLLBACK")
                raise
            finally:
                db.execute("DETACH DATABASE dynamic_db")
    return len(resources)


def read_fit_ap_resource_current(site, *, ac_id: int, address_id: int) -> dict:
    """Only a scoped, current-generation observation is a current AC snapshot."""
    ac_id, address_id = require_id(ac_id), require_id(address_id)
    if not site.active():
        raise ValueError("FIT-AP resource Current lease ended")
    with _ac_transaction_guard(site), closing(site._open("static")) as static:
        static.execute("PRAGMA trusted_schema=OFF")
        static.execute("PRAGMA query_only=ON")
        static.execute("BEGIN")
        _require_target(static, ac_id, address_id)
        with closing(site._open("dynamic")) as db:
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA query_only=ON")
            _qualify(db, site.site_id, "dynamic", "fit_ap_resource_current", _FIT_AP_RESOURCE_CURRENT_DDL)
            row = db.execute(
                "SELECT source_id,generation_id,observed_at_ns,evidence,resources_json "
                "FROM fit_ap_resource_current WHERE ac_id=? AND address_id=?", (ac_id, address_id),
            ).fetchone()
        if row is None or not _has_current_source(static, ac_id, row[0], row[1]):
            return {"status": "absent", "ac_id": ac_id, "address_id": address_id, "items": []}
    if not site.active():
        raise ValueError("FIT-AP resource Current lease ended")
    if type(row[4]) is not str or not 2 <= len(row[4].encode("utf-8")) <= _MAX_RESOURCES_BYTES:
        raise ValueError("FIT-AP resource Current JSON exceeds its bounded size")
    try:
        items = json.loads(row[4])
    except json.JSONDecodeError:
        raise ValueError("FIT-AP resource Current JSON is invalid") from None
    if type(items) is not list or any(type(item) is not dict for item in items):
        raise ValueError("FIT-AP resource Current JSON envelope is invalid")
    return {
        "status": "observed", "ac_id": ac_id, "address_id": address_id,
        "source_id": require_id(row[0]), "generation_id": require_id(row[1]),
        "observed_at_ns": require_id(row[2]), "evidence": _evidence(row[3]), "items": items,
    }


def _same_resource_projection_except_processing_time(stored_json: str, expected_json: str) -> bool:
    """Old V2 Facts retain parser processing-time metadata, not Raw evidence.

    Do not alter it or reinterpret it as a device timestamp. Only that known
    wall-clock field can differ on an independently verified Raw reparse;
    every other business field, row order, identity and digest stays exact.
    """
    try:
        if len(stored_json.encode("utf-8"))>_MAX_RESOURCES_BYTES:return False
        stored=json.loads(stored_json);expected=json.loads(expected_json)
        if _resources_json(stored)!=stored_json or len(stored)!=len(expected):return False
        for old,new in zip(stored,expected,strict=True):
            if _resources_json([old])==_resources_json([new]):continue
            if "updated_at" not in old or "updated_at" not in new:return False
            for value in (old["updated_at"],new["updated_at"]):
                if (type(value) is not str or not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+00:00",value)
                        or datetime.fromisoformat(value).isoformat(timespec="seconds")!=value):
                    return False
            if _resources_json([{key:value for key,value in old.items() if key!="updated_at"}])!=_resources_json([
                {key:value for key,value in new.items() if key!="updated_at"}]):
                return False
        return True
    except (TypeError,ValueError,AttributeError):return False


def verify_fit_ap_resource_fact(
    site, *, task_id: int, session_id: int, ac_id: int, address_id: int,
    source_id: int, generation_id: int, observed_at_ns: int, evidence: str, resources: list[dict],
    allow_prior_processing_time: bool = False,
) -> int:
    """Verify the immutable exact History fact, never rely on newer Current."""
    if not site.active():
        raise PermissionError("FIT-AP resource Fact read lease ended")
    expected = (
        require_id(task_id),require_id(session_id),require_id(site.site_id),require_id(ac_id),require_id(address_id),
        require_id(source_id),require_id(generation_id),require_id(observed_at_ns),_evidence(evidence),_resources_json(resources),
    )
    with _ac_transaction_guard(site), closing(site._open("history")) as db:
        _qualify(db,site.site_id,"history","fit_ap_resource_facts",_FIT_AP_RESOURCE_FACTS_DDL)
        row=db.execute(
            """SELECT task_id,session_id,site_id,ac_id,address_id,source_id,generation_id,
                      observed_at_ns,evidence,resources_json FROM fit_ap_resource_facts WHERE task_id=?""",
            (task_id,),
        ).fetchone()
    compatible=(row!=expected and allow_prior_processing_time and row is not None and row[:-1]==expected[:-1]
                and _same_resource_projection_except_processing_time(row[-1],expected[-1]))
    if not site.active() or row!=expected and not compatible:
        raise ValueError("FIT-AP resource committed Fact differs from exact Raw projection")
    return len(resources)
