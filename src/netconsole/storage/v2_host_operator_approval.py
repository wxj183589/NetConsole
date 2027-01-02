"""Host-only approval supply bound to the existing protected Catalog selection.

The Catalog selection proves which protected operator control profile is active;
it does not contain enough information to reconstruct a collector approval. A
trusted Desktop host must therefore construct the typed application factories
first and bind them to the exact selection it read. This module accepts no path,
environment value, renderer payload, or serialized collector settings. The
product-only readers accept fixed owner records, never caller-selected paths.
"""

from __future__ import annotations

from collections.abc import Callable
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
import json
from typing import Any

from netconsole.storage.v2_catalog_operator_receipt import (
    ApprovedCatalogReceipt, ApprovedCatalogSelection, _hex, _protected_profile,
)


ApplicationFactory = Callable[[], Any]


@dataclass(frozen=True, slots=True)
class CatalogHostApproval:
    """Opaque Host-owned application factories for one exact Catalog selection."""

    quick_ping_application_factory: ApplicationFactory | None = None
    syslog_application_factory: ApplicationFactory | None = None
    # The product API checks the exact reader type and its enrollment/launch.
    quick_ping_history: object | None = None
    quick_ping_prior_history: object | None = None
    syslog_history_reader: object | None = None
    heartbeat_application_factory: ApplicationFactory | None = None
    heartbeat_history_reader: object | None = None
    fit_ap_optical_owner: object | None = None
    switch_lldp_owner: object | None = None
    switch_port_owner: object | None = None
    ac_resource_owner: object | None = None
    mr_mesh_owner: object | None = None
    ac_mesh_owner: object | None = None
    history_index_reader: object | None = None
    catalog_write_owner: object | None = None

    def __post_init__(self) -> None:
        for factory in (
            self.quick_ping_application_factory,
            self.syslog_application_factory,
            self.heartbeat_application_factory,
        ):
            if factory is not None and not callable(factory):
                raise TypeError("Host approval application factory must be callable")


class TrustedCatalogHostApprovalSupplier:
    """Supply only Host-created approvals bound to one protected selection.

    Quick Ping and Syslog factories are intentionally opaque here. Their own
    typed constructors remain responsible for validating the complete Raw/Facts
    approval. The first-party product provider binds Heartbeat independently
    from its protected fixed grant, not from this optional supplier.
    """

    def __init__(
        self,
        selection: ApprovedCatalogSelection,
        *,
        quick_ping_application_factory: ApplicationFactory | None = None,
        syslog_application_factory: ApplicationFactory | None = None,
        catalog_write_owner: object | None = None,
    ) -> None:
        if type(selection) is not ApprovedCatalogSelection:
            raise TypeError("Host approval requires the protected Catalog selection")
        self._selection = selection
        self._approval = CatalogHostApproval(
            quick_ping_application_factory,
            syslog_application_factory,
            catalog_write_owner=catalog_write_owner,
        )

    def supply(self, selection: ApprovedCatalogSelection) -> CatalogHostApproval:
        """Return the bound factories only for the exact selection instance."""
        if type(selection) is not ApprovedCatalogSelection or selection != self._selection:
            raise PermissionError("Host approval is bound to a different Catalog selection")
        return self._approval



_SYSLOG_GRANT_FIELDS = {
    "kind", "schema", "site_id", "root_volume_id", "root_file_id", "ready_marker_sha256",
    "settings_revision",
}
_MAX_PRODUCT_GRANT = 4096


@contextmanager
def _hold_product_grant(
    selection: ApprovedCatalogSelection, receipt: ApprovedCatalogReceipt, *,
    filename: str, kind: str, fields: set[str],
):
    if (
        type(selection) is not ApprovedCatalogSelection or type(receipt) is not ApprovedCatalogReceipt
        or selection.additive or receipt.primary_site_id is not None or selection.site_id != receipt.site_id
    ):
        raise PermissionError("product grant requires the fixed primary selection")
    location = selection.location
    with _protected_profile(location.directory) as control, ExitStack() as held:
        if (control.volume_id, control.file_id) != (location.volume_id, location.file_id):
            raise PermissionError("product grant authority identity changed")
        handle, identity = control.api.open_checked(
            location.directory / filename, held,
            directory=False, read_control=True, snapshot_reader=True,
        )
        control.acl.check(handle, protected=False)
        if f"{int(identity.volume):016x}" != control.volume_id:
            raise PermissionError("product grant crossed its approved volume")
        raw = control.api.read_snapshot(handle, control.api.snapshot_length(handle, _MAX_PRODUCT_GRANT))
        if not 1 <= len(raw) <= _MAX_PRODUCT_GRANT:
            raise ValueError("invalid product grant length")
        record = json.loads(raw.decode("utf-8"))
        if (
            type(record) is not dict or record.keys() != fields
            or json.dumps(record, sort_keys=True, separators=(",", ":")).encode("utf-8") != raw
            or record["kind"] != kind
            or type(record["schema"]) is not int or record["schema"] != 1
            or record["site_id"] != str(receipt.site_id)
            or record["root_volume_id"] != receipt.root_volume_id or record["root_file_id"] != receipt.root_file_id
            or record["ready_marker_sha256"] != receipt.ready_marker_sha256
        ):
            raise ValueError("invalid product grant")
        yield record, control


def _read_product_grant(
    selection: ApprovedCatalogSelection, receipt: ApprovedCatalogReceipt, *,
    filename: str, kind: str, fields: set[str],
) -> dict:
    with _hold_product_grant(selection, receipt, filename=filename, kind=kind, fields=fields) as (record, _):
        return record

def _read_product_syslog_revision(
    selection: ApprovedCatalogSelection, receipt: ApprovedCatalogReceipt,
) -> str:
    record = _read_product_grant(
        selection, receipt, filename="product-syslog-approval.json",
        kind="netconsole-v2-product-syslog-approval", fields=_SYSLOG_GRANT_FIELDS,
    )
    if not _hex(record["settings_revision"], 64):
        raise ValueError("invalid product Syslog revision")
    return record["settings_revision"]


__all__ = ["CatalogHostApproval", "TrustedCatalogHostApprovalSupplier"]
