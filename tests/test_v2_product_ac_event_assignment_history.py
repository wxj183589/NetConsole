from contextlib import contextmanager
from hashlib import sha256
import json
from threading import Event

import pytest
from fastapi.testclient import TestClient

from test_v2_product_runtime_ac_resources import (
    _OUTPUTS, DESKTOP_SESSION_HEADER, ProductRuntimeAcResourceCoordinator, ResourceBudget, ResourceSample,
    RuntimeMode, _ReadOnlySite, admission_module, capture, fixed, product, raw,
)
from test_v2_product_runtime_ac_resources import ordinary  # noqa: F401
from test_v2_persistent_fit_ap import enrolled_fit_ap  # noqa: F401


@pytest.mark.parametrize("prior_online", [False, True])
def test_ac_event_history_keeps_assignment_boundaries(ordinary, enrolled_fit_ap, monkeypatch, prior_online):  # noqa: F811
    from netmiko.exceptions import ReadTimeout

    from netconsole.parsers.h3c.ac.wlan_ap_parser import parse_wlan_ap_list
    from netconsole.repositories.v2_persistent_collection_tasks import read_collection_history_task, read_collection_task
    from netconsole.repositories.v2_persistent_device_metadata import write_device_metadata
    from netconsole.repositories.v2_persistent_fit_ap_assignment import replace_fit_ap_controller
    from netconsole.repositories.v2_persistent_management_address import (
        change_management_address, read_management_address_roles, swap_management_address_roles,
    )

    site, original_target, _, keys, other_ac, *_ = enrolled_fit_ap
    line = site.register_organization("fixture line", "line")
    site.register_site_profile("fixture site", line)
    site.set_syslog_settings()
    ap = original_target.request.fit_ap_id
    ac = original_target.request.ac_id
    other_ap = site.resolve_source_device(keys[3])
    address = site.register_management_address(ac, "BACKUP", "192.0.2.45")
    other_address = site.register_management_address(other_ac, "PRIMARY", "192.0.2.46")
    write_device_metadata(site, ap, vendor=None, model=None, serial="SN-01", expected_updated_at_ns=None)
    write_device_metadata(site, other_ap, vendor=None, model=None, serial="SN-02", expected_updated_at_ns=None)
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
    connection_record_override = None
    endpoint = "192.0.2.45"
    serial = "SN-01"

    class Host:
        def __init__(self):
            self.host = endpoint

        def send_command_timing(self, command, **_kwargs):
            if record_timeout and command == capture.CONNECTION_RECORD_COMMAND:
                raise ReadTimeout("synthetic connection-record timeout")
            if connection_record_override is not None and command == capture.CONNECTION_RECORD_COMMAND:
                return connection_record_override
            result = (_OUTPUTS[command].replace("AP-01", "same name AP").replace("10:00:00", record_time)
                      .replace("SN-01", serial))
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
        scope = owner.prepare(int(params["ac_id"]), int(params["address_id"]), dispatch)
        owner.provide(dispatch, scope, 22, "fixture", "synthetic")
        response = client.post(path + "/collect", params=params,
            headers=headers | {"x-netconsole-ac-resource-request": dispatch})
        assert response.status_code == 200 and response.json()["status"] == "observed", response.text
        return int(response.json()["task_id"])

    fingerprint = capture.fit_ap_serial_fingerprint("SN-01")
    with open_client(ordinary.runtime) as (owner, client, params):
        serial = "UNCONFIRMED"
        unconfirmed = owner.read_collection_evidence(collect(owner, client, params, "a" * 32))
        unconfirmed_outputs = json.loads(unconfirmed.payload)
        assert not capture.read_observed_fit_ap_assignments(
            unconfirmed_outputs, parse_wlan_ap_list(unconfirmed_outputs["display wlan ap all"]),
        )
        serial = "SN-01"
        prior_task = collect(owner, client, params, "b" * 32)
        prior_proof = owner.read_collection_evidence(prior_task)
        prior_raw = prior_proof.payload
        assert capture.read_capture_fit_ap_identity_periods(json.loads(prior_raw))[fingerprint] == (ap, 0)
        online = not prior_online
        prior_transition_task = collect(owner, client, params, "6" * 32)
        prior_transition = owner.read_collection_evidence(prior_transition_task)

        database_paths = [site.directory / f"{domain}.sqlite3" for domain in ("static", "dynamic", "tasks", "history")]
        before_read = [file.read_bytes() for file in database_paths]
        binding = {key: params[key] for key in ("site_id", "requested_launch_id")}
        controller_history = client.get(f"/api/v2/integer/catalog/devices/{ap}/fit-ap-controller-history",
            params=binding, headers=headers)
        assert controller_history.status_code == 200, controller_history.text
        assignment_path = path + "/assignment-connection-history"
        assignment_query = binding | {
            "ac_id": str(ac), "fit_ap_id": str(ap), "assignment_period": "0",
            "from_ns": str(unconfirmed.item.observed_at_ns), "before_ns": str(prior_transition.item.observed_at_ns + 1),
        }
        replay = client.get(assignment_path, params=assignment_query, headers=headers)
        assert replay.status_code == 200, replay.text
        assert controller_history.json()["items"] == []
        assert controller_history.json()["unwitnessed_assignment"] == {
            "ac_id": ac, "ac_name": "same name AC", "assignment_period": "0",
        }
        assert replay.json()["scanned_snapshots"] == 3
        rows = replay.json()["observations"]
        assert [(row["task_id"], row["fit_ap_assignment_period"]) for row in rows] == [
            (str(prior_task), "0"), (str(prior_transition_task), "0"),
        ]
        verified = client.get(f"/api/v2/integer/tasks/history/{prior_task}/raw", params=binding | {
            "session_id": rows[0]["session_id"], "receipt_sha256": rows[0]["raw_receipt_sha256"],
        }, headers=headers)
        assert verified.status_code == 200 and verified.content == prior_raw, verified.text
        for wrong_scope, expected in (
            ({"ac_id": str(other_ac)}, 404), ({"fit_ap_id": str(other_ap)}, 404),
            ({"assignment_period": "1"}, 404), ({"site_id": str(site.site_id + 1)}, 409),
        ):
            wrong = client.get(assignment_path, params=assignment_query | wrong_scope, headers=headers)
            assert wrong.status_code == expected, wrong.text
        assert [file.read_bytes() for file in database_paths] == before_read

    replace_fit_ap_controller(site, ap, "same name AP", None, other_ac, "same name AC", None,
                              "192.0.2.46", None, expected_ac_id=ac, expected_assignment_period=0, allow_history_schema=True)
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
        assert observation["fit_ap_assignment_period"] == "0"
        assert observation["record"]["device_time"] == "12-24 10:00:00"
        earlier_events = client.get(path + "/history-events", params=params | {
            "from_ns": str(prior_transition.item.observed_at_ns),
            "before_ns": str(prior_transition.item.observed_at_ns + 1),
        }, headers=headers)
        assert earlier_events.status_code == 200, earlier_events.text
        first_transition, = earlier_events.json()["events"]
        assert first_transition["event_kind"] == ("AP_OFFLINE" if prior_online else "AP_ONLINE")
        assert (first_transition["fit_ap_id"], first_transition["fit_ap_assignment_period"]) == (ap, "0")
        assert first_transition["previous_task_id"] == prior_task
        assert first_transition["task_id"] == prior_transition_task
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
        if prior_online:
            connection_record_override = ("AP name IP address State Time\n"
                                          "00:11:22:33:44:55 192.0.2.99 Run 12-24 10:00:03\n")
        same_period_task = collect(owner, client, params, "e" * 32)
        connection_record_override = None
        same_period_proof = owner.read_collection_evidence(same_period_task)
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
        assert change["fit_ap_assignment_period"] == 2
        event, = history["events"]
        assert event["event_kind"] == "AP_OFFLINE"
        assert int(event["task_id"]) == offline_task and int(event["previous_task_id"]) == same_period_task
        assert (event["fit_ap_id"], event["fit_ap_assignment_period"]) == (ap, 2)
        assert event["previous_observed_at_ns"] == str(same_period_proof.item.observed_at_ns)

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
        assert (second_observation["fit_ap_id"], second_observation["fit_ap_assignment_period"]) == (ap, 2)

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

    new_address = change_management_address(site, ac, role="BACKUP", expected_address_id=address,
        expected_address="192.0.2.45", replacement_address="192.0.2.47", allow_period_schema=True)
    new_endpoint = admission_module.ProductRuntimeAdmission(runtime._selection, runtime._receipt, "7" * 32)
    with open_client(new_endpoint) as (owner, client, params):
        current_scope = params | {"address_id": str(new_address)}
        endpoint, serial, record_timeout = "192.0.2.47", "UNCONFIRMED", False
        unconfirmed_task = collect(owner, client, current_scope, "8" * 32)
        unconfirmed = owner.read_collection_evidence(unconfirmed_task)
        outputs = json.loads(unconfirmed.payload)
        assert not capture.read_observed_fit_ap_assignments(outputs, parse_wlan_ap_list(outputs["display wlan ap all"]))
        serial = "SN-01"
        replacement_task = collect(owner, client, current_scope, "9" * 32)
        replacement = owner.read_collection_evidence(replacement_task)
    replace_fit_ap_controller(site, ap, "same name AP", None, other_ac, "same name AC", None,
                              "192.0.2.46", None, expected_ac_id=ac, expected_assignment_period=2)
    relocated = admission_module.ProductRuntimeAdmission(runtime._selection, runtime._receipt, "3" * 32)
    with open_client(relocated) as (owner, client, params):
        other_scope = params | {"ac_id": str(other_ac), "address_id": str(other_address)}
        endpoint, serial, record_timeout = "192.0.2.46", "SN-02", False
        online = False
        other_prior = owner.read_collection_evidence(collect(owner, client, other_scope, "4" * 32))
        online = True
        other_current = owner.read_collection_evidence(collect(owner, client, other_scope, "5" * 32))
        both_windows = {"from_ns": recent_window["from_ns"], "before_ns": str(other_current.item.observed_at_ns + 1)}
        other_events = client.get(path + "/history-events", params=other_scope | both_windows, headers=headers)
        assert other_events.status_code == 200, other_events.text
        other_event, = other_events.json()["events"]
        assert (other_event["apid"], other_event["fit_ap_id"]) == (event["apid"], other_ap)
        assert other_event["previous_observed_at_ns"] == str(other_prior.item.observed_at_ns)

        before_read = [file.read_bytes() for file in database_paths]
        assignment_query = {key: params[key] for key in ("site_id", "requested_launch_id", "ac_id")} | {
            "fit_ap_id": str(ap), "assignment_period": "2", "from_ns": str(prior_proof.item.observed_at_ns),
            "before_ns": str(other_current.item.observed_at_ns + 1),
        }
        selected = client.get(assignment_path, params=assignment_query, headers=headers)
        assert selected.status_code == 200, selected.text
        selected_page = selected.json()
        assert selected_page["time_basis"] == "VERIFIED_AC_OBSERVATION_NS_BEFORE_EXCLUSIVE"
        assert selected_page["scanned_snapshots"] == 6
        rows = selected_page["observations"]
        assert [int(row["task_id"]) for row in rows] == [new_task, same_period_task, offline_task, timeout_task, replacement_task]
        assert [int(row["address_id"]) for row in rows] == [address] * 4 + [new_address]
        assert {row["role"] for row in rows} == {"BACKUP"}
        assert {(str(row["fit_ap_id"]), row["fit_ap_assignment_period"]) for row in rows} == {(str(ap), "2")}
        assert rows[-2]["reason"] == "CONNECTION_RECORD_NOT_CAPTURED" and rows[-2]["record"] is None
        row = rows[-1]
        assert (row["address"], row["observed_at_ns"], row["raw_sha256"], row["raw_receipt_sha256"]) == (
            "192.0.2.47", str(replacement.item.observed_at_ns), sha256(replacement.payload).hexdigest(),
            replacement.item.raw_receipt_sha256,
        )
        raw_query = {key: params[key] for key in ("site_id", "requested_launch_id")} | {
            "session_id": row["session_id"], "receipt_sha256": row["raw_receipt_sha256"],
        }
        archive_raw = client.get(f"/api/v2/integer/tasks/history/{row['task_id']}/raw", params=raw_query, headers=headers)
        assert archive_raw.status_code == 200 and archive_raw.content == replacement.payload, archive_raw.text

        old_assignment = client.get(assignment_path, params=assignment_query | {"assignment_period": "0"}, headers=headers)
        assert old_assignment.status_code == 200, old_assignment.text
        assert [(row["task_id"], row["fit_ap_assignment_period"]) for row in old_assignment.json()["observations"]] == [
            (str(prior_task), "0"), (str(prior_transition_task), "0"),
        ]
        other_assignment = client.get(assignment_path, params=assignment_query | {
            "ac_id": str(other_ac), "fit_ap_id": str(other_ap), "assignment_period": "0",
        }, headers=headers)
        assert other_assignment.status_code == 200, other_assignment.text
        assert [row["task_id"] for row in other_assignment.json()["observations"]] == [
            str(other_prior.task.task_id), str(other_current.task.task_id),
        ]
        reused_mac = client.get(assignment_path, params=assignment_query | {
            "ac_id": str(other_ac), "assignment_period": "3",
        }, headers=headers)
        assert reused_mac.status_code == 200, reused_mac.text
        assert reused_mac.json()["scanned_snapshots"] == 2 and reused_mac.json()["observations"] == []
        empty_with_cursor = client.get(assignment_path, params=assignment_query | {
            "from_ns": str(unconfirmed.item.observed_at_ns), "limit": "1",
        }, headers=headers)
        assert empty_with_cursor.status_code == 200, empty_with_cursor.text
        incomplete_page = empty_with_cursor.json()
        assert incomplete_page["observations"] == [] and incomplete_page["scanned_snapshots"] == 1
        cursor = incomplete_page["next_cursor"]
        assert int(cursor["task_id"]) == unconfirmed_task
        successor = client.get(assignment_path, params=assignment_query | {
            "from_ns": str(unconfirmed.item.observed_at_ns),
            "after_ns": cursor["observed_at_ns"], "after_task_id": str(cursor["task_id"]), "limit": "1",
        }, headers=headers)
        assert successor.status_code == 200, successor.text
        assert [int(row["task_id"]) for row in successor.json()["observations"]] == [replacement_task]
        for wrong_scope, expected in (
            ({"ac_id": str(other_ac)}, 404), ({"fit_ap_id": str(other_ap)}, 404),
            ({"assignment_period": "3"}, 404), ({"site_id": str(site.site_id + 1)}, 409),
            ({"requested_launch_id": "7" * 32}, 409), ({"ap_mac": "001122334455"}, 400),
        ):
            rejected = client.get(assignment_path, params=assignment_query | wrong_scope, headers=headers)
            assert rejected.status_code == expected, rejected.text
        assert [file.read_bytes() for file in database_paths] == before_read

        archived = client.get(path + "/history-events", params=params | recent_window, headers=headers)
        assert archived.status_code == 200, archived.text
        archived_event, = archived.json()["events"]
        assert (archived_event["fit_ap_id"], archived_event["fit_ap_assignment_period"]) == (ap, 2)
        assert (archived_event["ac_id"], archived_event["address_id"], archived_event["role"], archived_event["address"]) == (
            ac, address, "BACKUP", "192.0.2.45",
        )
        for wrong_scope, expected in (
            (params | {"ac_id": str(other_ac)}, 404),
            (params | {"address_id": str(other_address)}, 404),
            (params | {"address_id": str(new_address)}, 200),
        ):
            wrong = client.get(path + "/history-events", params=wrong_scope | both_windows, headers=headers)
            assert wrong.status_code == expected, wrong.text
            if expected == 200:
                assert wrong.json()["events"] == []

        exact = client.get(path + "/connection-history", params=params | {
            "role": archived_event["role"], "address": archived_event["address"], "ap_mac": archived_event["ap_mac"],
            "from_ns": archived_event["observed_at_ns"], "before_ns": str(offline_proof.item.observed_at_ns + 1),
        }, headers=headers)
        assert exact.status_code == 200, exact.text
        connection, = exact.json()["observations"]
        assert (connection["fit_ap_id"], connection["fit_ap_assignment_period"], connection["record"]["device_time"]) == (
            ap, 2, "12-24 10:00:04",
        )
        assert connection["raw_receipt_sha256"] == archived_event["raw_receipt_sha256"]
        for prefix, proof in (("previous_", same_period_proof), ("", offline_proof)):
            download = client.get(f"/api/v2/integer/tasks/history/{archived_event[prefix + 'task_id']}/raw", params={
                "site_id": params["site_id"], "requested_launch_id": params["requested_launch_id"],
                "session_id": str(archived_event[prefix + "session_id"]),
                "receipt_sha256": archived_event[prefix + "raw_receipt_sha256"],
            }, headers=headers)
            assert download.status_code == 200 and download.content == proof.payload, download.text

        record_header = "AP name IP address State Time\n"
        # The command's event IP differs from the inventory IP and the AC endpoint.
        alias = "00:11:22:33:44:55 192.0.2.99 Run 12-24 10:00:05\n"
        named = "same name AP 192.0.2.41 Run 12-24 10:00:06\n"
        captured = []
        for dispatch, selector, identity, expected in (
            ("a", alias, "SN-02", None),
            ("b", "0011-2233-4466 192.0.2.41 Run 12-24 10:00:05\n", "SN-02", "CONNECTION_RECORD_ABSENT"),
            ("c", alias + alias.replace("00:11:22:33:44:55", "0011-2233-4455"), "SN-02", "CONNECTION_RECORD_IDENTITY_UNPROVEN"),
            ("d", named + alias, "SN-02", "CONNECTION_RECORD_IDENTITY_UNPROVEN"),
            ("e", alias, "UNCONFIRMED", "AP_IDENTITY_UNPROVEN"),
        ):
            connection_record_override = record_header + selector
            serial = identity
            proof = owner.read_collection_evidence(collect(owner, client, other_scope, dispatch * 32))
            assert json.loads(proof.payload)[capture.CONNECTION_RECORD_COMMAND] == connection_record_override
            assert proof.task.state == "COMPLETED" and proof.item.fact_count == 1
            captured.append((proof, expected))
        connection_record_override = record_header + alias
        serial = "SN-02"
        inventory = "display wlan ap all"
        with monkeypatch.context() as collision:
            collision.setitem(_OUTPUTS, inventory,
                _OUTPUTS[inventory] + "0011-2233-4455 2 R/M WA6624X SN-08 default 1:00:00\n")
            proof = owner.read_collection_evidence(collect(owner, client, other_scope, "f" * 32))
        assert proof.task.state == "COMPLETED" and proof.item.fact_count == 2
        captured.append((proof, "AP_IDENTITY_UNPROVEN"))

    mac_replay = admission_module.ProductRuntimeAdmission(runtime._selection, runtime._receipt, "c" * 32)
    with open_client(mac_replay) as (owner, client, params):
        before_read = [file.read_bytes() for file in database_paths]
        binding = {key: params[key] for key in ("site_id", "requested_launch_id")}
        scope = binding | {"ac_id": str(other_ac)}
        for proof, reason in captured:
            start = proof.item.observed_at_ns
            window = {"from_ns": str(start), "before_ns": str(start + 1)}
            response = client.get(path + "/connection-history", params=scope | window | {
                "address_id": str(other_address), "role": "PRIMARY", "address": "192.0.2.46", "ap_mac": "001122334455",
            }, headers=headers)
            assert response.status_code == 200, response.text
            observation, = response.json()["observations"]
            assert observation["reason"] == reason, observation
            assignment = client.get(assignment_path, params=scope | window | {
                "fit_ap_id": str(other_ap), "assignment_period": "0",
            }, headers=headers)
            assert assignment.status_code == 200, assignment.text
            rows = assignment.json()["observations"]
            events = client.get(path + "/history-events", params=scope | window | {
                "address_id": str(other_address),
            }, headers=headers)
            assert events.status_code == 200, events.text
            updates = events.json()["capwap_establishment_updates"]
            if reason is not None:
                assert observation["record"] is None
                assert all(row["record"] is None for row in rows)
                assert updates == []
                continue
            change, = updates
            assert (change["fit_ap_id"], change["fit_ap_assignment_period"]) == (other_ap, "0")
            assert (change["previous_device_time"], change["device_time"]) == ("12-24 10:00:04", "12-24 10:00:05")
            assert (change["previous_task_id"], change["task_id"]) == (other_current.task.task_id, proof.task.task_id)
            assert (change["previous_raw_receipt_sha256"], change["raw_receipt_sha256"]) == (
                other_current.item.raw_receipt_sha256, proof.item.raw_receipt_sha256,
            )
            expected_record = {"ap_name": "same name AP", "apid": "1", "state": "Run",
                               "ip": "192.0.2.99", "device_time": "12-24 10:00:05"}
            for row in (observation, *rows):
                assert row["record"] == expected_record
                assert (row["fit_ap_id"], row["fit_ap_assignment_period"]) == (other_ap, "0")
                assert (row["task_id"], row["session_id"], row["raw_receipt_sha256"]) == (
                    str(proof.task.task_id), str(proof.task.session_id), proof.item.raw_receipt_sha256,
                )
            assert len(rows) == 1 and rows[0]["raw_sha256"] == sha256(proof.payload).hexdigest()
            download = client.get(f"/api/v2/integer/tasks/history/{proof.task.task_id}/raw", params=binding | {
                "session_id": observation["session_id"], "receipt_sha256": observation["raw_receipt_sha256"],
            }, headers=headers)
            assert download.status_code == 200 and download.content == proof.payload, download.text
        assert [file.read_bytes() for file in database_paths] == before_read

        connection_record_override = None
        record_time, online = "10:00:10", prior_online
        role_scope = scope | {"address_id": str(other_address)}
        before_swap = owner.read_collection_evidence(collect(owner, client, role_scope, "1" * 32))

    site.register_management_address(other_ac, "BACKUP", "192.0.2.48")
    initial_roles = read_management_address_roles(site, other_ac)
    swapped_roles = swap_management_address_roles(site, other_ac, expected=initial_roles, allow_role_swap_schema=True)
    restored_roles = swap_management_address_roles(site, other_ac, expected=swapped_roles)
    assert (restored_roles.primary, restored_roles.backup) == (initial_roles.primary, initial_roles.backup)

    after_role_swap = admission_module.ProductRuntimeAdmission(runtime._selection, runtime._receipt, "e" * 32)
    with open_client(after_role_swap) as (owner, client, params):
        role_scope = params | {"ac_id": str(other_ac), "address_id": str(other_address)}
        record_time, online = "10:00:11", True
        after_swap = owner.read_collection_evidence(collect(owner, client, role_scope, "2" * 32))
        assert before_swap.item.observed_at_ns < swapped_roles.revision < restored_roles.revision < after_swap.item.observed_at_ns
        assert (before_swap.item.source_id, before_swap.item.generation_id, before_swap.item.address_id, before_swap.item.role) == (
            after_swap.item.source_id, after_swap.item.generation_id, after_swap.item.address_id, after_swap.item.role,
        )
        record_time, online = "10:00:12", prior_online
        same_role_period = owner.read_collection_evidence(collect(owner, client, role_scope, "3" * 32))
        before_read = [file.read_bytes() for file in database_paths]
        window = role_scope | {"from_ns": str(after_swap.item.observed_at_ns),
                               "before_ns": str(same_role_period.item.observed_at_ns + 1), "limit": "1"}
        history = path + "/history-events"
        response = client.get(history, params=window, headers=headers)
        assert response.status_code == 200, response.text
        page = response.json()
        assert page["events"] == page["capwap_establishment_updates"] == []
        assert page["unresolved"] == [{"task_id": after_swap.task.task_id, "reason": "AC_ENDPOINT_CHANGED"}]
        cursor = page["next_cursor"]
        response = client.get(history, params=window | {"after_ns": cursor["observed_at_ns"],
                                                        "after_task_id": str(cursor["task_id"])}, headers=headers)
        assert response.status_code == 200, response.text
        page = response.json()
        assert page["unresolved"] == [] and page["next_cursor"] is None
        if prior_online:
            assert page["events"] == []
            change, = page["capwap_establishment_updates"]
            assert (change["previous_device_time"], change["device_time"]) == ("12-24 10:00:11", "12-24 10:00:12")
        else:
            assert page["capwap_establishment_updates"] == []
            change, = page["events"]
            assert change["event_kind"] == "AP_OFFLINE"
        assert (change["fit_ap_id"], change["address_id"], change["role"]) == (other_ap, other_address, "PRIMARY")
        assert (change["previous_task_id"], change["task_id"]) == (after_swap.task.task_id, same_role_period.task.task_id)

        binding = {key: params[key] for key in ("site_id", "requested_launch_id")}
        for proof in (before_swap, after_swap, same_role_period):
            download = client.get(f"/api/v2/integer/tasks/history/{proof.task.task_id}/raw", params=binding | {
                "session_id": str(proof.task.session_id), "receipt_sha256": proof.item.raw_receipt_sha256,
            }, headers=headers)
            assert download.status_code == 200 and download.content == proof.payload, download.text
        assert [file.read_bytes() for file in database_paths] == before_read
