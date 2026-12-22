"""Bounded formal Syslog Facts transactions under independently pinned stores."""

from contextlib import closing
from ipaddress import ip_address
import sqlite3

from netconsole.core.v2_integer_identity import require_id
from netconsole.repositories.v2_integer_foundation import _verify_formal_syslog_schema
from netconsole.repositories.v2_persistent_catalog import _no_live_journals

_MAX_BATCH = 64
_SELECT = (
    "SELECT * FROM syslog_facts INDEXED BY syslog_facts_segment "
    "WHERE session_id=? AND raw_stream_id=? AND segment_id=? ORDER BY sequence LIMIT ?"
)
_INSERT = "INSERT INTO syslog_facts VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)"


def _check_scope(base: tuple[tuple, ...]) -> tuple[int, int, int, int]:
    if type(base) is not tuple or not 1 <= len(base) <= _MAX_BATCH:
        raise ValueError("Syslog Facts requires a bounded verified segment")
    session, stream, first, run, segment = base[0][:5]
    for value in (session, stream, first, run, segment):
        require_id(value)
    for i, row in enumerate(base):
        if len(row) != 19 or row[:5] != (session, stream, first + i, run, segment):
            raise ValueError("Syslog Facts rows disagree with the approved segment scope")
    return session, stream, segment, _MAX_BATCH + 1


def _read_exact(db, key, base, *, required: bool) -> tuple[tuple, ...]:
    rows = tuple(db.execute(_SELECT, key))
    if rows or required:
        if tuple(row[:-3] for row in rows) != base:
            raise ValueError("Syslog History differs from the exact approved Raw receipt projection")
        for row in rows:
            device, address, state = row[-3:]
            if state == "MAPPED":
                require_id(device)
                require_id(address)
            elif state not in ("UNMAPPED", "AMBIGUOUS") or device is not None or address is not None:
                raise ValueError("Syslog History contains invalid saved source mapping")
    return rows


def _map_approved_static(site, base) -> tuple[tuple, ...]:
    by_ip = {}
    result = []
    with closing(site._open("static")) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        _verify_formal_syslog_schema(db, "static")
        for row in base:
            ip = str(ip_address(row[6]))
            if ip not in by_ip:
                candidates = db.execute(
                    """SELECT d.device_id, a.address_id
                       FROM management_addresses AS a INDEXED BY syslog_management_addr_lookup
                       JOIN devices AS d USING(device_id)
                       WHERE a.address=? AND d.retired=0 LIMIT 2""",
                    (ip,),
                ).fetchall()
                if len(candidates) == 1:
                    device, address = candidates[0]
                    by_ip[ip] = (require_id(device), require_id(address), "MAPPED")
                else:
                    by_ip[ip] = (None, None, "AMBIGUOUS" if candidates else "UNMAPPED")
            result.append((*row, *by_ip[ip]))
    return tuple(result)


def _read_verified_syslog_facts(site, base: tuple[tuple, ...]) -> tuple[tuple, ...]:
    key = _check_scope(base)
    with closing(site._open("history")) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        _verify_formal_syslog_schema(db, "history")
        return _read_exact(db, key, base, required=True)


def _publish_verified_syslog_facts(site, history, base: tuple[tuple, ...]) -> tuple[tuple, ...]:
    """Commit one verified segment, or return its exact prior immutable projection."""
    key = _check_scope(base)
    if not site.active() or history != site.directory / "history.sqlite3":
        raise ValueError("Syslog Facts History is outside the held site")
    _no_live_journals(history)
    with closing(sqlite3.connect(history.as_uri() + "?mode=rw", uri=True, isolation_level=None, timeout=0)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA synchronous=FULL")
        if db.execute("PRAGMA journal_mode").fetchone() != ("delete",):
            raise ValueError("Syslog Facts requires rollback-format History")
        db.execute("BEGIN IMMEDIATE")
        try:
            if db.execute("SELECT site_id,domain,version FROM site_meta LIMIT 2").fetchall() != [
                (site.site_id, "history", 3),
            ]:
                raise ValueError("Syslog Facts History identity mismatch")
            _verify_formal_syslog_schema(db, "history")
            rows = _read_exact(db, key, base, required=False)
            if not rows:
                rows = _map_approved_static(site, base)
                db.executemany(_INSERT, rows)
            db.execute("COMMIT")
        except BaseException:
            if db.in_transaction:
                db.execute("ROLLBACK")
            raise
    if _read_verified_syslog_facts(site, base) != rows:
        raise ValueError("Syslog Facts cold History readback did not verify")
    return rows


def read_native_syslog_listener_settings(site) -> tuple[str, int, bool, bool]:
    """Read one saved configuration using an already verified Static lease."""
    with closing(site._open("static")) as db:
        _verify_formal_syslog_schema(db, "static")
        rows = db.execute(
            "SELECT bind_address,port,tcp_enabled,udp_enabled FROM syslog_settings WHERE site_id=? LIMIT 2",
            (site.site_id,),
        ).fetchall()
    if len(rows) != 1:
        raise ValueError("explicit saved Syslog listener configuration is required")
    address, port, tcp, udp = rows[0]
    if type(tcp) is not int or type(udp) is not int or tcp not in (0, 1) or udp not in (0, 1):
        raise ValueError("invalid saved Syslog protocol flags")
    return address, port, bool(tcp), bool(udp)


def require_unused_native_syslog_scope(site, run_id: int, session_id: int, raw_stream_id: int) -> None:
    """Read-only disjointness check before publishing an independent run grant."""
    with closing(site._open("history")) as db:
        _verify_formal_syslog_schema(db, "history")
        if db.execute(
            "SELECT 1 FROM syslog_facts WHERE run_id=? OR session_id=? OR raw_stream_id=? LIMIT 1",
            (require_id(run_id), require_id(session_id), require_id(raw_stream_id)),
        ).fetchone() is not None:
            raise ValueError("Syslog run/session/Raw stream already contain History")
