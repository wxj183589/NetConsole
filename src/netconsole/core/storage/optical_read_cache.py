"""Reuse committed SQLite optical projections within one process."""

from collections import OrderedDict
from collections.abc import Callable
from pathlib import Path
from sqlite3 import Connection, OperationalError
from threading import Lock

OpticalRow = dict[str, object | None]
_lock = Lock()
_entries: OrderedDict[
    tuple[Path, tuple[object, ...]], tuple[tuple[int, int, int, object], list[OpticalRow]]
] = OrderedDict()
_limit = 32


def committed_optical_rows(
    connection: Connection,
    database_path: Path,
    scope: tuple[object, ...],
    revision_key: str,
    load: Callable[[], list[OpticalRow]],
) -> list[OpticalRow]:
    """Read the revision and the projection from the same SQLite snapshot."""
    path = database_path.resolve()
    identity = path.stat()
    try:
        revision = connection.execute(
            "SELECT value FROM schema_metadata WHERE key = ?", (revision_key,)
        ).fetchone()
    except OperationalError as error:
        if "no such table: schema_metadata" not in str(error):
            raise
        return load()
    if revision is None:
        return load()

    key = (path, scope)
    version = (identity.st_dev, identity.st_ino, identity.st_ctime_ns, revision[0])
    with _lock:
        entry = _entries.get(key)
        if entry is not None and entry[0] == version:
            _entries.move_to_end(key)
            return [dict(row) for row in entry[1]]

    rows = load()
    with _lock:
        _entries[key] = (version, [dict(row) for row in rows])
        _entries.move_to_end(key)
        if len(_entries) > _limit:
            _entries.popitem(last=False)
    return rows
