"""One exact immutable Heartbeat fact under the caller's separately pinned store."""

from contextlib import closing
from ipaddress import ip_address
import re
import sqlite3

from netconsole.core.v2_history_index_scope import history_utc_millis
from netconsole.core.v2_integer_identity import require_id
from netconsole.repositories.v2_integer_foundation import _verify_formal_heartbeat_schema
from netconsole.repositories.v2_persistent_catalog import _no_live_journals


def require_current_heartbeat_target(site, slot):
    """Check the selected address, role, device and current source generation together."""
    with closing(site._open("static")) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        rows = db.execute(
            """SELECT 1 FROM devices d JOIN management_addresses a USING(device_id)
               WHERE d.device_id=? AND d.retired=0 AND a.address_id=? AND a.role=? AND a.address=?
                 AND EXISTS (SELECT 1 FROM source_device_bindings b
                    WHERE b.source_id=? AND b.generation_id=? AND b.device_id=d.device_id
                      AND b.generation_id=(SELECT MAX(g.generation_id) FROM source_generations g WHERE g.source_id=b.source_id))
               LIMIT 2""",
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
    """Publish an immutable fact once; an exact cold read verifies the commit."""
    if not site.active() or history != site.directory / "history.sqlite3":
        raise ValueError("Heartbeat History is outside its held site")
    _no_live_journals(history)
    with closing(sqlite3.connect(history.as_uri() + "?mode=rw", uri=True, isolation_level=None, timeout=0)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA synchronous=FULL")
        if db.execute("PRAGMA journal_mode").fetchone() != ("delete",):
            raise ValueError("Heartbeat requires rollback-format History")
        db.execute("BEGIN IMMEDIATE")
        try:
            if db.execute("SELECT site_id,domain,version FROM site_meta LIMIT 2").fetchall() != [
                (site.site_id, "history", 3),
            ]:
                raise ValueError("Heartbeat History identity mismatch")
            rows = _read_exact(db, key, expected, required=False)
            if not rows and expected is not None:
                db.execute("INSERT INTO heartbeat_facts VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", expected)
            db.execute("COMMIT")
        except BaseException:
            if db.in_transaction:
                db.execute("ROLLBACK")
            raise
    return read_native_heartbeat_fact(site, key, expected)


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
