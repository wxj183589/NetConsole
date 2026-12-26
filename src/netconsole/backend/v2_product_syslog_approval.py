"""Product-only fixed native Syslog grant reader; never issues a grant or starts I/O."""

from contextlib import ExitStack, closing
from dataclasses import dataclass, replace
from sqlite3 import DatabaseError

from netconsole.application.rail_transit.v2_integer_persistent_collector_lease import (
    ApprovedV2CollectorReservation, _reserve_persistent_v2_collector,
)
from netconsole.application.rail_transit.v2_integer_syslog_desktop import (
    IntegerSyslogDesktopRuntime, TrustedIntegerSyslogDesktopApproval, syslog_listener_revision,
)
from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object
from netconsole.application.rail_transit.v2_persistent_syslog_raw_run import TrustedPersistentSyslogRawRun
from netconsole.backend.v2_product_syslog_evidence import ProtectedSyslogSegmentEvidence
from netconsole.core.v2_integer_identity import decode_id
from netconsole.repositories.v2_integer_foundation import _verify_formal_syslog_schema
from netconsole.repositories.v2_persistent_catalog import TrustedLiveStaticCatalogEnrollment, TrustedV2CatalogEnrollment
from netconsole.repositories.v2_persistent_syslog_facts import read_native_syslog_listener_settings
from netconsole.services.ground_unattended.integer_syslog_ingress import IntegerSyslogRawAdmission
from netconsole.services.local_network_services.syslog_listener_config import SyslogListenerConfig
from netconsole.storage.v2_catalog_operator_receipt import (
    ApprovedCatalogReceipt, ApprovedCatalogSelection, TrustedCatalogReceiptLocation, _hex,
)
from netconsole.storage.v2_host_operator_approval import _hold_product_grant, _read_product_syslog_revision
from netconsole.storage.v2_persistent_bootstrap import pin_persistent_windows_root

_FILENAME = "product-syslog-native-run-approval.json"
_KIND = "netconsole-v2-product-syslog-native-run-approval"
_FIELDS = {
    "kind", "schema", "site_id", "root_volume_id", "root_file_id", "ready_marker_sha256",
    "launch_id", "settings_revision", "run_id", "session_id", "raw_stream_id",
    "guard_file_id", "raw_layer_id", "static_file_id", "history_file_id",
    "evidence_volume_id", "evidence_file_id",
}


@dataclass(frozen=True, slots=True)
class _NativeGrant:
    raw: TrustedPersistentSyslogRawRun
    static: str
    history: str
    proof: TrustedCatalogReceiptLocation
    launch: str


def _read_native_grant(selection, receipt, launch, revision) -> _NativeGrant:
    with _hold_product_grant(selection, receipt, filename=_FILENAME, kind=_KIND, fields=_FIELDS) as (value, _):
        if not _hex(launch, 32) or value["launch_id"] != launch or value["settings_revision"] != revision:
            raise PermissionError("native Syslog approval differs from current launch or saved revision")
        ids = tuple(value[k] for k in ("guard_file_id", "raw_layer_id", "static_file_id", "history_file_id"))
        if any(not _hex(identity, 32) for identity in ids) or len({*ids, receipt.root_file_id}) != 5:
            raise ValueError("native Syslog grant requires distinct DATA identities")
        guard, raw_id, static, history = ids
        enrollment = TrustedV2CatalogEnrollment(
            receipt.root, receipt.site_id, receipt.ready_marker_sha256, receipt.root_volume_id,
            receipt.root_file_id, receipt.static_snapshot_sha256,
        )
        raw = TrustedPersistentSyslogRawRun(
            ApprovedV2CollectorReservation(enrollment, guard),
            IntegerSyslogRawAdmission(receipt.site_id, *(decode_id(value[k]) for k in (
                "run_id", "session_id", "raw_stream_id",
            ))),
            revision, raw_id,
        )
        proof = TrustedCatalogReceiptLocation(
            selection.location.directory / "syslog-evidence", value["evidence_volume_id"], value["evidence_file_id"],
        )
        if (
            (proof.volume_id, proof.file_id) in {
                (selection.location.volume_id, selection.location.file_id),
                *((receipt.root_volume_id, identity) for identity in (*ids, receipt.root_file_id)),
            }
            or (selection.location.volume_id == receipt.root_volume_id
                and selection.location.file_id in {*ids, receipt.root_file_id})
            or receipt.root.is_relative_to(selection.location.directory)
            or selection.location.directory.is_relative_to(receipt.root)
        ):
            raise ValueError("native Syslog grant evidence must be separate from DATA and Catalog")
        return _NativeGrant(raw, static, history, proof, launch)


def _saved_listener(grant: _NativeGrant) -> SyslogListenerConfig:
    enrollment = grant.raw.reservation.enrollment
    with (
        _reserve_persistent_v2_collector(grant.raw.reservation, approved_static_file_id=grant.static) as site,
        pin_persistent_windows_root(enrollment.root) as root,
        ExitStack() as held,
    ):
        if (root.volume_id, root.file_id) != (enrollment.approved_root_volume_id, enrollment.approved_root_file_id):
            raise PermissionError("native Syslog DATA root identity changed")
        _, raw = _pin_raw_object(root, site.directory / "raw", held, directory=True)
        _, history = _pin_raw_object(root, site.directory / "history.sqlite3", held)
        if (raw, history) != (grant.raw.raw_layer_id, grant.history):
            raise PermissionError("native Syslog DATA store identities changed")
        with closing(site._open("history")) as db:
            _verify_formal_syslog_schema(db, "history")
        address, port, tcp, udp = read_native_syslog_listener_settings(site)
        config = SyslogListenerConfig(address=address, port=port, tcp_enabled=tcp, udp_enabled=udp)
        if syslog_listener_revision(site.site_id, config) != grant.raw.settings_revision:
            raise PermissionError("native Syslog listener settings changed")
        return config


def build_product_native_syslog_approval(
    selection: ApprovedCatalogSelection, receipt: ApprovedCatalogReceipt, launch: str, revision: str, *,
    expected_grant: _NativeGrant | None = None,
) -> TrustedIntegerSyslogDesktopApproval:
    grant = _read_native_grant(selection, receipt, launch, revision)
    if expected_grant is not None and grant != expected_grant:
        raise PermissionError("native Syslog grant differs from bound launch")
    config = _saved_listener(grant)
    evidence = ProtectedSyslogSegmentEvidence(grant.raw, grant.proof, launch)
    evidence.verify_binding(grant.raw, launch)

    def preflight() -> None:
        if (
            _read_product_syslog_revision(selection, receipt) != revision
            or _read_native_grant(selection, receipt, launch, revision) != grant
            or _saved_listener(grant) != config
        ):
            raise PermissionError("native Syslog approval or saved listener changed")
        evidence.verify_binding(grant.raw, launch)

    durable = replace(evidence.make_handoff(receipt, static_file_id=grant.static, history_file_id=grant.history),
                      before_start=preflight)
    return TrustedIntegerSyslogDesktopApproval(receipt.site_id, grant.raw.scope.run_id, config, revision, durable)


@dataclass(frozen=True, slots=True)
class ProductSyslogFactory:
    """Exact CONTROL-approved native factory, before any DATA writer is started."""

    selection: ApprovedCatalogSelection
    receipt: ApprovedCatalogReceipt
    grant: _NativeGrant

    @property
    def live_static_enrollment(self) -> TrustedLiveStaticCatalogEnrollment:
        return TrustedLiveStaticCatalogEnrollment(self.grant.raw.reservation.enrollment, self.grant.static)

    def matches(self, enrollment: TrustedV2CatalogEnrollment, launch: str) -> bool:
        return self.live_static_enrollment.catalog == enrollment and self.grant.launch == launch

    def __call__(self) -> IntegerSyslogDesktopRuntime:
        try:
            current = _read_product_syslog_revision(self.selection, self.receipt)
        except (OSError, ValueError, RuntimeError, DatabaseError):
            raise PermissionError("native Syslog revision approval no longer valid") from None
        if current != self.grant.raw.settings_revision:
            raise PermissionError("native Syslog grant revision changed")
        try:
            approval = build_product_native_syslog_approval(
                self.selection, self.receipt, self.grant.launch, current, expected_grant=self.grant,
            )
        except DatabaseError:
            raise RuntimeError("native Syslog DATA preflight unavailable") from None
        return IntegerSyslogDesktopRuntime(approval)


def bind_product_syslog_factory(
    selection: ApprovedCatalogSelection, receipt: ApprovedCatalogReceipt, launch: str,
) -> ProductSyslogFactory | None:
    """Read only independently protected CONTROL; no collector lease, Raw or listener."""
    try:
        revision = _read_product_syslog_revision(selection, receipt)
        grant = _read_native_grant(selection, receipt, launch, revision)
        factory = ProductSyslogFactory(selection, receipt, grant)
        # This verifies the independent evidence directory too, not a future
        # claim inferred from the data directory or revision-only grant.
        ProtectedSyslogSegmentEvidence(grant.raw, grant.proof, launch).verify_binding(grant.raw, launch)
        return factory
    except (OSError, ValueError, TypeError, RuntimeError, DatabaseError):
        return None
