"""Read-only verification of four pinned detached SQLite domains in Windows TEST.

This exposes evidence and one bounded identity lookup. It does not mount a data root,
authenticate comparison claims, publish a generation, or return a reader.
"""

from contextlib import ExitStack
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

from netconsole.core.v2_identity_contract import _hash, _uuid
from netconsole.repositories.v2_shadow import Domain, Shadow
from netconsole.storage.v2_shadow_switch import (
    MIGRATION_REPORT_LIMIT, GenerationPin, validate_pinned_migration_report,
)
from netconsole.storage.v2_windows_capture_probe import (
    _PrivateCaptureAcl, _Win32, probe_private_windows_capture, require_windows_test_capture_scope,
)

_MAX_DOMAIN_BYTES = 32 * 1024**3


@dataclass(frozen=True, slots=True)
class WindowsDetachedShadowPin:
    site: str
    generation: str
    content_sha256: tuple[str, str, str, str]
    foundation: bool = False
    legacy_history: bool = False

    def __post_init__(self) -> None:
        _uuid(self.site)
        _uuid(self.generation)
        if (
            type(self.content_sha256) is not tuple or len(self.content_sha256) != 4
            or type(self.foundation) is not bool or type(self.legacy_history) is not bool
        ):
            raise ValueError("exact four-domain detached shadow pin required")
        for digest in self.content_sha256:
            _hash(digest)

    @property
    def slot(self) -> str:
        return sha256(f"netconsole.test.detached-shadow.v1:{self.generation}".encode("ascii")).hexdigest()


@dataclass(frozen=True, slots=True)
class WindowsDetachedShadowEvidence:
    pin: WindowsDetachedShadowPin
    domain_bytes: tuple[int, ...]


def verify_windows_test_detached_shadow(root: Path, pin: WindowsDetachedShadowPin) -> WindowsDetachedShadowEvidence:
    if not isinstance(root, Path) or type(pin) is not WindowsDetachedShadowPin:
        raise ValueError("explicit private TEST root and detached shadow pin required")
    sizes, _, _ = _verify_detached_shadow(root, pin, None)
    return WindowsDetachedShadowEvidence(pin, sizes)


@dataclass(frozen=True, slots=True)
class WindowsDetachedMigrationEvidence:
    pin: GenerationPin
    domain_bytes: tuple[int, ...]
    legacy_bytes: int


def verify_windows_test_detached_migration(root: Path, pin: GenerationPin) -> WindowsDetachedMigrationEvidence:
    """Bind sealed TEST evidence to external pins; never publish or enable a reader."""
    shadow_pin = _migration_shadow_pin(root, pin)
    sizes, legacy_bytes, _ = _verify_detached_shadow(root, shadow_pin, pin)
    return WindowsDetachedMigrationEvidence(pin, sizes, legacy_bytes)


def resolve_windows_test_detached_binding(
    root: Path, pin: GenerationPin, authority: str, incarnation: str, domain: str, local_id: int,
) -> str | None:
    """Resolve one Static identity under all native pins; never expose a connection."""
    shadow_pin = _migration_shadow_pin(root, pin)
    _, _, device_id = _verify_detached_shadow(
        root, shadow_pin, pin, binding=(authority, incarnation, domain, local_id),
    )
    return device_id


def _migration_shadow_pin(root: Path, pin: GenerationPin) -> WindowsDetachedShadowPin:
    if not isinstance(root, Path) or type(pin) is not GenerationPin:
        raise ValueError("explicit private TEST root and migration pin required")
    return WindowsDetachedShadowPin(
        pin.site, pin.generation, pin.content_sha256,
        foundation=Domain.STATIC in pin.upgraded_domains,
        legacy_history=Domain.HISTORY in pin.upgraded_domains,
    )


def _verify_detached_shadow(
    root: Path, pin: WindowsDetachedShadowPin, migration: GenerationPin | None,
    *, binding: tuple[str, str, str, int] | None = None,
) -> tuple[tuple[int, ...], int, str | None]:
    if binding is not None and migration is None:
        raise ValueError("a complete migration pin is required for business reads")
    slot = pin.slot
    require_windows_test_capture_scope(root, slot)
    parent = root / slot
    directory = parent / "v2-shadow"
    shadow = Shadow(directory, pin.site, foundation=pin.foundation, legacy_history=pin.legacy_history)
    names = shadow.registered_files()
    expected_entries = {*names, "ready"}

    def require_inventory() -> None:
        if migration is not None and {entry.name for entry in parent.iterdir()} != {
            "legacy.sqlite", "parity.json", "v2-shadow",
        }:
            raise ValueError("detached migration inventory has missing files, sidecars or unexpected entries")
        if {entry.name for entry in directory.iterdir()} != expected_entries:
            raise ValueError("detached shadow inventory has missing files, sidecars or unexpected entries")

    with probe_private_windows_capture(root, slot) as owner, ExitStack() as held:
        api = _Win32()
        acl = _PrivateCaptureAcl()
        dir_handle, dir_id = api.open_checked(directory, held, directory=True, read_control=True)
        if dir_id.volume != owner.volume:
            raise ValueError("detached shadow directory crossed its pinned volume")
        acl.check(dir_handle, protected=False)
        require_inventory()
        def open_snapshot(path: Path) -> int:
            fd, identity = api.open_checked(path, held, directory=False, read_control=True, snapshot_reader=True)
            if identity.volume != owner.volume:
                raise ValueError("detached shadow file crossed its pinned volume")
            acl.check(fd, protected=False)
            return fd

        handles = {name: open_snapshot(directory / name) for name in (*names, "ready")}
        legacy_bytes = 0
        if migration is not None:
            legacy_fd = open_snapshot(parent / "legacy.sqlite")
            report_fd = open_snapshot(parent / "parity.json")
            require_inventory()
            legacy_bytes = api.snapshot_length(legacy_fd, _MAX_DOMAIN_BYTES)
            checksum = sha256()
            if legacy_bytes < 100:
                raise ValueError("detached migration legacy source is not a SQLite snapshot")
            for index, piece in enumerate(api.snapshot_chunks(legacy_fd, legacy_bytes)):
                if index == 0 and (piece[:16] != b"SQLite format 3\x00" or piece[18:20] != b"\x01\x01"):
                    raise ValueError("detached migration legacy source must be a closed DELETE-mode SQLite snapshot")
                checksum.update(piece)
            if checksum.hexdigest() != migration.legacy_sha256:
                raise ValueError("detached migration legacy content pin mismatch")
            report = api.read_snapshot(report_fd, api.snapshot_length(report_fd, MIGRATION_REPORT_LIMIT))
            validate_pinned_migration_report(report, migration)
        require_inventory()
        api.snapshot_length(handles["ready"], 0)
        sizes = []
        for name, digest in zip(names, pin.content_sha256, strict=True):
            fd = handles[name]
            size = api.snapshot_length(fd, _MAX_DOMAIN_BYTES)
            checksum = sha256()
            for piece in api.snapshot_chunks(fd, size):
                checksum.update(piece)
            if checksum.hexdigest() != digest:
                raise ValueError(f"detached shadow content pin mismatch: {name}")
            sizes.append(size)
        shadow._validated_files(immutable_snapshot=True)
        device_id = None
        if binding is not None:
            require_inventory()
            device_id = shadow._device_id_for_binding(*binding, pinned_snapshot=True)
        require_inventory()
        return tuple(sizes), legacy_bytes, device_id
