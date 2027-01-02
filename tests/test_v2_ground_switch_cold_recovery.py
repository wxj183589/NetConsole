from contextlib import closing

import pytest
from fastapi.testclient import TestClient

from netconsole.backend import v2_persistent_catalog as catalog
from netconsole.backend import v2_product_local_source as local_source
from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission, provision_finite_raw
from netconsole.backend.v2_product_switch_cycle import read_ground_switch_round_evidence
from netconsole.repositories import v2_ground_switch_dispatch_origins as origins
from netconsole.repositories import v2_persistent_collection_tasks as tasks
from netconsole.repositories.v2_ground_switch_dispatch_origins import GroundSwitchDispatch, admit_ground_switch_dispatch
from netconsole.repositories.v2_persistent_catalog import StaticPublicationUnconfirmed
from netconsole.repositories.v2_persistent_device_replacement import register_device_replacement
from netconsole.storage import v2_catalog_operator_receipt as controls
from test_v2_config_snapshot_cold_recovery import _write_closed_launch_fixture
from test_v2_ground_switch_launch import (  # noqa: F401
    _GROUND, _LLDP_OPERATION, _PORT_OPERATION, _TOKEN, _wait, enrolled_fit_ap, ordinary, switch_runtime,
)


@pytest.mark.parametrize("proof", ["exact", "retired", "missing_close", "retained_raw", "missing_pair", "started", "closed_cycle"])
def test_cold_start_settles_preclaim_switch_task_with_exact_cycle_and_empty_raw(
    switch_runtime, monkeypatch, proof,  # noqa: F811
):
    f, guard, _, payload, *_ = switch_runtime
    selected = next(row for row in payload["switch_targets"] if row["operation"] == _PORT_OPERATION)
    with f.runtime.hold_site() as (site, root, held):
        target = f.runtime.allocate_target(int(selected["device_id"]), int(selected["address_id"]), _PORT_OPERATION)
        cycle = origins.create_ground_switch_cycle_origin(
            site, launch_id=f.launch, cycle_id="7" * 32, source_id=target.source_id,
            generation_id=target.generation_id,
            targets=[{**selected, "device_id": target.device_id, "address_id": target.address_id,
                      "role": target.role, "address": target.address}],
        )
        cycle = origins.start_ground_switch_round(site, cycle)
        task = admit_ground_switch_dispatch(
            site, launch_id=f.launch, dispatch=GroundSwitchDispatch(cycle.cycle_id, 1, 1, "9" * 32),
            operation=_PORT_OPERATION, target=target, require_cycle_origin=True,
        )
        provision_finite_raw(root, site, held, operation_directory=_PORT_OPERATION.lower(), session_id=task.session_id)
        if proof == "closed_cycle":
            cycle = origins.close_ground_switch_cycle(site, cycle)

    folder = f.site.directory / "raw" / _PORT_OPERATION.lower() / f"session-{task.session_id}"
    if proof == "retained_raw":
        (folder / "1.raw").write_bytes(b"uncommitted evidence")
    if proof == "missing_pair":
        (folder / "1.receipt").unlink()
    if proof == "started":
        with closing(f.site._open("tasks", writable=True)) as db, db:
            db.execute("UPDATE collection_admissions SET started_at_ns=admitted_at_ns WHERE task_id=?", (task.task_id,))
    if proof == "retired":
        assert f.site.retire_managed_device(task.device_id)
    if proof != "missing_close":
        _write_closed_launch_fixture(f.runtime, f.launch)
    raw_before = {path.name: path.read_bytes() for path in folder.iterdir()}
    monkeypatch.setattr(controls, "_protected_profile", local_source._protected_profile)

    previous = None
    for _ in range(2):
        cold = ProductRuntimeAdmission(f.runtime._selection, f.runtime._receipt, "c" * 32)
        with cold.hold_site() as (site, _, __):
            status = tasks.read_collection_task(site, task.task_id)
            item = tasks.read_collection_history_task(site, task.task_id)
            assert origins.read_ground_switch_cycle_origin(site, launch_id=f.launch, cycle_id=cycle.cycle_id) == cycle
            with closing(site._open("tasks")) as db:
                assert db.execute("SELECT count(*) FROM tasks").fetchone() == (1,)
                assert db.execute("SELECT count(*) FROM sessions").fetchone() == (1,)
                error_code, = db.execute(
                    "SELECT error_code FROM collection_admissions WHERE task_id=?", (task.task_id,),
                ).fetchone()
        assert status.session_id == task.session_id
        if proof in {"exact", "retired"}:
            assert status.state == "FAILED"
            assert error_code == "RETIRED_LAUNCH_CLOSED_WITHOUT_RAW"
            assert (item.task_id, item.session_id, item.outcome, item.raw_locator) == (
                task.task_id, task.session_id, "FAILED", None,
            )
            if previous is not None:
                assert item == previous
            previous = item
        else:
            assert status.state == "ADMITTED" and item is None and error_code is None
        assert {path.name: path.read_bytes() for path in folder.iterdir()} == raw_before
        assert guard.connections == []


@pytest.mark.parametrize(("operation", "proof", "state", "settles"), [
    (_LLDP_OPERATION, "exact", "DISPATCH_CLAIMED", True),
    (_PORT_OPERATION, "exact", "RUNNING", True),
    (_PORT_OPERATION, "missing", "RUNNING", False),
    (_PORT_OPERATION, "wrong_launch", "RUNNING", False),
    (_PORT_OPERATION, "invalid_close", "RUNNING", False),
    (_PORT_OPERATION, "nonempty_raw", "RUNNING", False),
    (_PORT_OPERATION, "changed_endpoint", "RUNNING", False),
    (_PORT_OPERATION, "replaced", "RUNNING", True),
    (_LLDP_OPERATION, "replaced", "DISPATCH_CLAIMED", True),
    (_LLDP_OPERATION, "replaced_changed_endpoint", "RUNNING", False),
    (_PORT_OPERATION, "rollback_retry", "RUNNING", True),
    (_LLDP_OPERATION, "missing_raw_slot", "RUNNING", False),
    (_LLDP_OPERATION, "same_launch", "RUNNING", False),
    (_LLDP_OPERATION, "exact", "ADMITTED", False),
])
def test_ground_switch_cold_start_settles_only_proven_original_dispatch(
    switch_runtime, monkeypatch, operation, proof, state, settles,  # noqa: F811
):
    f, guard, owners, payload, *_ = switch_runtime
    selected = next(row for row in payload["switch_targets"] if row["operation"] != operation)
    with catalog.open_v2_persistent_catalog(
        f.runtime.enrollment, session_token=_TOKEN, launch_id=f.launch, runtime_admission=f.runtime,
        live_static_enrollment=f.runtime.live_static_enrollment, runtime_finite_owners=owners,
    ) as app, TestClient(app) as client:
        try:
            result = client.post(_GROUND + "/start", params=guard.scope, headers=guard.headers,
                                 json={**payload, "switch_targets": [selected]})
            assert result.status_code == 202, result.text
            status = _wait(lambda: client.get(_GROUND + "/status", params=guard.scope, headers=guard.headers).json(),
                           lambda body: body["cycle"]["rounds_completed"] == 1)
            observed, = status["cycle"]["last_results"][0]["items"]
            assert observed["outcome"] == "OBSERVED"
        finally:
            _wait(lambda: client.post(_GROUND + "/stop", params=guard.scope, headers=guard.headers),
                  lambda response: response.status_code == 200)

    # Reproduce an older V2 Tasks store containing only per-dispatch origins.
    with closing(f.site._open("tasks", writable=True)) as db, db:
        db.execute("DROP TABLE ground_switch_round_members")
        db.execute("DROP TABLE ground_switch_cycle_origins")
        cycle_id, round_number = db.execute(
            "SELECT cycle_id,round_number FROM ground_switch_dispatch_origins WHERE task_id=?",
            (int(observed["task_id"]),),
        ).fetchone()
    with f.runtime.hold_site() as (site, root, held):
        target = f.runtime.allocate_target(int(selected["device_id"]), int(selected["address_id"]), operation)
        interrupted = admit_ground_switch_dispatch(
            site, launch_id=f.launch, dispatch=GroundSwitchDispatch(cycle_id, round_number, 2, "9" * 32),
            operation=operation, target=target,
        )
        ordinary_task = tasks.admit_collection_task(
            site, operation=operation, session_id=None, source_id=target.source_id, generation_id=target.generation_id,
            device_id=target.device_id, address_id=target.address_id, role=target.role,
        )
        for item in (interrupted, ordinary_task):
            provision_finite_raw(root, site, held, operation_directory=operation.lower(), session_id=item.session_id)
            if state != "ADMITTED":
                tasks.transition_collection_task(site, item, expected="ADMITTED", state="DISPATCH_CLAIMED")
            if state == "RUNNING":
                tasks.transition_collection_task(site, item, expected="DISPATCH_CLAIMED", state="RUNNING")
        observed_raw = tasks.read_collection_raw_evidence(site, int(observed["task_id"]))

    folder = f.site.directory / "raw" / operation.lower() / f"session-{interrupted.session_id}"
    if proof == "nonempty_raw":
        (folder / "1.raw").write_bytes(b"uncommitted switch output")
    if proof == "missing_raw_slot":
        (folder / "1.receipt").unlink()
    if proof in {"replaced", "replaced_changed_endpoint"}:
        line_id = f.site.register_organization("Ground switch test line", "line")
        f.site.register_site_profile("Ground switch test site", line_id)
        f.site.set_syslog_settings(bind_address="127.0.0.1", port=6514, udp_enabled=False)
        primary = f.site.register_management_address(interrupted.device_id, "PRIMARY", "192.0.2.68")
        assert f.site.retire_managed_device(interrupted.device_id)
        replacement = register_device_replacement(
            f.site, interrupted.device_id, expected_primary_address_id=primary,
            name="Ground switch", kind="switch", org_id=None,
            primary_address="192.0.2.68", backup_address=target.address,
        )
        assert replacement != interrupted.device_id
        assert f.site.register_management_address(replacement, target.role, target.address) != interrupted.address_id
    if proof in {"changed_endpoint", "replaced_changed_endpoint"}:
        with closing(f.site._open("static", writable=True)) as db, db:
            db.execute("UPDATE management_addresses SET address=? WHERE address_id=?",
                       ("192.0.2.70", interrupted.address_id))
    current_table = "switch_port_current" if selected["operation"] == _PORT_OPERATION else "switch_lldp_current"
    with closing(f.site._open("dynamic")) as db:
        current_before = db.execute(f"SELECT * FROM {current_table}").fetchall()
        assert current_before
    raw_before = {path.name: path.read_bytes() for path in folder.iterdir()}
    monkeypatch.setattr(controls, "_protected_profile", local_source._protected_profile)

    historical_scope = {"launch_id": f.launch, "cycle_id": cycle_id, "round_number": round_number}
    before_round = read_ground_switch_round_evidence(f.runtime, **historical_scope)
    launch = f.launch if proof == "same_launch" else "c" * 32
    receipt = f.runtime.static_receipt
    successor = None
    if proof in {"replaced", "replaced_changed_endpoint"}:
        with pytest.raises(StaticPublicationUnconfirmed, match="not the approved published generation"):
            ProductRuntimeAdmission(f.runtime._selection, receipt, launch)
        successor = f.publish_static_fixture()
        receipt = successor
    if proof != "missing":
        closed = _write_closed_launch_fixture(
            f.runtime, "8" * 32 if proof == "wrong_launch" else f.launch, successor=successor,
        )
        if proof == "invalid_close":
            closed.write_bytes(b"invalid close proof")
    if proof == "rollback_retry":
        def fail_commit(*args, **kwargs):
            commit_finish(*args, **kwargs)
            raise RuntimeError("isolated failure before original dispatch commit")

        commit_finish = origins._commit_collection_finish
        with monkeypatch.context() as patch:
            patch.setattr(origins, "_commit_collection_finish", fail_commit)
            failed = ProductRuntimeAdmission(f.runtime._selection, receipt, launch)
        assert read_ground_switch_round_evidence(failed, **historical_scope) == before_round
        with failed.hold_site() as (site, _, __):
            assert tasks.read_collection_task(site, interrupted.task_id).state == state
            assert tasks.read_collection_history_task(site, interrupted.task_id) is None

    completed_at = None
    for _ in range(2):
        cold = ProductRuntimeAdmission(f.runtime._selection, receipt, launch)
        round_evidence = read_ground_switch_round_evidence(cold, **historical_scope)
        assert round_evidence[0] == before_round[0]
        assert tuple(origin for origin, _ in round_evidence) == tuple(origin for origin, _ in before_round)
        with cold.hold_site() as (site, _, __):
            status = tasks.read_collection_task(site, interrupted.task_id)
            item = tasks.read_collection_history_task(site, interrupted.task_id)
            assert (status.session_id, status.state) == (interrupted.session_id, "FAILED" if settles else state)
            assert tasks.read_collection_task(site, ordinary_task.task_id).state == state
            assert tasks.read_collection_history_task(site, ordinary_task.task_id) is None
            assert tasks.read_collection_raw_evidence(site, int(observed["task_id"])) == observed_raw
            with closing(site._open("dynamic")) as db:
                assert db.execute(f"SELECT * FROM {current_table}").fetchall() == current_before
            with closing(site._open("tasks")) as db:
                assert db.execute("SELECT count(*) FROM tasks").fetchone() == (3,)
                assert db.execute("SELECT count(*) FROM sessions").fetchone() == (3,)
            if settles:
                assert (item.task_id, item.session_id, item.outcome, item.raw_locator) == (
                    interrupted.task_id, interrupted.session_id, "FAILED", None,
                )
                assert (item.device_id, item.address_id, item.role) == (
                    interrupted.device_id, interrupted.address_id, interrupted.role,
                )
                assert status.completed_at_ns == item.observed_at_ns
                if completed_at is not None:
                    assert item.observed_at_ns == completed_at
                completed_at = item.observed_at_ns
            else:
                assert item is None and round_evidence == before_round
        assert {path.name: path.read_bytes() for path in folder.iterdir()} == raw_before
        assert guard.connections == [(selected["operation"], int(observed["session_id"]))]

    if settles:
        with catalog.open_v2_persistent_catalog(
            cold.enrollment, session_token=_TOKEN, launch_id=launch, runtime_admission=cold,
            live_static_enrollment=cold.live_static_enrollment,
        ) as app, TestClient(app) as client:
            scope = {"site_id": str(interrupted.site_id), "requested_launch_id": launch}
            response = client.get("/api/v2/integer/tasks/history", params=scope, headers=guard.headers)
            assert response.status_code == 200, response.text
            rows = {row["task_id"]: (row["session_id"], row["state"]) for row in response.json()["items"]}
            assert rows[interrupted.task_id] == (interrupted.session_id, "FAILED")
            assert rows[observed["task_id"]] == (observed["session_id"], "COMPLETED")
