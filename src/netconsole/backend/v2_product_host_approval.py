"""Bind a verified product-only grant to the first-party native Syslog owner."""

from collections.abc import Callable

from netconsole.application.rail_transit.v2_integer_syslog_desktop import (
    IntegerSyslogDesktopRuntime, TrustedIntegerSyslogDesktopApproval,
)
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
        if builder is None or not _hex(launch_id, 32):
            return None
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
            approval = builder(receipt, launch_id, revision)
            if (
                type(approval) is not TrustedIntegerSyslogDesktopApproval
                or approval.site_id != receipt.site_id or approval.saved_revision != revision
            ):
                raise PermissionError("product Syslog builder returned an unbound owner")
            return IntegerSyslogDesktopRuntime(approval)

        return CatalogHostApproval(syslog_application_factory=application_factory)
