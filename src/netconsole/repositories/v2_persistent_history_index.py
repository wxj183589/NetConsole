"""Bounded committed-only V2 History metadata lookup; no Raw/Static inference."""

from contextlib import closing
from dataclasses import dataclass

from netconsole.core.v2_history_index_scope import (
    HistoryIndexCursor, HistoryIndexSelection, _history_timestamp_parts, history_epoch_millis,
)
from netconsole.core.v2_integer_identity import require_id
from netconsole.repositories.v2_integer_foundation import (
    _HEARTBEAT_HISTORY_RANGE_DDL, _HISTORY_RECEIVED_MS, _QUICK_PING_HISTORY_RANGE_DDL,
    _verify_formal_heartbeat_schema, _verify_formal_quick_ping_schema,
)

_MAX_PAGE = 100
# Only these two compile-time schemas can construct SQL identifiers.
_KINDS = {
    "QUICK_PING": ("quick_ping_facts", "quick_ping_history_range", _QUICK_PING_HISTORY_RANGE_DDL,
                   "session_id", "probe_sequence", "task_id", "launch_id"),
    "HEARTBEAT": ("heartbeat_facts", "heartbeat_history_range", _HEARTBEAT_HISTORY_RANGE_DDL,
                  "run_id", "sequence", "NULL", "NULL"),
}


class HistoryIndexUnavailable(ValueError):
    """Requested exact index/time representation is not available."""


class HistoryIndexCursorInvalid(ValueError):
    """A requested cursor does not identify committed metadata in this scope."""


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


def _verify_index(db, selection):
    table, index, ddl, *_ = _KINDS[selection.kind]
    try:
        if selection.kind == "QUICK_PING":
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
    _verify_index(db, selection)
    table, index, _ddl, key, seq, task, launch = _KINDS[selection.kind]
    columns = (f"{key},{seq},site_id,source_id,generation_id,device_id,address_id,role,"
               f"received_at,{_HISTORY_RECEIVED_MS},{task},{launch}")
    source = f"FROM {table} INDEXED BY {index} WHERE device_id=? AND address_id=? AND role=?"
    args = (selection.device_id, selection.address_id, selection.role)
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
        page = _read_page(db, site.site_id, selection, after, limit)
        if not site.active():
            raise HistoryIndexUnavailable("persistent History metadata lease ended during read")
        return page
