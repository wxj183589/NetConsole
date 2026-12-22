"""One exact immutable Heartbeat fact under the caller's separately pinned store."""

from contextlib import closing
import sqlite3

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


def _read_exact(db, key, expected, *, required):
    _verify_formal_heartbeat_schema(db)
    rows = db.execute(
        "SELECT * FROM heartbeat_facts WHERE run_id=? AND sequence=? LIMIT 2", key,
    ).fetchall()
    if rows or required:
        if rows != ([] if expected is None else [expected]):
            raise ValueError("Heartbeat History differs from exact approved immutable Raw projection")
    return rows


def read_native_heartbeat_fact(site, key, expected):
    with closing(site._open("history")) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        return tuple(_read_exact(db, key, expected, required=True))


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


def require_unused_native_heartbeat_run(site, run_id: int) -> None:
    """Reject any previously published fact for this integer run, even out of slot range."""
    with closing(site._open("history")) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        _verify_formal_heartbeat_schema(db)
        if db.execute("SELECT 1 FROM heartbeat_facts WHERE run_id=? LIMIT 1", (require_id(run_id),)).fetchone():
            raise PermissionError("Heartbeat History run identity is already occupied")
