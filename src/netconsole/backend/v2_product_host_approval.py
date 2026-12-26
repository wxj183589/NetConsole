"""Bind verified product-only grants to first-party native collector owners."""

from collections.abc import Callable
from sqlite3 import DatabaseError

from netconsole.application.rail_transit.v2_integer_syslog_desktop import (
    IntegerSyslogDesktopRuntime, NativeSyslogDesktopHandoff, TrustedIntegerSyslogDesktopApproval,
)
from netconsole.backend.electron_integer_quick_ping import IntegerQuickPingDesktopApplication
from netconsole.backend.v2_persistent_quick_ping_history import (
    TrustedQuickPingHistoryReader, TrustedQuickPingPriorRunReader,
)
from netconsole.backend.v2_product_quick_ping_approval import (
    _hold_product_quick_ping_history_approval, read_product_prior_quick_ping_history,
    read_product_prior_quick_ping_raw, read_product_quick_ping_approval,
)
from netconsole.backend.v2_product_quick_ping_completion import persist_product_quick_ping_completion
from netconsole.backend.v2_product_fit_ap_optical_approval import ProductFitApOpticalOwner
from netconsole.backend.v2_product_ac_resources_approval import ProductAcResourceOwner
from netconsole.backend.v2_product_mr_mesh_approval import bind_product_mr_mesh_owner
from netconsole.backend.v2_product_mr_mesh_dispatch import MrMeshHostSession
from netconsole.application.rail_transit.v2_mr_mesh_host_session import HostMrMeshCredentialProvider
from netconsole.backend.v2_product_ac_mesh_approval import bind_product_ac_mesh_owner
from netconsole.backend.v2_product_ac_mesh_dispatch import AcMeshHostSession
from netconsole.application.rail_transit.v2_ac_mesh_host_session import HostAcMeshCredentialProvider
from netconsole.backend.v2_product_switch_lldp_approval import ProductSwitchLldpOwner
from netconsole.backend.v2_product_switch_ports_approval import ProductSwitchPortOwner
from netconsole.backend.v2_product_heartbeat_approval import bind_product_heartbeat_factory
from netconsole.backend.v2_product_heartbeat_history_approval import bind_product_heartbeat_history
from netconsole.backend.v2_product_history_index_approval import bind_product_history_index
from netconsole.backend.v2_product_syslog_approval import ProductSyslogFactory, bind_product_syslog_factory
from netconsole.backend.v2_product_syslog_history_approval import bind_product_syslog_history
from netconsole.backend.v2_product_syslog_evidence import (
    ProtectedSyslogSegmentEvidence, verify_native_syslog_enrollment,
)
from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample
from netconsole.application.rail_transit.v2_fit_ap_host_session import HostFitApCredentialProvider
from netconsole.application.rail_transit.v2_ac_resource_host_session import HostAcResourceCredentialProvider
from netconsole.application.rail_transit.v2_persistent_fit_ap import H3cOpticalSession
from netconsole.application.rail_transit.v2_persistent_fit_ap_resources import H3cAcResourceSession
from netconsole.application.rail_transit.v2_switch_host_session import H3cSwitchSession, HostSwitchCredentialProvider
from netconsole.repositories.v2_persistent_catalog import TrustedLiveStaticCatalogEnrollment, TrustedV2CatalogEnrollment
from netconsole.backend.v2_persistent_catalog_writer import PersistentCatalogWriteOwner
from netconsole.storage.v2_catalog_operator_receipt import ApprovedCatalogReceipt, ApprovedCatalogSelection, _hex
from netconsole.storage.v2_host_operator_approval import CatalogHostApproval, _read_product_syslog_revision

SyslogApprovalBuilder = Callable[[ApprovedCatalogReceipt, str, str], TrustedIntegerSyslogDesktopApproval]
CatalogWriteOwnerFactory = Callable[[ApprovedCatalogSelection, ApprovedCatalogReceipt, str], PersistentCatalogWriteOwner | None]


def _bind_product_catalog_write_owner(
    selection: ApprovedCatalogSelection, receipt: ApprovedCatalogReceipt, launch_id: str,
) -> PersistentCatalogWriteOwner | None:
    """Consume only the protected, independently provisioned Static write grant."""
    if selection.additive or receipt.primary_site_id is not None:
        return None
    try:
        _read_product_catalog_write_grant(selection, receipt)
        enrollment = TrustedV2CatalogEnrollment(
            receipt.root, receipt.site_id, receipt.ready_marker_sha256,
            receipt.root_volume_id, receipt.root_file_id, receipt.static_snapshot_sha256,
        )
        return PersistentCatalogWriteOwner(enrollment, selection, receipt, launch_id)
    except (OSError, PermissionError, RuntimeError, TypeError, ValueError):
        return None


def _read_product_catalog_write_grant(selection: ApprovedCatalogSelection, receipt: ApprovedCatalogReceipt) -> dict:
    from netconsole.storage.v2_host_operator_approval import _read_product_grant

    return _read_product_grant(
        selection, receipt,
        filename="product-catalog-write-approval.json",
        kind="netconsole-v2-product-catalog-write-approval",
        fields={"kind", "schema", "site_id", "root_volume_id", "root_file_id", "ready_marker_sha256"},
    )


class ProductSyslogApprovalProvider:
    """Bind the product-only Syslog grant to one trusted native Desktop owner.

    The builder must reopen the approved persistent root, obtain saved
    settings and reserve a durable run. It returns a typed approval, rather
    than an arbitrary application factory or listener address.
    """

    def __init__(self, builder: SyslogApprovalBuilder | None = None) -> None:
        if builder is not None and not callable(builder):
            raise TypeError("product Syslog requires a trusted typed approval builder")
        self._builder = builder

    def bind(
        self, selection: ApprovedCatalogSelection, receipt: ApprovedCatalogReceipt, launch_id: str,
    ) -> CatalogHostApproval | None:
        builder = self._builder
        if not _hex(launch_id, 32):
            return None
        if builder is None:
            native = bind_product_syslog_factory(selection, receipt, launch_id)
            return CatalogHostApproval(syslog_application_factory=native) if native is not None else None
        try:
            revision = _read_product_syslog_revision(selection, receipt)
        except (OSError, ValueError, RuntimeError):
            # Missing or untrusted collection grant must not block Catalog.
            return None

        def application_factory() -> IntegerSyslogDesktopRuntime:
            try:
                if _read_product_syslog_revision(selection, receipt) != revision:
                    raise PermissionError("product Syslog grant revision changed")
            except (OSError, ValueError, RuntimeError):
                raise PermissionError("product Syslog grant no longer valid") from None
            try:
                approval = builder(receipt, launch_id, revision)
            except DatabaseError:
                raise RuntimeError("native Syslog DATA preflight unavailable") from None
            if (
                type(approval) is not TrustedIntegerSyslogDesktopApproval
                or approval.site_id != receipt.site_id or approval.saved_revision != revision
            ):
                raise PermissionError("product Syslog builder returned an unbound owner")
            if type(approval.durable) is NativeSyslogDesktopHandoff:
                handoff = approval.durable
                verify_native_syslog_enrollment(handoff.raw, receipt)
                retainer = getattr(handoff.retain, "__self__", None)
                if (
                    type(retainer) is not ProtectedSyslogSegmentEvidence
                    or handoff.retain != retainer.retain or handoff.retain_close != retainer.retain_close
                ):
                    raise PermissionError("product native Syslog requires protected independent segment evidence")
                retainer.verify_binding(handoff.raw, launch_id)
            return IntegerSyslogDesktopRuntime(approval)

        return CatalogHostApproval(syslog_application_factory=application_factory)


class ProductCollectorApprovalProvider:
    """Connect first-party collectors without a renderer-specified resource."""

    def __init__(
        self, syslog_builder: SyslogApprovalBuilder | None = None, *,
        fit_ap_optical_session: H3cOpticalSession | None = None,
        fit_ap_optical_credential_provider: HostFitApCredentialProvider | None = None,
        fit_ap_optical_budget: ResourceBudget | None = None,
        fit_ap_optical_sample: Callable[[], ResourceSample] | None = None,
        switch_lldp_session: H3cSwitchSession | None = None,
        switch_lldp_credential_provider: HostSwitchCredentialProvider | None = None,
        switch_lldp_budget: ResourceBudget | None = None,
        switch_lldp_sample: Callable[[], ResourceSample] | None = None,
        switch_port_session: H3cSwitchSession | None = None,
        switch_port_credential_provider: HostSwitchCredentialProvider | None = None,
        switch_port_budget: ResourceBudget | None = None,
        switch_port_sample: Callable[[], ResourceSample] | None = None,
        ac_resource_session: H3cAcResourceSession | None = None,
        ac_resource_credential_provider: HostAcResourceCredentialProvider | None = None,
        ac_resource_budget: ResourceBudget | None = None,
        ac_resource_sample: Callable[[], ResourceSample] | None = None,
        mr_mesh_session: MrMeshHostSession | None = None,
        mr_mesh_credential_provider: HostMrMeshCredentialProvider | None = None,
        mr_mesh_budget: ResourceBudget | None = None,
        mr_mesh_sample: Callable[[], ResourceSample] | None = None,
        ac_mesh_session: AcMeshHostSession | None = None,
        ac_mesh_credential_provider: HostAcMeshCredentialProvider | None = None,
        ac_mesh_budget: ResourceBudget | None = None,
        ac_mesh_sample: Callable[[], ResourceSample] | None = None,
        catalog_write_owner_factory: CatalogWriteOwnerFactory | None = None,
    ) -> None:
        if catalog_write_owner_factory is not None and not callable(catalog_write_owner_factory):
            raise TypeError("persistent Catalog writer requires a trusted Host factory")
        self._catalog_write_owner_factory = catalog_write_owner_factory
        self._syslog = ProductSyslogApprovalProvider(syslog_builder)
        # An independently authorized Host may inject its already-open
        # session or an ephemeral, exact-scope credential provider. The
        # default packaged provider obtains neither and opens no H3C connection.
        if fit_ap_optical_session is not None and fit_ap_optical_credential_provider is not None:
            raise TypeError("product FIT-AP optical requires only one independent Host session source")
        if fit_ap_optical_session is not None and not callable(getattr(fit_ap_optical_session, "send_command_timing", None)):
            raise TypeError("product FIT-AP optical requires a Host session")
        if fit_ap_optical_credential_provider is not None and not callable(fit_ap_optical_credential_provider):
            raise TypeError("product FIT-AP optical requires a scoped Host credential provider")
        supplied = fit_ap_optical_session is not None or fit_ap_optical_credential_provider is not None
        if supplied and (type(fit_ap_optical_budget) is not ResourceBudget or not callable(fit_ap_optical_sample)):
            raise TypeError("product FIT-AP optical requires Host resource evidence")
        if not supplied and (fit_ap_optical_budget is not None or fit_ap_optical_sample is not None):
            raise TypeError("product FIT-AP optical resource evidence alone confers no session")
        self._optical = (
            fit_ap_optical_session, fit_ap_optical_credential_provider, fit_ap_optical_budget, fit_ap_optical_sample,
        )
        if switch_lldp_session is not None and switch_lldp_credential_provider is not None:
            raise TypeError("product switch LLDP requires one independent Host session source")
        if switch_lldp_session is not None and not callable(getattr(switch_lldp_session, "send_command_timing", None)):
            raise TypeError("product switch LLDP requires a Host session")
        if switch_lldp_credential_provider is not None and not callable(switch_lldp_credential_provider):
            raise TypeError("product switch LLDP requires a scoped Host credential provider")
        supplied = switch_lldp_session is not None or switch_lldp_credential_provider is not None
        if supplied and (type(switch_lldp_budget) is not ResourceBudget or not callable(switch_lldp_sample)):
            raise TypeError("product switch LLDP requires Host resource evidence")
        if not supplied and (switch_lldp_budget is not None or switch_lldp_sample is not None):
            raise TypeError("product switch LLDP resource evidence alone confers no session")
        self._switch = (
            switch_lldp_session, switch_lldp_credential_provider, switch_lldp_budget, switch_lldp_sample,
        )
        if switch_port_session is not None and switch_port_credential_provider is not None:
            raise TypeError("product switch ports requires one independent Host session source")
        if switch_port_session is not None and not callable(getattr(switch_port_session, "send_command_timing", None)):
            raise TypeError("product switch ports requires a Host session")
        if switch_port_credential_provider is not None and not callable(switch_port_credential_provider):
            raise TypeError("product switch ports requires a scoped Host credential provider")
        supplied = switch_port_session is not None or switch_port_credential_provider is not None
        if supplied and (type(switch_port_budget) is not ResourceBudget or not callable(switch_port_sample)):
            raise TypeError("product switch ports requires Host resource evidence")
        if not supplied and (switch_port_budget is not None or switch_port_sample is not None):
            raise TypeError("product switch port resource evidence alone confers no session")
        self._switch_ports = (
            switch_port_session, switch_port_credential_provider, switch_port_budget, switch_port_sample,
        )
        if ac_resource_session is not None and ac_resource_credential_provider is not None:
            raise TypeError("product AC resources requires one independent Host session source")
        if ac_resource_session is not None and not callable(getattr(ac_resource_session, "send_command_timing", None)):
            raise TypeError("product AC resources requires a Host session")
        if ac_resource_credential_provider is not None and not callable(ac_resource_credential_provider):
            raise TypeError("product AC resources requires a scoped Host credential provider")
        supplied = ac_resource_session is not None or ac_resource_credential_provider is not None
        if supplied and (type(ac_resource_budget) is not ResourceBudget or not callable(ac_resource_sample)):
            raise TypeError("product AC resources requires Host resource evidence")
        if not supplied and (ac_resource_budget is not None or ac_resource_sample is not None):
            raise TypeError("product AC resource evidence alone confers no session")
        self._ac_resources = (ac_resource_session, ac_resource_credential_provider, ac_resource_budget, ac_resource_sample)
        if mr_mesh_session is not None and mr_mesh_credential_provider is not None:
            raise TypeError("MR Mesh-Link requires one trusted Host source")
        supplied = mr_mesh_session is not None or mr_mesh_credential_provider is not None
        if supplied and (type(mr_mesh_budget) is not ResourceBudget or not callable(mr_mesh_sample)):
            raise TypeError("MR Mesh-Link requires Host resource evidence")
        if not supplied and (mr_mesh_budget is not None or mr_mesh_sample is not None):
            raise TypeError("MR Mesh-Link resource evidence confers no Host source")
        self._mr_mesh = (mr_mesh_session, mr_mesh_credential_provider, mr_mesh_budget, mr_mesh_sample)
        if ac_mesh_session is not None and ac_mesh_credential_provider is not None:
            raise TypeError("AC Mesh-Link requires one trusted Host source")
        supplied = ac_mesh_session is not None or ac_mesh_credential_provider is not None
        if supplied and (type(ac_mesh_budget) is not ResourceBudget or not callable(ac_mesh_sample)):
            raise TypeError("AC Mesh-Link requires Host resource evidence")
        if not supplied and (ac_mesh_budget is not None or ac_mesh_sample is not None):
            raise TypeError("AC Mesh-Link resource evidence confers no Host source")
        self._ac_mesh = (ac_mesh_session, ac_mesh_credential_provider, ac_mesh_budget, ac_mesh_sample)

    def bind(
        self, selection: ApprovedCatalogSelection, receipt: ApprovedCatalogReceipt, launch_id: str, *,
        allow_launch_bound: bool = True, allow_catalog_write: bool | None = None,
    ) -> tuple[CatalogHostApproval | None, TrustedLiveStaticCatalogEnrollment | None]:
        write_owner = None
        # Persistent independently issued Catalog authority is not a collector
        # run grant. A renewed native identity may bind it without reusing an
        # old collector authorization.
        catalog_write_allowed = allow_launch_bound if allow_catalog_write is None else allow_catalog_write
        if catalog_write_allowed and self._catalog_write_owner_factory is not None:
            try:
                candidate = self._catalog_write_owner_factory(selection, receipt, launch_id)
                if candidate is not None and type(candidate) is PersistentCatalogWriteOwner and candidate.launch_id == launch_id:
                    write_owner = candidate
            except (OSError, PermissionError, RuntimeError, TypeError, ValueError):
                # Missing or stale write authority leaves the mature Catalog read-only.
                pass
        syslog = self._syslog.bind(selection, receipt, launch_id) if allow_launch_bound else None
        syslog_factory = syslog.syslog_application_factory if syslog is not None else None
        syslog_live = (
            syslog_factory.live_static_enrollment if type(syslog_factory) is ProductSyslogFactory else None
        )
        syslog_history = bind_product_syslog_history(selection, receipt, launch_id)
        heartbeat = bind_product_heartbeat_factory(selection, receipt, launch_id) if allow_launch_bound else None
        heartbeat_history = bind_product_heartbeat_history(selection, receipt, launch_id)
        history_index = bind_product_history_index(selection, receipt, launch_id)
        optical = None
        session, credential_provider, budget, sample = self._optical
        if allow_launch_bound and (session is not None or credential_provider is not None):
            try:
                optical = ProductFitApOpticalOwner(
                    selection, receipt, launch_id, session=session, credential_provider=credential_provider,
                    budget=budget, sample=sample,
                )
            except (OSError, ValueError, TypeError, RuntimeError):
                # A missing or revoked optical grant must not block Catalog.
                pass
        switch = None
        session, credential_provider, budget, sample = self._switch
        if allow_launch_bound and (session is not None or credential_provider is not None):
            try:
                switch = ProductSwitchLldpOwner(
                    selection, receipt, launch_id, session=session, credential_provider=credential_provider,
                    budget=budget, sample=sample,
                )
            except (OSError, ValueError, TypeError, RuntimeError):
                # Missing/revoked switch grant leaves Catalog read-only.
                pass
        switch_ports = None
        session, credential_provider, budget, sample = self._switch_ports
        if allow_launch_bound and (session is not None or credential_provider is not None):
            try:
                switch_ports = ProductSwitchPortOwner(
                    selection, receipt, launch_id, session=session, credential_provider=credential_provider,
                    budget=budget, sample=sample,
                )
            except (OSError, ValueError, TypeError, RuntimeError):
                pass
        ac_resources = None
        session, credential_provider, budget, sample = self._ac_resources
        if allow_launch_bound and (session is not None or credential_provider is not None):
            try:
                ac_resources = ProductAcResourceOwner(
                    selection, receipt, launch_id, session=session, credential_provider=credential_provider,
                    budget=budget, sample=sample,
                )
            except (OSError, ValueError, TypeError, RuntimeError):
                pass
        mr_mesh = None
        session, credential_provider, budget, sample = self._mr_mesh
        if allow_launch_bound and (session is not None or credential_provider is not None):
            mr_mesh = bind_product_mr_mesh_owner(
                selection, receipt, launch_id, session=session, credential_provider=credential_provider,
                budget=budget, sample=sample,
            )
        ac_mesh = None
        session, credential_provider, budget, sample = self._ac_mesh
        if allow_launch_bound and (session is not None or credential_provider is not None):
            ac_mesh = bind_product_ac_mesh_owner(
                selection, receipt, launch_id, session=session, credential_provider=credential_provider,
                budget=budget, sample=sample,
            )
        prior_history = None
        try:
            with _hold_product_quick_ping_history_approval(selection, receipt, launch_id) as approved_history:
                enrollment = approved_history.completed.reservation.enrollment
                prior_launch_id = approved_history.completed.prior_launch_id
        except (OSError, ValueError, TypeError, RuntimeError):
            # An unavailable historical intent never affects collection or Catalog.
            pass
        else:
            prior_history = TrustedQuickPingPriorRunReader(
                enrollment, launch_id, prior_launch_id, lambda prior, task, session: read_product_prior_quick_ping_history(
                    selection, receipt, enrollment, current_launch_id=launch_id, prior_launch_id=prior,
                    task_id=task, session_id=session, include_target=True,
                ),
                lambda task, session, sequence, digest: read_product_prior_quick_ping_raw(
                    selection, receipt, enrollment, current_launch_id=launch_id,
                    task_id=task, session_id=session, probe_sequence=sequence, receipt_sha256=digest,
                ),
            )
        try:
            if not allow_launch_bound and allow_catalog_write is True:
                raise PermissionError("renewed identity cannot acquire a prior collector grant")
            approved, live_catalog = read_product_quick_ping_approval(selection, receipt, launch_id)
        except (OSError, ValueError, TypeError, RuntimeError):
            # An unavailable or malformed Quick Ping grant never enables a
            # writable operation and leaves the existing Catalog lease intact.
            live_catalog = heartbeat.live_static_enrollment if heartbeat is not None else syslog_live
            if live_catalog is None and optical is not None:
                live_catalog = optical.live_static_enrollment
            if optical is not None and optical.live_static_enrollment != live_catalog:
                optical = None
            if live_catalog is None and switch is not None:
                live_catalog = switch.live_static_enrollment
            if switch is not None and switch.live_static_enrollment != live_catalog:
                switch = None
            if live_catalog is None and switch_ports is not None:
                live_catalog = switch_ports.live_static_enrollment
            if switch_ports is not None and switch_ports.live_static_enrollment != live_catalog:
                switch_ports = None
            if live_catalog is None and ac_resources is not None:
                live_catalog = ac_resources.live_static_enrollment
            if ac_resources is not None and ac_resources.live_static_enrollment != live_catalog:
                ac_resources = None
            if live_catalog is None and mr_mesh is not None:
                live_catalog = mr_mesh.live_static_enrollment
            if mr_mesh is not None and mr_mesh.live_static_enrollment != live_catalog:
                mr_mesh = None
            if live_catalog is None and ac_mesh is not None:
                live_catalog = ac_mesh.live_static_enrollment
            if ac_mesh is not None and ac_mesh.live_static_enrollment != live_catalog:
                ac_mesh = None
            if syslog_live is not None and syslog_live != live_catalog:
                syslog = None
                syslog_factory = None
            if (
                prior_history is None and syslog_history is None and heartbeat is None and heartbeat_history is None
                and optical is None and switch is None and switch_ports is None and ac_resources is None
                and mr_mesh is None and ac_mesh is None and history_index is None
            ):
                return (CatalogHostApproval(catalog_write_owner=write_owner) if write_owner is not None else syslog), live_catalog
            return CatalogHostApproval(
                syslog_application_factory=syslog_factory,
                quick_ping_prior_history=prior_history,
                syslog_history_reader=syslog_history,
                heartbeat_application_factory=heartbeat,
                heartbeat_history_reader=heartbeat_history,
                history_index_reader=history_index,
                fit_ap_optical_owner=optical,
                switch_lldp_owner=switch,
                switch_port_owner=switch_ports,
                ac_resource_owner=ac_resources,
                mr_mesh_owner=mr_mesh,
                ac_mesh_owner=ac_mesh,
                catalog_write_owner=write_owner,
            ), live_catalog

        def revalidate_quick_ping():
            try:
                current = read_product_quick_ping_approval(selection, receipt, launch_id)
                if current != (approved, live_catalog):
                    raise PermissionError("product Quick Ping grant changed")
            except (OSError, ValueError, TypeError, RuntimeError):
                raise PermissionError("product Quick Ping grant no longer valid") from None
            return approved

        def quick_ping_factory() -> IntegerQuickPingDesktopApplication:
            return IntegerQuickPingDesktopApplication(
                revalidate_quick_ping(),
                completion_writer=lambda completion: persist_product_quick_ping_completion(
                    selection, receipt, approved, completion, static_file_id=live_catalog.approved_static_file_id,
                ),
            )

        # All actual DATA writers must agree on the exact read-only Static
        # pin. Preserve existing Quick Ping priority and decline conflicting
        # launch-bound collectors, never widen to differently pinned Static.
        if heartbeat is not None and heartbeat.live_static_enrollment != live_catalog:
            heartbeat = None
        if syslog_live is not None and syslog_live != live_catalog:
            syslog_factory = None
        if optical is not None and optical.live_static_enrollment != live_catalog:
            optical = None
        if switch is not None and switch.live_static_enrollment != live_catalog:
            switch = None
        if switch_ports is not None and switch_ports.live_static_enrollment != live_catalog:
            switch_ports = None
        if ac_resources is not None and ac_resources.live_static_enrollment != live_catalog:
            ac_resources = None
        if mr_mesh is not None and mr_mesh.live_static_enrollment != live_catalog:
            mr_mesh = None
        if ac_mesh is not None and ac_mesh.live_static_enrollment != live_catalog:
            ac_mesh = None
        return CatalogHostApproval(
            quick_ping_application_factory=quick_ping_factory,
            syslog_application_factory=syslog_factory,
            quick_ping_history=TrustedQuickPingHistoryReader(approved, revalidate_quick_ping),
            quick_ping_prior_history=prior_history,
            syslog_history_reader=syslog_history,
            heartbeat_application_factory=heartbeat,
            heartbeat_history_reader=heartbeat_history,
            history_index_reader=history_index,
            fit_ap_optical_owner=optical,
            switch_lldp_owner=switch,
            switch_port_owner=switch_ports,
            ac_resource_owner=ac_resources,
            mr_mesh_owner=mr_mesh,
            ac_mesh_owner=ac_mesh,
            catalog_write_owner=write_owner,
        ), live_catalog
