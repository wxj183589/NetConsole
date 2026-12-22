"""Durable positive LLDP current facts under a caller-held native Dynamic pin."""

from contextlib import closing
import sqlite3

from netconsole.repositories.v2_integer_foundation import _SCHEMA_VERSION, _SWITCH_LLDP_CURRENT_DDL
from netconsole.repositories.v2_persistent_catalog import _no_live_journals

_READ = """SELECT device_id,address_id,source_id,generation_id,observed_at_ns,evidence,neighbors_json
           FROM switch_lldp_current WHERE device_id=? AND address_id=?"""


def _qualify(db, site_id: int) -> None:
    if db.execute("SELECT site_id,domain,version FROM site_meta LIMIT 2").fetchall() != [
        (site_id, "dynamic", _SCHEMA_VERSION),
    ] or db.execute(
        "SELECT sql FROM sqlite_schema WHERE type='table' AND name='switch_lldp_current'",
    ).fetchone() != (_SWITCH_LLDP_CURRENT_DDL,) or db.execute(
        "SELECT 1 FROM sqlite_schema WHERE type='trigger' AND tbl_name='switch_lldp_current'",
    ).fetchone():
        raise ValueError("Switch LLDP current requires independently provisioned Dynamic")


def _publish_verified_switch_lldp(site, row: tuple) -> None:
    if not site.active():
        raise ValueError("Switch LLDP Dynamic lease ended")
    dynamic = site.directory / "dynamic.sqlite3"
    _no_live_journals(dynamic)
    with closing(sqlite3.connect(dynamic.as_uri() + "?mode=rw", uri=True, isolation_level=None, timeout=0)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA synchronous=FULL")
        if db.execute("PRAGMA journal_mode").fetchone() != ("delete",):
            raise ValueError("Switch LLDP current requires rollback-format Dynamic")
        db.execute("BEGIN IMMEDIATE")
        try:
            _qualify(db, site.site_id)
            prior = db.execute(_READ, row[:2]).fetchone()
            if prior != row:
                if prior is not None and (row[4] <= prior[4] or (row[2] == prior[2] and row[3] < prior[3])):
                    raise ValueError("Switch LLDP current is stale or conflicts at the same timestamp")
                db.execute(
                    """INSERT INTO switch_lldp_current
                       (device_id,address_id,source_id,generation_id,observed_at_ns,evidence,neighbors_json)
                       VALUES (?,?,?,?,?,?,?) ON CONFLICT(device_id,address_id) DO UPDATE SET
                         source_id=excluded.source_id,generation_id=excluded.generation_id,
                         observed_at_ns=excluded.observed_at_ns,evidence=excluded.evidence,
                         neighbors_json=excluded.neighbors_json""", row,
                )
            db.execute("COMMIT")
        except BaseException:
            if db.in_transaction:
                db.execute("ROLLBACK")
            raise
    with closing(site._open("dynamic")) as db:
        _qualify(db, site.site_id)
        if db.execute(_READ, row[:2]).fetchone() != row:
            raise ValueError("Switch LLDP Dynamic readback mismatch")
