"""Transaction boundary for positive, Raw-verified FIT-AP Dynamic facts."""

from contextlib import closing
import sqlite3
from threading import Event

from netconsole.core.v2_integer_identity import require_id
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


def _publish_verified_fit_ap_optical(site, rows: tuple[tuple, ...], *, stop: Event | None = None) -> bool:
    """Publish under held native pins; False means stopped before COMMIT."""
    if not rows or len(rows) > 128 or not site.active():
        raise ValueError("FIT-AP optical requires bounded verified positive observations")
    if stop is not None and stop.is_set():
        return False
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
            if stop is not None and stop.is_set():
                db.execute("ROLLBACK")
                return False
            db.execute("COMMIT")
        except BaseException:
            if db.in_transaction:
                db.execute("ROLLBACK")
            raise
    with closing(site._open("dynamic")) as db:
        _qualify(db, site.site_id)
        if any(db.execute(_READ, row[:3]).fetchone() != row for row in rows):
            raise ValueError("FIT-AP optical Dynamic readback did not verify")
    return True


def read_fit_ap_optical_current(site, *, fit_ap_id: int, address_id: int, after: str, limit: int) -> tuple[list, str | None]:
    """Bounded current FIT-AP reads only on the pinned, closed Catalog."""
    require_id(fit_ap_id)
    require_id(address_id)
    if (
        type(after) is not str or len(after) > 80 or any(ord(c) < 32 for c in after)
        or type(limit) is not int or not 1 <= limit <= 100
    ):
        raise ValueError("invalid optical cursor or limit")
    with closing(site._open("static")) as static:
        static.execute("PRAGMA query_only=ON")
        static.execute("BEGIN")
        parent = static.execute(
            """SELECT relation.ac_id FROM fit_ap_ac AS relation
               JOIN devices AS ap ON ap.device_id=relation.fit_ap_id
               JOIN devices AS ac ON ac.device_id=relation.ac_id
               JOIN management_addresses AS a ON a.device_id=ap.device_id
               WHERE ap.device_id=? AND a.address_id=? AND ap.kind='fit_ap' AND ap.retired=0
                 AND ac.kind='ac' AND ac.retired=0""", (fit_ap_id, address_id),
        ).fetchone()
        if parent is None:
            raise LookupError("FIT-AP optical target is not enrolled")
        with closing(site._open("dynamic")) as dynamic:
            _qualify(dynamic, site.site_id)
            fetched = dynamic.execute(
                """SELECT interface,ac_id,source_id,generation_id,observed_at_ns,rx_dbm,tx_dbm
                   FROM fit_ap_optical_current WHERE fit_ap_id=? AND address_id=? AND interface>?
                   ORDER BY interface LIMIT ?""",
                (fit_ap_id, address_id, after, limit + 1),
            ).fetchall()
        page = fetched[:limit]
        identities = {row[2] for row in page}
        generations = {}
        if identities:
            placeholders = ",".join("?" for _ in identities)
            generations = dict(static.execute(
                f"""SELECT g.source_id,g.generation_id FROM source_generations AS g JOIN sources USING(source_id)
                   WHERE g.source_id IN ({placeholders})
                     AND g.generation_id=(SELECT max(generation_id) FROM source_generations
                                          WHERE source_id=g.source_id)
                     AND EXISTS (SELECT 1 FROM source_device_bindings AS b
                                 WHERE b.source_id=g.source_id AND b.generation_id=g.generation_id
                                   AND b.device_id=?)
                     AND EXISTS (SELECT 1 FROM source_device_bindings AS b
                                 WHERE b.source_id=g.source_id AND b.generation_id=g.generation_id
                                   AND b.device_id=?)""", (*identities, fit_ap_id, parent[0]),
            ))
        return [
            row for row in page if row[1] == parent[0] and generations.get(row[2]) == row[3]
        ], page[-1][0] if len(fetched) > limit else None
