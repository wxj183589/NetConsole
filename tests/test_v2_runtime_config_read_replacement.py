"""Exact configuration-read settlement across a formal Catalog replacement."""
from contextlib import closing, contextmanager
from shutil import copyfile
from threading import Event

import pytest
from fastapi.testclient import TestClient

from netconsole.backend import v2_persistent_catalog as catalog
from netconsole.backend import v2_product_local_source as source
from netconsole.backend import v2_product_runtime_admission as admission
from netconsole.backend import v2_product_runtime_config_snapshot as config
from netconsole.backend import v2_product_runtime_config_snapshot_recovery as recovery
from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample
from netconsole.repositories import v2_persistent_collection_tasks as tasks
from netconsole.repositories.v2_config_snapshot_schema import upgrade_stopped_config_schema
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from test_v2_runtime_metadata_write import admitted  # noqa: F401


@pytest.mark.parametrize("operation", ["DEVICE_DIAGNOSTIC", "CONFIG_SNAPSHOT"])
@pytest.mark.parametrize("storage_fault", [None, "rollback", "lost_ack"])
def test_retired_prepared_target_settles_original_task(admitted, tmp_path, monkeypatch, operation, storage_fault):  # noqa: F811
    runtime = admitted.owner
    backup = tmp_path / "schema-backup"
    backup.mkdir()
    for name in ("dynamic.sqlite3", "tasks.sqlite3", "history.sqlite3"):
        copyfile(admitted.site.directory / name, backup / name)
    upgrade_stopped_config_schema(
        _ReadOnlySite(admitted.site.directory, admitted.site.site_id, Event()),
        backup_root=backup, recheck_stopped=lambda: True, capability="DEVICE_DIAGNOSTIC_SCHEMA_V1",
    )
    monkeypatch.setattr(admission, "_write_marker_handle", lambda path, payload: path.write_bytes(payload))
    monkeypatch.setattr(source, "_write_marker_handle", lambda path, payload: path.write_bytes(payload))
    monkeypatch.setattr(recovery, "_protected_profile", source._protected_profile)
    monkeypatch.setattr(config, "_open_direct", lambda *a, **kw: pytest.fail("stale endpoint reached SSH"))
    monkeypatch.setattr(config, "_publish_approved_empty_pair", lambda *a, **kw: pytest.fail("stale task reached Raw capture"))

    token, dispatch = "a" * 32, "d" * 32
    headers = {"x-netconsole-session": token}
    params = {"site_id": "8"}
    base = f"/api/v2/integer/catalog/devices/{admitted.device}"
    collect = operation.lower().replace("_", "-")
    launch_params = params | {"requested_launch_id": runtime.launch_id}
    with closing(admitted.site._open("static")) as db:
        old_address, = db.execute(
            "SELECT address_id FROM management_addresses WHERE device_id=? AND role='PRIMARY'", (admitted.device,),
        ).fetchone()
    runtime.register_local_source(admitted.device, old_address)
    budget = ResourceBudget()
    coordinator = config.ProductRuntimeConfigSnapshotCoordinator(
        runtime, operation, budget=budget, sample=lambda: ResourceSample(budget.disk_soft_bytes + 1),
    )
    with catalog.open_v2_persistent_catalog(
        runtime.enrollment, session_token=token, launch_id=runtime.launch_id,
        runtime_admission=runtime, live_static_enrollment=runtime.live_static_enrollment,
        runtime_finite_owners={operation: coordinator},
    ) as app, TestClient(app) as client:
        old = client.get(base, params=params, headers=headers)
        assert old.status_code == 200, old.text
        original_address, = old.json()["addresses"]["items"]
        assert original_address["address_id"] == old_address
        scope = coordinator.prepare(admitted.device, old_address, dispatch)
        coordinator.provide(dispatch, scope, 22, "synthetic", "synthetic")
        owner = coordinator.exact_dispatch_owner(admitted.device, old_address, dispatch)
        initial = owner.read_control_task()
        assert initial.state == "ADMITTED"

        with runtime.hold_site(exclusive=True):
            blocked = client.delete(base, params=params, headers=headers)
            assert blocked.status_code == 409, blocked.text
        retired = client.delete(base, params=params, headers=headers)
        assert retired.status_code == 200, retired.text
        replacement = client.post(base + "/replace", params=launch_params, headers=headers, json={
            "name": "before", "kind": "switch", "org_id": str(admitted.line),
            "primary_address": original_address["address"], "backup_address": None,
            "expected_primary_address_id": old_address,
        })
        assert replacement.status_code == 200, replacement.text
        successor = replacement.json()["device_id"]
        assert successor != admitted.device
        successor_route = f"/api/v2/integer/catalog/devices/{successor}"
        current = client.get(successor_route, params=params, headers=headers)
        assert current.status_code == 200, current.text
        successor_address, = current.json()["addresses"]["items"]
        assert successor_address["address_id"] != old_address
        assert successor_address["address"] == original_address["address"]

        original_transaction = tasks._tasks_history_transaction

        @contextmanager
        def fail_settlement(site, **kwargs):
            with original_transaction(site, **kwargs) as db:
                yield db
                if storage_fault == "rollback":
                    raise OSError("synthetic failure before commit")
            raise OSError("synthetic lost commit acknowledgement")

        with monkeypatch.context() as fault:
            if storage_fault:
                fault.setattr(tasks, "_tasks_history_transaction", fail_settlement)
            response = client.post(
                f"/api/v2/integer/catalog/{collect}/collect",
                params=launch_params | {"device_id": admitted.device, "address_id": old_address},
                headers=headers | {f"x-netconsole-{collect}-request": dispatch},
            )
            if storage_fault:
                assert response.status_code == 503, response.text
                assert owner.unattended_state == "DRAIN_UNCONFIRMED"
                assert owner.read_control_task().state == ("ADMITTED" if storage_fault == "rollback" else "FAILED")
                with pytest.raises(PermissionError, match="native sharing violation"):
                    with runtime.hold_site():
                        pytest.fail("inconclusive settlement released the native guard")
            else:
                assert response.status_code == 200, response.text
                assert (response.json()["status"], response.json()["task_id"]) == ("failed", str(initial.task_id))

        assert owner.recover_drain()
        assert owner.unattended_state == "ATTEMPTED"
        with runtime.hold_site() as (site, _, __):
            item = tasks.read_closed_collection_task(site, initial.task_id)
            history = tasks.read_collection_history_task(site, initial.task_id)
            assert (item.state, item.outcome, item.raw_receipt_sha256) == ("FAILED", "FAILED", None)
            with closing(site._open("tasks")) as db:
                assert db.execute(
                    "SELECT error_code, started_at_ns FROM collection_admissions WHERE task_id=?", (initial.task_id,),
                ).fetchone() == ("target_changed_before_dispatch", None)
            assert (history.device_id, history.address_id, history.session_id, history.outcome, history.raw_locator) == (
                admitted.device, old_address, initial.session_id, "FAILED", None,
            )
            tasks.validate_collection_history_tasks_binding(site, (history,))
        slots = tuple((admitted.site.directory / "raw" / collect.replace("-", "_") / f"session-{initial.session_id}").iterdir())
        assert len(slots) == 2 and all(path.stat().st_size == 0 for path in slots)
        next_scope = coordinator.prepare(successor, successor_address["address_id"], "e" * 32)
        assert (next_scope["device_id"], next_scope["address_id"]) == (str(successor), str(successor_address["address_id"]))
