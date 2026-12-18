"""POSIX TEST migration publication; does not modify any SQLite or legacy file."""

from __future__ import annotations

import json
import os
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from hashlib import sha256
from pathlib import Path

from netconsole.core.runtime_environment import repository_workspace_root, runtime_mode
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.test_storage import safe_path
from netconsole.core.v2_identity_contract import _hash, _num, _uuid
from netconsole.repositories.v2_shadow import Domain, Shadow
from netconsole.storage.v2_batch_journal import (
    _decode_unique,
    _open_directory,
    _private,
    _publish,
    _read_file,
    _regular,
    _subdir,
)

_LIMIT = 8192
_DB_LIMIT = 2 * 1024**3
_POINTER = "reader.json"
_LEGACY = "legacy.sqlite"
_V1_GENERATION_SCHEMA = 1
_V2_GENERATION_SCHEMA = 2
FOUNDATION_STATIC_PROFILE = "foundation-static-v2"
LEGACY_HISTORY_PROFILE = "legacy-history-v2"
FOUNDATION_LEGACY_PROFILE = "foundation-static-v2-legacy-history-v2"
_PROFILES = {
    None: frozenset(),
    FOUNDATION_STATIC_PROFILE: frozenset({Domain.STATIC}),
    LEGACY_HISTORY_PROFILE: frozenset({Domain.HISTORY}),
    FOUNDATION_LEGACY_PROFILE: frozenset({Domain.STATIC, Domain.HISTORY}),
}
_REPORT_FIELDS = {
    "version",
    "site",
    "legacy_sha256",
    "content_sha256",
    "generation",
    "comparisons",
}


def _encoded(body) -> bytes:
    return json.dumps(
        body, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("ascii")


def _digest(data: bytes) -> str:
    return sha256(data).hexdigest()


def _file_sha(directory_fd: int, name: str, *, sealed: bool = False) -> str:
    file_fd = os.open(
        name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory_fd
    )
    with os.fdopen(file_fd, "rb") as stream:
        before = os.fstat(stream.fileno())
        if not _regular(before) or not 0 < before.st_size <= _DB_LIMIT:
            raise ValueError("snapshot must be a bounded, unshared regular file")
        if sealed and before.st_mode & 0o222:
            raise ValueError("staged database must be sealed read-only")
        result = sha256()
        length = 0
        while block := stream.read(1024 * 1024):
            length += len(block)
            if length > before.st_size:
                raise ValueError("snapshot length changed")
            result.update(block)
        after = os.fstat(stream.fileno())
        if length != before.st_size or (before.st_ctime_ns, before.st_mtime_ns) != (
            after.st_ctime_ns,
            after.st_mtime_ns,
        ):
            raise ValueError("snapshot changed during verification")
        return result.hexdigest()


@dataclass(frozen=True, slots=True)
class GenerationPin:
    """Trust input from the caller, not read from the candidate or pointer."""

    site: str
    generation: str
    schema: int
    legacy_sha256: str
    parity_sha256: str
    # Order: static, dynamic, tasks, history. Pin exact DB bytes, not just counts.
    content_sha256: tuple[str, str, str, str]
    profile: str | None = None

    def __post_init__(self):
        _uuid(self.site)
        _uuid(self.generation)
        if type(self.schema) is not int or not (
            (self.schema == _V1_GENERATION_SCHEMA and self.profile is None)
            or (
                self.schema == _V2_GENERATION_SCHEMA
                and type(self.profile) is str
                and self.profile in _PROFILES
            )
        ):
            raise ValueError("unsupported or missing migration schema profile")
        if type(self.content_sha256) is not tuple or len(self.content_sha256) != 4:
            raise ValueError("four externally pinned database digests required")
        for digest in (self.legacy_sha256, self.parity_sha256, *self.content_sha256):
            _hash(digest)

    @property
    def upgraded_domains(self) -> frozenset[Domain]:
        return _PROFILES[self.profile]

    def manifest(self) -> bytes:
        fields = asdict(self)
        if self.profile is None:
            # Byte-for-byte legacy pin/manifest digest; reader.json wire stays v1.
            del fields["profile"]
            version = 1
        else:
            version = 2
        return _encoded({"manifest_version": version, **fields})


@dataclass(frozen=True, slots=True)
class Ref:
    generation: str
    sha256: str

    def __post_init__(self):
        _uuid(self.generation)
        _hash(self.sha256)

    @classmethod
    def from_pin(cls, pin: GenerationPin):
        return cls(pin.generation, _digest(pin.manifest()))


@dataclass(frozen=True, slots=True)
class Pointer:
    revision: int = 0
    current: Ref | None = None
    previous: Ref | None = None

    def __post_init__(self):
        _num(self.revision, 0)
        if self.current is not None and self.revision == 0:
            raise ValueError("invalid reader revision")
        if self.previous is not None and (
            self.current is None or self.previous.generation == self.current.generation
        ):
            raise ValueError("invalid prior reference")


@dataclass(frozen=True, slots=True)
class Selection:
    """Paths for a closed TEST reader generation; fallback is always explicit."""

    path: Path
    generation: str | None
    fallback: bool = False
    profile: str | None = None


class ShadowSwitch:
    """Publish a single atomically replaced pointer over verified closed snapshots."""

    def __init__(self, root: Path, site: str, legacy_sha256: str):
        self.root = Path(root)
        _uuid(site)
        _hash(legacy_sha256)
        self.site = site
        self.legacy_sha256 = legacy_sha256
        self._path_scope()

    def _path_scope(self):
        if (
            os.name != "posix"
            or runtime_mode() is not RuntimeMode.TEST
            or os.environ.get("NETCONSOLE_ALLOW_PRODUCTION_WRITE") != "0"
        ):
            raise ValueError(
                "publication requires POSIX TEST and explicit production write denial"
            )
        base = safe_path(
            repository_workspace_root() / "test-data" / "NetConsole" / "_runs"
        )
        canonical = safe_path(self.root)
        if not self.root.is_absolute() or not canonical.is_relative_to(base):
            raise ValueError("publication root not inside TEST runs")
        if (
            len(canonical.relative_to(base).parts) < 3
            or canonical.name != "v2-b09-switch"
        ):
            raise ValueError("expected isolated TEST task/run/v2-b09-switch directory")
        active = os.environ.get("NETCONSOLE_DATA_ROOT")
        if not active or not Path(active).is_absolute():
            raise ValueError("active TEST DataRoot required")
        active = Path(active).resolve()
        if active.is_relative_to(canonical) or canonical.is_relative_to(active):
            raise ValueError("publication overlaps active DataRoot")

    @contextmanager
    def _scope(self, *, write=False):
        self._path_scope()
        import fcntl

        fd = _open_directory(self.root)
        try:
            _private(fd)
            fcntl.flock(fd, fcntl.LOCK_EX if write else fcntl.LOCK_SH)
            if write:
                os.fsync(fd)
            yield fd
        finally:
            os.close(fd)

    def _pointer(self, fd: int) -> Pointer:
        raw = _read_file(fd, _POINTER, _LIMIT)
        if raw is None:
            return Pointer()
        try:
            data = _decode_unique(raw)
            prev = data["previous"]
            active = data["current"]
            pointer = Pointer(
                data["revision"],
                Ref(**active) if active is not None else None,
                Ref(**prev) if prev else None,
            )
            if self._serialized(pointer) != raw:
                raise ValueError("pointer integrity or site mismatch")
            return pointer
        except (ValueError, TypeError, KeyError, OverflowError, UnicodeError) as exc:
            raise ValueError("invalid published reader pointer") from exc

    def _serialized(self, pointer: Pointer) -> bytes:
        body = {"version": 1, "site": self.site, **asdict(pointer)}
        return _encoded({**body, "digest": _digest(_encoded(body))})

    def status(self) -> Pointer:
        """Diagnostic only; a pointer is not by itself a generation trust pin."""
        with self._scope() as fd:
            return self._pointer(fd)

    def _legacy(self, fd: int) -> Path:
        for suffix in ("-wal", "-shm", "-journal"):
            try:
                os.stat(_LEGACY + suffix, follow_symlinks=False, dir_fd=fd)
            except FileNotFoundError:
                pass
            else:
                raise ValueError("legacy snapshot must be closed without sidecars")
        if _file_sha(fd, _LEGACY) != self.legacy_sha256:
            raise ValueError("legacy source pin mismatch")
        return self.root / _LEGACY

    def _registered_pin(self, fd: int, reference: Ref) -> GenerationPin:
        raw = _read_file(fd, reference.generation + ".json", _LIMIT)
        if raw is None or _digest(raw) != reference.sha256:
            raise ValueError("registered generation manifest mismatch")
        try:
            fields = _decode_unique(raw)
            del fields["manifest_version"]
            fields["content_sha256"] = tuple(fields["content_sha256"])
            pin = GenerationPin(**fields)
            if (
                (pin.site, pin.legacy_sha256) != (self.site, self.legacy_sha256)
                or Ref.from_pin(pin) != reference
                or pin.manifest() != raw
            ):
                raise ValueError("registered generation is outside its scope")
            return pin
        except (ValueError, KeyError, TypeError, UnicodeError) as exc:
            raise ValueError("invalid registered generation manifest") from exc

    def _verify(self, fd: int, pin: GenerationPin, *, published: bool) -> Path:
        if (
            type(pin) is not GenerationPin
            or pin.site != self.site
            or pin.legacy_sha256 != self.legacy_sha256
        ):
            raise ValueError("trusted site/source mismatch")
        manifest = _read_file(fd, pin.generation + ".json", _LIMIT)
        if (published or manifest is not None) and manifest != pin.manifest():
            raise ValueError("staged generation manifest conflict")
        parent_fd = _subdir(fd, pin.generation, create=False)
        try:
            _private(parent_fd)
            parity = _read_file(parent_fd, "parity.json", _LIMIT)
            if parity is None or _digest(parity) != pin.parity_sha256:
                raise ValueError("comparison report pin mismatch")
            try:
                report = _decode_unique(parity)
                comparisons = report["comparisons"]
                opt_in = pin.profile is not None
                if opt_in and (
                    type(report["schema"]) is not int
                    or report["schema"] != pin.schema
                    or report["profile"] != pin.profile
                ):
                    raise ValueError("comparison schema profile mismatch")
                if (
                    type(report["version"]) is not int
                    or report["version"] != (2 if opt_in else 1)
                    or report["site"] != self.site
                    or report["legacy_sha256"] != pin.legacy_sha256
                    or tuple(report["content_sha256"]) != pin.content_sha256
                    or report["generation"] != pin.generation
                    or type(comparisons) is not dict
                    or not comparisons
                    or set(report)
                    != (
                        _REPORT_FIELDS | {"schema", "profile"}
                        if opt_in
                        else _REPORT_FIELDS
                    )
                    or _encoded(report) != parity
                ):
                    raise ValueError("invalid comparison report")
                for comparison in comparisons.values():
                    if type(comparison) is not list or len(comparison) != 3:
                        raise ValueError("invalid comparison evidence")
                    count, source, target = comparison
                    _num(count, 0)
                    _hash(source)
                    if source != target:
                        raise ValueError("source/target business-field mismatch")
            except (
                ValueError,
                KeyError,
                TypeError,
                UnicodeError,
                AttributeError,
            ) as exc:
                raise ValueError("invalid or failing comparison report") from exc
            data_fd = _subdir(parent_fd, "v2-shadow", create=False)
            try:
                _private(data_fd)
                directory = self.root / pin.generation / "v2-shadow"
                shadow = Shadow(
                    directory,
                    self.site,
                    foundation=Domain.STATIC in pin.upgraded_domains,
                    legacy_history=Domain.HISTORY in pin.upgraded_domains,
                )
                names = shadow.registered_files()

                def contents():
                    return tuple(
                        _file_sha(data_fd, name, sealed=True) for name in names
                    )

                if contents() != pin.content_sha256:
                    raise ValueError("generation content pin mismatch")
                shadow.validated_files()
                if contents() != pin.content_sha256:
                    raise ValueError("generation content changed during validation")
                return directory
            finally:
                os.close(data_fd)
        finally:
            os.close(parent_fd)

    def publish(self, expected: Pointer, candidate: GenerationPin) -> Pointer:
        """CAS publication. The previously active verified selection remains available."""
        with self._scope(write=True) as fd:
            old = self._pointer(fd)
            self._legacy(fd)
            self._verify(fd, candidate, published=False)
            reference = Ref.from_pin(candidate)
            if old.current == reference and (
                old == expected
                or (
                    old.revision == expected.revision + 1
                    and old.previous == expected.current
                )
            ):
                # The current pin is this exact successful CAS (or its retry),
                # never silently recognize it under an unrelated old revision.
                self._verify(fd, candidate, published=True)
                return old
            if old != expected:
                raise ValueError("stale reader pointer")
            if old.previous == reference:
                raise ValueError("use rollback to switch to the preceding generation")
            if (
                old.current is not None
                and not self._registered_pin(fd, old.current).upgraded_domains
                <= candidate.upgraded_domains
            ):
                raise ValueError(
                    "schema downgrade requires an explicit verified rollback"
                )
            result = Pointer(old.revision + 1, reference, old.current)
            name = candidate.generation + ".json"
            if _read_file(fd, name, _LIMIT) is None:
                _publish(fd, name, candidate.manifest())
            _publish(fd, _POINTER, self._serialized(result))
            return result

    def select(
        self, active: GenerationPin | None = None, previous: GenerationPin | None = None
    ) -> Selection:
        """Use caller-owned pins; recover previous/legacy only if active bytes fail verification."""
        with self._scope() as fd:
            pointer = self._pointer(fd)
            if pointer.current is None:
                if active is not None or previous is not None:
                    raise ValueError("unexpected absent reader pointer")
                return Selection(self._legacy(fd), None)
            if active is None or Ref.from_pin(active) != pointer.current:
                raise ValueError("active external pin mismatch")
            try:
                return Selection(
                    self._verify(fd, active, published=True),
                    active.generation,
                    profile=active.profile,
                )
            except (OSError, ValueError):
                if previous is not None and Ref.from_pin(previous) == pointer.previous:
                    return Selection(
                        self._verify(fd, previous, published=True),
                        previous.generation,
                        True,
                        previous.profile,
                    )
                if pointer.previous is None and previous is None:
                    return Selection(self._legacy(fd), None, True)
                raise

    def rollback(self, expected: Pointer, previous: GenerationPin) -> Pointer:
        """Switch back to the prior verified generation without changing any source files."""
        with self._scope(write=True) as fd:
            old = self._pointer(fd)
            if old != expected:
                raise ValueError("stale reader pointer")
            self._verify(fd, previous, published=True)
            reference = Ref.from_pin(previous)
            if old.previous != reference:
                raise ValueError("rollback requires the previously active generation")
            result = Pointer(old.revision + 1, reference)
            _publish(fd, _POINTER, self._serialized(result))
            return result

    def rollback_legacy(self, expected: Pointer) -> Pointer:
        """Explicit old-reader return with a pinned closed legacy and monotonic CAS revision."""
        with self._scope(write=True) as fd:
            old = self._pointer(fd)
            if old != expected or old.current is None:
                raise ValueError("stale or already backed-out reader pointer")
            self._legacy(fd)
            result = Pointer(old.revision + 1)
            _publish(fd, _POINTER, self._serialized(result))
            return result
