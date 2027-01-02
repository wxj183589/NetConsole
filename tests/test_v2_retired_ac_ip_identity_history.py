"""AC collection evidence keeps its original identity when a management IP is reused."""
from contextlib import closing, contextmanager
from hashlib import sha256
from types import SimpleNamespace

from fastapi.testclient import TestClient

from netconsole.application.rail_transit import v2_persistent_ac_resources as raw
from netconsole.application.rail_transit import v2_persistent_fit_ap_resources as capture
from netconsole.backend import v2_persistent_catalog as catalog
from netconsole.backend import v2_product_ac_resources_approval as approval
from netconsole.backend import v2_product_local_source as local_source
from netconsole.backend import v2_product_runtime_admission as admission
from netconsole.backend.desktop_session import DESKTOP_SESSION_HEADER
from netconsole.backend.v2_product_runtime_ac_resources import ProductRuntimeAcResourceCoordinator
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample
from netconsole.repositories.v2_persistent_collection_tasks import read_collection_history_task
from test_v2_product_runtime_ac_resources import _OUTPUTS
from test_v2_runtime_metadata_write import admitted  # noqa: F401


def test_retired_ac_history_survives_same_ip_new_device(admitted, monkeypatch):  # noqa: F811
    def write_marker(path, content):
        path.write_bytes(content)

    for module in (admission, local_source):
        monkeypatch.setattr(module, "_write_marker_handle", write_marker)
    for module in (raw, approval):
        monkeypatch.setattr(module, "pin_persistent_windows_root", admission.pin_persistent_windows_root)
    for module in (raw, capture):
        monkeypatch.setattr(module, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    publish = raw._publish_approved_empty_pair
    monkeypatch.setattr(raw, "_publish_approved_empty_pair", lambda *args, **kwargs: publish(
        *args, **kwargs, write_and_flush=write_marker,
    ))

    ip = "192.0.2.44"
    output = _OUTPUTS
    opened = []

    @contextmanager
    def open_session(slot, *, credential_provider, **_kwargs):
        assert credential_provider(slot).slot == slot
        assert slot.capture.approved_address == ip
        opened.append(slot.capture.ac_id)
        yield SimpleNamespace(host=ip, send_command_timing=lambda command, **_kwargs: output[command])

    monkeypatch.setattr(approval, "open_native_ac_resource_ssh_session", open_session)

    origin = admitted.owner
    token = "a" * 32
    headers = {DESKTOP_SESSION_HEADER: token}
    scope = {"site_id": str(admitted.site.site_id)}
    devices = "/api/v2/integer/catalog/devices"
    resources = "/api/v2/integer/catalog/ac-fit-ap-resources"
    tasks = "/api/v2/integer/tasks/history"
    operation = "AC_FIT_AP_RESOURCES"
    enrollment = {"kind": "ac", "org_id": str(admitted.line), "primary_address": ip, "backup_address": None}
    origin.register_local_source(admitted.device, 1)

    @contextmanager
    def open_catalog(runtime):
        budget = ResourceBudget()
        owner = ProductRuntimeAcResourceCoordinator(
            runtime, operation, budget=budget, sample=lambda: ResourceSample(budget.disk_soft_bytes + 1),
        )
        with catalog.open_v2_persistent_catalog(
            runtime.enrollment, session_token=token, launch_id=runtime.launch_id,
            runtime_admission=runtime, live_static_enrollment=runtime.live_static_enrollment,
            runtime_finite_owners={operation: owner},
        ) as app, TestClient(app, headers=headers) as client:
            yield client, owner, scope | {"requested_launch_id": runtime.launch_id}

    def register(client, name):
        response = client.post(devices, params=scope, json=enrollment | {"name": name})
        assert response.status_code == 200, response.text
        device = int(response.json()["device_id"])
        detail = client.get(f"{devices}/{device}", params=scope)
        assert detail.status_code == 200, detail.text
        endpoint, = detail.json()["addresses"]["items"]
        assert (endpoint["role"], endpoint["address"]) == ("PRIMARY", ip)
        return device, int(endpoint["address_id"])

    def read_current(client, query, target):
        device, address = target
        response = client.get(resources, params=query | {"ac_id": str(device), "address_id": str(address)})
        assert response.status_code == 200, response.text
        return response.json()

    def collect(client, owner, query, target, request_id):
        device, address = target
        prepared = owner.prepare(device, address, request_id)
        owner.provide(request_id, prepared, 22, "fixture", "synthetic")
        response = client.post(resources + "/collect",
            params=query | {"ac_id": str(device), "address_id": str(address)},
            headers={"x-netconsole-ac-resource-request": request_id})
        assert response.status_code == 200 and response.json()["status"] == "observed", response.text
        return int(response.json()["task_id"])

    def persisted_evidence(client, query, target, task, expected):
        device, address = target
        response = client.get(tasks, params=query | {"operation": operation, "device_id": str(device),
            "address_id": str(address), "role": "PRIMARY"})
        assert response.status_code == 200, response.text
        saved, = response.json()["items"]
        assert (int(saved["task_id"]), int(saved["device_id"]), int(saved["address_id"]), saved["state"]) == (
            task, device, address, "COMPLETED",
        )
        assert int(saved["session_id"]) > 0 and saved["raw_receipt_sha256"]
        raw_scope = query | {"session_id": str(saved["session_id"]), "receipt_sha256": saved["raw_receipt_sha256"]}
        response = client.get(f"{tasks}/{task}/raw", params=raw_scope)
        assert response.status_code == 200, response.text
        assert response.json() == expected
        assert response.headers["x-netconsole-raw-receipt-sha256"] == saved["raw_receipt_sha256"]
        assert response.headers["x-netconsole-raw-payload-sha256"] == sha256(response.content).hexdigest()
        return saved, response.content

    with open_catalog(origin) as (client, owner, query):
        old = register(client, "Original AC")
        old_task = collect(client, owner, query, old, "b" * 32)
        assert read_current(client, query, old)["items"][0]["ap_name"] == "AP-01"
        old_evidence = persisted_evidence(client, query, old, old_task, _OUTPUTS)
        retired = client.delete(f"{devices}/{old[0]}", params=scope)
        assert retired.status_code == 200 and retired.json()["retired"] is True, retired.text
        duplicate = client.post(devices, params=scope, json=enrollment | {"name": "Original AC"})
        assert duplicate.status_code == 400, duplicate.text
        new = register(client, "New AC")
        assert new[0] != old[0] and new[1] != old[1]
        before = read_current(client, query, new)
        assert before["status"] == "absent" and before["items"] == []
        output = {command: value.replace("AP-01", "AP-02") for command, value in _OUTPUTS.items()}
        new_task = collect(client, owner, query, new, "c" * 32)
        assert new_task != old_task

    fresh = admission.ProductRuntimeAdmission(admitted.selection, origin._receipt, "d" * 32)
    assert fresh.launch_id != origin.launch_id
    with open_catalog(fresh) as (client, _owner, query):
        assert persisted_evidence(client, query, old, old_task, _OUTPUTS) == old_evidence
        new_evidence, new_payload = persisted_evidence(client, query, new, new_task, output)
        assert new_evidence["session_id"] != old_evidence[0]["session_id"]
        assert new_evidence["raw_receipt_sha256"] != old_evidence[0]["raw_receipt_sha256"]
        assert new_payload != old_evidence[1]
        assert read_current(client, query, new)["items"][0]["ap_name"] == "AP-02"
        stale = client.get(resources, params=query | {"ac_id": str(old[0]), "address_id": str(old[1])})
        assert stale.status_code == 403, stale.text

    with fresh.hold_site() as (site, _, __):
        old_history = read_collection_history_task(site, old_task)
        new_history = read_collection_history_task(site, new_task)
        for history, target, evidence in ((old_history, old, old_evidence[0]), (new_history, new, new_evidence)):
            assert (history.device_id, history.address_id) == target
            assert (history.session_id, history.outcome, history.raw_receipt_sha256) == (
                int(evidence["session_id"]), "OBSERVED", evidence["raw_receipt_sha256"],
            )
        with closing(site._open("static")) as db:
            assert db.execute("SELECT d.device_id, a.address_id, d.retired FROM devices d "
                "JOIN management_addresses a USING(device_id) WHERE a.address=? ORDER BY d.device_id", (ip,)
            ).fetchall() == [(*old, 1), (*new, 0)]
        with closing(site._open("tasks")) as db:
            assert db.execute("SELECT s.task_id, s.session_id, a.device_id, a.address_id FROM sessions s "
                "JOIN collection_admissions a USING(task_id) ORDER BY s.task_id"
            ).fetchall() == [(old_task, old_history.session_id, *old), (new_task, new_history.session_id, *new)]
        with closing(site._open("history")) as db:
            assert db.execute("SELECT task_id, session_id, ac_id, address_id FROM fit_ap_resource_facts ORDER BY task_id"
            ).fetchall() == [(old_task, old_history.session_id, *old), (new_task, new_history.session_id, *new)]
        with closing(site._open("dynamic")) as db:
            assert db.execute("SELECT ac_id, address_id FROM fit_ap_resource_current ORDER BY ac_id").fetchall() == [old, new]
    assert opened == [old[0], new[0]]
