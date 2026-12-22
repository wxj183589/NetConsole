"""Atomic saved Syslog configuration change within a caller-owned stopped-site lease."""
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
import re
import sqlite3

from netconsole.core.v2_integer_identity import require_id
from netconsole.repositories.v2_integer_foundation import _STORES, _verify_formal_syslog_schema
from netconsole.repositories.v2_persistent_catalog import _no_live_journals
from netconsole.repositories.v2_persistent_collector_source import _validate
from netconsole.services.local_network_services.syslog_listener_config import SyslogListenerConfig


def _read(db: sqlite3.Connection, site_id: int) -> SyslogListenerConfig | None:
    _validate(db, site_id, "static")
    _verify_formal_syslog_schema(db, "static")
    ddl = re.search(r"CREATE TABLE syslog_settings \(.*?\) STRICT;", _STORES["static"], re.S)
    row = db.execute("SELECT sql FROM sqlite_schema WHERE type='table' AND name='syslog_settings'").fetchone()
    if ddl is None or row is None or re.sub(r"\s+", " ", ddl[0][:-1]) != re.sub(r"\s+", " ", row[0]):
        raise ValueError("saved Syslog settings schema differs from V2 foundation")
    rows = db.execute("SELECT site_id,bind_address,port,tcp_enabled,udp_enabled FROM syslog_settings LIMIT 2").fetchall()
    if not rows:
        return None
    if len(rows) != 1 or rows[0][0] != site_id or any(
        type(flag) is not int or flag not in (0, 1) for flag in rows[0][3:]
    ):
        raise ValueError("saved Syslog settings belong to a different or invalid site")
    _, address, port, tcp, udp = rows[0]
    return SyslogListenerConfig(address, port, bool(tcp), bool(udp))


def save_stopped_syslog_settings(
    directory: Path, site_id: int, settings: SyslogListenerConfig, *,
    confirm: Callable[[SyslogListenerConfig | None], bool], before_commit: Callable[[], None],
) -> SyslogListenerConfig:
    """One explicit Static transaction; caller holds native root/site/guard and store pins."""
    require_id(site_id)
    if type(settings) is not SyslogListenerConfig:
        raise ValueError("explicit saved Syslog configuration required")
    path = directory / "static.sqlite3"
    _no_live_journals(path)
    with closing(sqlite3.connect(path.as_uri() + "?mode=rw", uri=True, isolation_level=None, timeout=0)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA synchronous=FULL")
        db.execute("BEGIN IMMEDIATE")
        try:
            old = _read(db, site_id)
            if confirm(old) is not True:
                raise PermissionError("explicit stopped-site Syslog settings confirmation required")
            before_commit()
            if old != settings:
                db.execute(
                    """INSERT INTO syslog_settings VALUES (?, ?, ?, ?, ?)
                       ON CONFLICT(site_id) DO UPDATE SET bind_address=excluded.bind_address,
                       port=excluded.port,tcp_enabled=excluded.tcp_enabled,udp_enabled=excluded.udp_enabled""",
                    (site_id, settings.address, settings.port, settings.tcp_enabled, settings.udp_enabled),
                )
            if _read(db, site_id) != settings:
                raise ValueError("saved Syslog settings transaction verification failed")
            db.execute("COMMIT")
        except BaseException:
            if db.in_transaction:
                db.execute("ROLLBACK")
            raise
    _no_live_journals(path)
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=0)) as cold:
        cold.execute("PRAGMA trusted_schema=OFF")
        cold.execute("PRAGMA query_only=ON")
        cold.execute("PRAGMA foreign_keys=ON")
        if _read(cold, site_id) != settings:
            raise ValueError("saved Syslog settings cold readback unconfirmed")
    return settings
