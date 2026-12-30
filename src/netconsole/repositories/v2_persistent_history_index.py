"""Bounded committed-only V2 History metadata lookup; no Raw/Static inference."""

from contextlib import closing
from dataclasses import dataclass
from ipaddress import ip_address

from netconsole.core.v2_history_index_scope import (
    HistoryIndexCursor, HistoryIndexSelection, _history_timestamp_parts, history_epoch_millis,
    require_history_index_window,
)
from netconsole.core.v2_integer_identity import require_id
from netconsole.repositories.v2_integer_foundation import (
    _AC_MESH_HISTORY_RANGE_DDL, _AC_MESH_LINK_DDL, _COLLECTION_HISTORY_LOOKUP_DDL,
    _HEARTBEAT_HISTORY_RANGE_DDL, _HISTORY_RECEIVED_MS, _MR_MESH_HISTORY_RANGE_DDL,
    _MR_MESH_LINK_DDL, _QUICK_PING_HISTORY_RANGE_DDL, _verify_collection_schema,
    _verify_formal_heartbeat_schema, _verify_formal_quick_ping_schema,
)
from netconsole.repositories.v2_persistent_management_address import (
    management_address_has_role, management_address_period_schema_present,
)

_MAX_PAGE = 100
_ADDRESS_ROLES = ("PRIMARY", "BACKUP")
# Only these two compile-time schemas can construct SQL identifiers.
_KINDS = {
    "QUICK_PING": ("quick_ping_facts", "quick_ping_history_range", _QUICK_PING_HISTORY_RANGE_DDL,
                   "session_id", "probe_sequence", "task_id", "launch_id"),
    "HEARTBEAT": ("heartbeat_facts", "heartbeat_history_range", _HEARTBEAT_HISTORY_RANGE_DDL,
                  "run_id", "sequence", "NULL", "NULL"),
}
_MESH_KINDS = {
    "AC_MESH_LINK": ("ac_mesh_link_observations", "ac_mesh_link_history_range", _AC_MESH_LINK_DDL,
                     _AC_MESH_HISTORY_RANGE_DDL, "ac_id"),
    "MR_MESH_LINK": ("mr_mesh_link_observations", "mr_mesh_link_history_range", _MR_MESH_LINK_DDL,
                     _MR_MESH_HISTORY_RANGE_DDL, "device_id"),
}


class HistoryIndexUnavailable(ValueError):
    """Requested exact index/time representation is not available."""


class HistoryIndexCursorInvalid(ValueError):
    """A requested cursor does not identify committed metadata in this scope."""


@dataclass(frozen=True, slots=True)
class MeshHistoryIndexSelection:
    operation: str
    device_id: int
    address_id: int
    role: str
    source_id: int
    generation_id: int
    received_from_ns: int
    received_before_ns: int

    def __post_init__(self):
        for value in (self.device_id, self.address_id, self.source_id, self.generation_id):
            require_id(value)
        if (
            self.operation not in _MESH_KINDS or self.role not in {"PRIMARY", "BACKUP"}
            or type(self.received_from_ns) is not int or type(self.received_before_ns) is not int
            or not 0 <= self.received_from_ns < self.received_before_ns
            or self.received_before_ns - self.received_from_ns > 31 * 86_400 * 1_000_000_000
        ):
            raise ValueError("exact bounded integer Mesh History scope required")


@dataclass(frozen=True, slots=True)
class MeshHistoryIndexCursor:
    received_ns: int
    task_id: int

    def validate(self, selection: MeshHistoryIndexSelection) -> None:
        require_id(self.task_id)
        if not type(self.received_ns) is int or not selection.received_from_ns <= self.received_ns < selection.received_before_ns:
            raise ValueError("Mesh History cursor outside exact selected range")


@dataclass(frozen=True, slots=True)
class MeshHistoryIndexItem:
    task_id: int
    session_id: int
    site_id: int
    operation: str
    source_id: int
    generation_id: int
    device_id: int
    address_id: int
    role: str
    received_ns: int
    sequence: int
    fact_count: int
    raw_receipt_sha256: str
    raw_file_id: str
    receipt_file_id: str
    raw_locator: str

    def cursor(self) -> MeshHistoryIndexCursor:
        return MeshHistoryIndexCursor(self.received_ns, self.task_id)


@dataclass(frozen=True, slots=True)
class HistoryIndexItem:
    collection_id: int
    sequence: int
    site_id: int
    source_id: int
    generation_id: int
    device_id: int
    address_id: int
    role: str
    received_at: str
    received_utc: str
    task_id: int | None
    capture_launch_id: str | None

    def cursor(self) -> HistoryIndexCursor:
        return HistoryIndexCursor(self.received_utc, self.collection_id, self.sequence)


def _verify_index(db, kind):
    table, index, ddl, *_ = _KINDS[kind]
    try:
        if kind == "QUICK_PING":
            _verify_formal_quick_ping_schema(db, "history")
        else:
            _verify_formal_heartbeat_schema(db)
    except ValueError:
        raise HistoryIndexUnavailable("formal History metadata schema is not provisioned") from None
    row = db.execute("SELECT type,tbl_name,sql FROM sqlite_schema WHERE name=?", (index,)).fetchone()
    if row is None or row[:2] != ("index", table) or " ".join((row[2] or "").split()) != " ".join(ddl.split()):
        raise HistoryIndexUnavailable("exact History metadata index is not provisioned")


def _item_from_row(row):
    if type(row[9]) is not int:
        raise ValueError("committed History UTC index differs from original timestamp")
    epoch, utc = _history_timestamp_parts(row[8])
    if epoch != row[9]:
        raise ValueError("committed History UTC index differs from original timestamp")
    return HistoryIndexItem(*row[:9], utc, *row[10:])


def _validate_item(row, site_id, selection):
    item = _item_from_row(row)
    for value in (item.collection_id, item.site_id, item.source_id, item.generation_id,
                  item.device_id, item.address_id):
        require_id(value)
    if item.task_id is not None:
        require_id(item.task_id)
    item.cursor().validate(selection)
    if (
        item.site_id != site_id or (item.device_id, item.address_id, item.role)
        != (selection.device_id, selection.address_id, selection.role)
        or (selection.kind == "QUICK_PING" and (
            item.task_id is None or type(item.capture_launch_id) is not str
            or len(item.capture_launch_id) != 32 or any(c not in "0123456789abcdef" for c in item.capture_launch_id)
        ))
    ):
        raise ValueError("committed History metadata differs from approved target or time")
    return item


def _read_page(db, site_id, selection, after, limit):
    table, index, _ddl, key, seq, task, launch = _KINDS[selection.kind]
    columns = (f"{key},{seq},site_id,source_id,generation_id,device_id,address_id,role,"
               f"received_at,{_HISTORY_RECEIVED_MS},{task},{launch}")
    source = f"FROM {table} INDEXED BY {index} WHERE device_id=? AND address_id=? AND role=?"
    args = (selection.device_id, selection.address_id, selection.role)
    if selection.collection_id is not None:
        source += f" AND {key}=?"
        args += (selection.collection_id,)
    # No silent omission of timestamps SQLite cannot normalize for this target.
    if db.execute(f"SELECT 1 {source} AND {_HISTORY_RECEIVED_MS} IS NULL LIMIT 1", args).fetchone():
        raise HistoryIndexUnavailable("selected History has unindexable receive timestamps")
    start, end = (history_epoch_millis(value) for value in (selection.received_from, selection.received_before))
    comparison = ">="
    rows = []
    if after is not None:
        after.validate(selection)
        cursor = (history_epoch_millis(after.received_utc), after.collection_id, after.sequence)
        cursor_rows = db.execute(
            f"SELECT {columns} {source} AND ({_HISTORY_RECEIVED_MS},{key},{seq})=(?,?,?) LIMIT 2",
            (*args, *cursor),
        ).fetchall()
        try:
            # The expression key alone is not evidence that a persisted row
            # would have passed first-page validation. SQLite may normalize
            # unsupported timestamp text; an invalid capture identity must
            # not be skipped by fabricating a cursor for that key either.
            if len(cursor_rows) != 1 or _validate_item(cursor_rows[0], site_id, selection).cursor() != after:
                raise ValueError("History cursor differs from committed selected observation")
        except (TypeError, ValueError, OverflowError):
            raise HistoryIndexCursorInvalid("History cursor is not a committed selected observation") from None
        # SQLite's expression-index range search cannot directly seek the
        # trailing integer tuple under a timestamp range condition. For a
        # dense equal-time group, that can repeatedly scan the entire group
        # prefix. First seek the same-ms suffix with equality on the time
        # expression (no temporary sort), then fill from later milliseconds.
        rows = db.execute(
            f"SELECT {columns} {source} AND {_HISTORY_RECEIVED_MS}=? AND ({key},{seq})>(?,?)"
            f" ORDER BY {key},{seq} LIMIT ?", (*args, *cursor, limit + 1),
        ).fetchall()
        start, comparison = cursor[0], ">"
    remaining = limit + 1 - len(rows)
    if remaining:
        rows.extend(db.execute(
            f"SELECT {columns} {source} AND {_HISTORY_RECEIVED_MS}{comparison}? AND {_HISTORY_RECEIVED_MS}<?"
            f" ORDER BY {_HISTORY_RECEIVED_MS},{key},{seq} LIMIT ?", (*args, start, end, remaining),
        ).fetchall())
    items = tuple(_validate_item(row, site_id, selection) for row in rows)
    return items[:limit], len(items) > limit


def read_history_index(site, selection, *, after=None, limit=32):
    """One bounded immutable snapshot; no fallback scan or partial result."""
    if type(selection) is not HistoryIndexSelection or (after is not None and type(after) is not HistoryIndexCursor):
        raise ValueError("exact typed History scope required")
    if type(limit) is not int or not 1 <= limit <= _MAX_PAGE:
        raise ValueError("bounded History page required")
    # Existing runtime readers and writers use the same short transaction
    # gate. Acquire before opening the rollback-format file: a reader must
    # not mistake a concurrent authorized writer journal for corruption.
    with site.transaction_guard(), closing(site._open("history")) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("BEGIN")
        _verify_index(db, selection.kind)
        page = _read_page(db, site.site_id, selection, after, limit)
        if not site.active():
            raise HistoryIndexUnavailable("persistent History metadata lease ended during read")
        return page


@dataclass(frozen=True, slots=True)
class HistoryAddressChoice:
    address_id: int
    role: str
    address: str
    address_closed: bool


def read_history_device_addresses(site, *, kind, device_id, received_from, received_before, after=None, limit=32):
    """Enumerate committed address/role choices by seeking the existing observation index."""
    require_id(device_id)
    require_history_index_window(received_from, received_before)
    if kind not in _KINDS or type(limit) is not int or not 1 <= limit <= _MAX_PAGE:
        raise ValueError("bounded History address choice page required")
    if after is not None:
        require_id(after[0])
        if after[1] not in _ADDRESS_ROLES:
            raise HistoryIndexCursorInvalid("History address choice cursor has an invalid role")
    if not site.active() or not {"static", "history"}.issubset(site.domains):
        raise PermissionError("History address choices require pinned Static and History domains")

    # Static controls exact device membership, IP and closure. Each possible
    # role is a separate range seek, even when observations share an address ID.
    with site.transaction_guard(), closing(site._open("static")) as static, closing(site._open("history")) as history:
        static.execute("BEGIN")
        history.execute("PRAGMA trusted_schema=OFF")
        history.execute("BEGIN")
        if static.execute("SELECT 1 FROM devices WHERE device_id=?", (device_id,)).fetchone() is None:
            raise PermissionError("History address choice device is not registered in this site")
        _verify_index(history, kind)
        closed = "0"
        if management_address_period_schema_present(static):
            closed = ("EXISTS (SELECT 1 FROM management_address_periods p "
                      "WHERE p.address_id=a.address_id AND p.closed_at_ns IS NOT NULL)")
        rows = static.execute(
            f"SELECT a.address_id,a.role,a.address,{closed} FROM management_addresses a "
            "WHERE a.device_id=? AND a.address_id>=? ORDER BY a.address_id",
            (device_id, 1 if after is None else after[0]),
        )
        items = []
        cursor_found = after is None
        for address_id, current_role, address, address_closed in rows:
            if not cursor_found and address_id != after[0]:
                break
            for role in _ADDRESS_ROLES:
                is_cursor = (address_id, role) == after
                if not cursor_found and not is_cursor:
                    continue
                if not management_address_has_role(static, address_id, current_role, role):
                    continue
                selection = HistoryIndexSelection(kind, device_id, address_id, role, received_from, received_before)
                observations, _ = _read_page(history, site.site_id, selection, None, 1)
                if not observations:
                    continue
                if is_cursor:
                    cursor_found = True
                    continue
                if str(ip_address(address)) != address:
                    raise HistoryIndexUnavailable("registered History management address differs")
                items.append(HistoryAddressChoice(address_id, role, address, bool(address_closed)))
                if len(items) > limit:
                    break
            if len(items) > limit:
                break
        if not cursor_found:
            raise HistoryIndexCursorInvalid("History address choice cursor lacks committed evidence in scope")
        if not site.active():
            raise HistoryIndexUnavailable("persistent History metadata lease ended during address read")
        return tuple(items[:limit]), len(items) > limit


def _verify_mesh_index(db, selection):
    table, index, table_ddl, index_ddl, _id_column = _MESH_KINDS[selection.operation]
    _verify_collection_schema(db, "history")
    table_row = db.execute("SELECT type,tbl_name,sql FROM sqlite_schema WHERE name=?", (table,)).fetchone()
    index_row = db.execute("SELECT type,tbl_name,sql FROM sqlite_schema WHERE name=?", (index,)).fetchone()
    lookup_row = db.execute(
        "SELECT type,tbl_name,sql FROM sqlite_schema WHERE name='collection_history_target_time'",
    ).fetchone()
    if (
        table_row is None or table_row[:2] != ("table", table)
        or " ".join((table_row[2] or "").split()) != " ".join(table_ddl.split())
        or index_row is None or index_row[:2] != ("index", table)
        or " ".join((index_row[2] or "").split()) != " ".join(index_ddl.split())
        or lookup_row is None or lookup_row[:2] != ("index", "collection_history_index")
        or " ".join((lookup_row[2] or "").split()) != " ".join(_COLLECTION_HISTORY_LOOKUP_DDL.split())
    ):
        raise HistoryIndexUnavailable("exact Mesh History metadata indexes are not provisioned")


def read_mesh_history_index(site, selection, *, after=None, limit=32):
    """Read exact integer Mesh Facts with their committed Tasks/Raw binding."""
    if type(selection) is not MeshHistoryIndexSelection:
        raise ValueError("exact typed Mesh History selection required")
    if after is not None and type(after) is not MeshHistoryIndexCursor:
        raise ValueError("exact typed Mesh History cursor required")
    if type(limit) is not int or not 1 <= limit <= _MAX_PAGE:
        raise ValueError("bounded Mesh History page required")
    if not site.active() or not {"history", "tasks"}.issubset(site.domains):
        raise PermissionError("Mesh History requires pinned Tasks and History domains")
    if after is not None:
        after.validate(selection)
    table, index, _table_ddl, _index_ddl, id_column = _MESH_KINDS[selection.operation]
    observation = (
        f"SELECT session_id,MIN(sequence) AS sequence,MIN(received_ns) AS received_ns,"
        f"MAX(received_ns) AS max_received_ns,COUNT(*) AS observation_count,"
        f"COUNT(DISTINCT sequence) AS sequence_count,MIN({id_column}) AS min_device_id,"
        f"MAX({id_column}) AS max_device_id,MIN(address_id) AS min_address_id,"
        f"MAX(address_id) AS max_address_id,MIN(source_id) AS min_source_id,"
        f"MAX(source_id) AS max_source_id,MIN(generation_id) AS min_generation_id,"
        f"MAX(generation_id) AS max_generation_id FROM {table} INDEXED BY {index} "
        "GROUP BY session_id"
    )
    columns = (
        "c.task_id,c.session_id,c.site_id,c.operation,c.source_id,c.generation_id,c.device_id,"
        "c.address_id,c.role,o.received_ns,o.sequence,o.observation_count,o.sequence_count,"
        "o.min_device_id,o.max_device_id,o.min_address_id,o.max_address_id,o.min_source_id,"
        "o.max_source_id,o.min_generation_id,o.max_generation_id,o.received_ns,o.max_received_ns,"
        "c.outcome,c.fact_count,c.raw_receipt_sha256,c.raw_file_id,c.receipt_file_id,c.raw_locator"
    )
    source = (
        f"FROM collection_history_index AS c INDEXED BY collection_history_target_time "
        f"JOIN ({observation}) AS o ON o.session_id=c.session_id "
        "WHERE c.operation=? AND c.device_id=? AND c.address_id=? AND c.role=? "
        "AND c.source_id=? AND c.generation_id=? AND c.outcome='OBSERVED' "
        "AND o.sequence_count=1 AND o.received_ns>=? AND o.received_ns<?"
    )
    args = (
        selection.operation, selection.device_id, selection.address_id, selection.role,
        selection.source_id, selection.generation_id, selection.received_from_ns, selection.received_before_ns,
    )
    with site.transaction_guard(), closing(site._open("history")) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("BEGIN")
        _verify_mesh_index(db, selection)
        if after is not None:
            exact = db.execute(
                f"SELECT {columns} {source} AND o.received_ns=? AND c.task_id=? LIMIT 2",
                (*args, after.received_ns, after.task_id),
            ).fetchall()
            if len(exact) != 1:
                raise HistoryIndexCursorInvalid("Mesh History cursor is not committed in the selected scope")
            source += " AND (o.received_ns,c.task_id)>(?,?)"
            args += (after.received_ns, after.task_id)
        rows = db.execute(
            f"SELECT {columns} {source} ORDER BY o.received_ns,c.task_id LIMIT ?", (*args, limit + 1),
        ).fetchall()
    items = []
    for row in rows:
        if (
            row[11] != row[24] or row[12] != 1 or row[9] != row[22]
            or (row[13], row[14], row[15], row[16], row[17], row[18], row[19], row[20])
            != (row[6], row[6], row[7], row[7], row[4], row[4], row[5], row[5])
            or type(row[25]) is not str or len(row[25]) != 64
            or type(row[26]) is not str or len(row[26]) != 32
            or type(row[27]) is not str or len(row[27]) != 32
            or type(row[28]) is not str or not row[28]
        ):
            raise HistoryIndexUnavailable("Mesh Facts or Raw/History references differ")
        items.append(MeshHistoryIndexItem(*row[:11], row[24], row[25], row[26], row[27], row[28]))
    from netconsole.repositories.v2_persistent_collection_tasks import read_collection_task
    for item in items:
        status = read_collection_task(site, item.task_id)
        if status is None or (
            status.session_id, status.operation, status.state, status.outcome, status.fact_count
        ) != (item.session_id, item.operation, "COMPLETED", "OBSERVED", item.fact_count):
            raise HistoryIndexUnavailable("Mesh Tasks and History references differ")
    if not site.active():
        raise HistoryIndexUnavailable("persistent Mesh History lease ended during read")
    return tuple(items[:limit]), len(items) > limit
