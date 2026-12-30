"""Durable parent/child journal for exact V2 collection owners.

This module records lifecycle facts only. It never schedules or invokes a
device owner, and it never infers an AC management address from FIT-AP links.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass
from hashlib import sha256
import json
import re
import sqlite3
from time import time_ns

from netconsole.core.v2_integer_identity import SQLITE_MAX_ID, require_id
from netconsole.repositories.v2_integer_foundation import (
    _PARENT_CHILD_ATTEMPT_DDL,
    _PARENT_CHILD_JOURNAL_DDL,
    _PARENT_TASK_JOURNAL_DDL,
    _SCHEMA_VERSION,
    _verify_collection_schema,
)
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite, _no_live_journals
from netconsole.repositories.v2_persistent_collection_tasks import (
    CollectionAdmission,
    _OPERATIONS,
    _insert_collection_admission,
    _is_confirmed_native_close,
    _validate_scope,
)

_HEX32 = re.compile(r"[0-9a-f]{32}")
_HEX64 = re.compile(r"[0-9a-f]{64}")
_ROLES = frozenset({"PRIMARY", "BACKUP"})
_CHILD_TERMINAL = frozenset({"OBSERVED", "RAW_ONLY", "FAILED", "CANCELLED", "DRAIN_UNCONFIRMED"})
_PARENT_TERMINAL = frozenset({"SUCCEEDED", "PARTIAL", "FAILED", "CANCELLED"})
_PARENT_TASK_STATES = {
    "PENDING": "ADMITTED", "RUNNING": "RUNNING", "SUCCEEDED": "COMPLETED",
    "PARTIAL": "FAILED", "FAILED": "FAILED", "CANCELLED": "CANCELLED",
}
_CHILD_OWNER_OPERATION_ALIASES = {"AC_RESOURCES": "AC_FIT_AP_RESOURCES"}
MAX_PARENT_CHILDREN = 10_000
_HASH_DOMAIN = b"netconsole-v2-parent-child-ref-v1:"
_SCOPE_HASH_DOMAIN = b"netconsole-v2-frozen-static-scope-v1:"
_RESIDENT_OPTICAL_CYCLES_DDL = """CREATE TABLE resident_optical_cycles (
    cycle_id TEXT PRIMARY KEY CHECK(length(cycle_id) = 32),
    launch_id TEXT NOT NULL CHECK(length(launch_id) = 32),
    activation_sha256 TEXT NOT NULL CHECK(length(activation_sha256) = 64),
    source_id INTEGER NOT NULL CHECK(source_id > 0),
    generation_id INTEGER NOT NULL CHECK(generation_id > 0),
    rounds_started INTEGER NOT NULL CHECK(rounds_started >= 0)
) STRICT, WITHOUT ROWID"""
_RESIDENT_OPTICAL_ROUNDS_DDL = """CREATE TABLE resident_optical_rounds (
    cycle_id TEXT NOT NULL CHECK(length(cycle_id) = 32),
    round_number INTEGER NOT NULL CHECK(round_number > 0),
    launch_id TEXT NOT NULL CHECK(length(launch_id) = 32),
    activation_sha256 TEXT NOT NULL CHECK(length(activation_sha256) = 64),
    source_id INTEGER NOT NULL CHECK(source_id > 0),
    generation_id INTEGER NOT NULL CHECK(generation_id > 0),
    parent_task_id INTEGER NOT NULL UNIQUE REFERENCES parent_task_journals(parent_task_id),
    PRIMARY KEY(cycle_id, round_number)
) STRICT, WITHOUT ROWID"""
_JOURNAL_TABLES = (
    ("parent_task_journals", _PARENT_TASK_JOURNAL_DDL),
    ("parent_child_journals", _PARENT_CHILD_JOURNAL_DDL),
    ("parent_child_attempts", _PARENT_CHILD_ATTEMPT_DDL),
)


class ParentJournalConflict(RuntimeError):
    """The persisted parent or ownerless child changed before the write."""


class TracksideTargetDrainConflict(ParentJournalConflict):
    """An earlier Trackside parent still has an admitted owner for a requested target."""

    def __init__(self, parent_task_id: int, task_id: int, session_id: int):
        super().__init__("prior Trackside target drain is unconfirmed")
        self.parent_task_id = parent_task_id
        self.task_id = task_id
        self.session_id = session_id


@dataclass(frozen=True, slots=True)
class ResidentOpticalRound:
    cycle_id: str
    round_number: int
    launch_id: str
    activation_sha256: str
    source_id: int
    generation_id: int

    def __post_init__(self):
        if (type(self.cycle_id) is not str or not _HEX32.fullmatch(self.cycle_id)
                or type(self.launch_id) is not str or not _HEX32.fullmatch(self.launch_id)
                or type(self.activation_sha256) is not str or not _HEX64.fullmatch(self.activation_sha256)):
            raise ValueError("resident optical round requires exact cycle, launch and activation identities")
        require_id(self.round_number)
        require_id(self.source_id)
        require_id(self.generation_id)

    @property
    def idempotency_key(self) -> str:
        body = f"{self.cycle_id}:{self.round_number}:{self.launch_id}:{self.activation_sha256}"
        return sha256(f"resident-optical-round:{body}".encode("ascii")).hexdigest()[:32]


@dataclass(frozen=True, slots=True)
class ParentChildIdentity:
    child_kind: str
    scope_target_id: int
    target_id: int
    resource_id: int | None
    address_id: int
    address_role: str


@dataclass(frozen=True, slots=True)
class ParentJournal:
    parent_task_id: int
    site_id: int
    operation: str
    idempotency_key: str
    request_sha256: str
    scope_json: str
    scope_snapshot_id: str
    static_revision: str
    address_role: str
    revision: int
    cancel_intent: bool
    aggregate_state: str
    created_at_ns: int

    def restore_scope(self):
        from netconsole.application.rail_transit.v2_frozen_static_scope import (
            FrozenStaticAddress, FrozenStaticOpticalTarget, FrozenStaticScopeSnapshot,
        )

        payload = json.loads(self.scope_json)
        targets = []
        for item in payload.pop("targets"):
            addresses = tuple(FrozenStaticAddress(**address) for address in item.pop("addresses"))
            targets.append(FrozenStaticOpticalTarget(**item, addresses=addresses))
        result = FrozenStaticScopeSnapshot(**payload, targets=tuple(targets))
        if _scope_values(result) != (
            self.scope_json, self.scope_snapshot_id, self.static_revision, self.address_role, self.site_id,
        ):
            raise ValueError("stored frozen scope differs from parent journal identity")
        return result


@dataclass(frozen=True, slots=True)
class ChildAttempt:
    number: int
    owner_task_id: int
    owner_session_id: int
    source_id: int
    generation_id: int
    state: str
    outcome: str | None
    fact_count: int | None
    raw_receipt_sha256: str | None
    receipt_refs: tuple[dict[str, str], ...]


@dataclass(frozen=True, slots=True)
class ChildJournal:
    child_ref: str
    identity: ParentChildIdentity
    state: str
    latest_attempt: ChildAttempt | None


@dataclass(frozen=True, slots=True)
class ParentChildAdmission:
    """One atomically admitted owner bound to one parent-child attempt."""

    admission: CollectionAdmission
    child_ref: str
    attempt_number: int
    parent_revision: int


def _canonical(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _drain_receipts_match(refs: object, digest: str | None, raw_file_id: str | None, receipt_file_id: str | None) -> bool:
    if digest is None:
        return refs == [] and raw_file_id is None and receipt_file_id is None
    if type(refs) is not list or len(refs) != 2 or raw_file_id is None or receipt_file_id is None:
        return False
    receipt_ref = {"kind": "raw_receipt", "id": receipt_file_id, "sha256": digest}
    return receipt_ref in refs and any(
        type(item) is dict and set(item) == {"kind", "id", "sha256"}
        and item["kind"] == "raw_payload" and item["id"] == raw_file_id
        and type(item["sha256"]) is str and _HEX64.fullmatch(item["sha256"]) is not None
        for item in refs
    )


def _scope_values(scope: object) -> tuple[str, str, str, str, int]:
    from netconsole.application.rail_transit.v2_frozen_static_scope import FrozenStaticScopeSnapshot

    if type(scope) is not FrozenStaticScopeSnapshot:
        raise TypeError("a canonical FrozenStaticScopeSnapshot is required")
    payload = asdict(scope)
    if set(payload) != {"site_id", "address_role", "static_revision", "scope_snapshot_id", "targets"}:
        raise ValueError("frozen scope shape differs")
    site_id = require_id(int(payload["site_id"]))
    role, static_revision, scope_id = payload["address_role"], payload["static_revision"], payload["scope_snapshot_id"]
    if role not in _ROLES or type(static_revision) is not str or not _HEX64.fullmatch(static_revision):
        raise ValueError("frozen scope revision or address role is invalid")
    if type(scope_id) is not str or not _HEX64.fullmatch(scope_id):
        raise ValueError("frozen scope snapshot identity is invalid")
    scope_body = {
        "address_role": role,
        "kind": "all-site-optical-devices",
        "site_id": str(site_id),
        "targets": payload["targets"],
        "version": 1,
    }
    actual_scope_id = sha256(_SCOPE_HASH_DOMAIN + _canonical(scope_body).encode("utf-8")).hexdigest()
    if actual_scope_id != scope_id:
        raise ValueError("frozen scope snapshot hash does not match its complete payload")
    return _canonical(payload), scope_id, static_revision, role, site_id


def _identity(value: ParentChildIdentity) -> dict[str, object]:
    if type(value) is not ParentChildIdentity or type(value.child_kind) is not str or not value.child_kind.strip():
        raise ValueError("explicit child identity is required")
    if value.address_role not in _ROLES:
        raise ValueError("child address role must be PRIMARY or BACKUP")
    if value.resource_id is not None:
        require_id(value.resource_id)
    return {
        "address_id": require_id(value.address_id),
        "address_role": value.address_role,
        "child_kind": value.child_kind,
        "resource_id": value.resource_id,
        "scope_target_id": require_id(value.scope_target_id),
        "target_id": require_id(value.target_id),
    }


def _owner_operation(child_kind: str) -> str:
    """Return the admitted Tasks operation for an explicit child kind."""
    operation = _CHILD_OWNER_OPERATION_ALIASES.get(child_kind, child_kind)
    if operation not in _OPERATIONS:
        raise ValueError("child kind has no supported collection owner operation")
    return operation


def _child_ref(scope_snapshot_id: str, identity: Mapping[str, object]) -> str:
    return sha256(_HASH_DOMAIN + scope_snapshot_id.encode("ascii") + b":" + _canonical(identity).encode("utf-8")).hexdigest()


def _journal_schema(db: sqlite3.Connection, *, create: bool = False) -> bool:
    """Allow wholly absent legacy schema. Reject partially installed journals."""
    rows = dict(db.execute(
        "SELECT name,sql FROM sqlite_schema WHERE type='table' AND name IN "
        "('parent_task_journals','parent_child_journals','parent_child_attempts')",
    ))
    if not rows:
        if not create:
            return False
        for _, ddl in _JOURNAL_TABLES:
            db.execute(ddl)
        return _journal_schema(db)
    for name, ddl in _JOURNAL_TABLES:
        if name not in rows or re.sub(r"\s+", " ", rows[name].strip()) != re.sub(r"\s+", " ", ddl.strip()):
            raise ValueError(f"parent-child journal schema differs: {name}")
    unexpected = db.execute(
        "SELECT type,name FROM sqlite_schema WHERE tbl_name IN "
        "('parent_task_journals','parent_child_journals','parent_child_attempts') "
        "AND type IN ('trigger','view') LIMIT 1"
    ).fetchone()
    if unexpected is not None:
        raise ValueError("parent-child journal schema contains an unexpected object")
    return True


@contextmanager
def _transaction(site: _ReadOnlySite, *, create: bool = False):
    if not isinstance(site, _ReadOnlySite) or not site.active() or "tasks" not in site.domains:
        raise ValueError("active Tasks lease required")
    with site.transaction_guard():
        path = site.directory / "tasks.sqlite3"
        _no_live_journals(path)
        with closing(sqlite3.connect(path.as_uri() + "?mode=rw", uri=True, isolation_level=None, timeout=0)) as db:
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("PRAGMA synchronous=FULL")
            if db.execute("PRAGMA journal_mode").fetchone() != ("delete",):
                raise ValueError("Tasks journal requires DELETE rollback mode")
            if db.execute("SELECT site_id,domain,version FROM site_meta LIMIT 2").fetchall() != [(site.site_id, "tasks", _SCHEMA_VERSION)]:
                raise ValueError("Tasks site identity differs")
            db.execute("BEGIN IMMEDIATE")
            try:
                _verify_collection_schema(db, "tasks")
                if not _journal_schema(db, create=create):
                    raise ValueError("parent-child journal schema is absent")
                yield db
                if not site.active():
                    raise ValueError("Tasks lease ended before journal commit")
                db.execute("COMMIT")
            except BaseException:
                if db.in_transaction:
                    db.execute("ROLLBACK")
                raise


def _row(row) -> ParentJournal:
    return ParentJournal(*row[:10], bool(row[10]), *row[11:])


@contextmanager
def _read_transaction(site: _ReadOnlySite):
    if not isinstance(site, _ReadOnlySite) or not site.active() or "tasks" not in site.domains:
        raise ValueError("active Tasks lease required")
    with site.transaction_guard(), closing(site._open("tasks")) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("BEGIN")
        _verify_collection_schema(db, "tasks")
        yield db
        if not site.active():
            raise ValueError("Tasks lease ended during journal query")


def _resident_optical_round_schema(db, *, create=False) -> bool:
    expected = {"resident_optical_cycles": _RESIDENT_OPTICAL_CYCLES_DDL,
                "resident_optical_rounds": _RESIDENT_OPTICAL_ROUNDS_DDL}
    current = dict(db.execute(
        "SELECT name, sql FROM sqlite_schema WHERE type='table' AND name IN (?, ?)", tuple(expected),
    ))
    if not current and create:
        for ddl in expected.values():
            db.execute(ddl)
        return _resident_optical_round_schema(db)
    if not current:
        return False
    if current != expected or db.execute(
        "SELECT 1 FROM sqlite_schema WHERE type='trigger' AND tbl_name IN (?, ?) LIMIT 1", tuple(expected),
    ).fetchone() is not None:
        raise ValueError("resident optical round schema differs")
    return True


def open_resident_optical_cycle(site: _ReadOnlySite, activation: ResidentOpticalRound):
    if activation.round_number != 1:
        raise ValueError("resident optical activation must precede its first round")
    with _transaction(site, create=True) as db:
        _resident_optical_round_schema(db, create=True)
        result = db.execute("""INSERT INTO resident_optical_cycles VALUES (?,?,?,?,?,0)
            ON CONFLICT(cycle_id) DO UPDATE SET activation_sha256=excluded.activation_sha256
            WHERE rounds_started=0 AND launch_id=excluded.launch_id AND source_id=excluded.source_id
                AND generation_id=excluded.generation_id""", (
            activation.cycle_id, activation.launch_id, activation.activation_sha256,
            activation.source_id, activation.generation_id,
        ))
        if result.rowcount != 1:
            raise PermissionError("resident optical activation differs from its original cycle")


def _resident_optical_cycle(db, cycle_id):
    return db.execute(
        "SELECT launch_id, activation_sha256, source_id, generation_id, rounds_started "
        "FROM resident_optical_cycles WHERE cycle_id=?", (cycle_id,),
    ).fetchone()


def _latest_resident_optical_round(db, cycle_id):
    row = db.execute(
        "SELECT cycle_id,round_number,launch_id,activation_sha256,source_id,generation_id,parent_task_id "
        "FROM resident_optical_rounds WHERE cycle_id=? ORDER BY round_number DESC LIMIT 1", (cycle_id,),
    ).fetchone()
    return None if row is None else (ResidentOpticalRound(*row[:-1]), row[-1])


def read_resident_optical_cycle(site: _ReadOnlySite, cycle_id: str):
    if type(cycle_id) is not str or not _HEX32.fullmatch(cycle_id):
        raise ValueError("invalid resident optical cycle identity")
    with _read_transaction(site) as db:
        if not _resident_optical_round_schema(db):
            return None, None
        if not _journal_schema(db):
            raise ValueError("resident optical rounds require their parent journal")
        origin = _resident_optical_cycle(db, cycle_id)
        latest = _latest_resident_optical_round(db, cycle_id)
        if (0 if origin is None else origin[-1]) != (0 if latest is None else latest[0].round_number):
            raise PermissionError("resident optical round high-water mark differs from its original parent")
        return origin, latest


def resident_optical_round_launch(site: _ReadOnlySite, parent_task_id: int) -> str | None:
    parent_task_id = require_id(parent_task_id)
    with _read_transaction(site) as db:
        if not _resident_optical_round_schema(db):
            return None
        row = db.execute("SELECT launch_id FROM resident_optical_rounds WHERE parent_task_id=?",
                         (parent_task_id,)).fetchone()
        return None if row is None else row[0]


def _require_prior_trackside_targets_drained(db, site_id, identities, current_parent_ids):
    targets = {
        (item["child_kind"], _owner_operation(item["child_kind"]),
         item["target_id"], item["address_id"], item["address_role"])
        for item in identities
    }
    # A damaged journal may disagree with the admitted target or Session.
    # Match either exact target and use the Tasks admission for the response.
    conflict = db.execute(
        """WITH requested AS (
               SELECT json_extract(value,'$[0]') AS kind, json_extract(value,'$[1]') AS operation,
                      json_extract(value,'$[2]') AS device_id, json_extract(value,'$[3]') AS address_id,
                      json_extract(value,'$[4]') AS role
                 FROM json_each(?)
           )
           SELECT p.parent_task_id, a.owner_task_id, COALESCE(ca.session_id,a.owner_session_id)
             FROM parent_task_journals p JOIN parent_child_attempts a USING(parent_task_id)
             LEFT JOIN parent_child_journals c USING(parent_task_id,child_ref)
             LEFT JOIN collection_admissions ca ON ca.task_id=a.owner_task_id
             LEFT JOIN tasks t ON t.task_id=a.owner_task_id
            WHERE p.site_id=? AND p.operation='FIT_AP_OPTICAL_PARENT'
              AND p.aggregate_state IN ('PENDING','RUNNING')
              AND p.parent_task_id NOT IN (SELECT value FROM json_each(?))
              AND (a.state IN ('RUNNING','DRAIN_UNCONFIRMED')
                   OR (c.latest_attempt=a.attempt_number AND c.state IN ('RUNNING','DRAIN_UNCONFIRMED'))
                   OR t.state IN ('ADMITTED','DISPATCH_CLAIMED','RUNNING','DRAIN_UNCONFIRMED'))
              AND EXISTS (
                  SELECT 1 FROM requested r
                   WHERE (r.kind,r.device_id,r.address_id,r.role)=(c.child_kind,c.target_id,c.address_id,c.address_role)
                      OR (r.operation,r.device_id,r.address_id,r.role)=(ca.operation,ca.device_id,ca.address_id,ca.role)
              )
            ORDER BY p.parent_task_id, a.owner_task_id LIMIT 1""",
        (_canonical(sorted(targets)), site_id, _canonical(current_parent_ids)),
    ).fetchone()
    if conflict is not None:
        raise TracksideTargetDrainConflict(*conflict)


def create_parent_journal(
    site: _ReadOnlySite,
    *,
    operation: str,
    idempotency_key: str,
    scope: object,
    children: Sequence[ParentChildIdentity],
    created_at_ns: int | None = None,
    resident_round: ResidentOpticalRound | None = None,
    current_trackside_parent_ids: tuple[int, ...] = (),
) -> ParentJournal:
    """Atomically persist the parent, expected children and any resident round binding."""
    scope_json, scope_id, static_revision, role, scope_site = _scope_values(scope)
    if scope_site != site.site_id or type(operation) is not str or not operation.strip():
        raise ValueError("parent operation or frozen scope site differs")
    if type(idempotency_key) is not str or not _HEX32.fullmatch(idempotency_key):
        raise ValueError("parent idempotency key must be lowercase hex32")
    if resident_round is not None and (type(resident_round) is not ResidentOpticalRound
            or idempotency_key != resident_round.idempotency_key or operation != "FIT_AP_OPTICAL_PARENT"):
        raise ValueError("resident optical round differs from its parent request")
    if type(children) not in (tuple, list) or not children or len(children) > MAX_PARENT_CHILDREN:
        raise ValueError("complete bounded expected-child set required")
    identities = tuple(_identity(item) for item in children)
    frozen_targets = {int(target["device_id"]): target for target in json.loads(scope_json)["targets"]}
    for item in identities:
        if item["address_role"] != role:
            raise ValueError("child address role differs from frozen scope role")
        frozen = frozen_targets.get(item["scope_target_id"])
        if frozen is None:
            raise ValueError("child scope target is outside the frozen membership")
        if item["target_id"] == item["scope_target_id"]:
            frozen_addresses = frozen["addresses"]
            if not any(address["address_id"] == str(item["address_id"]) and address["role"] == item["address_role"] for address in frozen_addresses):
                raise ValueError("child address identity differs from frozen target address")
        elif frozen["kind"] != "fit_ap" or frozen["ac_id"] != str(item["target_id"]):
            raise ValueError("child target is not the frozen FIT-AP associated AC")
    pairs = sorted(
        ((_child_ref(scope_id, item), item) for item in identities), key=lambda pair: pair[0],
    )
    refs = tuple(ref for ref, _ in pairs)
    if len(set(refs)) != len(refs):
        raise ValueError("expected child identities must be unique")
    stamp = require_id(time_ns() if created_at_ns is None else created_at_ns)
    request_sha = sha256(_canonical({"children": [item for _, item in pairs], "operation": operation, "scope": json.loads(scope_json)}).encode("utf-8")).hexdigest()
    with _transaction(site, create=True) as db:
        prior = db.execute(
            "SELECT parent_task_id,site_id,operation,idempotency_key,request_sha256,scope_json,scope_snapshot_id,static_revision,address_role,revision,cancel_intent,aggregate_state,created_at_ns "
            "FROM parent_task_journals WHERE site_id=? AND idempotency_key=?", (scope_site, idempotency_key),
        ).fetchone()
        if prior is not None:
            result = _row(prior)
            if result.request_sha256 != request_sha:
                raise ValueError("idempotency key is already bound to a different parent request")
            if resident_round is not None and (not _resident_optical_round_schema(db)
                    or _latest_resident_optical_round(db, resident_round.cycle_id) != (resident_round, result.parent_task_id)):
                raise PermissionError("resident optical parent binding changed")
            return result
        if operation == "FIT_AP_OPTICAL_PARENT" and resident_round is None:
            _require_prior_trackside_targets_drained(db, scope_site, identities, current_trackside_parent_ids)
        if resident_round is not None:
            if not _resident_optical_round_schema(db) or _resident_optical_cycle(db, resident_round.cycle_id) != (
                resident_round.launch_id, resident_round.activation_sha256, resident_round.source_id,
                resident_round.generation_id, resident_round.round_number - 1,
            ):
                raise PermissionError("resident optical parent differs from its active cycle")
            latest = _latest_resident_optical_round(db, resident_round.cycle_id)
            if latest is None:
                if resident_round.round_number != 1:
                    raise PermissionError("resident optical cycle lacks its first round")
            else:
                previous, previous_parent_id = latest
                expected = ResidentOpticalRound(resident_round.cycle_id, previous.round_number + 1,
                                                previous.launch_id, previous.activation_sha256,
                                                previous.source_id, previous.generation_id)
                parent_state = db.execute("SELECT aggregate_state FROM parent_task_journals WHERE parent_task_id=?",
                                          (previous_parent_id,)).fetchone()
                if resident_round != expected or parent_state is None or parent_state[0] not in _PARENT_TERMINAL:
                    raise PermissionError("preceding resident optical round has not drained")
        parent_id = require_id(db.execute("INSERT INTO tasks(state) VALUES ('ADMITTED')").lastrowid)
        db.execute(
            "INSERT INTO parent_task_journals VALUES (?,?,?,?,?,?,?,?,?,0,0,'PENDING',?)",
            (parent_id, scope_site, operation, idempotency_key, request_sha, scope_json, scope_id, static_revision, role, stamp),
        )
        if resident_round is not None:
            db.execute("INSERT INTO resident_optical_rounds VALUES (?,?,?,?,?,?,?)", (
                resident_round.cycle_id, resident_round.round_number, resident_round.launch_id,
                resident_round.activation_sha256, resident_round.source_id, resident_round.generation_id, parent_id,
            ))
            db.execute("UPDATE resident_optical_cycles SET rounds_started=? WHERE cycle_id=?", (
                resident_round.round_number, resident_round.cycle_id,
            ))
        for child_ref, item in pairs:
            db.execute(
                "INSERT INTO parent_child_journals(parent_task_id,child_ref,scope_snapshot_id,child_kind,scope_target_id,target_id,resource_id,address_id,address_role,state) "
                "VALUES (?,?,?,?,?,?,?,?,?,'PENDING')",
                (parent_id, child_ref, scope_id, item["child_kind"], item["scope_target_id"], item["target_id"], item["resource_id"], item["address_id"], item["address_role"]),
            )
        row = db.execute(
            "SELECT parent_task_id,site_id,operation,idempotency_key,request_sha256,scope_json,scope_snapshot_id,static_revision,address_role,revision,cancel_intent,aggregate_state,created_at_ns "
            "FROM parent_task_journals WHERE parent_task_id=?", (parent_id,),
        ).fetchone()
    return _row(row)


def request_parent_cancel(site: _ReadOnlySite, parent_task_id: int, *, expected_revision: int) -> ParentJournal:
    parent_task_id = require_id(parent_task_id)
    if type(expected_revision) is not int or expected_revision < 0:
        raise ValueError("expected revision must be a nonnegative integer")
    with _transaction(site) as db:
        changed = db.execute(
            "UPDATE parent_task_journals SET cancel_intent=1,revision=revision+1 "
            "WHERE parent_task_id=? AND revision=? AND aggregate_state NOT IN ('SUCCEEDED','PARTIAL','FAILED','CANCELLED') AND cancel_intent=0",
            (parent_task_id, expected_revision),
        ).rowcount
        if not changed:
            row = db.execute(
                "SELECT parent_task_id,site_id,operation,idempotency_key,request_sha256,scope_json,scope_snapshot_id,static_revision,address_role,revision,cancel_intent,aggregate_state,created_at_ns FROM parent_task_journals WHERE parent_task_id=?",
                (parent_task_id,),
            ).fetchone()
            if row is None:
                raise KeyError(parent_task_id)
            current = _row(row)
            if current.revision != expected_revision:
                raise ParentJournalConflict("parent journal revision conflict")
            if current.cancel_intent:
                return current
            raise RuntimeError("parent journal is terminal and cannot be cancelled")
        row = db.execute(
            "SELECT parent_task_id,site_id,operation,idempotency_key,request_sha256,scope_json,scope_snapshot_id,static_revision,address_role,revision,cancel_intent,aggregate_state,created_at_ns FROM parent_task_journals WHERE parent_task_id=?",
            (parent_task_id,),
        ).fetchone()
    return _row(row)


def read_parent_journal(site: _ReadOnlySite, parent_task_id: int) -> ParentJournal:
    """Read the current parent revision for a fresh caller-side CAS."""
    parent_task_id = require_id(parent_task_id)
    with _read_transaction(site) as db:
        if not _journal_schema(db):
            raise KeyError(parent_task_id)
        row = db.execute(
            "SELECT parent_task_id,site_id,operation,idempotency_key,request_sha256,scope_json,scope_snapshot_id,static_revision,address_role,revision,cancel_intent,aggregate_state,created_at_ns "
            "FROM parent_task_journals WHERE parent_task_id=? AND site_id=?",
            (parent_task_id, site.site_id),
        ).fetchone()
        if row is None:
            raise KeyError(parent_task_id)
    return _row(row)


def finish_pending_child(
    site: _ReadOnlySite,
    parent_task_id: int,
    child_ref: str,
    *,
    expected_revision: int,
    outcome: str,
) -> ParentJournal:
    """Terminalize an expected child that never acquired a collection owner.

    Only preflight/dispatch failures and explicit parent cancellation are
    representable here. No owner, Raw receipt, or collection fact is invented.
    """
    parent_task_id = require_id(parent_task_id)
    if type(child_ref) is not str or not _HEX64.fullmatch(child_ref):
        raise ValueError("child reference must be lowercase sha256")
    if type(expected_revision) is not int or expected_revision < 0:
        raise ValueError("expected revision must be a nonnegative integer")
    if outcome not in {"FAILED", "CANCELLED"}:
        raise ValueError("ownerless child may only be failed or cancelled")
    with _transaction(site) as db:
        parent = db.execute(
            "SELECT p.revision,p.aggregate_state,p.cancel_intent,t.state "
            "FROM parent_task_journals p JOIN tasks t ON t.task_id=p.parent_task_id "
            "WHERE p.parent_task_id=? AND p.site_id=?",
            (parent_task_id, site.site_id),
        ).fetchone()
        if parent is None:
            raise KeyError(parent_task_id)
        if parent[0] != expected_revision:
            raise ParentJournalConflict("parent journal revision conflict")
        if parent[1] in _PARENT_TERMINAL:
            raise ParentJournalConflict("terminal parent cannot accept an ownerless child result")
        if parent[3] not in {"ADMITTED", "RUNNING"}:
            raise RuntimeError("parent Tasks row is not active")
        if outcome == "CANCELLED" and not parent[2]:
            raise RuntimeError("ownerless cancellation requires parent cancel intent")
        child = db.execute(
            "SELECT state,latest_attempt,outcome,fact_count,raw_receipt_sha256,receipt_refs_json "
            "FROM parent_child_journals WHERE parent_task_id=? AND child_ref=?",
            (parent_task_id, child_ref),
        ).fetchone()
        if child is None:
            raise KeyError(child_ref)
        if child != ("PENDING", 0, None, None, None, None):
            raise ParentJournalConflict("only an unattempted pending child can be terminalized without an owner")
        if db.execute(
            "SELECT 1 FROM parent_child_attempts WHERE parent_task_id=? AND child_ref=? LIMIT 1",
            (parent_task_id, child_ref),
        ).fetchone() is not None:
            raise ValueError("pending child unexpectedly has an owner attempt")
        changed = db.execute(
            "UPDATE parent_child_journals SET state=?,outcome=? WHERE parent_task_id=? AND child_ref=? AND state='PENDING' AND latest_attempt=0",
            (outcome, outcome, parent_task_id, child_ref),
        ).rowcount
        if changed != 1:
            raise RuntimeError("child journal changed during ownerless terminalization")
        states = db.execute(
            "SELECT state FROM parent_child_journals WHERE parent_task_id=? ORDER BY child_ref", (parent_task_id,),
        ).fetchall()
        if states and all(item[0] in {"OBSERVED", "RAW_ONLY", "FAILED", "CANCELLED"} for item in states):
            values = {item[0] for item in states}
            aggregate = (
                "SUCCEEDED" if values == {"OBSERVED"}
                else "CANCELLED" if values == {"CANCELLED"}
                else "FAILED" if values == {"FAILED"}
                else "PARTIAL"
            )
            task_state = _PARENT_TASK_STATES[aggregate]
            changed = db.execute(
                "UPDATE parent_task_journals SET revision=revision+1,aggregate_state=? WHERE parent_task_id=? AND revision=?",
                (aggregate, parent_task_id, expected_revision),
            ).rowcount
            if changed != 1:
                raise RuntimeError("parent journal revision conflict")
            db.execute("UPDATE tasks SET state=? WHERE task_id=? AND state IN ('ADMITTED','RUNNING')", (task_state, parent_task_id))
        else:
            changed = db.execute(
                "UPDATE parent_task_journals SET revision=revision+1,aggregate_state='RUNNING' WHERE parent_task_id=? AND revision=?",
                (parent_task_id, expected_revision),
            ).rowcount
            if changed != 1:
                raise RuntimeError("parent journal revision conflict")
            db.execute("UPDATE tasks SET state='RUNNING' WHERE task_id=? AND state='ADMITTED'", (parent_task_id,))
        row = db.execute(
            "SELECT parent_task_id,site_id,operation,idempotency_key,request_sha256,scope_json,scope_snapshot_id,static_revision,address_role,revision,cancel_intent,aggregate_state,created_at_ns "
            "FROM parent_task_journals WHERE parent_task_id=?", (parent_task_id,),
        ).fetchone()
    return _row(row)


def bind_child_attempt(
    site: _ReadOnlySite,
    parent_task_id: int,
    child_ref: str,
    *,
    expected_revision: int,
    owner_task_id: int,
    owner_session_id: int,
    source_id: int,
    generation_id: int,
    started_at_ns: int | None = None,
) -> int:
    """Bind one exact persisted collection owner to a pending child by CAS."""
    parent_task_id, owner_task_id, owner_session_id = map(require_id, (parent_task_id, owner_task_id, owner_session_id))
    source_id, generation_id = map(require_id, (source_id, generation_id))
    if type(child_ref) is not str or not _HEX64.fullmatch(child_ref):
        raise ValueError("child reference must be lowercase sha256")
    if type(expected_revision) is not int or expected_revision < 0:
        raise ValueError("expected revision must be a nonnegative integer")
    stamp = require_id(time_ns() if started_at_ns is None else started_at_ns)
    with _transaction(site) as db:
        owner = db.execute(
            "SELECT s.task_id,s.source_id,s.generation_id,c.session_id,c.source_id,c.generation_id,t.state,"
            "c.operation,c.device_id,c.address_id,c.role "
            "FROM sessions s JOIN collection_admissions c ON c.task_id=s.task_id AND c.session_id=s.session_id "
            "JOIN tasks t ON t.task_id=s.task_id WHERE s.session_id=? AND s.task_id=?",
            (owner_session_id, owner_task_id),
        ).fetchone()
        if owner is None or owner[:6] != (owner_task_id, source_id, generation_id, owner_session_id, source_id, generation_id):
            raise ValueError("owner task/session/source generation is not the exact running collection")
        parent = db.execute(
            "SELECT revision,aggregate_state,cancel_intent FROM parent_task_journals WHERE parent_task_id=?", (parent_task_id,),
        ).fetchone()
        if parent is None:
            raise KeyError(parent_task_id)
        child = db.execute(
            "SELECT state,latest_attempt,child_kind,target_id,address_id,address_role "
            "FROM parent_child_journals WHERE parent_task_id=? AND child_ref=?",
            (parent_task_id, child_ref),
        ).fetchone()
        if child is None:
            raise KeyError(child_ref)
        if (_owner_operation(child[2]), *child[3:]) != owner[7:]:
            raise ValueError("owner operation or address differs from frozen child identity")
        last_owner = db.execute(
            "SELECT owner_task_id,owner_session_id,source_id,generation_id "
            "FROM parent_child_attempts WHERE parent_task_id=? AND child_ref=? AND attempt_number=?",
            (parent_task_id, child_ref, child[1]),
        ).fetchone()
        if last_owner == (owner_task_id, owner_session_id, source_id, generation_id):
            return child[1]
        if parent[0] != expected_revision:
            raise RuntimeError("parent journal revision conflict")
        if parent[1] in _PARENT_TERMINAL or parent[2]:
            raise RuntimeError("terminal or cancelled parent cannot bind a child attempt")
        if owner[6] not in {"ADMITTED", "DISPATCH_CLAIMED", "RUNNING"}:
            raise ValueError("owner task is not pending or running")
        if child[0] not in {"PENDING", "FAILED", "CANCELLED"}:
            raise RuntimeError("child is not eligible for a new exact attempt")
        attempt = child[1] + 1
        db.execute(
            "INSERT INTO parent_child_attempts(parent_task_id,child_ref,attempt_number,owner_task_id,owner_session_id,source_id,generation_id,state,started_at_ns) "
            "VALUES (?,?,?,?,?,?,?,'RUNNING',?)",
            (parent_task_id, child_ref, attempt, owner_task_id, owner_session_id, source_id, generation_id, stamp),
        )
        db.execute(
            "UPDATE parent_child_journals SET state='RUNNING',latest_attempt=?,outcome=NULL,fact_count=NULL,raw_receipt_sha256=NULL,receipt_refs_json=NULL "
            "WHERE parent_task_id=? AND child_ref=?",
            (attempt, parent_task_id, child_ref),
        )
        db.execute(
            "UPDATE parent_task_journals SET revision=revision+1,aggregate_state='RUNNING' WHERE parent_task_id=? AND revision=?",
            (parent_task_id, expected_revision),
        )
        db.execute("UPDATE tasks SET state='RUNNING' WHERE task_id=? AND state IN ('ADMITTED','DISPATCH_CLAIMED','RUNNING')", (parent_task_id,))
    return attempt


def admit_parent_child_attempt(
    site: _ReadOnlySite,
    parent_task_id: int,
    child_ref: str,
    *,
    expected_revision: int,
    source_id: int,
    generation_id: int,
    admitted_at_ns: int | None = None,
    started_at_ns: int | None = None,
) -> ParentChildAdmission:
    """Atomically admit a collection owner and bind its parent child attempt.

    This persists lifecycle identity only. The returned owner remains ADMITTED
    and must pass the caller's native lease/dispatch checks before execution.
    """
    parent_task_id = require_id(parent_task_id)
    source_id, generation_id = map(require_id, (source_id, generation_id))
    if type(child_ref) is not str or not _HEX64.fullmatch(child_ref):
        raise ValueError("child reference must be lowercase sha256")
    if type(expected_revision) is not int or expected_revision < 0:
        raise ValueError("expected revision must be a nonnegative integer")
    admitted_stamp = require_id(time_ns() if admitted_at_ns is None else admitted_at_ns)
    started_stamp = require_id(time_ns() if started_at_ns is None else started_at_ns)

    with _transaction(site, create=True) as db:
        parent = db.execute(
            "SELECT p.revision,p.aggregate_state,p.cancel_intent,p.scope_snapshot_id,p.site_id,t.state "
            "FROM parent_task_journals p JOIN tasks t ON t.task_id=p.parent_task_id WHERE p.parent_task_id=?",
            (parent_task_id,),
        ).fetchone()
        if parent is None:
            raise KeyError(parent_task_id)
        if parent[0] != expected_revision:
            raise RuntimeError("parent journal revision conflict")
        if parent[1] in _PARENT_TERMINAL or parent[2]:
            raise RuntimeError("terminal or cancelled parent cannot admit a child attempt")
        if parent[4] != site.site_id:
            raise ValueError("parent journal belongs to another site")
        if parent[5] not in {"ADMITTED", "RUNNING"}:
            raise RuntimeError("parent Tasks row is not active")

        child = db.execute(
            "SELECT state,latest_attempt,scope_snapshot_id,child_kind,scope_target_id,target_id,resource_id,address_id,address_role "
            "FROM parent_child_journals WHERE parent_task_id=? AND child_ref=?",
            (parent_task_id, child_ref),
        ).fetchone()
        if child is None:
            raise KeyError(child_ref)
        state, latest_attempt, scope_id, child_kind, scope_target_id, target_id, resource_id, address_id, role = child
        if scope_id != parent[3] or _child_ref(scope_id, {
            "address_id": address_id, "address_role": role, "child_kind": child_kind,
            "resource_id": resource_id, "scope_target_id": scope_target_id, "target_id": target_id,
        }) != child_ref:
            raise ValueError("persisted child identity differs from its frozen reference")
        owner_operation = _owner_operation(child_kind)
        if state not in {"PENDING", "FAILED", "CANCELLED"}:
            raise RuntimeError("child is not eligible for a new exact attempt")
        if latest_attempt:
            prior = db.execute(
                "SELECT state FROM parent_child_attempts WHERE parent_task_id=? AND child_ref=? AND attempt_number=?",
                (parent_task_id, child_ref, latest_attempt),
            ).fetchone()
            if prior is None or prior[0] not in _CHILD_TERMINAL:
                raise ValueError("latest child attempt is missing or nonterminal")

        values = _validate_scope(site, owner_operation, None, source_id, generation_id, target_id, address_id, role)
        admission = _insert_collection_admission(db, values, owner_operation, role, admitted_stamp)
        attempt_number = latest_attempt + 1
        db.execute(
            "INSERT INTO parent_child_attempts(parent_task_id,child_ref,attempt_number,owner_task_id,owner_session_id,source_id,generation_id,state,started_at_ns) "
            "VALUES (?,?,?,?,?,?,?,'RUNNING',?)",
            (parent_task_id, child_ref, attempt_number, admission.task_id, admission.session_id, source_id, generation_id, started_stamp),
        )
        db.execute(
            "UPDATE parent_child_journals SET state='RUNNING',latest_attempt=?,outcome=NULL,fact_count=NULL,raw_receipt_sha256=NULL,receipt_refs_json=NULL "
            "WHERE parent_task_id=? AND child_ref=? AND state=? AND latest_attempt=?",
            (attempt_number, parent_task_id, child_ref, state, latest_attempt),
        )
        if db.execute("SELECT changes()").fetchone()[0] != 1:
            raise RuntimeError("child journal changed during atomic admission")
        changed = db.execute(
            "UPDATE parent_task_journals SET revision=revision+1,aggregate_state='RUNNING' "
            "WHERE parent_task_id=? AND revision=? AND cancel_intent=0 AND aggregate_state NOT IN ('SUCCEEDED','PARTIAL','FAILED','CANCELLED')",
            (parent_task_id, expected_revision),
        ).rowcount
        if changed != 1:
            raise RuntimeError("parent journal revision conflict")
        changed = db.execute(
            "UPDATE tasks SET state='RUNNING' WHERE task_id=? AND state IN ('ADMITTED','RUNNING')",
            (parent_task_id,),
        ).rowcount
        if changed != 1:
            raise RuntimeError("parent Tasks state changed during atomic admission")
        return ParentChildAdmission(admission, child_ref, attempt_number, expected_revision + 1)


def finish_child_attempt(
    site: _ReadOnlySite,
    parent_task_id: int,
    child_ref: str,
    attempt_number: int,
    *,
    expected_revision: int,
    outcome: str,
    fact_count: int | None,
    raw_receipt_sha256: str | None,
    receipt_refs: Sequence[Mapping[str, object]],
    completed_at_ns: int | None = None,
) -> ParentJournal:
    """Persist a trusted owner terminal receipt and derive parent aggregate state."""
    parent_task_id = require_id(parent_task_id)
    if type(attempt_number) is not int or attempt_number <= 0 or type(expected_revision) is not int or expected_revision < 0:
        raise ValueError("invalid child attempt or parent revision")
    if outcome not in _CHILD_TERMINAL:
        raise ValueError("unsupported owner outcome")
    if fact_count is not None and (type(fact_count) is not int or fact_count < 0):
        raise ValueError("fact_count must be a nonnegative integer or null")
    if outcome == "DRAIN_UNCONFIRMED" and fact_count is not None:
        raise ValueError("unconfirmed drain cannot claim collection Facts")
    if raw_receipt_sha256 is not None and (type(raw_receipt_sha256) is not str or not _HEX64.fullmatch(raw_receipt_sha256)):
        raise ValueError("raw receipt digest must be lowercase sha256")
    if type(receipt_refs) not in (tuple, list) or len(receipt_refs) > 32:
        raise ValueError("bounded typed receipt references required")
    refs = []
    for item in receipt_refs:
        if not isinstance(item, Mapping) or set(item) != {"kind", "id", "sha256"}:
            raise ValueError("typed receipt reference shape differs")
        if type(item["kind"]) is not str or not item["kind"] or type(item["id"]) is not str or not item["id"]:
            raise ValueError("typed receipt reference identity is invalid")
        if type(item["sha256"]) is not str or not _HEX64.fullmatch(item["sha256"]):
            raise ValueError("typed receipt reference digest is invalid")
        refs.append({"id": item["id"], "kind": item["kind"], "sha256": item["sha256"]})
    if outcome in {"OBSERVED", "RAW_ONLY"} and (raw_receipt_sha256 is None or not refs):
        raise ValueError("successful collection outcome requires raw and typed receipt evidence")
    stamp = require_id(time_ns() if completed_at_ns is None else completed_at_ns)
    refs_json = _canonical(refs)
    from netconsole.repositories.v2_persistent_collection_tasks import _tasks_history_transaction

    with _tasks_history_transaction(site) as db:
        prior_attempt = db.execute(
            "SELECT state,outcome,fact_count,raw_receipt_sha256,receipt_refs_json FROM parent_child_attempts "
            "WHERE parent_task_id=? AND child_ref=? AND attempt_number=?",
            (parent_task_id, child_ref, attempt_number),
        ).fetchone()
        if prior_attempt is not None and prior_attempt[0] != "RUNNING":
            if prior_attempt[1:] == (outcome, fact_count, raw_receipt_sha256, refs_json):
                parent_row = db.execute(
                    "SELECT parent_task_id,site_id,operation,idempotency_key,request_sha256,scope_json,scope_snapshot_id,static_revision,address_role,revision,cancel_intent,aggregate_state,created_at_ns "
                    "FROM parent_task_journals WHERE parent_task_id=?", (parent_task_id,),
                ).fetchone()
                if parent_row is None:
                    raise KeyError(parent_task_id)
                return _row(parent_row)
            raise RuntimeError("terminal child attempt receipt is immutable")
        parent = db.execute(
            "SELECT revision,aggregate_state,cancel_intent FROM parent_task_journals WHERE parent_task_id=?", (parent_task_id,),
        ).fetchone()
        if parent is None:
            raise KeyError(parent_task_id)
        if parent[0] != expected_revision:
            raise RuntimeError("parent journal revision conflict")
        if parent[1] in _PARENT_TERMINAL:
            raise RuntimeError("terminal parent cannot accept child receipt")
        attempt = db.execute(
            "SELECT state,owner_task_id,owner_session_id,source_id,generation_id FROM parent_child_attempts "
            "WHERE parent_task_id=? AND child_ref=? AND attempt_number=?",
            (parent_task_id, child_ref, attempt_number),
        ).fetchone()
        if attempt is None:
            raise KeyError((child_ref, attempt_number))
        if attempt[0] != "RUNNING":
            raise RuntimeError("child attempt is already terminal")
        owner = db.execute(
            "SELECT t.state,c.outcome,c.fact_count,c.raw_receipt_sha256,c.receipt_file_id,c.raw_file_id,c.raw_locator,"
            "c.session_id,c.source_id,c.generation_id,c.operation,c.device_id,c.address_id,c.role,c.completed_at_ns FROM tasks t "
            "JOIN collection_admissions c ON c.task_id=t.task_id WHERE t.task_id=? AND c.session_id=? "
            "AND c.source_id=? AND c.generation_id=?",
            attempt[1:5],
        ).fetchone()
        child = db.execute(
            "SELECT child_kind,target_id,address_id,address_role FROM parent_child_journals "
            "WHERE parent_task_id=? AND child_ref=? AND latest_attempt=? AND state='RUNNING'",
            (parent_task_id, child_ref, attempt_number),
        ).fetchone()
        if child is None:
            raise ValueError("running parent child attempt has no exact child identity")
        owner_operation = _owner_operation(child[0])
        task_outcome = "COMPLETED" if outcome == "OBSERVED" else outcome
        if (owner is None or owner[:4] != (task_outcome, outcome, fact_count, raw_receipt_sha256)
                or owner[7:14] != (attempt[2], attempt[3], attempt[4], owner_operation, child[1], child[2], child[3])):
            raise ValueError("terminal receipt differs from exact owner Tasks evidence")
        history = db.execute(
            "SELECT task_id,session_id,site_id,operation,source_id,generation_id,device_id,address_id,role,"
            "outcome,observed_at_ns,fact_count,raw_receipt_sha256,raw_file_id,receipt_file_id,raw_locator "
            "FROM history_db.collection_history_index WHERE task_id=?", (attempt[1],),
        ).fetchone()
        expected_history = (
            attempt[1], attempt[2], site.site_id, owner[10], attempt[3], attempt[4], owner[11], owner[12], owner[13],
            outcome, owner[14], fact_count, raw_receipt_sha256, owner[5], owner[4], owner[6],
        )
        if history != expected_history:
            raise ValueError("terminal child receipt differs from committed owner History/Raw binding")
        if outcome in {"OBSERVED", "RAW_ONLY"} and not any(
            item == {"kind": "raw_receipt", "id": owner[4], "sha256": raw_receipt_sha256} for item in refs
        ):
            raise ValueError("typed receipt reference does not match the exact owner receipt")
        if outcome == "DRAIN_UNCONFIRMED" and not _drain_receipts_match(refs, raw_receipt_sha256, owner[5], owner[4]):
            raise ValueError("unconfirmed drain Raw receipt reference differs from the exact owner receipt")
        db.execute(
            "UPDATE parent_child_attempts SET state=?,outcome=?,fact_count=?,raw_receipt_sha256=?,receipt_refs_json=?,completed_at_ns=? "
            "WHERE parent_task_id=? AND child_ref=? AND attempt_number=? AND state='RUNNING'",
            (outcome, outcome, fact_count, raw_receipt_sha256, refs_json, stamp, parent_task_id, child_ref, attempt_number),
        )
        db.execute(
            "UPDATE parent_child_journals SET state=?,outcome=?,fact_count=?,raw_receipt_sha256=?,receipt_refs_json=? "
            "WHERE parent_task_id=? AND child_ref=? AND latest_attempt=? AND state='RUNNING'",
            (outcome, outcome, fact_count, raw_receipt_sha256, refs_json, parent_task_id, child_ref, attempt_number),
        )
        states = db.execute(
            "SELECT state FROM parent_child_journals WHERE parent_task_id=? ORDER BY child_ref", (parent_task_id,),
        ).fetchall()
        if states and all(item[0] in {"OBSERVED", "RAW_ONLY", "FAILED", "CANCELLED"} for item in states):
            values = {item[0] for item in states}
            aggregate = "SUCCEEDED" if values == {"OBSERVED"} else "CANCELLED" if values == {"CANCELLED"} else "FAILED" if values == {"FAILED"} else "PARTIAL"
            task_state = _PARENT_TASK_STATES[aggregate]
            db.execute("UPDATE parent_task_journals SET revision=revision+1,aggregate_state=? WHERE parent_task_id=? AND revision=?", (aggregate, parent_task_id, expected_revision))
            db.execute("UPDATE tasks SET state=? WHERE task_id=? AND state='RUNNING'", (task_state, parent_task_id))
        else:
            db.execute("UPDATE parent_task_journals SET revision=revision+1,aggregate_state='RUNNING' WHERE parent_task_id=? AND revision=?", (parent_task_id, expected_revision))
        row = db.execute(
            "SELECT parent_task_id,site_id,operation,idempotency_key,request_sha256,scope_json,scope_snapshot_id,static_revision,address_role,revision,cancel_intent,aggregate_state,created_at_ns FROM parent_task_journals WHERE parent_task_id=?",
            (parent_task_id,),
        ).fetchone()
    return _row(row)


def resolve_child_drain(
    site: _ReadOnlySite,
    parent_task_id: int,
    child_ref: str,
    attempt_number: int,
    *,
    expected_revision: int,
    completed_at_ns: int | None = None,
) -> ParentJournal:
    """Resolve an exact owner's confirmed close while preserving its original Raw binding."""
    parent_task_id = require_id(parent_task_id)
    if type(attempt_number) is not int or attempt_number <= 0 or type(expected_revision) is not int or expected_revision < 0:
        raise ValueError("invalid child attempt or parent revision")
    stamp = require_id(time_ns() if completed_at_ns is None else completed_at_ns)
    from netconsole.repositories.v2_persistent_collection_tasks import _tasks_history_transaction

    with _tasks_history_transaction(site) as db:
        parent = db.execute(
            "SELECT revision,aggregate_state FROM parent_task_journals WHERE parent_task_id=?", (parent_task_id,),
        ).fetchone()
        if parent is None:
            raise KeyError(parent_task_id)
        if parent[0] != expected_revision:
            raise RuntimeError("parent journal revision conflict")
        attempt = db.execute(
            "SELECT owner_task_id,owner_session_id,source_id,generation_id,state,outcome,fact_count,raw_receipt_sha256,receipt_refs_json "
            "FROM parent_child_attempts WHERE parent_task_id=? AND child_ref=? AND attempt_number=?",
            (parent_task_id, child_ref, attempt_number),
        ).fetchone()
        if attempt is None:
            raise KeyError((child_ref, attempt_number))
        if attempt[4:7] != ("DRAIN_UNCONFIRMED", "DRAIN_UNCONFIRMED", None):
            raise RuntimeError("child attempt is not an exact unresolved drain")
        owner = db.execute(
            "SELECT t.state,c.outcome,c.fact_count,c.raw_receipt_sha256,c.session_id,c.source_id,c.generation_id,"
            "c.operation,c.device_id,c.address_id,c.role,c.raw_file_id,c.receipt_file_id,c.raw_locator,c.completed_at_ns,c.error_code "
            "FROM tasks t JOIN collection_admissions c ON c.task_id=t.task_id WHERE t.task_id=?",
            (attempt[0],),
        ).fetchone()
        history = db.execute(
            "SELECT task_id,session_id,site_id,operation,source_id,generation_id,device_id,address_id,role,"
            "outcome,observed_at_ns,fact_count,raw_receipt_sha256,raw_file_id,receipt_file_id,raw_locator "
            "FROM history_db.collection_history_index WHERE task_id=?", (attempt[0],),
        ).fetchone()
        child = db.execute(
            "SELECT child_kind,target_id,address_id,address_role,outcome,fact_count,raw_receipt_sha256,receipt_refs_json "
            "FROM parent_child_journals WHERE parent_task_id=? AND child_ref=? AND latest_attempt=? AND state='DRAIN_UNCONFIRMED'",
            (parent_task_id, child_ref, attempt_number),
        ).fetchone()
        if child is None or child[4:] != attempt[5:]:
            raise ValueError("unresolved drain has no expected child")
        owner_operation = _owner_operation(child[0])
        expected_identity = (attempt[0], attempt[1], site.site_id, owner_operation, attempt[2], attempt[3], child[1], child[2], child[3])
        if (owner is None or owner[:7] != ("FAILED", "FAILED", None, attempt[7], attempt[1], attempt[2], attempt[3])
                or owner[7:11] != (owner_operation, child[1], child[2], child[3]) or history is None
                or not _is_confirmed_native_close(owner[14], owner[15])
                or history[:9] != expected_identity or history[9:11] != ("FAILED", owner[14])
                or history[11:] != (owner[2], owner[3], owner[11], owner[12], owner[13])
                or not _drain_receipts_match(json.loads(attempt[8]), attempt[7], owner[11], owner[12])):
            raise ValueError("exact owner has not durably resolved its drain to FAILED")
        db.execute(
            "UPDATE parent_child_attempts SET state='FAILED',outcome='FAILED',completed_at_ns=? "
            "WHERE parent_task_id=? AND child_ref=? AND attempt_number=? AND state='DRAIN_UNCONFIRMED'",
            (stamp, parent_task_id, child_ref, attempt_number),
        )
        db.execute(
            "UPDATE parent_child_journals SET state='FAILED',outcome='FAILED' "
            "WHERE parent_task_id=? AND child_ref=? AND latest_attempt=? AND state='DRAIN_UNCONFIRMED'",
            (parent_task_id, child_ref, attempt_number),
        )
        states = db.execute("SELECT state FROM parent_child_journals WHERE parent_task_id=?", (parent_task_id,)).fetchall()
        if states and all(item[0] in {"OBSERVED", "RAW_ONLY", "FAILED", "CANCELLED"} for item in states):
            values = {item[0] for item in states}
            aggregate = "SUCCEEDED" if values == {"OBSERVED"} else "CANCELLED" if values == {"CANCELLED"} else "FAILED" if values == {"FAILED"} else "PARTIAL"
            task_state = _PARENT_TASK_STATES[aggregate]
            db.execute("UPDATE parent_task_journals SET revision=revision+1,aggregate_state=? WHERE parent_task_id=? AND revision=?", (aggregate, parent_task_id, expected_revision))
            db.execute("UPDATE tasks SET state=? WHERE task_id=? AND state='RUNNING'", (task_state, parent_task_id))
        else:
            db.execute("UPDATE parent_task_journals SET revision=revision+1,aggregate_state='RUNNING' WHERE parent_task_id=? AND revision=?", (parent_task_id, expected_revision))
        row = db.execute(
            "SELECT parent_task_id,site_id,operation,idempotency_key,request_sha256,scope_json,scope_snapshot_id,static_revision,address_role,revision,cancel_intent,aggregate_state,created_at_ns FROM parent_task_journals WHERE parent_task_id=?",
            (parent_task_id,),
        ).fetchone()
    return _row(row)


def read_unfinished_parent_journals_page(site: _ReadOnlySite, *, after_parent_task_id: int = 0, limit: int = 64,
                                         operation: str | None = None) -> tuple[ParentJournal, ...]:
    if type(after_parent_task_id) is not int or not 0 <= after_parent_task_id <= SQLITE_MAX_ID or type(limit) is not int or not 1 <= limit <= 64:
        raise ValueError("invalid parent journal recovery page")
    with _read_transaction(site) as db:
        if not _journal_schema(db):
            return ()
        rows = db.execute(
            "SELECT p.parent_task_id,p.site_id,p.operation,p.idempotency_key,p.request_sha256,p.scope_json,p.scope_snapshot_id,p.static_revision,p.address_role,p.revision,p.cancel_intent,p.aggregate_state,p.created_at_ns "
            "FROM parent_task_journals p JOIN tasks t ON t.task_id=p.parent_task_id "
            "WHERE p.parent_task_id>? AND p.site_id=? AND (? IS NULL OR p.operation=?) "
            "AND p.aggregate_state NOT IN ('SUCCEEDED','PARTIAL','FAILED','CANCELLED') "
            "AND t.state IN ('ADMITTED','DISPATCH_CLAIMED','RUNNING') ORDER BY p.parent_task_id LIMIT ?",
            (after_parent_task_id, site.site_id, operation, operation, limit),
        ).fetchall()
    return tuple(_row(row) for row in rows)


def read_terminal_parent_journal_summaries(
    site: _ReadOnlySite, *, operation: str, before_parent_task_id: int | None, limit: int,
) -> tuple[tuple[int, str, str, int], ...]:
    if before_parent_task_id is not None:
        require_id(before_parent_task_id)
    if type(limit) is not int or not 1 <= limit <= 64:
        raise ValueError("invalid terminal parent journal page")
    before_sql = "AND p.parent_task_id < ?" if before_parent_task_id is not None else ""
    parameters = (site.site_id, operation)
    if before_parent_task_id is not None:
        parameters += (before_parent_task_id,)
    with _read_transaction(site) as db:
        if not _journal_schema(db):
            return ()
        return tuple(db.execute(
            f"""SELECT p.parent_task_id,p.aggregate_state,p.address_role,p.created_at_ns
                FROM parent_task_journals p JOIN tasks t ON t.task_id=p.parent_task_id
                WHERE p.site_id=? AND p.operation=? {before_sql}
                  AND ((p.aggregate_state='SUCCEEDED' AND t.state='COMPLETED')
                    OR (p.aggregate_state IN ('PARTIAL','FAILED') AND t.state='FAILED')
                    OR (p.aggregate_state='CANCELLED' AND t.state='CANCELLED'))
                ORDER BY p.parent_task_id DESC LIMIT ?""", (*parameters, limit),
        ))


@dataclass(frozen=True, slots=True)
class ParentBatchProgress:
    operation: str
    state: str
    aggregate_state: str
    created_at_ns: int
    cancel_requested: bool
    counts: dict[str, int]
    by_operation: dict[str, dict[str, int]]


def read_parent_batch_progress(site: _ReadOnlySite, parent_task_id: int) -> ParentBatchProgress | None:
    """Read the parent Tasks state and child progress from a single Tasks snapshot."""
    parent_task_id = require_id(parent_task_id)
    with _read_transaction(site) as db:
        if not _journal_schema(db):
            return None
        row = db.execute(
            "SELECT p.operation,t.state,p.aggregate_state,p.created_at_ns,p.cancel_intent,t.parent_task_id "
            "FROM parent_task_journals p LEFT JOIN tasks t ON t.task_id=p.parent_task_id "
            "WHERE p.parent_task_id=? AND p.site_id=?", (parent_task_id, site.site_id),
        ).fetchone()
        if row is None:
            return None
        operation, state, aggregate, created, cancel, ancestor = row
        if ancestor is not None or state is None or state != _PARENT_TASK_STATES.get(aggregate):
            raise ValueError("parent journal differs from its persisted Tasks state")
        groups = db.execute(
            "SELECT child_kind,state,COUNT(*) FROM parent_child_journals "
            "WHERE parent_task_id=? GROUP BY child_kind,state ORDER BY child_kind,state", (parent_task_id,),
        ).fetchall()

    counts = dict.fromkeys(
        ("pending", "running", "observed", "raw_only", "failed", "cancelled", "drain_unconfirmed"), 0,
    )
    by_operation: dict[str, dict[str, int]] = {}
    for kind, child_state, count in groups:
        key = child_state.lower()
        if key not in counts:
            raise ValueError("persisted parent child has an unknown state")
        member_counts = by_operation.setdefault(_owner_operation(kind), dict.fromkeys(counts, 0))
        member_counts[key] += count
        counts[key] += count
    for bucket in (counts, *by_operation.values()):
        bucket["total"] = sum(bucket.values())
        bucket["finished"] = sum(bucket[key] for key in ("observed", "raw_only", "failed", "cancelled"))
    total = counts["total"]
    expected_aggregate = "PENDING" if counts["pending"] == total else "RUNNING"
    if counts["finished"] == total:
        expected_aggregate = next((result for key, result in (
            ("observed", "SUCCEEDED"), ("failed", "FAILED"), ("cancelled", "CANCELLED"),
        ) if counts[key] == total), "PARTIAL")
    if not 0 < total <= MAX_PARENT_CHILDREN or aggregate != expected_aggregate:
        raise ValueError("persisted parent progress differs from its child journal")
    return ParentBatchProgress(operation, state, aggregate, created, bool(cancel), counts, by_operation)


def read_parent_children(site: _ReadOnlySite, parent_task_id: int) -> tuple[ChildJournal, ...]:
    """Restore exact expected children and latest owner receipts for one parent."""
    parent_task_id = require_id(parent_task_id)
    terminal_owners = []
    with _read_transaction(site) as db:
        if not _journal_schema(db):
            raise KeyError(parent_task_id)
        parent = db.execute(
            "SELECT scope_snapshot_id FROM parent_task_journals WHERE parent_task_id=?", (parent_task_id,),
        ).fetchone()
        if parent is None:
            raise KeyError(parent_task_id)
        rows = db.execute(
            "SELECT child_ref,scope_snapshot_id,child_kind,scope_target_id,target_id,resource_id,address_id,address_role,state,latest_attempt,outcome,fact_count,raw_receipt_sha256,receipt_refs_json "
            "FROM parent_child_journals WHERE parent_task_id=? ORDER BY child_ref", (parent_task_id,),
        ).fetchall()
        result = []
        for row in rows:
            (child_ref, scope_id, child_kind, scope_target_id, target_id, resource_id, address_id,
             address_role, state, latest, outcome, fact_count, raw_sha, refs_json) = row
            if scope_id != parent[0] or _child_ref(scope_id, {
                "address_id": address_id, "address_role": address_role, "child_kind": child_kind,
                "resource_id": resource_id, "scope_target_id": scope_target_id, "target_id": target_id,
            }) != child_ref:
                raise ValueError("persisted child identity is not bound to its frozen scope")
            if latest:
                attempt = db.execute(
                    "SELECT attempt_number,owner_task_id,owner_session_id,source_id,generation_id,state,outcome,fact_count,raw_receipt_sha256,receipt_refs_json "
                    "FROM parent_child_attempts WHERE parent_task_id=? AND child_ref=? AND attempt_number=?",
                    (parent_task_id, child_ref, latest),
                ).fetchone()
                if attempt is None or attempt[6] != outcome or attempt[7] != fact_count or attempt[8] != raw_sha or attempt[9] != refs_json:
                    raise ValueError("child latest attempt and aggregate receipt differ")
                refs = json.loads(attempt[9] or "[]")
                if type(refs) is not list or any(type(item) is not dict for item in refs):
                    raise ValueError("child typed receipt references are malformed")
                owner_operation = _owner_operation(child_kind)
                owner = db.execute(
                    "SELECT c.task_id,c.session_id,c.operation,c.source_id,c.generation_id,c.device_id,c.address_id,c.role,"
                    "t.state,c.outcome,c.fact_count,c.raw_receipt_sha256,s.task_id,s.source_id,s.generation_id,"
                    "c.completed_at_ns,c.error_code "
                    "FROM collection_admissions c JOIN tasks t USING(task_id) JOIN sessions s USING(session_id) "
                    "WHERE c.task_id=? AND c.session_id=? AND c.source_id=? AND c.generation_id=?",
                    (attempt[1], attempt[2], attempt[3], attempt[4]),
                ).fetchone()
                if (owner is None
                        or owner[:8] != (attempt[1], attempt[2], owner_operation, attempt[3], attempt[4],
                                         target_id, address_id, address_role)
                        or owner[12:15] != (attempt[1], attempt[3], attempt[4])):
                    raise ValueError("parent child latest attempt differs from its exact Tasks owner")
                if attempt[5] in _CHILD_TERMINAL:
                    expected_task_state = {
                        "OBSERVED": "COMPLETED", "RAW_ONLY": "RAW_ONLY", "FAILED": "FAILED",
                        "CANCELLED": "CANCELLED", "DRAIN_UNCONFIRMED": "DRAIN_UNCONFIRMED",
                    }[attempt[5]]
                    if owner[8:12] != (expected_task_state, attempt[6], attempt[7], attempt[8]):
                        # The owner commits native close before the parent reconciles its attempt.
                        if not (
                            attempt[5:8] == ("DRAIN_UNCONFIRMED", "DRAIN_UNCONFIRMED", None)
                            and owner[8:12] == ("FAILED", "FAILED", None, attempt[8])
                            and _is_confirmed_native_close(owner[15], owner[16])
                        ):
                            raise ValueError("terminal parent child attempt differs from its exact Tasks owner")
                if owner[8] in {
                    "COMPLETED", "RAW_ONLY", "FAILED", "CANCELLED", "DRAIN_UNCONFIRMED",
                }:
                    terminal_owners.append((owner, attempt[5], refs))
                latest_attempt = ChildAttempt(*attempt[:9], tuple(refs))
            else:
                expected_outcome = state if state in {"FAILED", "CANCELLED"} else None
                if (state not in {"PENDING", "FAILED", "CANCELLED"}
                        or outcome != expected_outcome
                        or any(item is not None for item in (fact_count, raw_sha, refs_json))):
                    raise ValueError("child without an owner attempt has unexpected outcome evidence")
                latest_attempt = None
            if latest and state != attempt[5]:
                raise ValueError("child state differs from its exact latest owner attempt")
            result.append(ChildJournal(
                child_ref,
                ParentChildIdentity(child_kind, scope_target_id, target_id, resource_id, address_id, address_role),
                state,
                latest_attempt,
            ))
    if terminal_owners:
        from netconsole.repositories.v2_persistent_collection_tasks import (
            read_closed_collection_task, read_collection_history_task,
        )

        for owner, parent_attempt_state, refs in terminal_owners:
            status = read_closed_collection_task(site, owner[0])
            if status is None or (
                status.task_id, status.session_id, status.operation, status.state, status.outcome,
                status.fact_count, status.raw_receipt_sha256,
            ) != (owner[0], owner[1], owner[2], owner[8], owner[9], owner[10], owner[11]):
                raise ValueError("parent child terminal owner differs from committed Tasks/History")
            successful_receipt = parent_attempt_state in {"OBSERVED", "RAW_ONLY"}
            drain_receipts = parent_attempt_state == "DRAIN_UNCONFIRMED" or (
                parent_attempt_state == "FAILED" and _is_confirmed_native_close(owner[15], owner[16])
            )
            if successful_receipt or drain_receipts:
                history_item = read_collection_history_task(site, owner[0])
                if history_item is None:
                    raise ValueError("parent child Raw receipt reference differs from committed History")
                if drain_receipts:
                    matches = _drain_receipts_match(
                        refs, history_item.raw_receipt_sha256, history_item.raw_file_id, history_item.receipt_file_id,
                    )
                else:
                    matches = {"kind": "raw_receipt", "id": history_item.receipt_file_id,
                               "sha256": history_item.raw_receipt_sha256} in refs
                if not matches:
                    raise ValueError("parent child Raw receipt reference differs from committed History")
    return tuple(result)


__all__ = ["ChildAttempt", "ChildJournal", "MAX_PARENT_CHILDREN", "ParentChildAdmission", "ParentChildIdentity", "ParentJournal", "admit_parent_child_attempt", "bind_child_attempt", "create_parent_journal", "finish_child_attempt", "finish_pending_child", "read_parent_children", "read_parent_journal", "read_unfinished_parent_journals_page", "request_parent_cancel", "resolve_child_drain"]
