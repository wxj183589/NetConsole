"""Transaction boundary for positive, Raw-verified FIT-AP Dynamic facts."""

from contextlib import closing
import sqlite3
from threading import Event

from netconsole.core.v2_integer_identity import require_id
from netconsole.repositories.v2_integer_foundation import _FIT_AP_OPTICAL_DDL, _SCHEMA_VERSION
from netconsole.repositories.v2_persistent_catalog import _no_live_journals
from netconsole.repositories.v2_persistent_collection_tasks import (
    CollectionAdmission, _commit_collection_finish, _prepare_collection_finish, _tasks_history_transaction,
)

_READ = """SELECT fit_ap_id,address_id,interface,ac_id,source_id,generation_id,observed_at_ns,rx_dbm,tx_dbm,
                  module_status,optical_status,evidence
           FROM fit_ap_optical_current
           WHERE fit_ap_id=? AND address_id=? AND interface=?"""


def _qualify(db: sqlite3.Connection, site_id: int, *, schema="main") -> None:
    if db.execute(f"SELECT site_id,domain,version FROM {schema}.site_meta LIMIT 2").fetchall() != [
        (site_id, "dynamic", _SCHEMA_VERSION),
    ]:
        raise ValueError("FIT-AP optical Dynamic identity mismatch")
    if db.execute(
        f"SELECT sql FROM {schema}.sqlite_schema WHERE type='table' AND name='fit_ap_optical_current'",
    ).fetchone() != (_FIT_AP_OPTICAL_DDL,) or db.execute(
        f"SELECT 1 FROM {schema}.sqlite_schema WHERE type='trigger' AND tbl_name='fit_ap_optical_current'",
    ).fetchone():
        raise ValueError("FIT-AP optical Dynamic schema is not independently provisioned")


def _write_fit_ap_optical_current(db, site, rows, *, schema="main"):
    _qualify(db, site.site_id, schema=schema)
    table = f"{schema}.fit_ap_optical_current"
    read = _READ.replace("FROM fit_ap_optical_current", f"FROM {table}")
    for row in rows:
        prior = db.execute(read, row[:3]).fetchone()
        if prior == row:
            continue
        if prior is not None and (row[6] <= prior[6] or (row[4] == prior[4] and row[5] < prior[5])):
            raise ValueError("FIT-AP optical evidence is stale or conflicts at the same timestamp")
        db.execute(
            f"""INSERT INTO {table}
               (fit_ap_id,address_id,interface,ac_id,source_id,generation_id,observed_at_ns,rx_dbm,tx_dbm,
                module_status,optical_status,evidence)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(fit_ap_id,address_id,interface) DO UPDATE SET
                 ac_id=excluded.ac_id,source_id=excluded.source_id,generation_id=excluded.generation_id,
                 observed_at_ns=excluded.observed_at_ns,rx_dbm=excluded.rx_dbm,tx_dbm=excluded.tx_dbm,
                 module_status=excluded.module_status,optical_status=excluded.optical_status,evidence=excluded.evidence""", row,
        )
    if any(db.execute(read, row[:3]).fetchone() != row for row in rows):
        raise ValueError("FIT-AP optical Dynamic rows differ from captured evidence")


def _publish_verified_fit_ap_optical(site, rows: tuple[tuple, ...], *, stop: Event | None = None) -> bool:
    """Publish under held native pins; False means stopped before COMMIT."""
    if not rows or len(rows) > 128 or not site.active():
        raise ValueError("FIT-AP optical requires bounded verified positive observations")
    if stop is not None and stop.is_set():
        return False
    with site.transaction_guard():
        dynamic = site.directory / "dynamic.sqlite3"
        _no_live_journals(dynamic)
        with closing(sqlite3.connect(dynamic.as_uri() + "?mode=rw", uri=True, isolation_level=None, timeout=0)) as db:
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA synchronous=FULL")
            if db.execute("PRAGMA journal_mode").fetchone() != ("delete",):
                raise ValueError("FIT-AP optical requires rollback-format Dynamic")
            db.execute("BEGIN IMMEDIATE")
            try:
                _write_fit_ap_optical_current(db, site, rows)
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


def commit_terminal_fit_ap_optical(
    site, admission: CollectionAdmission, rows: tuple[tuple, ...], *, sequence: int,
    raw_receipt_sha256: str, raw_file_id: str, receipt_file_id: str,
    completed_at_ns: int, stop: Event | None = None,
) -> None:
    """Commit current optical values and their exact terminal admission as one unit."""
    if not site.active() or not 1 <= len(rows) <= 128 or admission.operation != "FIT_AP_OPTICAL" or any(
        row[:2] != (admission.device_id, admission.address_id) or row[4:7] != (
            admission.source_id, admission.generation_id, rows[0][6],
        ) or row[-1] != raw_receipt_sha256 for row in rows
    ):
        raise ValueError("FIT-AP optical observations differ from the exact admitted target")
    prepared = _prepare_collection_finish(
        site, admission, outcome="OBSERVED", fact_count=len(rows), raw_receipt_sha256=raw_receipt_sha256,
        raw_file_id=raw_file_id, receipt_file_id=receipt_file_id,
        raw_locator=f"fit_ap_optical/session-{admission.session_id}/{require_id(sequence)}.raw",
        observed_at_ns=completed_at_ns,
    )
    with _tasks_history_transaction(site, include_dynamic=True) as db:
        if db.execute("SELECT state FROM tasks WHERE task_id=?", (admission.task_id,)).fetchone() != ("RUNNING",):
            raise PermissionError("FIT-AP optical terminal commit requires the exact running task")
        _write_fit_ap_optical_current(db, site, rows, schema="dynamic_db")
        _commit_collection_finish(db, site, admission, **prepared)
        if stop is not None and stop.is_set():
            raise InterruptedError("FIT-AP optical stopped before terminal commit")


def read_fit_ap_optical_current(site, *, fit_ap_id: int, address_id: int, after: str, limit: int) -> tuple[list, str | None]:
    """Bounded current FIT-AP reads only on the pinned, closed Catalog."""
    require_id(fit_ap_id)
    require_id(address_id)
    if (
        type(after) is not str or len(after) > 80 or any(ord(c) < 32 for c in after)
        or type(limit) is not int or not 1 <= limit <= 100
    ):
        raise ValueError("invalid optical cursor or limit")
    with site.transaction_guard(), closing(site._open("static")) as static:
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
        # The physical interface rows can include a retired AC or superseded
        # source generation.  Qualify before counting a page, rather than
        # returning a misleading empty page that still has a continuation.
        # Stream target-local rows in bounded chunks under the same two
        # read snapshots; never hold all stale rows nor widen the target.
        selected = []
        physical_after = after
        ac_id = parent[0]
        chunk_size = 128
        with closing(site._open("dynamic")) as dynamic:
            dynamic.execute("PRAGMA query_only=ON")
            dynamic.execute("BEGIN")
            _qualify(dynamic, site.site_id)
            while len(selected) <= limit:
                candidates = dynamic.execute(
                    """SELECT interface,ac_id,source_id,generation_id,observed_at_ns,rx_dbm,tx_dbm,
                              module_status,optical_status
                       FROM fit_ap_optical_current WHERE fit_ap_id=? AND address_id=? AND ac_id=? AND interface>?
                       ORDER BY interface LIMIT ?""",
                    (fit_ap_id, address_id, ac_id, physical_after, chunk_size),
                ).fetchall()
                if not candidates:
                    break
                identities = tuple(sorted({row[2] for row in candidates}))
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
                                       AND b.device_id=?)""", (*identities, fit_ap_id, ac_id),
                ))
                selected.extend(row for row in candidates if generations.get(row[2]) == row[3])
                if len(candidates) < chunk_size:
                    break
                physical_after = candidates[-1][0]
        if not site.active():
            raise ValueError("FIT-AP optical current lease ended")
        page = selected[:limit]
        return page, page[-1][0] if len(selected) > limit else None


def verify_optical_current_rows(site, rows: tuple[tuple, ...]) -> None:
    """Require the same committed Dynamic values, not only an indexed receipt."""
    if not rows or len(rows) > 128:
        raise ValueError("optical publication proof requires actual bounded Facts")
    with site.transaction_guard(), closing(site._open("dynamic")) as db:
        _qualify(db,site.site_id)
        if any(db.execute(_READ,row[:3]).fetchone() != row for row in rows):
            raise PermissionError("optical Current differs from the captured Raw witness")
