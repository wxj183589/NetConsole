"""One-use, operator-controlled construction of persistent integer V2 sites."""

from __future__ import annotations

import ctypes
import hashlib
import json
import os
import re
import sqlite3
import uuid
from contextlib import ExitStack, closing, contextmanager
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path

from netconsole.core.runtime_environment import runtime_mode
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.test_storage import safe_path
from netconsole.core.v2_integer_identity import decode_id, encode_id, require_id
from netconsole.core.v2_static_snapshot_validation import preflight_static_snapshot
from netconsole.repositories import v2_integer_foundation as foundation
from netconsole.storage.v2_persistent_bootstrap import (
    HeldPrivateWindowsDirectory, PERSISTENT_COLLECTOR_GUARD_NAME, pin_persistent_windows_root,
)

PERSISTENT_MARKER_NAME = ".netconsole-v2-persistent"
PERSISTENT_MARKER_KIND = "netconsole-v2-persistent"
PERSISTENT_MARKER_SCHEMA = 1
PERSISTENT_MARKER_PROFILE = "integer-v2"
PERSISTENT_ADD_SITE_MARKER_NAME = ".netconsole-v2-site-ready"
_MARKER_READ_LIMIT = 64 * 1024
_MOVEFILE_WRITE_THROUGH = 0x00000008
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
    root_volume_id: str
    root_file_id: str
    site_schema: int
    static_snapshot_sha256: str
    ready_marker_sha256: str
    collector_guard_file_id: str | None = None


class IntegerPersistentBootstrapOperator:
    """Construct exactly one fresh persistent site after explicit native admission."""

    def __init__(self, root: Path, pin: IntegerPersistentBootstrapPin, static_snapshot: bytes, *,
                 split_fit_ap: bool = False) -> None:
        if not isinstance(root, Path) or type(pin) is not IntegerPersistentBootstrapPin:
            raise ValueError("an explicit persistent root and independent bootstrap pin are required")
        if type(static_snapshot) is not bytes:
            raise ValueError("canonical Static snapshot bytes are required")
        self._root = root
        self._pin = pin
        self._static_snapshot = static_snapshot
        self._split_fit_ap = split_fit_ap
        self._used = False

    def construct(self) -> IntegerPersistentBootstrapResult:
        if self._used:
            raise RuntimeError("persistent V2 bootstrap operator is one-use")
        self._used = True
        self._reject_test_promotion()
        site_id = self._pin.site_id_int
        if hashlib.sha256(self._static_snapshot).hexdigest() != self._pin.static_snapshot_sha256:
            raise ValueError("Static snapshot does not match the independently approved digest")
        split = self._split_fit_ap
        version = foundation._SCHEMA_VERSION
        if split:
            from netconsole.repositories.v2_fit_ap_static_schema import FIT_AP_SPLIT_SITE_VERSION, split_fit_ap_static_schema

            version = FIT_AP_SPLIT_SITE_VERSION
            with closing(sqlite3.connect(":memory:")) as db, db:
                db.execute("PRAGMA foreign_keys=ON")
                db.executescript(split_fit_ap_static_schema(foundation._STORES["static"]))
                from netconsole.repositories.v2_typed_fit_ap_target import create_fit_ap_target_schema
                create_fit_ap_target_schema(db)
                foundation._import_fit_ap_split_snapshot(db, site_id, self._static_snapshot)
            snapshot = None
        else:
            snapshot = preflight_static_snapshot(self._static_snapshot, expected_site_id=site_id)
        with _open_persistent_root(self._root, self._pin) as admission:
            root = admission.canonical_root
            root_marker = root / PERSISTENT_MARKER_NAME
            target = root / str(site_id)
            marker_bytes = _marker_bytes(self._pin, state="INCOMPLETE", site_schema=version)
            _require_fresh_root(root, root_marker, target)
            with ExitStack() as marker_held:
                marker_handle = None
                marker_identity = None
                marker_reserved = False
                try:
                    marker_handle, marker_identity = _reserve_incomplete_marker(
                        admission, marker_bytes, marker_held,
                    )
                    marker_reserved = True
                    stage = _new_stage(root, site_id)
                    _verify_staging_directory(admission, stage)
                    foundation._build_integer_site(
                        stage, site_id, snapshot=snapshot, include_formal_quick_ping=True, include_formal_syslog=True,
                        include_formal_heartbeat=True, include_formal_ac_mesh=True, include_formal_mr_mesh=True, include_formal_mr_radio_statistics=True,
                        split_fit_ap_static=split,
                    )
                    if split:
                        with closing(sqlite3.connect((stage / "static.sqlite3").as_uri() + "?mode=rw", uri=True)) as db, db:
                            db.execute("PRAGMA foreign_keys=ON")
                            foundation._import_fit_ap_split_snapshot(db, site_id, self._static_snapshot)
                    stage_id, guard_id = _provision_fresh_collector_guard(admission, stage)
                    _verify_built_site(
                        stage, site_id, require_formal_quick_ping=True, require_formal_syslog=True,
                        require_formal_heartbeat=True, require_formal_ac_mesh=True, require_formal_mr_mesh=True, require_formal_mr_radio_statistics=True,
                        require_collector_guard=True, site_schema=version,
                    )
                    _verify_staging_directory(admission, stage)
                    _rename_no_replace(stage, target)
                    _verify_published_site(admission, target, site_id, stage_id=stage_id, guard_id=guard_id,
                                           site_schema=version)
                    ready_bytes = _marker_bytes(self._pin, state="READY", site_schema=version)
                    _write_marker_handle(marker_handle, ready_bytes)
                    # Windows sharing is symmetric: close the exclusive writer before reopening read-only.
                    marker_held.close()
                    marker_handle = None
                    reopened = _reopen_marker_bytes(admission, root_marker, marker_identity, ready_bytes)
                    ready_marker_sha256 = hashlib.sha256(reopened).hexdigest()
                    return IntegerPersistentBootstrapResult(
                        site_id=site_id,
                        site_directory=target,
                        marker=root_marker,
                        root_volume_id=admission.volume_id,
                        root_file_id=admission.file_id,
                        site_schema=version,
                        static_snapshot_sha256=self._pin.static_snapshot_sha256,
                        ready_marker_sha256=ready_marker_sha256,
                        collector_guard_file_id=guard_id,
                    )
                except BaseException:
                    if marker_reserved:
                        if marker_handle is not None:
                            _write_marker_handle(marker_handle, marker_bytes)
                        else:
                            _restore_incomplete_marker(admission, root_marker, marker_identity, marker_bytes)
                    raise

    @staticmethod
    def _reject_test_promotion() -> None:
        if runtime_mode() is RuntimeMode.TEST or os.environ.get("NETCONSOLE_DEV_REAL_DATA") == "1":
            raise ValueError("persistent V2 bootstrap cannot promote TEST or real-data fixture state")


@dataclass(frozen=True, slots=True)
class IntegerPersistentAddSitePin:
    """Out-of-band primary authorization and the separate new Static import pin."""

    primary: IntegerPersistentBootstrapPin
    candidate: IntegerPersistentBootstrapPin
    primary_ready_marker_sha256: str

    def __post_init__(self) -> None:
        if type(self.primary) is not IntegerPersistentBootstrapPin or type(self.candidate) is not IntegerPersistentBootstrapPin:
            raise ValueError("independently approved primary and candidate site pins are required")
        if (
            (self.primary.root_volume_id, self.primary.root_file_id)
            != (self.candidate.root_volume_id, self.candidate.root_file_id)
            or self.primary.site_id_int == self.candidate.site_id_int
        ):
            raise ValueError("additive V2 site must be distinct and use the approved primary root")
        digest = self.primary_ready_marker_sha256
        if type(digest) is not str or not _HEX64.fullmatch(digest):
            raise ValueError("independent primary READY marker digest is required")


class IntegerPersistentAddSiteOperator:
    """Publish a complete separate site without writing the original root READY marker."""

    def __init__(self, root: Path, pin: IntegerPersistentAddSitePin, static_snapshot: bytes) -> None:
        if not isinstance(root, Path) or type(pin) is not IntegerPersistentAddSitePin:
            raise ValueError("explicit DATA root and independent additive site pin are required")
        if type(static_snapshot) is not bytes:
            raise ValueError("canonical candidate Static snapshot bytes are required")
        self._root = root
        self._pin = pin
        self._snapshot = static_snapshot
        self._used = False

    def construct(self) -> IntegerPersistentBootstrapResult:
        if self._used:
            raise RuntimeError("persistent V2 additive site operator is one-use")
        self._used = True
        IntegerPersistentBootstrapOperator._reject_test_promotion()
        candidate = self._pin.candidate
        site_id = candidate.site_id_int
        if hashlib.sha256(self._snapshot).hexdigest() != candidate.static_snapshot_sha256:
            raise ValueError("candidate Static snapshot does not match the independently approved digest")
        snapshot = preflight_static_snapshot(self._snapshot, expected_site_id=site_id)
        if not snapshot.records.get("site_profile"):
            raise ValueError("additive V2 site requires a verified Static site profile")
        with _open_persistent_root(self._root, candidate) as admission, ExitStack() as held:
            root = admission.canonical_root
            primary_directory = root / str(self._pin.primary.site_id_int)
            target = root / str(site_id)
            _pin_actual_primary_ready(admission, root / PERSISTENT_MARKER_NAME, held, self._pin)
            _pin_additive_directory(admission, primary_directory, held)
            _read_additive_receipt(admission, primary_directory / "ready", held, b"")
            _require_absent(target)
            stage_prefix = f".{site_id}.netconsole-v2-persistent-"
            if any(entry.name.startswith(stage_prefix) for entry in root.iterdir()):
                raise FileExistsError("unfinished additive site staging evidence requires independent review")
            stage = _new_stage(root, site_id)
            _verify_staging_directory(admission, stage)
            foundation._build_integer_site(
                stage, site_id, snapshot=snapshot, include_formal_quick_ping=True,
                include_formal_syslog=True, include_formal_heartbeat=True, include_formal_ac_mesh=True,
                include_formal_mr_mesh=True, include_formal_mr_radio_statistics=True,
            )
            # Fresh additive sites provision the same empty local exclusion
            # guard as a fresh primary; no collector approval is conferred.
            stage_id, guard_id = _provision_fresh_collector_guard(admission, stage)
            _verify_built_site(
                stage, site_id, require_formal_quick_ping=True,
                require_formal_syslog=True, require_formal_heartbeat=True, require_formal_ac_mesh=True,
                require_formal_mr_mesh=True, require_formal_mr_radio_statistics=True, require_collector_guard=True,
            )
            ready_bytes = _additive_ready_bytes(self._pin)
            marker = stage / PERSISTENT_ADD_SITE_MARKER_NAME
            with ExitStack() as stage_held:
                stage_identity = _pin_additive_directory(admission, stage, stage_held)
                if bytes(stage_identity.file_id).hex() != stage_id:
                    raise ValueError("additive V2 stage directory identity changed after guard provisioning")
                guard_identity = _read_additive_receipt(
                    admission, stage / PERSISTENT_COLLECTOR_GUARD_NAME, stage_held, b"",
                )
                if bytes(guard_identity.file_id).hex() != guard_id:
                    raise ValueError("additive V2 stage collector guard identity changed")
                # Keep the directory and empty guard pinned until the READY
                # receipt has been exclusively created and read back.
                _write_exclusive(marker, ready_bytes)
                marker_identity = _read_additive_receipt(admission, marker, stage_held, ready_bytes)
            # No-delete stage handles are released for the atomic same-root
            # move, while the DATA root and primary receipts remain pinned.
            _rename_no_replace(stage, target)
            target_identity = _pin_additive_directory(admission, target, held)
            if bytes(target_identity.file_id) != bytes(stage_identity.file_id):
                raise ValueError("published additive V2 site directory identity changed")
            published_guard = _read_additive_receipt(
                admission, target / PERSISTENT_COLLECTOR_GUARD_NAME, held, b"",
            )
            if bytes(published_guard.file_id).hex() != guard_id:
                raise ValueError("published additive V2 collector guard identity changed")
            marker = target / PERSISTENT_ADD_SITE_MARKER_NAME
            published_identity = _read_additive_receipt(admission, marker, held, ready_bytes)
            if bytes(published_identity.file_id) != bytes(marker_identity.file_id):
                raise ValueError("published additive V2 site receipt identity changed")
            # Do not mutate an operator enrollment here. Only independently
            # enrolling the returned pin can make the new site launchable.
            return IntegerPersistentBootstrapResult(
                site_id=site_id,
                site_directory=target,
                marker=marker,
                root_volume_id=admission.volume_id,
                root_file_id=admission.file_id,
                site_schema=foundation._SCHEMA_VERSION,
                static_snapshot_sha256=candidate.static_snapshot_sha256,
                ready_marker_sha256=hashlib.sha256(ready_bytes).hexdigest(),
                collector_guard_file_id=guard_id,
            )


def _additive_ready_bytes(pin: IntegerPersistentAddSitePin) -> bytes:
    ready = json.loads(_marker_bytes(pin.candidate, state="READY"))
    ready["kind"] = "netconsole-v2-site-ready"
    ready["primary_ready_marker_sha256"] = pin.primary_ready_marker_sha256
    return json.dumps(ready, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def _pin_additive_directory(admission: HeldPrivateWindowsDirectory, directory: Path, held: ExitStack):
    safe_path(directory)
    handle, identity = admission.api.open_checked(directory, held, directory=True, read_control=True)
    admission.acl.check(handle, protected=False)
    if int(identity.volume) != int(admission.volume_id, 16):
        raise ValueError("additive V2 directory crossed the approved DATA volume")
    return identity


def _pin_actual_primary_ready(admission, marker, held, pin):
    """Pin actual primary generation (including optional catalog_generation).

    Never reconstruct mutable marker bytes from a snapshot digest: the
    independently approved receipt is authoritative and the same native
    no-delete/read-only handle remains held through additive publication.
    """
    from netconsole.repositories.v2_persistent_catalog import TrustedV2CatalogEnrollment, _ready_marker

    safe_path(marker)
    handle, identity = admission.api.open_checked(
        marker, held, directory=False, read_control=True, snapshot_reader=True,
    )
    admission.acl.check(handle, protected=False)
    if f"{int(identity.volume):016x}" != admission.volume_id:
        raise ValueError("primary READY marker crossed approved volume")
    raw = admission.api.read_snapshot(handle, admission.api.snapshot_length(handle, _MARKER_READ_LIMIT))
    if hashlib.sha256(raw).hexdigest() != pin.primary_ready_marker_sha256:
        raise ValueError("primary READY marker bytes differ from independently approved digest")
    primary = pin.primary
    enrollment = TrustedV2CatalogEnrollment(
        admission.canonical_root, primary.site_id_int, pin.primary_ready_marker_sha256,
        primary.root_volume_id, primary.root_file_id, primary.static_snapshot_sha256,
    )
    _ready_marker(enrollment, raw, admission.volume_id, admission.file_id)
    if json.dumps(json.loads(raw), sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode() != raw:
        raise ValueError("primary READY marker is not canonical")
    return identity


def _read_additive_receipt(
    admission: HeldPrivateWindowsDirectory, marker: Path, held: ExitStack, expected: bytes,
):
    safe_path(marker)
    handle, identity = admission.api.open_checked(
        marker, held, directory=False, read_control=True, snapshot_reader=True,
    )
    admission.acl.check(handle, protected=False)
    if int(identity.volume) != int(admission.volume_id, 16):
        raise ValueError("additive V2 marker crossed the approved DATA volume")
    raw = admission.api.read_snapshot(handle, admission.api.snapshot_length(handle, _MARKER_READ_LIMIT))
    if raw != expected:
        raise ValueError("approved additive V2 marker bytes differ")
    return identity


@contextmanager
def _open_persistent_root(root: Path, pin: IntegerPersistentBootstrapPin):
    with pin_persistent_windows_root(root) as admission:
        if (admission.volume_id, admission.file_id) != (pin.root_volume_id, pin.root_file_id):
            raise ValueError("persistent root native identity does not match the independent pin")
        yield admission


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


def _reserve_incomplete_marker(
    admission: HeldPrivateWindowsDirectory, marker_bytes: bytes, marker_held: ExitStack,
) -> tuple[int, object]:
    marker = admission.canonical_root / PERSISTENT_MARKER_NAME
    _write_exclusive(marker, marker_bytes)
    entries = tuple(admission.canonical_root.iterdir())
    if {entry.name for entry in entries} != {PERSISTENT_MARKER_NAME}:
        raise FileExistsError("persistent root changed after exclusive marker reservation")
    handle, identity = admission.api.open_checked(
        marker, marker_held, directory=False, read_control=True, raw_writer=True,
    )
    admission.acl.check(handle, protected=False)
    if int(identity.volume) != int(admission.volume_id, 16):
        raise ValueError("persistent marker crossed the pinned root volume")
    if admission.api.read_snapshot(handle, admission.api.snapshot_length(handle, _MARKER_READ_LIMIT)) != marker_bytes:
        raise ValueError("persistent marker bytes changed during admission")
    return handle, identity


def _reopen_marker_bytes(
    admission: HeldPrivateWindowsDirectory, marker: Path, expected_identity: object, expected: bytes,
) -> bytes:
    with ExitStack() as held:
        handle, identity = admission.api.open_checked(
            marker, held, directory=False, read_control=True, snapshot_reader=True,
        )
        admission.acl.check(handle, protected=False)
        if (
            int(identity.volume) != int(admission.volume_id, 16)
            or bytes(identity.file_id) != bytes(expected_identity.file_id)
        ):
            raise ValueError("persistent marker identity changed while reopening")
        data = admission.api.read_snapshot(handle, admission.api.snapshot_length(handle, _MARKER_READ_LIMIT))
        if data != expected:
            raise ValueError("persistent marker bytes changed while reopening")
        return data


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


def _verify_staging_directory(admission: HeldPrivateWindowsDirectory, folder: Path) -> None:
    safe_path(folder)
    with ExitStack() as held:
        handle, identity = admission.api.open_checked(folder, held, directory=True, read_control=True)
        admission.acl.check(handle, protected=False)
        if int(identity.volume) != int(admission.volume_id, 16):
            raise ValueError("persistent staging directory crossed the pinned root volume")


def _rename_no_replace(source: Path, target: Path) -> None:
    if os.name != "nt":
        raise ValueError("persistent V2 publication requires Windows native rename")
    _require_absent(target)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    move = kernel.MoveFileExW
    move.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD]
    move.restype = wintypes.BOOL
    if not move(str(source), str(target), _MOVEFILE_WRITE_THROUGH):
        raise ctypes.WinError(ctypes.get_last_error())


def _provision_fresh_collector_guard(admission: HeldPrivateWindowsDirectory, folder: Path) -> tuple[str, str]:
    """Create the empty local exclusion object, never a collector approval."""
    with ExitStack() as held:
        handle, identity = admission.api.open_checked(folder, held, directory=True, read_control=True)
        admission.acl.check(handle, protected=False)
        stage_id = bytes(identity.file_id).hex()
        if f"{int(identity.volume):016x}" != admission.volume_id or stage_id == admission.file_id:
            raise ValueError("collector guard site is not the approved private stage")
        return stage_id, _create_empty_collector_guard(admission, folder, stage_id)


def _create_empty_collector_guard(admission: HeldPrivateWindowsDirectory, folder: Path, site_file_id: str) -> str:
    """Caller holds an independently approved site directory; CREATE_NEW only."""
    path = folder / PERSISTENT_COLLECTOR_GUARD_NAME
    with ExitStack() as held:
        with ExitStack() as writer:
            handle, identity = admission.api.create_empty_raw_slot(path, writer)
            admission.acl.check(handle, protected=False)
            file_id = bytes(identity.file_id).hex()
            if (
                f"{int(identity.volume):016x}" != admission.volume_id
                or file_id in {admission.file_id, site_file_id}
                or admission.api.snapshot_length(handle, 0) != 0
            ):
                raise ValueError("collector guard creation identity unconfirmed")
            _write_marker_handle(handle, b"")
        handle, reopened = admission.api.open_checked(path, held, directory=False, read_control=True, snapshot_reader=True)
        admission.acl.check(handle, protected=False)
        if (
            reopened.volume != identity.volume or bytes(reopened.file_id) != bytes(identity.file_id)
            or admission.api.snapshot_length(handle, 0) != 0
        ):
            raise ValueError("collector guard creation readback unconfirmed")
        return file_id


def _verify_published_site(
    admission: HeldPrivateWindowsDirectory, folder: Path, site_id: int, *, stage_id: str, guard_id: str,
    site_schema: int = foundation._SCHEMA_VERSION,
) -> None:
    safe_path(folder)
    handle, identity = admission.api.open_checked(
        folder, admission.held, directory=True, read_control=True,
    )
    admission.acl.check(handle, protected=False)
    if int(identity.volume) != int(admission.volume_id, 16) or bytes(identity.file_id).hex() != stage_id:
        raise ValueError("published V2 site identity differs from approved stage")
    guard, identity = admission.api.open_checked(
        folder / PERSISTENT_COLLECTOR_GUARD_NAME, admission.held, directory=False,
        read_control=True, snapshot_reader=True,
    )
    admission.acl.check(guard, protected=False)
    if (
        f"{int(identity.volume):016x}" != admission.volume_id or bytes(identity.file_id).hex() != guard_id
        or admission.api.snapshot_length(guard, 0) != 0
    ):
        raise ValueError("published V2 collector guard differs from approved stage")
    _verify_built_site(
        folder, site_id, require_formal_quick_ping=True, require_formal_syslog=True,
        require_formal_heartbeat=True, require_formal_ac_mesh=True, require_formal_mr_mesh=True,
        require_collector_guard=True, site_schema=site_schema,
    )


def _marker_bytes(pin: IntegerPersistentBootstrapPin, *, state: str, site_schema: int = foundation._SCHEMA_VERSION) -> bytes:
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
        "site_schema": site_schema,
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


def _write_marker_handle(handle: int, data: bytes) -> None:
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    set_pointer = kernel.SetFilePointerEx
    set_pointer.argtypes = [wintypes.HANDLE, ctypes.c_longlong, ctypes.POINTER(ctypes.c_longlong), wintypes.DWORD]
    set_pointer.restype = wintypes.BOOL
    set_end = kernel.SetEndOfFile
    set_end.argtypes = [wintypes.HANDLE]
    set_end.restype = wintypes.BOOL
    write = kernel.WriteFile
    write.argtypes = [
        wintypes.HANDLE, wintypes.LPVOID, wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID,
    ]
    write.restype = wintypes.BOOL
    flush = kernel.FlushFileBuffers
    flush.argtypes = [wintypes.HANDLE]
    flush.restype = wintypes.BOOL

    position = ctypes.c_longlong()
    if not set_pointer(handle, 0, ctypes.byref(position), 0) or not set_end(handle):
        raise ctypes.WinError(ctypes.get_last_error())
    buffer = ctypes.create_string_buffer(data)
    offset = 0
    while offset < len(data):
        written = wintypes.DWORD()
        if not write(handle, ctypes.byref(buffer, offset), len(data) - offset, ctypes.byref(written), None):
            raise ctypes.WinError(ctypes.get_last_error())
        if written.value <= 0:
            raise OSError("Windows marker write made no progress")
        offset += written.value
    if not flush(handle):
        raise ctypes.WinError(ctypes.get_last_error())


def _restore_incomplete_marker(
    admission: HeldPrivateWindowsDirectory, marker: Path, expected_identity: object, data: bytes,
) -> None:
    with ExitStack() as held:
        handle, identity = admission.api.open_checked(
            marker, held, directory=False, read_control=True, raw_writer=True,
        )
        admission.acl.check(handle, protected=False)
        if (
            int(identity.volume) != int(admission.volume_id, 16)
            or bytes(identity.file_id) != bytes(expected_identity.file_id)
        ):
            raise ValueError("persistent marker identity changed while preserving INCOMPLETE evidence")
        _write_marker_handle(handle, data)


def _verify_built_site(
    folder: Path, site_id: int, *, require_formal_quick_ping: bool = False, require_formal_syslog: bool = False,
    require_formal_heartbeat: bool = False, require_formal_ac_mesh: bool = False,
    require_formal_mr_mesh: bool = False, require_formal_mr_radio_statistics: bool = False,
    require_collector_guard: bool = False, site_schema: int = foundation._SCHEMA_VERSION,
) -> None:
    _verify_foundation_inventory(folder, require_collector_guard=require_collector_guard)
    for domain in foundation._STORES:
        path = folder / f"{domain}.sqlite3"
        safe_path(path)
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as connection:
            _verify_foundation_store(connection, site_id, domain, version=site_schema)
            if site_schema != foundation._SCHEMA_VERSION:
                from netconsole.repositories.v2_fit_ap_static_schema import FIT_AP_SPLIT_SITE_VERSION

                if site_schema != FIT_AP_SPLIT_SITE_VERSION or connection.execute("PRAGMA foreign_key_check").fetchone() is not None:
                    raise ValueError("split foundation references or schema rejected")
                if domain == "static":
                    foundation._verify_split_static_ddl(connection)
                # This version's Product session does not install collectors.
                # Legacy collector-specific capability checks do not qualify it.
                continue
            if require_formal_quick_ping and domain in foundation._FORMAL_QUICK_PING_SCHEMA:
                foundation._verify_formal_quick_ping_schema(connection, domain)
            if require_formal_syslog and domain in foundation._FORMAL_SYSLOG_SCHEMA:
                foundation._verify_formal_syslog_schema(connection, domain)
            if require_formal_heartbeat and domain == "history":
                foundation._verify_formal_heartbeat_schema(connection)
            if require_formal_ac_mesh and domain == "history":
                from netconsole.repositories.v2_config_snapshot_schema import _ac_mesh_link_history_schema

                if _ac_mesh_link_history_schema(connection, site_id) != (True, True):
                    raise ValueError("fresh V2 site is missing AC Mesh-Link History")
            if require_formal_mr_mesh and domain == "history":
                from netconsole.repositories.v2_config_snapshot_schema import _mr_mesh_history_schema

                if _mr_mesh_history_schema(connection, site_id) != (True, True):
                    raise ValueError("fresh V2 site is missing MR Mesh-Link History")
            if require_formal_mr_mesh and domain == "dynamic":
                from netconsole.repositories.v2_config_snapshot_schema import _mr_mesh_current_present

                if not _mr_mesh_current_present(connection, site_id):
                    raise ValueError("fresh V2 site is missing MR Mesh-Link Dynamic Current")
            if require_formal_mr_radio_statistics and domain in {"tasks", "history"}:
                from netconsole.repositories.v2_config_snapshot_schema import (
                    _mr_radio_statistics_contract, _mr_radio_statistics_history_stores,
                )

                if domain == "tasks":
                    ready, _, _ = _mr_radio_statistics_contract(
                        connection, "main", "collection_admissions", foundation._CONFIG_SAVE_FORCE_ADMISSION_VARIANTS,
                        foundation._MR_RADIO_STATISTICS_ADMISSION_VARIANTS,
                    )
                else:
                    ready, _, _ = _mr_radio_statistics_contract(
                        connection, "main", "collection_history_index", foundation._CONFIG_SAVE_FORCE_HISTORY_VARIANTS,
                        foundation._MR_RADIO_STATISTICS_HISTORY_VARIANTS,
                    )
                    _mr_radio_statistics_history_stores(connection, "main", ready=True)
                if not ready:
                    raise ValueError("fresh V2 site is missing MR radio statistics")
            if domain == "tasks":
                from netconsole.repositories.v2_product_export_tasks import _check_product_export_tasks_schema
                if not _check_product_export_tasks_schema(connection):
                    raise ValueError("fresh V2 site is missing Product Export Tasks")


def _verify_foundation_inventory(folder: Path, *, require_collector_guard: bool = False) -> None:
    safe_path(folder)
    expected = {*(f"{domain}.sqlite3" for domain in foundation._STORES), *foundation._DATA_LAYERS, "ready"}
    if require_collector_guard:
        expected.add(PERSISTENT_COLLECTOR_GUARD_NAME)
    entries = tuple(folder.iterdir())
    if {entry.name for entry in entries} != expected:
        raise ValueError("persistent V2 stage has an unexpected foundation inventory")
    for entry in entries:
        safe_path(entry)
        if entry.name in foundation._DATA_LAYERS:
            if not entry.is_dir():
                raise ValueError("persistent V2 foundation layer is not a directory")
        elif not entry.is_file():
            raise ValueError("persistent V2 foundation file is not a regular file")


def _verify_foundation_store(connection: sqlite3.Connection, site_id: int, domain: str, *, version: int) -> None:
    if connection.execute("SELECT site_id,domain,version FROM site_meta").fetchall() != [
        (site_id, domain, version)
    ] or connection.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
        raise ValueError("persistent V2 stage failed its foundation verification")
    foundation._verify_fit_ap_subjects_for_site_schema(connection, domain, version=version)


__all__ = [
    "PERSISTENT_MARKER_NAME",
    "PERSISTENT_ADD_SITE_MARKER_NAME",
    "IntegerPersistentAddSiteOperator",
    "IntegerPersistentAddSitePin",
    "IntegerPersistentBootstrapOperator",
    "IntegerPersistentBootstrapPin",
    "IntegerPersistentBootstrapResult",
]
