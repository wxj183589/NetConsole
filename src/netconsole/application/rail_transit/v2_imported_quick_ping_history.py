"""Imported V1 Quick Ping aggregates kept separate from native V2 probes."""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import json
import sqlite3
from typing import Iterable


ORIGIN = "IMPORTED_V1"
_FACTS = "v1_imported_quick_ping_facts"
_TOTALS = "v1_imported_quick_ping_run_totals"
_EVENTS = "v1_imported_quick_ping_events"
_IMPORTS = "v1_imported_quick_ping_imports"


@dataclass(frozen=True, slots=True)
class ImportedQuickPingFact:
    source_site_id: str
    source_run_id: str
    source_device_id: int
    v2_site_id: int
    v2_device_id: int
    v2_address_id: int
    v2_role: str
    address_snapshot: str
    run_started_at: str
    run_ended_at: str | None
    run_state: str
    raw_samples: int
    sent: int
    received: int
    lost: int
    rtt_sum_ms: float
    min_rtt_ms: float | None
    avg_rtt_ms: float | None
    max_rtt_ms: float | None
    last_sample_at: str | None


@dataclass(frozen=True, slots=True)
class ImportedQuickPingEvent:
    source_site_id: str
    source_run_id: str
    source_event_id: int
    event_type: str
    state: str
    occurred_at: str


@dataclass(frozen=True, slots=True)
class ImportedQuickPingRunTotal:
    source_site_id: str
    source_run_id: str
    run_started_at: str
    run_ended_at: str | None
    run_state: str
    raw_samples: int
    sent: int
    received: int
    lost: int
    rtt_sum_ms: float
    min_rtt_ms: float | None
    max_rtt_ms: float | None
    last_sample_at: str | None


def _canonical_sha256(value: object) -> str:
    body = json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return sha256(body.encode("ascii")).hexdigest()


def mapping_snapshot_sha256(facts: Iterable[ImportedQuickPingFact]) -> str:
    rows = sorted({
        (fact.v2_site_id, fact.v2_device_id, fact.v2_address_id, fact.v2_role, fact.address_snapshot)
        for fact in facts
    })
    return _canonical_sha256(rows)


def imported_content_sha256(
    facts: Iterable[ImportedQuickPingFact], events: Iterable[ImportedQuickPingEvent],
    run_totals: Iterable[ImportedQuickPingRunTotal],
) -> str:
    fact_rows = [tuple(getattr(fact, name) for name in fact.__dataclass_fields__) for fact in facts]
    event_rows = [tuple(getattr(event, name) for name in event.__dataclass_fields__) for event in events]
    total_rows = [tuple(getattr(total, name) for name in total.__dataclass_fields__) for total in run_totals]
    return _canonical_sha256({"facts": sorted(fact_rows), "run_totals": sorted(total_rows), "events": sorted(event_rows)})


def create_import_tables(db: sqlite3.Connection) -> None:
    """Create additive V1-origin tables in an explicitly selected History DB."""
    statements = (
        f"""
        CREATE TABLE IF NOT EXISTS {_IMPORTS} (
            import_id TEXT PRIMARY KEY,
            origin TEXT NOT NULL CHECK(origin = '{ORIGIN}'),
            source_site_id TEXT NOT NULL,
            source_index_sha256 TEXT NOT NULL,
            source_devices_sha256 TEXT NOT NULL,
            v2_site_id INTEGER NOT NULL,
            mapping_snapshot_sha256 TEXT NOT NULL,
            content_sha256 TEXT NOT NULL,
            fact_count INTEGER NOT NULL CHECK(fact_count >= 0),
            run_total_count INTEGER NOT NULL CHECK(run_total_count >= 0),
            event_count INTEGER NOT NULL CHECK(event_count >= 0),
            imported_at TEXT NOT NULL,
            UNIQUE(source_site_id, source_index_sha256)
        ) STRICT;
        """,
        f"""CREATE TABLE IF NOT EXISTS {_FACTS} (
            fact_id TEXT PRIMARY KEY,
            import_id TEXT NOT NULL REFERENCES {_IMPORTS}(import_id),
            origin TEXT NOT NULL CHECK(origin = '{ORIGIN}'),
            source_site_id TEXT NOT NULL,
            source_run_id TEXT NOT NULL,
            source_device_id INTEGER NOT NULL,
            v2_site_id INTEGER NOT NULL,
            v2_device_id INTEGER NOT NULL,
            v2_address_id INTEGER NOT NULL,
            v2_role TEXT NOT NULL CHECK(v2_role IN ('PRIMARY', 'BACKUP')),
            address_snapshot TEXT NOT NULL,
            run_started_at TEXT NOT NULL,
            run_ended_at TEXT,
            run_state TEXT NOT NULL,
            raw_samples INTEGER NOT NULL,
            sent INTEGER NOT NULL,
            received INTEGER NOT NULL,
            lost INTEGER NOT NULL,
            rtt_sum_ms REAL NOT NULL,
            min_rtt_ms REAL,
            avg_rtt_ms REAL,
            max_rtt_ms REAL,
            last_sample_at TEXT,
            UNIQUE(source_site_id, source_run_id, source_device_id, v2_site_id, v2_address_id)
        ) STRICT;
        """,
        f"""CREATE TABLE IF NOT EXISTS {_EVENTS} (
            event_id TEXT PRIMARY KEY,
            import_id TEXT NOT NULL REFERENCES {_IMPORTS}(import_id),
            origin TEXT NOT NULL CHECK(origin = '{ORIGIN}'),
            source_site_id TEXT NOT NULL,
            source_run_id TEXT NOT NULL,
            source_event_id INTEGER NOT NULL,
            event_type TEXT NOT NULL,
            state TEXT NOT NULL,
            occurred_at TEXT NOT NULL,
            UNIQUE(source_site_id, source_run_id, source_event_id)
        ) STRICT;
        """,
        f"""CREATE TABLE IF NOT EXISTS {_TOTALS} (
            total_id TEXT PRIMARY KEY,
            import_id TEXT NOT NULL REFERENCES {_IMPORTS}(import_id),
            origin TEXT NOT NULL CHECK(origin = '{ORIGIN}'),
            source_site_id TEXT NOT NULL,
            source_run_id TEXT NOT NULL,
            run_started_at TEXT NOT NULL,
            run_ended_at TEXT,
            run_state TEXT NOT NULL,
            raw_samples INTEGER NOT NULL,
            sent INTEGER NOT NULL,
            received INTEGER NOT NULL,
            lost INTEGER NOT NULL,
            rtt_sum_ms REAL NOT NULL,
            min_rtt_ms REAL,
            max_rtt_ms REAL,
            last_sample_at TEXT,
            UNIQUE(source_site_id, source_run_id)
        ) STRICT;
        """,
        f"""CREATE INDEX IF NOT EXISTS v1_imported_quick_ping_time
            ON {_FACTS}(v2_site_id, last_sample_at);
        """,
        f"""CREATE INDEX IF NOT EXISTS v1_imported_quick_ping_event_time
            ON {_EVENTS}(source_site_id, occurred_at);
        """,
        f"""CREATE INDEX IF NOT EXISTS v1_imported_quick_ping_total_time
            ON {_TOTALS}(source_site_id, last_sample_at);
        """,
    )
    for statement in statements:
        db.execute(statement)


def write_imported_quick_ping_history(
    db: sqlite3.Connection,
    *,
    import_id: str,
    source_index_sha256: str,
    source_devices_sha256: str,
    facts: tuple[ImportedQuickPingFact, ...],
    run_totals: tuple[ImportedQuickPingRunTotal, ...],
    events: tuple[ImportedQuickPingEvent, ...],
    imported_at: str,
) -> bool:
    """Insert one immutable import or verify an identical retry in the caller's transaction."""
    if not facts or len({fact.source_site_id for fact in facts}) != 1:
        raise ValueError("one non-empty V1 site import is required")
    if len({event.source_site_id for event in events}) > 1:
        raise ValueError("one V1 site import is required")
    source_site_id = facts[0].source_site_id
    if any(total.source_site_id != source_site_id for total in run_totals):
        raise ValueError("one V1 site import is required")
    mapping_sha = mapping_snapshot_sha256(facts)
    content_sha = imported_content_sha256(facts, events, run_totals)
    existing = db.execute(
        f"SELECT source_index_sha256,source_devices_sha256,v2_site_id,mapping_snapshot_sha256,content_sha256 "
        f"FROM {_IMPORTS} WHERE source_site_id=?",
        (source_site_id,),
    ).fetchone()
    v2_site_ids = {fact.v2_site_id for fact in facts}
    if len(v2_site_ids) != 1:
        raise ValueError("one V2 site is required per V1 import")
    expected = (source_index_sha256, source_devices_sha256, v2_site_ids.pop(), mapping_sha, content_sha)
    if existing is not None:
        if existing != expected:
            raise ValueError("existing V1 import provenance or mapping snapshot conflicts")
        return False
    create_import_tables(db)
    db.execute(
        f"INSERT INTO {_IMPORTS} VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        (import_id, ORIGIN, source_site_id, source_index_sha256, source_devices_sha256, expected[2],
         mapping_sha, content_sha, len(facts), len(run_totals), len(events), imported_at),
    )
    for fact in facts:
        fact_id = _canonical_sha256((fact.source_site_id, fact.source_run_id, fact.source_device_id,
                                     fact.v2_site_id, fact.v2_address_id))
        db.execute(
            f"INSERT INTO {_FACTS} VALUES ({','.join('?' for _ in range(23))})",
            (fact_id, import_id, ORIGIN, *(getattr(fact, name) for name in fact.__dataclass_fields__)),
        )
    for event in events:
        event_id = _canonical_sha256((event.source_site_id, event.source_run_id, event.source_event_id))
        db.execute(
            f"INSERT INTO {_EVENTS} VALUES (?,?,?,?,?,?,?,?,?)",
            (event_id, import_id, ORIGIN, *(getattr(event, name) for name in event.__dataclass_fields__)),
        )
    for total in run_totals:
        total_id = _canonical_sha256((total.source_site_id, total.source_run_id))
        db.execute(
            f"INSERT INTO {_TOTALS} VALUES ({','.join('?' for _ in range(16))})",
            (total_id, import_id, ORIGIN, *(getattr(total, name) for name in total.__dataclass_fields__)),
        )
    return True


def read_imported_quick_ping_history(
    db: sqlite3.Connection,
    *,
    site_id: int,
    start_time: str,
    end_time: str,
    current_addresses: dict[int, tuple[int, str, str]],
) -> dict:
    """Read imported summaries/events without creating schema or changing native facts."""
    expected_tables = (_IMPORTS, _FACTS, _TOTALS, _EVENTS)
    tables = {row[0] for row in db.execute(
        "SELECT name FROM sqlite_schema WHERE type='table' AND name IN (?, ?, ?, ?)",
        expected_tables,
    )}
    if not tables:
        return {
            "origin": ORIGIN, "facts": [], "run_totals": [], "events": [],
            "conflict_count": 0, "complete": True, "truncated_sources": [],
        }
    if tables != set(expected_tables):
        raise ValueError("incomplete imported Quick Ping History schema")
    facts = db.execute(
        f"SELECT fact_id,source_run_id,source_device_id,v2_device_id,v2_address_id,v2_role,"
        f"address_snapshot,run_started_at,run_ended_at,run_state,raw_samples,sent,received,lost,"
        f"rtt_sum_ms,min_rtt_ms,avg_rtt_ms,max_rtt_ms,last_sample_at,source_index_sha256 "
        f"FROM {_FACTS} f JOIN {_IMPORTS} i USING(import_id) "
        f"WHERE f.v2_site_id=? AND julianday(COALESCE(last_sample_at,run_started_at)) "
        f"BETWEEN julianday(?) AND julianday(?) "
        f"ORDER BY COALESCE(last_sample_at,run_started_at),fact_id LIMIT 1001",
        (site_id, start_time, end_time),
    ).fetchall()
    events = db.execute(
        f"SELECT e.event_id,e.source_run_id,e.event_type,e.state,e.occurred_at "
        f"FROM {_EVENTS} e JOIN {_IMPORTS} i USING(import_id) "
        f"WHERE i.v2_site_id=? AND julianday(e.occurred_at) BETWEEN julianday(?) AND julianday(?) "
        f"ORDER BY e.occurred_at,e.event_id LIMIT 2001",
        (site_id, start_time, end_time),
    ).fetchall()
    totals = db.execute(
        f"SELECT t.source_run_id,t.run_started_at,t.run_ended_at,t.run_state,t.raw_samples,t.sent,t.received,"
        f"t.lost,t.rtt_sum_ms,t.min_rtt_ms,t.max_rtt_ms,t.last_sample_at,i.source_index_sha256 "
        f"FROM {_TOTALS} t JOIN {_IMPORTS} i USING(import_id) "
        f"WHERE i.v2_site_id=? AND julianday(COALESCE(t.last_sample_at,t.run_started_at)) "
        f"BETWEEN julianday(?) AND julianday(?) "
        f"ORDER BY COALESCE(t.last_sample_at,t.run_started_at),t.total_id LIMIT 1001",
        (site_id, start_time, end_time),
    ).fetchall()
    truncated_sources = []
    if len(facts) > 1000:
        truncated_sources.append("facts")
        facts = facts[:1000]
    if len(events) > 2000:
        truncated_sources.append("events")
        events = events[:2000]
    if len(totals) > 1000:
        truncated_sources.append("run_totals")
        totals = totals[:1000]

    fact_items = []
    conflicts = 0
    for row in facts:
        fact_id, run_id, source_device_id, device_id, address_id, role, address, started, ended, state, raw, sent, received, lost, rtt_sum, minimum, average, maximum, last_sample, source_hash = row
        current = current_addresses.get(address_id)
        matches = current == (device_id, role, address)
        conflicts += not matches
        fact_items.append({
            "fact_id": fact_id, "source_run_id": run_id, "source_device_id": source_device_id,
            "device_id": device_id, "address_id": address_id, "role": role,
            "run_started_at": started, "run_ended_at": ended, "run_state": state,
            "raw_samples": raw, "sent": sent, "received": received, "lost": lost,
            "rtt_sum_ms": rtt_sum, "min_rtt_ms": minimum, "avg_rtt_ms": average,
            "max_rtt_ms": maximum, "last_sample_at": last_sample, "source_index_sha256": source_hash,
            "mapping_status": "MATCH" if matches else "CONFLICT",
        })
    event_items = [
        {"event_id": row[0], "source_run_id": row[1], "event_type": row[2], "state": row[3],
         "occurred_at": row[4]}
        for row in events
    ]
    total_items = [{
        "source_run_id": row[0], "run_started_at": row[1], "run_ended_at": row[2], "run_state": row[3],
        "raw_samples": row[4], "sent": row[5], "received": row[6], "lost": row[7],
        "rtt_sum_ms": row[8], "min_rtt_ms": row[9], "max_rtt_ms": row[10], "last_sample_at": row[11],
        "avg_rtt_ms": row[8] / row[6] if row[6] else None, "source_index_sha256": row[12],
    } for row in totals]
    return {
        "origin": ORIGIN, "facts": fact_items, "run_totals": total_items,
        "events": event_items,
        "conflict_count": conflicts,
        "complete": not truncated_sources, "truncated_sources": truncated_sources,
    }
