"""Four TEST-only V2 shadow repositories. No registration in startup or services."""

from __future__ import annotations

import json
import os
import sqlite3
import stat
from contextlib import closing, contextmanager
from dataclasses import dataclass
from enum import Enum
from itertools import islice
from pathlib import Path
from typing import Iterator

from netconsole.core.runtime_environment import repository_workspace_root, runtime_mode
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.test_storage import safe_path
from netconsole.core.v2_identity_contract import (
    SCHEMA_VERSION,
    BatchKey,
    LocalDeviceBinding,
    ObservationEnvelope,
    ObservationKey,
    ReplayDisposition,
    _hash,
    _token,
    _uuid,
)


class Domain(Enum):
    STATIC = "static"
    DYNAMIC = "dynamic"
    TASKS = "tasks"
    HISTORY = "history"


class FactKind(Enum):
    STATE = "state"
    OPTICAL = "optical"
    LLDP = "lldp"
    AC = "ac"
    FIT_AP = "fit_ap"


# Each file is scoped to exactly one site. Distinct parser versions never overwrite.
_FILES = dict(
    zip(
        Domain,
        (
            "v2-static.sqlite",
            "v2-dynamic.sqlite",
            "v2-tasks.sqlite",
            "v2-history.sqlite",
        ),
        strict=True,
    )
)
_KEY = "source TEXT,session TEXT,generation TEXT,seq INTEGER"
_IDS = "source,session,generation,seq"
_FACT_KEY = "source,session,generation,kind,subject,parser"
_SCHEMA = {
    Domain.STATIC: (
        "CREATE TABLE binding(authority TEXT,incarnation TEXT,domain TEXT,local_id INTEGER,device TEXT NOT NULL,"
        "PRIMARY KEY(authority,incarnation,domain,local_id)) WITHOUT ROWID",
        "CREATE TABLE org(node TEXT PRIMARY KEY,kind TEXT NOT NULL,parent TEXT REFERENCES org(node)) WITHOUT ROWID",
        "CREATE TABLE installation(device TEXT,node TEXT REFERENCES org(node),evidence TEXT NOT NULL,"
        "PRIMARY KEY(device,node,evidence)) WITHOUT ROWID",
    ),
    Domain.DYNAMIC: (
        f"CREATE TABLE current_fact({_KEY},kind TEXT,subject TEXT,parser TEXT,payload TEXT NOT NULL,"
        f"PRIMARY KEY({_FACT_KEY})) WITHOUT ROWID",
    ),
    Domain.TASKS: (
        "CREATE TABLE receipt(source TEXT,session TEXT,generation TEXT,first_seq INTEGER,last_seq INTEGER,"
        "stage TEXT,digest TEXT NOT NULL,PRIMARY KEY(source,session,generation,first_seq,last_seq,stage)) WITHOUT ROWID",
    ),
    Domain.HISTORY: (
        f"CREATE TABLE observation({_KEY},digest TEXT NOT NULL,length INTEGER NOT NULL,"
        "format TEXT NOT NULL,profile TEXT NOT NULL,role TEXT NOT NULL,metadata TEXT NOT NULL,"
        f"PRIMARY KEY({_IDS})) WITHOUT ROWID",
        f"CREATE TABLE fact({_KEY},kind TEXT,subject TEXT,parser TEXT,payload TEXT NOT NULL,"
        f"PRIMARY KEY({_IDS},kind,subject,parser),FOREIGN KEY({_IDS}) REFERENCES observation({_IDS})) WITHOUT ROWID",
    ),
}
# This is an explicit Static storage variant, not a change to wire identity.
_FOUNDATION_STATIC_VERSION = 2
_FOUNDATION_TABLES = (
    "CREATE TABLE foundation_base(issuer TEXT,device TEXT,fields TEXT NOT NULL,"
    "retired INTEGER NOT NULL CHECK(retired IN (0,1)),PRIMARY KEY(issuer,device)) WITHOUT ROWID",
    "CREATE TABLE foundation_current(device TEXT PRIMARY KEY,owner TEXT NOT NULL,fields TEXT NOT NULL,"
    "retired INTEGER NOT NULL CHECK(retired IN (0,1))) WITHOUT ROWID",
    "CREATE TABLE foundation_receipt(issuer TEXT,revision INTEGER,manifest_sha TEXT NOT NULL,"
    "wire_sha TEXT NOT NULL,PRIMARY KEY(issuer,revision)) WITHOUT ROWID",
    "CREATE TABLE foundation_event(issuer TEXT,revision INTEGER,device TEXT,action TEXT NOT NULL,"
    "base_fields TEXT NOT NULL,current_fields TEXT NOT NULL,"
    "retired INTEGER NOT NULL CHECK(retired IN (0,1)),PRIMARY KEY(issuer,revision,device),"
    "FOREIGN KEY(issuer,revision) REFERENCES foundation_receipt(issuer,revision)) WITHOUT ROWID",
)
_META = "CREATE TABLE shadow_meta(site TEXT,domain TEXT,version INTEGER)"
_WHERE = "source=? AND session=? AND generation=? AND seq=?"


def _key(key: ObservationKey) -> tuple:
    s = key.stream
    return s.source_id, s.session_id, s.generation_id, key.sequence


def _insert(db, table, key_cols, row):
    # Table/column names are internal repository constants, not caller data.
    filters = " AND ".join(col + "=?" for col in key_cols)
    old = db.execute(
        f"SELECT * FROM {table} WHERE {filters}", row[: len(key_cols)]
    ).fetchone()
    if old is None:
        db.execute(f"INSERT INTO {table} VALUES({','.join('?' for _ in row)})", row)
        return ReplayDisposition.NEW
    if old != row:
        raise ValueError("same identity, different content")
    return ReplayDisposition.IDENTICAL_REPLAY


@dataclass(frozen=True)
class Shadow:
    root: Path
    site: str
    foundation: bool = False

    def __post_init__(self):
        if type(self.foundation) is not bool:
            raise ValueError("explicit foundation schema flag must be boolean")

    def _schema(self, domain: Domain):
        if self.foundation and domain is Domain.STATIC:
            return _FOUNDATION_STATIC_VERSION, (*_SCHEMA[domain], *_FOUNDATION_TABLES)
        return SCHEMA_VERSION, _SCHEMA[domain]

    def _root(self):
        if (
            runtime_mode() != RuntimeMode.TEST
            or os.environ.get("NETCONSOLE_ALLOW_PRODUCTION_WRITE") != "0"
        ):
            raise ValueError("explicit TEST and production write denial required")
        _uuid(self.site)
        base = safe_path(
            repository_workspace_root() / "test-data" / "NetConsole" / "_runs"
        )
        root = safe_path(self.root)
        if not self.root.is_absolute() or not root.is_relative_to(base):
            raise ValueError("outside TEST runs")
        parts = root.relative_to(base).parts
        if len(parts) < 3 or parts[-1] != "v2-shadow":
            raise ValueError("expected isolated task/run/v2-shadow")
        active = os.environ.get("NETCONSOLE_DATA_ROOT")
        if not active:
            raise ValueError("explicit active TEST DataRoot required")
        active = Path(active).resolve()
        if active.is_relative_to(root) or root.is_relative_to(active):
            raise ValueError("overlap with active DataRoot")
        return root

    def create(self):
        # Exclusive; a partial bootstrap never overwrites or adopts old files.
        root = self._root()
        root.mkdir(mode=0o700, exist_ok=False)
        for domain, name in _FILES.items():
            version, schema = self._schema(domain)
            path = root / name
            with closing(sqlite3.connect(path)) as db:
                db.execute("BEGIN")
                db.execute(_META)
                for ddl in schema:
                    db.execute(ddl)
                db.execute(
                    "INSERT INTO shadow_meta VALUES(?,?,?)",
                    (self.site, domain.value, version),
                )
                db.commit()
        (root / "ready").touch(exist_ok=False)

    @contextmanager
    def _db(self, domain: Domain, *, write=False) -> Iterator[sqlite3.Connection]:
        root = self._root()
        path = safe_path(root / _FILES[domain])
        for item in [
            root / "ready",
            path,
            *(Path(str(path) + s) for s in ("-wal", "-shm", "-journal")),
        ]:
            item = safe_path(item)
            try:
                info = item.stat()
            except FileNotFoundError:
                if item == path or item.name == "ready":
                    raise ValueError("incomplete shadow") from None
                continue
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise ValueError("non-private shadow object")
        with closing(
            sqlite3.connect(
                path.as_uri() + ("?mode=rw" if write else "?mode=ro"), uri=True
            )
        ) as db:
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA foreign_keys=ON")
            if not write:
                db.execute("PRAGMA query_only=ON")
            # Deliberately no WAL: short bounded writes use DELETE/FULL and SQLite
            # rollback journals; copying an open DB family is not a supported path.
            if db.execute("PRAGMA journal_mode").fetchone() != ("delete",):
                raise ValueError("unexpected journal mode")
            db.execute("PRAGMA synchronous=FULL")
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            version, schema = self._schema(domain)
            expected = {_META, *schema}
            actual = {
                r[0]
                for r in db.execute(
                    "SELECT sql FROM sqlite_schema WHERE sql IS NOT NULL"
                )
            }
            if actual != expected or db.execute(
                "SELECT * FROM shadow_meta LIMIT 2"
            ).fetchall() != [(self.site, domain.value, version)]:
                raise ValueError("shadow domain/site/schema mismatch")
            yield db
            if write:
                db.commit()

    @staticmethod
    def registered_files() -> tuple[str, ...]:
        """Registered four-domain order used in a publication pin."""
        return tuple(_FILES.values())

    def validated_files(self) -> tuple[str, ...]:
        """Check all four registered closed SQLite files without mutating them."""
        for domain, name in _FILES.items():
            path = self._root() / name
            for suffix in ("-wal", "-shm", "-journal"):
                if os.path.lexists(str(path) + suffix):
                    raise ValueError("migration requires a closed SQLite snapshot")
            with self._db(domain) as connection:
                if connection.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                    raise ValueError("invalid shadow database integrity")
                if (
                    connection.execute("PRAGMA foreign_key_check").fetchone()
                    is not None
                ):
                    raise ValueError("shadow foreign-key conflict")
        return tuple(_FILES.values())

    def register_binding(self, binding: LocalDeviceBinding):
        if (
            not isinstance(binding, LocalDeviceBinding)
            or binding.device.site_id != self.site
        ):
            raise ValueError("wrong site or type")
        with self._db(Domain.STATIC, write=True) as db:
            return _insert(
                db,
                "binding",
                ("authority", "incarnation", "domain", "local_id"),
                (
                    binding.authority_id,
                    binding.incarnation_id,
                    binding.domain,
                    binding.local_id,
                    binding.device.device_id,
                ),
            )

    def register_node(self, node: str, kind: str, parent: str | None):
        _uuid(node)
        if kind not in {"line", "station", "depot", "parking_yard"} or (
            kind == "line"
        ) != (parent is None):
            raise ValueError("invalid organization node")
        with self._db(Domain.STATIC, write=True) as db:
            if parent is not None:
                _uuid(parent)
                if db.execute(
                    "SELECT kind FROM org WHERE node=?", (parent,)
                ).fetchone() != ("line",):
                    raise ValueError("unknown parent line")
            return _insert(db, "org", ("node",), (node, kind, parent))

    def install(self, device: str, node: str, evidence: str):
        for uid in (device, node, evidence):
            _uuid(uid)
        with self._db(Domain.STATIC, write=True) as db:
            if not db.execute(
                "SELECT 1 FROM binding WHERE device=? LIMIT 1", (device,)
            ).fetchone():
                raise ValueError("unregistered device")
            if not db.execute(
                "SELECT 1 FROM org WHERE node=? AND kind != 'line'", (node,)
            ).fetchone():
                raise ValueError("unregistered installation location")
            return _insert(
                db,
                "installation",
                ("device", "node", "evidence"),
                (device, node, evidence),
            )

    def _observation_row(self, envelope: ObservationEnvelope):
        if (
            type(envelope) is not ObservationEnvelope
            or envelope.key.stream.site_id != self.site
        ):
            raise ValueError("wrong site or type")
        return (
            *_key(envelope.key),
            envelope.raw.sha256,
            envelope.raw.byte_length,
            envelope.capture_format.value,
            envelope.source_profile,
            envelope.role.value,
            envelope.metadata_sha256,
        )

    def record(self, envelope: ObservationEnvelope):
        """Catalog a raw locator; does not assert that its bytes were fsynced."""
        row = self._observation_row(envelope)
        with self._db(Domain.HISTORY, write=True) as db:
            return _insert(db, "observation", _IDS.split(","), row)

    def record_many(self, envelopes):
        """One bounded shadow History transaction for up to 256 observations.

        An identity conflict rolls the entire chunk back. Chunk publication and
        cross-domain recovery still require the caller's verified manifest/journal.
        """
        rows = [self._observation_row(e) for e in islice(envelopes, 257)]
        if len(rows) > 256:
            raise ValueError("shadow History chunk exceeds 256 observations")
        if not rows:
            return 0, 0
        added = 0
        with self._db(Domain.HISTORY, write=True) as db:
            for row in rows:
                added += _insert(db, "observation", _IDS.split(","), row) is ReplayDisposition.NEW
        return added, len(rows) - added

    def locate(self, key: ObservationKey):
        if not isinstance(key, ObservationKey) or key.stream.site_id != self.site:
            raise ValueError("wrong site or type")
        with self._db(Domain.HISTORY) as db:
            return db.execute(
                "SELECT digest,length,format,profile,role,metadata FROM observation WHERE "
                + _WHERE,
                _key(key),
            ).fetchone()

    def fact(
        self,
        key: ObservationKey,
        kind: FactKind,
        subject: str,
        parser: str,
        payload: dict,
    ):
        if (
            not isinstance(key, ObservationKey)
            or key.stream.site_id != self.site
            or type(kind) is not FactKind
        ):
            raise ValueError("wrong site or type")
        _uuid(subject)
        _token(parser)
        if type(payload) is not dict or len(payload) > 32:
            raise ValueError("expected bounded field map")
        for name, val in payload.items():
            _token(name)
            if val is not None and type(val) not in (str, int, bool, float):
                raise ValueError("unsupported field type")
            if isinstance(val, str) and len(val) > 4096:
                raise ValueError("field too large")
        data = json.dumps(
            payload, sort_keys=True, allow_nan=False, separators=(",", ":")
        )
        if len(data.encode()) > 16384:
            raise ValueError("payload too large")
        with self._db(Domain.HISTORY, write=True) as db:
            return _insert(
                db,
                "fact",
                (_IDS + ",kind,subject,parser").split(","),
                (*_key(key), kind.value, subject, parser, data),
            )

    def find_fact(self, key: ObservationKey, kind: FactKind, subject: str, parser: str):
        if (
            type(key) is not ObservationKey
            or key.stream.site_id != self.site
            or type(kind) is not FactKind
        ):
            raise ValueError("wrong site or type")
        _uuid(subject)
        _token(parser)
        with self._db(Domain.HISTORY) as db:
            row = db.execute(
                "SELECT payload FROM fact WHERE "
                + _WHERE
                + " AND kind=? AND subject=? AND parser=?",
                (*_key(key), kind.value, subject, parser),
            ).fetchone()
        return None if row is None else json.loads(row[0])

    def rebuild_current(self):
        # Only history facts referenced to cataloged observations can be projected.
        # Snapshot of ONE read DB; atomic replacement in ONE independent shadow DB.
        with (
            self._db(Domain.HISTORY) as source,
            self._db(Domain.DYNAMIC, write=True) as dest,
        ):
            dest.execute("DELETE FROM current_fact")
            for row in source.execute(
                "SELECT * FROM fact ORDER BY source,session,generation,seq"
            ):
                dest.execute(
                    "INSERT INTO current_fact VALUES(?,?,?,?,?,?,?,?) ON CONFLICT("
                    + _FACT_KEY
                    + ") "
                    "DO UPDATE SET seq=excluded.seq,payload=excluded.payload WHERE excluded.seq>current_fact.seq",
                    row,
                )
            return dest.execute("SELECT COUNT(*) FROM current_fact").fetchone()[0]

    def current(self, key: ObservationKey, kind: FactKind, subject: str, parser: str):
        """Latest for the named stream; key.sequence is not a time/freshness comparator across streams."""
        if (
            not isinstance(key, ObservationKey)
            or key.stream.site_id != self.site
            or type(kind) is not FactKind
        ):
            raise ValueError("wrong site or type")
        _uuid(subject)
        _token(parser)
        with self._db(Domain.DYNAMIC) as db:
            return db.execute(
                "SELECT seq,payload FROM current_fact WHERE source=? AND session=? AND generation=? "
                "AND kind=? AND subject=? AND parser=?",
                (*_key(key)[:3], kind.value, subject, parser),
            ).fetchone()

    def receipt(self, batch: BatchKey, stage: str, digest: str | None = None):
        """Existing coordinator evidence by stage; no operation on the underlying raw bytes."""
        if not isinstance(batch, BatchKey) or batch.stream.site_id != self.site:
            raise ValueError("wrong site or type")
        if stage not in {"received", "persisted", "parsed", "projected"}:
            raise ValueError("unknown stage")
        key = (
            *_key(ObservationKey(batch.stream, batch.first_sequence))[:3],
            batch.first_sequence,
            batch.last_sequence,
            stage,
        )
        with self._db(Domain.TASKS, write=digest is not None) as db:
            cols = ("source", "session", "generation", "first_seq", "last_seq", "stage")
            if digest is None:
                return db.execute(
                    "SELECT digest FROM receipt WHERE "
                    + " AND ".join(c + "=?" for c in cols),
                    key,
                ).fetchone()
            _hash(digest)
            # Coordinator may replay an exact range at another stage, but a
            # competing partially overlapping manifest is never a new batch.
            overlap = db.execute(
                "SELECT 1 FROM receipt WHERE source=? AND session=? AND generation=? "
                "AND first_seq<=? AND last_seq>=? AND NOT(first_seq=? AND last_seq=?) LIMIT 1",
                (
                    *key[:3],
                    batch.last_sequence,
                    batch.first_sequence,
                    batch.first_sequence,
                    batch.last_sequence,
                ),
            ).fetchone()
            if overlap:
                raise ValueError("competing overlapping batch range")
            return _insert(db, "receipt", cols, (*key, digest))
