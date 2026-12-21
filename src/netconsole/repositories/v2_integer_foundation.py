"""Fresh four-store V2 foundation; isolated TEST creation only, no old schema."""

from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
import os
import sqlite3

from netconsole.core.runtime_environment import runtime_mode, test_data_root_base
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.test_storage import safe_path
from netconsole.core.v2_integer_identity import SourceDeviceKey, require_id

_SCHEMA_VERSION = 1
_STORES = {
    "static": """
        CREATE TABLE devices (
            device_id INTEGER PRIMARY KEY AUTOINCREMENT CHECK(device_id > 0),
            name TEXT NOT NULL CHECK(length(name) BETWEEN 1 AND 255),
            retired INTEGER NOT NULL DEFAULT 0 CHECK(retired IN (0, 1))
        ) STRICT;
        CREATE TABLE sources (
            source_id INTEGER PRIMARY KEY AUTOINCREMENT CHECK(source_id > 0),
            name TEXT NOT NULL CHECK(length(name) BETWEEN 1 AND 255)
        ) STRICT;
        CREATE TABLE source_generations (
            source_id INTEGER NOT NULL REFERENCES sources(source_id),
            generation_id INTEGER NOT NULL CHECK(generation_id > 0),
            PRIMARY KEY(source_id, generation_id)
        ) STRICT, WITHOUT ROWID;
        CREATE TABLE source_device_bindings (
            source_id INTEGER NOT NULL,
            generation_id INTEGER NOT NULL,
            local_device_id INTEGER NOT NULL CHECK(local_device_id > 0),
            device_id INTEGER NOT NULL REFERENCES devices(device_id),
            PRIMARY KEY(source_id, generation_id, local_device_id),
            FOREIGN KEY(source_id,generation_id) REFERENCES source_generations(source_id,generation_id)
        ) STRICT, WITHOUT ROWID;
    """,
    "dynamic": """
        CREATE TABLE device_state (
            device_id INTEGER PRIMARY KEY CHECK(device_id > 0),
            observed_at_ns INTEGER NOT NULL CHECK(observed_at_ns >= 0),
            state TEXT NOT NULL
        ) STRICT;
    """,
    "tasks": """
        CREATE TABLE tasks (
            task_id INTEGER PRIMARY KEY AUTOINCREMENT CHECK(task_id > 0),
            parent_task_id INTEGER REFERENCES tasks(task_id),
            state TEXT NOT NULL
        ) STRICT;
        CREATE TABLE sessions (
            session_id INTEGER PRIMARY KEY AUTOINCREMENT CHECK(session_id > 0),
            task_id INTEGER NOT NULL REFERENCES tasks(task_id),
            source_id INTEGER NOT NULL CHECK(source_id > 0),
            generation_id INTEGER NOT NULL CHECK(generation_id > 0)
        ) STRICT;
    """,
    "history": """
        CREATE TABLE device_events (
            event_id INTEGER PRIMARY KEY AUTOINCREMENT CHECK(event_id > 0),
            device_id INTEGER NOT NULL CHECK(device_id > 0),
            session_id INTEGER NOT NULL CHECK(session_id > 0),
            observed_at_ns INTEGER NOT NULL CHECK(observed_at_ns >= 0),
            event_kind TEXT NOT NULL
        ) STRICT;
        CREATE INDEX device_events_device_time ON device_events(device_id, observed_at_ns);
    """,
}
_DATA_LAYERS = ("raw", "facts", "derived", "archive")


def _scoped(root: Path) -> Path:
    approved = safe_path(test_data_root_base() / "_runs")
    if (
        runtime_mode() is not RuntimeMode.TEST
        or os.environ.get("NETCONSOLE_ALLOW_PRODUCTION_WRITE") != "0"
        or os.environ.get("NETCONSOLE_DEV_REAL_DATA") == "1"
        or not root.is_absolute() or safe_path(root) != root or not root.is_relative_to(approved)
        or len(root.relative_to(approved).parts) < 2 or not root.is_dir()
    ):
        raise ValueError("fresh V2 foundation requires an existing isolated TEST run")
    return root


def _name(name: str) -> str:
    if type(name) is not str or not 1 <= len(name.strip()) <= 255 or "\0" in name:
        raise ValueError("invalid resource name")
    return name.strip()


@dataclass(frozen=True, slots=True)
class IntegerSite:
    root: Path
    site_id: int

    @property
    def directory(self) -> Path:
        return _scoped(self.root) / str(require_id(self.site_id))

    def _open(self, store: str, *, writable: bool = False) -> sqlite3.Connection:
        folder = self.directory
        path = folder / f"{store}.sqlite3"
        ready = folder / "ready"
        if (
            store not in _STORES or safe_path(ready) != ready or not ready.is_file()
            or safe_path(path) != path or not path.is_file()
        ):
            raise ValueError("V2 site is not initialized")
        connection = sqlite3.connect(f"{path.as_uri()}?mode={'rw' if writable else 'ro'}", uri=True)
        try:
            connection.execute("PRAGMA foreign_keys=ON")
            if connection.execute("SELECT site_id, domain, version FROM site_meta").fetchall() != [
                (self.site_id, store, _SCHEMA_VERSION)
            ]:
                raise ValueError("V2 site domain or schema mismatch")
            return connection
        except BaseException:
            connection.close()
            raise

    def register_device(self, name: str) -> int:
        with closing(self._open("static", writable=True)) as connection, connection:
            return require_id(connection.execute(
                "INSERT INTO devices(name) VALUES (?)", (_name(name),),
            ).lastrowid)

    def retire_device(self, device_id: int) -> bool:
        with closing(self._open("static", writable=True)) as connection, connection:
            return bool(connection.execute(
                "UPDATE devices SET retired=1 WHERE device_id=? AND retired=0", (require_id(device_id),),
            ).rowcount)

    def device(self, device_id: int) -> tuple[int, str, bool] | None:
        with closing(self._open("static")) as connection:
            row = connection.execute(
                "SELECT device_id,name,retired FROM devices WHERE device_id=?", (require_id(device_id),),
            ).fetchone()
            return (row[0], row[1], bool(row[2])) if row is not None else None

    def register_source(self, name: str) -> int:
        with closing(self._open("static", writable=True)) as connection, connection:
            return require_id(connection.execute(
                "INSERT INTO sources(name) VALUES (?)", (_name(name),),
            ).lastrowid)

    def enroll_source_generation(self, source_id: int) -> int:
        source_id = require_id(source_id)
        with closing(self._open("static", writable=True)) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            high = connection.execute(
                "SELECT COALESCE(max(generation_id),0) FROM source_generations WHERE source_id=?", (source_id,),
            ).fetchone()[0]
            generation = require_id(high + 1)
            connection.execute("INSERT INTO source_generations VALUES (?, ?)", (source_id, generation))
            return generation

    def bind_source_device(self, key: SourceDeviceKey, device_id: int) -> None:
        """Record an explicitly matched host ID; never infer it from local numbers."""
        if type(key) is not SourceDeviceKey:
            raise ValueError("a scoped source device identity is required")
        device_id = require_id(device_id)
        scope = (key.source_id, key.generation_id, key.local_device_id)
        with closing(self._open("static", writable=True)) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                "SELECT device_id FROM source_device_bindings WHERE source_id=? AND generation_id=? AND local_device_id=?",
                scope,
            ).fetchone()
            if existing == (device_id,):
                return
            if existing is not None:
                raise ValueError("source identity already belongs to a different device")
            live = connection.execute(
                "SELECT 1 FROM devices WHERE device_id=? AND retired=0", (device_id,),
            ).fetchone()
            if live is None:
                raise ValueError("only a current registered device can receive a new source binding")
            connection.execute("INSERT INTO source_device_bindings VALUES (?, ?, ?, ?)", (*scope, device_id))

    def resolve_source_device(self, key: SourceDeviceKey) -> int | None:
        if type(key) is not SourceDeviceKey:
            raise ValueError("a scoped source device identity is required")
        with closing(self._open("static")) as connection:
            row = connection.execute(
                "SELECT device_id FROM source_device_bindings WHERE source_id=? AND generation_id=? AND local_device_id=?",
                (key.source_id, key.generation_id, key.local_device_id),
            ).fetchone()
            return require_id(row[0]) if row is not None else None


def initialize_integer_site(root: Path, site_id: int) -> IntegerSite:
    """Initialize once. A failed partial folder is not opened or overwritten."""
    site = IntegerSite(root, require_id(site_id))
    folder = site.directory
    folder.mkdir()
    for domain, schema in _STORES.items():
        location = folder / f"{domain}.sqlite3"
        with closing(sqlite3.connect(location)) as connection, connection:
            connection.execute("PRAGMA foreign_keys=ON")
            connection.executescript(
                "CREATE TABLE site_meta(site_id INTEGER NOT NULL CHECK(site_id > 0), "
                "domain TEXT NOT NULL, version INTEGER NOT NULL) STRICT;" + schema,
            )
            connection.execute("INSERT INTO site_meta VALUES (?, ?, ?)", (site_id, domain, _SCHEMA_VERSION))
            if connection.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
                raise ValueError("fresh V2 site failed its integrity check")
    for layer in _DATA_LAYERS:
        (folder / layer).mkdir()
    (folder / "ready").touch(exist_ok=False)
    return site
