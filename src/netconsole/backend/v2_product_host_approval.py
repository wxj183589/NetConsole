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
    _hold_product_quick_ping_history_approval, read_product_prior_quick_ping_history, read_product_quick_ping_approval,
)
from netconsole.backend.v2_product_quick_ping_completion import persist_product_quick_ping_completion
from netconsole.backend.v2_product_heartbeat_approval import bind_product_heartbeat_factory
from netconsole.backend.v2_product_heartbeat_history_approval import bind_product_heartbeat_history
from netconsole.backend.v2_product_syslog_approval import ProductSyslogFactory, bind_product_syslog_factory
from netconsole.backend.v2_product_syslog_history_approval import bind_product_syslog_history
from netconsole.backend.v2_product_syslog_evidence import (
    ProtectedSyslogSegmentEvidence, verify_native_syslog_enrollment,
)
from netconsole.repositories.v2_persistent_catalog import TrustedLiveStaticCatalogEnrollment
from netconsole.storage.v2_catalog_operator_receipt import ApprovedCatalogReceipt, ApprovedCatalogSelection, _hex
from netconsole.storage.v2_host_operator_approval import CatalogHostApproval, _read_product_syslog_revision

SyslogApprovalBuilder = Callable[[ApprovedCatalogReceipt, str, str], TrustedIntegerSyslogDesktopApproval]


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

    def __init__(self, syslog_builder: SyslogApprovalBuilder | None = None) -> None:
        self._syslog = ProductSyslogApprovalProvider(syslog_builder)

    def bind(
        self, selection: ApprovedCatalogSelection, receipt: ApprovedCatalogReceipt, launch_id: str, *,
        allow_launch_bound: bool = True,
    ) -> tuple[CatalogHostApproval | None, TrustedLiveStaticCatalogEnrollment | None]:
        syslog = self._syslog.bind(selection, receipt, launch_id) if allow_launch_bound else None
        syslog_factory = syslog.syslog_application_factory if syslog is not None else None
        syslog_live = (
            syslog_factory.live_static_enrollment if type(syslog_factory) is ProductSyslogFactory else None
        )
        syslog_history = bind_product_syslog_history(selection, receipt, launch_id)
        heartbeat = bind_product_heartbeat_factory(selection, receipt, launch_id) if allow_launch_bound else None
        heartbeat_history = bind_product_heartbeat_history(selection, receipt, launch_id)
        prior_history = None
        try:
            with _hold_product_quick_ping_history_approval(selection, receipt, launch_id) as approved_history:
                enrollment = approved_history.completed.reservation.enrollment
        except (OSError, ValueError, TypeError, RuntimeError):
            # An unavailable historical intent never affects collection or Catalog.
            pass
        else:
            prior_history = TrustedQuickPingPriorRunReader(
                enrollment, launch_id, lambda prior, task, session: read_product_prior_quick_ping_history(
                    selection, receipt, enrollment, current_launch_id=launch_id, prior_launch_id=prior,
                    task_id=task, session_id=session,
                ),
            )
        try:
            approved, live_catalog = read_product_quick_ping_approval(selection, receipt, launch_id)
        except (OSError, ValueError, TypeError, RuntimeError):
            # An unavailable or malformed Quick Ping grant never enables a
            # writable operation and leaves the existing Catalog lease intact.
            live_catalog = heartbeat.live_static_enrollment if heartbeat is not None else syslog_live
            if syslog_live is not None and syslog_live != live_catalog:
                syslog = None
                syslog_factory = None
            if prior_history is None and syslog_history is None and heartbeat is None and heartbeat_history is None:
                return syslog, live_catalog
            return CatalogHostApproval(
                syslog_application_factory=syslog_factory,
                quick_ping_prior_history=prior_history,
                syslog_history_reader=syslog_history,
                heartbeat_application_factory=heartbeat,
                heartbeat_history_reader=heartbeat_history,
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
        return CatalogHostApproval(
            quick_ping_application_factory=quick_ping_factory,
            syslog_application_factory=syslog_factory,
            quick_ping_history=TrustedQuickPingHistoryReader(approved, revalidate_quick_ping),
            quick_ping_prior_history=prior_history,
            syslog_history_reader=syslog_history,
            heartbeat_application_factory=heartbeat,
            heartbeat_history_reader=heartbeat_history,
        ), live_catalog
