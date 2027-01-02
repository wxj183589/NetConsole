"""Host approval supply is opaque, selection-bound and never request-created."""

from io import StringIO
import json
from pathlib import Path

import pytest

from netconsole.backend.v2_persistent_catalog_child import serve_from_parent
from netconsole.storage.v2_catalog_operator_receipt import (
    ApprovedCatalogSelection, TrustedCatalogReceiptLocation,
)
from netconsole.storage.v2_host_operator_approval import (
    TrustedCatalogHostApprovalSupplier,
)


def _selection(site_id: int = 9007199254740993) -> ApprovedCatalogSelection:
    return ApprovedCatalogSelection(
        TrustedCatalogReceiptLocation(
            Path(Path.cwd().anchor) / "synthetic-operator" / "NetConsole-V2-Operator",
            "0" * 15 + "1", "a" * 32,
        ),
        site_id,
    )


def test_supplier_returns_only_host_created_factories_for_exact_selection():
    def quick_ping():
        return object()

    def syslog():
        return object()
    selection = _selection()
    supplier = TrustedCatalogHostApprovalSupplier(
        selection,
        quick_ping_application_factory=quick_ping,
        syslog_application_factory=syslog,
    )

    approval = supplier.supply(selection)

    assert approval.quick_ping_application_factory is quick_ping
    assert approval.syslog_application_factory is syslog


def test_supplier_rejects_different_selection_before_returning_any_factory():
    supplier = TrustedCatalogHostApprovalSupplier(_selection(), quick_ping_application_factory=lambda: object())

    with pytest.raises(PermissionError, match="different Catalog selection"):
        supplier.supply(_selection(9007199254740994))


def test_supplier_rejects_non_callable_and_unrepresentable_serialized_fields():
    selection = _selection()
    with pytest.raises(TypeError, match="callable"):
        TrustedCatalogHostApprovalSupplier(selection, quick_ping_application_factory=Path("C:/arbitrary"))
    for field in ("operator_directory", "target", "heartbeat_application_factory"):
        with pytest.raises(TypeError):
            TrustedCatalogHostApprovalSupplier(selection, **{field: lambda: object()})


def test_child_rejects_host_supplier_for_direct_control_handoff():
    request = {
        "control_directory": "C:/synthetic-control",
        "control_volume_id": "0" * 16,
        "control_file_id": "a" * 32,
        "site_id": "9007199254740993",
        "profile": "persistent-readonly",
        "schema": 1,
        "session_token": "synthetic-session-token-for-v2",
        "launch_id": "b" * 32,
    }
    output = StringIO()

    result = serve_from_parent(
        StringIO(json.dumps(request) + "\n"),
        output,
        host_approval_supplier=TrustedCatalogHostApprovalSupplier(_selection()),
    )

    assert result == 1
    assert output.getvalue() == '{"event":"startup-blocked"}\n'
