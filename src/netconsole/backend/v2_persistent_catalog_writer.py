"""Approved writer for the native persistent V2 Static Catalog."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import ExitStack, closing, contextmanager
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re

from netconsole.application.rail_transit.v2_integer_persistent_bootstrap import _write_marker_handle
from netconsole.core.v2_integer_identity import decode_id
from netconsole.repositories.v2_integer_foundation import PersistentIntegerSite, _SCHEMA_VERSION
from netconsole.repositories.v2_persistent_catalog import TrustedV2CatalogEnrollment, _no_live_journals, _rollback_header
from netconsole.storage.v2_catalog_operator_receipt import (
    ApprovedCatalogReceipt, ApprovedCatalogSelection, _protected_profile, read_approved_catalog_receipt,
)
from netconsole.storage.v2_persistent_bootstrap import pin_persistent_windows_root
from netconsole.storage.v2_windows_capture_acl import _PrivateCaptureAcl
from netconsole.storage.v2_windows_capture_probe import _Win32

_MARKER = ".netconsole-v2-persistent"
_MAX_MARKER = 4096
_HEX32 = re.compile(r"[0-9a-f]{32}")


@dataclass(frozen=True, slots=True)
class PersistentCatalogWriteOwner:
    """A first-party write lease bound to one approved primary Catalog launch."""

    enrollment: TrustedV2CatalogEnrollment
    selection: ApprovedCatalogSelection
    receipt: ApprovedCatalogReceipt
    launch_id: str

    def __post_init__(self) -> None:
        if (
            type(self.enrollment) is not TrustedV2CatalogEnrollment
            or type(self.selection) is not ApprovedCatalogSelection
            or type(self.receipt) is not ApprovedCatalogReceipt
            or self.selection.additive
            or self.selection.site_id != self.receipt.site_id
            or self.receipt.primary_site_id is not None
            or self.enrollment.site_id != self.receipt.site_id
            or self.enrollment.root != self.receipt.root
            or self.enrollment.approved_root_volume_id != self.receipt.root_volume_id
            or self.enrollment.approved_root_file_id != self.receipt.root_file_id
            or self.enrollment.approved_snapshot_sha256 != self.receipt.static_snapshot_sha256
            or self.enrollment.approved_snapshot_sha256 is None
            or self.enrollment.approved_ready_marker_sha256 != self.receipt.ready_marker_sha256
            or not isinstance(self.launch_id, str)
            or _HEX32.fullmatch(self.launch_id) is None
        ):
            raise ValueError("persistent Catalog writer requires the exact approved primary scope")

    def matches(self, enrollment: TrustedV2CatalogEnrollment, launch_id: str) -> bool:
        return enrollment == self.enrollment and launch_id == self.launch_id

    @contextmanager
    def open(self) -> Iterator["PersistentCatalogWriteSession"]:
        with pin_persistent_windows_root(self.enrollment.root) as root, ExitStack() as held:
            if (root.volume_id, root.file_id) != (
                self.enrollment.approved_root_volume_id, self.enrollment.approved_root_file_id,
            ):
                raise PermissionError("persistent Catalog writer root identity changed")
            with _protected_profile(self.selection.location.directory) as control:
                if (control.volume_id, control.file_id) != (
                    self.selection.location.volume_id, self.selection.location.file_id,
                ):
                    raise PermissionError("persistent Catalog writer control identity changed")
                current = read_approved_catalog_receipt(
                    self.selection.location, expected_site_id=self.selection.site_id,
                    expected_site_schema=_SCHEMA_VERSION,
                )
                if current != self.receipt:
                    raise PermissionError("persistent Catalog writer approval is stale")
                api = _Win32()
                acl = _PrivateCaptureAcl()
                marker = root.canonical_root / _MARKER
                with ExitStack() as checked:
                    marker_handle, marker_id = api.open_checked(
                        marker, checked, directory=False, read_control=True, snapshot_reader=True,
                    )
                    acl.check(marker_handle, protected=False)
                    raw_marker = api.read_snapshot(marker_handle, api.snapshot_length(marker_handle, _MAX_MARKER))
                if hashlib.sha256(raw_marker).hexdigest() != self.receipt.ready_marker_sha256:
                    raise PermissionError("persistent Catalog writer marker is stale")
                marker_value = _parse_marker(raw_marker, self.enrollment, root.volume_id, root.file_id)
                directory = root.canonical_root / str(self.receipt.site_id)
                directory_handle, directory_id = api.open_checked(
                    directory, held, directory=True, read_control=True,
                )
                acl.check(directory_handle, protected=False)
                static = directory / "static.sqlite3"
                with ExitStack() as checked:
                    static_handle, static_id = api.open_checked(
                        static, checked, directory=False, read_control=True, snapshot_reader=True,
                    )
                    acl.check(static_handle, protected=False)
                    static_bytes = api.read_snapshot(static_handle, api.snapshot_length(static_handle, 1 << 20))
                _no_live_journals(static)
                _rollback_header(static_bytes)
                site = PersistentIntegerSite(root.canonical_root, self.receipt.site_id)
                site.verify_ready()
                yield PersistentCatalogWriteSession(
                    site=site, root=root, control=control, api=api, acl=acl,
                    held=held, marker=marker, marker_id=marker_id,
                    directory_id=directory_id, static_id=static_id,
                    marker_value=marker_value, receipt=self.receipt,
                )


@dataclass(slots=True)
class PersistentCatalogWriteSession:
    site: PersistentIntegerSite
    root: object
    control: object
    api: _Win32
    acl: _PrivateCaptureAcl
    held: ExitStack
    marker: Path
    marker_id: object
    directory_id: object
    static_id: object
    marker_value: dict[str, object]
    receipt: ApprovedCatalogReceipt

    def refresh_generation(self) -> str:
        """Refresh the root and operator receipts after one committed Static transaction."""
        directory = self.site.directory
        static = directory / "static.sqlite3"
        _no_live_journals(static)
        with closing(self.site._open("static")) as db:
            names = {row[0] for row in db.execute(
                "SELECT name FROM sqlite_schema WHERE type='table'",
            )}
        snapshot = self.site.export_static_snapshot(
            include_rail={"rail_segments", "fit_ap_segments"} <= names,
            include_site_profile={"site_profile", "vehicles"} <= names,
            include_collection_config="syslog_settings" in names,
        )
        digest = hashlib.sha256(snapshot).hexdigest()
        marker_value = {**self.marker_value, "static_snapshot_sha256": digest}
        marker_raw = json.dumps(marker_value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
        if len(marker_raw) > _MAX_MARKER:
            raise ValueError("persistent Catalog generation marker is too large")
        self._write_existing(self.marker, self.marker_id, marker_raw)
        ready_digest = hashlib.sha256(marker_raw).hexdigest()
        receipt_path = self.control.canonical_root / "catalog-enrollment.json"
        receipt_raw = self._read_existing(receipt_path)
        value = json.loads(receipt_raw.decode("utf-8"))
        if (
            type(value) is not dict or value.get("site_id") != str(self.receipt.site_id)
            or value.get("ready_marker_sha256") != self.receipt.ready_marker_sha256
            or value.get("static_snapshot_sha256") != self.receipt.static_snapshot_sha256
        ):
            raise PermissionError("persistent Catalog writer receipt changed during update")
        value["static_snapshot_sha256"] = digest
        value["ready_marker_sha256"] = ready_digest
        updated_receipt = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
        self._write_existing(receipt_path, None, updated_receipt)
        grant_path = self.control.canonical_root / "product-catalog-write-approval.json"
        try:
            grant_raw = self._read_existing(grant_path)
        except FileNotFoundError:
            grant_raw = None
        if grant_raw is not None:
            grant = json.loads(grant_raw.decode("utf-8"))
            if (
                type(grant) is not dict
                or grant.keys() != {"kind", "schema", "site_id", "root_volume_id", "root_file_id", "ready_marker_sha256"}
                or grant["kind"] != "netconsole-v2-product-catalog-write-approval"
                or grant["schema"] != 1
                or grant["site_id"] != str(self.receipt.site_id)
                or grant["root_volume_id"] != self.receipt.root_volume_id
                or grant["root_file_id"] != self.receipt.root_file_id
                or grant["ready_marker_sha256"] != self.receipt.ready_marker_sha256
            ):
                raise PermissionError("persistent Catalog writer grant changed during update")
            grant["ready_marker_sha256"] = ready_digest
            updated_grant = json.dumps(grant, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
            self._write_existing(grant_path, None, updated_grant)
        self.marker_value = marker_value
        self.receipt = ApprovedCatalogReceipt(
            self.receipt.root, self.receipt.root_volume_id, self.receipt.root_file_id,
            self.receipt.site_id, self.receipt.site_schema, digest, ready_digest,
        )
        return digest

    def _read_existing(self, path: Path) -> bytes:
        with ExitStack() as checked:
            handle, identity = self.api.open_checked(
                path, checked, directory=False, read_control=True, snapshot_reader=True,
            )
            self.acl.check(handle, protected=False)
            if _volume_id(identity.volume) != self.root.volume_id:
                raise PermissionError("persistent Catalog receipt crossed its approved volume")
            return self.api.read_snapshot(handle, self.api.snapshot_length(handle, _MAX_MARKER))

    def _write_existing(self, path: Path, expected_id: object | None, data: bytes) -> None:
        with ExitStack() as writer:
            handle, identity = self.api.open_checked(
                path, writer, directory=False, read_control=True, raw_writer=True,
            )
            self.acl.check(handle, protected=False)
            if _volume_id(identity.volume) != self.root.volume_id or (
                expected_id is not None and bytes(identity.file_id) != bytes(expected_id.file_id)
            ):
                raise PermissionError("persistent Catalog receipt identity changed")
            _write_marker_handle(handle, data)


def _parse_marker(raw: bytes, enrollment: TrustedV2CatalogEnrollment, volume: str, root_id: str) -> dict[str, object]:
    try:
        value = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise PermissionError("persistent Catalog marker is invalid") from exc
    if (
        type(value) is not dict or value.get("kind") != "netconsole-v2-persistent"
        or value.get("schema") != 1 or value.get("profile") != "integer-v2"
        or value.get("state") != "READY" or value.get("site_schema") != _SCHEMA_VERSION
        or decode_id(value.get("site_id")) != enrollment.site_id
        or value.get("root_volume_id") != volume or value.get("root_file_id") != root_id
        or value.get("static_snapshot_sha256") != enrollment.approved_snapshot_sha256
        or json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode() != raw
    ):
        raise PermissionError("persistent Catalog marker does not match the approved scope")
    return value


def _volume_id(value: object) -> str:
    return f"{int(value):016x}"


__all__ = ["PersistentCatalogWriteOwner", "PersistentCatalogWriteSession"]
