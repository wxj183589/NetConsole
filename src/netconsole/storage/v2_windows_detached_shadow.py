"""Read-only verification of four pinned detached SQLite domains in Windows TEST.

This returns evidence only. It does not mount a data root, authenticate a migration
report, publish a generation, or keep a reader usable after the locks release.
"""

from contextlib import ExitStack
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

from netconsole.core.v2_identity_contract import _hash, _uuid
from netconsole.repositories.v2_shadow import Shadow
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
    slot = pin.slot
    require_windows_test_capture_scope(root, slot)
    directory = root / slot / "v2-shadow"
    shadow = Shadow(directory, pin.site, foundation=pin.foundation, legacy_history=pin.legacy_history)
    names = shadow.registered_files()
    expected_entries = {*names, "ready"}

    def require_inventory() -> None:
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
        handles = {}
        for name in (*names, "ready"):
            fd, identity = api.open_checked(
                directory / name, held, directory=False, read_control=True, snapshot_reader=True,
            )
            if identity.volume != owner.volume:
                raise ValueError("detached shadow file crossed its pinned volume")
            acl.check(fd, protected=False)
            handles[name] = fd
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
        require_inventory()
        return WindowsDetachedShadowEvidence(pin, tuple(sizes))
