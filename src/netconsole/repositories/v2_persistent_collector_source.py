"""First local collector source registration in an independently pinned fresh site."""

from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
import re
import sqlite3

from netconsole.core.v2_integer_identity import require_id
from netconsole.repositories.v2_integer_foundation import (
    _FORMAL_QUICK_PING_SCHEMA, _FORMAL_SYSLOG_SCHEMA, _SCHEMA_VERSION, _STORES,
)
from netconsole.repositories.v2_persistent_catalog import _no_live_journals

_SOURCE_TABLES = ("sources", "source_generations", "source_device_bindings", "light_pack_receipts", "light_pack_devices")


@dataclass(frozen=True, slots=True)
class FirstCollectorSource:
    source_name: str
    device_id: int
    local_device_id: int

    def __post_init__(self) -> None:
        require_id(self.device_id)
        require_id(self.local_device_id)
        if (
            type(self.source_name) is not str or not 1 <= len(self.source_name) <= 255
            or self.source_name.strip() != self.source_name or not self.source_name.isprintable()
        ):
            raise ValueError("explicit printable collector source name required")


@dataclass(frozen=True, slots=True)
class SourceDeviceReview:
    name: str
    kind: str
    addresses: tuple[tuple[int, str, str], ...]


def _expected_tables(domain: str) -> set[str]:
    names = set(re.findall(r"CREATE TABLE ([a-z0-9_]+)", _STORES[domain])) | {"site_meta"}
    if domain == "dynamic":
        names |= {"fit_ap_optical_current", "fit_ap_resource_current", "switch_lldp_current", "switch_port_current"}
    if domain in _FORMAL_QUICK_PING_SCHEMA:
        names.add(_FORMAL_QUICK_PING_SCHEMA[domain][0])
    if domain in _FORMAL_SYSLOG_SCHEMA:
        names |= {name for kind, name, _, _ in _FORMAL_SYSLOG_SCHEMA[domain] if kind == "table"}
    if domain == "history":
        names |= {"heartbeat_facts", "fit_ap_resource_facts", "switch_port_facts"}
    return names


def _validate(db: sqlite3.Connection, site_id: int, domain: str) -> None:
    if (
        db.execute("SELECT site_id,domain,version FROM site_meta LIMIT 2").fetchall() != [(site_id, domain, _SCHEMA_VERSION)]
        or db.execute("PRAGMA journal_mode").fetchone() != ("delete",)
        or db.execute("PRAGMA quick_check").fetchall() != [("ok",)]
        or db.execute("PRAGMA foreign_key_check").fetchone() is not None
        or db.execute("SELECT 1 FROM sqlite_schema WHERE type IN ('trigger','view') LIMIT 1").fetchone()
    ):
        raise ValueError("collector source registration requires a verified closed V2 store")
    tables = {row[0] for row in db.execute("SELECT name FROM sqlite_schema WHERE type='table'")}
    if tables - {"sqlite_sequence"} != _expected_tables(domain):
        raise ValueError("collector source registration found an unexpected store table")


def _empty(db: sqlite3.Connection, table: str) -> None:
    if not re.fullmatch("[a-z_][a-z0-9_]*", table):
        raise ValueError("unexpected table")
    if db.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone():
        raise ValueError("collector source registration requires an unused site")


def require_unused_peer_stores(directory: Path, site_id: int) -> None:
    """Only under caller-held native read-share pins; no old business history."""
    for domain in ("dynamic", "tasks", "history"):
        path = directory / (domain + ".sqlite3")
        _no_live_journals(path)
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA query_only=ON")
            db.execute("PRAGMA foreign_keys=ON")
            _validate(db, site_id, domain)
            for table in _expected_tables(domain) - {"site_meta"}:
                _empty(db, table)
            if db.execute("SELECT 1 FROM sqlite_schema WHERE name='sqlite_sequence'").fetchone():
                _empty(db, "sqlite_sequence")


def register_first_collector_source(
    directory: Path, site_id: int, request: FirstCollectorSource, *,
    confirm: Callable[[SourceDeviceReview], bool], before_commit: Callable[[], None],
) -> tuple[int, int]:
    """One atomic first-source registration; caller owns exact native pins."""
    if type(request) is not FirstCollectorSource:
        raise ValueError("explicit first collector source required")
    path = directory / "static.sqlite3"
    _no_live_journals(path)
    with closing(sqlite3.connect(path.as_uri() + "?mode=rw", uri=True, isolation_level=None, timeout=0)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA synchronous=FULL")
        db.execute("BEGIN IMMEDIATE")
        try:
            _validate(db, site_id, "static")
            for table in (*_SOURCE_TABLES, "devices", "management_addresses"):
                ddl = re.search(rf"CREATE TABLE {table} \(.*?\) STRICT(?:, WITHOUT ROWID)?;", _STORES["static"], re.S)
                row = db.execute("SELECT sql FROM sqlite_schema WHERE type='table' AND name=?", (table,)).fetchone()
                if ddl is None or row is None or re.sub(r"\s+", " ", ddl[0][:-1]) != re.sub(r"\s+", " ", row[0]):
                    raise ValueError("collector source Static schema differs from final V2 foundation")
            for table in _SOURCE_TABLES:
                _empty(db, table)
            if db.execute("SELECT 1 FROM sqlite_sequence WHERE name='sources'").fetchone():
                raise ValueError("source identity was already allocated")
            row = db.execute(
                "SELECT name,kind FROM devices WHERE device_id=? AND retired=0", (request.device_id,),
            ).fetchone()
            if row is None:
                raise ValueError("collector binding device is absent or retired")
            addresses = db.execute(
                "SELECT address_id,role,address FROM management_addresses WHERE device_id=? ORDER BY address_id LIMIT 65",
                (request.device_id,),
            ).fetchall()
            if len(addresses) > 64:
                raise ValueError("collector target review exceeds bounded address inventory")
            if confirm(SourceDeviceReview(row[0], row[1], tuple(addresses))) is not True:
                raise PermissionError("explicit operator source registration confirmation required")
            before_commit()
            source = require_id(db.execute("INSERT INTO sources(name) VALUES (?)", (request.source_name,)).lastrowid)
            db.execute("INSERT INTO source_generations VALUES (?,1)", (source,))
            db.execute("INSERT INTO source_device_bindings VALUES (?,1,?,?)",
                       (source, request.local_device_id, request.device_id))
            if db.execute("PRAGMA foreign_key_check").fetchone() is not None:
                raise ValueError("source registration foreign key mismatch")
            db.execute("COMMIT")
        except BaseException:
            if db.in_transaction:
                db.execute("ROLLBACK")
            raise
    _no_live_journals(path)
    # Independent SQLite cold readback; never repair or retry an ambiguous commit.
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("PRAGMA query_only=ON")
        if (
            db.execute("SELECT source_id,name FROM sources").fetchall() != [(source, request.source_name)]
            or db.execute("SELECT source_id,generation_id FROM source_generations").fetchall() != [(source, 1)]
            or db.execute("SELECT source_id,generation_id,local_device_id,device_id FROM source_device_bindings").fetchall()
            != [(source, 1, request.local_device_id, request.device_id)]
        ):
            raise ValueError("collector source registration cold verification unconfirmed")
    return source, 1
