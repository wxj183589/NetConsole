from contextlib import contextmanager
import json
from threading import Event

import pytest
from fastapi.testclient import TestClient

from test_v2_product_runtime_ac_resources import (
    _OUTPUTS, DESKTOP_SESSION_HEADER, ProductRuntimeAcResourceCoordinator, ResourceBudget, ResourceSample,
    RuntimeMode, _ReadOnlySite, admission_module, capture, fixed, ordinary, product, raw,
)
from test_v2_persistent_fit_ap import enrolled_fit_ap


@pytest.mark.parametrize("prior_online", [False, True])
def test_ac_event_history_keeps_assignment_boundaries(ordinary, enrolled_fit_ap, monkeypatch, prior_online):
    from netmiko.exceptions import ReadTimeout

    from netconsole.repositories.v2_persistent_collection_tasks import read_collection_history_task, read_collection_task
    from netconsole.repositories.v2_persistent_device_metadata import write_device_metadata
    from netconsole.repositories.v2_persistent_fit_ap_assignment import replace_fit_ap_controller

    site, original_target, _, _, other_ac, *_ = enrolled_fit_ap
    ap = original_target.request.fit_ap_id
    ac = original_target.request.ac_id
    address = site.register_management_address(ac, "BACKUP", "192.0.2.45")
    site.register_management_address(other_ac, "PRIMARY", "192.0.2.46")
    write_device_metadata(site, ap, vendor=None, model=None, serial="SN-01", expected_updated_at_ns=None)
    for module in (raw, fixed):
        monkeypatch.setattr(module, "pin_persistent_windows_root", admission_module.pin_persistent_windows_root)
        monkeypatch.setattr(module, "_reserve_persistent_v2_collector", admission_module._reserve_persistent_v2_collector)
    monkeypatch.setattr(raw, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    monkeypatch.setattr(capture, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    publish_pair = raw._publish_approved_empty_pair
    monkeypatch.setattr(raw, "_publish_approved_empty_pair", lambda *args, **kwargs: publish_pair(
        *args, **kwargs, write_and_flush=lambda path, body: path.write_bytes(body),
    ))

    online = prior_online
    record_time = "10:00:00"
    record_timeout = False

    class Host:
        host = "192.0.2.45"

        def send_command_timing(self, command, **_kwargs):
            if record_timeout and command == capture.CONNECTION_RECORD_COMMAND:
                raise ReadTimeout("synthetic connection-record timeout")
            result = _OUTPUTS[command].replace("AP-01", "same name AP").replace("10:00:00", record_time)
            return result if online else result.replace(" R/M ", " Idle ").replace(" Run ", " Offline ")

    @contextmanager
    def session(*_args, **_kwargs):
        yield Host()

    @contextmanager
    def live_scope(*_args, **_kwargs):
        view = _ReadOnlySite(site.directory, site.site_id, Event(), domains=("static",))
        try:
            yield view
        finally:
            view.closed.set()

    monkeypatch.setattr(fixed, "open_native_ac_resource_ssh_session", session)
    monkeypatch.setattr(product, "open_pinned_live_static_catalog_scope", live_scope)
    budget = ResourceBudget()
    path = "/api/v2/integer/catalog/ac-fit-ap-resources"
    headers = {DESKTOP_SESSION_HEADER: "b" * 32}

    @contextmanager
    def open_client(runtime):
        owner = ProductRuntimeAcResourceCoordinator(runtime, "AC_FIT_AP_RESOURCES", budget=budget,
            sample=lambda: ResourceSample(budget.disk_soft_bytes + 1))
        params = {"site_id": str(site.site_id), "requested_launch_id": runtime.launch_id,
                  "ac_id": str(ac), "address_id": str(address)}
        with product.open_v2_persistent_catalog(runtime.enrollment, session_token="b" * 32,
            launch_id=runtime.launch_id, live_static_enrollment=runtime.live_static_enrollment,
            runtime_admission=runtime, runtime_finite_owners={"AC_FIT_AP_RESOURCES": owner}) as app, TestClient(app) as client:
            yield owner, client, params

    def collect(owner, client, params, dispatch):
        scope = owner.prepare(ac, address, dispatch)
        owner.provide(dispatch, scope, 22, "fixture", "synthetic")
        response = client.post(path + "/collect", params=params,
            headers=headers | {"x-netconsole-ac-resource-request": dispatch})
        assert response.status_code == 200 and response.json()["status"] == "observed", response.text
        return int(response.json()["task_id"])

    fingerprint = capture.fit_ap_serial_fingerprint("SN-01")
    with open_client(ordinary.runtime) as (owner, client, params):
        prior_task = collect(owner, client, params, "b" * 32)
        prior_proof = owner.read_collection_evidence(prior_task)
        prior_raw = prior_proof.payload
        assert capture.read_capture_fit_ap_identity_periods(json.loads(prior_raw))[fingerprint] == (ap, 0)

    replace_fit_ap_controller(site, ap, "same name AP", None, other_ac, "same name AC", None,
                              "192.0.2.46", None, expected_ac_id=ac, expected_assignment_period=0)
    replace_fit_ap_controller(site, ap, "same name AP", None, ac, "same name AC", None,
                              "192.0.2.44", "192.0.2.45", expected_ac_id=other_ac, expected_assignment_period=1)
    runtime = ordinary.runtime
    reopened = admission_module.ProductRuntimeAdmission(runtime._selection, runtime._receipt, "d" * 32)
    with open_client(reopened) as (owner, client, params):
        old_window = {"from_ns": str(prior_proof.item.observed_at_ns),
                      "before_ns": str(prior_proof.item.observed_at_ns + 1)}
        download = client.get(f"/api/v2/integer/tasks/history/{prior_task}/raw", params={
            "site_id": params["site_id"], "requested_launch_id": params["requested_launch_id"],
            "session_id": str(prior_proof.task.session_id), "receipt_sha256": prior_proof.item.raw_receipt_sha256,
        }, headers=headers)
        assert download.status_code == 200 and download.content == prior_raw, download.text
        recording = client.get(path + "/connection-history", params=params | old_window | {
            "role": "BACKUP", "address": "192.0.2.45", "ap_mac": "001122334455",
        }, headers=headers)
        events = client.get(path + "/history-events", params=params | old_window, headers=headers)
        assert (recording.status_code, events.status_code) == (200, 200), (recording.text, events.text)
        original_recording = recording.json()
        assert (original_recording["role"], original_recording["address"]) == ("BACKUP", "192.0.2.45")
        observation, = original_recording["observations"]
        assert str(observation["fit_ap_id"]) == str(ap)
        assert observation["record"]["device_time"] == "12-24 10:00:00"
        online, record_time = True, "10:00:02"
        new_task = collect(owner, client, params, "c" * 32)
        new_proof = owner.read_collection_evidence(new_task)
        assert capture.read_capture_fit_ap_identity_periods(json.loads(new_proof.payload))[fingerprint] == (ap, 2)
        page = client.get(path + "/history-events", params=params | {
            "from_ns": str(new_proof.item.observed_at_ns), "before_ns": str(new_proof.item.observed_at_ns + 1),
        }, headers=headers)
        assert page.status_code == 200, page.text
        result = page.json()
        assert result["events"] == result["capwap_establishment_updates"] == [], result
        unresolved, = result["unresolved"]
        assert unresolved["reason"] == "FIT_AP_ASSIGNMENT_CHANGED"

        record_time = "10:00:03"
        same_period_task = collect(owner, client, params, "e" * 32)
        online, record_time = False, "10:00:04"
        offline_task = collect(owner, client, params, "f" * 32)
        offline_proof = owner.read_collection_evidence(offline_task)
        recent_window = {"from_ns": str(new_proof.item.observed_at_ns),
                         "before_ns": str(offline_proof.item.observed_at_ns + 1)}
        same_period = client.get(path + "/history-events", params=params | recent_window, headers=headers)
        assert same_period.status_code == 200, same_period.text
        history = same_period.json()
        change, = history["capwap_establishment_updates"]
        assert int(change["task_id"]) == same_period_task
        assert int(change["previous_task_id"]) == new_task and int(change["fit_ap_id"]) == ap
        event, = history["events"]
        assert event["event_kind"] == "AP_OFFLINE"
        assert int(event["task_id"]) == offline_task and int(event["previous_task_id"]) == same_period_task

        recording_scope = params | recent_window | {
            "role": "BACKUP", "address": "192.0.2.45", "ap_mac": "001122334455", "limit": "1",
        }
        first = client.get(path + "/connection-history", params=recording_scope, headers=headers)
        assert first.status_code == 200, first.text
        cursor = first.json()["next_cursor"]
        assert int(cursor["task_id"]) == new_task
        second = client.get(path + "/connection-history", params=recording_scope | {
            "after_ns": cursor["observed_at_ns"], "after_task_id": str(cursor["task_id"]),
        }, headers=headers)
        assert second.status_code == 200, second.text
        second_observation, = second.json()["observations"]
        assert int(second_observation["task_id"]) == same_period_task
        assert second_observation["record"]["device_time"] == "12-24 10:00:03"

        online, record_timeout = True, True
        timeout_task = collect(owner, client, params, "1" * 32)
        timeout_proof = owner.read_collection_evidence(timeout_task)

    cold = admission_module.ProductRuntimeAdmission(runtime._selection, runtime._receipt, "2" * 32)
    with open_client(cold) as (_, client, params):
        detail = client.get(path + "/detail", params=params | {"fit_ap_id": str(ap)}, headers=headers)
        assert detail.status_code == 200, detail.text
        current = detail.json()
        assert current["status"] == "observed", current
        assert current["observed_at_ns"] == str(timeout_proof.item.observed_at_ns)
        assert current["resource"]["serial_number"] == "SN-01"
        assert "connection_record_status" not in current["resource"]

        timeout_window = {"from_ns": current["observed_at_ns"],
                          "before_ns": str(timeout_proof.item.observed_at_ns + 1)}
        events = client.get(path + "/history-events", params=params | timeout_window, headers=headers)
        assert events.status_code == 200, events.text
        event, = events.json()["events"]
        assert (event["event_kind"], int(event["task_id"])) == ("AP_ONLINE", timeout_task)
        assert events.json()["capwap_establishment_updates"] == []

        recordings = client.get(path + "/connection-history", params=params | timeout_window | {
            "role": "BACKUP", "address": "192.0.2.45", "ap_mac": "001122334455",
        }, headers=headers)
        assert recordings.status_code == 200, recordings.text
        unavailable, = recordings.json()["observations"]
        assert unavailable["reason"] == "CONNECTION_RECORD_NOT_CAPTURED" and unavailable["record"] is None

        with cold.hold_site() as (owned, _, __):
            task = read_collection_task(owned, timeout_task)
            history_item = read_collection_history_task(owned, timeout_task)
        assert task.state == "COMPLETED" and history_item.outcome == "OBSERVED"
        recovered = client.get(f"/api/v2/integer/tasks/history/{timeout_task}/raw", params={
            "site_id": params["site_id"], "requested_launch_id": params["requested_launch_id"],
            "session_id": str(task.session_id), "receipt_sha256": history_item.raw_receipt_sha256,
        }, headers=headers)
        assert recovered.status_code == 200 and recovered.content == timeout_proof.payload, recovered.text
        timeout_results = recovered.json()
        assert set(timeout_results) == {*capture.FIT_AP_RESOURCE_COMMANDS, capture.FIT_AP_CAPTURE_IDENTITY}
        assert capture.read_capture_fit_ap_identity_periods(timeout_results)[fingerprint] == (ap, 2)
