from contextlib import contextmanager
from functools import partial
from threading import Event
from types import SimpleNamespace

import pytest

from netconsole.application.rail_transit import v2_persistent_switch_lldp as lldp_raw
from netconsole.application.rail_transit import v2_persistent_switch_port_capture as port_raw
from netconsole.application.rail_transit import v2_persistent_switch_ports as ports
from netconsole.application.rail_transit.v2_fit_ap_host_session import HostFitApSshCloseUnconfirmed
from netconsole.backend import v2_catalog_switch_parent_child_adapter as switch_adapter
from netconsole.backend import v2_ground_switch_cycle as ground
from netconsole.backend import v2_product_runtime_admission as admission
from netconsole.backend import v2_product_switch_lldp_approval as fixed_lldp
from netconsole.backend import v2_product_switch_ports_approval as fixed_ports
from netconsole.backend.v2_catalog_switch_collection_service import CatalogSwitchCollectionService
from netconsole.backend.v2_persistent_collection_admission import open_catalog_collection_scheduler
from netconsole.backend.v2_product_runtime_switch_lldp import ProductRuntimeSwitchLldpCoordinator
from netconsole.backend.v2_product_runtime_switch_ports import ProductRuntimeSwitchPortCoordinator
from netconsole.backend.v2_product_switch_port_history import read_exact_switch_lldp_history, read_exact_switch_port_history
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.repositories.v2_persistent_collection_tasks import read_collection_raw_evidence
from netconsole.repositories.v2_persistent_device_metadata import write_device_metadata
from test_v2_persistent_fit_ap import enrolled_fit_ap  # noqa: F401
from test_v2_persistent_switch_lldp import _END, _HEADER, _ROW
from test_v2_persistent_switch_ports import _INTERFACE, _LLDP, _OPTICAL
from test_v2_product_runtime_optical import ordinary  # noqa: F401


_LLDP_OPERATION = "SWITCH_LLDP"
_PORT_OPERATION = "SWITCH_PORT_INVENTORY"


def _selection(operation, device, address):
    return {"operation": operation, "device_id": str(device), "address_id": str(address)}


@pytest.mark.parametrize("invalid", [
    None, {}, [None],
    [{"operation": _LLDP_OPERATION, "device_id": 1, "address_id": "2"}],
    [_selection(_LLDP_OPERATION, "01", 2)],
    [_selection(_LLDP_OPERATION, 1, 2**63)],
    [_selection("AC_FIT_AP_RESOURCES", 1, 2)],
    [_selection(_LLDP_OPERATION, 1, 2) | {"address": "192.0.2.68"}],
    [_selection(_LLDP_OPERATION, 1, 2)] * 2,
    [_selection(_LLDP_OPERATION, 1, 2), _selection(_PORT_OPERATION, 1, 3)],
    [_selection(_LLDP_OPERATION, device, device + 2) for device in (1, 2, 3)],
    [_selection(_LLDP_OPERATION, 1, 2)] * 5,
])
def test_ground_switch_selection_rejects_unbounded_or_inexact_requests(invalid):
    with pytest.raises(ValueError):
        ground.parse_unattended_switch_targets(invalid)


def test_ground_switch_selection_keeps_input_order_and_full_integer_precision():
    assert ground.parse_unattended_switch_targets([]) == ()
    assert ground.parse_unattended_switch_targets([
        _selection(_PORT_OPERATION, 9007199254740993, 3), _selection(_LLDP_OPERATION, 9007199254740993, 3),
        _selection(_LLDP_OPERATION, 2, 4), _selection(_PORT_OPERATION, 2, 4),
    ]) == ((_PORT_OPERATION, 9007199254740993, 3), (_LLDP_OPERATION, 9007199254740993, 3),
           (_LLDP_OPERATION, 2, 4), (_PORT_OPERATION, 2, 4))


def test_ground_switch_cycle_reads_native_history_and_retries_exact_stop(ordinary, monkeypatch):  # noqa: F811
    f = ordinary
    device = f.site.register_device("Ground switch", kind="switch")
    primary = f.site.register_management_address(device, "PRIMARY", "192.0.2.68")
    address = f.site.register_management_address(device, "BACKUP", "192.0.2.69")
    pending_close = False
    exit_confirmed = False
    connections = []
    credential_status = []
    credential_resolve = []
    budget = ResourceBudget()

    for module in (lldp_raw, fixed_lldp, port_raw, fixed_ports):
        if hasattr(module, "pin_persistent_windows_root"):
            monkeypatch.setattr(module, "pin_persistent_windows_root", admission.pin_persistent_windows_root)
        if hasattr(module, "_reserve_persistent_v2_collector"):
            monkeypatch.setattr(module, "_reserve_persistent_v2_collector", admission._reserve_persistent_v2_collector)
    for module in (lldp_raw, port_raw, ports):
        monkeypatch.setattr(module, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    for module in (lldp_raw, port_raw):
        original = module._publish_approved_empty_pair
        monkeypatch.setattr(module, "_publish_approved_empty_pair", lambda *args, _original=original, **kwargs: _original(
            *args, **kwargs, write_and_flush=lambda path, data: path.write_bytes(data),
        ))
    port_outputs = dict(zip(ports._COMMANDS, (_INTERFACE, _LLDP, _OPTICAL), strict=True))
    lldp_output = (_HEADER + _ROW + _END).decode()

    class Host:
        host = "192.0.2.69"

        def __init__(self, operation):
            self.operation = operation

        def send_command_timing(self, command, **_kwargs):
            return lldp_output if self.operation == _LLDP_OPERATION else port_outputs[command]

    @contextmanager
    def session(operation, slot, *, credential_provider, **_kwargs):
        assert slot.approved_address == Host.host
        assert credential_provider(slot).slot is slot
        connections.append((operation, slot.session_id))
        yield Host(operation)
        if pending_close and operation == _LLDP_OPERATION:
            raise HostFitApSshCloseUnconfirmed("synthetic SSH close pending", lambda: exit_confirmed)

    class Credentials:
        def __init__(self, runtime):
            assert runtime is f.runtime

        def status(self, selected_device, selected_address):
            credential_status.append((selected_device, selected_address))
            assert selected_device == device
            if selected_address == primary:
                return {"configured": False, "unreadable": False, "role": "PRIMARY", "address": "192.0.2.68"}
            assert selected_address == address
            return {"configured": True, "unreadable": False, "role": "BACKUP", "address": Host.host,
                    "scope_key": "synthetic-exact-scope"}

        def resolve(self, selected_device, selected_address, *, expected_scope):
            credential_resolve.append((selected_device, selected_address))
            assert (selected_device, selected_address, expected_scope) == (device, address, "synthetic-exact-scope")
            return SimpleNamespace(port=22, username="fixture", password="synthetic")

    monkeypatch.setattr(ground, "ProductSshCredentialStore", Credentials)
    monkeypatch.setattr(switch_adapter, "ProductSshCredentialStore", Credentials)
    monkeypatch.setattr(fixed_lldp, "open_native_switch_ssh_session", partial(session, _LLDP_OPERATION))
    monkeypatch.setattr(fixed_ports, "open_native_switch_ssh_session", partial(session, _PORT_OPERATION))

    def sample():
        return ResourceSample(budget.disk_soft_bytes + 1)

    lldp = ProductRuntimeSwitchLldpCoordinator(f.runtime, _LLDP_OPERATION, budget=budget, sample=sample)
    port = ProductRuntimeSwitchPortCoordinator(f.runtime, _PORT_OPERATION, budget=budget, sample=sample)
    parsed = ground.parse_unattended_switch_targets([_selection(_PORT_OPERATION, device, address),
                                                     _selection(_LLDP_OPERATION, device, address)])
    view = _ReadOnlySite(f.site.directory, f.site.site_id, Event(), domains=("static",))
    with open_catalog_collection_scheduler(runtime_shared=True) as scheduler:
        service = CatalogSwitchCollectionService(view, scheduler, lldp_owner=lldp, port_owner=port)
        with pytest.raises(PermissionError, match="current switch"):
            ground.reserve_ground_switch_cycle(service, f.runtime, ((_LLDP_OPERATION, f.ap, f.backup),))
        with pytest.raises(PermissionError, match="vendor"):
            ground.reserve_ground_switch_cycle(service, f.runtime, parsed)
        assert not credential_status
        write_device_metadata(f.site, device, vendor="H3C", model=None, serial=None, expected_updated_at_ns=None)
        before = {p: p.read_bytes() for p in f.site.directory.rglob("*") if p.is_file()}
        with pytest.raises(PermissionError, match="credential"):
            ground.reserve_ground_switch_cycle(service, f.runtime, ((_LLDP_OPERATION, device, primary),))
        cycle = ground.reserve_ground_switch_cycle(service, f.runtime, parsed)
        assert {p: p.read_bytes() for p in f.site.directory.rglob("*") if p.is_file()} == before
        assert credential_status == [(device, primary), (device, address)]
        assert not connections and not credential_resolve
        with pytest.raises(PermissionError, match="reserved"):
            service.prepare(_LLDP_OPERATION, device, primary, "d" * 32)
        first, fault = cycle.run_round()
        assert fault is None and first[0]["status"] == "COMPLETED"
        items = first[0]["items"]
        assert [(row["operation"], row["session_id"]) for row in items] == connections
        assert [row["outcome"] for row in items] == ["OBSERVED", "OBSERVED"]
        assert all((row["device_id"], row["address_id"], row["role"]) == (device, address, "BACKUP") for row in items)
        for row, reader in zip(items, (read_exact_switch_port_history, read_exact_switch_lldp_history), strict=True):
            evidence = reader(f.runtime, row["task_id"], row["session_id"], row["raw_receipt_sha256"])
            assert evidence["captured_address"] == Host.host and len(evidence["items"]) == row["fact_count"]
        assert len(connections) == 2

        pending_close = True
        failed, fault = cycle.run_round()
        assert fault == "SWITCH_ROUND_UNCONFIRMED" and failed[0]["status"] == "UNCONFIRMED"
        retained = failed[0]["items"]
        assert len(retained) == 1 and retained[0]["outcome"] == "OBSERVED"
        assert (retained[0]["operation"], retained[0]["session_id"]) == connections[2]
        assert cycle.stop() is False
        with pytest.raises(RuntimeError, match="occupied"):
            service.reserve_cycle(parsed)
        exit_confirmed = True
        assert cycle.stop() is True
        recovered = cycle.last_round_items()
        assert recovered[0] == retained[0] and len(recovered) == 2
        assert (recovered[1]["operation"], recovered[1]["session_id"]) == connections[3]
        assert recovered[1]["outcome"] == "FAILED"
        with f.runtime.hold_site() as (site, _, __):
            indexed, raw, _ = read_collection_raw_evidence(site, recovered[1]["task_id"])
        assert indexed.raw_receipt_sha256 == recovered[1]["raw_receipt_sha256"] and raw
        successor = ground.reserve_ground_switch_cycle(service, f.runtime, parsed)
        assert cycle.stop() is True
        with pytest.raises(PermissionError, match="reserved"):
            service.prepare(_LLDP_OPERATION, device, address, "e" * 32)
        assert successor.stop() is True
        assert len(connections) == 4
