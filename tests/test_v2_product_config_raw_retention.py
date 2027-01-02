"""Cold raw readback from real configuration writers with emulated devices and handles."""

from contextlib import closing, contextmanager
from hashlib import sha256
from io import StringIO
import json
import sqlite3
from threading import Event

from fastapi.testclient import TestClient
import pytest

from netconsole.application.rail_transit import v2_config_snapshot_capture as capture
from netconsole.backend import v2_persistent_catalog as product
from netconsole.backend import v2_product_runtime_config_snapshot as owner_module
from netconsole.backend.desktop_session import DESKTOP_SESSION_HEADER
from netconsole.backend.v2_product_runtime_mesh import runtime_finite_private_command
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from test_v2_config_snapshot_capture import _RUNNING, _SAVED
from test_v2_persistent_collection_tasks import collection_raw_pair, collection_site  # noqa: F401
from test_v2_persistent_fit_ap import enrolled_fit_ap  # noqa: F401
from test_v2_product_runtime_optical import ordinary  # noqa: F401


def test_finite_config_tasks_raw_survives_confirmed_close_on_cold_launch(ordinary, monkeypatch):  # noqa: F811
    from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission
    from netconsole.repositories.v2_persistent_collection_tasks import read_closed_collection_raw

    f = ordinary
    site = f.site
    device = site.register_device("Config switch", kind="switch")
    address = site.register_management_address(device, "PRIMARY", "192.0.2.81")
    monkeypatch.setattr(capture, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    publish = owner_module._publish_approved_empty_pair
    monkeypatch.setattr(owner_module, "_publish_approved_empty_pair",
        lambda *args, **kwargs: publish(*args, **kwargs, write_and_flush=lambda p, b: p.write_bytes(b)))
    outputs = [_RUNNING, "% Unrecognized command"]
    close_pending, closed = Event(), Event()

    class Host:
        host = "192.0.2.81"

        def send_command_timing(self, command, **kwargs):
            return outputs[command == capture.CONFIG_COMMANDS[1][1]]

    def close(*args):
        if close_pending.is_set():
            raise owner_module.HostFitApSshCloseUnconfirmed("synthetic close", closed.is_set)

    monkeypatch.setattr(owner_module, "_open_direct", lambda *args, **kwargs: (Host(), object()))
    monkeypatch.setattr(owner_module, "_close_owned", close)

    @contextmanager
    def live_scope(*args, **kwargs):
        view = _ReadOnlySite(site.directory, site.site_id, Event(), domains=("static",))
        try:
            yield view
        finally:
            view.closed.set()

    monkeypatch.setattr(product, "open_pinned_live_static_catalog_scope", live_scope)
    budget = ResourceBudget()
    options = dict(budget=budget, sample=lambda: ResourceSample(budget.disk_soft_bytes + 1))
    owner = owner_module.ProductRuntimeConfigSnapshotCoordinator(f.runtime, "CONFIG_SNAPSHOT", **options)
    output = StringIO()

    def private(message):
        assert runtime_finite_private_command(message, coordinators={"CONFIG_SNAPSHOT": owner},
            site_id=site.site_id, launch_id=f.launch, running=lambda: True, output=output)
        return json.loads(output.getvalue().splitlines()[-1])

    collected = {}
    with product.open_v2_persistent_catalog(f.runtime.enrollment, session_token="b"*32, launch_id=f.launch,
          live_static_enrollment=f.runtime.live_static_enrollment, runtime_admission=f.runtime,
          runtime_finite_owners={"CONFIG_SNAPSHOT": owner}) as app, TestClient(app) as client:
        scope = dict(site_id=str(site.site_id), requested_launch_id=f.launch, device_id=str(device), address_id=str(address))
        for outcome, token in (("RAW_ONLY", "b"*32), ("FAILED", "c"*32)):
            prepared = private(dict(command="prepare-runtime-collection", operation="config-snapshot", request_id=token,
                site_id=str(site.site_id), launch_id=f.launch, device_id=str(device), address_id=str(address)))
            assert prepared["status"] == "prepared"
            assert private(dict(command="provide-config-snapshot-credential", request_id=token,
                scope=prepared["scope"], port=22, username="fixture", password="synthetic"))["status"] == "accepted"
            headers = {DESKTOP_SESSION_HEADER: "b"*32, "x-netconsole-config-snapshot-request": token}
            if outcome == "FAILED":
                outputs[:] = [_RUNNING, _SAVED]
                close_pending.set()
            response = client.post("/api/v2/integer/catalog/config-snapshot/collect", params=scope, headers=headers)
            if outcome == "FAILED":
                assert response.status_code == 503
                assert not owner.recover_exact(device, address, token)
                closed.set()
                assert owner.recover_exact(device, address, token)
            else:
                assert response.status_code == 200 and response.json()["status"] == "raw_only", response.text
            evidence = owner.read_collection_evidence(owner._latest().last_task_id)
            assert evidence.task.state == evidence.item.outcome == outcome
            assert evidence.item.fact_count is None
            assert read_closed_collection_raw(_ReadOnlySite(site.directory, site.site_id, Event()),
                evidence.item.task_id) == (evidence.item, evidence.payload)
            collected[outcome] = evidence
        owner.request_shutdown()
        assert owner.shutdown_drained
    with closing(site._open("history")) as history_db:
        assert history_db.execute("SELECT count(*) FROM config_snapshot_facts").fetchone() == (0,)

    launch = "f"*32
    runtime = ProductRuntimeAdmission(f.runtime._selection, f.runtime._receipt, launch)
    cold_owner = owner_module.ProductRuntimeConfigSnapshotCoordinator(runtime, "CONFIG_SNAPSHOT", **options)
    with product.open_v2_persistent_catalog(runtime.enrollment, session_token="d"*32, launch_id=launch,
          live_static_enrollment=runtime.live_static_enrollment, runtime_admission=runtime,
          runtime_finite_owners={"CONFIG_SNAPSHOT": cold_owner}) as app, TestClient(app) as client:
        endpoint = "/api/v2/integer/tasks/history"
        scope = dict(site_id=str(site.site_id), requested_launch_id=launch)
        headers = {DESKTOP_SESSION_HEADER: "d"*32}

        def page(**filters):
            result = client.get(endpoint, params=scope | dict(operation="CONFIG_SNAPSHOT", **filters), headers=headers)
            assert result.status_code == 200, result.text
            return result.json()["items"]

        assert {row["state"] for row in page()} == set(collected)
        for outcome, evidence in collected.items():
            item = evidence.item
            tasks = site.directory / "tasks.sqlite3"
            history = site.directory / "history.sqlite3"
            raw = site.directory / "raw" / item.raw_locator
            receipt = raw.with_suffix(".receipt")
            persisted = (tasks, history, raw, receipt)
            before = tuple(file.read_bytes() for file in persisted)
            row, = page(state=outcome)
            assert str(row["task_id"]) == str(item.task_id) and row["raw_receipt_sha256"] == item.raw_receipt_sha256
            query = scope | dict(session_id=row["session_id"], receipt_sha256=row["raw_receipt_sha256"])
            result_path = f"{endpoint}/{row['task_id']}/raw"
            for _ in range(2):
                result = client.get(result_path, params=query, headers=headers)
                assert result.status_code == 200 and result.content == evidence.payload, result.text
                assert result.headers["x-netconsole-raw-receipt-sha256"] == item.raw_receipt_sha256
                assert result.headers["x-netconsole-raw-payload-sha256"] == sha256(evidence.payload).hexdigest()
            assert tuple(file.read_bytes() for file in persisted) == before
            assert client.get(result_path, params=query | {"session_id": str(item.session_id+1)}, headers=headers).status_code == 409

            if outcome == "FAILED":
                with closing(sqlite3.connect(tasks)) as connection, connection:
                    stored_code, = connection.execute("SELECT error_code FROM collection_admissions WHERE task_id=?",
                        (item.task_id,)).fetchone()
                    connection.execute("UPDATE collection_admissions SET error_code=? WHERE task_id=?",
                        ("HOST_CLOSE_UNCONFIRMED", item.task_id))
                assert page(state="FAILED")[0]["raw_receipt_sha256"] is None
                assert client.get(result_path, params=query, headers=headers).status_code == 409
                with closing(sqlite3.connect(tasks)) as connection, connection:
                    connection.execute("UPDATE collection_admissions SET error_code=? WHERE task_id=?",
                        (stored_code, item.task_id))
                alternate_raw = raw.with_name("2.raw")
                alternate_raw.write_bytes(before[-2])
                alternate_raw.with_suffix(".receipt").write_bytes(before[-1])
                alternate_locator = item.raw_locator.rsplit("/", 1)[0] + "/2.raw"
                for path, table in ((tasks, "collection_admissions"), (history, "collection_history_index")):
                    with closing(sqlite3.connect(path)) as connection, connection:
                        connection.execute(f"UPDATE {table} SET raw_locator=? WHERE task_id=?", (alternate_locator, item.task_id))
                assert page(state="FAILED")[0]["raw_receipt_sha256"] is None
                assert client.get(result_path, params=query, headers=headers).status_code == 409
                for path, table in ((tasks, "collection_admissions"), (history, "collection_history_index")):
                    with closing(sqlite3.connect(path)) as connection, connection:
                        connection.execute(f"UPDATE {table} SET raw_locator=? WHERE task_id=?", (item.raw_locator, item.task_id))
                wrong_receipt = json.loads(before[-1]) | {"task_id": item.task_id+1}
                wrong_bytes = json.dumps(wrong_receipt, sort_keys=True, separators=(",", ":")).encode("ascii")
                wrong_sha = sha256(wrong_bytes).hexdigest()
                receipt.write_bytes(wrong_bytes)
                for path, table in ((tasks, "collection_admissions"), (history, "collection_history_index")):
                    with closing(sqlite3.connect(path)) as connection, connection:
                        connection.execute(f"UPDATE {table} SET raw_receipt_sha256=? WHERE task_id=?", (wrong_sha, item.task_id))
                assert client.get(result_path, params=query | {"receipt_sha256": wrong_sha}, headers=headers).status_code == 409


@pytest.mark.parametrize("collection_raw_pair", ["FAILED"], indirect=True)
def test_other_failed_finite_task_does_not_inherit_config_raw_permission(collection_raw_pair):  # noqa: F811
    from netconsole.repositories.v2_persistent_collection_tasks import read_closed_collection_raw, read_exact_persisted_task_raw

    view, admission, raw, _ = collection_raw_pair
    item, content = read_closed_collection_raw(view, admission.task_id)
    assert item.operation == "SWITCH_LLDP" and item.outcome == "FAILED" and content == raw.read_bytes()
    with pytest.raises(PermissionError, match="committed Raw provenance differs"):
        read_exact_persisted_task_raw(view, admission.task_id, admission.session_id, item.raw_receipt_sha256)
