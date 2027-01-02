"""Exact product Host proof handoff for one independently approved Syslog run."""

from contextlib import ExitStack
import json

from netconsole.application.rail_transit.v2_integer_persistent_bootstrap import _write_marker_handle
from netconsole.application.rail_transit.v2_integer_syslog_desktop import NativeSyslogDesktopHandoff
from netconsole.application.rail_transit.v2_persistent_syslog_history import (
    PublishedSyslogFact, TrustedPersistentSyslogHistory, publish_closed_syslog_history,
    read_closed_syslog_history, read_closed_syslog_history_raw,
)
from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object
from netconsole.application.rail_transit.v2_persistent_syslog_raw_run import (
    ClosedSyslogRawRun, PersistedSyslogBatch, RetainedSyslogSegment,
    TrustedPersistentSyslogRawRun,
    _create_file,
)
from netconsole.application.rail_transit.v2_persistent_syslog_segment import (
    PersistentSyslogSeal, TrustedPersistentSyslogSegment, _canonical, _identity,
)
from netconsole.core.v2_integer_identity import SQLITE_MAX_ID, decode_id, encode_id, require_id
from netconsole.repositories.v2_persistent_collection_tasks import CollectionAdmission
from netconsole.storage.v2_catalog_operator_receipt import (
    ApprovedCatalogReceipt,
    TrustedCatalogReceiptLocation,
    _hex,
    _protected_profile,
)

_LIMIT = 2048


def _runtime_syslog_proof_prefix(site_id, run_id, launch_id):
    return f"syslog-runtime-site-{site_id}-run-{run_id}-{launch_id}"


def verify_native_syslog_enrollment(raw: TrustedPersistentSyslogRawRun, receipt: ApprovedCatalogReceipt, *, runtime_namespace: bool = False) -> None:
    enrollment = raw.reservation.enrollment
    if (
        (receipt.primary_site_id is not None and not runtime_namespace)
        or (enrollment.root, enrollment.site_id, enrollment.approved_root_volume_id,
            enrollment.approved_root_file_id, enrollment.approved_snapshot_sha256,
            enrollment.approved_ready_marker_sha256, enrollment.primary_site_id, enrollment.approved_primary_marker_sha256)
        != (receipt.root, receipt.site_id, receipt.root_volume_id, receipt.root_file_id,
            receipt.static_snapshot_sha256, receipt.ready_marker_sha256, receipt.primary_site_id,
            receipt.primary_ready_marker_sha256)
    ):
        raise PermissionError("native Syslog run enrollment differs from exact product Catalog receipt")


class ProtectedSyslogSegmentEvidence:
    """Write one small immutable proof per segment to a separately approved profile.

    This accepts authority from the Host only, never from its data directory,
    the revision-only grant, renderer input or a pre-existing same-name file.
    No directory or backlog is created in memory and no record can be reused.
    """

    def __init__(self, raw: TrustedPersistentSyslogRawRun, location: TrustedCatalogReceiptLocation, launch_id: str, *, runtime_namespace: bool = False):
        if type(raw) is not TrustedPersistentSyslogRawRun or type(location) is not TrustedCatalogReceiptLocation:
            raise ValueError("independently approved Syslog evidence location required")
        if not _hex(launch_id, 32):
            raise ValueError("independently approved Syslog launch required")
        self._raw = raw
        self._location = location
        self._launch = launch_id
        if type(runtime_namespace) is not bool:
            raise ValueError("invalid runtime proof namespace")
        self._runtime_namespace = runtime_namespace
        self._prefix = (_runtime_syslog_proof_prefix(raw.scope.site_id, raw.scope.run_id, launch_id)
                        if runtime_namespace else f"syslog-{launch_id}")

    def _file(self, batch, *, admission=None):
        raw = self._raw
        slot, seal = batch.slot, batch.seal
        if (
            type(batch) not in {PersistedSyslogBatch, RetainedSyslogSegment}
            or (slot.reservation, slot.scope, slot.settings_revision, slot.raw_layer_id)
            != (raw.reservation, raw.scope, raw.settings_revision, raw.raw_layer_id)
        ):
            raise PermissionError("Syslog segment evidence differs from approved run")
        if admission is not None:
            if (not self._runtime_namespace or type(admission) is not CollectionAdmission
                or (admission.site_id,admission.operation,admission.source_id,admission.generation_id,
                    admission.device_id,admission.address_id,admission.role)
                != (raw.scope.site_id,"SYSLOG",None,None,None,None,None)):
                raise PermissionError("Syslog segment Task admission scope differs")
            require_id(admission.task_id);require_id(admission.session_id)
        data = _canonical({
            "kind": "netconsole-v2-product-syslog-segment-proof",
            "schema": 2 if admission is not None else 1,
            **({"task_id":encode_id(admission.task_id),"task_session_id":encode_id(admission.session_id)}
               if admission is not None else {}),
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
        name = f"{self._prefix}-{slot.segment_id}.proof"
        return self._location.directory / name, data

    def retain(self, batch: PersistedSyslogBatch) -> None:
        # Ordinary native runtime already persisted this exact admission
        # before Raw allocation. Bind it in the same independent proof
        # before acknowledging the segment, not in a second DB transaction.
        admission=batch.admission if self._runtime_namespace else None
        if self._runtime_namespace and admission is None:
            raise PermissionError("ordinary Syslog proof requires its actual committed Task admission")
        path, data = self._file(batch,admission=admission)
        self._write(path, data, {batch.slot.raw_file_id, batch.slot.receipt_file_id, batch.slot.run_directory_id})

    def _write(self, path, data, forbidden: set[str]) -> None:
        location = self._location
        with _protected_profile(location.directory) as profile, ExitStack() as read:
            if (profile.volume_id, profile.file_id) != (location.volume_id, location.file_id):
                raise PermissionError("Syslog evidence profile identity changed")
            with ExitStack() as write:
                handle, file_id = _create_file(
                    profile, path, write,
                    {location.file_id, *forbidden},
                )
                _write_marker_handle(handle, data)
            handle, reopened_id = _pin_raw_object(profile, path, read)
            if reopened_id != file_id or profile.api.read_snapshot(
                handle, profile.api.snapshot_length(handle, _LIMIT),
            ) != data:
                raise ValueError("Syslog proof changed after native flush")

    def verify_binding(self, raw: TrustedPersistentSyslogRawRun, launch_id: str) -> None:
        if (raw, launch_id) != (self._raw, self._launch):
            raise PermissionError("native Syslog evidence is bound to a different launch or run")
        location = self._location
        with _protected_profile(location.directory) as profile:
            if (profile.volume_id, profile.file_id) != (location.volume_id, location.file_id):
                raise PermissionError("Syslog evidence profile identity changed")

    def _read(self, segment_id: int):
        """Recover one exact Host proof; neither list nor trust the Raw directory."""
        location, raw = self._location, self._raw
        name = f"{self._prefix}-{require_id(segment_id)}.proof"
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
        admission=None
        if type(value.get("schema")) is int and value["schema"]==2:
            if not {"task_id","task_session_id"}<=value.keys():
                raise ValueError("Syslog segment proof lacks exact Task binding")
            admission=CollectionAdmission(raw.scope.site_id,decode_id(value["task_id"]),
                decode_id(value["task_session_id"]),"SYSLOG",None,None,None,None,None)
        if (
            witness.slot.segment_id != segment_id or self._file(witness,admission=admission)[1] != data
            or file_id in {location.file_id, witness.slot.run_directory_id,
                           witness.slot.raw_file_id, witness.slot.receipt_file_id}
        ):
            raise ValueError("Syslog segment proof differs from requested scope")
        return witness,admission

    def read(self,segment_id:int)->RetainedSyslogSegment:
        # Existing exact proof readers do not depend on a Task binding.
        # Older V2 schema 1 proof remains readable, never used to infer one.
        return self._read(segment_id)[0]

    def read_with_admission(self,segment_id:int):
        """Closed-history reader may accept a pre-binding schema 1 proof."""
        return self._read(segment_id)

    def read_bound_segment(self,segment_id:int):
        """Independently retained Task association, never inferred from segment number."""
        witness,admission=self._read(segment_id)
        if admission is None:
            raise PermissionError("Syslog segment proof lacks confirmed Task identity")
        return witness,admission

    def _closed_file(self, witness: ClosedSyslogRawRun, static_file_id: str, history_file_id: str, *, ready=None):
        raw = self._raw
        enroll = raw.reservation.enrollment
        if ready is None:
            ready = enroll.approved_ready_marker_sha256
        ids = (witness.run_directory_id, witness.marker_file_id, static_file_id, history_file_id)
        pinned = {raw.raw_layer_id, raw.reservation.guard_file_id, enroll.approved_root_file_id}
        if (
            type(witness) is not ClosedSyslogRawRun
            or any(not _hex(value, 32) for value in ids) or len({*ids, *pinned}) != 7
            or any(not _hex(value, 64) for value in (ready, witness.marker_sha256, witness.chain_sha256))
            or type(witness.segments) is not int or type(witness.records) is not int
            or not 0 <= witness.segments <= witness.records <= SQLITE_MAX_ID
            or bool(witness.segments) != bool(witness.records)
        ):
            raise ValueError("exact closed Syslog Raw witness and independent stores required")
        data = _canonical({
            "kind": "netconsole-v2-product-syslog-closed-proof", "schema": 1,
            "launch": self._launch, "scope": [str(i) for i in _identity(raw.scope)],
            "revision": raw.settings_revision, "raw_layer_id": raw.raw_layer_id,
            "root_volume": enroll.approved_root_volume_id, "root_id": enroll.approved_root_file_id,
            "ready": ready, "guard": raw.reservation.guard_file_id,
            "static_id": static_file_id, "history_id": history_file_id,
            "directory_id": witness.run_directory_id, "marker_id": witness.marker_file_id,
            "marker_sha256": witness.marker_sha256, "chain_sha256": witness.chain_sha256,
            "segments": str(witness.segments), "records": str(witness.records),
        })
        if len(data) > _LIMIT:
            raise ValueError("closed Syslog evidence exceeds bounded native proof")
        return self._location.directory / f"{self._prefix}-closed.proof", data, set(ids) | pinned

    def retain_close(self, witness: ClosedSyslogRawRun, static_file_id: str, history_file_id: str) -> None:
        path, data, forbidden = self._closed_file(witness, static_file_id, history_file_id)
        if witness.segments:
            tail = self.read(witness.segments)
            # A producer may not advertise a terminal record count it did not retain.
            TrustedPersistentSyslogHistory(tail.slot, tail.seal, witness, static_file_id, history_file_id)
            forbidden.update((tail.slot.raw_file_id, tail.slot.receipt_file_id))
        self._write(path, data, forbidden)

    def read_close(self, *, static_file_id: str, history_file_id: str, verify_generation=None) -> ClosedSyslogRawRun:
        """Restore only the independently retained successful stop, never infer it from Raw."""
        if verify_generation is not None and not self._runtime_namespace:
            raise PermissionError("Syslog historical generation requires ordinary runtime proof")
        location = self._location
        with _protected_profile(location.directory) as profile, ExitStack() as read:
            if (profile.volume_id, profile.file_id) != (location.volume_id, location.file_id):
                raise PermissionError("Syslog evidence profile identity changed")
            handle, file_id = _pin_raw_object(profile, location.directory / f"{self._prefix}-closed.proof", read)
            data = profile.api.read_snapshot(handle, profile.api.snapshot_length(handle, _LIMIT))
        value = json.loads(data)
        required = {"directory_id", "marker_id", "marker_sha256", "chain_sha256", "segments", "records"}
        if verify_generation is not None:
            required.add("ready")
        if type(value) is not dict or not required <= value.keys():
            raise ValueError("invalid closed Syslog Host proof")
        for key in ("segments", "records"):
            text = value[key]
            if type(text) is not str or not 1 <= len(text) <= 19 or not text.isascii() or not text.isdecimal():
                raise ValueError("invalid closed Syslog Host proof count")
        witness = ClosedSyslogRawRun(
            value["directory_id"], value["marker_id"], value["marker_sha256"],
            int(value["segments"]), int(value["records"]), value["chain_sha256"],
        )
        ready = value["ready"] if verify_generation is not None else None
        _, expected, forbidden = self._closed_file(witness, static_file_id, history_file_id, ready=ready)
        if expected != data or file_id in {location.file_id, *forbidden}:
            raise ValueError("closed Syslog Host proof differs from approved binding")
        if verify_generation is not None:
            verify_generation(ready)
        return witness

    def closed_history_segment(
        self, receipt: ApprovedCatalogReceipt, segment_id: int, *,
        static_file_id: str, history_file_id: str, publish: bool = False,
    ) -> tuple[PublishedSyslogFact, ...]:
        """Cold Host-only projection; the native History repository rechecks Raw and its close marker."""
        verify_native_syslog_enrollment(self._raw, receipt, runtime_namespace=self._runtime_namespace)
        close = self.read_close(static_file_id=static_file_id, history_file_id=history_file_id)
        segment = self.read(segment_id)
        approval = TrustedPersistentSyslogHistory(segment.slot, segment.seal, close, static_file_id, history_file_id)
        project = publish_closed_syslog_history if publish else read_closed_syslog_history
        return project(approval)

    def closed_history_raw_segment(
        self, receipt: ApprovedCatalogReceipt, segment_id: int, *,
        static_file_id: str, history_file_id: str,
    ) -> tuple[bytes, str]:
        """Return Raw bytes only after the same closed-run and segment proofs as History."""
        verify_native_syslog_enrollment(self._raw, receipt, runtime_namespace=self._runtime_namespace)
        close = self.read_close(static_file_id=static_file_id, history_file_id=history_file_id)
        segment = self.read(segment_id)
        TrustedPersistentSyslogHistory(segment.slot, segment.seal, close, static_file_id, history_file_id)
        payload = read_closed_syslog_history_raw(
            TrustedPersistentSyslogHistory(
                segment.slot, segment.seal, close, static_file_id, history_file_id,
            ),
        )
        return payload, segment.seal.raw_sha256

    def make_handoff(
        self, receipt: ApprovedCatalogReceipt, *, static_file_id: str, history_file_id: str,
    ) -> NativeSyslogDesktopHandoff:
        verify_native_syslog_enrollment(self._raw, receipt, runtime_namespace=self._runtime_namespace)
        return NativeSyslogDesktopHandoff(
            self._raw, static_file_id, history_file_id, self.retain, self.retain_close,
            project_after_close=True,
            # Enrolled product History is independently read from durable
            # Tasks/History and retained Host proof; only fixed-grant callers
            # have the narrow, current-owner in-memory evidence query.
            retain_fixed_history_index=not self._runtime_namespace,
        )
