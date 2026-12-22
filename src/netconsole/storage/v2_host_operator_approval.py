"""Host-only approval supply bound to the existing protected Catalog selection.

The Catalog selection proves which protected operator control profile is active;
it does not contain enough information to reconstruct a collector approval. A
trusted Desktop host must therefore construct the typed application factories
first and bind them to the exact selection it read. This module accepts no path,
environment value, renderer payload, or serialized collector settings.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from netconsole.storage.v2_catalog_operator_receipt import ApprovedCatalogSelection


ApplicationFactory = Callable[[], Any]


@dataclass(frozen=True, slots=True)
class CatalogHostApproval:
    """Opaque Host-owned application factories for one exact Catalog selection."""

    quick_ping_application_factory: ApplicationFactory | None = None
    syslog_application_factory: ApplicationFactory | None = None

    def __post_init__(self) -> None:
        for factory in (
            self.quick_ping_application_factory,
            self.syslog_application_factory,
        ):
            if factory is not None and not callable(factory):
                raise TypeError("Host approval application factory must be callable")


class TrustedCatalogHostApprovalSupplier:
    """Supply only Host-created approvals bound to one protected selection.

    Quick Ping and Syslog factories are intentionally opaque here. Their own
    typed constructors remain responsible for validating the complete Raw/Facts
    approval. Heartbeat is not exposed because the current Catalog child has no
    corresponding formal route or durable approval handoff.
    """

    def __init__(
        self,
        selection: ApprovedCatalogSelection,
        *,
        quick_ping_application_factory: ApplicationFactory | None = None,
        syslog_application_factory: ApplicationFactory | None = None,
    ) -> None:
        if type(selection) is not ApprovedCatalogSelection:
            raise TypeError("Host approval requires the protected Catalog selection")
        self._selection = selection
        self._approval = CatalogHostApproval(
            quick_ping_application_factory,
            syslog_application_factory,
        )

    def supply(self, selection: ApprovedCatalogSelection) -> CatalogHostApproval:
        """Return the bound factories only for the exact selection instance."""
        if type(selection) is not ApprovedCatalogSelection or selection != self._selection:
            raise PermissionError("Host approval is bound to a different Catalog selection")
        return self._approval


__all__ = ["CatalogHostApproval", "TrustedCatalogHostApprovalSupplier"]
