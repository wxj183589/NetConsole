from contextlib import closing
import json

import pytest
from fastapi.testclient import TestClient

from netconsole.backend import v2_persistent_catalog as catalog
from netconsole.backend import v2_product_switch_cycle as switch_cycle
from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission
from netconsole.repositories.v2_ground_switch_dispatch_origins import read_ground_switch_cycle_origin
from test_v2_ground_switch_launch import (  # noqa: F401
    _GROUND, _LLDP_OPERATION, _PORT_OPERATION, _TOKEN, _wait, enrolled_fit_ap, ordinary, switch_runtime,
)


@pytest.mark.parametrize("interruption", ["none", "before_first_task", "after_first_task"])
def test_explicit_ground_cycle_preserves_exact_round_boundary(switch_runtime, monkeypatch, interruption):  # noqa: F811
    f, guard, owners, payload, *_ = switch_runtime
    selected = payload["switch_targets"]

    def cycle_origin():
        with closing(f.site._open("tasks")) as db:
            return db.execute(
                "SELECT launch_id,cycle_id,source_id,generation_id,targets_json,rounds_started,rounds_completed,closed_at_ns "
                "FROM ground_switch_cycle_origins"
            ).fetchone()

    rejected_operation = {"before_first_task": _PORT_OPERATION, "after_first_task": _LLDP_OPERATION}.get(interruption)
    admit_dispatch = switch_cycle.admit_ground_switch_dispatch

    def reject_dispatch(site, *, operation, **kwargs):
        if operation != rejected_operation:
            return admit_dispatch(site, operation=operation, **kwargs)
        assert cycle_origin()[5:8] == (1, 0, None)
        raise PermissionError("synthetic interruption before native admission")

    if rejected_operation is not None:
        monkeypatch.setattr(switch_cycle, "admit_ground_switch_dispatch", reject_dispatch)

    completed = int(interruption == "none")
    expected_tasks = {"none": 2, "before_first_task": 0, "after_first_task": 1}[interruption]
    with catalog.open_v2_persistent_catalog(
        f.runtime.enrollment, session_token=_TOKEN, launch_id=f.launch, runtime_admission=f.runtime,
        live_static_enrollment=f.runtime.live_static_enrollment, runtime_finite_owners=owners,
    ) as app, TestClient(app) as client:
        def request(method, suffix, **kwargs):
            return client.request(method, _GROUND + suffix, params=guard.scope, headers=guard.headers, **kwargs)

        try:
            started = request("POST", "/start", json=payload)
            assert started.status_code == 202, started.text
            # WAITING also describes the period before the first round is admitted.
            live = _wait(lambda: request("GET", "/status").json(), lambda result: (
                result["cycle"]["state"] == "FAILED"
                or (result["cycle"]["state"] == "WAITING" and result["cycle"]["rounds_started"] > 0)
            ))
            generation = live["cycle"]["generation"]
            assert live["cycle"]["rounds_completed"] == completed
            running = cycle_origin()
            assert running[0] == f.launch and running[5:8] == (1, completed, None)
            assert json.loads(running[4]) == [
                {"operation": row["operation"], "device_id": int(row["device_id"]),
                 "address_id": int(row["address_id"]), "role": "BACKUP", "address": "192.0.2.69"}
                for row in selected
            ]
            assert request("POST", "/cycle/stop", json={"generation": generation + 1}).status_code == 409
            assert cycle_origin() == running
            stopped = _wait(lambda: request("POST", "/cycle/stop", json={"generation": generation}),
                            lambda response: response.status_code == 200)
            assert stopped.json()["cycle"]["rounds_completed"] == completed
            sealed = cycle_origin()
            assert sealed[:7] == running[:7] and sealed[7] is not None
        finally:
            _wait(lambda: request("POST", "/stop"), lambda response: response.status_code == 200)

    cold = ProductRuntimeAdmission(f.runtime._selection, f.runtime._receipt, "c" * 32)
    assert cold.launch_id != f.launch
    assert cycle_origin() == sealed
    scope = {"launch_id": sealed[0], "cycle_id": sealed[1]}
    with cold.hold_site() as (site, _, __):
        origin = read_ground_switch_cycle_origin(site, **scope)
        assert (origin.site_id, origin.source_id, origin.generation_id) == (site.site_id, *sealed[2:4])
        assert (origin.rounds_started, origin.rounds_completed, origin.closed_at_ns) == (1, completed, sealed[7])
        assert read_ground_switch_cycle_origin(site, **{**scope, "launch_id": cold.launch_id}) is None
    evidence = switch_cycle.read_ground_switch_round_evidence(cold, **scope, round_number=1)
    assert len(evidence) == expected_tasks
    assert all(item.outcome == "OBSERVED" for _, item in evidence)
    with closing(f.site._open("tasks")) as db:
        assert db.execute("SELECT count(*) FROM tasks").fetchone() == (expected_tasks,)
        if expected_tasks:
            assert db.execute(
                "SELECT launch_id,cycle_id,source_id,generation_id,round_number,position "
                "FROM ground_switch_dispatch_origins ORDER BY position"
            ).fetchall() == [(*sealed[:4], 1, position) for position in range(1, expected_tasks + 1)]
    assert len(guard.connections) == expected_tasks
    assert cold.read_resident_plan_intent() is None
