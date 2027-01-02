"""Read exactly one independent operator enrollment for the optional V2 Catalog."""
from __future__ import annotations

from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
import json
from pathlib import Path
import re

from netconsole.core.v2_integer_identity import decode_id, require_id
from netconsole.storage.v2_windows_capture_acl import _PrivateCaptureAcl
from netconsole.storage.v2_windows_capture_probe import _Win32

_RECEIPT = "catalog-enrollment.json"
_MAX_BYTES = 4096
_BOUNDARY_NAMES = {"_runs", "test-data", "netconsoledata", "netconsoledata-dev", "netconsoledata-dev-v2"}
_KEYS = {
    "kind", "schema", "state", "root", "root_volume_id", "root_file_id", "site_id",
    "site_schema", "static_snapshot_sha256", "ready_marker_sha256",
}


def _hex(value: object, width: int) -> bool:
    return type(value) is str and len(value) == width and re.fullmatch("[0-9a-f]+", value) is not None


def _canonical_absolute(path: Path) -> bool:
    return (
        path.is_absolute() and path != Path(path.anchor)
        and all(p not in {".", ".."} and all(c not in p for c in ("\0", ":")) for p in path.parts[1:])
        and not path.drive.startswith(("\\", "//"))
    )


@dataclass(frozen=True, slots=True)
class TrustedCatalogReceiptLocation:
    """Supplied only by the trusted product host, not CLI, environment or UI."""

    directory: Path
    volume_id: str
    file_id: str

    def __post_init__(self) -> None:
        if (
            not isinstance(self.directory, Path) or not _canonical_absolute(self.directory)
            or any(part.casefold() in _BOUNDARY_NAMES for part in self.directory.parts)
            or not _hex(self.volume_id, 16) or not _hex(self.file_id, 32)
        ):
            raise ValueError("independent protected Catalog control profile required")


@dataclass(frozen=True, slots=True)
class ApprovedCatalogReceipt:
    root: Path
    root_volume_id: str
    root_file_id: str
    site_id: int
    site_schema: int
    static_snapshot_sha256: str
    ready_marker_sha256: str
    primary_site_id: int | None = None
    primary_ready_marker_sha256: str | None = None


def _parse(
    raw: bytes, location: TrustedCatalogReceiptLocation, expected_site_id: int, expected_site_schema: int,
    *, additive: bool = False,
) -> ApprovedCatalogReceipt:
    if not 1 <= len(raw) <= _MAX_BYTES:
        raise ValueError("operator Catalog receipt size rejected")
    value = json.loads(raw.decode("utf-8"))

    primary_fields = {"primary_site_id", "primary_ready_marker_sha256"} if additive else set()
    if (
        type(value) is not dict or value.keys() != _KEYS | primary_fields
        or json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8") != raw
        or value["kind"] != "netconsole-v2-catalog-enrollment" or value["state"] != "READY"
        or type(value["schema"]) is not int or value["schema"] != (2 if additive else 1)
        or type(value["site_schema"]) is not int or value["site_schema"] != expected_site_schema
        or decode_id(value["site_id"]) != expected_site_id
        or not _hex(value["root_volume_id"], 16) or not _hex(value["root_file_id"], 32)
        or not _hex(value["static_snapshot_sha256"], 64) or not _hex(value["ready_marker_sha256"], 64)
        or not isinstance(value["root"], str)
    ):
        raise ValueError("operator Catalog receipt has invalid canonical fields")

    # Do not resolve/stat/access the nominated database root here. Actual root
    # physical identity and the marker bytes are checked independently by the
    # later catalog reader, in its own storage lease.
    root = Path(value["root"])
    if (
        str(root) != value["root"] or not _canonical_absolute(root)
        or any(p.casefold() in {"_runs", "test-data", "netconsoledata", "netconsoledata-dev"} for p in root.parts)
        or root.is_relative_to(location.directory) or location.directory.is_relative_to(root)
        or (value["root_volume_id"], value["root_file_id"]) == (location.volume_id, location.file_id)
    ):
        raise ValueError("Catalog operational root must be separate from operator control")

    primary_site_id = decode_id(value["primary_site_id"]) if additive else None
    primary_digest = value["primary_ready_marker_sha256"] if additive else None
    if additive and (
        primary_site_id == expected_site_id or not _hex(primary_digest, 64)
        or primary_digest == value["ready_marker_sha256"]
    ):
        raise ValueError("additive Catalog receipt requires a distinct independently approved primary anchor")

    return ApprovedCatalogReceipt(
        root, value["root_volume_id"], value["root_file_id"], expected_site_id, expected_site_schema,
        value["static_snapshot_sha256"], value["ready_marker_sha256"], primary_site_id, primary_digest,
    )


@contextmanager
def _protected_profile(directory: Path):
    # This specific shared facade must hold the full native ancestry, real
    # owner-only protected DACL, local fixed NTFS, and independently pin its
    # identity. Only the eventual native host may arrange this. There is no
    # alternative filesystem open when the helper is not yet wired.
    try:
        from netconsole.storage.v2_persistent_bootstrap import pin_operator_private_windows_profile
    except ImportError as exc:
        raise RuntimeError("protected Catalog operator profile is not available") from exc
    with pin_operator_private_windows_profile(directory) as identity:
        yield identity


def read_approved_catalog_receipt(
    location: TrustedCatalogReceiptLocation, *, expected_site_id: int, expected_site_schema: int,
    additive: bool = False,
) -> ApprovedCatalogReceipt:
    """Read the exact operator receipt under its independently pinned physical identity."""
    require_id(expected_site_id)
    if type(expected_site_schema) is not int or expected_site_schema < 1:
        raise ValueError("expected Catalog site schema required")
    with _protected_profile(location.directory) as identity, ExitStack() as held:
        if (identity.volume_id, identity.file_id) != (location.volume_id, location.file_id):
            raise ValueError("operator Catalog profile has a different native identity")
        api = _Win32()
        handle, receipt_id = api.open_checked(
            location.directory / _RECEIPT, held, directory=False, read_control=True, snapshot_reader=True,
        )
        _PrivateCaptureAcl().check(handle, protected=False)
        if f"{int(receipt_id.volume):016x}" != identity.volume_id:
            raise ValueError("operator Catalog receipt crossed its approved volume")
        raw = api.read_snapshot(handle, api.snapshot_length(handle, _MAX_BYTES))
        return _parse(raw, location, expected_site_id, expected_site_schema, additive=additive)


@dataclass(frozen=True, slots=True)
class ApprovedCatalogSelection:
    location: TrustedCatalogReceiptLocation
    site_id: int
    additive: bool = False


def read_fixed_catalog_selection(operator_directory: Path) -> ApprovedCatalogSelection:
    """Read the fixed desktop-host selection from a protected authority folder.

    This record pins the distinct receipt directory; it cannot specify any
    path (including the DATA root) or bootstrap an identity from the receipt.
    Only the first-party main process supplies the OS-resolved operator folder.
    """
    if operator_directory.name != "NetConsole-V2-Operator":
        raise ValueError("unexpected Catalog operator profile name")
    with _protected_profile(operator_directory) as authority, ExitStack() as held:
        api = _Win32()
        handle, identity = api.open_checked(
            operator_directory / "catalog-selection.json", held,
            directory=False, read_control=True, snapshot_reader=True,
        )
        _PrivateCaptureAcl().check(handle, protected=False)
        if f"{int(identity.volume):016x}" != authority.volume_id:
            raise ValueError("Catalog selection crossed authority volume")
        raw = api.read_snapshot(handle, api.snapshot_length(handle, _MAX_BYTES))
        value = json.loads(raw.decode("utf-8"))
        if (
            type(value) is not dict or value.keys() != {"kind", "schema", "site_id", "volume_id", "file_id"}
            or json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8") != raw
            or value["kind"] != "netconsole-v2-catalog-selection" or type(value["schema"]) is not int
            or value["schema"] not in {1, 2} or (value["volume_id"], value["file_id"]) == (
                authority.volume_id, authority.file_id,
            )
        ):
            raise ValueError("Catalog selection does not independently pin the control directory")
        site_id = decode_id(value["site_id"])
        additive = value["schema"] == 2
        dirname = f"catalog-control-{site_id}" if additive else "catalog-control"
        return ApprovedCatalogSelection(
            TrustedCatalogReceiptLocation(operator_directory / dirname, value["volume_id"], value["file_id"]),
            site_id,
            additive,
        )


def read_fixed_catalog_roster(operator_directory: Path, primary_site_id: int) -> dict[int, TrustedCatalogReceiptLocation]:
    """Read operator-authorized opaque choices. No DATA path or discovery."""
    require_id(primary_site_id)
    if operator_directory.name != "NetConsole-V2-Operator":
        raise ValueError("unexpected Catalog operator profile name")
    with _protected_profile(operator_directory) as authority, ExitStack() as held:
        api = _Win32()
        handle, identity = api.open_checked(
            operator_directory / "catalog-site-roster.json", held,
            directory=False, read_control=True, snapshot_reader=True,
        )
        _PrivateCaptureAcl().check(handle, protected=False)
        if f"{int(identity.volume):016x}" != authority.volume_id:
            raise ValueError("Catalog roster crossed authority volume")
        raw = api.read_snapshot(handle, api.snapshot_length(handle, _MAX_BYTES))
        value = json.loads(raw.decode("utf-8"))
        if (
            type(value) is not dict or value.keys() != {"kind", "schema", "primary_site_id", "sites"}
            or json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8") != raw
            or value["kind"] != "netconsole-v2-catalog-site-roster"
            or type(value["schema"]) is not int or value["schema"] != 1
            or decode_id(value["primary_site_id"]) != primary_site_id
            or type(value["sites"]) is not list or not 1 <= len(value["sites"]) <= 8
        ):
            raise ValueError("invalid protected Catalog roster")
        roster = {}
        pins = {(authority.volume_id, authority.file_id)}
        for item in value["sites"]:
            if type(item) is not dict or item.keys() != {"site_id", "volume_id", "file_id"}:
                raise ValueError("invalid protected Catalog choice")
            site_id = decode_id(item["site_id"])
            location = TrustedCatalogReceiptLocation(
                operator_directory / f"catalog-control-{site_id}", item["volume_id"], item["file_id"],
            )
            pin = location.volume_id, location.file_id
            if site_id == primary_site_id or site_id in roster or pin in pins:
                raise ValueError("duplicate protected Catalog choice")
            roster[site_id] = location
            pins.add(pin)
        return roster
