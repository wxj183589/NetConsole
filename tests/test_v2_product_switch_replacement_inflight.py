"""A prepared switch request cannot connect after a same-address replacement."""

from contextlib import closing, contextmanager
from types import SimpleNamespace

from fastapi.testclient import TestClient
import pytest

from netconsole.application.rail_transit import v2_persistent_switch_lldp as lldp
from netconsole.application.rail_transit import v2_persistent_switch_port_capture as ports_raw
from netconsole.application.rail_transit import v2_persistent_switch_ports as ports
from netconsole.backend import v2_persistent_catalog as catalog
from netconsole.backend.v2_persistent_collection_admission import catalog_collection_job_id
from netconsole.backend import v2_product_runtime_admission as admission
from netconsole.backend import v2_product_switch_lldp_approval as lldp_approval
from netconsole.backend import v2_product_switch_ports_approval as ports_approval
from netconsole.backend.v2_product_runtime_switch_lldp import ProductRuntimeSwitchLldpCoordinator
from netconsole.backend.v2_product_runtime_switch_ports import ProductRuntimeSwitchPortCoordinator
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample
from netconsole.core.v2_integer_identity import encode_id
from netconsole.repositories.v2_persistent_collection_tasks import read_collection_task
from netconsole.repositories.v2_persistent_device_metadata import write_device_metadata
from test_v2_persistent_switch_lldp import _END, _HEADER, _ROW
from test_v2_persistent_switch_ports import _INTERFACE, _LLDP, _OPTICAL
from test_v2_runtime_metadata_write import _configure_native_fit_ap_fixture, admitted  # noqa: F401


@pytest.mark.parametrize("try_wrong_target", [False, True], ids=["direct", "unrelated-target-first"])
@pytest.mark.parametrize("operation,route,dispatch_header,factory,raw,approval,current_table", [
    ("SWITCH_LLDP", "switch-lldp", "x-netconsole-switch-request", ProductRuntimeSwitchLldpCoordinator,
     lldp, lldp_approval, "switch_lldp_current"),
    ("SWITCH_PORT_INVENTORY", "switch-port-inventory", "x-netconsole-switch-port-request",
     ProductRuntimeSwitchPortCoordinator, ports_raw, ports_approval, "switch_port_current"),
], ids=["lldp", "port-inventory"])
def test_prepared_switch_replacement_keeps_original_collection_evidence(
    admitted,  # noqa: F811
    monkeypatch, operation, route, dispatch_header, factory, raw, approval, current_table, try_wrong_target,
):
    owner = admitted.owner
    _configure_native_fit_ap_fixture(monkeypatch)
    ip = "192.0.2.20"
    values = {"name": "Replacement switch", "kind": "switch", "org_id": admitted.line,
              "primary_address": ip, "backup_address": None}
    with owner.metadata_writer().open(runtime=owner) as writer:
        original = writer.mutate(lambda site: site.save_device(**values))
        writer.mutate(lambda site: write_device_metadata(
            site, original, vendor="H3C", model=None, serial=None, expected_updated_at_ns=None,
        ), device_metadata=True)
    owner.register_local_source(admitted.device, 1)
    with closing(admitted.site._open("static")) as db:
        old_address, = db.execute("SELECT address_id FROM management_addresses WHERE device_id=?", (original,)).fetchone()

    for module in (raw, approval):
        monkeypatch.setattr(module, "pin_persistent_windows_root", admission.pin_persistent_windows_root)
    monkeypatch.setattr(raw, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    monkeypatch.setattr(ports, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    publish = raw._publish_approved_empty_pair
    monkeypatch.setattr(raw, "_publish_approved_empty_pair", lambda *args, **kwargs: publish(
        *args, **kwargs, write_and_flush=lambda path, payload: path.write_bytes(payload),
    ))
    outputs = dict(zip(ports._COMMANDS, (_INTERFACE, _LLDP, _OPTICAL), strict=True))
    calls = []

    @contextmanager
    def ssh(slot, *, credential_provider, **_kwargs):
        assert credential_provider(slot).slot == slot and slot.approved_address == ip
        calls.append(slot.request.device_id)
        yield SimpleNamespace(host=ip, send_command_timing=lambda command, **_opts: (
            (_HEADER + _ROW + _END).decode() if operation == "SWITCH_LLDP" else outputs[command]
        ))

    monkeypatch.setattr(approval, "open_native_switch_ssh_session", ssh)
    budget = ResourceBudget()

    def application(runtime):
        coordinator = factory(runtime, operation, budget=budget, sample=lambda: ResourceSample(budget.disk_soft_bytes + 1))
        return coordinator, catalog.open_v2_persistent_catalog(
            runtime.enrollment, session_token="a" * 32, launch_id=runtime.launch_id, runtime_admission=runtime,
            live_static_enrollment=runtime.live_static_enrollment, runtime_finite_owners={operation: coordinator},
        )

    def current_rows(device_id):
        with closing(admitted.site._open("dynamic")) as db:
            return db.execute(f"SELECT * FROM {current_table} WHERE device_id=?", (device_id,)).fetchall()

    catalog_path = "/api/v2/integer/catalog"
    collect_path = f"{catalog_path}/{route}/collect"
    device_path = f"{catalog_path}/devices/{original}"
    history = "/api/v2/integer/collection-history"
    persisted_history = "/api/v2/integer/tasks/history"
    headers = {"x-netconsole-session": "a" * 32}
    scope = {"site_id": "8", "requested_launch_id": owner.launch_id}
    target = {"device_id": str(original), "address_id": str(old_address)}
    old_headers = headers | {dispatch_header: "c" * 32}
    coordinator, opened = application(owner)
    with opened as app, TestClient(app) as client:
        prepared = coordinator.prepare(original, old_address, "b" * 32)
        coordinator.provide("b" * 32, prepared, 22, "fixture", "synthetic")
        observed = client.post(collect_path, params=scope | target, headers=headers | {dispatch_header: "b" * 32})
        assert observed.status_code == 200 and observed.json()["status"] == "observed", observed.text
        task_id = int(observed.json()["task_id"])
        raw_path = f"{history}/{task_id}/raw"
        saved = client.get(raw_path, params=scope, headers=headers)
        assert saved.status_code == 200, saved.text
        before = client.get(history, params=scope | target | {"operation": operation}, headers=headers)
        saved_row, = before.json()["items"]
        assert int(saved_row["task_id"]) == task_id and saved_row["fact_count"] > 0
        previous_current = current_rows(original)
        assert len(previous_current) == 1

        pending = coordinator.prepare(original, old_address, "c" * 32)
        coordinator.provide("c" * 32, pending, 22, "fixture", "synthetic")
        prepared_owner = coordinator.exact_dispatch_owner(original, old_address, "c" * 32)
        old_admission = prepared_owner._drain_admission()
        scheduler = app.state.catalog_switch_collection_service.scheduler
        job_id = catalog_collection_job_id(operation, old_admission.site_id, original)
        if try_wrong_target:
            wrong_target = target | {"device_id": str(admitted.device)}
            refused = client.post(collect_path, params=scope | wrong_target, headers=old_headers)
            assert refused.status_code == 403, refused.text
            with owner.hold_site() as (site, _, __):
                assert read_collection_task(site, old_admission.task_id).state == "ADMITTED"
            assert prepared_owner.pending.authorized("c" * 32)
        retired = client.delete(device_path, params={"site_id": "8"}, headers=headers)
        assert retired.status_code == 200, retired.text
        replacement = client.post(device_path + "/replace", params=scope, headers=headers, json=values | {
            "org_id": str(admitted.line), "expected_primary_address_id": encode_id(old_address),
        })
        assert replacement.status_code == 200, replacement.text
        successor = int(replacement.json()["device_id"])
        with closing(admitted.site._open("static")) as db:
            new_address, current_ip = db.execute(
                "SELECT address_id,address FROM management_addresses WHERE device_id=?", (successor,),
            ).fetchone()
        assert successor != original and new_address != old_address and current_ip == ip

        if try_wrong_target:
            assert client.post(collect_path, params=scope | {"device_id": str(successor), "address_id": str(new_address)},
                               headers=old_headers).status_code == 403

            def unverified_runtime_identity():
                raise PermissionError("injected runtime pin verification failure")

            with monkeypatch.context() as fault:
                fault.setattr(owner, "hold_identity", unverified_runtime_identity)
                unverifiable = client.post(collect_path, params=scope | target, headers=old_headers)
                assert unverifiable.status_code == 403, unverifiable.text
            with owner.hold_site() as (site, _, __):
                assert read_collection_task(site, old_admission.task_id).state == "ADMITTED"
            assert prepared_owner.pending.authorized("c" * 32)
        rejected = client.post(collect_path, params=scope | target, headers=old_headers)
        assert rejected.status_code == 403, rejected.text
        assert not scheduler.owns_job(job_id, prepared_owner)
        assert not scheduler.owns_parked_device(f"{old_admission.site_id}:{original}", prepared_owner)
        assert scheduler.budget_snapshot()["reserved_raw_bytes"] == 0
        with owner.hold_site() as (site, _, __):
            settled = read_collection_task(site, old_admission.task_id)
        assert (settled.state, settled.outcome, settled.session_id) == ("FAILED", "FAILED", old_admission.session_id)
        assert not prepared_owner.pending.authorized("c" * 32)
        assert client.post(collect_path, params=scope | target, headers=old_headers).status_code == 403
        assert calls == [original] and current_rows(original) == previous_current and current_rows(successor) == []

    cold = admitted.admission()
    cold = admission.ProductRuntimeAdmission(admitted.selection, cold.static_receipt, "d" * 32)
    cold_coordinator, reopened = application(cold)
    scope = scope | {"requested_launch_id": cold.launch_id}
    with reopened as app, TestClient(app) as client:
        query = scope | {"operation": operation, "role": "PRIMARY"}
        original_history = client.get(persisted_history, params=query | target, headers=headers)
        assert original_history.status_code == 200, original_history.text
        originals = {int(item["task_id"]): item for item in original_history.json()["items"]}
        assert len(original_history.json()["items"]) == 2 and len(originals) == 2
        for name in ("session_id", "device_id", "address_id", "role", "outcome", "fact_count", "raw_receipt_sha256"):
            assert originals[task_id][name] == saved_row[name]
        refused = originals[old_admission.task_id]
        assert (int(refused["session_id"]), refused["state"], refused["outcome"], refused["raw_receipt_sha256"]) == (
            old_admission.session_id, "FAILED", "FAILED", None,
        )
        evidence_query = scope | {"session_id": str(saved_row["session_id"]),
                                  "receipt_sha256": saved_row["raw_receipt_sha256"]}
        original_raw = client.get(f"{persisted_history}/{task_id}/raw", params=evidence_query, headers=headers)
        assert original_raw.status_code == 200 and original_raw.content == saved.content
        assert original_raw.headers["x-netconsole-raw-receipt-sha256"] == saved.headers["x-netconsole-raw-receipt-sha256"]
        facts_path = "switch-lldp-neighbors" if operation == "SWITCH_LLDP" else "switch-port-facts"
        original_facts = client.get(f"{persisted_history}/{task_id}/{facts_path}", params=evidence_query, headers=headers)
        assert original_facts.status_code == 200, original_facts.text
        facts = original_facts.json()
        assert (int(facts["device_id"]), int(facts["address_id"]), facts["captured_address"]) == (original, old_address, ip)
        assert len(facts["items"]) == saved_row["fact_count"]
        new_target = {"device_id": str(successor), "address_id": str(new_address)}
        new_history = client.get(persisted_history, params=query | new_target, headers=headers)
        assert new_history.status_code == 200 and new_history.json()["items"] == []
        assert calls == [original] and current_rows(successor) == []

        with pytest.raises(PermissionError):
            cold_coordinator.prepare(original, old_address, "e" * 32)
        with cold.metadata_writer().open(runtime=cold) as writer:
            writer.mutate(lambda site: write_device_metadata(
                site, successor, vendor="H3C", model=None, serial=None, expected_updated_at_ns=None,
            ), device_metadata=True)
        fresh = cold_coordinator.prepare(successor, new_address, "f" * 32)
        cold_coordinator.provide("f" * 32, fresh, 22, "fixture", "synthetic")
        collected = client.post(collect_path, params=scope | new_target, headers=headers | {dispatch_header: "f" * 32})
        assert collected.status_code == 200 and collected.json()["status"] == "observed", collected.text
        new_history = client.get(persisted_history, params=query | new_target, headers=headers)
        assert new_history.status_code == 200, new_history.text
        successor_row, = new_history.json()["items"]
        assert successor_row["task_id"] == collected.json()["task_id"]
        assert successor_row["session_id"] != saved_row["session_id"]
    assert calls == [original, successor] and current_rows(original) == previous_current
    assert len(current_rows(successor)) == 1
