"""Native directory pins for a pre-existing Windows RC TEST fixture only."""
from contextlib import ExitStack, contextmanager
from enum import Enum
import os
from pathlib import Path
from typing import Iterator

from netconsole.core.runtime_environment import repository_workspace_root, runtime_mode
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.storage.v2_windows_capture_acl import _PrivateCaptureAcl
from netconsole.storage.v2_windows_capture_probe import _DRIVE, _RUN_ID, _Win32

_IS_WINDOWS = os.name == "nt"


class RcTestRole(Enum):
    INSTALLED = "installed"
    PORTABLE = "portable"


def _test_run(role: RcTestRole, run_id: str) -> Path:
    if (
        not _IS_WINDOWS or runtime_mode() is not RuntimeMode.TEST
        or os.environ.get("NETCONSOLE_RUNTIME_MODE") != "test"
        or os.environ.get("NETCONSOLE_STORAGE_MODE") != "isolated_test"
        or os.environ.get("NETCONSOLE_COLLECTION_MODE") != "disabled"
        or os.environ.get("NETCONSOLE_ALLOW_PRODUCTION_WRITE") != "0"
        or os.environ.get("NETCONSOLE_DEV_REAL_DATA") not in (None, "0")
        or "NETCONSOLE_DATA_ROOT" in os.environ or "NETCONSOLE_RUNTIME_ROOT" in os.environ
    ):
        raise ValueError("Windows RC directory preflight requires unoverridden isolated TEST")
    if type(role) is not RcTestRole or type(run_id) is not str or len(run_id) > 48 or not _RUN_ID.fullmatch(run_id):
        raise ValueError("explicit RC TEST role and safe run name required")
    base = repository_workspace_root() / "test-data" / "NetConsole" / "_runs" / "rc-owner"
    if (
        not base.is_absolute() or not _DRIVE.fullmatch(base.drive)
        or any(part in (".", "..") or ":" in part or part.endswith((".", " ")) for part in base.parts[1:])
    ):
        raise ValueError("RC TEST preflight requires an unaliased local drive")
    return base / run_id


@contextmanager
def pin_windows_rc_test_directories(role: RcTestRole, run_id: str) -> Iterator[None]:
    """Hold pre-existing native directory identities within this lexical scope.

    This creates nothing and does not attest package, process, launch, site,
    or child authority. In particular, no paths or handle tokens are returned.
    """
    run = _test_run(role, run_id)
    active = run / f"active-{role.value}"
    profile = run / f"profile-{role.value}"
    api, acl = _Win32(), _PrivateCaptureAcl()
    with ExitStack() as owned:
        chain = tuple(reversed(run.parents))
        drive_handle, drive_id = api.open_checked(chain[0], owned, directory=True)
        api._require_local_ntfs(chain[0].anchor, drive_handle)
        for path in chain[1:]:
            _, identity = api.open_checked(path, owned, directory=True)
            if identity.volume != drive_id.volume:
                raise ValueError("RC TEST path crossed a volume boundary")
        owned_ids = set()
        for path in (run, active, profile):
            handle, identity = api.open_checked(path, owned, directory=True, read_control=True)
            if identity.volume != drive_id.volume:
                raise ValueError("RC TEST path crossed a volume boundary")
            value = bytes(identity.file_id)
            if value in owned_ids:
                raise ValueError("RC TEST run, active and profile must be distinct directories")
            owned_ids.add(value)
            acl.check(handle, protected=True)
        yield
