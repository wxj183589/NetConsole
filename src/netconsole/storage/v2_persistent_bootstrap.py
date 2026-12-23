"""Shared held NTFS directory admission for independent V2 data/control roles."""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
import os
from pathlib import Path
import re

from netconsole.core.test_storage import safe_path
from netconsole.core.runtime_environment import validate_v2_persistent_root_path
from netconsole.storage.v2_windows_capture_acl import _PrivateCaptureAcl
from netconsole.storage.v2_windows_capture_probe import _Win32

_TEST_OR_OLD_ROOT = {"_runs", "test-data", "netconsoledata", "netconsoledata-dev"}
_V2_ROOT_NAME = "netconsoledata-dev-v2"
_V2_MARKER = ".netconsole-v2-persistent"
PERSISTENT_COLLECTOR_GUARD_NAME = ".netconsole-v2-collector.guard"


@dataclass(frozen=True, slots=True)
class HeldPrivateWindowsDirectory:
    """Identity and native handles valid only within the admission context."""

    canonical_root: Path
    api: _Win32
    acl: _PrivateCaptureAcl
    held: ExitStack
    volume_id: str
    file_id: str


def _windows_available() -> bool:
    return os.name == "nt"


def _canonical_existing_directory(root: Path) -> Path:
    if not isinstance(root, Path) or not root.is_absolute() or root == Path(root.anchor):
        raise ValueError("V2 admission requires an absolute canonical directory")
    if root.drive and re.fullmatch("[a-zA-Z]:", root.drive) is None:
        raise ValueError("V2 admission requires a local drive, not an alias or UNC")
    try:
        canonical = safe_path(root)
    except (OSError, RuntimeError, ValueError) as exc:
        raise ValueError("V2 admission path must be canonical and free of reparse points") from exc
    if not canonical.is_dir() or os.path.normcase(os.path.normpath(str(canonical))) != os.path.normcase(
        os.path.normpath(str(root.absolute()))
    ):
        raise ValueError("V2 admission needs an existing canonical directory")
    return canonical


def _require_role(root: Path, *, operator_profile: bool) -> None:
    if not isinstance(root, Path):
        raise ValueError("V2 admission needs a path")
    names = {part.casefold() for part in root.parts}
    if names & _TEST_OR_OLD_ROOT or operator_profile and _V2_ROOT_NAME in names:
        raise ValueError("V2 storage role cannot overlap TEST or other data roots")


@contextmanager
def _pin_private_windows_directory(
    directory: Path, *, operator_profile: bool, require_protected_acl: bool = True,
) -> Iterator[HeldPrivateWindowsDirectory]:
    _require_role(directory, operator_profile=operator_profile)
    if not operator_profile:
        validate_v2_persistent_root_path(directory)
    if not _windows_available():
        raise ValueError("persistent V2 storage requires Windows native admission")
    canonical = _canonical_existing_directory(directory)
    _require_role(canonical, operator_profile=operator_profile)
    api = _Win32()
    acl = _PrivateCaptureAcl()
    # Same listing/share/ACL/identity checks as the original A3 operator.
    with ExitStack() as held:
        chain = (*reversed(canonical.parents), canonical)
        volume = None
        root_identity = None
        for path in chain:
            handle, identity = api.open_checked(path, held, directory=True, read_control=path == canonical)
            if volume is None:
                api._require_local_ntfs(canonical.anchor, handle)
                volume = int(identity.volume)
            if int(identity.volume) != volume:
                raise ValueError("persistent V2 ancestry crossed a volume boundary")
            if path == canonical:
                acl.check(handle, protected=require_protected_acl)
                root_identity = identity
        if root_identity is None or volume is None:
            raise ValueError("persistent V2 native identity is unavailable")
        if operator_profile:
            for parent in chain:
                try:
                    (parent / _V2_MARKER).lstat()
                except FileNotFoundError:
                    continue
                raise ValueError("operator Catalog profile cannot be in a V2 data root")
        yield HeldPrivateWindowsDirectory(
            canonical, api, acl, held, f"{volume:016x}", bytes(root_identity.file_id).hex(),
        )


@contextmanager
def pin_persistent_windows_root(root: Path) -> Iterator[HeldPrivateWindowsDirectory]:
    """Hold the DATA root; caller compares independently approved identity."""
    with _pin_private_windows_directory(root, operator_profile=False) as admission:
        yield admission


@contextmanager
def pin_operator_private_windows_profile(directory: Path) -> Iterator[HeldPrivateWindowsDirectory]:
    """Hold a dedicated CONTROL profile outside data and TEST trees."""
    with _pin_private_windows_directory(directory, operator_profile=True) as admission:
        yield admission


@contextmanager
def pin_selected_windows_directory(directory: Path) -> Iterator[HeldPrivateWindowsDirectory]:
    """Private ordinary user-selected exchange folder, not persistent CONTROL.

    Native ancestry and private SID checks are unchanged. Inherited private
    directory ACLs are accepted for a single user-selected file action only;
    this does not confer authority to read a protected operator record.
    """
    with _pin_private_windows_directory(
        directory, operator_profile=True, require_protected_acl=False,
    ) as admission:
        yield admission
