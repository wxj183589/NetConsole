"""Durable verified LLDP current facts under a caller-held native Dynamic pin."""

from contextlib import closing, nullcontext
from ipaddress import ip_address
import json
import re
import sqlite3

from netconsole.core.v2_integer_identity import encode_id, require_id

from netconsole.repositories.v2_integer_foundation import _SCHEMA_VERSION, _SWITCH_LLDP_CURRENT_DDL
from netconsole.repositories.v2_persistent_catalog import _no_live_journals, _ReadOnlySite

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


def _lldp_transaction_guard(site):
    # Native runtime leases carry the shared short gate; independent older
    # integer TEST sites have no such parent runtime.
    return site.transaction_guard() if isinstance(site, _ReadOnlySite) else nullcontext()


def _publish_verified_switch_lldp(site, row: tuple) -> None:
    with _lldp_transaction_guard(site):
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
        for addr, count, device, address, role in static.execute(
            f"""SELECT a.address,count(*),min(d.device_id),min(a.address_id),min(a.role)
                FROM management_addresses a JOIN devices d USING(device_id)
                WHERE d.retired=0 AND a.address IN ({','.join('?' for _ in distinct)})
                GROUP BY a.address""", distinct,
        ):
            if count == 1:
                if role not in {"PRIMARY", "BACKUP"}:
                    raise ValueError("invalid current Static management address role")
                matches[addr] = dict(state="MAPPED", device_id=encode_id(device),
                                     address_id=encode_id(address), role=role)
            else:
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
        if address is None:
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
            return {"status": "absent", "observed_at_ns": None, "next_cursor": None, "items": [],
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
            "status": "observed", "observed_at_ns": str(require_id(row[4])),
            "next_cursor": f"{digest}:{end}" if end < len(rows) else None, "items": page,
            "association_basis": _ASSOCIATION_BASIS, "neighbor_associations": association,
        }
