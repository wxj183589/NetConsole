"""Durable AC drain and independently owned Heartbeat through the V2 Catalog."""

from contextlib import closing, contextmanager
from hashlib import sha256
import json
import sqlite3
from threading import Event
from types import SimpleNamespace

from fastapi.testclient import TestClient
import pytest

from netconsole.application.rail_transit import (
    v2_persistent_ac_resources as ac_raw,
    v2_persistent_fit_ap_resources as ac_capture,
    v2_persistent_heartbeat_desktop as heartbeat,
)
from netconsole.application.rail_transit.v2_fit_ap_host_session import HostFitApSshCloseUnconfirmed
from netconsole.backend import (
    v2_persistent_catalog as catalog,
    v2_product_ac_resources_approval as ac_approval,
    v2_product_runtime_admission as admission,
    v2_product_ssh_credentials as credentials,
)
from netconsole.backend.v2_product_runtime_ac_resources import ProductRuntimeAcResourceCoordinator
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample
from netconsole.repositories.v2_persistent_collection_tasks import read_collection_history_task, read_collection_task
from test_v2_persistent_heartbeat import _STAMP, seed_runtime_heartbeat_catalog
from test_v2_product_heartbeat_approval import _Child, _wait
from test_v2_product_runtime_ac_resources import _OUTPUTS
from test_v2_product_runtime_heartbeat import enrolled, runtime_site_fixture  # noqa: F401


@pytest.mark.parametrize("start_before_ground", [True, False], ids=["in-flight", "new-admission"])
def test_ground_ac_close_pending_isolates_disjoint_heartbeat(monkeypatch, tmp_path, enrolled, start_before_ground):  # noqa: F811
    monkeypatch.setattr(
        "test_v2_product_runtime_heartbeat.seed_runtime_heartbeat_catalog",
        lambda directory: seed_runtime_heartbeat_catalog(directory, first_kind="ac"),
    )
    runtime, leaf, _, pin, protected = runtime_site_fixture(monkeypatch, tmp_path, enrolled)
    for module in (ac_raw, ac_approval):
        monkeypatch.setattr(module, "pin_persistent_windows_root", pin)
    for module in (ac_raw, ac_capture):
        monkeypatch.setattr(module, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    monkeypatch.setattr(credentials, "_protected_profile", protected)
    for module in (admission, credentials):
        monkeypatch.setattr(module, "_write_marker_handle", lambda path, data: path.write_bytes(data))
    monkeypatch.setattr(credentials, "protect_windows_data", lambda data, entropy: data[::-1])
    monkeypatch.setattr(credentials, "unprotect_windows_data", lambda data, entropy: data[::-1])
    publish = ac_raw._publish_approved_empty_pair
    monkeypatch.setattr(ac_raw, "_publish_approved_empty_pair", lambda *args, **kwargs: publish(
        *args, **kwargs, write_and_flush=lambda path, data: path.write_bytes(data),
    ))

    ac_calls, heartbeat_calls = [], []
    close_confirmed = Event()
    heartbeat_entered, heartbeat_release = Event(), Event()
    heartbeat_payload = b'{"resp":{"host":"192.0.2.3","seq":1,"rtt":4.25}}'
    ac_address = "192.0.2.1"

    @contextmanager
    def ac_session(slot, *, credential_provider, **kwargs):
        assert credential_provider(slot).slot == slot
        ac_calls.append(slot.capture.approved_address)
        yield SimpleNamespace(host=ac_address, send_command_timing=lambda command, **kwargs: _OUTPUTS[command])
        raise HostFitApSshCloseUnconfirmed("synthetic AC close pending", close_confirmed.is_set)

    def run_fping(**kwargs):
        heartbeat_calls.append(kwargs["target"])
        kwargs["process_observer"](_Child())
        heartbeat_entered.set()
        assert heartbeat_release.wait(12)
        assert not kwargs["stop_event"].is_set()
        kwargs["persist_timed_output"](heartbeat_payload, _STAMP, kwargs["timeout_ms"])
        return iter(())

    monkeypatch.setattr(ac_approval, "open_native_ac_resource_ssh_session", ac_session)
    monkeypatch.setattr(heartbeat, "run_fping_v5_json", run_fping)
    budget = ResourceBudget()
    owner = ProductRuntimeAcResourceCoordinator(
        runtime, "AC_FIT_AP_RESOURCES", budget=budget, sample=lambda: ResourceSample(budget.disk_soft_bytes + 1),
    )
    prefix = "/api/v2/integer"
    scope = {"site_id": str(runtime.enrollment.site_id), "launch_id": runtime.launch_id}
    history_scope = {"site_id": scope["site_id"], "requested_launch_id": runtime.launch_id}
    headers = {"x-netconsole-session": "a" * 32}
    heartbeat_target = {"device_id": "33", "address_id": "23"}
    plan = {
        "quick_ping_targets": [], "heartbeat_targets": [], "syslog": False, "syslog_revision": None,
        "ac_resource_targets": [{"device_id": "11", "address_id": "21", "role": "PRIMARY", "address": ac_address}],
        "period_seconds": 3600,
    }

    with catalog.open_v2_persistent_catalog(
        runtime.enrollment, session_token="a" * 32, launch_id=runtime.launch_id,
        runtime_admission=runtime, live_static_enrollment=runtime.live_static_enrollment,
        runtime_finite_owners={"AC_FIT_AP_RESOURCES": owner},
    ) as app, TestClient(app) as client:
        def get(path):
            response = client.get(prefix + path, params=scope, headers=headers)
            assert response.status_code == 200, response.text
            return response.json()

        def post(path, body=None):
            return client.post(prefix + path, params=scope, headers=headers, json=body)

        def start_probe():
            probe = post("/heartbeat/start", heartbeat_target)
            assert probe.status_code == 202, probe.text
            assert heartbeat_entered.wait(5)
            return probe.json()["run_id"]

        source = post("/runtime/local-source", heartbeat_target)
        assert source.status_code == 200, source.text
        credentials.ProductSshCredentialStore(runtime).save(11, 21, credentials.SshConfiguration(22, "fixture", "synthetic"))
        try:
            if start_before_ground:
                run_id = start_probe()

            started = post("/unattended/start", plan)
            assert started.status_code == 202, started.text
            generation = started.json()["cycle"]["generation"]
            stop = {"generation": generation}
            _wait(lambda: get("/unattended/status")["cycle"]["state"] == "FAILED")
            cycle = get("/unattended/status")["cycle"]
            assert (cycle["rounds_started"], cycle["rounds_completed"], cycle["fault"]) == (
                1, 0, "AC_RESOURCE_ROUND_INCOMPLETE",
            )
            item, = owner.batch.snapshot()["items"]
            assert item["state"] == "drain_unconfirmed"
            task_id = int(item["task_id"])
            with runtime.hold_site() as (site, _, __):
                admitted = read_collection_task(site, task_id)
                initial_history = read_collection_history_task(site, task_id)
                assert (admitted.operation, admitted.outcome) == ("AC_FIT_AP_RESOURCES", "DRAIN_UNCONFIRMED")
                assert (initial_history.session_id, initial_history.outcome) == (admitted.session_id, admitted.outcome)
                assert initial_history.raw_receipt_sha256 == admitted.raw_receipt_sha256
                ac_payload = (leaf / "raw" / initial_history.raw_locator).read_bytes()
                assert json.loads(ac_payload) == _OUTPUTS
            assert post("/unattended/cycle/stop", {"generation": generation + 1}).status_code == 409
            pending = post("/unattended/cycle/stop", stop)
            assert pending.status_code == 202, pending.text
            assert pending.json()["cycle"]["local_stop_pending"]
            assert post("/unattended/start", plan).status_code == 409
            if not start_before_ground:
                run_id = start_probe()
            assert get("/heartbeat/status")["run_id"] == run_id
            assert not get("/heartbeat/status")["drained"]

            close_confirmed.set()
            stopped = post("/unattended/cycle/stop", stop)
            assert stopped.status_code == 200, stopped.text
            assert stopped.json()["cycle"]["state"] == "STOPPED"
            assert stopped.json()["aggregate_reserved_owners"] == []
            assert post("/unattended/cycle/stop", stop).status_code == 409
            assert ac_calls == [ac_address]
            assert get("/heartbeat/status")["run_id"] == run_id
            assert not get("/heartbeat/status")["drained"]

            heartbeat_release.set()
            _wait(lambda: get("/heartbeat/status")["drained"])
            probe_status = get("/heartbeat/status")
            assert (probe_status["run_id"], probe_status["state"]) == (run_id, "COMPLETED")
            assert heartbeat_calls == ["192.0.2.3"]
            selector = {key: str(probe_status["target"][key]) for key in (
                "device_id", "address_id", "source_id", "generation_id", "role",
            )}
            current = post("/heartbeat/current", {"targets": [selector]})
            assert current.status_code == 200, current.text
            reply, = current.json()["current"]
            assert (reply["run_id"], reply["status"]) == (run_id, "REPLY")

            history = client.get(f"{prefix}/tasks/history", params=history_scope | {"operation": "HEARTBEAT"}, headers=headers)
            assert history.status_code == 200, history.text
            observed, = [row for row in history.json()["items"] if row["outcome"] == "OBSERVED"]
            response = client.get(
                f"{prefix}/tasks/history/{observed['task_id']}/raw",
                params=history_scope | {"session_id": observed["session_id"], "receipt_sha256": observed["raw_receipt_sha256"]},
                headers=headers,
            )
            assert response.status_code == 200, response.text
            assert response.content == heartbeat_payload
            assert response.headers["x-netconsole-raw-payload-sha256"] == sha256(heartbeat_payload).hexdigest()
        finally:
            close_confirmed.set()
            heartbeat_release.set()

    history_path = leaf / "history.sqlite3"
    with closing(sqlite3.connect(f"{history_path.as_uri()}?mode=ro", uri=True)) as db:
        terminal = db.execute(
            "SELECT task_id,session_id,outcome,raw_locator FROM collection_history_index ORDER BY task_id",
        ).fetchall()
    ac_terminal, = [row for row in terminal if row[0] == task_id]
    assert ac_terminal == (task_id, admitted.session_id, "FAILED", initial_history.raw_locator)
    assert (leaf / "raw" / ac_terminal[3]).read_bytes() == ac_payload
    probe_terminal, = [row for row in terminal if row[2] == "OBSERVED"]
    assert tuple(map(int, (observed["task_id"], observed["session_id"]))) == probe_terminal[:2]
    assert (leaf / "raw" / probe_terminal[3]).read_bytes() == heartbeat_payload
    with runtime.hold_site() as (site, _, __):
        final_history = read_collection_history_task(site, task_id)
        assert final_history.raw_receipt_sha256 == initial_history.raw_receipt_sha256
        for written_task, written_session, outcome, _ in (ac_terminal, probe_terminal):
            stored = read_collection_task(site, written_task)
            assert (stored.session_id, stored.outcome) == (written_session, outcome)
