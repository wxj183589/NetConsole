"""Bounded formal Syslog Facts transactions under independently pinned stores."""

from contextlib import ExitStack, closing
from ipaddress import ip_address
import sqlite3
import re

from netconsole.core.v2_integer_identity import require_id
from netconsole.repositories.v2_integer_foundation import (
    _SYSLOG_SITE_RANGE_DDL, _SYSLOG_HISTORY_RANGE_DDL, _SYSLOG_UNASSOCIATED_RANGE_DDL,
    _syslog_reporter_role_schema_present, _verify_collection_schema, _verify_formal_syslog_schema,
)
from netconsole.repositories.v2_persistent_catalog import _no_live_journals
from netconsole.repositories.v2_persistent_management_address import active_management_address_filter
from netconsole.services.local_network_services.syslog_facts_parser import (
    VerifiedSyslogBase, historical_syslog_fact, matches_verified_syslog_fact,
)

_MAX_BATCH = 64
NATIVE_SYSLOG_FACTS_GROUP = 4
_SELECT = (
    "SELECT * FROM syslog_facts INDEXED BY syslog_facts_segment "
    "WHERE session_id=? AND raw_stream_id=? AND segment_id=? ORDER BY sequence LIMIT ?"
)
_INSERT = "INSERT INTO syslog_facts VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)"


def _check_scope(base: tuple[tuple, ...]) -> tuple[int, int, int, int]:
    if type(base) not in (tuple, VerifiedSyslogBase) or not 1 <= len(base) <= _MAX_BATCH:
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
            if len(rows) != len(base):
                raise ValueError("Syslog History differs from the exact approved Raw receipt projection")
            projected = tuple((*expected, *row[-3:]) for row, expected in zip(rows, base, strict=True))
            payloads = base.payloads if type(base) is VerifiedSyslogBase else (None,) * len(base)
            if any(not matches_verified_syslog_fact(row, expected, verified_payload=payload)
                   for row, expected, payload in zip(rows, projected, payloads, strict=True)):
                raise ValueError("Syslog History differs from the exact approved Raw receipt projection")
            rows = tuple(historical_syslog_fact(row, expected, verified_payload=payload)
                         for row, expected, payload in zip(rows, projected, payloads, strict=True))
        for row in rows:
            device, address, state = row[-3:]
            if state == "MAPPED":
                require_id(device)
                require_id(address)
            elif state not in ("UNMAPPED", "AMBIGUOUS") or device is not None or address is not None:
                raise ValueError("Syslog History contains invalid saved source mapping")
    return rows


def _map_approved_static(base, db, *, reporter_sequences):
    by_ip = {}
    rows, reporter_roles = [], []
    active = active_management_address_filter(db)
    for row in base:
        ip = str(ip_address(row[6]))
        if ip not in by_ip:
            candidates = db.execute(
                f"""SELECT d.device_id, a.address_id, a.role
                   FROM management_addresses AS a INDEXED BY syslog_management_addr_lookup
                   JOIN devices AS d USING(device_id)
                   WHERE a.address=? AND d.retired=0{active} LIMIT 2""",
                (ip,),
            ).fetchall()
            if len(candidates) == 1:
                historical = active and db.execute(
                    """SELECT 1 FROM management_addresses AS a INDEXED BY syslog_management_addr_lookup
                       JOIN management_address_periods AS p ON p.address_id=a.address_id
                       WHERE a.address=? AND p.closed_at_ns IS NOT NULL LIMIT 1""",
                    (ip,),
                ).fetchone()
                if historical:
                    by_ip[ip] = (None, None, "AMBIGUOUS", None)
                else:
                    device, address, role = candidates[0]
                    by_ip[ip] = (require_id(device), require_id(address), "MAPPED", role)
            else:
                by_ip[ip] = (None, None, "AMBIGUOUS" if candidates else "UNMAPPED", None)
        device, address, mapping, role = by_ip[ip]
        rows.append((*row, device, address, mapping))
        if mapping == "MAPPED" and row[2] in reporter_sequences:
            reporter_roles.append((*row[:3], device, address, row[11], role))
    return tuple(rows), reporter_roles


def _read_reporter_roles(db, rows):
    roles = {}
    for row in rows:
        stored = db.execute(
            """SELECT device_id,address_id,receipt_sha256,role FROM syslog_reporter_roles
               WHERE session_id=? AND raw_stream_id=? AND sequence=?""", row[:3],
        ).fetchone()
        if stored is not None:
            if stored[:3] != (*row[-3:-1], row[11]) or row[-1] != "MAPPED" or stored[3] not in ("PRIMARY", "BACKUP"):
                raise ValueError("Syslog reporter role differs from the verified native Fact")
            roles[row[:3]] = stored[3]
    return roles


def read_verified_native_syslog_reporter_roles(site, rows):
    """The caller supplies only already reconciled native WMESH Facts from one held site."""
    if not rows:
        return {}
    if not site.active() or len(rows) > 32:
        raise PermissionError("bounded Syslog reporter role History lease required")
    with site.transaction_guard(), closing(site._open("history")) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("BEGIN")
        roles = _read_reporter_roles(db, rows) if _syslog_reporter_role_schema_present(db) else {}
    if not site.active():
        raise PermissionError("Syslog reporter role History lease ended")
    return roles


def _read_verified_syslog_facts(site, base: tuple[tuple, ...], *, required=True) -> tuple[tuple, ...]:
    key = _check_scope(base)
    with closing(site._open("history")) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        _verify_formal_syslog_schema(db, "history")
        return _read_exact(db, key, base, required=required)


def _publish_verified_syslog_facts(site, history, base: tuple[tuple, ...], *, mapped_rows) -> tuple[tuple, ...]:
    """Commit one imported segment with independent source mapping evidence."""
    key = _check_scope(base)
    if type(mapped_rows) not in (tuple, VerifiedSyslogBase) or tuple(row[:-3] for row in mapped_rows) != base:
        raise ValueError("imported Syslog mapping differs from verified Raw projection")
    for row in mapped_rows:
        device, address, state = row[-3:]
        if state == "MAPPED":
            require_id(device)
            require_id(address)
        elif state not in {"UNMAPPED", "AMBIGUOUS"} or device is not None or address is not None:
            raise ValueError("invalid immutable imported Syslog mapping")
    return _commit_verified_syslog_fact_plans(site, history, ((key, base, mapped_rows, ()),))[0]


def _publish_verified_native_syslog_fact_group(site, history, bases: tuple[tuple[tuple, ...], ...], *,
                                               verify_capture_static, reporter_sequences):
    """Publish a small contiguous local group only; peer mappings remain single-segment."""
    if type(bases) is not tuple or not 1 <= len(bases) <= NATIVE_SYSLOG_FACTS_GROUP:
        raise ValueError("native Syslog Facts group outside bound")
    plans = []
    prior = None
    for base, sequences in zip(bases, reporter_sequences, strict=True):
        key = _check_scope(base)
        session, stream, first, run, segment = base[0][:5]
        if prior is not None and (session, stream, run, segment, first) != prior:
            raise ValueError("native Syslog Facts group must be contiguous in one run")
        prior = (session, stream, run, segment + 1, first + len(base))
        plans.append((key, base, None, sequences))
    return _commit_verified_syslog_fact_plans(site, history, tuple(plans), verify_capture_static=verify_capture_static)


def _commit_verified_syslog_fact_plans(site, history, plans, *, verify_capture_static=None):
    if not site.active() or history != site.directory / "history.sqlite3":
        raise ValueError("Syslog Facts History is outside the held site")
    _no_live_journals(history)
    committed = []
    expected_roles = []
    with closing(sqlite3.connect(history.as_uri() + "?mode=rw", uri=True, isolation_level=None, timeout=0)) as db, ExitStack() as held:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA foreign_keys=ON")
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
            static_db = None
            same_capture_static = False
            has_reporter_schema = verify_capture_static is not None and _syslog_reporter_role_schema_present(db)
            for key, base, mapped_rows, sequences in plans:
                rows = _read_exact(db, key, base, required=False)
                if not rows:
                    roles = []
                    if mapped_rows is not None:
                        rows = mapped_rows
                    else:
                        if static_db is None:
                            static_db = held.enter_context(closing(site._open("static")))
                            static_db.execute("PRAGMA trusted_schema=OFF")
                            static_db.execute("BEGIN")
                            # In rollback mode this read pins the same Static
                            # snapshot until digest and IP lookup are complete.
                            _verify_formal_syslog_schema(static_db, "static")
                            same_capture_static = verify_capture_static()
                        if same_capture_static:
                            rows, roles = _map_approved_static(
                                base, static_db, reporter_sequences=sequences if has_reporter_schema else (),
                            )
                        else:
                            rows = tuple((*row, None, None, "AMBIGUOUS") for row in base)
                    db.executemany(_INSERT, rows)
                    if roles:
                        db.executemany("INSERT INTO syslog_reporter_roles VALUES (?,?,?,?,?,?,?)", roles)
                        by_key = {row[:3]: row for row in rows}
                        expected_roles.extend((by_key[role[:3]], role[-1]) for role in roles)
                elif mapped_rows is not None and rows != mapped_rows:
                    raise ValueError("imported Syslog saved mapping changed")
                committed.append(rows)
            if not site.active():
                raise ValueError("Syslog Facts held site ended before commit")
            db.execute("COMMIT")
        except BaseException:
            if db.in_transaction:
                db.execute("ROLLBACK")
            raise
    # Independently reopen History once, verify every exact immutable row.
    with closing(site._open("history")) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        _verify_formal_syslog_schema(db, "history")
        for (key, base, _, _), rows in zip(plans, committed, strict=True):
            if _read_exact(db, key, base, required=True) != rows:
                raise ValueError("Syslog Facts cold History readback did not verify")
        if expected_roles:
            actual = _read_reporter_roles(db, [row for row, _ in expected_roles])
            if actual != {row[:3]: role for row, role in expected_roles}:
                raise ValueError("Syslog reporter role cold History readback did not verify")
    return tuple(committed)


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


def read_native_syslog_high_water(site) -> int:
    """Read the maximum committed native run/session/stream ID in the leased History index."""
    if not site.active():
        raise PermissionError("syslog History lease ended")
    with closing(site._open("history")) as db:
        _verify_formal_syslog_schema(db, "history")
        values = db.execute("SELECT COALESCE(MAX(run_id),0),COALESCE(MAX(session_id),0),COALESCE(MAX(raw_stream_id),0) FROM syslog_facts").fetchone()
    if not site.active() or values is None or any(type(value) is not int or value < 0 for value in values):
        raise ValueError("syslog History high-water evidence unavailable")
    return max(values)


def require_unused_native_syslog_scope(site, run_id: int, session_id: int, raw_stream_id: int) -> None:
    """Read-only disjointness check before publishing an independent run grant."""
    with closing(site._open("history")) as db:
        _verify_formal_syslog_schema(db, "history")
        if db.execute(
            "SELECT 1 FROM syslog_facts WHERE run_id=? OR session_id=? OR raw_stream_id=? LIMIT 1",
            (require_id(run_id), require_id(session_id), require_id(raw_stream_id)),
        ).fetchone() is not None:
            raise ValueError("Syslog run/session/Raw stream already contain History")


# A stopped copy grants reads of its manifest-bound committed History, not
# the original source's Raw witness or the current Static role. Syslog's
# schema records a mapped device/address and receive nanoseconds, not role,
# source/generation IDs, capture launch or persisted typed radio events.
_COPY_COLUMNS = (
    "session_id,raw_stream_id,sequence,run_id,segment_id,transport,source_ip,"
    "source_port,received_ns,raw_size,raw_sha256,receipt_sha256,parse_state,"
    "format,priority,message,reported_time_text,device_time_with_offset,device_id,address_id,mapping_state"
)
_COPY_MAPPED_IDENTITY = " FROM syslog_facts WHERE device_id=? AND address_id=? AND mapping_state='MAPPED'"
_COPY_SCOPE = _COPY_MAPPED_IDENTITY + " AND received_ns>=? AND received_ns<?"


_COPY_UNASSOCIATED_IDENTITY = (
    " FROM syslog_facts WHERE source_ip=? AND mapping_state=? AND device_id IS NULL AND address_id IS NULL"
)
_COPY_UNASSOCIATED_SCOPE = _COPY_UNASSOCIATED_IDENTITY + " AND received_ns>=? AND received_ns<?"


# Select the indexed segment locator or the peer import's exact host session
# before paging. The caller still verifies Raw and Tasks for selected bindings.
_COLLECTION_SEGMENT_SCOPE = """ AND (
    EXISTS (SELECT 1 FROM collection_history_index AS h
            WHERE h.operation='SYSLOG' AND h.raw_locator=
                'syslog/run-'||syslog_facts.run_id||'-session-'||syslog_facts.session_id
                ||'-stream-'||syslog_facts.raw_stream_id||'/'||syslog_facts.segment_id||'.raw')
    OR (syslog_facts.run_id=syslog_facts.session_id
        AND syslog_facts.raw_stream_id=syslog_facts.session_id AND syslog_facts.segment_id=1
        AND EXISTS (SELECT 1 FROM collection_history_index AS h
                    WHERE h.session_id=syslog_facts.session_id AND h.operation='SYSLOG'
                      AND h.raw_locator GLOB 'machine-transfer/*'))
)"""


def read_stopped_copy_syslog_facts(site, *, device_id, address_id, received_from_ns,
                                  received_before_ns, after=None, limit=32, max_work=None,
                                  run_id=None, session_id=None, transport="", keyword=""):
    """One bounded committed mapped page; never reconstruct identities or read Raw."""
    require_id(device_id)
    require_id(address_id)
    return _read_copy_syslog_scoped(
        site, _COPY_SCOPE, (device_id, address_id),
        lambda row: row[-3:] == (device_id, address_id, "MAPPED"),
        received_from_ns, received_before_ns, after, limit, max_work=max_work,
        run_id=run_id, session_id=session_id,
        transport=transport, keyword=keyword,
    )


def read_stopped_copy_unassociated_syslog_facts(site, *, source_ip, mapping_state,
                                                received_from_ns, received_before_ns, after=None, limit=32, max_work=None,
                                                require_collection_index=False):
    """Read exactly one observed source and persisted no-identity state from a whole-site copy."""
    if (type(source_ip) is not str or "%" in source_ip or str(ip_address(source_ip)) != source_ip
            or mapping_state not in ("UNMAPPED", "AMBIGUOUS")):
        raise ValueError("exact copied Syslog source and unassociated state required")
    return _read_copy_syslog_scoped(
        site, _COPY_UNASSOCIATED_SCOPE, (source_ip, mapping_state),
        lambda row: row[6] == source_ip and row[-3:] == (None, None, mapping_state),
        received_from_ns, received_before_ns, after, limit, max_work=max_work,
        require_collection_index=require_collection_index,
    )


def _read_copy_syslog_scoped(site, scope, identity, matches, received_from_ns, received_before_ns, after, limit, *, max_work=None,
                              run_id=None, session_id=None, transport="", keyword="", require_collection_index=False):
    if (type(received_from_ns) is not int or type(received_before_ns) is not int
            or not 0 <= received_from_ns < received_before_ns <= (1 << 63) - 1
            or received_before_ns - received_from_ns > 31 * 86_400 * 10**9
            or type(limit) is not int or not 1 <= limit <= 64):
        raise ValueError("bounded copied Syslog time range required")
    if (type(transport) is not str or transport not in ("", "TCP", "UDP")
            or type(keyword) is not str or len(keyword)>128 or any(ord(char)<32 or ord(char)==127 for char in keyword)):
        raise ValueError("invalid exact Syslog Facts filter")
    mapped_scope = scope == _COPY_SCOPE
    if not mapped_scope and (transport or keyword):
        raise ValueError("Syslog Facts filters require exact mapped device and address")
    identity_scope = _COPY_MAPPED_IDENTITY if mapped_scope else _COPY_UNASSOCIATED_IDENTITY
    if require_collection_index:
        identity_scope += _COLLECTION_SEGMENT_SCOPE
    if run_id is not None:
        identity_scope += " AND run_id=?"
        identity = (*identity, require_id(run_id))
    if session_id is not None:
        identity_scope += " AND session_id=?"
        identity = (*identity, require_id(session_id))
    # Bind literal text to instr (not LIKE wildcards or regex); matching is
    # case-sensitive, against the already committed parsed message only.
    if transport:
        identity_scope += " AND transport=?"
        identity = (*identity,transport)
    if keyword:
        identity_scope += " AND instr(message,?)>0"
        identity = (*identity,keyword)
    scope = identity_scope + " AND received_ns>=? AND received_ns<?"
    params = (*identity, received_from_ns, received_before_ns)
    with closing(site._open("history")) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        _verify_formal_syslog_schema(db, "history")
        db.execute("BEGIN")
        if require_collection_index:
            _verify_collection_schema(db, "history")
        if max_work is not None:
            if type(max_work) is not int or not 1 <= max_work <= 10_000:
                raise ValueError("invalid bounded Syslog History work budget")
            callbacks = 0
            def check_progress():
                nonlocal callbacks
                callbacks += 1
                return int(callbacks > max_work or not site.active())
            db.set_progress_handler(check_progress, 1000)
        where = scope
        indexed_identity = None
        if mapped_scope:
            candidates = (("syslog_facts_mapped_history_range",_SYSLOG_HISTORY_RANGE_DDL),)
        else:
            # New/explicitly upgraded V2 sites seek the exact saved IP and
            # mapping state. Existing stores can still use a canonical site
            # index for time/id continuation, never auto-upgrade in a read.
            candidates = (("syslog_facts_unassociated_history_range",_SYSLOG_UNASSOCIATED_RANGE_DDL),
                          ("syslog_facts_site_history_range",_SYSLOG_SITE_RANGE_DDL))
        for name,ddl in candidates:
            index = db.execute("SELECT type,tbl_name,sql FROM sqlite_schema WHERE name=?",(name,)).fetchone()
            if index is not None:
                if (index[:2] != ("index","syslog_facts")
                        or " ".join((index[2] or "").split()) != " ".join(ddl.split())):
                    raise ValueError("Syslog History index differs from canonical V2 contract")
                source = "FROM syslog_facts INDEXED BY "+name
                indexed_identity = identity_scope.replace("FROM syslog_facts",source,1)
                where = scope.replace("FROM syslog_facts",source,1)
                break
        rows = []
        if after is not None:
            if (type(after) is not tuple or len(after) != 4
                    or type(after[0]) is not int or not received_from_ns <= after[0] < received_before_ns):
                raise PermissionError("copied Syslog cursor outside selected scope")
            for value in after[1:]:
                require_id(value)
            if db.execute("SELECT 1" + where +
                          " AND (received_ns,session_id,raw_stream_id,sequence)=(?,?,?,?) LIMIT 2",
                          (*params, *after)).fetchall() != [(1,)]:
                raise PermissionError("copied Syslog cursor is not a committed selected observation")
            if indexed_identity is not None:
                # A combined range/tuple predicate seeks only the receive-time
                # prefix on SQLite's composite index. For equal-ns groups it
                # rescans all previously delivered integer identities. Seek
                # the same-ns suffix directly then fill from later timestamps.
                rows = db.execute(
                    "SELECT " + _COPY_COLUMNS + indexed_identity
                    + " AND received_ns=? AND (session_id,raw_stream_id,sequence)>(?,?,?)"
                    + " ORDER BY session_id,raw_stream_id,sequence LIMIT ?",
                    (*identity, *after, limit + 1),
                ).fetchall()
                where = indexed_identity + " AND received_ns>? AND received_ns<?"
                params = (*identity, after[0], received_before_ns)
            else:
                # Old read-only copies without a canonical optional index
                # retain the existing bounded path.
                where += " AND (received_ns,session_id,raw_stream_id,sequence)>(?,?,?,?)"
                params = (*identity, after[0], received_before_ns, *after)
        remaining = limit + 1 - len(rows)
        if remaining:
            rows.extend(db.execute(
                "SELECT " + _COPY_COLUMNS + where +
                " ORDER BY received_ns,session_id,raw_stream_id,sequence LIMIT ?", (*params, remaining),
            ))
        for row in rows:
            for value in row[:5]:
                require_id(value)
            if (not matches(row)
                    or transport and row[5]!=transport
                    or keyword and (not isinstance(row[15],str) or keyword not in row[15])
                    or not received_from_ns <= row[8] < received_before_ns
                    or row[5] not in {"TCP", "UDP"} or str(ip_address(row[6])) != row[6]
                    or not 1 <= row[7] <= 65535 or row[9] < 0
                    or any(re.fullmatch("[a-f0-9]{64}", value) is None for value in row[10:12])):
                raise ValueError("copied Syslog Fact differs from selected committed scope")
        if not site.active():
            raise ValueError("stopped copy lease ended")
        return tuple(rows[:limit]), len(rows) > limit


def read_site_syslog_export_keys(site, *, received_from_ns, received_before_ns, after=None, limit=64,
                                 require_collection_index=False):
    """Site-scoped committed receipt-time keys for explicitly whole-site export.

    There is no global receive-time index on older native stores. Limit SQLite
    VM work; fail closed instead of advertising a truncated or unbounded scan.
    """
    if (not site.active() or "history" not in site.domains
            or type(received_from_ns) is not int or type(received_before_ns) is not int
            or not 0 <= received_from_ns < received_before_ns <= (1 << 63)-1
            or received_before_ns - received_from_ns > 31*86_400*10**9
            or type(limit) is not int or not 1 <= limit <= 64):
        raise ValueError("bounded native site Syslog export range required")
    with closing(site._open("history")) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        _verify_formal_syslog_schema(db, "history")
        db.execute("BEGIN")
        if require_collection_index:
            _verify_collection_schema(db, "history")
        segment_scope = _COLLECTION_SEGMENT_SCOPE if require_collection_index else ""
        work = 0
        def progress():
            nonlocal work
            work += 1
            return int(work > 4000 or not site.active())
        db.set_progress_handler(progress, 1000)
        index = db.execute("SELECT type,tbl_name,sql FROM sqlite_schema WHERE name='syslog_facts_site_history_range'").fetchone()
        if index is not None and (index[:2] != ("index","syslog_facts")
                or " ".join((index[2] or "").split()) != " ".join(_SYSLOG_SITE_RANGE_DDL.split())):
            raise ValueError("site Syslog History receive-time index differs from canonical V2 contract")
        source = (" FROM syslog_facts INDEXED BY syslog_facts_site_history_range" if index is not None
                  else " FROM syslog_facts")
        columns = "SELECT received_ns,session_id,raw_stream_id,sequence,run_id,segment_id"
        rows = []
        if after is not None:
            if (type(after) is not tuple or len(after) != 4 or type(after[0]) is not int
                    or not received_from_ns <= after[0] < received_before_ns):
                raise ValueError("invalid site Syslog export cursor")
            for value in after[1:]:
                require_id(value)
            if db.execute("SELECT 1" + source + " WHERE (received_ns,session_id,raw_stream_id,sequence)=(?,?,?,?)"
                          + segment_scope + " LIMIT 2",
                          after).fetchall() != [(1,)]:
                raise PermissionError("site Syslog export cursor is not committed")
            # Seek the equal-nanosecond suffix directly on the composite
            # index, then fill the page from later timestamps. This avoids
            # rescanning long timestamp ties on every continuation.
            rows = db.execute(columns+source+" WHERE received_ns=? AND (session_id,raw_stream_id,sequence)>(?,?,?)"
                              + segment_scope + " ORDER BY session_id,raw_stream_id,sequence LIMIT ?",
                              (*after,limit+1)).fetchall()
            start, comparison = after[0], ">"
        else:
            start, comparison = received_from_ns, ">="
        remaining = limit+1-len(rows)
        if remaining:
            rows.extend(db.execute(columns+source+f" WHERE received_ns{comparison}? AND received_ns<?"
                                   + segment_scope + " ORDER BY received_ns,session_id,raw_stream_id,sequence LIMIT ?",
                                   (start,received_before_ns,remaining)).fetchall())
        for row in rows:
            if type(row[0]) is not int or not received_from_ns <= row[0] < received_before_ns:
                raise ValueError("site Syslog export received time differs")
            for value in row[1:]:
                require_id(value)
        if not site.active():
            raise PermissionError("site Syslog export lease ended")
        return tuple(rows[:limit]), len(rows)>limit


def read_syslog_export_segment_keys(site, *, run_id, session_id, raw_stream_id, segment_id):
    """Get the complete bounded Facts key set and saved receipt for one segment."""
    require_id(run_id)
    with closing(site._open("history")) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        _verify_formal_syslog_schema(db, "history")
        rows = db.execute(
            "SELECT received_ns,session_id,raw_stream_id,sequence,run_id,segment_id,receipt_sha256 "
            "FROM syslog_facts INDEXED BY syslog_facts_segment "
            "WHERE session_id=? AND raw_stream_id=? AND segment_id=? ORDER BY sequence LIMIT ?",
            (require_id(session_id), require_id(raw_stream_id), require_id(segment_id), _MAX_BATCH + 1),
        ).fetchall()
    if not site.active():
        raise PermissionError("Syslog export lease ended")
    if not 1 <= len(rows) <= _MAX_BATCH:
        raise ValueError("Syslog export segment Facts count is outside the supported bound")
    digest = rows[0][-1]
    if any(row[4:] != (run_id, segment_id, digest) for row in rows):
        raise ValueError("Syslog export segment Facts disagree on their scope or receipt")
    return tuple(row[:-1] for row in rows), digest
