"""Four isolated V2 domains. The product read adapter requires explicit TEST opt-in."""

from __future__ import annotations

import json
import os
import sqlite3
import stat
from contextlib import ExitStack, closing, contextmanager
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
    StreamKey,
    _hash,
    _num,
    _token,
    _uuid,
    immutable_metadata_digest,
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
    SYSLOG_EVENT = "syslog_event"
    QUICK_PING_SAMPLE = "quick_ping_sample"
    HEARTBEAT_PROBE = "heartbeat_probe"


_HISTORY_ONLY = (FactKind.SYSLOG_EVENT, FactKind.QUICK_PING_SAMPLE, FactKind.HEARTBEAT_PROBE)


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
_BATCH_STAGES = ("received", "persisted", "parsed", "projected")
_PARSER_FAILURE_REASONS = ("READ_FAILED", "LEDGER_FAILED", "PARSE_FAILED", "PROJECT_FAILED")
_RECEIPT_COLUMNS = ("source", "session", "generation", "first_seq", "last_seq", "stage")

_LEGACY_HISTORY_VERSION = 2
_LEGACY_STREAM_FILTER = "source=? AND session=? AND generation=?"
_LEGACY_TABLES = (
    "CREATE TABLE legacy_segment(source TEXT,session TEXT,generation TEXT,receipt TEXT NOT NULL,"
    "complete INTEGER NOT NULL CHECK(complete IN (0,1)),PRIMARY KEY(source,session,generation)) WITHOUT ROWID",
    f"CREATE TABLE legacy_locator({_KEY},byte_offset INTEGER NOT NULL CHECK(byte_offset>=0),provenance TEXT NOT NULL,"
    f"PRIMARY KEY({_IDS}),FOREIGN KEY({_IDS}) REFERENCES observation({_IDS}),"
    "FOREIGN KEY(source,session,generation) REFERENCES legacy_segment(source,session,generation)) WITHOUT ROWID",
)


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


@dataclass(frozen=True, slots=True)
class LegacyCatalogReceipt:
    stream: StreamKey
    decoded_sha256: str
    decoded_length: int
    record_count: int
    prepared_sha256: str

    def __post_init__(self):
        if type(self.stream) is not StreamKey:
            raise ValueError("explicit legacy stream required")
        _hash(self.decoded_sha256)
        _hash(self.prepared_sha256)
        _num(self.decoded_length)
        _num(self.record_count)

    @property
    def key(self):
        return self.stream.source_id, self.stream.session_id, self.stream.generation_id

    @property
    def wire(self):
        return json.dumps((
            self.decoded_sha256, self.decoded_length, self.record_count, self.prepared_sha256,
        ), separators=(",", ":"))


@dataclass(frozen=True)
class Shadow:
    root: Path
    site: str
    foundation: bool = False
    legacy_history: bool = False

    def __post_init__(self):
        if type(self.foundation) is not bool or type(self.legacy_history) is not bool:
            raise ValueError("explicit shadow schema flags must be boolean")

    def _schema(self, domain: Domain):
        if self.foundation and domain is Domain.STATIC:
            return _FOUNDATION_STATIC_VERSION, (*_SCHEMA[domain], *_FOUNDATION_TABLES)
        if self.legacy_history and domain is Domain.HISTORY:
            return _LEGACY_HISTORY_VERSION, (*_SCHEMA[domain], *_LEGACY_TABLES)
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
    def _db(
        self, domain: Domain, *, write=False, closed_snapshot=False, verify_journal_header=False,
        immutable_snapshot=False,
    ) -> Iterator[sqlite3.Connection]:
        if immutable_snapshot and (write or not closed_snapshot):
            raise ValueError("immutable SQLite requires a pinned closed read snapshot")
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
            if closed_snapshot and item != path and item.name != "ready":
                raise ValueError("migration requires a closed SQLite snapshot")
        if closed_snapshot or verify_journal_header:
            # Read-only SQLite can open sidecars for a WAL database. This
            # header check does not assert the generation is closed or complete.
            with path.open("rb") as snapshot:
                header = snapshot.read(20)
            if not header.startswith(b"SQLite format 3\x00") or header[18:20] != b"\x01\x01":
                raise ValueError("V2 shadow requires a DELETE journal header")
        uri = path.as_uri() + ("?mode=rw" if write else "?mode=ro")
        if immutable_snapshot:
            uri += "&immutable=1"
        with closing(sqlite3.connect(uri, uri=True)) as db:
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

    def domain_versions(self) -> dict[str, int]:
        """Verify site and schema of each domain, without data scans or opening writable DBs."""
        versions = {}
        for domain in Domain:
            with self._db(domain, verify_journal_header=True):
                versions[domain.value] = self._schema(domain)[0]
        return versions

    def validated_files(self) -> tuple[str, ...]:
        """Check all four registered closed SQLite files without mutating them."""
        return self._validated_files(immutable_snapshot=False)

    def _validated_files(self, *, immutable_snapshot: bool) -> tuple[str, ...]:
        # Only a verifier already holding all native snapshot locks may set
        # immutable_snapshot. Ordinary path reads retain SQLite locking.
        with ExitStack() as snapshots:
            domains = {
                domain: snapshots.enter_context(self._db(
                    domain, closed_snapshot=True, immutable_snapshot=immutable_snapshot,
                ))
                for domain in _FILES
            }
            for domain, connection in domains.items():
                if connection.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                    raise ValueError("invalid shadow database integrity")
                if (
                    connection.execute("PRAGMA foreign_key_check").fetchone()
                    is not None
                ):
                    raise ValueError("shadow foreign-key conflict")
                if self.legacy_history and domain is Domain.HISTORY:
                    if connection.execute(
                        "SELECT 1 FROM legacy_segment WHERE complete IS NOT 1 LIMIT 1"
                    ).fetchone() is not None:
                        raise ValueError("incomplete legacy History catalog receipt")
            self._verify_current_history(domains[Domain.DYNAMIC], domains[Domain.HISTORY])
        return tuple(_FILES.values())

    @staticmethod
    def _verify_current_history(dynamic: sqlite3.Connection, history: sqlite3.Connection) -> None:
        # Dynamic may lag History, but a visible current value must reproduce
        # an actual fact in these same sealed files, not merely match a key.
        history_only = {kind.value for kind in _HISTORY_ONLY}
        for row in dynamic.execute(
            f"SELECT {_IDS},kind,subject,parser,payload FROM current_fact"
        ):
            match = history.execute(
                "SELECT payload FROM fact WHERE " + _WHERE + " AND kind=? AND subject=? AND parser=?",
                row[:-1],
            ).fetchone()
            if row[4] in history_only or match != (row[-1],):
                raise ValueError("current fact lacks matching History evidence")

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

    def device_id_for_binding(self, authority: str, incarnation: str, domain: str, local_id: int) -> str | None:
        return self._device_id_for_binding(authority, incarnation, domain, local_id, pinned_snapshot=False)

    def _device_id_for_binding(
        self, authority: str, incarnation: str, domain: str, local_id: int, *, pinned_snapshot: bool,
    ) -> str | None:
        _uuid(authority)
        _uuid(incarnation)
        _token(domain)
        _num(local_id)
        with self._db(
            Domain.STATIC, closed_snapshot=pinned_snapshot, immutable_snapshot=pinned_snapshot,
        ) as db:
            row = db.execute(
                "SELECT device FROM binding WHERE authority=? AND incarnation=? AND domain=? AND local_id=?",
                (authority, incarnation, domain, local_id),
            ).fetchone()
            return row[0] if row is not None else None

    def batch_receipts(self, batch: BatchKey) -> dict[str, str]:
        """Recorded stages for this exact range, from one Tasks read transaction."""
        if not isinstance(batch, BatchKey) or batch.stream.site_id != self.site:
            raise ValueError("wrong batch scope")
        key = (*_key(ObservationKey(batch.stream, batch.first_sequence))[:3], batch.first_sequence, batch.last_sequence)
        with self._db(Domain.TASKS) as db:
            return dict(db.execute(
                "SELECT stage,digest FROM receipt WHERE source=? AND session=? AND generation=? "
                "AND first_seq=? AND last_seq=? AND stage IN (?,?,?,?)",
                (*key, *_BATCH_STAGES),
            ))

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
        visible = (
            " AND NOT EXISTS (SELECT 1 FROM legacy_segment s WHERE s.source=observation.source "
            "AND s.session=observation.session AND s.generation=observation.generation AND s.complete=0)"
            if self.legacy_history else ""
        )
        with self._db(Domain.HISTORY) as db:
            return db.execute(
                "SELECT digest,length,format,profile,role,metadata FROM observation WHERE "
                + _WHERE + visible,
                _key(key),
            ).fetchone()

    def _legacy_scope(self, receipt: LegacyCatalogReceipt):
        if not self.legacy_history or type(receipt) is not LegacyCatalogReceipt or receipt.stream.site_id != self.site:
            raise ValueError("expected site-scoped legacy History TEST variant")

    def _legacy_segment(self, db, receipt: LegacyCatalogReceipt):
        segment = db.execute(
            "SELECT receipt,complete FROM legacy_segment WHERE " + _LEGACY_STREAM_FILTER, receipt.key,
        ).fetchone()
        if segment is None or segment[0] != receipt.wire:
            raise ValueError("missing or conflicting legacy ingress receipt")
        return bool(segment[1])

    def prepare_legacy_ingress(self, receipt: LegacyCatalogReceipt):
        self._legacy_scope(receipt)
        with self._db(Domain.HISTORY, write=True) as db:
            old = db.execute(
                "SELECT 1 FROM legacy_segment WHERE " + _LEGACY_STREAM_FILTER, receipt.key,
            ).fetchone()
            if old:
                return self._legacy_segment(db, receipt)
            if db.execute(
                "SELECT 1 FROM observation WHERE " + _LEGACY_STREAM_FILTER + " LIMIT 1", receipt.key,
            ).fetchone():
                raise ValueError("legacy ingress namespace already contains uncataloged observation")
            db.execute("INSERT INTO legacy_segment VALUES(?,?,?,?,0)", (*receipt.key, receipt.wire))
            return False

    def _legacy_locator_values(self, receipt, envelope, byte_offset, metadata):
        observation = self._observation_row(envelope)
        _num(byte_offset, 0)
        if (
            envelope.key.stream != receipt.stream or not 1 <= envelope.key.sequence <= receipt.record_count
            or envelope.capture_format.value != "historical_json"
            or byte_offset + envelope.raw.byte_length > receipt.decoded_length
            or type(metadata) is not dict or metadata.get("legacy_ordinal") != envelope.key.sequence
            or metadata.get("legacy_segment_decoded_sha256") != receipt.decoded_sha256
            or metadata.get("legacy_segment_record_count") != receipt.record_count
            or immutable_metadata_digest(metadata) != envelope.metadata_sha256
        ):
            raise ValueError("legacy observation or locator is outside prepared ingress scope")
        wire = json.dumps(metadata, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
        if len(wire) > 65_536:
            raise ValueError("legacy locator metadata exceeds limit")
        return observation, (*observation[:4], byte_offset, wire)

    def stage_legacy_records(self, receipt: LegacyCatalogReceipt, records):
        """A failed chunk has no effects. Earlier identical chunks can be replayed."""
        self._legacy_scope(receipt)
        rows = [self._legacy_locator_values(receipt, *item) for item in islice(records, 257)]
        if not 1 <= len(rows) <= 256:
            raise ValueError("legacy History chunk requires 1..256 observations")
        added = 0
        with self._db(Domain.HISTORY, write=True) as db:
            if self._legacy_segment(db, receipt):
                raise ValueError("cannot append a chunk to a completed legacy segment")
            columns = _IDS.split(",")
            for observation, locator in rows:
                observation_state = _insert(db, "observation", columns, observation)
                locator_state = _insert(db, "legacy_locator", columns, locator)
                if observation_state is not locator_state:
                    raise ValueError("legacy observation and locator did not share a transaction")
                added += observation_state is ReplayDisposition.NEW
        return added

    def complete_legacy_ingress(self, receipt: LegacyCatalogReceipt, records):
        """Compare every scoped History tuple before marking its locators observable."""
        self._legacy_scope(receipt)
        with self._db(Domain.HISTORY, write=True) as db:
            complete = self._legacy_segment(db, receipt)
            actual = db.execute(
                "SELECT o.source,o.session,o.generation,o.seq,o.digest,o.length,o.format,o.profile,o.role,o.metadata,"
                " l.byte_offset,l.provenance FROM observation o LEFT JOIN legacy_locator l USING (source,session,generation,seq)"
                " WHERE " + _LEGACY_STREAM_FILTER + " ORDER BY o.seq", receipt.key,
            )
            count = 0
            for row, item in zip(actual, records, strict=True):
                observation, locator = self._legacy_locator_values(receipt, *item)
                count += 1
                if row != (*observation, *locator[-2:]) or row[3] != count:
                    raise ValueError("legacy History verification disagrees with prepared segment")
            if count != receipt.record_count:
                raise ValueError("legacy History readback does not match prepared record count")
            if not complete:
                db.execute("UPDATE legacy_segment SET complete=1 WHERE " + _LEGACY_STREAM_FILTER, receipt.key)

    def locate_legacy(self, key: ObservationKey):
        """Return verified offset and metadata only, never imply raw bytes reside in SQLite."""
        if not self.legacy_history or type(key) is not ObservationKey or key.stream.site_id != self.site:
            raise ValueError("wrong site or type")
        with self._db(Domain.HISTORY) as db:
            locator = db.execute(
                "SELECT l.byte_offset,l.provenance FROM legacy_locator l"
                " JOIN legacy_segment s USING (source,session,generation) WHERE "
                + _WHERE + " AND s.complete=1", _key(key),
            ).fetchone()
            if locator is None:
                return None
            return locator[0], json.loads(locator[1])

    def _fact_row(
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
        if kind in _HISTORY_ONLY and subject != key.stream.source_id:
            raise ValueError("History events are scoped to their observation source, not a device")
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
        return (*_key(key), kind.value, subject, parser, data)

    def fact(self, key: ObservationKey, kind: FactKind, subject: str, parser: str, payload: dict):
        row = self._fact_row(key, kind, subject, parser, payload)
        with self._db(Domain.HISTORY, write=True) as db:
            return _insert(db, "fact", (_IDS + ",kind,subject,parser").split(","), row)

    def prepare_quick_ping_batch_history(self) -> None:
        """Validate the isolated History schema and let SQLite recover its own hot journal."""
        with self._db(Domain.HISTORY, write=True):
            pass

    def publish_quick_ping_batch(self, values, parser: str) -> int:
        """Atomically publish one complete same-stream set in the isolated History DB."""
        if type(values) is not tuple or not 2 <= len(values) <= 32:
            raise ValueError("finite Quick Ping History batch required")
        catalog = [self._observation_row(env) for env, _ in values]
        first = values[0][0]
        facts = []
        for index, (env, payload) in enumerate(values):
            if (env.key.stream != first.key.stream or env.key.sequence != first.key.sequence + index
                    or env.role != first.role or env.capture_format.value != "process_output_bytes"
                    or env.source_profile != "ground.quick_ping.timed_native_output.v1"):
                raise ValueError("one ordered timed Quick Ping stream required")
            facts.append(self._fact_row(env.key, FactKind.QUICK_PING_SAMPLE, env.key.stream.source_id, parser, payload))
        with self._db(Domain.HISTORY, write=True) as db:
            added, observed = 0, 0
            for obs, fact in zip(catalog, facts, strict=True):
                observed += _insert(db, "observation", _IDS.split(","), obs) is ReplayDisposition.NEW
                added += _insert(db, "fact", (_IDS + ",kind,subject,parser").split(","), fact) is ReplayDisposition.NEW
            if observed != added or added not in (0, len(facts)):
                raise ValueError("cannot adopt a partially published batch")
        return added

    def prepare_heartbeat_batch_history(self) -> None:
        """Open only the isolated History DB to validate schema and complete hot-journal recovery."""
        with self._db(Domain.HISTORY, write=True):
            pass

    def publish_heartbeat_batch(self, values, parser: str) -> int:
        """One History transaction for an exact native shard; unsupported outputs are Catalog only."""
        if type(values) is not tuple or not 1 <= len(values) <= 32:
            raise ValueError("finite Heartbeat History batch required")
        expected = len(values)
        catalog = [self._observation_row(env) for env, _ in values]
        first = values[0][0]
        facts = []
        for index, (env, payload) in enumerate(values, 1):
            if (env.key.stream != first.key.stream or env.key.sequence != index or env.role.value != "UNKNOWN"
                    or env.capture_format.value != "process_output_bytes"
                    or env.source_profile != "netconsole.heartbeat.fping_shard_timed.v1"):
                raise ValueError("expected one complete timed native Heartbeat shard in capture order")
            facts.append(None if payload is None else self._fact_row(
                env.key, FactKind.HEARTBEAT_PROBE, env.key.stream.source_id, parser, payload,
            ))
        _token(parser)
        with self._db(Domain.HISTORY, write=True) as db:
            added = observed = 0
            for obs, fact in zip(catalog, facts, strict=True):
                observed += _insert(db, "observation", _IDS.split(","), obs) is ReplayDisposition.NEW
                if fact is not None:
                    added += _insert(db, "fact", (_IDS + ",kind,subject,parser").split(","), fact) is ReplayDisposition.NEW
                elif db.execute("SELECT 1 FROM fact WHERE " + _WHERE + " AND kind=? AND subject=? AND parser=?",
                                (*obs[:4], FactKind.HEARTBEAT_PROBE.value, first.key.stream.source_id, parser)).fetchone():
                    raise ValueError("raw-only observation must not have a Heartbeat probe fact")
            expected_facts = sum(fact is not None for fact in facts)
            if observed not in (0, expected) or added != (expected_facts if observed == expected else 0):
                raise ValueError("incomplete or conflicting prior Heartbeat publication")
        return added

    def heartbeat_batch_snapshot(self, keys, parser: str):
        """Read exact Heartbeat Catalog coverage and optional probe facts under one snapshot."""
        return self._catalog_fact_snapshot(keys, parser, FactKind.HEARTBEAT_PROBE, 1, True)

    def quick_ping_batch_snapshot(self, keys, parser: str, *, include_catalog_only: bool = False):
        """Read exact Catalog locators and facts in one snapshot, without repair."""
        return self._catalog_fact_snapshot(keys, parser, FactKind.QUICK_PING_SAMPLE, 2, include_catalog_only)

    def _catalog_fact_snapshot(self, keys, parser, kind, minimum, include_catalog_only):
        _token(parser)
        if (type(keys) is not tuple or not minimum <= len(keys) <= 32
                or any(type(k) is not ObservationKey or k.stream.site_id != self.site for k in keys)):
            raise ValueError("finite scoped History observation keys required")
        join = "LEFT JOIN" if include_catalog_only else "JOIN"
        with self._db(Domain.HISTORY) as db:
            return tuple(db.execute(
                "SELECT o.digest,o.length,o.format,o.profile,o.role,o.metadata,f.payload "
                f"FROM observation o {join} fact f ON (o.source=f.source AND o.session=f.session "
                "AND o.generation=f.generation AND o.seq=f.seq AND f.kind=? AND f.subject=? AND f.parser=?) "
                "WHERE o.source=? AND o.session=? AND o.generation=? AND o.seq=?",
                (kind.value, k.stream.source_id, parser, *_key(k)),
            ).fetchone() for k in keys)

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
                "SELECT * FROM fact WHERE kind NOT IN (" + ",".join("?" for _ in _HISTORY_ONLY)
                + ") ORDER BY source,session,generation,seq",
                tuple(kind.value for kind in _HISTORY_ONLY),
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
        if not isinstance(key, ObservationKey):
            raise ValueError("invalid observation key")
        return self.current_for_stream(key.stream, kind, subject, parser)

    def current_for_stream(self, stream: StreamKey, kind: FactKind, subject: str, parser: str):
        if type(stream) is not StreamKey or stream.site_id != self.site or type(kind) is not FactKind:
            raise ValueError("wrong site or type")
        _uuid(subject)
        _token(parser)
        if kind in _HISTORY_ONLY:
            return None  # An immutable message is not a current state.
        with self._db(Domain.DYNAMIC) as db:
            return db.execute(
                "SELECT seq,payload FROM current_fact WHERE source=? AND session=? AND generation=? "
                "AND kind=? AND subject=? AND parser=?",
                (stream.source_id, stream.session_id, stream.generation_id, kind.value, subject, parser),
            ).fetchone()

    def receipt(self, batch: BatchKey, stage: str, digest: str | None = None):
        """Existing coordinator evidence by stage; no operation on the underlying raw bytes."""
        if not isinstance(batch, BatchKey) or batch.stream.site_id != self.site:
            raise ValueError("wrong site or type")
        if type(stage) is not str or stage not in _BATCH_STAGES:
            raise ValueError("unknown stage")
        key = (
            *_key(ObservationKey(batch.stream, batch.first_sequence))[:3],
            batch.first_sequence,
            batch.last_sequence,
            stage,
        )
        with self._db(Domain.TASKS, write=digest is not None) as db:
            if digest is None:
                return db.execute(
                    "SELECT digest FROM receipt WHERE "
                    + " AND ".join(c + "=?" for c in _RECEIPT_COLUMNS),
                    key,
                ).fetchone()
            _hash(digest)
            # Coordinator may replay an exact range at another stage, but a
            # competing partially overlapping manifest is never a new batch.
            overlap = db.execute(
                "SELECT 1 FROM receipt WHERE source=? AND session=? AND generation=? "
                "AND first_seq<=? AND last_seq>=? AND NOT(first_seq=? AND last_seq=?) "
                "AND stage IN (?,?,?,?) LIMIT 1",
                (
                    *key[:3],
                    batch.last_sequence,
                    batch.first_sequence,
                    batch.first_sequence,
                    batch.last_sequence,
                    *_BATCH_STAGES,
                ),
            ).fetchone()
            if overlap:
                raise ValueError("competing overlapping batch range")
            return _insert(db, "receipt", _RECEIPT_COLUMNS, (*key, digest))

    def _parser_failure_key(self, key: ObservationKey, parser: str, version: str):
        if type(key) is not ObservationKey or key.stream.site_id != self.site:
            raise ValueError("wrong parser observation site or identity")
        _token(parser)
        _token(version)
        prefix = f"parser_failure.v1|{parser}|{version}|"
        return (*_key(key), key.sequence), tuple(prefix + reason for reason in _PARSER_FAILURE_REASONS)

    @staticmethod
    def _parser_failure_rows(db, key, stages):
        return dict(db.execute(
            "SELECT stage,digest FROM receipt WHERE source=? AND session=? AND generation=? "
            "AND first_seq=? AND last_seq=? AND stage IN (?,?,?,?)",
            (*key, *stages),
        ))

    def parser_failure_receipts(self, key: ObservationKey, *, parser: str, version: str) -> dict[str, str]:
        """Historical failed stages only; neither an attempt counter nor a current job state."""
        scoped_key, stages = self._parser_failure_key(key, parser, version)
        with self._db(Domain.TASKS) as db:
            rows = self._parser_failure_rows(db, scoped_key, stages)
        return {reason: rows[stage] for reason, stage in zip(_PARSER_FAILURE_REASONS, stages, strict=True)
                if stage in rows}

    def record_parser_failure(
        self, envelope: ObservationEnvelope, *, parser: str, version: str, reason: str, evidence_sha256: str
    ) -> ReplayDisposition:
        """Record one bounded reason per validated observation/parser/version; no raw or error text."""
        if type(reason) is not str or reason not in _PARSER_FAILURE_REASONS:
            raise ValueError("invalid parser failure classification")
        _hash(evidence_sha256)
        expected = self._observation_row(envelope)
        key, stages = self._parser_failure_key(envelope.key, parser, version)
        if self.locate(envelope.key) != expected[4:]:
            raise ValueError("parser failure has no matching Catalog evidence")
        stage = stages[_PARSER_FAILURE_REASONS.index(reason)]
        # Catalog is immutable and read first; this bounds the write to one
        # independent Tasks transaction, not a cross-database atomic promise.
        with self._db(Domain.TASKS, write=True) as db:
            if any(d != evidence_sha256 for d in self._parser_failure_rows(db, key, stages).values()):
                raise ValueError("same parser attempt scope has different evidence")
            return _insert(db, "receipt", _RECEIPT_COLUMNS, (*key, stage, evidence_sha256))
