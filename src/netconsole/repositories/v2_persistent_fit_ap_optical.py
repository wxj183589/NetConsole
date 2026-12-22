"""Transaction boundary for positive, Raw-verified FIT-AP Dynamic facts."""

from contextlib import closing
import sqlite3

from netconsole.repositories.v2_integer_foundation import _FIT_AP_OPTICAL_DDL, _SCHEMA_VERSION
from netconsole.repositories.v2_persistent_catalog import _no_live_journals

_READ = """SELECT fit_ap_id,address_id,interface,ac_id,source_id,generation_id,observed_at_ns,rx_dbm,tx_dbm,evidence
           FROM fit_ap_optical_current
           WHERE fit_ap_id=? AND address_id=? AND interface=?"""


def _qualify(db: sqlite3.Connection, site_id: int) -> None:
    if db.execute("SELECT site_id,domain,version FROM site_meta LIMIT 2").fetchall() != [
        (site_id, "dynamic", _SCHEMA_VERSION),
    ]:
        raise ValueError("FIT-AP optical Dynamic identity mismatch")
    if db.execute(
        "SELECT sql FROM sqlite_schema WHERE type='table' AND name='fit_ap_optical_current'",
    ).fetchone() != (_FIT_AP_OPTICAL_DDL,) or db.execute(
        "SELECT 1 FROM sqlite_schema WHERE type='trigger' AND tbl_name='fit_ap_optical_current'",
    ).fetchone():
        raise ValueError("FIT-AP optical Dynamic schema is not independently provisioned")


def _publish_verified_fit_ap_optical(site, rows: tuple[tuple, ...]) -> None:
    """Only called under native site, Raw and Dynamic pins; never provisions."""
    if not rows or len(rows) > 128 or not site.active():
        raise ValueError("FIT-AP optical requires bounded verified positive observations")
    dynamic = site.directory / "dynamic.sqlite3"
    _no_live_journals(dynamic)
    with closing(sqlite3.connect(dynamic.as_uri() + "?mode=rw", uri=True, isolation_level=None, timeout=0)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA synchronous=FULL")
        if db.execute("PRAGMA journal_mode").fetchone() != ("delete",):
            raise ValueError("FIT-AP optical requires rollback-format Dynamic")
        db.execute("BEGIN IMMEDIATE")
        try:
            _qualify(db, site.site_id)
            for row in rows:
                prior = db.execute(_READ, row[:3]).fetchone()
                if prior == row:
                    continue
                if prior is not None and (row[6] <= prior[6] or (row[4] == prior[4] and row[5] < prior[5])):
                    raise ValueError("FIT-AP optical evidence is stale or conflicts at the same timestamp")
                db.execute(
                    """INSERT INTO fit_ap_optical_current
                       (fit_ap_id,address_id,interface,ac_id,source_id,generation_id,observed_at_ns,rx_dbm,tx_dbm,evidence)
                       VALUES (?,?,?,?,?,?,?,?,?,?)
                       ON CONFLICT(fit_ap_id,address_id,interface) DO UPDATE SET
                         ac_id=excluded.ac_id,source_id=excluded.source_id,generation_id=excluded.generation_id,
                         observed_at_ns=excluded.observed_at_ns,rx_dbm=excluded.rx_dbm,
                         tx_dbm=excluded.tx_dbm,evidence=excluded.evidence""", row,
                )
            db.execute("COMMIT")
        except BaseException:
            if db.in_transaction:
                db.execute("ROLLBACK")
            raise
    with closing(site._open("dynamic")) as db:
        _qualify(db, site.site_id)
        if any(db.execute(_READ, row[:3]).fetchone() != row for row in rows):
            raise ValueError("FIT-AP optical Dynamic readback did not verify")
