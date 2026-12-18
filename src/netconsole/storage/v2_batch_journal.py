"""B04 POSIX TEST journal. Does not register, open, or mutate product stores."""

from __future__ import annotations

import json
import os
import stat
from contextlib import contextmanager
from dataclasses import asdict, dataclass, replace
from enum import Enum
from hashlib import sha256
from pathlib import Path

from netconsole.core.runtime_environment import repository_workspace_root, runtime_mode
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.test_storage import run_path, safe_path
from netconsole.core.v2_identity_contract import BatchKey, StreamKey, _hash, _uuid

MAX_BATCHES = 256
MAX_STATE = 512 * 1024
MAX_PAYLOAD = 1024 * 1024
_SCHEMA_VERSION = 1


class Step(Enum):
    STATIC = "static"
    DYNAMIC = "dynamic"
    TASKS = "tasks"
    HISTORY = "history"


class JournalConflict(ValueError):
    """A recorded durable identity has different immutable evidence."""


class JournalCorrupt(ValueError):
    """An invalid record or durable destination must not be repaired in place."""


@dataclass(frozen=True, slots=True)
class Projection:
    step: Step
    payload_sha256: str

    def __post_init__(self):
        if type(self.step) is not Step:
            raise ValueError("unregistered projection step")
        _hash(self.payload_sha256)


@dataclass(frozen=True, slots=True)
class BatchPlan:
    key: BatchKey
    # Trusted input pin from the verified upstream ordered observation manifest.
    manifest_sha256: str
    projections: tuple[Projection, ...]

    def __post_init__(self):
        if type(self.key) is not BatchKey:
            raise ValueError("batch identity must be a BatchKey")
        _hash(self.manifest_sha256)
        if type(self.projections) is not tuple or not 1 <= len(self.projections) <= len(Step):
            raise ValueError("explicit ordered projection plan required")
        if any(type(p) is not Projection for p in self.projections):
            raise ValueError("invalid projection plan")
        if len({p.step for p in self.projections}) != len(self.projections):
            raise ValueError("projection steps must be unique")


@dataclass(frozen=True, slots=True)
class BatchState:
    plan: BatchPlan
    completed: int = 0  # Exact prefix of the immutable ordered plan.
    finalized: bool = False

    @property
    def completed_steps(self) -> tuple[Step, ...]:
        return tuple(p.step for p in self.plan.projections[:self.completed])


def _encode(value) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("ascii")


def _decode_unique(data: bytes):
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError("duplicate field in journal")
            result[key] = value
        return result

    return json.loads(data, object_pairs_hook=pairs)


def _sha(data: bytes) -> str:
    return sha256(data).hexdigest()


def _id(key: BatchKey) -> str:
    return _sha(b"netconsole:v2:batch-key:v1\0" + _encode(asdict(key)))


def _body(record: BatchState) -> dict:
    return {
        "key": asdict(record.plan.key),
        "manifest_sha256": record.plan.manifest_sha256,
        "projections": [[p.step.value, p.payload_sha256] for p in record.plan.projections],
        "completed": record.completed,
        "finalized": record.finalized,
    }


def _read_state(data: bytes, site_id: str) -> dict[str, BatchState]:
    try:
        envelope = _decode_unique(data)
        body = envelope["state"]
        if envelope["sha256"] != _sha(_encode(body)) or data != _wrap(body):
            raise ValueError("journal checksum or encoding mismatch")
        if type(body["schema"]) is not int or body["schema"] != _SCHEMA_VERSION or body["site_id"] != site_id:
            raise ValueError("incorrect journal schema/site")
        entries = body["entries"]
        if type(entries) is not dict or len(entries) > MAX_BATCHES:
            raise ValueError("invalid journal entry count")
        records = {}
        for ident, raw in entries.items():
            key = dict(raw["key"])
            key["stream"] = StreamKey(**key["stream"])
            plan = BatchPlan(BatchKey(**key), raw["manifest_sha256"], tuple(
                Projection(Step(step), digest) for step, digest in raw["projections"]
            ))
            completed = raw["completed"]
            finalized = raw["finalized"]
            if (
                plan.key.stream.site_id != site_id or ident != _id(plan.key)
                or type(completed) is not int or not 0 <= completed <= len(plan.projections)
                or type(finalized) is not bool or (finalized and completed != len(plan.projections))
            ):
                raise ValueError("invalid batch state")
            record = BatchState(plan, completed, finalized)
            if _encode(raw) != _encode(_body(record)):
                raise ValueError("unknown or inconsistent journal fields")
            if any(_overlaps(other.plan.key, plan.key) for other in records.values()):
                raise ValueError("overlapping journal state")
            records[ident] = record
        if set(body) != {"schema", "site_id", "entries"}:
            raise ValueError("unknown journal schema fields")
        return records
    except (KeyError, TypeError, ValueError, UnicodeError) as exc:
        raise JournalCorrupt("invalid batch journal") from exc


def _overlaps(a: BatchKey, b: BatchKey) -> bool:
    return a.stream == b.stream and a.first_sequence <= b.last_sequence and b.first_sequence <= a.last_sequence


def _wrap(body: dict) -> bytes:
    return _encode({"state": body, "sha256": _sha(_encode(body))})


def _projection_data(plan: BatchPlan, index: int, payload: bytes) -> bytes:
    item = plan.projections[index]
    if type(payload) is not bytes or len(payload) > MAX_PAYLOAD or _sha(payload) != item.payload_sha256:
        raise ValueError("projection payload does not match its pinned digest")
    header = _encode({
        "schema": _SCHEMA_VERSION,
        "batch": _id(plan.key),
        "manifest_sha256": plan.manifest_sha256,
        "index": index,
        "step": item.step.value,
        "length": len(payload),
        "payload_sha256": item.payload_sha256,
    })
    return header + b"\n" + payload


def _validate_receipt(data: bytes, plan: BatchPlan, index: int) -> None:
    _, sep, payload = data.partition(b"\n")
    try:
        if not sep or data != _projection_data(plan, index, payload):
            raise ValueError("receipt metadata mismatch")
    except ValueError as exc:
        raise JournalCorrupt("destination receipt or payload mismatch") from exc


def _regular(info) -> bool:
    return stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid() and info.st_nlink == 1


def _read_file(fd: int, name: str, limit: int) -> bytes | None:
    try:
        f = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
    except FileNotFoundError:
        return None
    try:
        info = os.fstat(f)
        if not _regular(info) or info.st_size > limit:
            raise JournalCorrupt("unsafe batch journal file")
        with os.fdopen(f, "rb", closefd=False) as stream:
            data = stream.read(limit + 1)
        if len(data) > limit or len(data) != info.st_size:
            raise JournalCorrupt("unstable batch journal file")
        return data
    finally:
        os.close(f)


def _publish(fd: int, name: str, data: bytes) -> None:
    # This single pending name belongs to this file, and we hold the site lock.
    # A process can die after creating it but before replacement.
    pending = name + ".pending"
    try:
        previous = os.stat(pending, follow_symlinks=False, dir_fd=fd)
    except FileNotFoundError:
        pass
    else:
        if not _regular(previous):
            raise JournalCorrupt("unsafe pending journal file")
        os.unlink(pending, dir_fd=fd)
    temp = os.open(pending, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=fd)
    with os.fdopen(temp, "wb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(pending, name, src_dir_fd=fd, dst_dir_fd=fd)
    os.fsync(fd)


def _subdir(fd: int, name: str, *, create: bool) -> int:
    if create:
        try:
            os.mkdir(name, 0o700, dir_fd=fd)
        except FileExistsError:
            pass
        # Another process may have made the directory and crashed just before
        # syncing its parent; ensure the directory entry is durable in either case.
        os.fsync(fd)
    return os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)


def _open_directory(path: Path) -> int:
    # Each descriptor anchors its child lookup. O_NOFOLLOW on the final
    # component alone would allow a swapped ancestor to redirect the mount.
    fd = os.open(path.anchor, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for component in path.parts[1:]:
            child = _subdir(fd, component, create=False)
            os.close(fd)
            fd = child
        return fd
    except BaseException:
        os.close(fd)
        raise


def _private(fd: int) -> None:
    info = os.fstat(fd)
    if info.st_uid != os.getuid() or info.st_mode & 0o022:
        raise ValueError("journal directory must be an owner-controlled TEST directory")


class TestBatchJournal:
    """Durable intent plus idempotent file destinations behind one per-site lock."""

    __test__ = False

    def __init__(self, root: Path, site_id: str):
        if os.name != "posix" or runtime_mode() is not RuntimeMode.TEST:
            raise ValueError("batch journal requires POSIX TEST mode")
        _uuid(site_id)
        self.site_id = site_id
        self.root = Path(root)
        self._path_scope()

    def _path_scope(self) -> None:
        if os.name != "posix" or runtime_mode() is not RuntimeMode.TEST:
            raise ValueError("batch journal requires POSIX TEST mode")
        repo = Path(__file__).resolve().parents[3]
        base = safe_path(repository_workspace_root(repo) / "test-data" / "NetConsole" / "_runs")
        if not self.root.is_absolute() or not self.root.is_relative_to(base):
            raise ValueError("journal root must be inside canonical TEST runs")
        parts = self.root.relative_to(base).parts
        if len(parts) < 3 or parts[-1] != "v2-b04-journal":
            raise ValueError("journal root requires task/run/v2-b04-journal")
        run_path(base.parent, "_runs", parts[0], parts[1])
        safe_path(self.root)
        if active := os.environ.get("NETCONSOLE_DATA_ROOT"):
            configured = Path(active).resolve()
            if self.root.is_relative_to(configured) or configured.is_relative_to(self.root):
                raise ValueError("journal root overlaps active DataRoot")

    @contextmanager
    def _site(self, plan: BatchPlan, *, create: bool = False):
        if type(plan) is not BatchPlan or plan.key.stream.site_id != self.site_id:
            raise ValueError("journal site mismatch")
        self._path_scope()
        import fcntl

        parent = _open_directory(self.root.parent)
        fd_root = fd_site = None
        try:
            _private(parent)
            fd_root = _subdir(parent, self.root.name, create=create)
            _private(fd_root)
            fd_site = _subdir(fd_root, self.site_id, create=create)
            _private(fd_site)
            fcntl.flock(fd_site, fcntl.LOCK_EX)
            # A prior process may have died between journal rename and
            # directory fsync. Settle it before returning replay acknowledgments.
            os.fsync(fd_site)
            yield fd_site
        finally:
            if fd_site is not None:
                os.close(fd_site)
            if fd_root is not None:
                os.close(fd_root)
            os.close(parent)

    def _records(self, fd: int) -> dict[str, BatchState]:
        data = _read_file(fd, "journal.json", MAX_STATE)
        if data is not None:
            return _read_state(data, self.site_id)
        for step in Step:
            try:
                os.stat(step.value, dir_fd=fd, follow_symlinks=False)
            except FileNotFoundError:
                continue
            raise JournalCorrupt("destination exists without a durable journal")
        return {}

    def _write(self, fd: int, records: dict[str, BatchState]) -> None:
        body = {
            "schema": _SCHEMA_VERSION,
            "site_id": self.site_id,
            "entries": {key: _body(record) for key, record in records.items()},
        }
        encoded = _wrap(body)
        if len(encoded) > MAX_STATE:
            raise ValueError("journal exceeds bounded storage")
        _publish(fd, "journal.json", encoded)

    def _check_destinations(self, fd: int, record: BatchState) -> None:
        for index, item in enumerate(record.plan.projections):
            persisted = self._destination(fd, record.plan, item.step)
            if persisted is None:
                if index < record.completed:
                    raise JournalCorrupt("journal completion lacks destination receipt")
            else:
                if index > record.completed:
                    raise JournalCorrupt("unexpected out-of-order projection receipt")
                _validate_receipt(persisted, record.plan, index)

    def _destination(self, site_fd: int, plan: BatchPlan, step: Step) -> bytes | None:
        try:
            destination = _subdir(site_fd, step.value, create=False)
        except FileNotFoundError:
            return None
        try:
            _private(destination)
            return _read_file(destination, _id(plan.key) + ".receipt", MAX_PAYLOAD + 1024)
        finally:
            os.close(destination)

    def _get(self, fd: int, records: dict[str, BatchState], plan: BatchPlan) -> BatchState:
        record = records.get(_id(plan.key))
        if record is None:
            raise ValueError("no durable intent for this batch")
        if record.plan != plan:
            raise JournalConflict("batch manifest or ordered projection plan conflicts")
        self._check_destinations(fd, record)
        return record

    def begin(self, plan: BatchPlan) -> BatchState:
        with self._site(plan, create=True) as fd:
            records = self._records(fd)
            ident = _id(plan.key)
            if ident in records:
                return self._get(fd, records, plan)
            if any(_overlaps(record.plan.key, plan.key) for record in records.values()):
                raise JournalConflict("overlapping batch range in the same stream")
            if len(records) >= MAX_BATCHES:
                raise ValueError("journal batch limit reached")
            if any(self._destination(fd, plan, step) is not None for step in Step):
                raise JournalCorrupt("orphan destination without durable intent")
            record = BatchState(plan)
            records[ident] = record
            self._write(fd, records)
            return record

    def inspect(self, plan: BatchPlan) -> BatchState:
        with self._site(plan) as fd:
            return self._get(fd, self._records(fd), plan)

    def apply(self, plan: BatchPlan, step: Step, payload: bytes) -> BatchState:
        with self._site(plan) as fd:
            records = self._records(fd)
            record = self._get(fd, records, plan)
            steps = tuple(p.step for p in plan.projections)
            if type(step) is not Step or step not in steps:
                raise ValueError("unregistered projection step for this batch")
            index = steps.index(step)
            if index > record.completed:
                raise ValueError("cannot skip a projection step")
            expected = _projection_data(plan, index, payload)
            if index < record.completed:
                return record
            destination = _subdir(fd, step.value, create=True)
            try:
                _private(destination)
                name = _id(plan.key) + ".receipt"
                previous = _read_file(destination, name, MAX_PAYLOAD + 1024)
                if previous is None:
                    _publish(destination, name, expected)
                elif previous != expected:
                    raise JournalConflict("projection replay differs from destination receipt")
                else:
                    # A process may die between rename and directory fsync.
                    os.fsync(destination)
            finally:
                os.close(destination)
            updated = replace(record, completed=record.completed + 1)
            records[_id(plan.key)] = updated
            self._write(fd, records)
            return updated

    def finalize(self, plan: BatchPlan) -> BatchState:
        with self._site(plan) as fd:
            records = self._records(fd)
            record = self._get(fd, records, plan)
            if record.completed != len(plan.projections):
                raise ValueError("cannot finalize an incomplete batch")
            if record.finalized:
                return record
            updated = replace(record, finalized=True)
            records[_id(plan.key)] = updated
            self._write(fd, records)
            return updated
