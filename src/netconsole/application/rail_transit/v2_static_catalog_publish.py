"""No-clobber Static export to a separately provisioned, held native folder."""
from contextlib import ExitStack, contextmanager
import json
import os
from pathlib import Path
import re

from netconsole.application.rail_transit.v2_integer_persistent_bootstrap import _new_stage, _rename_no_replace
from netconsole.core.v2_static_snapshot_validation import preflight_static_snapshot
from netconsole.storage.v2_persistent_bootstrap import HeldPrivateWindowsDirectory, pin_operator_private_windows_profile

_TARGET = "catalog-export-target.json"
_FILE = re.compile(r"[\w-][\w -]{0,95}\.json", re.ASCII)
_RESERVED = re.compile(r"(?:CON|PRN|AUX|NUL|COM[0-9]|LPT[0-9])\.json", re.IGNORECASE)


@contextmanager
def open_static_export_destination(operator: Path, data_root: Path):
    """Only the protected operator record can confer destination authority."""
    with pin_operator_private_windows_profile(operator) as control, ExitStack() as held:
        handle, identity = control.api.open_checked(
            operator / _TARGET, held, directory=False, read_control=True, snapshot_reader=True,
        )
        control.acl.check(handle, protected=False)
        if f"{int(identity.volume):016x}" != control.volume_id:
            raise ValueError("Static export receipt crossed authority volume")
        raw = control.api.read_snapshot(handle, control.api.snapshot_length(handle, 4096))
        record = json.loads(raw.decode("utf-8"))
        if (
            type(record) is not dict or record.keys() != {"kind", "schema", "directory", "volume_id", "file_id"}
            or record["kind"] != "netconsole-v2-static-export-target"
            or type(record["schema"]) is not int or record["schema"] != 1
            or type(record["directory"]) is not str
            or json.dumps(record, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8") != raw
            or type(record["volume_id"]) is not str or not re.fullmatch("[0-9a-f]{16}", record["volume_id"])
            or type(record["file_id"]) is not str or not re.fullmatch("[0-9a-f]{32}", record["file_id"])
        ):
            raise ValueError("invalid protected Static export destination")
        target = Path(record["directory"])
        if str(target) != record["directory"] or not target.is_absolute() or any(
            target.is_relative_to(root) or root.is_relative_to(target) for root in (operator, data_root)
        ):
            raise ValueError("Static export destination overlaps an enrolled scope")
        with pin_operator_private_windows_profile(target) as export:
            if (export.volume_id, export.file_id) != (record["volume_id"], record["file_id"]):
                raise ValueError("Static export destination identity changed")
            if any(
                export.canonical_root.is_relative_to(root) or root.is_relative_to(export.canonical_root)
                for root in (control.canonical_root, data_root)
            ):
                raise ValueError("Static export destination overlaps an enrolled scope")
            yield export


class StaticExportPublicationUnconfirmed(OSError):
    """A complete export may already exist; do not delete or blindly retry."""


def publish_static_catalog_export(
    held: HeldPrivateWindowsDirectory, filename: str, data: bytes, *, site_id: int,
) -> None:
    """Never open the final destination for write; publish only complete canonical data."""
    if not isinstance(filename, str) or not _FILE.fullmatch(filename) or _RESERVED.fullmatch(filename):
        raise ValueError("invalid Static Snapshot filename")
    preflight_static_snapshot(data, expected_site_id=site_id)
    _publish_approved_export_bytes(held, filename, data, site_id=site_id)
    # Report "saved" only after a new native snapshot reader verifies the
    # final published file under the same independently pinned parent.
    # Do not delete or overwrite a published path if readback cannot prove it.
    verify_published_static_export(held,filename,data)


def verify_published_static_export(held,filename,data):
    """Only called after successful no-clobber publication; preserve evidence."""
    try:
        with ExitStack() as readback:
            handle, identity = held.api.open_checked(
                held.canonical_root / filename, readback, directory=False, read_control=True, snapshot_reader=True,
            )
            held.acl.check(handle, protected=False)
            if f"{int(identity.volume):016x}" != held.volume_id:
                raise ValueError("published Static snapshot crossed the approved volume")
            if held.api.snapshot_length(handle, len(data)) != len(data):
                raise ValueError("published Static snapshot length differs from the approved bytes")
            if held.api.read_snapshot(handle, len(data)) != data:
                raise ValueError("published Static snapshot readback differs from the approved bytes")
    except (OSError,ValueError,RuntimeError,TypeError) as exc:
        raise StaticExportPublicationUnconfirmed("published Static export not independently confirmed") from exc


def _publish_approved_export_bytes(
    held: HeldPrivateWindowsDirectory, filename: str, data: bytes, *, site_id: int,
) -> None:
    """Internal native no-clobber publication; callers must validate filename and exact payload scope."""
    # Reuse default mkdir beneath the verified parent on Windows: Python
    # 3.13 treats mkdtemp's 0o700 specially instead of inheriting the DACL.
    work = _new_stage(held.canonical_root, site_id)
    staged = work / "snapshot.part"
    identity = None
    published = False
    try:
        with ExitStack() as stage_lease:
            handle, native_id = held.api.open_checked(work, stage_lease, directory=True, read_control=True)
            held.acl.check(handle, protected=False)
            if f"{int(native_id.volume):016x}" != held.volume_id:
                raise ValueError("Static export stage crossed the approved volume")
            with staged.open("xb") as output:
                info = os.fstat(output.fileno())
                identity = info.st_dev, info.st_ino
                output.write(data)
                output.flush()
                os.fsync(output.fileno())
            _rename_no_replace(staged, held.canonical_root / filename)
            published = True
    except OSError as exc:
        if published:
            raise StaticExportPublicationUnconfirmed("published Static export stage release not confirmed") from exc
        raise
    finally:
        # Never recursively remove, or unlink any path not opened by this action.
        try:
            try:
                found = staged.lstat()
            except FileNotFoundError:
                pass
            else:
                if identity is not None and (found.st_dev, found.st_ino) == identity:
                    staged.unlink()
            work.rmdir()
        except OSError as exc:
            if published:
                raise StaticExportPublicationUnconfirmed("published Static export cleanup not confirmed") from exc
            raise
