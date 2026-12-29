from contextlib import ExitStack, closing
from sqlite3 import OperationalError, connect

import pytest
from fastapi.testclient import TestClient

from netconsole.backend import v2_persistent_catalog as catalog
from netconsole.backend import v2_product_local_source as local_source
from netconsole.backend import v2_product_mr_mesh_approval as approvals
from netconsole.backend import v2_product_runtime_admission as runtime
from netconsole.backend import v2_product_runtime_mr_mesh_recovery as recovery
from netconsole.backend.v2_product_launch_rotation import require_retired_launch_closed
from netconsole.backend.v2_product_runtime_mesh import ProductRuntimeMeshCoordinator
from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample
from netconsole.repositories import v2_online_mr_sessions as online
from netconsole.repositories import v2_persistent_collection_tasks as tasks
from test_v2_config_snapshot_cold_recovery import _write_closed_launch_fixture
from test_v2_product_runtime_heartbeat import enrolled, runtime_site_fixture  # noqa: F401


@pytest.mark.parametrize(("proof", "task_state", "settles"), [
    ("exact", "DISPATCH_CLAIMED", True),
    ("exact", "RUNNING", True),
    ("rollback_retry", "RUNNING", True),
    ("other_launch", "RUNNING", False),
    ("damaged_close", "RUNNING", False),
    ("nonempty_raw", "RUNNING", False),
    ("partial_raw", "RUNNING", False),
    ("changed_address", "RUNNING", False),
    ("same_launch", "RUNNING", False),
    ("unconfirmed_drain", "DRAIN_UNCONFIRMED", False),
])
def test_cold_product_start_settles_only_the_exact_old_online_mr_round(
    monkeypatch, tmp_path, enrolled, proof, task_state, settles,
):
    prior, leaf, _, _, _ = runtime_site_fixture(monkeypatch, tmp_path, enrolled)
    monkeypatch.setattr(recovery, "_protected_profile", local_source._protected_profile)
    monkeypatch.setattr(runtime, "_write_marker_handle", lambda path, data: path.write_bytes(data))
    monkeypatch.setattr(approvals, "open_native_mr_mesh_ssh_session",
                        lambda *_args, **_kwargs: pytest.fail("startup attempted a new device connection"))
    with closing(connect(leaf / "static.sqlite3")) as db, db:
        db.execute("UPDATE devices SET kind='mr' WHERE device_id=11")
    prior.register_local_source(11, 21)
    target = prior.allocate_target(11, 21, "MR_MESH_LINK")
    source = {"source_id": target.source_id, "generation_id": target.generation_id}
    with prior.hold_site() as (site, root, held):
        session = online.create_online_mr_session(
            site, launch_id=prior.launch_id, device_id=11, address_id=21, role=target.role,
            address=target.address, period_seconds=30,
        )
        admitted = online.admit_online_mr_round(site, session, launch_id=prior.launch_id, **source)
        ordinary = tasks.admit_collection_task(site, operation="MR_MESH_LINK", session_id=None,
                                               device_id=11, address_id=21, role=target.role, **source)
        for item in (admitted, ordinary):
            runtime.provision_finite_raw(root, site, held, operation_directory="mr_mesh_link", session_id=item.session_id)
            tasks.transition_collection_task(site, item, expected="ADMITTED", state="DISPATCH_CLAIMED")
            if task_state != "DISPATCH_CLAIMED":
                tasks.transition_collection_task(site, item, expected="DISPATCH_CLAIMED", state="RUNNING")
        if task_state == "DRAIN_UNCONFIRMED":
            tasks.finish_collection_task(site, admitted, outcome=task_state, error_code="HOST_CLOSE_UNCONFIRMED")
        before_history = tasks.read_collection_history_task(site, admitted.task_id)

    folder = leaf / "raw" / "mr_mesh_link" / f"session-{admitted.session_id}"
    if proof == "nonempty_raw":
        (folder / "1.raw").write_bytes(b"preserve partial device output")
    elif proof == "partial_raw":
        (folder / "1.receipt").unlink()
    elif proof == "changed_address":
        with closing(connect(leaf / "static.sqlite3")) as db, db:
            db.execute("UPDATE management_addresses SET address='192.0.2.82' WHERE address_id=21")
    before_raw = {path.name: path.read_bytes() for path in folder.iterdir()}
    verified_launch = "8" * 32 if proof == "other_launch" else prior.launch_id
    closed = _write_closed_launch_fixture(prior, verified_launch)
    with local_source._protected_profile(prior._selection.location.directory) as control, ExitStack() as held:
        require_retired_launch_closed(prior._selection, prior._receipt, control, held,
                                      launch_id=verified_launch, static_file_id=prior.pins.static_file_id)
    if proof == "damaged_close":
        closed.write_bytes(b"damaged closure")

    launch = prior.launch_id if proof == "same_launch" else "b" * 32
    if proof == "rollback_retry":
        commit_finish = online._commit_collection_finish

        def fail_before_round_update(*args, **kwargs):
            commit_finish(*args, **kwargs)
            raise OperationalError("isolated failure before the original round is confirmed")

        with monkeypatch.context() as patch:
            patch.setattr(online, "_commit_collection_finish", fail_before_round_update)
            current = runtime.ProductRuntimeAdmission(prior._selection, prior._receipt, launch)
        with current.hold_site() as (site, _, __):
            assert tasks.read_collection_task(site, admitted.task_id).state == task_state
            assert tasks.read_collection_history_task(site, admitted.task_id) == before_history
            _, rounds, _ = online.read_online_mr_session(site, session.online_session_id)
            assert not rounds[0].confirmed

    completed_at = None
    for _ in range(2):
        current = runtime.ProductRuntimeAdmission(prior._selection, prior._receipt, launch)
        with current.hold_site() as (site, _, __):
            status = tasks.read_collection_task(site, admitted.task_id)
            history = tasks.read_collection_history_task(site, admitted.task_id)
            assert status.session_id == admitted.session_id
            assert status.state == ("FAILED" if settles else task_state)
            assert tasks.read_collection_task(site, ordinary.task_id).state == (
                "DISPATCH_CLAIMED" if task_state == "DISPATCH_CLAIMED" else "RUNNING"
            )
            assert tasks.read_collection_history_task(site, ordinary.task_id) is None
            if settles:
                assert (history.session_id, history.outcome, history.raw_locator) == (admitted.session_id, "FAILED", None)
                assert status.completed_at_ns == history.observed_at_ns
                if completed_at is not None:
                    assert status.completed_at_ns == completed_at
                completed_at = status.completed_at_ns
            else:
                assert history == before_history
            header, rounds, _ = online.read_online_mr_session(site, session.online_session_id)
            assert header.launch_id == prior.launch_id
            assert rounds[0].confirmed == settles
        assert {path.name: path.read_bytes() for path in folder.iterdir()} == before_raw

    if settles:
        budget = ResourceBudget()
        owner = ProductRuntimeMeshCoordinator(current, "MR_MESH_LINK", budget=budget,
                                              sample=lambda: ResourceSample(budget.disk_soft_bytes + 1))
        with catalog.open_v2_persistent_catalog(
            current.enrollment, session_token="b" * 32, launch_id=launch, runtime_admission=current,
            live_static_enrollment=current.live_static_enrollment, runtime_finite_owners={"MR_MESH_LINK": owner},
        ) as app, TestClient(app) as client:
            response = client.get(
                f"/api/v2/integer/catalog/mesh-cycle/mr-mesh-link/sessions/{session.online_session_id}",
                params={"site_id": str(admitted.site_id), "requested_launch_id": launch},
                headers={"x-netconsole-session": "b" * 32},
            )
            assert response.status_code == 200, response.text
            page = response.json()
            assert page["state"] == "INTERRUPTED"
            assert page["items"][0]["state"] == "FAILED" and page["items"][0]["confirmed"]
