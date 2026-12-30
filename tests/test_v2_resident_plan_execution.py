from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from test_v2_product_runtime_resident_switch import (  # noqa: F401
    _ground_requests, _wait, cold_switch_launch, enrolled_fit_ap, ordinary, saved_switch_runtime, switch_mr_runtime,
    switch_runtime,
)

from netconsole.backend.v2_resident_plan_execution import read_resident_plan_execution
from netconsole.core.v2_unattended_plan_contract import AC_MESH_PLAN_FIELD


def _execution(*, state="WAITING", last_round=1, last_time="200", next_time="300"):
    return {
        "active": True, "state": state, "rounds_started": 1, "rounds_completed": 1,
        "last_execution_round": last_round, "last_execution_time_ns": last_time,
        "next_eligible_time_ns": next_time,
    }


def _intent(*, plan=None, action="ACTIVE", pending="a" * 64, mr=None, ac=None):
    return SimpleNamespace(action=action, previous_sha256=pending, plan=plan or {}, mr_cycle=mr, ac_mesh_cycle_id=ac)


def test_projection_uses_only_activation_pending_binding_and_retains_aggregate_results():
    row = {"owner": "quick_ping", "status": "COMPLETED"}
    cycle = {**_execution(), "last_execution_results": [row], "generation": 7, "fault": None}
    observer, mr, ac = Mock(), Mock(), Mock()
    observer.resident_snapshot.side_effect = lambda digest: cycle if digest == "a" * 64 else None

    assert read_resident_plan_execution(_intent(), observer, mr_cycle=mr, ac_cycle=ac) == {
        **_execution(), "last_execution_results": [row], "members": [],
    }
    assert read_resident_plan_execution(_intent(pending="b" * 64), observer, mr_cycle=mr, ac_cycle=ac) is None
    assert read_resident_plan_execution(_intent(action="STOP_REQUESTED"), observer, mr_cycle=mr, ac_cycle=ac) is None
    assert observer.resident_snapshot.call_count == 2
    observer.snapshot.assert_not_called()
    mr.snapshot.assert_not_called()
    ac.snapshot.assert_not_called()


@pytest.mark.parametrize("source", ["mr_mesh_link", "ac_mesh_link"])
def test_native_group_preserves_each_target_clock_and_requires_the_journal_scope(source):
    first = {"device_id": "11", "address_id": "22", "role": "PRIMARY", "address": "192.0.2.10"}
    second = {"device_id": "33", "address_id": "44", "role": "BACKUP", "address": "192.0.2.11"}
    native_id = "c" * 32
    selection = [{**target, "device_id": int(target["device_id"]), "address_id": int(target["address_id"])}
                 for target in [first, second]]
    observer, mr, ac = Mock(), Mock(), Mock()
    observer.resident_snapshot.return_value = _execution(state="RUNNING", last_round=None, last_time=None, next_time=None)
    if source == "mr_mesh_link":
        intent = _intent(mr={"cycle_id": native_id, "targets": selection})
        owner, unrelated = mr, ac
    else:
        intent = _intent(plan={AC_MESH_PLAN_FIELD: selection}, ac=native_id)
        owner, unrelated = ac, mr

    first_member = {**_execution(state="waiting"), "cycle_id": native_id, "target": first,
                    "last": {"task_id": "21", "session_id": "32", "outcome": "OBSERVED"}}
    second_member = {**_execution(state="waiting", last_time="250", next_time="350"), "cycle_id": native_id,
                     "target": second, "last": {"task_id": "23", "session_id": "34", "outcome": "OBSERVED"}}
    members = [first_member, second_member]
    native = {**_execution(state="waiting", last_round=None, last_time=None), "cycle_id": native_id,
              "rounds_started": 2, "rounds_completed": 2, "members": members}
    owner.snapshot.return_value = native

    execution = read_resident_plan_execution(intent, observer, mr_cycle=mr, ac_cycle=ac)
    assert execution["next_eligible_time_ns"] == "300"
    assert execution["rounds_completed"] == 2
    assert execution["last_execution_round"] is execution["last_execution_time_ns"] is None
    assert execution["last_execution_results"] == []
    assert [(row["owner"], row["target"], row["last_execution_time_ns"], row["last"]["task_id"])
            for row in execution["members"]] == [(source, first, "200", "21"), (source, second, "250", "23")]

    observer.resident_snapshot.return_value["state"] = "STOPPING"
    stopped = read_resident_plan_execution(intent, observer, mr_cycle=mr, ac_cycle=ac)
    assert stopped["state"] == "STOPPING"
    assert stopped["next_eligible_time_ns"] is None
    assert all(row["next_eligible_time_ns"] is None for row in stopped["members"])

    for unproven in (
        {**native, "cycle_id": "d" * 32},
        {**native, "members": [second_member, first_member]},
        {**native, "members": [dict(first_member, target={**first, "address": "192.0.2.12"}), second_member]},
    ):
        owner.snapshot.return_value = unproven
        assert read_resident_plan_execution(intent, observer, mr_cycle=mr, ac_cycle=ac) is None
    unrelated.snapshot.assert_not_called()


def test_mixed_plan_keeps_aggregate_timer_and_resource_wait_has_no_eligibility():
    observer, mr, ac = Mock(), Mock(), Mock()
    observer.resident_snapshot.return_value = {**_execution(next_time=None), "last_execution_results": []}
    intent = _intent(plan={"quick_ping": [{"device_id": 11, "address_id": 22}]}, mr={"cycle_id": "b" * 32})

    execution = read_resident_plan_execution(intent, observer, mr_cycle=mr, ac_cycle=ac)
    assert execution["next_eligible_time_ns"] is None
    assert execution["members"] == []
    mr.snapshot.assert_not_called()


def test_saved_switch_http_execution_follows_exact_activation_and_pause(
    saved_switch_runtime, cold_switch_launch, monkeypatch,  # noqa: F811
):
    from netconsole.backend import v2_resident_plan_execution as projection

    fixture, guard, owners, payload, _ = saved_switch_runtime

    def read_plan(request):
        response = request("GET", "/plan")
        assert response.status_code == 200, response.text
        return response.json()

    def observed_plan(request):
        view = _wait(lambda: read_plan(request), lambda body: (
            body["management"]["execution"] is not None
            and body["management"]["execution"]["next_eligible_time_ns"] is not None
        ))
        assert view["management"]["state"] == "ACTIVE"
        execution = view["management"]["execution"]
        assert execution["state"] == "WAITING"
        assert execution["rounds_started"] == execution["rounds_completed"] == execution["last_execution_round"] == 1
        assert int(execution["last_execution_time_ns"]) < int(execution["next_eligible_time_ns"])
        result, = execution["last_execution_results"]
        assert (result["owner"], result["status"]) == ("switch_collection", "COMPLETED")
        assert len(result["items"]) == 2
        return view, {item["task_id"] for item in result["items"]}

    with _ground_requests(fixture.runtime, guard, owners=owners) as (app, request):
        assert read_plan(request)["management"]["execution"] is None
        manual = request("POST", "/start", json=payload | {"period_seconds": 1800})
        assert manual.status_code == 202, manual.text
        manual_cycle = _wait(lambda: request("GET", "/status").json()["cycle"], lambda row: row["rounds_completed"] == 1)
        assert manual_cycle["next_eligible_time_ns"] is not None
        assert read_plan(request)["management"]["execution"] is None
        _wait(lambda: request("POST", "/cycle/stop", json={"generation": manual_cycle["generation"]}),
              lambda response: response.status_code == 200)

        started = request("POST", "/start", json=payload)
        assert started.status_code == 202, started.text
        original_view, original_tasks = observed_plan(request)
        original = fixture.runtime.read_resident_plan_intent()
        _wait(app.state.probe_owned_shutdown, lambda result: result == "closed")

    cold, cold_owners = cold_switch_launch()
    with _ground_requests(cold, guard, owners=cold_owners) as (_, request):
        current_view, current_tasks = observed_plan(request)
        current = cold.read_resident_plan_intent()
        assert current_view["management"]["plan_generation"] == original_view["management"]["plan_generation"]
        assert current.previous_sha256 != original.previous_sha256
        assert current_tasks.isdisjoint(original_tasks)

        entered, release = Event(), Event()
        read_cycle = projection.read_resident_plan_execution

        def hold_execution(*args, **kwargs):
            execution = read_cycle(*args, **kwargs)
            entered.set()
            assert release.wait(10)
            return execution

        monkeypatch.setattr(projection, "read_resident_plan_execution", hold_execution)
        with ThreadPoolExecutor(max_workers=1) as worker:
            in_flight = worker.submit(read_plan, request)
            try:
                assert entered.wait(10)
                pause = {"expected_revision": current_view["revision"],
                         "action_token": current_view["management"]["action_token"]}
                paused = _wait(lambda: request("POST", "/plan/pause", json=pause),
                               lambda response: response.status_code == 200)
                assert paused.json()["management"]["state"] == "PAUSED"
                assert paused.json()["management"]["execution"] is None
            finally:
                release.set()
            assert in_flight.result(timeout=10)["management"]["execution"] is None
        assert read_plan(request)["management"]["execution"] is None


def test_saved_native_mr_group_http_reports_independent_member_clocks(switch_mr_runtime, monkeypatch):  # noqa: F811
    from netconsole.backend import v2_product_mr_mesh_approval as approval
    from netconsole.backend.v2_product_ssh_credentials import ProductSshCredentialStore, SshConfiguration
    from netconsole.backend.v2_unattended_plan import parse_saved_unattended_plan
    from netconsole.repositories.v2_persistent_unattended_plan import save_unattended_plan
    from test_v2_persistent_mr_mesh_link import MR_MESH_COMMAND, _RESPONSE

    fixture, guard, owners, payload, with_mr, device, address, _ = switch_mr_runtime
    second_device = fixture.site.register_device("Second Ground MR", kind="mr")
    second_address = fixture.site.register_management_address(second_device, "PRIMARY", "192.0.2.82")
    ProductSshCredentialStore(fixture.runtime).save(second_device, second_address, SshConfiguration(22, "fixture", "synthetic"))
    targets = [{"device_id": str(key), "address_id": str(endpoint)}
               for key, endpoint in [(device, address), (second_device, second_address)]]
    wire = {key: value for key, value in payload.items() if key not in {"syslog_revision", "switch_targets"}}
    wire["mr_mesh_targets"] = targets
    save_unattended_plan(fixture.site, parse_saved_unattended_plan(wire).repository_payload(fixture.site.site_id), None)
    second_running, finish_second = Event(), Event()

    @contextmanager
    def session(slot, *, credential_provider, **_):
        assert credential_provider(slot).slot == slot

        def output(command, **_):
            assert command == MR_MESH_COMMAND
            if slot.target.device_id == second_device:
                second_running.set()
                assert finish_second.wait(10)
            return _RESPONSE.decode()

        yield SimpleNamespace(host=slot.address, send_command_timing=output)

    monkeypatch.setattr(approval, "open_native_mr_mesh_ssh_session", session)
    with _ground_requests(fixture.runtime, guard, owners=with_mr(fixture.runtime, owners)) as (app, request):
        started = request("POST", "/start", json=wire | {"syslog_revision": None})
        assert started.status_code == 202, started.text

        def read_execution():
            response = request("GET", "/plan")
            assert response.status_code == 200, response.text
            return response.json()["management"]["execution"]

        try:
            assert second_running.wait(10)
            partial = _wait(read_execution, lambda value: value and value["rounds_completed"] == 1)
            assert partial["rounds_started"] == 2 and partial["last_execution_time_ns"] is None
            first, second = partial["members"]
            assert first["last"]["outcome"] == "OBSERVED" and second["last"] is None
            assert partial["next_eligible_time_ns"] == first["next_eligible_time_ns"] is not None
            assert second["next_eligible_time_ns"] is None
        finally:
            finish_second.set()
        result = _wait(read_execution, lambda value: value and value["rounds_completed"] == 2)
        first, second = result["members"]
        assert [row["target"]["device_id"] for row in result["members"]] == [str(device), str(second_device)]
        assert int(first["last_execution_time_ns"]) < int(second["last_execution_time_ns"])
        assert result["last_execution_round"] is result["last_execution_time_ns"] is None
        assert result["last_execution_results"] == []
        _wait(app.state.probe_owned_shutdown, lambda state: state == "closed")
