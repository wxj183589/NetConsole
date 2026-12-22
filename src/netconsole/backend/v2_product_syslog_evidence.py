"""Exact product Host proof handoff for one independently approved Syslog run."""

from contextlib import ExitStack
import json

from netconsole.application.rail_transit.v2_integer_persistent_bootstrap import _write_marker_handle
from netconsole.application.rail_transit.v2_integer_syslog_desktop import NativeSyslogDesktopHandoff
from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object
from netconsole.application.rail_transit.v2_persistent_syslog_raw_run import (
    PersistedSyslogBatch, RetainedSyslogSegment,
    TrustedPersistentSyslogRawRun,
    _create_file,
)
from netconsole.application.rail_transit.v2_persistent_syslog_segment import (
    PersistentSyslogSeal, TrustedPersistentSyslogSegment, _canonical, _identity,
)
from netconsole.core.v2_integer_identity import decode_id, encode_id, require_id
from netconsole.storage.v2_catalog_operator_receipt import (
    ApprovedCatalogReceipt,
    TrustedCatalogReceiptLocation,
    _hex,
    _protected_profile,
)

_LIMIT = 2048


def verify_native_syslog_enrollment(raw: TrustedPersistentSyslogRawRun, receipt: ApprovedCatalogReceipt) -> None:
    enrollment = raw.reservation.enrollment
    if (
        receipt.primary_site_id is not None
        or (enrollment.root, enrollment.site_id, enrollment.approved_root_volume_id,
            enrollment.approved_root_file_id, enrollment.approved_snapshot_sha256,
            enrollment.approved_ready_marker_sha256)
        != (receipt.root, receipt.site_id, receipt.root_volume_id, receipt.root_file_id,
            receipt.static_snapshot_sha256, receipt.ready_marker_sha256)
    ):
        raise PermissionError("native Syslog run enrollment differs from exact product Catalog receipt")


class ProtectedSyslogSegmentEvidence:
    """Write one small immutable proof per segment to a separately approved profile.

    This accepts authority from the Host only, never from its data directory,
    the revision-only grant, renderer input or a pre-existing same-name file.
    No directory or backlog is created in memory and no record can be reused.
    """

    def __init__(self, raw: TrustedPersistentSyslogRawRun, location: TrustedCatalogReceiptLocation, launch_id: str):
        if type(raw) is not TrustedPersistentSyslogRawRun or type(location) is not TrustedCatalogReceiptLocation:
            raise ValueError("independently approved Syslog evidence location required")
        if not _hex(launch_id, 32):
            raise ValueError("independently approved Syslog launch required")
        self._raw = raw
        self._location = location
        self._launch = launch_id

    def _file(self, batch):
        raw = self._raw
        slot, seal = batch.slot, batch.seal
        if (
            type(batch) not in {PersistedSyslogBatch, RetainedSyslogSegment}
            or (slot.reservation, slot.scope, slot.settings_revision, slot.raw_layer_id)
            != (raw.reservation, raw.scope, raw.settings_revision, raw.raw_layer_id)
        ):
            raise PermissionError("Syslog segment evidence differs from approved run")
        data = _canonical({
            "kind": "netconsole-v2-product-syslog-segment-proof",
            "schema": 1,
            "launch": self._launch,
            "scope": [str(i) for i in _identity(raw.scope)],
            "revision": raw.settings_revision,
            "segment": encode_id(slot.segment_id),
            "first_sequence": encode_id(slot.first_sequence),
            "count": seal.count,
            "directory_id": slot.run_directory_id,
            "raw_id": slot.raw_file_id,
            "receipt_id": slot.receipt_file_id,
            "raw_sha256": seal.raw_sha256,
            "receipt_sha256": seal.receipt_sha256,
        })
        if len(data) > _LIMIT:
            raise ValueError("Syslog segment evidence exceeds bounded native proof")
        name = f"syslog-{self._launch}-{slot.segment_id}.proof"
        return self._location.directory / name, data

    def retain(self, batch: PersistedSyslogBatch) -> None:
        path, data = self._file(batch)
        location = self._location
        with _protected_profile(location.directory) as profile, ExitStack() as read:
            if (profile.volume_id, profile.file_id) != (location.volume_id, location.file_id):
                raise PermissionError("Syslog evidence profile identity changed")
            with ExitStack() as write:
                handle, file_id = _create_file(
                    profile, path, write,
                    {location.file_id, batch.slot.raw_file_id, batch.slot.receipt_file_id, batch.slot.run_directory_id},
                )
                _write_marker_handle(handle, data)
            handle, reopened_id = _pin_raw_object(profile, path, read)
            if reopened_id != file_id or profile.api.read_snapshot(
                handle, profile.api.snapshot_length(handle, _LIMIT),
            ) != data:
                raise ValueError("Syslog segment proof changed after native flush")

    def verify_binding(self, raw: TrustedPersistentSyslogRawRun, launch_id: str) -> None:
        if (raw, launch_id) != (self._raw, self._launch):
            raise PermissionError("native Syslog evidence is bound to a different launch or run")
        location = self._location
        with _protected_profile(location.directory) as profile:
            if (profile.volume_id, profile.file_id) != (location.volume_id, location.file_id):
                raise PermissionError("Syslog evidence profile identity changed")

    def read(self, segment_id: int) -> RetainedSyslogSegment:
        """Recover one exact Host proof; neither list nor trust the Raw directory."""
        location, raw = self._location, self._raw
        name = f"syslog-{self._launch}-{require_id(segment_id)}.proof"
        with _protected_profile(location.directory) as profile, ExitStack() as read:
            if (profile.volume_id, profile.file_id) != (location.volume_id, location.file_id):
                raise PermissionError("Syslog evidence profile identity changed")
            handle, file_id = _pin_raw_object(profile, location.directory / name, read)
            data = profile.api.read_snapshot(handle, profile.api.snapshot_length(handle, _LIMIT))
        value = json.loads(data)
        if type(value) is not dict or not {
            "segment", "first_sequence", "directory_id", "raw_id", "receipt_id",
            "count", "raw_sha256", "receipt_sha256",
        } <= value.keys():
            raise ValueError("invalid Syslog segment proof")
        witness = RetainedSyslogSegment(
            TrustedPersistentSyslogSegment(
                raw.reservation, raw.scope, raw.settings_revision, decode_id(value["segment"]),
                decode_id(value["first_sequence"]), raw.raw_layer_id, value["directory_id"],
                value["raw_id"], value["receipt_id"],
            ),
            PersistentSyslogSeal(value["count"], value["raw_sha256"], value["receipt_sha256"]),
        )
        if (
            witness.slot.segment_id != segment_id or self._file(witness)[1] != data
            or file_id in {location.file_id, witness.slot.run_directory_id,
                           witness.slot.raw_file_id, witness.slot.receipt_file_id}
        ):
            raise ValueError("Syslog segment proof differs from requested scope")
        return witness

    def make_handoff(
        self, receipt: ApprovedCatalogReceipt, *, static_file_id: str, history_file_id: str,
    ) -> NativeSyslogDesktopHandoff:
        verify_native_syslog_enrollment(self._raw, receipt)
        return NativeSyslogDesktopHandoff(self._raw, static_file_id, history_file_id, self.retain)
