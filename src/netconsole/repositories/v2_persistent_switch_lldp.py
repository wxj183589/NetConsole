"""Durable verified LLDP current facts under a caller-held native Dynamic pin."""

from contextlib import closing, nullcontext
from ipaddress import ip_address
import json
import re
import sqlite3

from netconsole.core.v2_integer_identity import encode_id, require_id

from netconsole.repositories.v2_integer_foundation import _SCHEMA_VERSION, _SWITCH_LLDP_CURRENT_DDL
from netconsole.repositories.v2_persistent_catalog import _no_live_journals, _ReadOnlySite
from netconsole.repositories import v2_persistent_collection_tasks as collection
from netconsole.repositories.v2_persistent_management_address import (
    management_address_is_closed, management_address_period_schema_present,
)

_READ = """SELECT device_id,address_id,source_id,generation_id,observed_at_ns,evidence,neighbors_json
           FROM switch_lldp_current WHERE device_id=? AND address_id=?"""


def _qualify(db, site_id: int, *, schema: str = "main") -> None:
    if schema not in {"main", "dynamic_db"}:
        raise ValueError("unsupported LLDP SQLite schema")
    if db.execute(f"SELECT site_id,domain,version FROM {schema}.site_meta LIMIT 2").fetchall() != [
        (site_id, "dynamic", _SCHEMA_VERSION),
    ] or db.execute(
        f"SELECT sql FROM {schema}.sqlite_schema WHERE type='table' AND name='switch_lldp_current'",
    ).fetchone() != (_SWITCH_LLDP_CURRENT_DDL,) or db.execute(
        f"SELECT 1 FROM {schema}.sqlite_schema WHERE type='trigger' AND tbl_name='switch_lldp_current'",
    ).fetchone():
        raise ValueError("Switch LLDP current requires independently provisioned Dynamic")


def _lldp_transaction_guard(site):
    # Native runtime leases carry the shared short gate; independent older
    # integer TEST sites have no such parent runtime.
    return site.transaction_guard() if isinstance(site, _ReadOnlySite) else nullcontext()


def _write_switch_lldp_current(db, site, row: tuple, *, schema: str) -> None:
    _qualify(db, site.site_id, schema=schema)
    read = _READ.replace("FROM switch_lldp_current", f"FROM {schema}.switch_lldp_current")
    prior = db.execute(read, row[:2]).fetchone()
    if prior != row:
        if prior is not None and (row[4] <= prior[4] or (row[2] == prior[2] and row[3] < prior[3])):
            raise ValueError("Switch LLDP current is stale or conflicts at the same timestamp")
        db.execute(
            f"""INSERT INTO {schema}.switch_lldp_current
               (device_id,address_id,source_id,generation_id,observed_at_ns,evidence,neighbors_json)
               VALUES (?,?,?,?,?,?,?) ON CONFLICT(device_id,address_id) DO UPDATE SET
                 source_id=excluded.source_id,generation_id=excluded.generation_id,
                 observed_at_ns=excluded.observed_at_ns,evidence=excluded.evidence,
                 neighbors_json=excluded.neighbors_json""", row,
        )
    if db.execute(read, row[:2]).fetchone() != row:
        raise ValueError("Switch LLDP Dynamic readback mismatch")


def _finish_verified_switch_lldp(site, admission: collection.CollectionAdmission, row: tuple, *,
                                 session_id: int, role: str, count: int, raw_file_id: str, receipt_file_id: str) -> None:
    if (admission.operation, admission.session_id, admission.role, admission.device_id, admission.address_id,
            admission.source_id, admission.generation_id) != ("SWITCH_LLDP", session_id, role, *row[:4]):
        raise PermissionError("Switch LLDP observation differs from the task admission")
    prepared = collection._prepare_collection_finish(
        site, admission, outcome="OBSERVED", fact_count=count, raw_receipt_sha256=row[5],
        raw_file_id=raw_file_id, receipt_file_id=receipt_file_id,
        raw_locator=f"switch_lldp/session-{session_id}/1.raw", observed_at_ns=row[4],
    )
    with collection._tasks_history_transaction(site, include_dynamic=True) as db:
        existing = db.execute(
            "SELECT observed_at_ns FROM history_db.collection_history_index WHERE task_id=?", (admission.task_id,),
        ).fetchone()
        if existing is not None and existing != (row[4],):
            raise ValueError("Switch LLDP terminal timestamp differs from the exact receipt")
        _write_switch_lldp_current(db, site, row, schema="dynamic_db")
        collection._commit_collection_finish(db, site, admission, **prepared)


def _publish_verified_switch_lldp(site, row: tuple) -> None:
    with _lldp_transaction_guard(site):
        if not site.active():
            raise ValueError("Switch LLDP Dynamic lease ended")
        with closing(site._open("static")) as static:
            static.execute("BEGIN")
            if management_address_is_closed(static, row[1]):
                raise LookupError("switch LLDP target is not enrolled")
        dynamic = site.directory / "dynamic.sqlite3"
        _no_live_journals(dynamic)
        with closing(sqlite3.connect(dynamic.as_uri() + "?mode=rw", uri=True, isolation_level=None, timeout=0)) as db:
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA synchronous=FULL")
            if db.execute("PRAGMA journal_mode").fetchone() != ("delete",):
                raise ValueError("Switch LLDP current requires rollback-format Dynamic")
            db.execute("BEGIN IMMEDIATE")
            try:
                _write_switch_lldp_current(db, site, row, schema="main")
                db.execute("COMMIT")
            except BaseException:
                if db.in_transaction:
                    db.execute("ROLLBACK")
                raise
        with closing(site._open("dynamic")) as db:
            _qualify(db, site.site_id)
            if db.execute(_READ, row[:2]).fetchone() != row:
                raise ValueError("Switch LLDP Dynamic readback mismatch")


_REPORTED_FIELDS = frozenset({
    "local_interface", "neighbor_interface", "neighbor_mac", "neighbor_ip", "neighbor_sysname",
})


_ASSOCIATION_BASIS = "CURRENT_STATIC_MANAGEMENT_ADDRESS"


def _page_associations(static, rows):
    """Map only this bounded page against the same current Static snapshot.

    A reported IP may match more than one address identity, even on the
    same device.  Never pick a preferred role/device or infer from MAC/name.
    """
    keys = []
    dispositions = []
    for row in rows:
        address = row.get("neighbor_ip")
        if not address:
            keys.append(None)
            dispositions.append("MISSING_IP")
            continue
        try:
            if "%" in address:
                raise ValueError("scoped management address is not a stable identity")
            key = str(ip_address(address))
        except ValueError:
            keys.append(None)
            dispositions.append("INVALID_IP")
            continue
        keys.append(key)
        dispositions.append("UNMAPPED")
    distinct = tuple(sorted({key for key in keys if key is not None}))
    matches = {}
    if distinct:
        has_periods = management_address_period_schema_present(static)
        closed = "AND p.address_id IS NULL" if has_periods else ""
        join = ("LEFT JOIN management_address_periods p ON p.address_id=a.address_id AND p.closed_at_ns IS NOT NULL"
                if has_periods else "")
        for addr, total_count, active_count, device, address, role in static.execute(
            f"""WITH matches AS (
                    SELECT a.address, a.address_id, d.device_id, a.role, (d.retired=0 {closed}) AS active
                    FROM management_addresses a JOIN devices d USING(device_id) {join}
                    WHERE a.address IN ({','.join('?' for _ in distinct)})
                )
                SELECT address,count(*),sum(active),min(device_id) FILTER (WHERE active),
                       min(address_id) FILTER (WHERE active),min(role) FILTER (WHERE active)
                FROM matches GROUP BY address""", distinct,
        ):
            if active_count == 1 and total_count == 1:
                if role not in {"PRIMARY", "BACKUP"}:
                    raise ValueError("invalid current Static management address role")
                matches[addr] = dict(state="MAPPED", device_id=encode_id(device),
                                     address_id=encode_id(address), role=role)
            elif active_count > 1 or active_count == 1 and total_count > 1:
                matches[addr] = dict(state="AMBIGUOUS", device_id=None, address_id=None, role=None)
    return [
        matches.get(key, dict(state=state, device_id=None, address_id=None, role=None))
        for key, state in zip(keys, dispositions, strict=True)
    ]


class SwitchLldpPageChanged(RuntimeError):
    """A later page must use the same verified observation."""

def read_switch_lldp_current(
    site, *, device_id: int, address_id: int, limit: int, cursor: str | None,
) -> dict:
    """Preserve reported neighbors; separately identify exact current Static matches."""
    require_id(device_id)
    require_id(address_id)
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("invalid switch LLDP page limit")
    requested = None if cursor is None else re.fullmatch(r"([a-f0-9]{64}):([1-9][0-9]{0,2})", cursor)
    if cursor is not None and requested is None:
        raise ValueError("invalid switch LLDP continuation")
    with _lldp_transaction_guard(site), closing(site._open("static")) as static, closing(site._open("dynamic")) as dynamic:
        static.execute("BEGIN")
        dynamic.execute("BEGIN")
        _qualify(dynamic, site.site_id)
        address = static.execute(
            """SELECT 1 FROM devices AS d JOIN management_addresses AS a USING(device_id)
               WHERE d.device_id=? AND d.kind='switch' AND d.retired=0 AND a.address_id=?""",
            (device_id, address_id),
        ).fetchone()
        if address is None or management_address_is_closed(static, address_id):
            raise LookupError("switch LLDP target is not enrolled")
        row = dynamic.execute(_READ, (device_id, address_id)).fetchone()
        if row is not None and static.execute(
            """SELECT 1 FROM source_device_bindings AS b JOIN sources USING(source_id)
               WHERE b.device_id=? AND b.source_id=? AND b.generation_id=?
                 AND b.generation_id=(SELECT max(generation_id) FROM source_generations WHERE source_id=b.source_id)
               LIMIT 1""", (device_id, row[2], row[3]),
        ).fetchone() is None:
            row = None
        if row is None:
            if not site.active():
                raise ValueError("Switch LLDP current lease ended")
            if cursor is not None:
                raise SwitchLldpPageChanged
            return {"status": "absent", "observed_at_ns": None, "evidence": None, "next_cursor": None, "items": [],
                        "association_basis": _ASSOCIATION_BASIS, "neighbor_associations": []}
        digest, raw_json = row[5:]
        if re.fullmatch("[a-f0-9]{64}", digest) is None or len(raw_json.encode()) > 1024 * 1024:
            raise ValueError("invalid stored switch LLDP proof")
        if requested is not None and requested[1] != digest:
            raise SwitchLldpPageChanged
        rows = json.loads(raw_json)
        if type(rows) is not list or len(rows) > 1000 or any(type(item) is not dict for item in rows):
            raise ValueError("invalid stored switch LLDP observations")
        if any(not item.get("local_interface") or any(
                key not in _REPORTED_FIELDS or (value is not None and type(value) is not str)
                for key, value in item.items()
            ) for item in rows):
            raise ValueError("unexpected stored switch LLDP attributes")
        offset = 0 if requested is None else int(requested[2])
        if requested is not None and offset >= len(rows):
            raise SwitchLldpPageChanged
        end = offset + limit
        page = rows[offset:end]
        association = _page_associations(static, page)
        if not site.active():
            raise ValueError("Switch LLDP current lease ended")
        return {
            "status": "observed", "observed_at_ns": str(require_id(row[4])), "evidence": digest,
            "next_cursor": f"{digest}:{end}" if end < len(rows) else None, "items": page,
            "association_basis": _ASSOCIATION_BASIS, "neighbor_associations": association,
        }
