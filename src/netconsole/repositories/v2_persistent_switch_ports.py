"""Pre-provisioned Dynamic/History contract for integer switch-port snapshots."""

from __future__ import annotations

from contextlib import closing
from hashlib import sha256
import json
import re
import sqlite3

from netconsole.core.v2_integer_identity import require_id
from netconsole.repositories.v2_integer_foundation import _SCHEMA_VERSION
from netconsole.repositories.v2_persistent_catalog import _no_live_journals

_HEX64 = re.compile(r"[0-9a-f]{64}")
_SWITCH_PORT_CURRENT_DDL = """CREATE TABLE switch_port_current (
    observation_id INTEGER PRIMARY KEY AUTOINCREMENT CHECK(observation_id > 0),
    device_id INTEGER NOT NULL CHECK(device_id > 0),
    address_id INTEGER NOT NULL CHECK(address_id > 0),
    source_id INTEGER NOT NULL CHECK(source_id > 0),
    generation_id INTEGER NOT NULL CHECK(generation_id > 0),
    observed_at_ns INTEGER NOT NULL CHECK(observed_at_ns > 0),
    evidence TEXT NOT NULL CHECK(length(evidence) = 64),
    ports_json TEXT NOT NULL CHECK(length(ports_json) BETWEEN 2 AND 1048576),
    UNIQUE(device_id, address_id)
) STRICT;"""
_SWITCH_PORT_FACTS_DDL = """CREATE TABLE switch_port_facts (
    fact_id INTEGER PRIMARY KEY AUTOINCREMENT CHECK(fact_id > 0),
    task_id INTEGER NOT NULL CHECK(task_id > 0),
    session_id INTEGER NOT NULL CHECK(session_id > 0),
    site_id INTEGER NOT NULL CHECK(site_id > 0),
    device_id INTEGER NOT NULL CHECK(device_id > 0),
    address_id INTEGER NOT NULL CHECK(address_id > 0),
    source_id INTEGER NOT NULL CHECK(source_id > 0),
    generation_id INTEGER NOT NULL CHECK(generation_id > 0),
    observed_at_ns INTEGER NOT NULL CHECK(observed_at_ns > 0),
    evidence TEXT NOT NULL CHECK(length(evidence) = 64),
    ports_json TEXT NOT NULL CHECK(length(ports_json) BETWEEN 2 AND 1048576),
    UNIQUE(task_id), UNIQUE(session_id)
) STRICT;"""
_CURRENT_COLUMNS = frozenset({
    "device_id", "address_id", "source_id", "generation_id", "observed_at_ns", "evidence", "ports_json",
})
_FACT_COLUMNS = frozenset({
    "task_id", "session_id", "site_id", "device_id", "address_id", "source_id", "generation_id",
    "observed_at_ns", "evidence", "ports_json",
})


def _positive(value: int, label: str) -> int:
    try:
        return require_id(value)
    except ValueError:
        raise ValueError(f"{label} must be a positive integer") from None


def _qualify(db: sqlite3.Connection, site_id: int, table: str, columns: frozenset[str], domain: str) -> None:
    if db.execute("SELECT site_id,domain,version FROM site_meta LIMIT 2").fetchall() != [
        (site_id, domain, _SCHEMA_VERSION),
    ]:
        raise ValueError(f"switch port {domain} identity mismatch")
    actual = {str(row[1]) for row in db.execute(f"PRAGMA table_info({table})")}
    if not columns <= actual:
        raise ValueError(f"switch port {table} requires pre-provisioned V2 schema")


def _canonical_ports(ports: object) -> tuple[dict[str, object | None], ...]:
    from netconsole.application.rail_transit.v2_persistent_switch_ports import _canonical_ports as normalize
    return normalize(ports)


def _ports_json(ports: object) -> str:
    return json.dumps(_canonical_ports(ports), ensure_ascii=True, sort_keys=True, separators=(",", ":"))


def _target_is_current(site, device_id: int, address_id: int, source_id: int, generation_id: int) -> None:
    with closing(site._open("static")) as static:
        row = static.execute(
            """SELECT 1 FROM devices AS d JOIN management_addresses AS a USING(device_id)
               WHERE d.device_id=? AND d.kind='switch' AND d.retired=0 AND a.address_id=?""",
            (device_id, address_id),
        ).fetchone()
        if row is None:
            raise LookupError("switch port target is not enrolled")
        binding = static.execute(
            """SELECT 1 FROM source_device_bindings AS b JOIN sources USING(source_id)
               WHERE b.device_id=? AND b.source_id=? AND b.generation_id=?
                 AND b.generation_id=(SELECT max(generation_id) FROM source_generations WHERE source_id=b.source_id)
               LIMIT 1""", (device_id, source_id, generation_id),
        ).fetchone()
        if binding is None:
            raise PermissionError("switch port source generation is not current")


def _open_rw(site, domain: str) -> sqlite3.Connection:
    path = site.directory / f"{domain}.sqlite3"
    _no_live_journals(path)
    db = sqlite3.connect(path.as_uri() + "?mode=rw", uri=True, isolation_level=None, timeout=0)
    db.execute("PRAGMA trusted_schema=OFF")
    db.execute("PRAGMA synchronous=FULL")
    if db.execute("PRAGMA journal_mode").fetchone() != ("delete",):
        db.close()
        raise ValueError(f"switch port {domain} requires rollback-format SQLite")
    return db


def _read_ports(raw: str) -> tuple[dict[str, object | None], ...]:
    try:
        value = json.loads(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError("stored switch port facts are not valid JSON") from exc
    return _canonical_ports(value)


def publish_switch_port_snapshot(
    site, *, task_id: int, session_id: int, device_id: int, address_id: int,
    source_id: int, generation_id: int, observed_at_ns: int, evidence: str,
    ports: object,
) -> int:
    """Publish a complete port snapshot; absence from the new snapshot means deletion."""
    if not site.active():
        raise ValueError("switch port publication lease ended")
    task_id, session_id = _positive(task_id, "task_id"), _positive(session_id, "session_id")
    device_id, address_id = _positive(device_id, "device_id"), _positive(address_id, "address_id")
    source_id, generation_id = _positive(source_id, "source_id"), _positive(generation_id, "generation_id")
    stamp = _positive(observed_at_ns, "observed_at_ns")
    if type(evidence) is not str or _HEX64.fullmatch(evidence) is None:
        raise ValueError("switch port facts require a Raw SHA-256 digest")
    ports_json = _ports_json(ports)
    _target_is_current(site, device_id, address_id, source_id, generation_id)

    current_row = (device_id, address_id, source_id, generation_id, stamp, evidence, ports_json)
    fact_row = (task_id, session_id, site.site_id, device_id, address_id, source_id, generation_id, stamp, evidence, ports_json)

    with closing(_open_rw(site, "history")) as history:
        history.execute("BEGIN IMMEDIATE")
        try:
            _qualify(history, site.site_id, "switch_port_facts", _FACT_COLUMNS, "history")
            prior_fact = history.execute(
                "SELECT task_id,session_id,site_id,device_id,address_id,source_id,generation_id,observed_at_ns,evidence,ports_json "
                "FROM switch_port_facts WHERE task_id=?", (task_id,),
            ).fetchone()
            if prior_fact is not None and prior_fact != fact_row:
                raise ValueError("switch port task already has a different immutable fact")
            with closing(_open_rw(site, "dynamic")) as dynamic:
                dynamic.execute("BEGIN IMMEDIATE")
                try:
                    _qualify(dynamic, site.site_id, "switch_port_current", _CURRENT_COLUMNS, "dynamic")
                    prior = dynamic.execute(
                        "SELECT device_id,address_id,source_id,generation_id,observed_at_ns,evidence,ports_json "
                        "FROM switch_port_current WHERE device_id=? AND address_id=?", (device_id, address_id),
                    ).fetchone()
                    if prior is not None and prior != current_row:
                        if stamp <= prior[4] or (source_id == prior[2] and generation_id < prior[3]):
                            raise ValueError("switch port current snapshot is stale or conflicts at the same timestamp")
                    if prior is None:
                        dynamic.execute(
                            """INSERT INTO switch_port_current(
                               device_id,address_id,source_id,generation_id,observed_at_ns,evidence,ports_json
                            ) VALUES (?,?,?,?,?,?,?)""", current_row,
                        )
                    elif prior != current_row:
                        dynamic.execute(
                            """UPDATE switch_port_current SET source_id=?,generation_id=?,observed_at_ns=?,evidence=?,ports_json=?
                               WHERE device_id=? AND address_id=?""",
                            (source_id, generation_id, stamp, evidence, ports_json, device_id, address_id),
                        )
                    dynamic.execute("COMMIT")
                except BaseException:
                    if dynamic.in_transaction:
                        dynamic.execute("ROLLBACK")
                    raise
            if prior_fact is None:
                history.execute(
                    """INSERT INTO switch_port_facts(
                       task_id,session_id,site_id,device_id,address_id,source_id,generation_id,observed_at_ns,evidence,ports_json
                    ) VALUES (?,?,?,?,?,?,?,?,?,?)""", fact_row,
                )
            history.execute("COMMIT")
        except BaseException:
            if history.in_transaction:
                history.execute("ROLLBACK")
            raise
    return len(_canonical_ports(ports))


def read_switch_port_current(site, *, device_id: int, address_id: int) -> dict[str, object]:
    if not site.active():
        raise ValueError("switch port read lease ended")
    device_id, address_id = _positive(device_id, "device_id"), _positive(address_id, "address_id")
    with closing(site._open("static")) as static:
        if static.execute(
            """SELECT 1 FROM devices AS d JOIN management_addresses AS a USING(device_id)
               WHERE d.device_id=? AND d.kind='switch' AND d.retired=0 AND a.address_id=?""",
            (device_id, address_id),
        ).fetchone() is None:
            raise LookupError("switch port target is not enrolled")
    with closing(site._open("dynamic")) as dynamic:
        _qualify(dynamic, site.site_id, "switch_port_current", _CURRENT_COLUMNS, "dynamic")
        row = dynamic.execute(
            "SELECT observed_at_ns,evidence,ports_json FROM switch_port_current WHERE device_id=? AND address_id=?",
            (device_id, address_id),
        ).fetchone()
    if row is None:
        return {"status": "absent", "observed_at_ns": None, "evidence": None, "items": []}
    if _HEX64.fullmatch(str(row[1])) is None:
        raise ValueError("stored switch port evidence digest is invalid")
    return {
        "status": "observed", "observed_at_ns": str(_positive(row[0], "observed_at_ns")),
        "evidence": row[1], "items": list(_read_ports(row[2])),
    }


def read_switch_port_facts(site, *, task_id: int) -> dict[str, object]:
    if not site.active():
        raise ValueError("switch port History lease ended")
    task_id = _positive(task_id, "task_id")
    with closing(site._open("history")) as history:
        _qualify(history, site.site_id, "switch_port_facts", _FACT_COLUMNS, "history")
        row = history.execute(
            "SELECT task_id,session_id,site_id,device_id,address_id,source_id,generation_id,observed_at_ns,evidence,ports_json "
            "FROM switch_port_facts WHERE task_id=?", (task_id,),
        ).fetchone()
    if row is None:
        raise LookupError("switch port History fact was not indexed")
    if _HEX64.fullmatch(str(row[8])) is None:
        raise ValueError("stored switch port fact evidence digest is invalid")
    return {
        "task_id": row[0], "session_id": row[1], "site_id": row[2], "device_id": row[3],
        "address_id": row[4], "source_id": row[5], "generation_id": row[6],
        "observed_at_ns": str(_positive(row[7], "observed_at_ns")), "evidence": row[8],
        "items": list(_read_ports(row[9])),
    }


__all__ = [
    "_SWITCH_PORT_CURRENT_DDL", "_SWITCH_PORT_FACTS_DDL", "publish_switch_port_snapshot",
    "read_switch_port_current", "read_switch_port_facts",
]
