"""Read-only admission for RC roots under an independently authorised local anchor.

The caller must obtain the anchor from trusted packaged/OS context, not process
arguments, environment, or old configuration. This check does not authorise
a caller, provision an existing directory, or pin a directory for later writes.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import stat
from typing import Mapping


_OWNER_FILE = ".netconsole-rc-owner.json"
_MAX_OWNER_BYTES = 2048
_NAMESPACE = re.compile(r"NetConsoleV2Rc[A-Za-z0-9]+")
_APP_ID = re.compile(r"com\.loveok\.netconsole\.v2rc\.[a-z]+")


class RcStorageRejected(ValueError):
    """No RC storage may be used if this admission fails."""


@dataclass(frozen=True, slots=True)
class RcStorageRoots:
    profile: Path
    backend: Path


def _is_reparse(info: os.stat_result) -> bool:
    return bool(getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _verify_directory(path: Path) -> os.stat_result:
    result = path.lstat()
    if (_is_reparse(result) or not stat.S_ISDIR(result.st_mode)
            or path.resolve(strict=True) != path):
        raise RcStorageRejected("RC directory is not a plain canonical directory")
    return result


def _identity(value: Mapping[str, object]) -> tuple[str, str, str, str]:
    kind, app_id = value.get("artifactKind"), value.get("appId")
    profile, backend = value.get("profileNamespace"), value.get("backendDataNamespace")
    if (type(value.get("schemaVersion")) is not int or value["schemaVersion"] != 1
            or value.get("flavor") != "v2-rc-test"
            or not isinstance(kind, str) or kind not in ("installed", "portable")
            or not isinstance(app_id, str) or not _APP_ID.fullmatch(app_id)
            or not isinstance(profile, str) or not _NAMESPACE.fullmatch(profile)
            or not isinstance(backend, str) or not _NAMESPACE.fullmatch(backend)
            or profile.casefold() == backend.casefold()):
        raise RcStorageRejected("Invalid packaged RC storage identity")
    return kind, app_id, profile, backend


def _verify_owner(path: Path, role: str, kind: str, app_id: str) -> None:
    directory = _verify_directory(path)
    marker = path / _OWNER_FILE
    before = marker.lstat()
    if (_is_reparse(before) or not stat.S_ISREG(before.st_mode)
            or before.st_nlink != 1 or not 0 < before.st_size <= _MAX_OWNER_BYTES):
        raise RcStorageRejected("RC owner file is not a plain bounded file")
    with marker.open("rb") as source:
        opened = os.fstat(source.fileno())
        if (not os.path.samestat(before, opened) or opened.st_nlink != 1
                or _is_reparse(opened)):
            raise RcStorageRejected("RC owner file changed during admission")
        raw = source.read(_MAX_OWNER_BYTES + 1)
    if (len(raw) > _MAX_OWNER_BYTES
            or not os.path.samestat(before, marker.lstat())
            or not os.path.samestat(directory, _verify_directory(path))):
        raise RcStorageRejected("RC ownership changed during admission")
    observed = json.loads(raw)
    expected = {
        "schemaVersion": 1, "flavor": "v2-rc-test", "artifactKind": kind,
        "appId": app_id, "namespace": path.name, "role": role,
    }
    if (not isinstance(observed, dict) or type(observed.get("schemaVersion")) is not int
            or observed != expected):
        raise RcStorageRejected("RC owner file does not match the packaged identity")


def admit_owned_rc_storage(trusted_anchor: Path, packaged_identity: Mapping[str, object]) -> RcStorageRoots:
    """Read only the RC owner markers; never fall back to or create a data root."""
    kind, app_id, profile, backend = _identity(packaged_identity)
    if not trusted_anchor.is_absolute() or trusted_anchor.drive.startswith("\\\\"):
        raise RcStorageRejected("RC storage needs an absolute local anchor")
    roots = RcStorageRoots(profile=trusted_anchor / profile, backend=trusted_anchor / backend)
    try:
        anchor = _verify_directory(trusted_anchor)
        _verify_owner(roots.profile, "profile", kind, app_id)
        _verify_owner(roots.backend, "backend", kind, app_id)
        if not os.path.samestat(anchor, _verify_directory(trusted_anchor)):
            raise RcStorageRejected("RC anchor changed during admission")
    except (OSError, RuntimeError, UnicodeError, json.JSONDecodeError) as exc:
        raise RcStorageRejected("RC storage owner markers could not be verified") from exc
    return roots
