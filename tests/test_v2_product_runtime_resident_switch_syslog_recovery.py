import pytest

from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission
from netconsole.backend.v2_product_runtime_resident_plan import _claim_syslog_path
from netconsole.backend.v2_product_runtime_syslog import syslog_listener_revision
from netconsole.backend.v2_product_runtime_syslog_history import read_enrolled_syslog_task_raw
from netconsole.backend.v2_unattended_plan import parse_saved_unattended_plan
from netconsole.core.v2_unattended_plan_contract import plan_digest
from netconsole.repositories.v2_persistent_unattended_plan import save_unattended_plan
from test_v2_persistent_syslog_raw_run import assert_synthetic_syslog_raw_hashes, synthetic_syslog_task_rows
from test_v2_product_runtime_resident_switch import (  # noqa: F401
    _configure_resident_syslog, _events, _ground_requests, _origin_progress, _receive_resident_syslog, _wait,
    cold_switch_launch, enrolled_fit_ap, ordinary, saved_switch_runtime, saved_switch_ac_runtime,
    saved_switch_syslog_runtime, switch_mr_runtime, switch_runtime,
)


@pytest.mark.parametrize("saved_switch_syslog_runtime", [False], indirect=True)
@pytest.mark.parametrize("missing_close", [False, True], ids=["archived", "missing-close"])
def test_exact_syslog_stop_fences_initial_pending_switch_plan(
    saved_switch_syslog_runtime, cold_switch_launch, monkeypatch, missing_close,
):
    f, guard, owners, payload, config, _, _ = saved_switch_syslog_runtime
    append = ProductRuntimeAdmission.append_resident_plan_event

    def interrupt_activation(runtime, action, **kwargs):
        if action == "ACTIVE":
            raise OSError("synthetic failure before initial activation")
        return append(runtime, action, **kwargs)

    monkeypatch.setattr(ProductRuntimeAdmission, "append_resident_plan_event", interrupt_activation)
    message = b"<34>Dec 22 12:00:00 initial-pending-syslog"
    with _ground_requests(f.runtime, guard, owners=owners) as (app, call):
        assert call("POST", "/start", json=payload).status_code == 202
        _wait(lambda: call("GET", "/status").json()["cycle"], lambda cycle: cycle["state"] == "FAILED")
        _receive_resident_syslog(call, config, message)
        owner, = [row for row in call("GET", "/tasks").json()["other_runs"] if row["owner"] == "syslog"]
        run_id = owner["run_id"]
        pending = f.runtime.read_resident_plan_intent()
        assert pending.action == "START_PENDING"
        stopped = call("POST", f"/syslog-runs/{run_id}/stop", params={"session_id": run_id})
        assert stopped.status_code == 200 and stopped.json()["archive_confirmed"], stopped.text
        fence = f.runtime.read_resident_plan_intent()
        assert (fence.action, fence.previous_sha256) == ("STOP_REQUESTED", pending.record_sha256)
        _wait(app.state.probe_owned_shutdown, lambda result: result == "closed")

    old_tasks = synthetic_syslog_task_rows(f.site.directory)
    cold, cold_owners = cold_switch_launch()
    if missing_close:
        control = cold._selection.location.directory
        (control / f"syslog-runtime-site-{f.site.site_id}-run-{run_id}-{f.launch}-closed.proof").unlink()
    with _ground_requests(cold, guard, owners=cold_owners) as (_, call):
        assert cold.read_resident_plan_intent() == fence
        assert call("GET", "/status").json()["owners"]["syslog"]["state"] == "NOT_STARTED"
        if missing_close:
            stopped = call("POST", "/stop")
            assert stopped.status_code == 202 and stopped.json()["state"] == "DRAIN_PENDING"
        else:
            _wait(lambda: call("POST", "/stop"), lambda response: response.status_code == 200)
    assert cold.read_resident_plan_intent() == (fence if missing_close else None)
    assert guard.connections == [] and synthetic_syslog_task_rows(f.site.directory) == old_tasks
    assert_synthetic_syslog_raw_hashes(f.site.directory, [message], expected_runs=1)


@pytest.mark.parametrize(("configuration", "gap"), [
    pytest.param("switch", None, id="switch"),
    pytest.param("ac", None, id="switch-ac"),
    pytest.param("mr", None, id="switch-mr"),
    pytest.param("switch", "missing-close", id="missing-earlier-syslog-close"),
    pytest.param("switch", "missing-binding", id="legacy-unbound-claim"),
    pytest.param("switch", "stop", id="explicit-stop-after-activation-failure"),
])
def test_switch_syslog_resumes_after_unactivated_recovery_claim(request, monkeypatch, configuration, gap):
    launch_cold = request.getfixturevalue("cold_switch_launch")
    ac_owner, ac_connections = None, []
    mr_owner, mr_commands = None, []
    with_mr = configuration == "mr"
    if with_mr:
        f, guard, switch_owners, payload, mr_owner, mr, address, mr_commands = request.getfixturevalue("switch_mr_runtime")
        payload |= {
            "mr_mesh_targets": [{"device_id": str(mr), "address_id": str(address)}],
            "switch_targets": [row | {"role": "BACKUP", "address": "192.0.2.69"} for row in payload["switch_targets"]],
        }
        owners, digest = mr_owner(f.runtime, switch_owners), None
    elif configuration == "ac":
        f, guard, owners, payload, plan, ac_owner, ac_connections = request.getfixturevalue("saved_switch_ac_runtime")
        digest = plan_digest(plan)
    else:
        f, guard, owners, payload, plan = request.getfixturevalue("saved_switch_runtime")
        digest = plan_digest(plan)
    config = _configure_resident_syslog(f, monkeypatch)
    saved = {key: value for key, value in payload.items() if key != "syslog_revision"} | {"syslog": True}
    save_unattended_plan(f.site, parse_saved_unattended_plan(saved).repository_payload(f.site.site_id), digest)
    payload = saved | {"syslog_revision": syslog_listener_revision(f.site.site_id, config)}

    def augment(runtime, switch_owners):
        if mr_owner is not None:
            return mr_owner(runtime, switch_owners)
        return switch_owners | ac_owner(runtime) if ac_owner is not None else switch_owners

    first_message = b"<34>Dec 22 12:00:00 activated-resident-syslog"
    with _ground_requests(f.runtime, guard, owners=owners) as (app, call):
        response = call("POST", "/start", json=payload)
        assert response.status_code == 202, response.text
        _receive_resident_syslog(call, config, first_message)
        _wait(lambda: call("GET", "/status").json()["cycle"], lambda cycle: cycle["rounds_completed"] == 1)
        _wait(app.state.probe_owned_shutdown, lambda result: result == "closed")
    active = f.runtime.read_resident_plan_intent()
    assert active.action == "ACTIVE" and active.switch_syslog_run_id is not None

    append = ProductRuntimeAdmission.append_resident_plan_event

    def interrupt_activation(runtime, action, **kwargs):
        if action == "ACTIVE":
            raise OSError("synthetic failure after recovered Syslog listens, before activation")
        return append(runtime, action, **kwargs)

    predecessor, prior = f.runtime, active
    claims, messages = [], [first_message]
    launch_ids = ("c" * 32, "d" * 32) if gap in (None, "missing-close") else ("c" * 32,)
    with monkeypatch.context() as patches:
        patches.setattr(ProductRuntimeAdmission, "append_resident_plan_event", interrupt_activation)
        for launch_id in launch_ids:
            interrupted, switch_owners = launch_cold(predecessor=predecessor, launch_id=launch_id)
            message = f"<34>Dec 22 12:00:00 interrupted-{launch_id[0]}".encode()
            with _ground_requests(interrupted, guard, owners=augment(interrupted, switch_owners)) as (app, call):
                cycle = _wait(lambda: call("GET", "/status").json()["cycle"], lambda row: row["state"] == "FAILED")
                assert cycle["fault"] == "RESIDENT_ADMISSION_UNCONFIRMED"
                claim = interrupted.read_resident_plan_intent()
                assert (claim.action, claim.previous_sha256) == ("RECOVERY_CLAIM", prior.record_sha256)
                assert claim.switch_syslog_run_id > prior.switch_syslog_run_id
                _receive_resident_syslog(call, config, message)
                if gap == "stop":
                    run = str(claim.switch_syslog_run_id)
                    stopped = call("POST", f"/syslog-runs/{run}/stop", params={"session_id": run})
                    assert stopped.status_code == 200, stopped.text
                    assert interrupted.read_resident_plan_intent().action == "STOP_REQUESTED"
                _wait(app.state.probe_owned_shutdown, lambda result: result == "closed")
            assert (len(guard.connections), len(ac_connections), len(mr_commands)) == (2, 2 * bool(ac_owner), int(with_mr))
            claims.append(claim)
            messages.append(message)
            predecessor, prior = interrupted, claim

    roots = _origin_progress(f.site)
    assert len(roots) == len(claims) + 1
    for claim in claims:
        assert any(row[:4] == (claim.launch_id, claim.switch_cycle_id, 0, 0) and row[4] for row in roots)
    assert_synthetic_syslog_raw_hashes(f.site.directory, messages, expected_runs=len(messages))
    old_tasks = synthetic_syslog_task_rows(f.site.directory)
    recovered, switch_owners = launch_cold(predecessor=predecessor, launch_id="e" * 32)
    if gap == "missing-close":
        old = claims[0]
        control = recovered._selection.location.directory
        (control / f"syslog-runtime-site-{f.site.site_id}-run-{old.switch_syslog_run_id}-{old.launch_id}-closed.proof").unlink()
    elif gap == "missing-binding":
        binding = _claim_syslog_path(recovered, _events(predecessor)[-1])
        binding.unlink()
    events = _events(recovered)
    with _ground_requests(recovered, guard, owners=augment(recovered, switch_owners)) as (app, call):
        if gap:
            status = call("GET", "/status").json()
            assert status["owners"]["syslog"]["state"] == "NOT_STARTED"
            assert _origin_progress(f.site) == roots and _events(recovered) == events
            assert (len(guard.connections), len(ac_connections), len(mr_commands)) == (2, 2 * bool(ac_owner), int(with_mr))
            assert synthetic_syslog_task_rows(f.site.directory) == old_tasks
            if gap == "stop":
                _wait(lambda: call("POST", "/stop"), lambda response: response.status_code == 200)
                assert recovered.read_resident_plan_intent() is None
            else:
                assert status["cycle"]["fault"] == "RESIDENT_SWITCH_RECOVERY_BLOCKED"
                assert call("POST", "/start", json=payload).status_code == 409
            return
        cycle = call("GET", "/status").json()["cycle"]
        assert cycle["fault"] is None, cycle
        _wait(lambda: call("GET", "/status").json()["cycle"], lambda cycle: cycle["rounds_completed"] == 1)
        latest = recovered.read_resident_plan_intent()
        assert latest.action == "ACTIVE" and latest.launch_id == recovered.launch_id
        assert latest.switch_syslog_run_id > claims[-1].switch_syslog_run_id
        assert (len(guard.connections), len(ac_connections), len(mr_commands)) == (4, 4 * bool(ac_owner), 2 * int(with_mr))
        for task_id, locator in old_tasks:
            task, raw = read_enrolled_syslog_task_raw(recovered, task_id)
            assert task.outcome == "OBSERVED" and task.raw_locator == locator
            assert raw == (f.site.directory / "raw" / locator).read_bytes()
        _wait(app.state.probe_owned_shutdown, lambda result: result == "closed")
    assert [event["action"] for event in _events(recovered)[len(events):]] == ["RECOVERY_CLAIM", "ACTIVE"]
    assert len(_origin_progress(f.site)) == len(roots) + 1
