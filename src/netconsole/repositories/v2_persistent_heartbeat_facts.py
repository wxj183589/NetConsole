"""One exact immutable Heartbeat fact under the caller's separately pinned store."""

from contextlib import closing
from ipaddress import ip_address
import re
import sqlite3

from netconsole.core.v2_history_index_scope import history_utc_millis
from netconsole.core.v2_integer_identity import require_id
from netconsole.repositories.v2_integer_foundation import (
    _HEARTBEAT_CURRENT_DDL,
    _SCHEMA_VERSION,
    _verify_formal_heartbeat_schema,
    _verify_exact_table,
)
from netconsole.repositories.v2_persistent_catalog import _no_live_journals
from netconsole.repositories.v2_persistent_management_address import active_management_address_filter


def require_current_heartbeat_target(site, slot):
    """Check the selected address, role, device and current source generation together."""
    with closing(site._open("static")) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("BEGIN")
        active = active_management_address_filter(db)
        rows = db.execute(
            """SELECT 1 FROM devices d JOIN management_addresses a USING(device_id)
               WHERE d.device_id=? AND d.retired=0 AND a.address_id=? AND a.role=? AND a.address=?
                 AND EXISTS (SELECT 1 FROM source_device_bindings b
                    WHERE b.source_id=? AND b.generation_id=? AND b.device_id=d.device_id
                      AND b.generation_id=(SELECT MAX(g.generation_id) FROM source_generations g WHERE g.source_id=b.source_id))"""
            + active + " LIMIT 2",
            (slot.device_id, slot.address_id, slot.role, slot.target, slot.source_id, slot.generation_id),
        ).fetchall()
    if rows != [(1,)]:
        raise PermissionError("Heartbeat requires its current independently approved integer target")


def _read_rows(db, key, expected, *, required):
    rows = db.execute(
        "SELECT * FROM heartbeat_facts WHERE run_id=? AND sequence=? LIMIT 2", key,
    ).fetchall()
    if rows or required:
        if rows != ([] if expected is None else [expected]):
            raise ValueError("Heartbeat History differs from exact approved immutable Raw projection")
    return rows


def _read_exact(db, key, expected, *, required):
    _verify_formal_heartbeat_schema(db)
    return _read_rows(db, key, expected, required=required)


def read_native_heartbeat_facts(site, selection):
    """One read-only snapshot of an exact, bounded, same-run closed selection.

    Each input is (run/sequence key, independently verified Raw-derived row
    or None for RAW_ONLY). No unselected rows or broad run query. Missing or
    unexpected Facts reject the whole selection before it can be published.
    """
    if type(selection) is not tuple or not 1 <= len(selection) <= 32:
        raise ValueError("Heartbeat History requires a bounded exact selection")
    run_id = None
    previous = 0
    for item in selection:
        if type(item) is not tuple or len(item) != 2:
            raise ValueError("invalid Heartbeat History selection entry")
        key, expected = item
        if type(key) is not tuple or len(key) != 2:
            raise ValueError("invalid Heartbeat History selection key")
        run, sequence = map(require_id, key)
        if run_id is None:
            run_id = run
        if run != run_id or sequence <= previous:
            raise ValueError("Heartbeat History selection must be ordered within one run")
        if expected is not None and (
            type(expected) is not tuple or len(expected) != 15 or expected[:2] != key or expected[2] != site.site_id
        ):
            raise ValueError("Heartbeat selected Fact differs from its exact site or key")
        previous = sequence
    with closing(site._open("history")) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("BEGIN")
        _verify_formal_heartbeat_schema(db)
        # The exact schema has a (run_id, sequence) primary key. Read only
        # the approved keys in one bounded statement, never a whole-run range.
        sequences = tuple(key[1] for key, _ in selection)
        placeholders = ",".join("?" for _ in sequences)
        rows = db.execute(
            f"SELECT * FROM heartbeat_facts WHERE run_id=? AND sequence IN ({placeholders}) LIMIT ?",
            (run_id, *sequences, len(selection) + 1),
        ).fetchall()
        by_key = {row[:2]: row for row in rows}
        if len(rows) != len(by_key) or len(rows) > len(selection):
            raise ValueError("Heartbeat History differs from exact approved immutable Raw projection")
        result = []
        for key, expected in selection:
            row = by_key.pop(key, None)
            if row != expected:
                raise ValueError("Heartbeat History differs from exact approved immutable Raw projection")
            result.append(() if row is None else (row,))
        if by_key:
            raise ValueError("Heartbeat History differs from exact approved immutable Raw projection")
        return tuple(result)


def read_native_heartbeat_fact(site, key, expected):
    with closing(site._open("history")) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        return tuple(_read_exact(db, key, expected, required=True))


def read_committed_heartbeat_fact(
    site, *, run_id: int, sequence: int, source_id: int, generation_id: int,
    device_id: int, address_id: int, role: str, received_utc: str,
) -> tuple:
    """Read one exact committed Fact within an independently held History lease.

    Caller verifies its distinct authority (stopped-copy manifest or native
    runtime plus Raw proof); this row lookup alone cannot establish Raw evidence.
    """
    for value in (run_id, sequence, source_id, generation_id, device_id, address_id):
        require_id(value)
    if role not in {"PRIMARY", "BACKUP"} or received_utc != history_utc_millis(received_utc):
        raise ValueError("invalid committed Heartbeat selection")
    if not site.active():
        raise PermissionError("Heartbeat History lease ended")
    with closing(site._open("history")) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        _verify_formal_heartbeat_schema(db)
        rows = db.execute("SELECT * FROM heartbeat_facts WHERE run_id=? AND sequence=? LIMIT 2",
                          (run_id, sequence)).fetchall()
    if len(rows) != 1 or rows[0][:8] != (
        run_id, sequence, site.site_id, source_id, generation_id, device_id, address_id, role,
    ):
        raise PermissionError("committed Heartbeat identity differs from selected observation")
    row = rows[0]
    target, stamp, probe, outcome, rtt, timeout, digest = row[8:]
    address = ip_address(target)
    if (
        str(address) != target or address.is_unspecified or address.is_multicast
        or history_utc_millis(stamp) != received_utc or type(probe) is not int or probe < 0
        or (outcome == "REPLY" and (rtt is None or not 0 <= rtt <= 60_000))
        or (outcome == "NO_REPLY" and rtt is not None) or outcome not in {"REPLY", "NO_REPLY"}
        or type(timeout) is not int or not 1 <= timeout <= 60_000
        or re.fullmatch("[a-f0-9]{64}", digest) is None
    ):
        raise ValueError("committed Heartbeat Fact differs from selected time or valid persisted shape")
    if not site.active():
        raise PermissionError("Heartbeat History lease ended")
    return row


def read_stopped_copy_heartbeat_fact(site, **selection) -> tuple:
    """Existing manifest-bound stopped-copy reader; no source Raw claim."""
    return read_committed_heartbeat_fact(site, **selection)


def publish_native_heartbeat_fact(site, history, key, expected):
    """Publish the immutable Fact and its latest exact-target Current atomically."""
    if not site.active() or history != site.directory / "history.sqlite3":
        raise ValueError("Heartbeat History is outside its held site")
    _no_live_journals(history)
    dynamic = site.directory / "dynamic.sqlite3"
    _no_live_journals(dynamic)
    with closing(sqlite3.connect(history.as_uri() + "?mode=rw", uri=True, isolation_level=None, timeout=0)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA synchronous=FULL")
        if db.execute("PRAGMA journal_mode").fetchone() != ("delete",):
            raise ValueError("Heartbeat requires rollback-format History")
        db.execute("ATTACH DATABASE ? AS dynamic_db", (dynamic.as_uri() + "?mode=rw",))
        db.execute("PRAGMA dynamic_db.synchronous=FULL")
        if db.execute("PRAGMA dynamic_db.journal_mode").fetchone() != ("delete",):
            raise ValueError("Heartbeat Current requires rollback-format Dynamic")
        db.execute("BEGIN IMMEDIATE")
        try:
            if db.execute("SELECT site_id,domain,version FROM site_meta LIMIT 2").fetchall() != [
                (site.site_id, "history", _SCHEMA_VERSION),
            ] or db.execute("SELECT site_id,domain,version FROM dynamic_db.site_meta LIMIT 2").fetchall() != [
                (site.site_id, "dynamic", _SCHEMA_VERSION),
            ]:
                raise ValueError("Heartbeat projection site identity mismatch")
            _verify_exact_table(db, "heartbeat_current", _HEARTBEAT_CURRENT_DDL,
                                "Heartbeat Dynamic Current", schema="dynamic_db")
            rows = _read_exact(db, key, expected, required=False)
            if not rows and expected is not None:
                db.execute("INSERT INTO heartbeat_facts VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", expected)
            if expected is not None:
                _publish_heartbeat_current(db, expected)
            db.execute("COMMIT")
        except BaseException:
            if db.in_transaction:
                db.execute("ROLLBACK")
            raise
    return read_native_heartbeat_fact(site, key, expected)


def _publish_heartbeat_current(db, fact):
    (run_id, sequence, _site_id, source_id, generation_id, device_id, address_id, role,
     target, received_at, probe_sequence, outcome, rtt_ms, timeout_ms, receipt_sha256) = fact
    identity = (device_id, address_id, role)
    row = db.execute(
        "SELECT run_id,sequence,source_id,generation_id,target,received_at,probe_sequence,outcome,"
        "rtt_ms,timeout_ms,receipt_sha256 FROM dynamic_db.heartbeat_current "
        "WHERE device_id=? AND address_id=? AND role=?", identity,
    ).fetchone()
    current = (run_id, sequence, source_id, generation_id, target, received_at, probe_sequence,
               outcome, rtt_ms, timeout_ms, receipt_sha256)
    if row is not None and row[:2] == current[:2] and row != current:
        raise ValueError("Heartbeat Current conflicts with its immutable Fact")
    if row is None or current[:2] > row[:2]:
        db.execute(
            """INSERT INTO dynamic_db.heartbeat_current(
                   device_id,address_id,role,source_id,generation_id,run_id,sequence,target,
                   received_at,probe_sequence,outcome,rtt_ms,timeout_ms,receipt_sha256)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(device_id,address_id,role) DO UPDATE SET
                   source_id=excluded.source_id,generation_id=excluded.generation_id,
                   run_id=excluded.run_id,sequence=excluded.sequence,target=excluded.target,
                   received_at=excluded.received_at,probe_sequence=excluded.probe_sequence,
                   outcome=excluded.outcome,rtt_ms=excluded.rtt_ms,timeout_ms=excluded.timeout_ms,
                   receipt_sha256=excluded.receipt_sha256""",
            (*identity, source_id, generation_id, run_id, sequence, target, received_at,
             probe_sequence, outcome, rtt_ms, timeout_ms, receipt_sha256),
        )


def read_native_heartbeat_current(site, targets):
    """Read exact target Current rows, returning UNKNOWN when no current Fact exists.

    Each target is (device_id, address_id, role, source_id, generation_id).
    The exact Static address and active source generation are checked in the
    same read operation. No name or IP-only match is accepted.
    """
    if not site.active() or type(targets) is not tuple or not 1 <= len(targets) <= 256:
        raise ValueError("Heartbeat Current requires a bounded exact target selection")
    parsed = []
    for target in targets:
        if type(target) is not tuple or len(target) != 5 or target[2] not in {"PRIMARY", "BACKUP"}:
            raise ValueError("invalid Heartbeat Current target")
        device_id, address_id, source_id, generation_id = (
            require_id(target[index]) for index in (0, 1, 3, 4)
        )
        parsed.append((device_id, address_id, target[2], source_id, generation_id))
    if len(set(parsed)) != len(parsed):
        raise ValueError("duplicate Heartbeat Current target")
    with closing(site._open("static")) as static, closing(site._open("dynamic")) as dynamic, closing(site._open("history")) as history:
        static.execute("PRAGMA trusted_schema=OFF")
        dynamic.execute("PRAGMA trusted_schema=OFF")
        history.execute("PRAGMA trusted_schema=OFF")
        static.execute("BEGIN")
        _verify_exact_table(dynamic, "heartbeat_current", _HEARTBEAT_CURRENT_DDL,
                            "Heartbeat Dynamic Current")
        _verify_formal_heartbeat_schema(history)
        result = []
        active = active_management_address_filter(static)
        for device_id, address_id, role, source_id, generation_id in parsed:
            enrolled = static.execute(
                """SELECT a.address FROM devices d JOIN management_addresses a USING(device_id)
                   WHERE d.device_id=? AND d.retired=0 AND a.address_id=? AND a.role=?
                     AND EXISTS (SELECT 1 FROM source_device_bindings b
                        WHERE b.source_id=? AND b.generation_id=? AND b.device_id=d.device_id
                          AND b.generation_id=(SELECT MAX(g.generation_id) FROM source_generations g
                                               WHERE g.source_id=b.source_id))""" + active + " LIMIT 2",
                (device_id, address_id, role, source_id, generation_id),
            ).fetchall()
            if len(enrolled) != 1:
                raise PermissionError("Heartbeat Current requires its exact current Static target")
            current = dynamic.execute(
                """SELECT source_id,generation_id,run_id,sequence,target,received_at,probe_sequence,
                          outcome,rtt_ms,timeout_ms,receipt_sha256
                   FROM heartbeat_current WHERE device_id=? AND address_id=? AND role=?""",
                (device_id, address_id, role),
            ).fetchone()
            if current is None or current[:2] != (source_id, generation_id) or current[4] != enrolled[0][0]:
                result.append({"device_id": device_id, "address_id": address_id, "role": role,
                               "source_id": source_id, "generation_id": generation_id, "status": "UNKNOWN"})
            else:
                fact = (current[2], current[3], site.site_id, current[0], current[1], device_id,
                        address_id, role, current[4], current[5], current[6], current[7], current[8],
                        current[9], current[10])
                if history.execute(
                    "SELECT * FROM heartbeat_facts WHERE run_id=? AND sequence=?", current[2:4],
                ).fetchone() != fact:
                    raise ValueError("Heartbeat Current differs from its exact immutable History Fact")
                result.append({"device_id": device_id, "address_id": address_id, "role": role,
                               "source_id": source_id, "generation_id": generation_id, "status": current[7],
                               "run_id": current[2], "sequence": current[3], "target": current[4],
                               "received_at": current[5], "probe_sequence": current[6], "rtt_ms": current[8],
                               "timeout_ms": current[9], "receipt_sha256": current[10]})
    if not site.active():
        raise PermissionError("Heartbeat Current lease ended")
    return tuple(result)


def read_native_heartbeat_high_water(site) -> int:
    """Read the maximum committed native run ID in the leased History index."""
    if not site.active():
        raise PermissionError("heartbeat History lease ended")
    with closing(site._open("history")) as db:
        _verify_formal_heartbeat_schema(db)
        values = db.execute("SELECT COALESCE(MAX(run_id),0) FROM heartbeat_facts").fetchone()
    if not site.active() or values is None or any(type(value) is not int or value < 0 for value in values):
        raise ValueError("heartbeat History high-water evidence unavailable")
    return max(values)


def read_heartbeat_recovery_fact(site, run_id, sequence):
    """Find the exact committed Fact named by the original task proof."""
    key = (require_id(run_id), require_id(sequence))
    with closing(site._open("history")) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        _verify_formal_heartbeat_schema(db)
        row = db.execute("SELECT * FROM heartbeat_facts WHERE run_id=? AND sequence=?", key).fetchone()
    if not site.active():
        raise PermissionError("Heartbeat recovery lease ended")
    return row


def require_unused_native_heartbeat_run(site, run_id: int) -> None:
    """Reject any previously published fact for this integer run, even out of slot range."""
    with closing(site._open("history")) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        _verify_formal_heartbeat_schema(db)
        if db.execute("SELECT 1 FROM heartbeat_facts WHERE run_id=? LIMIT 1", (require_id(run_id),)).fetchone():
            raise PermissionError("Heartbeat History run identity is already occupied")
