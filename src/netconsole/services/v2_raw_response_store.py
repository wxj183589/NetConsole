"""B03 POSIX TEST-only immutable CLI response storage; no production registration."""

from __future__ import annotations

import json
import os
import re
import stat
from dataclasses import asdict, dataclass
from hashlib import sha256
from pathlib import Path

from netconsole.core.atomic_file import atomic_write_bytes
from netconsole.core.interprocess_lock import interprocess_file_lock
from netconsole.core.runtime_environment import production_write_allowed, runtime_mode
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.v2_identity_contract import (
    SCHEMA_VERSION,
    CaptureFormat,
    ObservationEnvelope,
    ObservationKey,
    RawObject,
    ReplayDisposition,
    StreamKey,
    TargetRole,
    classify_replay,
    immutable_metadata_digest,
)

MAX_RESPONSE_BYTES = 4 * 1024 * 1024
_MAX_RECEIPT_BYTES = 4096
PROFILE = "h3c_trackside_test_v1"
_ENCODING = "utf-8"
_SELECTORS = {
    "interfaces": "display interface brief",
    "optical": "display transceiver diagnosis interface",
    "lldp": "display lldp neighbor-information list",
}
COMMANDS = tuple(_SELECTORS.items())
_STAGE = re.compile(
    r"\.(?:[a-f0-9-]{36}-[a-f0-9]{64}-[0-9]+\.bin|[a-f0-9]{64}\.json)"
    r"\.[a-z0-9_]{8}\.tmp\Z"
)


class RawResponseIntegrityError(ValueError):
    """Previously published receipt or raw bytes failed verification."""


class RawResponseConflict(ValueError):
    """The existing immutable observation cannot be replaced."""


@dataclass(frozen=True, slots=True)
class DurableResponse:
    observation: ObservationEnvelope
    selector: str
    response_bytes: bytes

    @property
    def response_text(self) -> str:
        return self.response_bytes.decode(_ENCODING, errors="strict")


def _wire(obj: object) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")


def _key_wire(key: ObservationKey) -> dict:
    return {**asdict(key.stream), "sequence": key.sequence}


def _metadata(selector: str) -> dict:
    return {
        "selector": selector,
        "command": _SELECTORS[selector],
        "encoding": _ENCODING,
        "origin": "mocked_adapter_text",
        "device_reported_time": None,
        "received_time": None,
        "device_id": None,
    }


def _make_response(
    key: ObservationKey, selector: str, data: bytes, role: TargetRole
) -> DurableResponse:
    return DurableResponse(
        ObservationEnvelope(
            key=key,
            raw=RawObject.from_bytes(key.stream.site_id, data),
            capture_format=CaptureFormat.CLI_RESPONSE_TEXT,
            source_profile=PROFILE,
            role=role,
            metadata_sha256=immutable_metadata_digest(_metadata(selector)),
        ),
        selector,
        data,
    )


def _receipt(response: DurableResponse) -> bytes:
    envelope = response.observation
    return _wire({
        "schema_version": SCHEMA_VERSION,
        "receipt_kind": "test_cli_response_v1",
        "key": _key_wire(envelope.key),
        "raw": asdict(envelope.raw),
        "capture_format": envelope.capture_format.value,
        "source_profile": envelope.source_profile,
        "role": envelope.role.value,
        "metadata": _metadata(response.selector),
        "metadata_sha256": envelope.metadata_sha256,
    })


def _private_directory(path: Path) -> None:
    info = path.lstat()
    if (
        not stat.S_ISDIR(info.st_mode)
        or info.st_uid != os.geteuid()
        or info.st_mode & 0o077
    ):
        raise ValueError("a private, owned, non-link TEST directory is required")


def _mkdir_private(path: Path) -> None:
    path.mkdir(mode=0o700, exist_ok=True)
    _private_directory(path)


def _sync(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _file_bytes(path: Path, bound: int) -> bytes:
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as file:
        info = os.fstat(file.fileno())
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_nlink != 1
            or info.st_size > bound
        ):
            raise RawResponseIntegrityError("invalid committed file type or size")
        data = file.read(bound + 1)
        if len(data) != info.st_size:
            raise RawResponseIntegrityError("committed file size changed")
        return data


def _publish(path: Path, data: bytes) -> None:
    # Reuse the 8.6 stage/fsync primitive, with no-overwrite publication.
    def link(stage: Path, destination: Path) -> None:
        os.link(stage, destination, follow_symlinks=False)

    atomic_write_bytes(path, data, replace=link)
    _sync(path.parent)


def require_test_runtime() -> None:
    if os.name != "posix":
        raise OSError("the pilot requires POSIX directory fsync")
    if runtime_mode() is not RuntimeMode.TEST or production_write_allowed():
        raise PermissionError("this pilot is limited to TEST mode without production write permission")


def _configured_root() -> Path | None:
    configured = os.environ.get("NETCONSOLE_DATA_ROOT", "").strip()
    if not configured:
        return None
    path = Path(configured).expanduser()
    if not path.is_absolute():
        raise ValueError("invalid configured NetConsole DataRoot")
    return path.resolve()


def test_temp_parent() -> Path:
    """Authorize a temporary TEST workspace before its directory is created."""
    require_test_runtime()
    parent = Path("/tmp")
    if parent.resolve(strict=True) != parent:
        raise ValueError("a non-link /tmp directory is required")
    configured_root = _configured_root()
    if configured_root is not None and parent.is_relative_to(configured_root):
        raise PermissionError("the TEST workspace parent is within configured NetConsole DataRoot")
    return parent


def _guard_workspace(workspace: Path) -> None:
    require_test_runtime()
    if (
        not workspace.is_absolute()
        or not workspace.is_relative_to(Path("/tmp"))
        or workspace == Path("/tmp")
        or workspace.resolve(strict=True) != workspace
    ):
        raise ValueError("use a private absolute non-link /tmp TEST workspace")

    configured_root = _configured_root()
    if configured_root is not None and (
        workspace.is_relative_to(configured_root) or configured_root.is_relative_to(workspace)
    ):
        raise PermissionError("the pilot workspace cannot overlap configured NetConsole DataRoot")
    _private_directory(workspace)


class TestRawResponseStore:
    """One scoped stream view in a dedicated private /tmp TEST workspace.

    Only cooperating writers are supported and filesystem durability is POSIX-only.
    No registry, DataRoot, business DB, device paths or alternate Windows fallback.
    """

    __test__ = False

    def __init__(self, workspace: Path, *, stream: StreamKey) -> None:
        _guard_workspace(workspace)
        if type(stream) is not StreamKey:
            raise ValueError("a typed, authorized TEST stream is required")
        self._workspace = workspace
        self.stream = stream
        self.root = workspace / "TEST-v2b-raw"
        self.objects = self.root / "objects"
        self.receipts = self.root / "receipts"
        self._lock = self.root / ".store.lock"
        _mkdir_private(self.root)
        with self._locked():
            _mkdir_private(self.objects)
            _mkdir_private(self.receipts)
        # Persist newly created directory links before any acknowledgement.
        _sync(self.root)
        directory = workspace
        while True:
            _sync(directory)
            if directory == Path("/tmp"):
                break
            directory = directory.parent

    def _guard_io(self) -> None:
        _guard_workspace(self._workspace)
        for directory in (self.root, self.objects, self.receipts):
            _private_directory(directory)

    def _locked(self):
        try:
            info = self._lock.lstat()
        except FileNotFoundError:
            pass
        else:
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise RawResponseIntegrityError("invalid TEST store lock")
        return interprocess_file_lock(self._lock, timeout_seconds=10)

    def _clear_staging(self) -> None:
        # A process can exit after link but before unlink. Drop only our own
        # known temp names; never remove published raw objects/receipts.
        for directory in (self.objects, self.receipts):
            for path in directory.iterdir():
                if _STAGE.fullmatch(path.name) and stat.S_ISREG(path.lstat().st_mode):
                    path.unlink()

    def _object_path(self, raw: RawObject) -> Path:
        return self.objects / f"{raw.site_id}-{raw.sha256}-{raw.byte_length}.bin"

    def _key_and_path(self, sequence: int) -> tuple[ObservationKey, Path]:
        key = ObservationKey(self.stream, sequence)
        name = sha256(b"netconsole:v2:test-cli-receipt:v1\0" + _wire(_key_wire(key))).hexdigest()
        return key, self.receipts / f"{name}.json"

    def _read(self, key: ObservationKey, path: Path) -> DurableResponse | None:
        try:
            data = _file_bytes(path, _MAX_RECEIPT_BYTES)
        except FileNotFoundError:
            return None
        try:
            decoded = json.loads(data)
            raw = RawObject(**decoded["raw"])
            if raw.site_id != key.stream.site_id or raw.byte_length > MAX_RESPONSE_BYTES:
                raise ValueError("raw object outside this TEST observation scope")
            payload = _file_bytes(self._object_path(raw), raw.byte_length)
            payload.decode(_ENCODING, errors="strict")
            result = _make_response(
                key, decoded["metadata"]["selector"], payload, TargetRole(decoded["role"])
            )
            # Exact canonical round trip rejects duplicate fields, unknown schema,
            # altered identity or metadata, and breaks if payload hashes differ.
            if _receipt(result) != data:
                raise ValueError("canonical receipt mismatch")
            return result
        except (OSError, ValueError, TypeError, KeyError, RecursionError) as exc:
            raise RawResponseIntegrityError("invalid raw response receipt or blob") from exc

    def read(self, sequence: int) -> DurableResponse | None:
        self._guard_io()
        key, path = self._key_and_path(sequence)
        with self._locked():
            self._clear_staging()
            result = self._read(key, path)
            if result is not None:
                _sync(self.objects)
                _sync(self.receipts)
            return result

    def commit(
        self, sequence: int, selector: str, text: str, *, role: TargetRole
    ) -> tuple[DurableResponse, ReplayDisposition]:
        self._guard_io()
        if type(selector) is not str or selector not in _SELECTORS or type(text) is not str:
            raise ValueError("a supported selector and decoded CLI text are required")
        if len(text) > MAX_RESPONSE_BYTES:
            raise ValueError("TEST response length exceeds pilot bound")
        payload = text.encode(_ENCODING, errors="strict")
        if len(payload) > MAX_RESPONSE_BYTES:
            raise ValueError("UTF-8 TEST response exceeds byte bound")

        key, receipt_path = self._key_and_path(sequence)
        result = _make_response(key, selector, payload, role)
        with self._locked():
            self._clear_staging()
            old = self._read(key, receipt_path)
            disposition = classify_replay(old.observation if old else None, result.observation)
            if disposition is ReplayDisposition.CONFLICT:
                raise RawResponseConflict("same observation key with different immutable evidence")
            if disposition is ReplayDisposition.IDENTICAL_REPLAY:
                # Reconfirm visible publication after any uncertain previous return.
                _sync(self.objects)
                _sync(self.receipts)
                return result, disposition

            object_path = self._object_path(result.observation.raw)
            try:
                existing = _file_bytes(object_path, len(payload))
            except FileNotFoundError:
                _publish(object_path, payload)
            else:
                if existing != payload:
                    raise RawResponseIntegrityError("existing raw bytes conflict with the object hash")
                _sync(self.objects)
            # If this fails there is no successful acknowledgement. Verified raw
            # bytes alone are not a receipt; exact replay can complete publication.
            _publish(receipt_path, _receipt(result))
            return result, disposition


# Checked primitives shared with product capture in an explicitly isolated run.
# These do not expose TestRawResponseStore's synthetic metadata or source profile.
require_isolated_raw_workspace = _guard_workspace
ensure_private_raw_directory = _mkdir_private
sync_raw_directory = _sync
