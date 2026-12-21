"""One-use, operator-controlled construction of a fresh persistent integer V2 site."""

from __future__ import annotations

from contextlib import ExitStack, closing, contextmanager
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import uuid

from netconsole.core.runtime_environment import runtime_mode
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.test_storage import safe_path
from netconsole.core.v2_integer_identity import decode_id, encode_id, require_id
from netconsole.core.v2_static_snapshot_validation import preflight_static_snapshot
from netconsole.repositories import v2_integer_foundation as foundation
from netconsole.storage.v2_windows_capture_acl import _PrivateCaptureAcl
from netconsole.storage.v2_windows_capture_probe import _Win32


PERSISTENT_MARKER_NAME = ".netconsole-v2-persistent"
PERSISTENT_MARKER_KIND = "netconsole-v2-persistent"
PERSISTENT_MARKER_SCHEMA = 1
PERSISTENT_MARKER_PROFILE = "integer-v2"
_HEX16 = re.compile(r"[0-9a-f]{16}")
_HEX32 = re.compile(r"[0-9a-f]{32}")
_HEX64 = re.compile(r"[0-9a-f]{64}")


@dataclass(frozen=True, slots=True)
class IntegerPersistentBootstrapPin:
    """Independent root/site approval; the marker never supplies this pin."""

    root_volume_id: str
    root_file_id: str
    site_id: int | str
    static_snapshot_sha256: str

    def __post_init__(self) -> None:
        if type(self.root_volume_id) is not str or not _HEX16.fullmatch(self.root_volume_id):
            raise ValueError("persistent root volume pin must be lowercase 16-hex")
        if type(self.root_file_id) is not str or not _HEX32.fullmatch(self.root_file_id):
            raise ValueError("persistent root file pin must be lowercase 32-hex")
        if type(self.static_snapshot_sha256) is not str or not _HEX64.fullmatch(self.static_snapshot_sha256):
            raise ValueError("independent Static snapshot digest is required")
        object.__setattr__(self, "site_id", encode_id(decode_id(self.site_id)))

    @property
    def site_id_int(self) -> int:
        return require_id(decode_id(self.site_id))


@dataclass(frozen=True, slots=True)
class IntegerPersistentBootstrapResult:
    site_id: int
    site_directory: Path
    marker: Path


class IntegerPersistentBootstrapOperator:
    """Construct exactly one fresh persistent site after explicit native admission."""

    def __init__(self, root: Path, pin: IntegerPersistentBootstrapPin, static_snapshot: bytes) -> None:
        if not isinstance(root, Path) or type(pin) is not IntegerPersistentBootstrapPin:
            raise ValueError("an explicit persistent root and independent bootstrap pin are required")
        if type(static_snapshot) is not bytes:
            raise ValueError("canonical Static snapshot bytes are required")
        self._root = root
        self._pin = pin
        self._static_snapshot = static_snapshot
        self._used = False

    def construct(self) -> IntegerPersistentBootstrapResult:
        if self._used:
            raise RuntimeError("persistent V2 bootstrap operator is one-use")
        self._used = True
        self._reject_test_promotion()
        site_id = self._pin.site_id_int
        if hashlib.sha256(self._static_snapshot).hexdigest() != self._pin.static_snapshot_sha256:
            raise ValueError("Static snapshot does not match the independently approved digest")
        snapshot = preflight_static_snapshot(self._static_snapshot, expected_site_id=site_id)
        with _open_persistent_root(self._root, self._pin):
            root_marker = self._root / PERSISTENT_MARKER_NAME
            target = self._root / str(site_id)
            _require_fresh_root(self._root, root_marker, target)
            _write_exclusive(root_marker, _marker_bytes(self._pin, state="INCOMPLETE"))
            stage = _new_stage(self._root, site_id)
            foundation._build_integer_site(stage, site_id, snapshot=snapshot)
            _verify_built_site(stage, site_id)
            _require_absent(target)
            os.rename(stage, target)
            _replace_marker(root_marker, _marker_bytes(self._pin, state="READY"))
            return IntegerPersistentBootstrapResult(site_id, target, root_marker)

    @staticmethod
    def _reject_test_promotion() -> None:
        if runtime_mode() is RuntimeMode.TEST or os.environ.get("NETCONSOLE_DEV_REAL_DATA") == "1":
            raise ValueError("persistent V2 bootstrap cannot promote TEST or real-data fixture state")


@contextmanager
def _open_persistent_root(root: Path, pin: IntegerPersistentBootstrapPin):
    if os.name != "nt":
        raise ValueError("persistent V2 bootstrap requires Windows native admission")
    canonical = _canonical_root(root)
    api = _Win32()
    acl = _PrivateCaptureAcl()
    with ExitStack() as held:
        handle, identity = api.open_checked(canonical, held, directory=True, read_control=True)
        api._require_local_ntfs(canonical.anchor, handle)
        acl.check(handle, protected=False)
        actual_volume = f"{int(identity.volume):016x}"
        actual_file = bytes(identity.file_id).hex()
        if (actual_volume, actual_file) != (pin.root_volume_id, pin.root_file_id):
            raise ValueError("persistent root native identity does not match the independent pin")
        yield


def _canonical_root(root: Path) -> Path:
    try:
        canonical = safe_path(root)
    except (OSError, RuntimeError, ValueError) as exc:
        raise ValueError("persistent root must be canonical and free of reparse points") from exc
    if not canonical.is_dir() or os.path.normcase(os.path.normpath(str(canonical))) != os.path.normcase(
        os.path.normpath(str(root.absolute()))
    ):
        raise ValueError("persistent root must be an existing canonical directory")
    return canonical


def _require_fresh_root(root: Path, marker: Path, target: Path) -> None:
    if marker.exists() or marker.is_symlink():
        raise FileExistsError("persistent root marker already exists")
    if target.exists() or target.is_symlink():
        raise FileExistsError("persistent V2 site already exists")
    try:
        next(root.iterdir())
    except StopIteration:
        return
    raise FileExistsError("persistent V2 root is not an empty fresh root")


def _require_absent(path: Path) -> None:
    try:
        path.lstat()
    except FileNotFoundError:
        return
    raise FileExistsError(f"persistent V2 target already exists: {path.name}")


def _new_stage(root: Path, site_id: int) -> Path:
    for _ in range(16):
        stage = root / f".{site_id}.netconsole-v2-persistent-{uuid.uuid4().hex}"
        try:
            stage.mkdir()
        except FileExistsError:
            continue
        return stage
    raise FileExistsError("could not reserve a unique persistent V2 stage")


def _marker_bytes(pin: IntegerPersistentBootstrapPin, *, state: str) -> bytes:
    if state not in {"INCOMPLETE", "READY"}:
        raise ValueError("invalid persistent V2 marker state")
    payload = {
        "kind": PERSISTENT_MARKER_KIND,
        "schema": PERSISTENT_MARKER_SCHEMA,
        "profile": PERSISTENT_MARKER_PROFILE,
        "state": state,
        "root_volume_id": pin.root_volume_id,
        "root_file_id": pin.root_file_id,
        "site_id": pin.site_id,
        "site_schema": foundation._SCHEMA_VERSION,
        "static_snapshot_sha256": pin.static_snapshot_sha256,
    }
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def _write_exclusive(path: Path, data: bytes) -> None:
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags, 0o600)
    try:
        with os.fdopen(fd, "wb") as handle:
            fd = -1
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
    finally:
        if fd != -1:
            os.close(fd)


def _replace_marker(path: Path, data: bytes) -> None:
    temporary = path.with_name(f".{path.name}.ready-{uuid.uuid4().hex}.tmp")
    try:
        _write_exclusive(temporary, data)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _verify_built_site(folder: Path, site_id: int) -> None:
    safe_path(folder)
    expected = {*(f"{domain}.sqlite3" for domain in foundation._STORES), *foundation._DATA_LAYERS, "ready"}
    if {entry.name for entry in folder.iterdir()} != expected:
        raise ValueError("persistent V2 stage has an unexpected foundation inventory")
    for domain in foundation._STORES:
        path = folder / f"{domain}.sqlite3"
        safe_path(path)
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as connection:
            if connection.execute("SELECT site_id,domain,version FROM site_meta").fetchall() != [
                (site_id, domain, foundation._SCHEMA_VERSION)
            ] or connection.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
                raise ValueError("persistent V2 stage failed its foundation verification")


__all__ = [
    "IntegerPersistentBootstrapOperator",
    "IntegerPersistentBootstrapPin",
    "IntegerPersistentBootstrapResult",
    "PERSISTENT_MARKER_NAME",
]
