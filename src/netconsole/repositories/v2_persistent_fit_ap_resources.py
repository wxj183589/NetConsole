"""V2 Current and History projection for one AC FIT-AP resource snapshot."""

from __future__ import annotations

from contextlib import closing
import json
import re
import sqlite3

from netconsole.core.v2_integer_identity import require_id
from netconsole.repositories.v2_integer_foundation import (
    _FIT_AP_RESOURCE_CURRENT_DDL, _FIT_AP_RESOURCE_FACTS_DDL, _SCHEMA_VERSION,
)
from netconsole.repositories.v2_persistent_catalog import _no_live_journals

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


def _qualify(db: sqlite3.Connection, site_id: int, domain: str, table: str, ddl: str) -> None:
    if db.execute("SELECT site_id,domain,version FROM site_meta LIMIT 2").fetchall() != [
        (site_id, domain, _SCHEMA_VERSION),
    ] or db.execute(
        "SELECT sql FROM sqlite_schema WHERE type='table' AND name=?", (table,),
    ).fetchone() != (ddl,) or db.execute(
        "SELECT 1 FROM sqlite_schema WHERE type='trigger' AND tbl_name=?", (table,),
    ).fetchone():
        raise ValueError(f"FIT-AP resource {domain} schema is not independently provisioned")


def _target(site, ac_id: int, address_id: int) -> None:
    with closing(site._open("static")) as static:
        if static.execute(
            """SELECT 1 FROM devices d JOIN management_addresses a USING(device_id)
               WHERE d.device_id=? AND d.kind='ac' AND d.retired=0 AND a.address_id=?""",
            (require_id(ac_id), require_id(address_id)),
        ).fetchone() is None:
            raise LookupError("AC resource target is not enrolled")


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
    _target(site, ac_id, address_id)
    history_path = site.directory / "history.sqlite3"
    _no_live_journals(history_path)
    history_row = (task_id, session_id, site_id, ac_id, address_id, source_id, generation_id,
                   observed_at_ns, evidence, payload)
    with closing(sqlite3.connect(history_path.as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("PRAGMA query_only=ON")
        _qualify(db, site_id, "history", "fit_ap_resource_facts", _FIT_AP_RESOURCE_FACTS_DDL)
        prior = db.execute(
            "SELECT task_id,session_id,site_id,ac_id,address_id,source_id,generation_id,observed_at_ns,evidence,resources_json "
            "FROM fit_ap_resource_facts WHERE task_id=?", (task_id,),
        ).fetchone()
    if prior is not None and prior != history_row:
        if prior[7] >= observed_at_ns:
            raise ValueError("FIT-AP resource Current is stale or conflicts at the same timestamp")
        raise ValueError("FIT-AP resource History evidence differs from the existing task")

    dynamic_path = site.directory / "dynamic.sqlite3"
    _no_live_journals(dynamic_path)
    with closing(sqlite3.connect(dynamic_path.as_uri() + "?mode=rw", uri=True, isolation_level=None, timeout=0)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA synchronous=FULL")
        if db.execute("PRAGMA journal_mode").fetchone() != ("delete",):
            raise ValueError("FIT-AP resource Dynamic requires DELETE rollback journal mode")
        db.execute("BEGIN IMMEDIATE")
        try:
            _qualify(db, site_id, "dynamic", "fit_ap_resource_current", _FIT_AP_RESOURCE_CURRENT_DDL)
            prior = db.execute(
                "SELECT ac_id,address_id,source_id,generation_id,observed_at_ns,evidence,resources_json "
                "FROM fit_ap_resource_current WHERE ac_id=? AND address_id=?", (ac_id, address_id),
            ).fetchone()
            row = (ac_id, address_id, source_id, generation_id, observed_at_ns, evidence, payload)
            if prior is not None and prior != row:
                if prior[4] >= observed_at_ns or (prior[2] == source_id and prior[3] > generation_id):
                    raise ValueError("FIT-AP resource Current is stale or conflicts at the same timestamp")
            db.execute(
                """INSERT INTO fit_ap_resource_current
                   (observation_id,ac_id,address_id,source_id,generation_id,observed_at_ns,evidence,resources_json)
                   VALUES (NULL,?,?,?,?,?,?,?)
                   ON CONFLICT(ac_id,address_id) DO UPDATE SET source_id=excluded.source_id,
                     generation_id=excluded.generation_id,observed_at_ns=excluded.observed_at_ns,
                     evidence=excluded.evidence,resources_json=excluded.resources_json""",
                row,
            )
            db.execute("COMMIT")
        except BaseException:
            if db.in_transaction:
                db.execute("ROLLBACK")
            raise

    with closing(sqlite3.connect(history_path.as_uri() + "?mode=rw", uri=True, isolation_level=None, timeout=0)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA synchronous=FULL")
        if db.execute("PRAGMA journal_mode").fetchone() != ("delete",):
            raise ValueError("FIT-AP resource History requires DELETE rollback journal mode")
        db.execute("BEGIN IMMEDIATE")
        try:
            _qualify(db, site_id, "history", "fit_ap_resource_facts", _FIT_AP_RESOURCE_FACTS_DDL)
            if prior is None:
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
    return len(resources)


def read_fit_ap_resource_current(site, *, ac_id: int, address_id: int) -> dict:
    """Read the exact current snapshot after validating its JSON envelope."""
    ac_id, address_id = require_id(ac_id), require_id(address_id)
    _target(site, ac_id, address_id)
    path = site.directory / "dynamic.sqlite3"
    _no_live_journals(path)
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("PRAGMA query_only=ON")
        _qualify(db, site.site_id, "dynamic", "fit_ap_resource_current", _FIT_AP_RESOURCE_CURRENT_DDL)
        row = db.execute(
            "SELECT source_id,generation_id,observed_at_ns,evidence,resources_json "
            "FROM fit_ap_resource_current WHERE ac_id=? AND address_id=?", (ac_id, address_id),
        ).fetchone()
    if row is None:
        return {"status": "absent", "ac_id": ac_id, "address_id": address_id, "items": []}
    try:
        items = json.loads(row[4])
    except json.JSONDecodeError:
        raise ValueError("FIT-AP resource Current JSON is invalid") from None
    if type(items) is not list or any(type(item) is not dict for item in items):
        raise ValueError("FIT-AP resource Current JSON envelope is invalid")
    return {
        "status": "observed", "ac_id": ac_id, "address_id": address_id,
        "source_id": row[0], "generation_id": row[1], "observed_at_ns": row[2],
        "evidence": row[3], "items": items,
    }
