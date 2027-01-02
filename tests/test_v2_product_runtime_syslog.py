"""Ordinary product Syslog dual-protocol sockets, native Raw/Facts and restart."""
import json
from dataclasses import replace
import socket
import time
from types import SimpleNamespace
import pytest

from fastapi.testclient import TestClient
from netconsole.backend.v2_product_runtime_syslog import ProductRuntimeSyslog

from netconsole.application.rail_transit import (
    v2_persistent_syslog_raw_run as raw,
    v2_persistent_syslog_history as history,
    v2_persistent_syslog_segment as segment,
    v2_persistent_raw_pair as pair,
)
from netconsole.backend import v2_product_runtime_resident_plan as resident_plan
from netconsole.backend import v2_product_runtime_syslog_history as syslog_runtime_history
from netconsole.backend import v2_product_runtime_admission as runtime
from netconsole.backend import v2_product_syslog_evidence as evidence
from netconsole.backend import v2_persistent_catalog as catalog
from netconsole.services.local_network_services.syslog_listener_config import SyslogListenerConfig
from test_v2_product_runtime_heartbeat import enrolled, runtime_site_fixture as _runtime_site_fixture  # noqa: F401
from test_v2_product_heartbeat_approval import _wait
from test_v2_persistent_syslog_raw_run import (
    assert_runtime_syslog_counts, runtime_syslog_test_receive_bounds, corrupt_runtime_syslog_test_raw_binding,
    runtime_syslog_finalization_rows,
)


def runtime_site_fixture(monkeypatch, *args, **kwargs):
    site = _runtime_site_fixture(monkeypatch, *args, **kwargs)
    monkeypatch.setattr(resident_plan, "_protected_profile", site[4])
    return site


def _port():
    # Windows may reject an ephemeral TCP candidate for the matching UDP
    # endpoint when that candidate is reserved between the two binds. Choose
    # only a port that accepts both protocols; the product still binds both
    # sockets normally in the actual test.
    for _ in range(32):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp, socket.socket() as tcp:
                udp.bind(("127.0.0.1", 0))
                port = udp.getsockname()[1]
                tcp.bind(("127.0.0.1", port))
                return port
        except OSError:
            continue
    raise OSError("unable to reserve a dual-protocol loopback test port")


def _use_synthetic_resident_plan_files(monkeypatch):
    pin_raw_object = resident_plan._pin_raw_object

    def pin_event(protected, path, held, **kwargs):
        handle, file_id = pin_raw_object(protected, path, held, **kwargs)
        return handle, "d" * 32 if path.name.startswith("unattended-resident-plan-") else file_id

    def create_event(protected, path, held, forbidden):
        handle, _ = protected.api.create_empty_raw_slot(path, held)
        protected.acl.check(handle, protected=False)
        return handle, "d" * 32

    monkeypatch.setattr(resident_plan, "_pin_raw_object", pin_event)
    monkeypatch.setattr(resident_plan, "_create_file", create_event)


@pytest.mark.parametrize(("exact_stop", "initial_activation"), [
    pytest.param(False, "active", id="terminal-stop"),
    pytest.param(True, "active", id="exact-stop"),
    pytest.param(True, "archived", id="pending-archived"),
    pytest.param(True, "archived-repeat", id="pending-archive-after-two-interruptions"),
    pytest.param(True, "missing-earlier-close", id="pending-missing-earlier-syslog-close"),
    pytest.param(True, "missing-close", id="pending-missing-syslog-close"),
    pytest.param(True, "missing-binding", id="pending-missing-listener-binding"),
    pytest.param(True, "missing-launch-close", id="pending-missing-launch-close"),
    pytest.param(True, "explicit-stop", id="pending-explicit-stop"),
    pytest.param(True, "managed-pause", id="managed-pause-resume-delete-recreate"),
])
def test_saved_syslog_only_plan_resumes_after_product_catalog_restart(monkeypatch, tmp_path, enrolled,
                                                                      exact_stop, initial_activation):
    from netconsole.backend import v2_product_runtime_resident_plan as resident
    from test_v2_config_snapshot_cold_recovery import _write_closed_launch_fixture
    from test_v2_persistent_syslog_raw_run import assert_synthetic_syslog_raw_hashes, synthetic_syslog_task_rows

    config = SyslogListenerConfig("127.0.0.1", _port(), True, True)
    owned, leaf, control, pin, protected = runtime_site_fixture(monkeypatch, tmp_path, enrolled, writable_receipt=True)
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "desktop")
    for module in (raw, history, segment):
        monkeypatch.setattr(module, "pin_persistent_windows_root", pin)
    for module in (raw, evidence, resident):
        monkeypatch.setattr(module, "_write_marker_handle", lambda path, data: path.write_bytes(data))
    for module in (resident, evidence, syslog_runtime_history):
        monkeypatch.setattr(module, "_protected_profile", protected)
    monkeypatch.setattr(segment, "_publish_approved_empty_pair", lambda *args, **kwargs:
                        pair._publish_approved_empty_pair(*args, **kwargs, write_and_flush=lambda path, data: path.write_bytes(data)))
    _use_synthetic_resident_plan_files(monkeypatch)
    scope = {"site_id": str(owned.enrollment.site_id), "launch_id": owned.launch_id}
    headers = {"x-netconsole-session": "a" * 32}
    base = "/api/v2/integer/"
    plan_path = base + "unattended/plan"
    start_plan = {"quick_ping_targets": [], "heartbeat_targets": [], "syslog": True, "period_seconds": None}

    def expectation(view):
        return {"expected_revision": view["revision"], "action_token": view["management"]["action_token"]}

    def open_product(owner):
        return catalog.open_v2_persistent_catalog(
            owner.enrollment, session_token="a" * 32, launch_id=owner.launch_id,
            runtime_admission=owner, live_static_enrollment=owner.live_static_enrollment,
        )

    def receive_syslog(client, scope, message):
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
            udp.sendto(message, ("127.0.0.1", config.port))
        _wait(lambda: client.get(base + "syslog/status", params=scope, headers=headers).json()["traffic"]["UDP"]["raw_confirmed_records"] == 1)

    def interrupt_activation(owner, patches):
        append = owner.append_resident_plan_event

        def publish(action, **kwargs):
            if action == "ACTIVE":
                raise OSError("synthetic failure after listener admission")
            return append(action, **kwargs)

        patches.setattr(owner, "append_resident_plan_event", publish)

    with open_product(owned) as app, TestClient(app) as client:
        source = client.post(base + "runtime/local-source", params=scope, headers=headers, json={"device_id": "11", "address_id": "22"})
        assert source.status_code == 200, source.text
        configured = client.get(base + "syslog/config", params=scope, headers=headers)
        assert configured.status_code == 200, configured.text
        saved_config = client.put(base + "syslog/config", params=scope, headers=headers, json={
            **config.as_settings(), "expected_revision": configured.json()["saved_listener"]["revision"],
        })
        assert saved_config.status_code == 200, saved_config.text
        revision = saved_config.json()["saved_listener"]["revision"]
        saved = client.put(base + "unattended/plan", params=scope, headers=headers, json={
            "plan": start_plan, "expected_revision": None, "syslog_revision": revision,
        })
        assert saved.status_code == 200, saved.text
        saved_only = client.get(base + "unattended/status", params=scope, headers=headers).json()
        assert "ground_syslog_run" not in saved_only and owned.read_resident_plan_intent() is None
        with monkeypatch.context() as activation:
            if initial_activation not in {"active", "managed-pause"}:
                interrupt_activation(owned, activation)
            started = client.post(base + "unattended/start", params=scope, headers=headers,
                                  json=start_plan | {"syslog_revision": revision})
        assert started.status_code == 202, started.text
        prior_run = started.json()["ground_syslog_run"]
        prior = owned.read_resident_plan_intent()
        if initial_activation in {"active", "managed-pause"}:
            assert started.json()["cycle"]["state"] == "IDLE", started.text
            assert prior.action == "ACTIVE"
        else:
            assert started.json()["cycle"]["fault"] == "RESIDENT_ADMISSION_UNCONFIRMED", started.text
            assert (prior.action, prior.switch_syslog_run_id) == ("START_PENDING", int(prior_run["run_id"]))
        first = b"<34>Dec 22 12:00:00 host syslog-before-resident-restart"
        receive_syslog(client, scope, first)
        if initial_activation == "explicit-stop":
            stopped = client.post(base + f"unattended/syslog-runs/{prior_run['run_id']}/stop",
                                  params=scope | {"session_id": str(prior_run["session_id"])}, headers=headers)
            assert stopped.status_code == 200 and stopped.json()["archive_confirmed"], stopped.text
            assert owned.read_resident_plan_intent() is None
        elif initial_activation == "managed-pause":
            active_plan = client.get(plan_path, params=scope, headers=headers).json()
            active_action = expectation(active_plan)
            assert active_plan["management"]["state"] == "ACTIVE"
            assert client.request("DELETE", plan_path, params=scope, headers=headers, json=active_action).status_code == 409
            with monkeypatch.context() as held:
                held.setattr(ProductRuntimeSyslog, "stop", lambda _: False)
                pending = client.post(plan_path + "/pause", params=scope, headers=headers, json=active_action)
                assert pending.status_code == 202, pending.text
                assert pending.json()["management"]["state"] == "PAUSE_PENDING"
                assert owned.read_resident_plan_intent().stop_reason == "PAUSE"
                assert client.request("DELETE", plan_path, params=scope, headers=headers,
                                      json=expectation(pending.json())).status_code == 409
                assert client.post(plan_path + "/pause", params=scope, headers=headers, json=active_action).status_code == 409
            paused = client.post(plan_path + "/pause", params=scope, headers=headers, json=expectation(pending.json()))
            assert paused.status_code == 200 and paused.json()["management"]["state"] == "PAUSED", paused.text

    if initial_activation != "active":
        launch_close = _write_closed_launch_fixture(owned, owned.launch_id)
        first_close = control / f"syslog-runtime-site-{scope['site_id']}-run-{prior_run['run_id']}-{owned.launch_id}-closed.proof"
        if initial_activation == "missing-close":
            first_close.unlink()
        elif initial_activation == "missing-binding":
            (control / f"resident-claim-syslog-{scope['site_id']}-{prior.record_sha256}.proof").unlink()
        elif initial_activation == "missing-launch-close":
            launch_close.unlink()

    messages = [first]
    restarted = runtime.ProductRuntimeAdmission(owned._selection, owned.static_receipt, "b" * 32)
    if initial_activation in {"archived-repeat", "missing-earlier-close"}:
        interrupted_scope = scope | {"launch_id": restarted.launch_id}
        with monkeypatch.context() as activation:
            interrupt_activation(restarted, activation)
            with open_product(restarted) as app, TestClient(app) as client:
                status = client.get(base + "unattended/status", params=interrupted_scope, headers=headers).json()
                assert status["cycle"]["fault"] == "RESIDENT_ADMISSION_UNCONFIRMED"
                current = restarted.read_resident_plan_intent()
                assert (current.action, current.previous_sha256) == ("RECOVERY_CLAIM", prior.record_sha256)
                assert current.switch_syslog_run_id > prior.switch_syslog_run_id
                messages.append(b"<34>Dec 22 12:00:01 host syslog-before-second-interruption")
                receive_syslog(client, interrupted_scope, messages[-1])
        _write_closed_launch_fixture(restarted, restarted.launch_id)
        if initial_activation == "missing-earlier-close":
            first_close.unlink()
        prior = current
        restarted = runtime.ProductRuntimeAdmission(owned._selection, owned.static_receipt, "d" * 32)

    original_tasks = synthetic_syslog_task_rows(leaf)
    restarted_scope = scope | {"launch_id": restarted.launch_id}
    with open_product(restarted) as app, TestClient(app) as client:
        status = client.get(base + "unattended/status", params=restarted_scope, headers=headers)
        assert status.status_code == 200, status.text
        if initial_activation == "managed-pause":
            loaded = client.get(plan_path, params=restarted_scope, headers=headers).json()
            assert loaded["management"]["state"] == "PAUSED"
            assert loaded["management"]["plan_generation"] == "1"
            assert status.json()["owners"]["syslog"]["state"] == "NOT_STARTED"
            assert restarted.read_resident_plan_intent() is None and synthetic_syslog_task_rows(leaf) == original_tasks
            assert client.post(base + "unattended/start", params=restarted_scope, headers=headers,
                               json=start_plan | {"syslog_revision": revision}).status_code == 409
            resume = expectation(loaded) | {"syslog_revision": revision}
            assert client.post(plan_path + "/resume", params=restarted_scope, headers=headers,
                               json=resume | {"syslog_revision": "d" * 64}).status_code == 409
            resumed = client.post(plan_path + "/resume", params=restarted_scope, headers=headers, json=resume)
            assert resumed.status_code == 202 and resumed.json()["management"]["state"] == "ACTIVE", resumed.text
            assert client.post(plan_path + "/resume", params=restarted_scope, headers=headers, json=resume).status_code == 409
            current = client.get(base + "unattended/status", params=restarted_scope, headers=headers).json()["ground_syslog_run"]
            assert current["run_id"] != prior_run["run_id"] and current["session_id"] != prior_run["session_id"]
            stop_scope = restarted_scope | {"session_id": str(current["session_id"])}
            stop_endpoint = base + f"unattended/syslog-runs/{current['run_id']}/stop"
            _wait(lambda: client.post(stop_endpoint, params=stop_scope, headers=headers).status_code == 200)
            stopped = client.get(plan_path, params=restarted_scope, headers=headers).json()
            assert stopped["management"]["state"] == "STOPPED"
            delete = expectation(stopped)
            deleted = client.request("DELETE", plan_path, params=restarted_scope, headers=headers, json=delete)
            assert deleted.status_code == 200 and deleted.json()["management"]["state"] == "ABSENT", deleted.text
            assert deleted.json()["schema_ready"] and deleted.json()["plan"] is None
            old_scope = restarted_scope | {"plan_generation": "1", "limit": "1"}
            executions_response = client.get(plan_path + "/executions", params=old_scope, headers=headers)
            assert executions_response.status_code == 200
            assert executions_response.headers["Cache-Control"] == "no-store"
            current_execution, = executions_response.json()["items"]
            assert current_execution["run_id"] == str(current["run_id"])
            assert current_execution["origin_launch_id"] == restarted.launch_id and current_execution["tasks"] == []
            old_scope |= {"cursor": executions_response.json()["next_cursor"]}
            executions_response = client.get(plan_path + "/executions", params=old_scope, headers=headers)
            assert executions_response.status_code == 200 and executions_response.json()["next_cursor"] is None
            original_execution, = executions_response.json()["items"]
            assert original_execution["run_id"] == str(prior_run["run_id"])
            assert original_execution["origin_launch_id"] == owned.launch_id
            assert original_execution["state"] == "COMPLETED"
            assert [item["task_id"] for item in original_execution["tasks"]] == [str(task_id) for task_id, _ in original_tasks]
            for task_id, locator in original_tasks:
                task, raw_bytes = syslog_runtime_history.read_enrolled_syslog_task_raw(restarted, task_id)
                assert (task.outcome, task.raw_locator) == ("OBSERVED", locator)
                assert raw_bytes == (leaf / "raw" / locator).read_bytes()
                assert original_execution["tasks"][0]["history"]["raw_receipt_sha256"] == task.raw_receipt_sha256
            recreated = client.put(plan_path, params=restarted_scope, headers=headers, json={
                "plan": start_plan, "expected_revision": None, "syslog_revision": revision,
            })
            assert recreated.status_code == 200 and recreated.json()["revision"] == stopped["revision"], recreated.text
            assert recreated.json()["management"]["plan_generation"] == "2"
            assert recreated.json()["management"]["state"] == "READY"
            assert client.request("DELETE", plan_path, params=restarted_scope, headers=headers, json=delete).status_code == 409
            current = client.post(plan_path + "/resume", params=restarted_scope, headers=headers,
                                  json=expectation(recreated.json()) | {"syslog_revision": revision})
            assert current.status_code == 202 and current.json()["management"]["state"] == "ACTIVE", current.text
            assert restarted.read_resident_plan_intent().plan_generation == 2
            return
        if initial_activation == "explicit-stop":
            assert status.json()["owners"]["syslog"]["state"] == "NOT_STARTED"
            assert restarted.read_resident_plan_intent() is None
            assert synthetic_syslog_task_rows(leaf) == original_tasks
            assert_synthetic_syslog_raw_hashes(leaf, tuple(messages), expected_runs=1)
            return
        if initial_activation.startswith("missing-"):
            assert status.json()["cycle"]["fault"] == "RESIDENT_ADMISSION_UNCONFIRMED"
            assert status.json()["owners"]["syslog"]["state"] == "NOT_STARTED"
            after = restarted.read_resident_plan_intent()
            assert (after.action, after.record_sha256) == (prior.action, prior.record_sha256)
            duplicate = client.post(base + "unattended/start", params=restarted_scope, headers=headers,
                                    json=start_plan | {"syslog_revision": revision})
            assert duplicate.status_code == 409, duplicate.text
            assert synthetic_syslog_task_rows(leaf) == original_tasks
            assert_synthetic_syslog_raw_hashes(leaf, tuple(messages), expected_runs=len(messages))
            return
        assert status.json()["owners"]["syslog"]["state"] == "RUNNING", status.text
        assert status.json()["cycle"]["state"] == "IDLE", status.text
        current_run = status.json()["ground_syslog_run"]
        assert current_run["state"] == "STOP_AVAILABLE"
        assert current_run["run_id"] != prior_run["run_id"]
        active = restarted.read_resident_plan_intent()
        assert active.action == "ACTIVE" and active.launch_id == restarted.launch_id
        active_plan = client.get(plan_path, params=restarted_scope, headers=headers)
        assert active_plan.status_code == 200 and active_plan.json()["management"]["state"] == "ACTIVE"
        save_during_active_syslog = client.put(plan_path, params=restarted_scope, headers=headers, json={
            "plan": start_plan, "expected_revision": active_plan.json()["revision"],
            "syslog_revision": revision,
        })
        assert save_during_active_syslog.status_code == 409, save_during_active_syslog.text
        if initial_activation.startswith("archived"):
            assert active.sequence == prior.sequence + 2
            for task_id, locator in original_tasks:
                task, raw_bytes = syslog_runtime_history.read_enrolled_syslog_task_raw(restarted, task_id)
                assert (task.outcome, task.raw_locator) == ("OBSERVED", locator)
                assert raw_bytes == (leaf / "raw" / locator).read_bytes()
        assert active.syslog_revision == revision and active.plan["period_seconds"] is None
        messages.append(b"<34>Dec 22 12:00:02 host syslog-after-resident-restart")
        receive_syslog(client, restarted_scope, messages[-1])
        stop_endpoint = base + "unattended/stop"
        stop_scope = restarted_scope
        if exact_stop:
            stop_endpoint = base + f"unattended/syslog-runs/{current_run['run_id']}/stop"
            stop_scope = restarted_scope | {"session_id": str(current_run["session_id"])}
            wrong_stop = client.post(stop_endpoint, params=stop_scope | {"session_id": str(prior_run["session_id"])}, headers=headers)
            assert wrong_stop.status_code == 403, wrong_stop.text
            assert client.post(base + "syslog/stop", params=restarted_scope, headers=headers).status_code == 409
            assert client.post(base + "unattended/cycle/stop", params=restarted_scope, headers=headers, json={"generation": 1}).status_code == 409
            assert restarted.read_resident_plan_intent() == active
        with monkeypatch.context() as delayed:
            delayed.setattr(ProductRuntimeSyslog, "stop", lambda self: False)
            pending = client.post(stop_endpoint, params=stop_scope, headers=headers)
            assert pending.status_code == 202, pending.text
            pending_intent = restarted.read_resident_plan_intent()
            assert pending_intent.action == "STOP_REQUESTED" and pending_intent.plan == active.plan
            assert not pending.json().get("archive_confirmed")
        _wait(lambda: client.post(stop_endpoint, params=stop_scope, headers=headers).status_code == 200)
        stopped = client.get(base + "unattended/status", params=restarted_scope, headers=headers).json()
        assert stopped["state"] == ("OPEN" if exact_stop else "DRAINED")
        assert stopped["ground_syslog_run"] == current_run | {"state": "ARCHIVED"}
        assert restarted.read_resident_plan_intent() is None
        assert restarted.collector_guard_drained

    revoked = runtime.ProductRuntimeAdmission(owned._selection, owned.static_receipt, "c" * 32)
    with open_product(revoked) as app, TestClient(app) as client:
        status = client.get(base + "unattended/status", params=scope | {"launch_id": revoked.launch_id}, headers=headers).json()
        assert status["owners"]["syslog"]["state"] == "NOT_STARTED" and "ground_syslog_run" not in status

    assert len(list(control.glob("syslog-runtime-*-closed.proof"))) == len(messages)
    assert_synthetic_syslog_raw_hashes(leaf, tuple(messages), expected_runs=len(messages))


def test_product_syslog_releases_writer_and_guard_after_partial_thread_start(monkeypatch, tmp_path, enrolled):
    from threading import Thread

    owned, leaf, _, pin, protected = runtime_site_fixture(monkeypatch, tmp_path, enrolled, writable_receipt=True)
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "desktop")
    for module in (raw, history, segment):
        monkeypatch.setattr(module, "pin_persistent_windows_root", pin)
    for module in (raw, evidence):
        monkeypatch.setattr(module, "_write_marker_handle", lambda path, data: path.write_bytes(data))
    monkeypatch.setattr(evidence, "_protected_profile", protected)
    monkeypatch.setattr(segment, "_publish_approved_empty_pair", lambda *a, **kw:
        pair._publish_approved_empty_pair(*a, **kw, write_and_flush=lambda path, data: path.write_bytes(data)))

    original_start = Thread.start
    udp_workers = []

    def fail_tcp_worker(worker):
        if worker.name == "ground-integer-syslog-tcp":
            assert len(udp_workers) == 1 and udp_workers[0].is_alive()
            raise RuntimeError("can't start new thread")
        original_start(worker)
        if worker.name == "ground-integer-syslog-udp":
            udp_workers.append(worker)

    token = "a" * 32
    headers = {"x-netconsole-session": token}
    scope = {"site_id": str(owned.enrollment.site_id), "launch_id": owned.launch_id}
    url = "/api/v2/integer/syslog"
    parent = leaf / "raw" / "syslog"
    port = _port()
    with catalog.open_v2_persistent_catalog(
        owned.enrollment, session_token=token, launch_id=owned.launch_id,
        runtime_admission=owned, live_static_enrollment=owned.live_static_enrollment,
    ) as app, TestClient(app) as client:
        assert client.post("/api/v2/integer/runtime/local-source", params=scope, headers=headers,
                           json={"device_id": "11", "address_id": "22"}).status_code == 200
        revision = client.get(url + "/config", params=scope, headers=headers).json()["saved_listener"]["revision"]
        config = SyslogListenerConfig("127.0.0.1", port, True, True)
        saved = client.put(url + "/config", params=scope, headers=headers,
                           json={**config.as_settings(), "expected_revision": revision})
        assert saved.status_code == 200, saved.text
        with monkeypatch.context() as failure:
            failure.setattr(Thread, "start", fail_tcp_worker)
            failed = client.post(url + "/reopen", params=scope, headers=headers)
        assert failed.status_code == 503, failed.text
        assert len(udp_workers) == 1 and not udp_workers[0].is_alive()
        assert owned.collector_guard_drained
        first, = parent.glob("run-*")
        assert not (first / "run.closed").exists()

        restarted = client.post(url + "/reopen", params=scope, headers=headers)
        assert restarted.status_code == 200, restarted.text
        assert restarted.json()["tcp_address"] == restarted.json()["udp_address"] == {"host": "127.0.0.1", "port": port}
        second, = set(parent.glob("run-*")) - {first}
        stopped = client.post(url + "/stop", params=scope, headers=headers)
        assert stopped.status_code == 200, stopped.text
        assert (second / "run.closed").is_file() and not (first / "run.closed").exists()
        assert owned.collector_guard_drained


def test_runtime_syslog_readback_rechecks_current_receipt_before_closed_rows():
    calls = []

    class Runtime:
        def _check_receipt(self):
            calls.append("receipt")
            raise PermissionError("catalog receipt changed")

    owner = SimpleNamespace(readback=lambda: [{"message": "stale"}])
    product = ProductRuntimeSyslog.__new__(ProductRuntimeSyslog)
    product._runtime = Runtime()
    product._owner = owner

    with pytest.raises(PermissionError, match="catalog receipt changed"):
        product.readback()
    assert calls == ["receipt"]


def test_runtime_syslog_collection_tasks_rechecks_current_receipt_before_task_summary():
    calls = []

    class Runtime:
        def _check_receipt(self):
            calls.append("receipt")
            raise PermissionError("catalog receipt changed")

    owner = SimpleNamespace(collection_tasks=lambda: [{"task_id": "stale"}])
    product = ProductRuntimeSyslog.__new__(ProductRuntimeSyslog)
    product._runtime = Runtime()
    product._owner = owner

    with pytest.raises(PermissionError, match="catalog receipt changed"):
        product.collection_tasks()
    assert calls == ["receipt"]


def test_vehicle_ap_continuation_bounds_non_ap_syslog_scan(monkeypatch):
    from netconsole.backend import v2_cross_source_vehicle_quality as composite

    reads = []

    def ordinary_syslog_page(*args, limit, **kwargs):
        reads.append(limit)
        return [None] * limit, [], (1, 1, 1, sum(reads))

    monkeypatch.setattr(composite, "_MAX_EVENTS_PER_SOURCE", 3)
    monkeypatch.setattr(composite, "_read_syslog_vehicle_page", ordinary_syslog_page)
    with pytest.raises(ValueError, match="continuation exceeds bounded server read"):
        composite._syslog_events_page(None, None, None, assignment={}, start_ns=0, before_ns=10,
                                      source="AC_FIT_AP", source_cursor=None, limit=2)
    assert reads == [2, 1]


def _assert_cross_source_syslog_window(client, headers, export_scope, run_ids, originals, previous, current):
    from contextlib import closing
    from io import BytesIO
    import json

    from openpyxl import load_workbook

    scope = {key: export_scope[key] for key in ("site_id", "requested_launch_id")}
    window = {"received_from": export_scope["from_at"], "received_before": export_scope["before_at"]}
    path = "/api/v2/integer/vehicle-quality/cross-source"
    exports = "/api/v2/integer/vehicle-quality/exports"
    previous_vehicle, assignment, start, cutover = previous
    replay = {}
    for run, (vehicle, assignment_id), expected_ap_count in zip(run_ids, (previous[:2], current), (2, 1), strict=True):
        selected = {"vehicle_id": str(vehicle), "assignment_id": str(assignment_id)}
        result = client.get(path, params=scope | selected | window, headers=headers)
        assert result.status_code == 200, result.text
        report = result.json()
        assert report["source_status"]["MR"] == {"state": "AVAILABLE", "count": 0}
        assert report["source_status"]["MESH"] == {"state": "AVAILABLE", "count": 0}
        assert report["stats"]["SYSLOG"]["count"] == 2
        assert report["stats"]["AC_FIT_AP"]["count"] == expected_ap_count
        assert {event["raw_reference"]["run_id"] for event in report["events"]} == {str(run)}
        replay[run] = report["events"]
        page_scope = scope | selected | window | {"limit": 1}
        cursor = None
        paged = []
        for _ in report["events"]:
            request = page_scope if cursor is None else page_scope | {"after": cursor, "include_stats": False}
            result = client.get(path, params=request, headers=headers)
            assert result.status_code == 200, result.text
            page = result.json()
            assert page["stats_complete"] is (cursor is None)
            assert len(page["events"]) == 1
            paged.extend(page["events"])
            cursor = page["next_cursor"]
            if cursor is None:
                break
        assert cursor is None
        assert paged == report["events"]
    indexed = {(str(row["session_id"]), str(row["raw_stream_id"]), str(row["sequence"])): row for row in originals}
    for events in replay.values():
        for event in events:
            if event["source"] == "AC_FIT_AP":
                ref = event["raw_reference"]
                original = indexed[(ref["collection_id"], ref["raw_stream_id"], ref["sequence"])]
                assert ref["raw_sha256"] == original["raw_sha256"]
                assert ref["receipt_sha256"] == original["segment_receipt_sha256"] != ref["raw_sha256"]
                assert ref["source_id"] == str(original["source_id"]) and ref["generation_id"] == str(original["generation_id"])
    request = window | {
        "vehicle_id": str(previous_vehicle), "assignment_id": str(assignment), "device_id": "11", "address_id": "22",
        "role": "BACKUP", "effective_from": start, "effective_until": cutover,
        "kind": "CROSS_SOURCE", "request_key": "e" * 32,
    }
    admitted = client.post(exports, params=scope, headers=headers, json=request)
    assert admitted.status_code == 202, admitted.text
    task_path = f"{exports}/{admitted.json()['task_id']}"

    deadline = time.monotonic() + 25
    while True:
        result = client.get(task_path, params=scope, headers=headers)
        assert result.status_code == 200, result.text
        task = result.json()
        if task["status"] not in {"ADMITTED", "RUNNING"} or time.monotonic() >= deadline:
            break
        time.sleep(0.05)
    assert task["status"] == "COMPLETED", task
    artifact = task["artifact_download"]
    output = client.get(artifact["api_path"], params=artifact["query"], headers=headers)
    assert output.status_code == 200, output.text
    with closing(load_workbook(BytesIO(output.content), read_only=True)) as workbook:
        report = workbook["跨来源时间轴"].values
        columns = next(report)
        rows = list(report)
    expected = replay[run_ids[0]]
    assert [json.loads(row[columns.index("任务/Raw 证据")]) for row in rows] == [event["raw_reference"] for event in expected]
    assert [row[columns.index("实际位置状态")] for row in rows] == [event["details"]["position_evidence"]["status"] for event in expected]
    switches = [event["details"]["position_evidence"] for event in expected if event["event_type"] == "mesh_activelink_switch"]
    assert len(switches) == 2 and switches[0] == switches[1]
    return switches[0]


def _seed_wmesh_position(writer, monkeypatch, reported_at, position_case):
    from contextlib import closing
    from datetime import timedelta

    from netconsole.core.v2_history_index_scope import history_epoch_nanos, history_utc_millis
    from netconsole.repositories import v2_persistent_fit_ap_controller_history as controller_history
    from netconsole.repositories import v2_persistent_rail_placement as placement
    from netconsole.repositories.v2_persistent_fit_ap_assignment import register_fit_ap_controller

    event_ns = history_epoch_nanos(reported_at.isoformat(timespec="milliseconds"))
    opened_ns = history_epoch_nanos((reported_at - timedelta(seconds=1)).isoformat(timespec="milliseconds"))
    opened_utc = history_utc_millis((reported_at - timedelta(seconds=1)).isoformat(timespec="milliseconds"))

    def create_catalog(site):
        with closing(site._open("static")) as db:
            line_id, = db.execute("SELECT line_org_id FROM site_profile WHERE site_id=?", (site.site_id,)).fetchone()
        ac_id = site.register_device("WMESH-Test-AC", kind="ac")
        ap_id = site.register_device("WMESH-Test-AP", kind="fit_ap")
        peer_id = site.register_device("WMESH-Test-AP-2", kind="fit_ap") if position_case == "identity_overlap" else None
        left = site.register_organization("WMESH Segment A", "station", line_id)
        right = site.register_organization("WMESH Segment B", "station", line_id)
        segment_id = site.register_rail_segment(left, right, "UP")
        return ac_id, ap_id, peer_id, left, right, segment_id

    ac_id, ap_id, peer_id, left, right, segment_id = writer.mutate(create_catalog)
    devices = [(ap_id, "WMESH-Test-AP", "0200000010a0")]
    if peer_id is not None:
        devices.append((peer_id, "WMESH-Test-AP-2", "020000001090"))
    with monkeypatch.context() as clock:
        clock.setattr(controller_history, "time_ns", lambda: opened_ns)
        clock.setattr(placement, "_assignment_timestamp", lambda: opened_utc)
        for device_id, name, _ in devices:
            writer.mutate(lambda site, **options: register_fit_ap_controller(site, device_id, name, None, ac_id,
                          "WMESH-Test-AC", None, None, None, **options), fit_ap_controller_history=True)
        writer.mutate(lambda site, **options: placement.add_rail_placement(site, ap_id, segment_id, **options),
                      fit_ap_segment_periods=True)
        if position_case == "placement_overlap":
            other = writer.mutate(lambda site: site.register_rail_segment(right, left, "DOWN"))
            writer.mutate(lambda site: placement.add_rail_placement(site, ap_id, other))

    return ({"ap_device_id": ap_id, "segment_id": segment_id, "event_time_ns": str(event_ns),
             "from_station_id": left, "to_station_id": right}, ac_id, devices, opened_ns, event_ns)


def _use_synthetic_static_publication_files(monkeypatch):
    from contextlib import ExitStack, contextmanager
    from pathlib import Path

    from netconsole.backend import v2_product_primary_anchor as primary_anchor
    from netconsole.backend import v2_product_static_publication as publication

    # The isolated Catalog driver uses Path objects and assigns IDs by path.
    # A proof must retain its original ID when its staged name is published.
    identities = {}
    create_file = publication._create_file
    pin_file = publication._pin_raw_object

    def create_proof(profile, path, held, forbidden):
        handle, file_id = create_file(profile, path, held, forbidden)
        identities[path] = file_id
        return handle, file_id

    def pin_proof(profile, path, held, **options):
        handle, file_id = pin_file(profile, path, held, **options)
        return handle, identities.get(path, file_id)

    def move_proof(source, target):
        if target.exists():
            raise FileExistsError(target)
        source.rename(target)
        identities[target] = identities.pop(source)

    @contextmanager
    def rename_proof(profile, path):
        with ExitStack() as held:
            yield pin_proof(profile, path, held, write=True)

    monkeypatch.setattr(publication, "_create_file", create_proof)
    monkeypatch.setattr(publication, "_pin_raw_object", pin_proof)
    monkeypatch.setattr(primary_anchor, "_pin_raw_object", pin_proof)
    monkeypatch.setattr(publication, "_write_marker_handle", Path.write_bytes)
    monkeypatch.setattr(publication, "_rename_no_replace", move_proof)
    monkeypatch.setattr(publication, "_move_ticket", move_proof)
    monkeypatch.setattr(publication, "_rename_ticket", rename_proof)


def _register_wmesh_mac_through_catalog(client, headers, scope, monkeypatch, position_case, seed):
    from netconsole.repositories import v2_persistent_fit_ap_mac_periods as mac_periods

    _use_synthetic_static_publication_files(monkeypatch)
    expected_position, ac_id, devices, opened_ns, event_ns = seed
    query = {"site_id": scope["site_id"], "requested_launch_id": scope["launch_id"],
             "ac_id": str(ac_id), "assignment_period": "0"}
    evidence_reference = "Isolated WMESH field record"
    with monkeypatch.context() as clock:
        clock.setattr(mac_periods, "time_ns", lambda: opened_ns)
        for device_id, _, mac in devices:
            path = f"/api/v2/integer/catalog/devices/{device_id}/fit-ap-mac-period"
            evidence = {"vendor": "H3C", "mac": mac, "evidence_reference": evidence_reference}
            assert client.post(path, params=query, json=evidence).status_code == 401
            response = client.post(path, params=query, headers=headers, json=evidence)
            assert response.status_code == 200, response.text
            period = response.json()["period"]
            assert (period["mac"], period["effective_from_ns"], period["evidence_reference"]) == (
                mac, str(opened_ns), evidence_reference,
            )
            assert client.get(path, params=query, headers=headers).json()["period"] == period
        if position_case == "expired_mac":
            clock.setattr(mac_periods, "time_ns", lambda: event_ns)
            response = client.put(path, params=query, headers=headers, json={
                "period_id": str(period["period_id"]), "evidence_reference": "Fixture field retirement at event",
            })
            assert response.status_code == 200, response.text
            assert response.json()["period"]["effective_until_ns"] == str(event_ns)
            assert client.get(path, params=query, headers=headers).json()["period"] is None
            response = client.post(path, params=query, headers=headers, json=evidence | {"mac": "0200000055a0"})
            assert response.status_code == 200, response.text
            assert response.json()["period"]["effective_from_ns"] == str(event_ns)
    return expected_position


@pytest.mark.parametrize(("additive", "clock_case", "position_case"), [
    (False, "missing", None), (True, "missing", None), (False, "covered", None), (False, "before_assignment", None),
    (False, "covered", "single"), (False, "covered", "double"), (False, "covered", "identity_overlap"),
    (False, "covered", "placement_overlap"), (False, "covered", "expired_mac"),
])
def test_runtime_syslog_two_real_dual_protocol_runs_and_saved_config(
    monkeypatch, tmp_path, enrolled, additive, clock_case, position_case,
):
    import sqlite3
    from contextlib import closing
    from datetime import UTC, datetime, timedelta
    from functools import partial
    from pathlib import Path
    import test_v2_product_runtime_heartbeat as heartbeat_fixture
    from netconsole.services.ground_unattended import integer_syslog_ingress
    monkeypatch.setattr(integer_syslog_ingress, "_GROUP_WAIT_SECONDS", 0.075)
    if additive:
        # The receive-clock tie is deliberate: the exact compound cursor
        # must retain every message, including across different runs.
        from time import time_ns
        tied_ns=time_ns()
        monkeypatch.setattr(integer_syslog_ingress,"time_ns",lambda:tied_ns)
        from netconsole.services.local_network_services import syslog_tcp_transport
        monkeypatch.setattr(syslog_tcp_transport,"time_ns",lambda:tied_ns)
    from netconsole.services.local_network_services.syslog_facts_parser import _payload_fields
    reported_clock = clock_case != "missing"
    fixtures=(Path(__file__).parent/"fixtures"/"ground_unattended"/"h3c_mr_syslog_3cd.txt").read_bytes().splitlines()
    datagrams=(fixtures[1],fixtures[3])
    reported_at = datetime.now(UTC) - timedelta(seconds=3)
    switch_raw = fixtures[2]
    if reported_clock:
        device_time = reported_at.isoformat(timespec="milliseconds").encode("ascii")
        message = switch_raw.split(b"%%10", 1)[1]
        if position_case is not None:
            destination = b"0200-0000-10af" if position_case == "single" else b"0200-0000-10af_0200-0000-0001"
            message = message.replace(b"0200-0000-00a1_0200-0000-0001", destination)
        switch_raw = b"<189>1 " + device_time + b" TEST-MR-CT - - - - %%10" + message
    streams=(switch_raw,b"<34>Dec 22 12:00:00 host TCP-1")
    expected_messages={_payload_fields(payload)["message"] for payload in (*datagrams,*streams)}
    first = SyslogListenerConfig("127.0.0.1", _port(), True, True)
    monkeypatch.setattr(heartbeat_fixture, "seed_runtime_heartbeat_catalog",
                        partial(heartbeat_fixture.seed_runtime_heartbeat_catalog, first_kind="mr"))
    owned, leaf, control, pin, protected = runtime_site_fixture(
        monkeypatch, tmp_path, enrolled, additive=additive, writable_receipt=not additive,
        initial_syslog_config=first if additive else None,
    )
    primary = owned.enrollment.root / "8"
    primary_before = {path.name:path.read_bytes() for path in primary.glob("*.sqlite3")} if additive else {}
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "desktop")
    for module in (raw, history, segment):
        monkeypatch.setattr(module, "pin_persistent_windows_root", pin)
    for module in (raw, evidence):
        monkeypatch.setattr(module, "_write_marker_handle", lambda path, data: path.write_bytes(data))
    monkeypatch.setattr(segment, "_publish_approved_empty_pair", lambda *a, **kw: pair._publish_approved_empty_pair(*a, **kw, write_and_flush=lambda path,data:path.write_bytes(data)))
    monkeypatch.setattr(evidence, "_protected_profile", protected)
    from netconsole.application.rail_transit import (
        v2_integer_persistent_collector_lease as collector,
        v2_integer_syslog_desktop as desktop,
    )
    project = desktop.publish_closed_syslog_history
    def project_under_guard(approval):
        # The rolling Raw writer has released its own lease by this point.
        # The ordinary Syslog owner must still bar unrelated site copies
        # until all already-received records have committed their Facts.
        with pytest.raises((PermissionError,OSError)):
            with collector._reserve_persistent_v2_collector(physical_only):
                pytest.fail("physical guard released before Syslog Facts promotion")
        return project(approval)
    monkeypatch.setattr(desktop, "publish_closed_syslog_history", project_under_guard)
    token = "a"*32
    headers = {"x-netconsole-session": token}
    scope = {"site_id": str(owned.enrollment.site_id), "launch_id": owned.launch_id}
    url = "/api/v2/integer/syslog"
    run_ids = []
    with catalog.open_v2_persistent_catalog(owned.enrollment, session_token=token, launch_id=owned.launch_id,
            runtime_admission=owned, live_static_enrollment=owned.live_static_enrollment) as app, TestClient(app) as client:
        assert client.get(url+"/status",params=scope).status_code == 401
        initial = client.get(url+"/status",params=scope,headers=headers).json()
        assert initial["runtime_owner"] and not initial["runtime_admission"] and initial["state"]=="READY"
        assert initial["storage"] == {}
        assert not list(control.glob("syslog-runtime*"))
        registration = client.post("/api/v2/integer/runtime/local-source", params=scope, headers=headers,
                                   json={"device_id": "11", "address_id": "22"})
        assert registration.status_code == 200, registration.text
        if position_case is not None:
            with owned.metadata_writer().open(runtime=owned) as writer:
                seed = _seed_wmesh_position(writer, monkeypatch, reported_at, position_case)
            expected_position = _register_wmesh_mac_through_catalog(
                client, headers, scope, monkeypatch, position_case, seed,
            )
        assert client.get(url+"/status",params=scope,headers=headers).json()["runtime_admission"] is True
        original = client.get(url+"/config",params=scope,headers=headers).json()["saved_listener"]
        payload = {**first.as_settings(),"expected_revision":original["revision"]}
        assert client.put(url+"/config",params=scope,json=payload).status_code == 401
        assert client.put(url+"/config",params={**scope,"site_id":"10"},headers=headers,json=payload).status_code == 409
        if additive:
            assert original["port"] == first.port
        else:
            saved = client.put(url+"/config",params=scope,headers=headers,json=payload)
            assert saved.status_code==200, saved.text
            assert saved.json()["saved_listener"]["port"]==first.port
            assert client.put(url+"/config",params=scope,headers=headers,json=payload).status_code==409
        for idx in range(2):
            config = first if additive else SyslogListenerConfig("127.0.0.1", _port(), True, True)
            status=client.get(url+"/status",params=scope,headers=headers).json()
            revision = status["saved_listener"]["revision"]
            if not additive:
                saved=client.put(url+"/config",params=scope,headers=headers,json={**config.as_settings(),"expected_revision":revision})
                assert saved.status_code==200,saved.text
                revision = saved.json()["saved_listener"]["revision"]
            physical_only = collector.ApprovedV2CollectorReservation(owned.enrollment, owned.pins.reservation.guard_file_id)
            assert client.post(url+"/reopen",params=scope,headers=headers,json={"port":514}).status_code==400
            assert client.post(url+"/reopen",params={**scope,"port":"514"},headers=headers).status_code==400
            previous_runs = set((leaf / "raw" / "syslog").glob("run-*"))
            started=client.post(url+"/reopen",params=scope,headers=headers)
            assert started.status_code==200,started.text
            state=started.json()
            address=("127.0.0.1",config.port)
            assert state["tcp_address"]==state["udp_address"]=={"host":"127.0.0.1","port":config.port}
            assert not state["runtime_admission"]
            assert state["storage"] == {"sealed_segments": 0, "sealed_records": 0,
                "message_payload_bytes": 0, "raw_file_bytes": 0, "receipt_file_bytes": 0,
                "close_marker_bytes": 0, "closed": False}
            assert client.put(url+"/config",params=scope,headers=headers,json={**config.as_settings(),"expected_revision":revision}).status_code==409
            with socket.create_connection(address,timeout=2) as tcp, socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as udp:
                udp.sendto(datagrams[idx],address)
                data=streams[idx]
                tcp.sendall(str(len(data)).encode()+b" "+data)
            def task_run():
                rows=client.get("/api/v2/integer/unattended/tasks",params=scope,headers=headers).json()["other_runs"]
                return next(row for row in rows if row["owner"]=="syslog")
            def storage_now():
                return client.get(url+"/status",params=scope,headers=headers).json()["storage"]
            _wait(lambda: storage_now()["sealed_records"] == 2)
            active_storage = storage_now()
            (run_directory,) = set((leaf / "raw" / "syslog").glob("run-*")) - previous_runs
            assert active_storage == {"sealed_segments": 1, "sealed_records": 2,
                "message_payload_bytes": len(datagrams[idx]) + len(streams[idx]),
                "raw_file_bytes": sum(p.stat().st_size for p in run_directory.glob("*.raw")),
                "receipt_file_bytes": sum(p.stat().st_size for p in run_directory.glob("*.receipt")),
                "close_marker_bytes": 0, "closed": False}
            current=task_run()
            assert current["individual_stop_available"] is True
            stop_path=f"/api/v2/integer/unattended/syslog-runs/{current['run_id']}/stop"
            stop_scope={**scope,"session_id":str(current["session_id"])}
            assert client.post(stop_path,params={**stop_scope,"session_id":"99999"},headers=headers).status_code==403
            if run_ids:
                assert client.post(f"/api/v2/integer/unattended/syslog-runs/{run_ids[0]}/stop",params=stop_scope,headers=headers).status_code==403
            # Inject one unconfirmed ingress drain without closing the real
            # dual sockets. The next invocation performs the actual stop.
            if idx==0:
                with monkeypatch.context() as delayed:
                    delayed.setattr(desktop.IntegerSyslogIngress,"stop",lambda *a,**kw:False)
                    pending=client.post(stop_path,params=stop_scope,headers=headers)
                    assert pending.status_code==202 and pending.json()["archive_confirmed"] is False
                    assert not owned.collector_guard_drained
                    with pytest.raises((PermissionError,OSError)):
                        with collector._reserve_persistent_v2_collector(physical_only):pass
            stopped=client.post(stop_path,params=stop_scope,headers=headers)
            assert stopped.status_code==200,stopped.text
            assert stopped.json()["drain"]=="DRAINED" and stopped.json()["archive_confirmed"] is True
            status=client.get(url+"/status",params=scope,headers=headers).json()
            assert status["runtime_admission"] and status["state"]=="STOPPED"
            assert status["storage"] == {**active_storage, "closed": True,
                "close_marker_bytes": (run_directory / "run.closed").stat().st_size}
            assert status["loss"] == {"capacity_rejections": 0, "rejected_before_admission": 0, "tcp_connections_rejected_at_capacity": 0,
                "tcp_framing_rejections": 0, "tcp_truncated_octet_frames": 0, "tcp_receive_errors": 0,"tcp_listener_errors":0,
                "udp_truncated_datagrams":0,"udp_invalid_source_datagrams":0,"udp_receive_errors":0}
            assert client.get("/api/v2/integer/unattended/status",params=scope,headers=headers).json()["state"]=="OPEN"
            preview = client.get(url+"/readback",params=scope,headers=headers)
            assert preview.status_code == 200, preview.text
            assert preview.headers["cache-control"] == "no-store"
            rows = preview.json()["readback"]
            assert {row["transport"] for row in rows}=={"UDP","TCP"}
            assert all(row["device_id"]==11 for row in rows)
            if idx == 0:
                changed_receipt = replace(owned._receipt, ready_marker_sha256="f" * 64)
                with monkeypatch.context() as drift:
                    drift.setattr(runtime, "read_approved_catalog_receipt", lambda *_a, **_k: changed_receipt)
                    for alias in ("readback", "facts"):
                        endpoint = f"{url}/{alias}"
                        assert client.get(endpoint, params=scope).status_code == 401
                        wrong_launch = {**scope, "launch_id": "b" * 32}
                        assert client.get(endpoint, params=wrong_launch, headers=headers).status_code == 409
                        denied = client.get(endpoint, params=scope, headers=headers)
                        assert denied.status_code == 503
                        assert denied.headers["cache-control"] == "no-store"
                        assert set(denied.json()) == {"detail"}
                for alias in ("readback", "facts"):
                    restored = client.get(f"{url}/{alias}", params=scope, headers=headers)
                    assert restored.status_code == 200, restored.text
                    assert restored.json()[alias] == rows
            current=task_run()
            run_ids.append(current["run_id"])
            assert current["tasks_binding"]=="READ"
            assert len(current["tasks"]) == 1
            assert all(task["outcome"]=="OBSERVED" and task["fact_count"]==2 for task in current["tasks"])
        assert run_ids[1]>run_ids[0]
        assert client.post("/api/v2/integer/unattended/stop",params=scope,headers=headers).status_code==200
    if not additive:
        from netconsole.repositories.v2_integer_foundation import _create_vehicle_assignment_schema
        from netconsole.repositories.v2_persistent_rail_base_data import (
            add_vehicle_device_address_assignment, close_vehicle_device_address_assignment,
        )
        with closing(sqlite3.connect(leaf / "history.sqlite3")) as db:
            cutover_ns, = db.execute("SELECT MIN(received_ns) FROM syslog_facts WHERE run_id=?", (run_ids[1],)).fetchone()
        cutover_ns -= cutover_ns % 1_000_000
        cutover = (datetime(1970, 1, 1, tzinfo=UTC) + timedelta(milliseconds=cutover_ns // 1_000_000))
        cutover = cutover.isoformat(timespec="milliseconds").replace("+00:00", "Z")

        previous_start = "1970-01-01T00:00:00.000Z"
        if reported_clock:
            shift = 1 if clock_case == "before_assignment" else -1
            previous_start = (reported_at + timedelta(seconds=shift)).isoformat(timespec="milliseconds").replace("+00:00", "Z")

        def record_assignments(site, *, allow_period_schema=False):
            with closing(site._open("static", writable=True)) as db, db:
                if reported_clock:
                    from netconsole.core.v2_history_index_scope import history_epoch_nanos
                    from netconsole.repositories.v2_persistent_management_address import (
                        MANAGEMENT_ADDRESS_PERIODS_DDL, ManagementAddressPeriodSchemaRequired,
                        management_address_period_schema_present,
                    )
                    if not management_address_period_schema_present(db):
                        if not allow_period_schema:
                            raise ManagementAddressPeriodSchemaRequired()
                        db.execute(MANAGEMENT_ADDRESS_PERIODS_DDL)
                    db.execute("INSERT INTO management_address_periods(address_id,opened_at_ns) VALUES (?,?)",
                               (22, history_epoch_nanos(previous_start)))
                _create_vehicle_assignment_schema(db)
                line_id, = db.execute("SELECT line_org_id FROM site_profile WHERE site_id=?", (site.site_id,)).fetchone()
            start = site.register_organization("Operating station A", "station", line_id)
            end = site.register_organization("Operating station B", "station", line_id)
            segment = site.register_rail_segment(start, end, "UP")
            previous = site.register_vehicle("WMESH-Previous")
            current = site.register_vehicle("WMESH-Current")
            target = dict(device_id=11, address_id=22, role="BACKUP", expected_address="127.0.0.1")
            interval = add_vehicle_device_address_assignment(
                site, vehicle_id=previous, **target, effective_from=previous_start,
            )
            close_vehicle_device_address_assignment(site, assignment_id=interval, expected_effective_until=None,
                                                     effective_until=cutover)
            current_interval = add_vehicle_device_address_assignment(site, vehicle_id=current, **target, effective_from=cutover)
            return (previous, interval, current, current_interval,
                    {"station_ids": [str(start), str(end)], "segment_ids": [str(segment)]})

        with owned.metadata_writer().open(runtime=owned) as writer:
            previous_vehicle, previous_assignment, current_vehicle, current_assignment, operating_scope = writer.mutate(
                record_assignments, management_address_periods=reported_clock,
            )
    assert_runtime_syslog_counts(leaf)
    assert len(list(control.glob("syslog-runtime-*-closed.proof"))) == 2
    if additive:
        assert {path.name:path.read_bytes() for path in primary.glob("*.sqlite3")} == primary_before


    # After product owner has drained both runs, open a new native launch.
    # No per-query staged History grant exists; every page is anchored to
    # the original automatic allocation/segment/close proof and terminal Tasks.
    from netconsole.backend import v2_product_runtime_syslog_history as replay
    from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission
    monkeypatch.setattr(replay, "_protected_profile", protected)
    reopened = ProductRuntimeAdmission(owned._selection, owned._receipt, "b"*32)
    low, high = runtime_syslog_test_receive_bounds(leaf)
    if additive: assert low==high==tied_ns
    params = {"site_id":str(reopened.enrollment.site_id),"requested_launch_id":reopened.launch_id,
              "device_id":"11","address_id":"22","received_from_ns":str(low),
              "received_before_ns":str(high+1),"limit":2}
    endpoint = "/api/v2/integer/history-index/syslog-facts"
    with catalog.open_v2_persistent_catalog(reopened.enrollment, session_token=token, launch_id=reopened.launch_id,
            runtime_admission=reopened, live_static_enrollment=reopened.live_static_enrollment) as server, TestClient(server) as client:
        assert client.get(endpoint,params=params).status_code == 401
        assert client.get(endpoint,params=params | {"site_id":"999"},headers=headers).status_code == 409
        assert client.get(endpoint,params=params | {"device_id":"99"},headers=headers).status_code == 403
        response = client.get(endpoint,params=params,headers=headers)
        assert response.status_code == 200, response.text
        first_page = response.json()
        assert first_page["evidence"] == "ENROLLED_TASKS_RAW_FACTS_RECONCILED" and first_page["has_more"]
        cursor = {f"after_{key}":str(value) for key,value in first_page["next_cursor"].items()}
        second = client.get(endpoint,params=params | cursor,headers=headers)
        assert second.status_code == 200, second.text
        items = first_page["items"] + second.json()["items"]
        assert len(items) == 4 and {item["run_id"] for item in items} == set(run_ids) and not second.json()["has_more"]
        assert {item["message"] for item in items} == expected_messages
        assert len({(item["session_id"],item["raw_stream_id"],item["sequence"]) for item in items}) == 4
        selected_run = client.get(endpoint, params=params | {"run_id":str(run_ids[0])}, headers=headers)
        assert selected_run.status_code == 200
        assert selected_run.json()["run_id"] == run_ids[0]
        assert "session_id" not in selected_run.json()
        assert {item["run_id"] for item in selected_run.json()["items"]} == {run_ids[0]}
        selected_session = client.get(endpoint, params=params | {"session_id":str(items[0]["session_id"])}, headers=headers)
        assert selected_session.status_code == 200
        assert selected_session.json()["session_id"] == items[0]["session_id"]
        assert "run_id" not in selected_session.json()
        assert {item["session_id"] for item in selected_session.json()["items"]} == {items[0]["session_id"]}
        assert client.get(endpoint, params=params | {"run_id":"0"}, headers=headers).status_code == 400
        events={item["radio_event"]["event_type"]:item["radio_event"] for item in items}
        assert events["MESH_LINKUP"]["reported_rssi"]==25
        assert events["MESH_LINKDOWN"]["reason_code"]=="WEAK_RSSI_LOCAL"
        expected_radio = {None: "0200-0000-00a1", "single": None}.get(position_case, "0200-0000-10af")
        assert events["MESH_ACTIVELINK_SWITCH"]["peer_radio_mac"] == expected_radio
        assert events[None]["state"]=="UNSUPPORTED"
        assert all(item["origin"]=="NATIVE_CAPTURE" for item in items)
        import base64
        from hashlib import sha256
        export_scope={"site_id":params["site_id"],"requested_launch_id":params["requested_launch_id"],
                      "device_id":"11","address_id":"22","role":"BACKUP",
                      "from_at":datetime.fromtimestamp(low//1_000_000 / 1000,UTC).isoformat(timespec="milliseconds").replace("+00:00","Z"),
                      "before_at":datetime.fromtimestamp((high//1_000_000+1)/1000,UTC).isoformat(timespec="milliseconds").replace("+00:00","Z"),
                      "event_type":"WMESH_ALL","format":"json"}
        path="/api/v2/integer/history-index/wmesh-event-export"
        data=client.get(path,params=export_scope,headers=headers)
        assert data.status_code==200,data.text
        assert int(data.headers["content-length"])==len(data.content)
        doc=data.json()
        assert doc["summary"]=={"scanned_committed_rows":4,"matched_rows":3,"complete_selected_committed_range":True}
        assert {row["radio_event"]["event_type"] for row in doc["items"]}=={"MESH_LINKUP","MESH_LINKDOWN","MESH_ACTIVELINK_SWITCH"}
        assert all("reporter_role_evidence" not in row for row in doc["items"])
        assert {base64.b64decode(row["original_payload_base64"]) for row in doc["items"]}=={datagrams[0],datagrams[1],streams[0]}
        assert all(sha256(base64.b64decode(row["original_payload_base64"])).hexdigest()==row["raw_sha256"] for row in doc["items"])
        if clock_case == "covered":
            composite_position = _assert_cross_source_syslog_window(
                client, headers, export_scope, run_ids, doc["items"],
                (previous_vehicle, previous_assignment, previous_start, cutover), (current_vehicle, current_assignment),
            )
        filtered=client.get(path,params=export_scope|{"event_type":"MESH_LINKUP","mac":"0200-0000-0001","mac_field":"PEER"},headers=headers)
        assert filtered.status_code==200 and filtered.json()["summary"]["matched_rows"]==1
        assert client.get(path,params=export_scope|{"role":"PRIMARY"},headers=headers).status_code==403
        assert client.get(path,params=export_scope|{"device_id":"99"},headers=headers).status_code==403
        # Ordinary AP connection History reads the same cold Raw/Tasks/Facts
        # evidence. The scan advances on the committed raw cursor even when
        # a page contains only an unrelated message.
        ap_endpoint="/api/v2/integer/history-index/ap-connection-events"
        ap_query={k:v for k,v in params.items() if k!="limit"}|{"role":"BACKUP","scan_limit":1}
        assert client.get(ap_endpoint,params=ap_query).status_code==401
        assert client.get(ap_endpoint,params=ap_query|{"site_id":"999"},headers=headers).status_code==409
        assert client.get(ap_endpoint,params=ap_query|{"role":"PRIMARY"},headers=headers).status_code==403
        assert client.get(ap_endpoint,params=ap_query|{"source_id":"1"},headers=headers).status_code==400
        assert client.get(ap_endpoint,params=ap_query|{"after_session_id":"1"},headers=headers).status_code==400
        assert client.get(ap_endpoint,params=ap_query|{"raw_sequence":"1"},headers=headers).status_code==400
        seen=[];scanned=0;continuation={};empty=0;raw_queries={}
        while True:
            observed=client.get(ap_endpoint,params=ap_query|continuation,headers=headers)
            assert observed.status_code==200,observed.text
            assert observed.headers["cache-control"]=="no-store"
            ap_page=observed.json()
            assert ap_page["time_basis"]=="ORIGINAL_RECEIVED_NS_BEFORE_EXCLUSIVE"
            assert ap_page["projection"]=="REPORTED_WMESH_AND_APMGR_EVENTS_ONLY_NOT_CONNECTION_STATE"
            assert ap_page["cursor_scope"]=="SCANNED_MAPPED_SYSLOG_ROWS_NOT_RETURNED_EVENTS"
            assert ap_page["scanned_count"]==1
            scanned+=ap_page["scanned_count"]
            seen.extend(ap_page["items"])
            for selected in ap_page["items"]:
                original_query=ap_query|continuation|{
                    "source_id":str(selected["source_id"]),"generation_id":str(selected["generation_id"]),
                    "raw_task_id":str(selected["task_id"]),"raw_task_session_id":str(selected["task_session_id"]),
                    "raw_session_id":str(selected["raw_session_id"]),"raw_stream_id":str(selected["raw_stream_id"]),
                    "raw_sequence":str(selected["sequence"]),"raw_sha256":selected["raw_sha256"],
                    "segment_receipt_sha256":selected["segment_receipt_sha256"],
                }
                raw_queries[selected["raw_locator"]]=original_query
                verified=client.get(ap_endpoint,params=original_query,headers=headers)
                assert verified.status_code==200,verified.text
                assert verified.headers["content-type"]=="application/octet-stream"
                assert verified.headers["cache-control"]=="no-store"
                assert verified.headers["x-netconsole-raw-payload-sha256"]==selected["raw_sha256"]
                assert verified.headers["x-netconsole-raw-receipt-sha256"]==selected["segment_receipt_sha256"]
                assert len(verified.content)==selected["raw_bytes"] and sha256(verified.content).hexdigest()==selected["raw_sha256"]
                assert verified.content in {datagrams[0],datagrams[1],streams[0]}
                for wrong in ({"raw_sha256":"f"*64},{"raw_sequence":"999999"},{"raw_task_id":"999999"},
                              {"segment_receipt_sha256":"e"*64},{"generation_id":str(int(selected["generation_id"])+1)}):
                    assert client.get(ap_endpoint,params=original_query|wrong,headers=headers).status_code==403
            empty+=int(not ap_page["items"])
            if not ap_page["has_more"]:
                assert ap_page["next_cursor"] is None
                break
            next_cursor={f"after_{key}":str(value) for key,value in ap_page["next_cursor"].items()}
            assert next_cursor!=continuation and scanned<4
            continuation=next_cursor
        assert scanned==4 and empty==1 and len(seen)==3
        assert {item["event_kind"] for item in seen}=={"LINK_UP","LINK_DOWN","ACTIVE_LINK_SWITCH"}
        if not additive:
            all_events = ap_query | {"scan_limit": 4}
            initial = client.get(ap_endpoint, params=all_events, headers=headers)
            assert initial.status_code == 200, initial.text
            assert initial.json()["items"] == seen
            vehicle_route = f"/api/v2/integer/catalog/rail-base-data/vehicles/{current_vehicle}"
            vehicle_query = {key: params[key] for key in ("site_id", "requested_launch_id")}
            blank_scope = {"station_ids": [], "segment_ids": []}
            vehicle = {"fleet_code": "WMESH-Current", "expected_fleet_code": "WMESH-Current",
                       "home": None, "expected_home_org_id": None}
            for old_scope, new_scope in ((blank_scope, operating_scope), (operating_scope, blank_scope)):
                saved = client.put(vehicle_route, params=vehicle_query, headers=headers, json={
                    **vehicle, "expected_operating_scope": old_scope, "operating_scope": new_scope,
                })
                assert saved.status_code == 200, saved.text
                replayed = client.get(ap_endpoint, params=all_events, headers=headers)
                assert replayed.status_code == 200, replayed.text
                assert replayed.json() == initial.json()
                for raw_query in raw_queries.values():
                    observed = client.get(ap_endpoint, params=raw_query, headers=headers)
                    assert observed.status_code == 200, observed.text
                    assert sha256(observed.content).hexdigest() == raw_query["raw_sha256"]
                    assert observed.headers["x-netconsole-raw-receipt-sha256"] == raw_query["segment_receipt_sha256"]
        expected={(str(row["session_id"]),str(row["raw_stream_id"]),str(row["sequence"])):row for row in doc["items"]}
        for item in seen:
            row=expected[(str(item["raw_session_id"]),str(item["raw_stream_id"]),str(item["sequence"]))]
            assert (item["received_ns"],item["raw_sha256"],item["segment_receipt_sha256"])==(row["received_ns"],row["raw_sha256"],row["segment_receipt_sha256"])
            assert (str(item["source_id"]),str(item["generation_id"]))==(row["source_id"],row["generation_id"])
            assert item["origin"]=="NATIVE_CAPTURE" and item["raw_locator"].startswith("syslog/")
            assert item["source_catalog_name_state"]=="CURRENT_STATIC_REGISTRATION"
            with reopened.hold_site() as (source_site,_root,_held),reopened.hold_local_source(source_site) as local_identity:
                assert item["source_catalog_name"]==local_identity.name
            assert item["ap_device_id"] is None and item["ap_identity_state"]=="UNKNOWN"
            if item["event_kind"] == "ACTIVE_LINK_SWITCH":
                position = item["position_evidence"]
                if clock_case == "covered":
                    assert position == composite_position
                if position_case in {"single", "double"}:
                    assert position["status"] == "MATCHED"
                    assert {key: position[key] for key in expected_position} == expected_position
                    assert position["time_basis"] == "DEVICE_REPORTED"
                    assert position["device_time_with_offset"] == item["device_time_with_offset"]
                    assert position["received_ns"] == item["received_ns"]
                    assert position["vehicle_id"] == previous_vehicle
                    assert position["mac_evidence"]["physical_mac"] == "0200000010a0"
                    assert position["mac_evidence"]["mac"] == "0200000010af"
                    assert position["mac_evidence"]["mac_kind"] == ("MESH_PEER_MAC" if position_case == "single" else "MESH_PEER_RADIO_MAC")
                    assert position["mac_evidence"]["radio_id"] == 1
                    assert "reported_switch_position" not in item
                else:
                    reason = {"covered": "PEER_RADIO_PERIOD_UNAVAILABLE", "missing": "DEVICE_TIME_UNAVAILABLE",
                              "before_assignment": "EVENT_TIME_ASSOCIATIONS_UNAVAILABLE"}[clock_case]
                    assert item["reported_switch_position"] == {"status": "UNKNOWN", "reason": reason}
                    if position_case in {"identity_overlap", "placement_overlap"}:
                        assert position["status"] == "AMBIGUOUS"
                        assert position["reason"] == ("FIT_AP_RADIO_AMBIGUOUS" if position_case == "identity_overlap" else "FIT_AP_SEGMENT_PERIOD_OVERLAP")
                    else:
                        assert position["status"] == "UNKNOWN"
                        assert position["reason"] == ("FIT_AP_RADIO_PERIOD_UNAVAILABLE" if clock_case == "covered" else reason)
                    assert "ap_device_id" not in position and "segment_id" not in position
                assert item["reported_switch_vehicle"] == ({
                    "status": "MATCHED", "vehicle_id": previous_vehicle, "fleet_code": "WMESH-Previous",
                    "effective_from": previous_start, "effective_until": cutover,
                } if clock_case == "covered" else {"status": "UNKNOWN"})
            else:
                assert "reported_switch_position" not in item and "reported_switch_vehicle" not in item
            assert item["historical_role"] is None and item["current_catalog_role"]=="BACKUP"
            assert item["reporter_role_evidence"]=="BACKUP"
            if additive:
                assert item["reporter_vehicle_location"] == {"status": "UNLOCATED", "vehicle_id": None, "fleet_code": None}
            else:
                is_previous = int(item["run_id"]) == run_ids[0]
                assert is_previous == (int(item["received_ns"]) < cutover_ns)
                assert item["reporter_vehicle_location"] == {
                    "status": "MATCHED", "vehicle_id": previous_vehicle if is_previous else current_vehicle,
                    "fleet_code": "WMESH-Previous" if is_previous else "WMESH-Current",
                }
            from netconsole.repositories.v2_persistent_collection_tasks import read_collection_history_task
            from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
            from threading import Event
            binding=read_collection_history_task(_ReadOnlySite(leaf,reopened.enrollment.site_id,Event()),int(item["task_id"]))
            assert binding.operation=="SYSLOG" and str(binding.session_id)==str(item["task_session_id"])
            assert binding.raw_locator==item["raw_locator"] and binding.raw_receipt_sha256==item["segment_receipt_sha256"]
        selected_source={"source_id":str(seen[0]["source_id"]),"generation_id":str(seen[0]["generation_id"])}
        full=client.get(ap_endpoint,params=ap_query|selected_source|{"scan_limit":32},headers=headers)
        assert full.status_code==200 and full.json()["items"]==seen
        selected=next(item for item in seen if raw_queries[item["raw_locator"]]["raw_sequence"]==str(item["sequence"]))
        role_key=(selected["raw_session_id"],selected["raw_stream_id"],selected["sequence"])
        with closing(sqlite3.connect(leaf/"history.sqlite3")) as db, db:
            db.execute("UPDATE syslog_reporter_roles SET receipt_sha256=? WHERE (session_id,raw_stream_id,sequence)=(?,?,?)",
                       ("f"*64,*role_key))
        try:
            denied=client.get(ap_endpoint,params=ap_query|{"scan_limit":32},headers=headers)
            assert denied.status_code==503 and "items" not in denied.json()
            exact=client.get(ap_endpoint,params=raw_queries[selected["raw_locator"]],headers=headers)
            assert exact.status_code==200 and sha256(exact.content).hexdigest()==selected["raw_sha256"]
        finally:
            with closing(sqlite3.connect(leaf/"history.sqlite3")) as db, db:
                db.execute("UPDATE syslog_reporter_roles SET receipt_sha256=? WHERE (session_id,raw_stream_id,sequence)=(?,?,?)",
                           (selected["segment_receipt_sha256"],*role_key))
        other=client.get(ap_endpoint,params=ap_query|selected_source|{"generation_id":str(int(seen[0]["generation_id"])+1)},headers=headers)
        assert other.status_code==200 and not other.json()["items"] and other.json()["has_more"]
        assert other.json()["next_cursor"] is not None
        forged=client.get(ap_endpoint,params=ap_query|continuation|{"after_sequence":"999999"},headers=headers)
        assert forged.status_code==403
        from netconsole.backend import v2_wmesh_event_export as wmesh_export
        with monkeypatch.context() as patch:
            patch.setattr(wmesh_export,"_PAGE",2)
            paged=client.get(path,params=export_scope,headers=headers)
            assert paged.status_code==200 and paged.content==data.content
            patch.setattr(wmesh_export,"_MAX_SCAN",2)
            assert client.get(path,params=export_scope,headers=headers).status_code==409
            patch.setattr(wmesh_export,"_MAX_SCAN",4096)
            patch.setattr(wmesh_export,"_MAX_BYTES",100)
            assert client.get(path,params=export_scope,headers=headers).status_code==409

        raw_path = leaf/"raw"/"syslog"/f"run-{run_ids[0]}-session-{run_ids[0]}-stream-{run_ids[0]}"/"1.raw"
        original = raw_path.read_bytes()
        from datetime import UTC, datetime, timedelta
        import base64
        import json
        from netconsole.backend import v2_unattended_history_export as export
        from netconsole.storage import v2_catalog_operator_receipt as controls
        monkeypatch.setattr(controls,"_protected_profile",protected)
        epoch = datetime(1970,1,1,tzinfo=UTC)
        start = (epoch+timedelta(milliseconds=low//1_000_000)).isoformat(timespec="milliseconds")
        end = (epoch+timedelta(milliseconds=high//1_000_000+1)).isoformat(timespec="milliseconds")
        selection = dict(operation="SYSLOG",from_at=start,before_at=end,device_id=None,address_id=None)
        with monkeypatch.context() as patch:
            patch.setattr(export,"_ENROLLED_PAGE",1)
            spool = export.build_enrolled_unattended_history_export(reopened,**selection)
        document = json.loads(b"".join(export.iter_enrolled_export(spool)))
        assert spool.closed and document["summary"] == {"items":2,"facts":4,"complete_committed_range":True}
        assert {fact["message"] for item in document["items"] for fact in item["facts"]} == expected_messages
        assert all(base64.b64decode(item["raw"]["payload_base64"]).startswith(b"NCSYSLOG\x01") for item in document["items"])
        assert document["interval"]["time_basis"] == "RECEIVED_AT"
        assert "RAW_ONLY_OR_MISSING_NOT_ENUMERATED" in document["coverage"]
        export_endpoint="/api/v2/integer/unattended/history/export"
        query={"site_id":params["site_id"],"requested_launch_id":reopened.launch_id,
               "operation":"SYSLOG","from_at":start,"before_at":end}
        assert client.get(export_endpoint,params=query).status_code==401
        assert client.get(export_endpoint,params=query|{"requested_launch_id":"c"*32},headers=headers).status_code==409
        assert client.get(export_endpoint,params=query|{"device_id":"11","address_id":"22"},headers=headers).status_code==409
        # No renderer filesystem path is accepted; existing Main Save chooses it.
        assert client.get(export_endpoint,params=query|{"path":"anything"},headers=headers).status_code==400
        response=client.get(export_endpoint,params=query,headers=headers)
        assert response.status_code==200,response.text
        assert response.headers["cache-control"]=="no-store"
        assert response.headers["content-disposition"]=='attachment; filename="netconsole-v2-unattended-syslog.json"'
        assert int(response.headers["content-length"])==len(response.content)
        assert response.json()==document
        with pytest.raises(ValueError,match="整站范围"):
            export.build_enrolled_unattended_history_export(reopened,**(selection|{"device_id":11,"address_id":22}))
        raw_path.write_bytes(original + b"x")
        with pytest.raises(ValueError):
            export.build_enrolled_unattended_history_export(reopened,**selection)
        assert client.get(endpoint,params=params,headers=headers).status_code == 503
        assert client.get(ap_endpoint,params=ap_query|{"scan_limit":32},headers=headers).status_code==503
        exact_tampered=raw_queries[raw_path.relative_to(leaf/"raw").as_posix()]
        assert client.get(ap_endpoint,params=exact_tampered,headers=headers).status_code==503
        denied=client.get(export_endpoint,params=query,headers=headers)
        assert denied.status_code==409 and "content-disposition" not in denied.headers
        raw_path.write_bytes(original)
        corrupt_runtime_syslog_test_raw_binding(leaf)
        assert client.get(endpoint,params=params,headers=headers).status_code == 403


@pytest.mark.parametrize("restart", [False, True], ids=["four-source-exact-stop", "three-source-retired-stop"])
def test_saved_ground_sources_drain_before_stop_revokes_plan(monkeypatch, tmp_path, enrolled, restart):
    """Real loopback Syslog and SQLite with controlled native device children."""
    import sqlite3
    from collections import Counter
    from contextlib import closing, contextmanager
    from threading import Event

    from netconsole.application.rail_transit import (
        v2_persistent_heartbeat_desktop as heartbeat,
        v2_persistent_mr_mesh_link as mesh,
        v2_persistent_quick_ping_facts as qp_facts,
        v2_persistent_quick_ping_native as qp_native,
        v2_persistent_quick_ping_raw as qp_raw,
        v2_persistent_quick_ping_raw_provision as qp_provision,
        v2_persistent_quick_ping_runner as qp_runner,
    )
    from netconsole.backend import (
        electron_integer_quick_ping as qp_desktop,
        v2_product_mesh_cycle as mesh_cycles,
        v2_product_mr_mesh_approval as approvals,
        v2_product_mr_mesh_dispatch as dispatch,
        v2_product_native_launch as native,
        v2_product_ssh_credentials as local_ssh,
    )
    from netconsole.backend.electron_integer_heartbeat import IntegerHeartbeatDesktopApplication
    from netconsole.backend.v2_product_runtime_mesh import ProductRuntimeMeshCoordinator
    from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample
    from netconsole.storage import v2_host_operator_approval as grants
    from test_v2_persistent_collector_lease import _RAW_TIME
    from test_v2_persistent_heartbeat import _STAMP, seed_runtime_heartbeat_catalog
    from test_v2_persistent_mr_mesh_link import MR_MESH_COMMAND, _RESPONSE
    from test_v2_persistent_syslog_raw_run import assert_synthetic_syslog_raw_hashes
    from test_v2_product_native_launch import launch_record, stage

    def seed(directory):
        seed_runtime_heartbeat_catalog(directory)
        with closing(sqlite3.connect(directory / "static.sqlite3")) as db, db:
            db.execute("UPDATE devices SET kind='mr' WHERE device_id=33")

    monkeypatch.setattr("test_v2_product_runtime_heartbeat.seed_runtime_heartbeat_catalog", seed)
    owned, leaf, control, pin, protected = runtime_site_fixture(
        monkeypatch, tmp_path, enrolled, writable_receipt=True, extra_devices=True,
    )
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "desktop")
    for module in (raw, history, segment, qp_facts, qp_raw, qp_runner, qp_provision, mesh, approvals, dispatch):
        monkeypatch.setattr(module, "pin_persistent_windows_root", pin)
    for module in (raw, evidence, qp_raw, qp_provision, runtime, resident_plan):
        monkeypatch.setattr(module, "_write_marker_handle", lambda path, data: path.write_bytes(data))
    monkeypatch.setattr(segment, "_publish_approved_empty_pair", lambda *args, **kwargs: pair._publish_approved_empty_pair(
        *args, **kwargs, write_and_flush=lambda path, data: path.write_bytes(data)))
    publish = dispatch._publish_approved_empty_pair
    monkeypatch.setattr(dispatch, "_publish_approved_empty_pair", lambda root, folder, **kwargs:
        publish(root, folder, write_and_flush=lambda path, data: path.write_bytes(data), **kwargs))
    monkeypatch.setattr(evidence, "_protected_profile", protected)
    for module in (qp_desktop, qp_native, mesh):
        monkeypatch.setattr(module, "runtime_mode", lambda: qp_desktop.RuntimeMode.DESKTOP)

    _use_synthetic_resident_plan_files(monkeypatch)

    ping_entered, heartbeat_entered, mr_entered = Event(), Event(), Event()
    release_ping, release_heartbeat, release_mr, hb_stopping = Event(), Event(), Event(), Event()
    heartbeat_tasks_blocked = Event()
    calls = Counter()

    read_heartbeat_tasks = IntegerHeartbeatDesktopApplication.collection_tasks

    def read_tasks(application):
        if heartbeat_tasks_blocked.is_set():
            raise OSError("injected temporary Heartbeat Task read failure")
        return read_heartbeat_tasks(application)

    if restart:
        monkeypatch.setattr(IntegerHeartbeatDesktopApplication, "collection_tasks", read_tasks)

    class PingChild:
        def __init__(self, target):
            self.target = target

        def records(self):
            calls["quick_ping"] += 1
            for sequence in range(3):
                yield (json.dumps({"resp": {"host": self.target, "seq": sequence, "size": 72, "rtt": 0.1}}) + "\n").encode(), _RAW_TIME, 100
                if sequence == 0:
                    ping_entered.set()
                    assert release_ping.wait(20)
            summary = {"summary": {"host": self.target, "xmt": 3, "rcv": 3, "loss": 0}}
            yield (json.dumps(summary) + "\n").encode(), "2026-12-21T00:01:01.123+08:00", 100

        def request_stop(self):
            release_ping.set()

        def finish(self):
            return 0

    class HeartbeatChild:
        def poll(self):
            return 0 if release_heartbeat.is_set() else None

    def fping(**kwargs):
        calls["heartbeat"] += 1
        kwargs["process_observer"](HeartbeatChild())
        payload = {"resp": {"host": kwargs["target"], "seq": 1, "rtt": 4.25}}
        kwargs["persist_timed_output"](json.dumps(payload).encode(), _STAMP, kwargs["timeout_ms"])
        heartbeat_entered.set()
        assert kwargs["stop_event"].wait(20)
        hb_stopping.set()
        assert release_heartbeat.wait(20)
        return iter(())

    class Credentials:
        def __init__(self, runtime):
            assert runtime is owned

        def status(self, device, address):
            target = owned.preview_target(device, address)
            return {"configured": True, "unreadable": False, "role": target.role,
                    "address": target.address, "scope_key": str(address)}

        def resolve(self, device, address, expected_scope):
            assert expected_scope == self.status(device, address)["scope_key"]
            return SimpleNamespace(port=22, username="fixture", password="fixture")

    @contextmanager
    def open_session(slot, *, credential_provider, budget, sample, stop):
        assert credential_provider(slot).slot == slot

        def send_command(command, **_kwargs):
            assert command == MR_MESH_COMMAND
            calls["mr_mesh_link"] += 1
            mr_entered.set()
            assert release_mr.wait(20)
            return _RESPONSE.decode()

        yield SimpleNamespace(host=slot.address, send_command_timing=send_command)

    monkeypatch.setattr(qp_native, "_spawn_desktop", lambda target, *_args: PingChild(target))
    monkeypatch.setattr(heartbeat, "run_fping_v5_json", fping)
    monkeypatch.setattr(mesh_cycles, "ProductSshCredentialStore", Credentials)
    monkeypatch.setattr(local_ssh, "ProductSshCredentialStore", Credentials)
    monkeypatch.setattr(approvals, "open_native_mr_mesh_ssh_session", open_session)

    start_mesh = mesh_cycles.ProductMeshCycleGroup.start_resident

    def start_mesh_before_probes(group, *args, **kwargs):
        start_mesh(group, *args, **kwargs)
        # Both held probe children could take the finite slots before MR starts.
        assert mr_entered.wait(8), group.snapshot()

    monkeypatch.setattr(mesh_cycles.ProductMeshCycleGroup, "start_resident", start_mesh_before_probes)
    budget = ResourceBudget()
    owner = ProductRuntimeMeshCoordinator(owned, "MR_MESH_LINK", budget=budget, sample=lambda: ResourceSample(budget.disk_soft_bytes + 1))

    query = {"site_id": str(owned.enrollment.site_id), "launch_id": owned.launch_id}
    headers = {"x-netconsole-session": "a" * 32}
    base = "/api/v2/integer/"
    ground = base + "unattended/"
    qp_target = {"device_id": "11", "address_id": "22"}
    plan = {"quick_ping_targets": [qp_target], "heartbeat_targets": [{"device_id": "44", "address_id": "24"}],
            "mr_mesh_targets": [] if restart else [{"device_id": "33", "address_id": "23"}],
            "syslog": True, "period_seconds": 3600}
    config = SyslogListenerConfig("127.0.0.1", _port(), True, True)
    payload = b"<34>Dec 22 12:00:00 host mixed-ground"
    expected_owners = {"quick_ping", "heartbeat"} | (set() if restart else {"mr_mesh_link"})

    def open_product(admission, **options):
        return catalog.open_v2_persistent_catalog(
            admission.enrollment, session_token="a" * 32, launch_id=admission.launch_id,
            runtime_admission=admission, live_static_enrollment=admission.live_static_enrollment, **options,
        )

    if restart:
        monkeypatch.setattr(syslog_runtime_history, "_protected_profile", protected)
        monkeypatch.setattr(grants, "_protected_profile", protected)
        monkeypatch.setattr(native, "_write_marker_handle", lambda path, data: path.write_bytes(data))
        original_receipt = owned.static_receipt
        ticket, _ = stage(control, dict(launch_record(original_receipt), launch_id=owned.launch_id))
        assert native.consume_product_native_launch(owned._selection, original_receipt) == owned.launch_id

    with open_product(owned, runtime_finite_owners={} if restart else {"MR_MESH_LINK": owner}) as app, TestClient(app) as client:
        def get(path):
            response = client.get(path, params=query, headers=headers)
            assert response.status_code == 200, response.text
            return response.json()

        def post(path, **kwargs):
            return client.post(path, params=query, headers=headers, **kwargs)

        def put(path, body):
            return client.put(path, params=query, headers=headers, json=body)

        saved_cfg = get(base + "syslog/config")["saved_listener"]
        updated = put(base + "syslog/config", {**config.as_settings(), "expected_revision": saved_cfg["revision"]})
        assert updated.status_code == 200, updated.text
        revision = updated.json()["saved_listener"]["revision"]
        save = {"plan": plan, "expected_revision": None, "syslog_revision": revision}
        saved = put(ground + "plan", save)
        assert saved.status_code == 200, saved.text
        assert get(ground + "status")["cycle"]["state"] == "IDLE" and not calls
        assert post(base + "runtime/local-source", json=qp_target).status_code == 200
        request = {**plan, "syslog_revision": revision}
        try:
            started = post(ground + "start", json=request)
            assert started.status_code == 202, started.text
            assert {row["owner"] for row in started.json()["start_results"]} == expected_owners | {"syslog"}
            generation = started.json()["cycle"]["generation"]
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
                udp.sendto(payload, ("127.0.0.1", config.port))
            _wait(lambda: get(base + "syslog/status")["traffic"]["UDP"]["raw_confirmed_records"] == 1)
            # The product deliberately allows two simultaneous finite workers.
            # Let MR persist its first poll and wait for its next period, then
            # both probes can overlap while MR and Syslog are still active.
            release_mr.set()
            assert ping_entered.wait(8) and heartbeat_entered.wait(8), json.dumps(get(ground + "status"))
            if not restart:
                _wait(lambda: get(ground + "status")["mr_mesh_cycle"]["rounds_completed"] == 1)
            assert owned.read_resident_plan_intent().action == "ACTIVE"
            running = get(ground + "status")
            assert running["cycle"]["syslog_ownership"] == "OWNED"
            assert running["cycle"]["active"] and running["cycle"]["rounds_started"] == 1
            if not restart:
                assert running["mr_mesh_cycle"]["active"]
            assert set(running["aggregate_reserved_owners"]) == expected_owners

            def stop():
                return post(ground + "cycle/stop", json={"generation": generation})

            assert post(ground + "cycle/stop", json={"generation": generation + 1}).status_code == 409
            assert owned.read_resident_plan_intent().action == "ACTIVE"
            if restart:
                running_tasks = get(ground + "tasks")
                original_syslog = next(row for row in running_tasks["other_runs"] if row["owner"] == "syslog")
                syslog_task, = original_syslog["tasks"]
                ping_task, = running_tasks["quick_ping_batch_tasks"]
                heartbeat_window, = running_tasks["heartbeat_batch_windows"]
                heartbeat_tasks_blocked.set()
            with monkeypatch.context() as delayed:
                delayed.setattr(ProductRuntimeSyslog, "stop", lambda self: False)
                pending = stop()
                assert pending.status_code == 202, pending.text
                assert hb_stopping.wait(8)
                assert owned.read_resident_plan_intent().action == "STOP_REQUESTED"
                assert not list(control.glob("syslog-runtime-*-closed.proof"))
                assert post(ground + "start", json=request).status_code == 409
                if restart:
                    release_heartbeat.set()
                    _wait(lambda: get(base + "ready")["collection_finite_budget"]["parked_native_slots"] == 1)
                    heartbeat_tasks_blocked.clear()

                    def local_sibling_settled():
                        local = stop()
                        assert local.status_code == 202 and local.json()["cycle"]["local_stop_pending"], local.text
                        assert owned.read_resident_plan_intent().action == "STOP_REQUESTED"
                        window, = get(ground + "tasks")["heartbeat_batch_windows"]
                        assert window["run_id"] == heartbeat_window["run_id"]
                        return not window["individual_stop_available"]

                    _wait(local_sibling_settled)
                    assert get(base + "ready")["collection_finite_budget"]["parked_native_slots"] == 0
                    assert not list(control.glob("syslog-runtime-*-closed.proof"))

                    def sibling_drains_confirmed():
                        assert app.state.probe_owned_shutdown() == "pending"
                        state = get(ground + "status")
                        owners = state["owners"]
                        assert state["state"] == "DRAIN_PENDING"
                        assert owners["syslog"]["drain"] == "UNCONFIRMED"
                        return all(owners[source]["drain"] == "DRAINED" for source in ("quick_ping", "heartbeat"))

                    _wait(sibling_drains_confirmed)
                    drained = get(ground + "tasks")
                    stopped_window, = drained["heartbeat_batch_windows"]
                    stopped_ping, = drained["quick_ping_batch_tasks"]
                    assert stopped_window["run_id"] == heartbeat_window["run_id"]
                    assert not stopped_window["individual_stop_available"]
                    assert (stopped_ping["task_id"], stopped_ping["session_id"]) == (ping_task["task_id"], ping_task["session_id"])
                    assert stopped_ping["state"] == "CANCELLED" and not stopped_ping["individual_cancel_available"]
                    assert app.state.probe_owned_shutdown() == "pending"
                    assert not list(control.glob("product-native-launch-*-closed.proof"))
        finally:
            release_ping.set()
            release_heartbeat.set()
            release_mr.set()
        if restart:
            # Terminal drain can finish after the exact cycle stop response,
            # while the independently durable resident intent remains pending.
            _wait(lambda: app.state.probe_owned_shutdown() == "closed")
            receipt_path = control / "catalog-enrollment.json"
            receipt_bytes = receipt_path.read_bytes()
            approved = json.loads(receipt_bytes)
            approved["static_snapshot_sha256"] = "0" * 64
            receipt_path.write_bytes(native._canonical(approved))
            try:
                stale = get(ground + "tasks")
                stale_syslog = next(row for row in stale["other_runs"] if row["owner"] == "syslog")
                assert stale_syslog["tasks_binding"] == "UNAVAILABLE" and not stale_syslog["tasks"]
                assert stale["quick_ping_batch_tasks"] == drained["quick_ping_batch_tasks"]
                assert stale["heartbeat_batch_windows"] == drained["heartbeat_batch_windows"]
            finally:
                receipt_path.write_bytes(receipt_bytes)
            restored = get(ground + "tasks")
            archived = next(row for row in restored["other_runs"] if row["owner"] == "syslog")
            archived_task, = archived["tasks"]
            assert (archived["run_id"], archived["session_id"]) == (original_syslog["run_id"], original_syslog["session_id"])
            assert (archived_task["task_id"], archived_task["session_id"], archived_task["state"]) == (
                syslog_task["task_id"], syslog_task["session_id"], "COMPLETED",
            )
            successor = app.state.capture_catalog_successor()
            assert successor == owned.static_receipt and successor != original_receipt
            stop_intent = owned.read_resident_plan_intent()
            assert stop_intent.action == "STOP_REQUESTED"
        else:
            _wait(lambda: stop().status_code == 200)
            stopped = get(ground + "status")
            assert stopped["state"] == "OPEN", stopped
            assert stopped["cycle"]["state"] == "STOPPED" and not stopped["cycle"]["active"]
            assert stopped["ground_syslog_run"]["state"] == "ARCHIVED"
            assert owner.cycle.shutdown_drained
    assert owned.collector_guard_drained
    assert len(list(control.glob("syslog-runtime-*-closed.proof"))) == 1

    if restart:
        native.persist_product_native_launch_closed(
            owned._selection, original_receipt, owned.launch_id, catalog_successor=successor, runtime_successor=True,
        )
        retired = ticket.rename(control / f"product-native-launch-{owned.launch_id}-retired.json")
        closed = control / f"product-native-launch-{owned.launch_id}-closed.proof"
        restarted = runtime.ProductRuntimeAdmission(owned._selection, successor, "b" * 32)
        scope = query | {"launch_id": restarted.launch_id}
        with open_product(restarted) as app, TestClient(app) as client:
            task_id, session_id = int(syslog_task["task_id"]), int(syslog_task["session_id"])
            with restarted.hold_site() as (site, _, __):
                archived_task = syslog_runtime_history.read_collection_history_task(site, task_id)
            assert archived_task.session_id == session_id
            raw_response = client.get(base + f"tasks/history/{task_id}/raw", params={
                "site_id": scope["site_id"], "requested_launch_id": scope["launch_id"],
                "session_id": str(session_id), "receipt_sha256": archived_task.raw_receipt_sha256,
            }, headers=headers)
            assert raw_response.status_code == 200, raw_response.text
            assert raw_response.content == (leaf / "raw" / archived_task.raw_locator).read_bytes()
            assert payload in raw_response.content
            status = client.get(ground + "status", params=scope, headers=headers).json()
            assert status["cycle"]["rounds_started"] == 0 and "ground_syslog_run" not in status
            overlapping = client.post(ground + "start", params=scope, headers=headers, json=request)
            assert overlapping.status_code == 409, overlapping.text

            def retry_stop(expected_status, expected_state):
                response = client.post(ground + "stop", params=scope, headers=headers)
                assert response.status_code == expected_status and response.json()["state"] == expected_state, response.text

            def assert_pending_stop():
                retry_stop(202, "DRAIN_PENDING")
                assert restarted.read_resident_plan_intent() == stop_intent

            wrong_launch_proof = closed.rename(control / f"product-native-launch-{restarted.launch_id}-closed.proof")
            try:
                assert_pending_stop()
            finally:
                wrong_launch_proof.rename(closed)
            original_proof = closed.read_bytes()
            closed.write_bytes(original_proof[:-1])
            try:
                assert_pending_stop()
            finally:
                closed.write_bytes(original_proof)
            original_ticket = retired.read_bytes()
            retired.write_bytes(native._canonical(dict(json.loads(original_ticket), launch_id=restarted.launch_id)))
            try:
                assert_pending_stop()
            finally:
                retired.write_bytes(original_ticket)
            retry_stop(200, "DRAINED")
            retry_stop(200, "DRAINED")
            assert restarted.read_resident_plan_intent() is None

        reopened = runtime.ProductRuntimeAdmission(owned._selection, successor, "e" * 32)
        with open_product(reopened) as app, TestClient(app) as client:
            status = client.get(ground + "status", params=query | {"launch_id": reopened.launch_id}, headers=headers).json()
            assert status["cycle"]["rounds_started"] == 0 and "ground_syslog_run" not in status
    assert owned.read_resident_plan_intent() is None
    events = [json.loads(path.read_bytes()) for path in sorted(control.glob("unattended-resident-plan-*.json"))]
    assert [event["action"] for event in events] == ["START_PENDING", "ACTIVE", "STOP_REQUESTED", "REVOKED"]
    if restart:
        assert events[-1]["launch_id"] == restarted.launch_id
        assert events[-1]["previous_sha256"] == stop_intent.record_sha256
    assert calls == {source: 1 for source in expected_owners}
    assert len(list(control.glob("syslog-runtime-*-closed.proof"))) == 1
    assert_synthetic_syslog_raw_hashes(leaf, (payload,), expected_runs=1)
    with closing(sqlite3.connect(leaf / "history.sqlite3")) as db:
        assert db.execute("SELECT count(*) FROM heartbeat_facts").fetchone() == (1,)


@pytest.mark.parametrize(("claim_failure", "sources"), [
    pytest.param(None, "probe_syslog", id="active-publication-failure"),
    pytest.param("before_publication", "probe_syslog", id="claim-before-publication"),
    pytest.param("after_publication", "probe_syslog", id="claim-readback-failure"),
    pytest.param("before_publication", "probe_mr_syslog", id="mr-claim-before-publication"),
    pytest.param("after_publication", "probe_mr_syslog", id="mr-claim-readback-failure"),
    pytest.param("before_publication", "mr_syslog", id="mr-syslog-before-publication"),
    pytest.param("after_publication", "mr_syslog", id="mr-syslog-readback-failure"),
    pytest.param("before_publication", "mr", id="mr-only-before-publication"),
    pytest.param("after_publication", "mr", id="mr-only-readback-failure"),
    pytest.param("before_publication", "probe_mr", id="mr-probe-before-publication"),
    pytest.param("after_publication", "probe_mr", id="mr-probe-readback-failure"),
    pytest.param("retired_writer", "probe_syslog", id="retired-writer-renewal"),
    pytest.param("retired_writer_stop", "probe_syslog", id="retired-writer-stop-request"),
])
def test_ground_mixed_recovery_reclaims_interrupted_launch_only_after_proven_close(
    monkeypatch, tmp_path, enrolled, claim_failure, sources,
):
    import sqlite3
    from collections import Counter
    from contextlib import closing, contextmanager, nullcontext

    from netconsole.application.rail_transit import (
        v2_integer_syslog_desktop as syslog_desktop,
        v2_persistent_heartbeat_desktop as heartbeat,
        v2_persistent_mr_mesh_link as mesh,
        v2_persistent_quick_ping_facts as qp_facts,
        v2_persistent_quick_ping_native as qp_native,
        v2_persistent_quick_ping_raw as qp_raw,
        v2_persistent_quick_ping_raw_provision as qp_provision,
        v2_persistent_quick_ping_runner as qp_runner,
    )
    from netconsole.backend import (
        electron_integer_quick_ping as qp_desktop,
        v2_product_mr_mesh_approval as approvals,
        v2_product_mr_mesh_dispatch as dispatch,
        v2_product_native_launch as native,
        v2_product_ssh_credentials as local_ssh,
    )
    from netconsole.backend.v2_product_runtime_mesh import ProductRuntimeMeshCoordinator
    from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample
    from netconsole.storage import v2_host_operator_approval as grants
    from test_v2_persistent_collector_lease import _RAW_TIME
    from test_v2_persistent_heartbeat import _STAMP, seed_runtime_heartbeat_catalog
    from test_v2_persistent_mr_mesh_link import MR_MESH_COMMAND, _RESPONSE
    from test_v2_persistent_syslog_raw_run import assert_synthetic_syslog_raw_hashes
    from test_v2_product_heartbeat_approval import _Child
    from test_v2_product_native_launch import launch_record, stage

    abrupt = claim_failure in {"retired_writer", "retired_writer_stop"}
    stopping_before_exit = claim_failure == "retired_writer_stop"
    if abrupt:
        claim_failure = None
    with_mr = sources != "probe_syslog"
    with_probes = sources in {"probe_syslog", "probe_mr_syslog", "probe_mr"}
    with_syslog = sources in {"probe_syslog", "probe_mr_syslog", "mr_syslog"}
    if with_mr:
        def seed(directory):
            seed_runtime_heartbeat_catalog(directory)
            with closing(sqlite3.connect(directory / "static.sqlite3")) as db, db:
                db.execute("UPDATE devices SET kind='mr' WHERE device_id=33")

        monkeypatch.setattr("test_v2_product_runtime_heartbeat.seed_runtime_heartbeat_catalog", seed)
    owned, leaf, control, pin, protected = runtime_site_fixture(
        monkeypatch, tmp_path, enrolled, writable_receipt=True, extra_devices=True,
    )
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "desktop")
    for module in (raw, history, segment, qp_facts, qp_raw, qp_runner, qp_provision):
        monkeypatch.setattr(module, "pin_persistent_windows_root", pin)
    for module in (raw, evidence, qp_raw, qp_provision, runtime, resident_plan, native):
        monkeypatch.setattr(module, "_write_marker_handle", lambda path, data: path.write_bytes(data))
    for module in (grants, evidence, syslog_runtime_history):
        monkeypatch.setattr(module, "_protected_profile", protected)
    monkeypatch.setattr(segment, "_publish_approved_empty_pair", lambda *a, **kw: pair._publish_approved_empty_pair(
        *a, **kw, write_and_flush=lambda path, data: path.write_bytes(data)))
    _use_synthetic_resident_plan_files(monkeypatch)
    for module in (qp_desktop, qp_native):
        monkeypatch.setattr(module, "runtime_mode", lambda: qp_desktop.RuntimeMode.DESKTOP)
    calls = Counter()

    class QuickChild:
        def __init__(self, target):
            self.target = target

        def records(self):
            calls["quick_ping"] += 1
            for seq in range(3):
                payload = {"resp": {"host": self.target, "seq": seq, "size": 72, "rtt": 0.1}}
                yield (json.dumps(payload) + "\n").encode(), _RAW_TIME, 100
            payload = {"summary": {"host": self.target, "xmt": 3, "rcv": 3, "loss": 0}}
            yield (json.dumps(payload) + "\n").encode(), _STAMP, 100

        def request_stop(self):
            pass

        def finish(self):
            return 0

    def fping(**kwargs):
        calls["heartbeat"] += 1
        kwargs["process_observer"](_Child())
        probe = {"resp": {"host": kwargs["target"], "seq": 1, "rtt": 4.25}}
        kwargs["persist_timed_output"](json.dumps(probe).encode(), _STAMP, kwargs["timeout_ms"])
        return iter(())

    monkeypatch.setattr(qp_native, "_spawn_desktop", lambda target, *_args: QuickChild(target))
    monkeypatch.setattr(heartbeat, "run_fping_v5_json", fping)
    if with_mr:
        for module in (mesh, approvals, dispatch):
            monkeypatch.setattr(module, "pin_persistent_windows_root", pin)
        monkeypatch.setattr(mesh, "runtime_mode", lambda: mesh.RuntimeMode.DESKTOP)
        monkeypatch.setattr(local_ssh, "_protected_profile", protected)
        monkeypatch.setattr(local_ssh, "_write_marker_handle", lambda path, data: path.write_bytes(data))
        monkeypatch.setattr(local_ssh, "protect_windows_data", lambda data, entropy: data[::-1])
        monkeypatch.setattr(local_ssh, "unprotect_windows_data", lambda data, entropy: data[::-1])
        publish = dispatch._publish_approved_empty_pair
        monkeypatch.setattr(dispatch, "_publish_approved_empty_pair", lambda *args, **kwargs: publish(
            *args, **kwargs, write_and_flush=lambda path, data: path.write_bytes(data),
        ))

        @contextmanager
        def ssh_session(slot, *, credential_provider, budget, sample, stop):
            assert credential_provider(slot).slot == slot
            assert (slot.target.device_id, slot.target.address_id) == (33, 23)

            def send_command(command, **_kwargs):
                assert command == MR_MESH_COMMAND
                calls["mr_mesh_link"] += 1
                return _RESPONSE.decode()

            yield SimpleNamespace(host=slot.address, send_command_timing=send_command)

        monkeypatch.setattr(approvals, "open_native_mr_mesh_ssh_session", ssh_session)

    start_target = {"device_id": "11", "address_id": "22"}
    plan = {"quick_ping_targets": [start_target] if with_probes else [],
            "heartbeat_targets": [{"device_id": "44", "address_id": "24"}] if with_probes else [],
            "mr_mesh_targets": [{"device_id": "33", "address_id": "23"}] if with_mr else [],
            "syslog": with_syslog, "period_seconds": 1 if claim_failure and not with_mr else 3600}
    config = SyslogListenerConfig("127.0.0.1", _port(), True, True) if with_syslog else None
    headers = {"x-netconsole-session": "a" * 32}
    base = "/api/v2/integer/"
    ground = base + "unattended/"

    budget = ResourceBudget()

    @contextmanager
    def open_product(admission):
        owners = {"MR_MESH_LINK": ProductRuntimeMeshCoordinator(
            admission, "MR_MESH_LINK", budget=budget, sample=lambda: ResourceSample(budget.disk_soft_bytes + 1),
        )} if with_mr else None
        with catalog.open_v2_persistent_catalog(
            admission.enrollment, session_token="a" * 32, launch_id=admission.launch_id,
            runtime_admission=admission, live_static_enrollment=admission.live_static_enrollment,
            runtime_finite_owners=owners,
        ) as app, TestClient(app) as client:
            scope = {"site_id": str(admission.enrollment.site_id), "launch_id": admission.launch_id}

            def http(method, path, expected=200, *, raw_params=None, **kwargs):
                response = client.request(method, path, params=scope if raw_params is None else raw_params,
                                          headers=headers, **kwargs)
                assert response.status_code in (expected if isinstance(expected, tuple) else (expected,)), response.text
                return response.json() if raw_params is None else response.content

            try:
                yield app, http
            finally:
                _wait(lambda: app.state.probe_owned_shutdown() == "closed")

    def receive(http, payload):
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
            udp.sendto(payload, ("127.0.0.1", config.port))
        _wait(lambda: http("GET", base + "syslog/status")["traffic"]["UDP"]["raw_confirmed_records"] == 1)

    first = b"<34>Dec 22 12:00:00 host before-recovery-claim"
    second = b"<34>Dec 22 12:00:01 host interrupted-recovery-claim"
    third = b"<34>Dec 22 12:00:02 host after-recovery-claim"
    def consume(admission, receipt):
        ticket, _ = stage(control, dict(launch_record(receipt), launch_id=admission.launch_id))
        assert native.consume_product_native_launch(admission._selection, receipt) == admission.launch_id
        return ticket

    def persisted_tasks():
        with closing(sqlite3.connect(leaf / "tasks.sqlite3")) as db:
            return (
                db.execute("SELECT task_id, state FROM tasks ORDER BY task_id").fetchall(),
                db.execute("SELECT * FROM mr_online_sessions ORDER BY online_session_id").fetchall(),
                db.execute("SELECT * FROM mr_online_session_rounds ORDER BY online_session_id, round_number").fetchall(),
            )

    if not abrupt:
        initial_receipt = owned.static_receipt
        original_ticket = consume(owned, initial_receipt)
    def lose_syslog_writer(self, *, clean):
        if self.writer is not None:
            self.writer = None
            self.resources.close()
            self.stop_failed = True
            raise OSError("fixture process loss before Syslog archive")

    failure = pytest.raises(RuntimeError, match="Syslog owner drain remains unconfirmed") if abrupt else nullcontext()
    with monkeypatch.context() as crash, failure, open_product(owned) as (first_app, http):
        if abrupt:
            crash.setattr(syslog_desktop._NativeRunHandoff, "finish", lose_syslog_writer)
        http("POST", base + "runtime/local-source", json=start_target)
        revision = None
        if with_syslog:
            initial = http("GET", base + "syslog/config")["saved_listener"]["revision"]
            saved = http("PUT", base + "syslog/config", json={**config.as_settings(), "expected_revision": initial})
            revision = saved["saved_listener"]["revision"]
        http("PUT", ground + "plan", json={"plan": plan, "expected_revision": None, "syslog_revision": revision})
        request = plan | {"syslog_revision": revision}
        if with_mr:
            local_ssh.ProductSshCredentialStore(owned).save(33, 23, local_ssh.SshConfiguration(22, "fixture", "synthetic"))
        start = http("POST", ground + "start", 202, json=request)
        assert all(result["status"] != "UNCONFIRMED" for result in start["start_results"]), start
        expected_rounds = 2 if claim_failure and not with_mr else 1

        def first_rounds_finished():
            cycle = http("GET", ground + "status")["cycle"]
            assert cycle["state"] != "FAILED", cycle["fault"]
            return cycle["rounds_completed"] >= expected_rounds

        _wait(first_rounds_finished)
        if with_syslog:
            receive(http, first)
        if abrupt:
            original_intent = owned.read_resident_plan_intent()
            assert original_intent.action == "ACTIVE" and original_intent.switch_syslog_run_id is not None
            if stopping_before_exit:
                http("POST", ground + "stop", 202)
                assert owned.read_resident_plan_intent().action == "STOP_REQUESTED"
        if claim_failure:
            if with_syslog:
                first_run = next(row for row in http("GET", ground + "tasks")["other_runs"] if row["owner"] == "syslog")
                first_task, = first_run["tasks"]
        if not abrupt:
            _wait(lambda: first_app.state.probe_owned_shutdown() == "closed")
            successor = first_app.state.capture_catalog_successor()
    original = owned.read_resident_plan_intent()
    if abrupt:
        assert original.action == ("STOP_REQUESTED" if stopping_before_exit else "ACTIVE")
        original_task, = (row for row in persisted_tasks()[0] if row[1] == "RUNNING")
        raw_dir = leaf / "raw" / "syslog" / f"run-{original_intent.switch_syslog_run_id}-session-{original_intent.switch_syslog_run_id}-stream-{original_intent.switch_syslog_run_id}"
        original_bytes = (raw_dir / "1.raw").read_bytes()
        monkeypatch.setattr(runtime.ProductRuntimeAdmission, "recovered_writer_launch_id", property(
            lambda self: owned.launch_id if self.launch_id == "b" * 32 else None,
        ), raising=False)
        restarted = runtime.ProductRuntimeAdmission(owned._selection, owned.static_receipt, "b" * 32)
        with open_product(restarted) as (_app, http):
            item, raw_bytes = syslog_runtime_history.read_enrolled_syslog_task_raw(restarted, original_task[0])
            assert item.outcome == "DRAIN_UNCONFIRMED" and raw_bytes == original_bytes
            if stopping_before_exit:
                assert http("GET", ground + "status")["owners"]["syslog"]["state"] == "NOT_STARTED"
                assert restarted.read_resident_plan_intent() == original
            else:
                new_intent = restarted.read_resident_plan_intent()
                assert (new_intent.action, new_intent.launch_id) == ("ACTIVE", restarted.launch_id)
                assert new_intent.switch_syslog_run_id > original_intent.switch_syslog_run_id
                receive(http, second)
            _wait(lambda: http("POST", ground + "stop", (200, 202))["state"] == "DRAINED")
            assert restarted.read_resident_plan_intent() is None
        later = runtime.ProductRuntimeAdmission(owned._selection, owned.static_receipt, "c" * 32)
        with open_product(later) as (_app, http):
            assert http("GET", ground + "status")["owners"]["syslog"]["state"] == "NOT_STARTED"
            assert syslog_runtime_history.read_enrolled_syslog_task_raw(later, original_task[0]) == (item, original_bytes)
            http("POST", base + "syslog/reopen")
            receive(http, b"<34>Dec 22 12:00:01 host after recovered stop")
            http("POST", base + "syslog/stop")
        return
    assert original.action == "ACTIVE"
    for source in ("quick_ping", "heartbeat"):
        if with_probes:
            assert calls[source] >= expected_rounds
        else:
            assert calls[source] == 0
    if with_mr:
        assert calls["mr_mesh_link"] == 1
        with closing(sqlite3.connect(leaf / "history.sqlite3")) as db:
            original_mr, = db.execute("""SELECT task_id, session_id, raw_receipt_sha256, raw_locator
                FROM collection_history_index WHERE operation='MR_MESH_LINK' AND outcome='OBSERVED'""").fetchall()

    receipt = owned.static_receipt
    if not abrupt:
        native.persist_product_native_launch_closed(
            owned._selection, initial_receipt, owned.launch_id, catalog_successor=successor, runtime_successor=True,
        )
        original_ticket.rename(control / f"product-native-launch-{owned.launch_id}-retired.json")
    interrupted = runtime.ProductRuntimeAdmission(owned._selection, receipt, "b" * 32)
    ticket = consume(interrupted, receipt)
    append = interrupted.append_resident_plan_event

    if claim_failure:
        original_calls = calls.copy()
        original_tasks = persisted_tasks()
        original_raw = {path: path.read_bytes() for path in (leaf / "raw").rglob("*") if path.is_file()}
        published_path = control / resident_plan._filename(owned.enrollment.site_id, original.sequence + 1)
        original_pin = resident_plan._pin_raw_object
        injected = False

        def fail_before_publication(action, **kwargs):
            nonlocal injected
            if action == "RECOVERY_CLAIM":
                injected = True
                raise OSError("fixture failure before journal publication")
            return append(action, **kwargs)

        def fail_publication_readback(profile, path, held, **kwargs):
            nonlocal injected
            if path == published_path and not injected:
                injected = True
                raise OSError("fixture failure reading published journal event")
            return original_pin(profile, path, held, **kwargs)

        with monkeypatch.context() as failure:
            if claim_failure == "before_publication":
                failure.setattr(interrupted, "append_resident_plan_event", fail_before_publication)
            else:
                failure.setattr(resident_plan, "_pin_raw_object", fail_publication_readback)
            with open_product(interrupted) as (_app, http):
                assert injected
                prior = interrupted.read_resident_plan_intent()
                if claim_failure == "before_publication":
                    assert prior == original and not published_path.exists()
                else:
                    assert prior.action == "RECOVERY_CLAIM" and prior.launch_id == interrupted.launch_id
                    assert json.loads(published_path.read_bytes())["previous_sha256"] == original.record_sha256
                    if with_mr:
                        assert prior.mr_cycle["targets"] == original.mr_cycle["targets"]
                        assert prior.mr_cycle["cycle_id"] != original.mr_cycle["cycle_id"]
                status = http("GET", ground + "status")
                assert status["cycle"]["rounds_started"] == 0 and status["owners"]["syslog"]["state"] == "NOT_STARTED"
                expected_fault = "RESIDENT_ADMISSION_UNCONFIRMED" if with_probes and with_syslog else "RESIDENT_MR_RECOVERY_UNCONFIRMED"
                assert status["cycle"]["fault"] == expected_fault
                http("POST", ground + "start", 409, json=request)
                with monkeypatch.context() as unavailable:
                    def fail_journal_read():
                        raise OSError("fixture stop journal read temporarily unavailable")

                    unavailable.setattr(interrupted, "read_resident_plan_intent", fail_journal_read)
                    http("POST", ground + "stop", 202)
                assert interrupted.read_resident_plan_intent() == prior
                stopped = http("POST", ground + "stop")
                assert stopped["state"] == "DRAINED"
                assert interrupted.read_resident_plan_intent() is None
        events = [json.loads(path.read_bytes()) for path in sorted(control.glob("unattended-resident-plan-*.json"))]
        actions = ["START_PENDING", "ACTIVE"]
        if claim_failure == "after_publication":
            actions.append("RECOVERY_CLAIM")
        assert [event["action"] for event in events] == [*actions, "STOP_REQUESTED", "REVOKED"]
        assert events[-2]["previous_sha256"] == prior.record_sha256
        if with_mr:
            assert events[-2]["mr_cycle"] == events[-1]["mr_cycle"] == prior.mr_cycle
        native.persist_product_native_launch_closed(interrupted._selection, receipt, interrupted.launch_id)
        ticket.rename(control / f"product-native-launch-{interrupted.launch_id}-retired.json")
        reopened = runtime.ProductRuntimeAdmission(owned._selection, receipt, "c" * 32)
        consume(reopened, receipt)
        with open_product(reopened) as (_app, http):
            status = http("GET", ground + "status")
            assert status["cycle"]["rounds_started"] == 0 and status["owners"]["syslog"]["state"] == "NOT_STARTED"
            if with_syslog:
                original_item, original_bytes = syslog_runtime_history.read_enrolled_syslog_task_raw(reopened, int(first_task["task_id"]))
                assert original_item.session_id == int(first_task["session_id"])
                assert original_bytes == original_raw[leaf / "raw" / original_item.raw_locator]
            if with_mr:
                task_id, session_id, receipt_sha256, raw_locator = original_mr
                raw_bytes = http("GET", base + f"tasks/history/{task_id}/raw", raw_params={
                    "site_id": str(reopened.enrollment.site_id), "requested_launch_id": reopened.launch_id,
                    "session_id": str(session_id), "receipt_sha256": receipt_sha256,
                })
                assert raw_bytes == original_raw[leaf / "raw" / raw_locator]
        assert calls == original_calls and persisted_tasks() == original_tasks
        assert {path: path.read_bytes() for path in (leaf / "raw").rglob("*") if path.is_file()} == original_raw
        return

    assert calls == {"quick_ping": 1, "heartbeat": 1}

    def fail_before_active(action, **kwargs):
        if action == "ACTIVE":
            assert kwargs["prior"].action == "RECOVERY_CLAIM"
            raise OSError("interrupted before ACTIVE publication")
        return append(action, **kwargs)

    monkeypatch.setattr(interrupted, "append_resident_plan_event", fail_before_active)
    with open_product(interrupted) as (_app, http):
        _wait(lambda: http("GET", ground + "status")["cycle"]["state"] == "FAILED")
        assert http("GET", ground + "status")["cycle"]["fault"] == "RESIDENT_ADMISSION_UNCONFIRMED"
        claim = interrupted.read_resident_plan_intent()
        assert claim.action == "RECOVERY_CLAIM" and claim.launch_id == interrupted.launch_id
        assert (claim.source_id, claim.generation_id, claim.plan, claim.syslog_revision) == (
            original.source_id, original.generation_id, original.plan, original.syslog_revision,
        )
        receive(http, second)
        assert calls == {"quick_ping": 1, "heartbeat": 1}
    assert_synthetic_syslog_raw_hashes(leaf, (first, second), expected_runs=2)
    archived_raw = {path: path.read_bytes() for path in (leaf / "raw" / "syslog").rglob("*") if path.is_file()}
    assert archived_raw

    def assert_recovery_refused(admission, prior):
        with open_product(admission) as (_app, http):
            status = http("GET", ground + "status")
            assert status["cycle"]["rounds_started"] == 0 and status["owners"]["syslog"]["state"] == "NOT_STARTED"
            http("POST", ground + "start", 409, json=request)
            assert admission.read_resident_plan_intent() == prior
        assert calls == {"quick_ping": 1, "heartbeat": 1}

    native.persist_product_native_launch_closed(interrupted._selection, receipt, interrupted.launch_id)
    ticket.rename(control / f"product-native-launch-{interrupted.launch_id}-retired.json")
    closed = control / f"product-native-launch-{interrupted.launch_id}-closed.proof"
    refused = runtime.ProductRuntimeAdmission(owned._selection, receipt, "c" * 32)
    wrong_close = closed.rename(control / f"product-native-launch-{refused.launch_id}-closed.proof")
    try:
        assert_recovery_refused(refused, claim)
    finally:
        wrong_close.rename(closed)
    original_proof = closed.read_bytes()
    closed.write_bytes(native._canonical(dict(json.loads(original_proof), launch_id=refused.launch_id)))
    try:
        assert_recovery_refused(runtime.ProductRuntimeAdmission(owned._selection, receipt, "d" * 32), claim)
    finally:
        closed.write_bytes(original_proof)

    recovered = runtime.ProductRuntimeAdmission(owned._selection, receipt, "e" * 32)
    contender = runtime.ProductRuntimeAdmission(owned._selection, receipt, "f" * 32)
    append_recovered = recovered.append_resident_plan_event

    def compete_after_claim(action, **kwargs):
        event = append_recovered(action, **kwargs)
        if action == "RECOVERY_CLAIM":
            # The interrupted launch's proof cannot close this new claim.
            assert_recovery_refused(contender, event)
        return event

    monkeypatch.setattr(recovered, "append_resident_plan_event", compete_after_claim)
    with open_product(recovered) as (app, http):
        restored = recovered.read_resident_plan_intent()
        assert restored.action == "ACTIVE" and restored.launch_id == recovered.launch_id
        _wait(lambda: http("GET", ground + "status")["cycle"]["rounds_completed"] == 1)
        cycle = http("GET", ground + "status")["cycle"]
        assert cycle["state"] == "WAITING" and cycle["rounds_started"] == 1, cycle
        receive(http, third)
        http("POST", ground + "start", 409, json=request)
        _wait(lambda: app.state.probe_owned_shutdown() == "closed")
        http("POST", ground + "stop")
    assert calls == {"quick_ping": 2, "heartbeat": 2}
    assert recovered.read_resident_plan_intent() is None
    events = [json.loads(path.read_bytes()) for path in sorted(control.glob("unattended-resident-plan-*.json"))]
    assert [event["action"] for event in events] == [
        "START_PENDING", "ACTIVE", "RECOVERY_CLAIM", "RECOVERY_CLAIM", "ACTIVE", "STOP_REQUESTED", "REVOKED",
    ]
    assert events[3]["previous_sha256"] == claim.record_sha256
    assert all(path.read_bytes() == contents for path, contents in archived_raw.items())
    assert_synthetic_syslog_raw_hashes(leaf, (first, second, third), expected_runs=3)


@pytest.mark.parametrize("additive", [False, True])
@pytest.mark.parametrize("cancel_batch", [False, True])
def test_unattended_start_three_native_sources_share_only_current_launch_guard(monkeypatch, tmp_path, enrolled, additive, cancel_batch):
    """Same-device QP and direct HB use sequential finite slots; Syslog persists throughout.

    Socket ingress and SQLite are real; Windows handle/child mechanics use the
    established controlled fixture. A non-runtime caller stays excluded by
    the physical guard throughout the overlap.
    """
    from threading import Event, Lock
    from concurrent.futures import ThreadPoolExecutor
    from contextlib import closing
    from hashlib import sha256
    import json
    import sqlite3
    from netconsole.application.rail_transit import (
        v2_integer_persistent_collector_lease as collector,
        v2_persistent_heartbeat_desktop as adapter,
        v2_persistent_quick_ping_facts as qp_facts, v2_persistent_quick_ping_raw as qp_raw,
        v2_persistent_quick_ping_runner as qp_runner, v2_persistent_quick_ping_raw_provision as qp_provision,
        v2_persistent_quick_ping_native as qp_native,
    )
    from test_v2_product_heartbeat_approval import _Child
    from test_v2_persistent_heartbeat import _STAMP
    from test_v2_persistent_collector_lease import _RAW_TIME
    from netconsole.backend import electron_integer_quick_ping as qp_desktop

    config = SyslogListenerConfig("127.0.0.1", _port(), True, True)
    owned, leaf, control, pin, protected = runtime_site_fixture(
        monkeypatch, tmp_path, enrolled, additive=additive, writable_receipt=not additive,
        initial_syslog_config=config if additive else None,
    )
    primary = owned.enrollment.root / "8"
    primary_before = {path.name:path.read_bytes() for path in primary.glob("*.sqlite3")} if additive else {}
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "desktop")
    for module in (raw, history, segment, qp_facts, qp_raw, qp_runner, qp_provision):
        monkeypatch.setattr(module, "pin_persistent_windows_root", pin)
    for module in (raw, evidence, qp_raw, qp_provision):
        monkeypatch.setattr(module, "_write_marker_handle", lambda path, data: path.write_bytes(data))
    monkeypatch.setattr(segment, "_publish_approved_empty_pair", lambda *a, **kw: pair._publish_approved_empty_pair(
        *a, **kw, write_and_flush=lambda path, data: path.write_bytes(data)))
    monkeypatch.setattr(evidence, "_protected_profile", protected)

    monkeypatch.setattr(qp_desktop, "runtime_mode", lambda: qp_desktop.RuntimeMode.DESKTOP)
    monkeypatch.setattr(qp_native, "runtime_mode", lambda: qp_desktop.RuntimeMode.DESKTOP)
    qp_entered, release_qp = Event(), Event()
    entered_targets, entered_lock = set(), Lock()
    spawned = []
    class QuickChild:
        def __init__(self, target):
            self.target = target
        def records(self):
            for i in range(3):
                yield (json.dumps({"resp":{"host":self.target,"seq":i,"size":72,"rtt":.1}})+"\n").encode(), _RAW_TIME, 100
                if i == 0:
                    with entered_lock:
                        entered_targets.add(self.target)
                        if len(entered_targets)==2:
                            qp_entered.set()
                    assert release_qp.wait(12)
            yield (json.dumps({"summary":{"host":self.target,"xmt":3,"rcv":3,"loss":0}})+"\n").encode(), "2026-12-21T00:01:01.123+08:00", 100
        def request_stop(self):
            release_qp.set()
        def finish(self):
            return 0
    def spawn(target, count, elapsed):
        assert target in {"127.0.0.1","192.0.2.3"} and count == 4
        spawned.append(target)
        return QuickChild(target)
    monkeypatch.setattr(qp_native,"_spawn_desktop",spawn)

    entered, next_probe, second_probe = Event(), Event(), Event()

    def fping(**kwargs):
        kwargs["process_observer"](_Child())
        for seq in (1, 2):
            if seq == 2 and not next_probe.wait(5):
                raise AssertionError("concurrent listener did not submit its second message")
            kwargs["persist_timed_output"](
                f'{{"resp":{{"host":"127.0.0.1","seq":{seq},"rtt":12.25}}}}'.encode(),
                _RAW_TIME, kwargs["timeout_ms"],
            )
            (entered if seq == 1 else second_probe).set()
        assert kwargs["stop_event"].wait(15)
        return iter(())

    monkeypatch.setattr(adapter, "run_fping_v5_json", fping)
    token = "a"*32
    headers = {"x-netconsole-session": token}
    scope = {"site_id": str(owned.enrollment.site_id), "launch_id": owned.launch_id}
    chosen = {"device_id":"11", "address_id":"22"}
    url = "/api/v2/integer/"

    with catalog.open_v2_persistent_catalog(
        owned.enrollment, session_token=token, launch_id=owned.launch_id,
        runtime_admission=owned, live_static_enrollment=owned.live_static_enrollment,
    ) as app, TestClient(app) as client:
        assert client.post(url+"runtime/local-source",params=scope,headers=headers,json=chosen).status_code == 200
        original = client.get(url+"syslog/config",params=scope,headers=headers).json()["saved_listener"]
        revision = original["revision"]
        if not additive:
            settings = {**config.as_settings(), "expected_revision":revision}
            saved = client.put(url+"syslog/config",params=scope,headers=headers,json=settings)
            assert saved.status_code == 200, saved.text
            revision = saved.json()["saved_listener"]["revision"]
        physical_only = collector.ApprovedV2CollectorReservation(
            owned.enrollment, owned.pins.reservation.guard_file_id,
        )
        selection = {"quick_ping_targets":[chosen,{"device_id":"33","address_id":"23"}],
                     "heartbeat_target":chosen,"syslog":True,"syslog_revision":revision}
        endpoint = url+"unattended/start"
        assert client.post(endpoint,params=scope,json=selection).status_code == 401
        assert client.post(endpoint,params=scope,headers=headers,json=selection|{"quick_ping_targets":[chosen,chosen]}).status_code == 400
        assert client.post(endpoint,params=scope,headers=headers,json=selection|{"heartbeat_target":{"device_id":"11","address_id":"23"}}).status_code == 403
        assert client.post(endpoint,params=scope,headers=headers,json=selection|{"syslog_revision":"f"*64}).status_code == 409
        assert not spawned and not list(control.glob("*-allocated.proof"))
        assert client.get(url+"unattended/status",params=scope,headers=headers).json()["aggregate_start_available"]
        address = ("127.0.0.1", config.port)
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(client.post,endpoint,params=scope,headers=headers,json=selection)
            try:
                assert qp_entered.wait(5), "two independent QP owners did not overlap"
                # Direct Heartbeat targets the same device as one QP target,
                # so the native owner must not consume a second slot/device.
                assert not entered.is_set()
                status = client.get(url+"unattended/status",params=scope,headers=headers).json()
                assert status["owners"]["heartbeat"]["state"] == "READY"
                assert status["owners"]["syslog"]["state"] == "RUNNING"
                assert status["owners"]["quick_ping"]["state"] in {"RUNNING","BUSY"}
                batch_live = client.get(url+"quick-ping/batch/status",params=scope,headers=headers).json()
                assert sum(item["state"]=="RUNNING" for item in batch_live["items"]) == 2
                assert client.post(endpoint,params=scope,headers=headers,json=selection).status_code == 409
                with pytest.raises((PermissionError,OSError)):
                    with collector._reserve_persistent_v2_collector(physical_only):
                        pytest.fail("outside same-launch runtime unexpectedly acquired physical guard")
                with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as udp:
                    udp.sendto(b"<34>Dec 22 12:00:00 host concurrent-udp",address)
                with socket.create_connection(address,timeout=2) as tcp:
                    data = b"<34>Dec 22 12:00:00 host concurrent-tcp"
                    tcp.sendall(str(len(data)).encode()+b" "+data)
                def task_runs():
                    payload = client.get(url+"unattended/tasks",params=scope,headers=headers).json()
                    return {row["owner"]:row for row in payload["other_runs"]}
                _wait(lambda: client.get(url+"syslog/status",params=scope,headers=headers).json()["storage"]["sealed_records"] == 2)
                if cancel_batch:
                    first_stop=client.post(url+"unattended/stop",params=scope,headers=headers)
                    assert first_stop.status_code in {200,202}, first_stop.text
                    assert not entered.is_set()
                else:
                    release_qp.set()
                    assert entered.wait(5), "colliding Heartbeat was not admitted after QP completion"
                    assert client.get(url+"quick-ping/batch/status",params=scope,headers=headers).json()["status"]=="completed"
                    next_probe.set()
                    assert second_probe.wait(3)
                    assert client.get(url+"heartbeat/status",params=scope,headers=headers).json()["state"] == "RUNNING"
                    assert client.get(url+"syslog/status",params=scope,headers=headers).json()["state"] == "RUNNING"
            finally:
                next_probe.set()
                release_qp.set()
            started = future.result(timeout=10)
        assert started.status_code == 202, started.text
        outcomes={item["owner"]:item["status"] for item in started.json()["start_results"]}
        assert outcomes["syslog"]=="ACCEPTED"
        assert outcomes["heartbeat"]==("NOT_STARTED" if cancel_batch else "ACCEPTED")
        assert outcomes["quick_ping"] == ("PARTIAL" if cancel_batch else "ACCEPTED")
        assert set(spawned) == {"127.0.0.1","192.0.2.3"}
        completed = client.get(url+"quick-ping/batch/status",params=scope,headers=headers).json()
        assert completed["status"] == ("partial" if cancel_batch else "completed") and len(completed["items"]) == 2
        _wait(lambda: client.post(url+"unattended/stop",params=scope,headers=headers).status_code == 200)
        result = client.get(url+"unattended/status",params=scope,headers=headers).json()
        assert result["state"] == "DRAINED" and result["terminal_for_launch"]
        assert result["owners"]["heartbeat"]["drain"] == result["owners"]["syslog"]["drain"] == "DRAINED"
        if cancel_batch:
            # Native exit and verified Raw allowed both claimed tasks to be cancelled.
            assert completed["drain_unconfirmed"] is False
            assert result["owners"]["quick_ping"]["drain"] == "DRAINED"
            assert {(item["device_id"], item["address_id"]) for item in completed["items"]} == {(11, 22), (33, 23)}
            response = client.get(url+"unattended/tasks", params=scope, headers=headers)
            assert response.status_code == 200, response.text
            controls = response.json()["quick_ping_batch_tasks"]
            assert len(controls) == 2
            assert {(row["task_id"], row["session_id"]) for row in controls} == {
                (item["task_id"], item["session_id"]) for item in completed["items"]
            }
            assert all((row["operation"], row["state"], row["native_outcome"], row["individual_cancel_available"]) == (
                "QUICK_PING", "CANCELLED", "CANCELLED", False,
            ) for row in controls)
        # Confirm persisted Heartbeat and Syslog results independently of drain.
        runs = task_runs()
        hb_tasks, syslog_tasks = runs.get("heartbeat",{}).get("tasks",[]), runs["syslog"]["tasks"]
        assert sum(task["outcome"] == "OBSERVED" and task["fact_count"] == 1 for task in hb_tasks) == (0 if cancel_batch else 2)
        assert sum(task["fact_count"] for task in syslog_tasks) == 2 and all(task["outcome"] == "OBSERVED" for task in syslog_tasks)
        assert len({str(task["task_id"]) for task in hb_tasks + syslog_tasks}) == len(hb_tasks)+len(syslog_tasks)
        heartbeat_facts = client.get(url+"heartbeat/facts",params=scope,headers=headers)
        if cancel_batch:
            assert heartbeat_facts.status_code==409,heartbeat_facts.text
        else:
            assert heartbeat_facts.status_code == 200, heartbeat_facts.text
            assert heartbeat_facts.json()["count"] == 2
            assert {row["address_id"] for row in heartbeat_facts.json()["facts"]} == {22}
            combined_params={"site_id":scope["site_id"],"requested_launch_id":scope["launch_id"],
                "operation":"PROBE_COMBINED","from_at":"2026-12-20T16:01:00.000Z","before_at":"2026-12-20T16:01:02.000Z",
                "targets":json.dumps([["11","22","BACKUP"],["33","23","PRIMARY"]])}
            combined=client.get(url+"unattended/history/export",params=combined_params,headers=headers)
            assert combined.status_code==200,combined.text
            assert int(combined.headers["content-length"])==len(combined.content)
            doc=combined.json()
            assert doc["operations"]==["QUICK_PING","HEARTBEAT"] and doc["coverage_scope"]=="EXPLICIT_PROBE_TARGETS_ONLY"
            assert doc["summary"]=={"items":4,"facts":8,"complete_committed_range":True,"targets":[
                {"operation":"QUICK_PING","device_id":11,"address_id":22,"facts":3},
                {"operation":"QUICK_PING","device_id":33,"address_id":23,"facts":3},
                {"operation":"HEARTBEAT","device_id":11,"address_id":22,"facts":2},
                {"operation":"HEARTBEAT","device_id":33,"address_id":23,"facts":0}]}
            assert {item["task"]["operation"] for item in doc["items"]}=={"QUICK_PING","HEARTBEAT"}
            missing=client.get(url+"unattended/history/export",params={k:v for k,v in combined_params.items() if k!="targets"},headers=headers)
            assert missing.status_code==400 and "content-disposition" not in missing.headers
            raw_path=next((leaf/"raw"/"heartbeat").glob("run-*/1.raw"))
            original_bytes=raw_path.read_bytes()
            raw_path.write_bytes(original_bytes+b"corrupt")
            try:
                rejected=client.get(url+"unattended/history/export",params=combined_params,headers=headers)
                assert rejected.status_code>=400 and "content-disposition" not in rejected.headers
            finally:
                raw_path.write_bytes(original_bytes)
            assert client.get(url+"unattended/history/export",params=combined_params,headers=headers).content==combined.content
        for item in completed["items"]:
            prior = client.get(url+"quick-ping/batch/history",params=scope|{"task_id":item["task_id"],"session_id":item["session_id"]},headers=headers)
            if cancel_batch:
                assert item["state"] == "CANCELLED"
                assert item["reason"] == "OWNER_STOPPED"
                assert item["admission"] == "DURABLY_ADMITTED" and item["persisted_state"] == "CANCELLED"
                assert item["facts"] is None and item["raw_records"] == 4
                assert prior.status_code==403
            else:
                assert item["facts"]==3 and item["persisted_state"]=="COMPLETED"
                assert prior.status_code==200,prior.text
                assert len(prior.json()["facts"])==3
                ordinary=client.get(url+"quick-ping/history",params=scope|{"task_id":item["task_id"],"session_id":item["session_id"],
                    "received_from":"2026-12-20T16:01:00.000Z","received_before":"2026-12-20T16:01:02.000Z","limit":3},headers=headers)
                assert ordinary.status_code==200,ordinary.text
                dto=ordinary.json()
                assert len(dto["facts"])==3 and dto["evidence"]=="ENROLLED_TASKS_RAW_FACTS_RECONCILED"
                assert dto["source_id"]>0 and dto["generation_id"]>0
                assert dto["target"]["device_id"]==int(item["device_id"]) and dto["target"]["address_id"]==int(item["address_id"])
                other=next(row for row in completed["items"] if row["task_id"]!=item["task_id"])
                wrong=client.get(url+"quick-ping/history",params=scope|{"task_id":item["task_id"],"session_id":other["session_id"]},headers=headers)
                assert wrong.status_code in {403,503}

        # The terminal launch deliberately closes its live Syslog command
        # surface. Read the durable independent History instead of reopening
        # an owner just to get an in-memory view.
        from netconsole.backend import v2_product_runtime_syslog_history as replay
        monkeypatch.setattr(replay, "_protected_profile", protected)
        low, high = runtime_syslog_test_receive_bounds(leaf)
        syslog_facts = client.get(url+"history-index/syslog-facts",params={
            "site_id":scope["site_id"],"requested_launch_id":scope["launch_id"],
            "device_id":"11","address_id":"22","received_from_ns":str(low),
            "received_before_ns":str(high+1),"limit":2,
        },headers=headers)
        assert syslog_facts.status_code == 200, syslog_facts.text
        assert {row["transport"] for row in syslog_facts.json()["items"]} == {"TCP","UDP"}
        assert {row["device_id"] for row in syslog_facts.json()["items"]} == {11}
        assert client.post(url+"heartbeat/start",params=scope,headers=headers,json=chosen).status_code == 503
        with collector._reserve_persistent_v2_collector(physical_only) as quiescent:
            assert quiescent.active()
        assert len(list(control.glob("heartbeat-runtime-*-slot-*.proof"))) == (0 if cancel_batch else 2)
        assert len(list(control.glob("syslog-runtime-*-closed.proof"))) == 1
    if cancel_batch:
        with closing(sqlite3.connect((leaf/"tasks.sqlite3").as_uri()+"?mode=ro", uri=True)) as tasks, closing(
            sqlite3.connect((leaf/"history.sqlite3").as_uri()+"?mode=ro", uri=True),
        ) as persisted_history:
            for item in completed["items"]:
                identity = (int(item["task_id"]), int(item["session_id"]))
                assert tasks.execute(
                    "SELECT tasks.state FROM tasks JOIN sessions USING (task_id) WHERE task_id=? AND session_id=?",
                    identity,
                ).fetchall() == [("CANCELLED",)]
                assert persisted_history.execute(
                    "SELECT operation, outcome, fact_count, raw_locator FROM collection_history_index "
                    "WHERE task_id=? AND session_id=?", identity,
                ).fetchall() == [("QUICK_PING", "CANCELLED", None, None)]
                assert persisted_history.execute(
                    "SELECT COUNT(*) FROM quick_ping_facts WHERE task_id=? AND session_id=?", identity,
                ).fetchone() == (0,)
                assert persisted_history.execute(
                    "SELECT COUNT(*) FROM quick_ping_completion_evidence WHERE task_id=? AND session_id=?", identity,
                ).fetchone() == (0,)
                raw_run = leaf / "raw" / "quick_ping" / f"task-{identity[0]}-session-{identity[1]}"
                for sequence in range(1, item["raw_records"] + 1):
                    payload = (raw_run / f"{sequence}.raw").read_bytes()
                    receipt = json.loads((raw_run / f"{sequence}.receipt").read_bytes())
                    assert receipt["sequence"] == sequence and receipt["size"] == len(payload) > 0
                    assert receipt["raw_sha256"] == sha256(payload).hexdigest()
                    assert (receipt["admitted"]["task_id"], receipt["admitted"]["session_id"]) == identity
                    assert (receipt["target"]["device_id"], receipt["target"]["address_id"], receipt["target"]["role"]) == (
                        int(item["device_id"]), int(item["address_id"]), item["role"],
                    )
    assert len(list((leaf/"raw"/"heartbeat").glob("run-*/*.raw"))) == (0 if cancel_batch else 16)
    assert 1 <= len(list((leaf/"raw"/"syslog").glob("run-*/*.raw"))) <= 2
    if additive:
        assert {path.name:path.read_bytes() for path in primary.glob("*.sqlite3")} == primary_before


@pytest.mark.parametrize("disk_hold,multi_hb,cancel_multi,resume_after_hold,partial_resume,local_stop_mode", [(True,False,False,False,False,None),(False,False,False,False,False,None),(False,True,False,False,False,None),(False,True,True,False,False,None),(True,False,False,True,False,None),(True,False,False,True,True,None),(False,True,False,False,False,"owned"),(False,True,False,False,False,"independent"),(True,True,False,True,False,"resumed"),(True,True,False,False,False,"hold_exact"),(False,False,False,False,False,"syslog_bind_failure"),
    (False,False,False,False,False,"syslog_sole_listener_loss"),
    (False,False,False,False,False,"syslog_sole_listener_loss_during_round"),
    (False,False,False,False,False,"syslog_partial_listener_loss"),
    (False,False,False,False,False,"syslog_durability_failure"),
    (False,True,False,False,False,"cycle_worker_start_failure"),
])
def test_unattended_continues_real_windows_and_batches_then_respects_disk_hold(monkeypatch, tmp_path, enrolled, request, disk_hold,multi_hb,cancel_multi,resume_after_hold,partial_resume,local_stop_mode):
    """Two real native persisted rounds, one continuous Syslog socket owner."""
    import errno
    from contextlib import nullcontext
    import json
    from time import monotonic, sleep
    from threading import Barrier, Lock, Event
    from netconsole.application.rail_transit import (
        v2_integer_persistent_collector_lease as collector,
        v2_persistent_heartbeat_desktop as adapter,
        v2_persistent_quick_ping_facts as qp_facts, v2_persistent_quick_ping_raw as qp_raw,
        v2_persistent_quick_ping_runner as qp_runner, v2_persistent_quick_ping_raw_provision as qp_provision,
        v2_persistent_quick_ping_native as qp_native,
    )
    from netconsole.backend import electron_integer_quick_ping as qp_desktop
    from netconsole.backend import v2_product_runtime_admission as runtime
    from netconsole.backend import v2_product_runtime_syslog_history as syslog_replay
    from test_v2_product_heartbeat_approval import _Child
    from test_v2_persistent_heartbeat import _STAMP
    from test_v2_persistent_collector_lease import _RAW_TIME

    owned, leaf, control, pin, protected = runtime_site_fixture(monkeypatch,tmp_path,enrolled,writable_receipt=True)
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE","desktop")
    for module in (raw,history,segment,qp_facts,qp_raw,qp_runner,qp_provision):
        monkeypatch.setattr(module,"pin_persistent_windows_root",pin)
    for module in (raw,evidence,qp_raw,qp_provision):
        monkeypatch.setattr(module,"_write_marker_handle",lambda path,data:path.write_bytes(data))
    monkeypatch.setattr(segment,"_publish_approved_empty_pair",lambda *a,**kw:pair._publish_approved_empty_pair(
        *a,**kw,write_and_flush=lambda path,data:path.write_bytes(data)))
    monkeypatch.setattr(evidence,"_protected_profile",protected)
    monkeypatch.setattr(syslog_replay, "_protected_profile", protected)
    monkeypatch.setattr(qp_desktop,"runtime_mode",lambda:qp_desktop.RuntimeMode.DESKTOP)
    monkeypatch.setattr(qp_native,"runtime_mode",lambda:qp_desktop.RuntimeMode.DESKTOP)
    heartbeat_runs, ping_runs = [], []
    simultaneous=Barrier(2)
    active_devices=set()
    active_lock=Lock()
    entered_both=Event()
    during_round = local_stop_mode == "syslog_sole_listener_loss_during_round"
    ping_entered, ping_release = Event(), Event()
    persisted_hb=0
    def fping(**kwargs):
        nonlocal persisted_hb
        target=kwargs["target"]
        device=33 if target=="192.0.2.3" else 11
        with active_lock:
            assert device not in active_devices, "same device native Heartbeat overlap"
            active_devices.add(device)
            heartbeat_runs.append(target)
        try:
            kwargs["process_observer"](_Child())
            if multi_hb and target in {"192.0.2.1","192.0.2.3"}:
                simultaneous.wait(timeout=5)
            kwargs["persist_timed_output"](json.dumps({"resp":{"host":target,"seq":1,"rtt":4.25}}).encode(),_STAMP,kwargs["timeout_ms"])
            with active_lock:
                persisted_hb+=1
                if persisted_hb==2:entered_both.set()
            if cancel_multi:
                assert kwargs["stop_event"].wait(10)
            return iter(())
        finally:
            with active_lock:active_devices.remove(device)
    monkeypatch.setattr(adapter,"run_fping_v5_json",fping)
    class QuickChild:
        def __init__(self,target):self.target=target
        def records(self):
            for i in range(3):
                payload=({"timeout":{"host":self.target,"seq":i}} if i==(1 if self.target=="127.0.0.1" else 2) else
                         {"resp":{"host":self.target,"seq":i,"size":72,"rtt":.1}})
                yield (json.dumps(payload)+"\n").encode(),_RAW_TIME,100
            yield (json.dumps({"summary":{"host":self.target,"xmt":3,"rcv":2,"loss":33}})+"\n").encode(),"2026-12-21T00:01:01.123+08:00",100
        def request_stop(self):pass
        def finish(self):return 0
    def spawn(target,count,elapsed):
        ping_runs.append(target)
        if during_round:
            ping_entered.set()
            assert ping_release.wait(10)
        return QuickChild(target)
    monkeypatch.setattr(qp_native,"_spawn_desktop",spawn)
    pressure = False
    from netconsole.backend import v2_persistent_collection_admission as resources
    actual_disk = resources.catalog_disk_resource_status
    def disk(root):
        assert root == owned.enrollment.root
        return {"action":"HOLD_NEW_CAPTURE","reasons":["simulated headroom"],"free_bytes":0} if pressure else actual_disk(root)
    monkeypatch.setattr(resources,"catalog_disk_resource_status",disk)
    token="a"*32
    headers={"x-netconsole-session":token}
    scope={"site_id":str(owned.enrollment.site_id),"launch_id":owned.launch_id}
    chosen={"device_id":"11","address_id":"22"}
    url="/api/v2/integer/"
    sole_listener = local_stop_mode == "syslog_sole_listener_loss" or during_round
    listener_loss = sole_listener or local_stop_mode == "syslog_partial_listener_loss"
    durability_failure = local_stop_mode == "syslog_durability_failure"
    config=SyslogListenerConfig("127.0.0.1",_port(),not sole_listener,True)
    fault_payload=b"<34>Dec 22 12:00:00 host fixture-durability-failure"
    if listener_loss:
        from netconsole.services.ground_unattended import integer_syslog_ingress as ingress

        receive = ingress.receive_complete_udp_datagram

        def fail_one_receive(sock, limit):
            result = receive(sock, limit)
            if result[0] == fault_payload:
                raise OSError(errno.EIO, "fixture terminal UDP receive fault")
            return result

        monkeypatch.setattr(ingress, "receive_complete_udp_datagram", fail_one_receive)
    if durability_failure:
        persist = raw._PersistentSyslogRawRun.persist_batch

        def fail_one_persist(owner, envelopes):
            if any(envelope.payload == fault_payload for envelope in envelopes):
                raise OSError(errno.EIO, "fixture Raw write failure")
            return persist(owner, envelopes)

        monkeypatch.setattr(raw._PersistentSyslogRawRun, "persist_batch", fail_one_persist)
    syslog_bind_failure = local_stop_mode == "syslog_bind_failure"
    if partial_resume or syslog_bind_failure:
        occupied=socket.socket(socket.AF_INET,socket.SOCK_STREAM)
        occupied.bind(("127.0.0.1",config.port))
        occupied.listen()
        request.addfinalizer(occupied.close)
    if syslog_bind_failure:
        udp_occupied=socket.socket(socket.AF_INET,socket.SOCK_DGRAM)
        if hasattr(socket,"SO_EXCLUSIVEADDRUSE"):
            udp_occupied.setsockopt(socket.SOL_SOCKET,socket.SO_EXCLUSIVEADDRUSE,1)
        udp_occupied.bind(("127.0.0.1",config.port))
        request.addfinalizer(udp_occupied.close)
    expected_syslog="PARTIAL" if partial_resume else "RUNNING"
    completed=[]
    heartbeat_ids=[]
    expected_exit = pytest.raises(RuntimeError,match="^Syslog owner drain remains unconfirmed$") if syslog_bind_failure or durability_failure else nullcontext()
    with expected_exit as teardown_error, catalog.open_v2_persistent_catalog(owned.enrollment,session_token=token,launch_id=owned.launch_id,
        runtime_admission=owned,live_static_enrollment=owned.live_static_enrollment) as app, TestClient(app) as client:
        assert client.post(url+"runtime/local-source",params=scope,headers=headers,json=chosen).status_code==200
        original=client.get(url+"syslog/config",params=scope,headers=headers).json()["saved_listener"]
        saved=client.put(url+"syslog/config",params=scope,headers=headers,json={**config.as_settings(),"expected_revision":original["revision"]})
        assert saved.status_code==200
        external = collector.ApprovedV2CollectorReservation(owned.enrollment, owned.pins.reservation.guard_file_id)
        hb_targets=[{"device_id":"11","address_id":"21"},chosen,{"device_id":"33","address_id":"23"}]
        period = 3600 if (sole_listener and not during_round) or durability_failure else 2
        selection={"quick_ping_targets":[chosen,{"device_id":"33","address_id":"23"}],
                   **({"heartbeat_targets":hb_targets} if multi_hb else {"heartbeat_target":chosen}),
                   "syslog":True,"syslog_revision":saved.json()["saved_listener"]["revision"],"period_seconds":period}
        endpoint=url+"unattended/start"
        if local_stop_mode=="independent":
            assert client.post(url+"syslog/reopen",params=scope,headers=headers).status_code==200
            independent_marker,=control.glob("syslog-runtime-*-allocated.proof")
            independent_bytes=independent_marker.read_bytes()
        assert client.post(endpoint,params=scope,headers=headers,json=selection|{"period_seconds":0}).status_code==400
        if local_stop_mode == "cycle_worker_start_failure":
            from netconsole.backend import v2_persistent_unattended as unattended
            from netconsole.backend.v2_product_runtime_syslog import ProductRuntimeSyslog
            from test_v2_persistent_syslog_raw_run import assert_synthetic_syslog_raw_hashes

            class FailedContinuation(unattended.Thread):
                def start(self):
                    raise RuntimeError("fixture continuation worker unavailable")

            with monkeypatch.context() as startup:
                startup.setattr(unattended, "Thread", FailedContinuation)
                started = client.post(endpoint, params=scope, headers=headers, json=selection)
            assert started.status_code == 202, started.text
            failed = started.json()
            cycle = failed["cycle"]
            assert cycle["state"] == "FAILED" and cycle["fault"] == "WORKER_START_FAILED"
            assert not cycle["active"] and cycle["local_stop_available"] and cycle["syslog_ownership"] == "OWNED"
            assert not failed["aggregate_start_available"] and "ground_syslog_run" not in failed
            assert failed["aggregate_reserved_owners"] == ["quick_ping", "heartbeat"]

            generation = cycle["generation"]
            stop_url = url + "unattended/cycle/stop"

            def stop_cycle(selected_generation):
                return client.post(stop_url, params=scope, headers=headers, json={"generation": selected_generation})

            assert stop_cycle(generation + 1).status_code == 409
            assert client.post(endpoint, params=scope, headers=headers, json=selection).status_code == 409
            original = b"<34>Dec 22 12:00:00 host native-listener-after-cycle-worker-failure"
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
                udp.sendto(original, ("127.0.0.1", config.port))
            _wait(lambda: client.get(url + "syslog/status", params=scope, headers=headers).json()["traffic"]["UDP"]["raw_confirmed_records"] == 1)
            with monkeypatch.context() as blocked:
                blocked.setattr(ProductRuntimeSyslog, "stop", lambda self: False)
                pending = stop_cycle(generation)
                assert pending.status_code == 202 and pending.json()["cycle"]["local_stop_pending"]
                assert client.post(endpoint, params=scope, headers=headers, json=selection).status_code == 409
                assert not list(control.glob("syslog-runtime-*-closed.proof"))
            stopped = stop_cycle(generation)
            assert stopped.status_code == 200, stopped.text
            terminal = stopped.json()
            assert terminal["state"] == "OPEN" and terminal["cycle"]["state"] == "STOPPED"
            assert not terminal["cycle"]["local_stop_available"] and not terminal["aggregate_reserved_owners"]
            assert terminal["ground_syslog_run"]["state"] == "ARCHIVED"
            assert stop_cycle(generation + 1).status_code == 409
            assert len(list(control.glob("syslog-runtime-*-closed.proof"))) == 1
            assert_synthetic_syslog_raw_hashes(leaf, [original], expected_runs=1)
            return
        started=client.post(endpoint,params=scope,headers=headers,json=selection)
        assert started.status_code==202,started.text
        assert {row["owner"]:row["status"] for row in started.json()["start_results"]}=={
            "heartbeat":"QUEUED","quick_ping":"QUEUED","syslog":"UNCONFIRMED" if syslog_bind_failure else
            "RETAINED" if local_stop_mode=="independent" else "PARTIAL" if partial_resume else "ACCEPTED"}
        if syslog_bind_failure:
            cycle = None

            def read_finished_round():
                nonlocal cycle
                observed = client.get(url+"unattended/status",params=scope,headers=headers).json()["cycle"]
                if observed["state"] == "FAILED" and not observed["active"]:
                    cycle = observed
                return cycle is not None

            _wait(read_finished_round)
            assert cycle["state"]=="FAILED" and cycle["fault"]=="SYSLOG_CAPTURE_UNCONFIRMED"
            assert cycle["rounds_started"]==1 and cycle["rounds_completed"]==0
            assert {row["owner"]:row["status"] for row in cycle["last_results"]}=={
                "heartbeat":"PARTIAL","quick_ping":"COMPLETED"}
            assert client.get(url+"quick-ping/batch/status",params=scope,headers=headers).json()["status"]=="completed"
            assert client.get(url+"heartbeat/facts",params=scope,headers=headers).json()["count"]==1
            assert not list(control.glob("syslog-runtime-*-closed.proof"))
            return
        assert client.post(endpoint,params=scope,headers=headers,json=selection).status_code==409
        if cancel_multi:
            assert entered_both.wait(8)
            live=client.get(url+"unattended/status",params=scope,headers=headers).json()
            assert sum(row["state"]=="RUNNING" for row in live["heartbeat_batch"]["items"])==2
            with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as udp:
                udp.sendto(b"<34>Dec 22 12:00:00 host cancel-window",("127.0.0.1",config.port))
            first=client.post(url+"unattended/stop",params=scope,headers=headers)
            assert first.status_code in {200,202},first.text
            _wait(lambda:client.post(url+"unattended/stop",params=scope,headers=headers).status_code==200)
            terminal=client.get(url+"unattended/status",params=scope,headers=headers).json()
            assert terminal["state"]=="DRAINED" and not terminal["cycle"]["active"]
            rows=terminal["heartbeat_batch"]["items"]
            assert sum(row["observed"]==1 for row in rows)==2
            assert any(row["state"]=="NOT_STARTED" and row["run_id"] is None for row in rows)
            assert sorted(heartbeat_runs)==["192.0.2.1","192.0.2.3"]
            return
        def waiting_for(rounds, *, wait_for_syslog_snapshot=False):
            deadline=monotonic()+10
            while monotonic()<deadline:
                observed=client.get(url+"unattended/status",params=scope,headers=headers).json()
                cycle = observed["cycle"]
                if cycle["state"] == "WAITING" and cycle["rounds_completed"] == rounds:
                    # The continuation's listener check can briefly hold the Syslog status lock.
                    if not wait_for_syslog_snapshot or observed["owners"]["syslog"]["state"] != "BUSY":
                        return observed
                if cycle["state"] == "FAILED":
                    pytest.fail(str(cycle))
                sleep(.02)
            pytest.fail("expected real completed continuous round")

        if listener_loss or durability_failure:
            original=b"<34>Dec 22 12:00:00 host persisted-before-fault"

            def status():
                return client.get(url+"syslog/status",params=scope,headers=headers).json()

            try:
                if during_round:
                    assert ping_entered.wait(8)
                    first = None
                else:
                    first = waiting_for(1)
                marker, = control.glob("syslog-runtime-*-allocated.proof")
                with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as udp:
                    udp.sendto(original,("127.0.0.1",config.port))
                    _wait(lambda: status()["traffic"]["UDP"]["raw_confirmed_records"]==1)
                    udp.sendto(fault_payload,("127.0.0.1",config.port))
                expected_state = "UNAVAILABLE" if sole_listener or durability_failure else "PARTIAL"
                _wait(lambda: status()["state"] == expected_state)
            finally:
                ping_release.set()
            if durability_failure:
                assert status()["loss"]["failure_code"] == "DURABILITY_UNCONFIRMED"
            else:
                assert status()["udp_address"] is None and status()["receive_errors"] == {"UDP":errno.EIO}
            if expected_state == "PARTIAL":
                assert waiting_for(2)["owners"]["syslog"]["state"] == "PARTIAL"
                assert list(control.glob("syslog-runtime-*-allocated.proof")) == [marker]
                return

            def after_wait():
                observed=client.get(url+"unattended/status",params=scope,headers=headers).json()
                cycle=observed["cycle"]
                return observed if cycle["state"]=="FAILED" or cycle["rounds_started"]>1 else None

            _wait(after_wait)
            paused=after_wait()
            cycle=paused["cycle"]
            assert cycle["state"] == "FAILED" and cycle["fault"] == "SYSLOG_RUNTIME_UNCONFIRMED"
            assert cycle["rounds_started"] == 1 and cycle["rounds_completed"] == (0 if during_round else 1)
            if first is not None:
                assert cycle["last_results"] == first["cycle"]["last_results"]
            else:
                assert {row["owner"]:row["status"] for row in cycle["last_results"]} == {
                    "heartbeat":"PARTIAL","quick_ping":"COMPLETED"}
            assert list(control.glob("syslog-runtime-*-allocated.proof")) == [marker]
            assert not list(control.glob("syslog-runtime-*-closed.proof"))
            if sole_listener:
                exact=paused["ground_syslog_run"]
                stop_url=url+f"unattended/syslog-runs/{exact['run_id']}/stop"
                _wait(lambda:client.post(stop_url,params=scope|{"session_id":exact["session_id"]},headers=headers).status_code==200)
                from test_v2_persistent_syslog_raw_run import assert_synthetic_syslog_raw_hashes

                assert_synthetic_syslog_raw_hashes(leaf,[original],expected_runs=1)
            return
        for idx in (1,2):
            observed=waiting_for(idx)
            assert observed["cycle"]["rounds_started"]==idx and observed["cycle"]["active"]
            assert observed["owners"]["syslog"]["state"]==expected_syslog
            assert {row["owner"]:row["status"] for row in observed["cycle"]["last_results"]}=={"heartbeat":"PARTIAL","quick_ping":"COMPLETED"}
            batch=client.get(url+"quick-ping/batch/status",params=scope,headers=headers).json()
            assert batch["status"]=="completed" and len(batch["items"])==2
            completed.extend((item["task_id"],item["session_id"]) for item in batch["items"])
            if multi_hb:
                hb_items=observed["heartbeat_batch"]["items"]
                assert len(hb_items)==3 and observed["heartbeat_batch"]["complete_windows"]
                assert all(row["state"]=="PARTIAL" and row["observed"]==1 and row["unobserved"]==15 for row in hb_items)
                assert {row["role"] for row in hb_items}=={"PRIMARY","BACKUP"}
                heartbeat_ids.extend(row["run_id"] for row in hb_items)
            else:
                heartbeat=client.get(url+"heartbeat/facts",params=scope,headers=headers).json()
                assert heartbeat["count"]==1
                heartbeat_ids.append(heartbeat["run_id"])
            with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as udp:
                udp.sendto(f"<34>Dec 22 12:00:00 host round-{idx}".encode(),("127.0.0.1",config.port))
            with pytest.raises((PermissionError,OSError)):
                with collector._reserve_persistent_v2_collector(external):pytest.fail("Syslog rolling owner released guard between finite rounds")
        if local_stop_mode in {"owned","independent"}:
            # Actual two UDP originals, persisted during separate finite rounds.
            _wait(lambda:client.get(url+"syslog/status",params=scope,headers=headers).json()["traffic"]["UDP"]["raw_confirmed_records"]==2)
            native_status=client.get(url+"unattended/status",params=scope,headers=headers).json()
            generation=native_status["cycle"]["generation"]
            assert native_status["cycle"]["local_stop_available"]
            assert native_status["cycle"]["syslog_ownership"]==("OWNED" if local_stop_mode=="owned" else "RETAINED_INDEPENDENT")
            if local_stop_mode=="owned":
                tasks = client.get(url+"unattended/tasks",params=scope,headers=headers).json()
                ground_run, = (run for run in tasks["other_runs"] if run["owner"]=="syslog")
                assert client.post(url+"syslog/stop",params=scope,headers=headers).status_code==409
                assert client.post(url+"syslog/reopen",params=scope,headers=headers).status_code==409
                assert client.post(url+"syslog/config/restart",params=scope,headers=headers,
                    json={**config.as_settings(),"expected_revision":selection["syslog_revision"],"confirm_restart":True}).status_code==409
            if local_stop_mode=="owned":
                from netconsole.backend.v2_product_runtime_syslog import ProductRuntimeSyslog
                with monkeypatch.context() as blocked:
                    blocked.setattr(ProductRuntimeSyslog,"stop",lambda self:False)
                    pending=client.post(url+"unattended/cycle/stop",params=scope,headers=headers,json={"generation":generation})
                    assert pending.status_code==202 and pending.json()["cycle"]["local_stop_pending"]
                    assert "ground_syslog_run" not in pending.json()
                    assert client.post(endpoint,params=scope,headers=headers,json=selection).status_code==409
                    assert pending.json()["aggregate_reserved_owners"]
                    assert client.get(url+"syslog/status",params=scope,headers=headers).json()["state"]=="RUNNING"
                    assert not list(control.glob("syslog-runtime-*-closed.proof"))
            def local_drain():
                result=client.post(url+"unattended/cycle/stop",params=scope,headers=headers,json={"generation":generation})
                assert result.status_code in (200,202),result.text
                return result.status_code==200
            _wait(local_drain)
            terminal=client.get(url+"unattended/status",params=scope,headers=headers).json()
            assert terminal["state"]=="OPEN" and terminal["cycle"]["state"]=="STOPPED"
            assert not terminal["aggregate_reserved_owners"] and not terminal["cycle"]["local_stop_pending"]
            status=client.get(url+"syslog/status",params=scope,headers=headers).json()
            if local_stop_mode=="owned":
                assert status["state"]=="STOPPED"
                assert terminal["ground_syslog_run"]=={
                    "run_id":ground_run["run_id"],"session_id":ground_run["session_id"],"state":"ARCHIVED",
                }
                assert len(list(control.glob("syslog-runtime-*-closed.proof")))==1
            else:
                assert "ground_syslog_run" not in terminal
                assert status["state"]=="RUNNING"
                assert list(control.glob("syslog-runtime-*-allocated.proof"))==[independent_marker]
                assert independent_marker.read_bytes()==independent_bytes
                assert not list(control.glob("syslog-runtime-*-closed.proof"))
                with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as udp:
                    udp.sendto(b"<34>Dec 22 12:00:00 host independent-after-stop",("127.0.0.1",config.port))
                _wait(lambda:client.get(url+"syslog/status",params=scope,headers=headers).json()["traffic"]["UDP"]["raw_confirmed_records"]==3)
            _wait(lambda:client.post(url+"unattended/stop",params=scope,headers=headers).status_code==200)
            from test_v2_persistent_syslog_raw_run import assert_synthetic_syslog_raw_hashes
            expected=[b"<34>Dec 22 12:00:00 host round-1",b"<34>Dec 22 12:00:00 host round-2"]
            if local_stop_mode=="independent":expected.append(b"<34>Dec 22 12:00:00 host independent-after-stop")
            assert_synthetic_syslog_raw_hashes(leaf, expected, expected_runs=1)
            return
        if disk_hold:
            pressure=True
            _wait(lambda: client.get(url+"unattended/status",params=scope,headers=headers).json()["cycle"]["state"]=="FAILED")
            held=client.get(url+"unattended/status",params=scope,headers=headers).json()
            assert held["cycle"]["fault"]=="RESOURCE_HOLD" and held["cycle"]["rounds_completed"]==2
            assert held["owners"]["syslog"]["state"]==expected_syslog
            assert client.post(endpoint,params=scope,headers=headers,json=selection).status_code==503
            if local_stop_mode=="hold_exact":
                from netconsole.backend.v2_product_runtime_syslog import ProductRuntimeSyslog
                from test_v2_persistent_syslog_raw_run import assert_synthetic_syslog_raw_hashes

                current=held["ground_syslog_run"]
                assert current["state"]=="STOP_AVAILABLE" and held["state"]=="OPEN"
                assert not held["cycle"]["active"] and not held["terminal_for_launch"]
                marker,=control.glob("syslog-runtime-*-allocated.proof")
                marker_bytes=marker.read_bytes()
                _wait(lambda:client.get(url+"syslog/status",params=scope,headers=headers).json()["traffic"]["UDP"]["raw_confirmed_records"]==2)
                original=b"<34>Dec 22 12:00:00 host resource-hold-before-exact-stop"
                with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as udp:
                    udp.sendto(original,("127.0.0.1",config.port))
                _wait(lambda:client.get(url+"syslog/status",params=scope,headers=headers).json()["traffic"]["UDP"]["raw_confirmed_records"]==3)
                endpoint=url+f"unattended/syslog-runs/{current['run_id']}/stop"
                exact=scope|{"session_id":current["session_id"]}
                wrong=scope|{"session_id":str(int(current["session_id"])+1)}
                assert client.post(endpoint,params=wrong,headers=headers).status_code==403
                assert not list(control.glob("syslog-runtime-*-closed.proof"))
                with monkeypatch.context() as delayed:
                    delayed.setattr(ProductRuntimeSyslog,"stop",lambda self:False)
                    pending=client.post(endpoint,params=exact,headers=headers)
                    assert pending.status_code==202 and not pending.json()["archive_confirmed"]
                    outage=client.get(url+"unattended/status",params=scope,headers=headers).json()
                    assert outage["ground_syslog_run"]=={**current,"state":"UNCONFIRMED"}
                    assert outage["cycle"]["fault"]=="RESOURCE_HOLD"
                def exact_drain():
                    result=client.post(endpoint,params=exact,headers=headers)
                    assert result.status_code in (200,202),result.text
                    if result.status_code==200:
                        body=result.json()
                        assert body["archive_confirmed"] and body["drain"]=="DRAINED"
                        assert (body["run_id"],body["session_id"])==(current["run_id"],current["session_id"])
                    return result.status_code==200
                _wait(exact_drain)
                stopped=client.get(url+"unattended/status",params=scope,headers=headers).json()
                assert stopped["state"]=="OPEN" and not stopped["terminal_for_launch"]
                assert stopped["cycle"]["fault"]=="RESOURCE_HOLD" and stopped["cycle"]["rounds_completed"]==2
                assert stopped["ground_syslog_run"]=={**current,"state":"ARCHIVED"}
                assert stopped["owners"]["syslog"]["state"]=="STOPPED"
                assert list(control.glob("syslog-runtime-*-allocated.proof"))==[marker] and marker.read_bytes()==marker_bytes
                assert len(list(control.glob("syslog-runtime-*-closed.proof")))==1
                assert_synthetic_syslog_raw_hashes(leaf, (
                    b"<34>Dec 22 12:00:00 host round-1",b"<34>Dec 22 12:00:00 host round-2",original,
                ),expected_runs=1)
                return
            if resume_after_hold:
                # The existing listener keeps its native socket, allocation,
                # receipt order and originals while no new finite round starts.
                before,=control.glob("syslog-runtime-*-allocated.proof")
                marker_bytes=before.read_bytes()
                before_status=client.get(url+"syslog/status",params=scope,headers=headers).json()
                assert before_status["state"]==expected_syslog
                pressure=False
                assert client.post(endpoint,params=scope,headers=headers,json=selection|{"syslog_revision":"f"*64}).status_code==409
                assert client.post(endpoint,params=scope,headers=headers,json={"quick_ping_targets":[],"heartbeat_targets":[],"syslog":True,"syslog_revision":selection["syslog_revision"]}).status_code==409
                resumed=client.post(endpoint,params=scope,headers=headers,json=selection)
                assert resumed.status_code==202,resumed.text
                assert {row["owner"]:row["status"] for row in resumed.json()["start_results"]}=={
                    "heartbeat":"QUEUED","quick_ping":"QUEUED","syslog":"RETAINED_PARTIAL" if partial_resume else "RETAINED"}
                observed=waiting_for(1, wait_for_syslog_snapshot=True)
                assert observed["cycle"]["rounds_completed"]==1 and observed["owners"]["syslog"]["state"]==expected_syslog
                assert list(control.glob("syslog-runtime-*-allocated.proof"))==[before] and before.read_bytes()==marker_bytes
                after_status=client.get(url+"syslog/status",params=scope,headers=headers).json()
                assert after_status["tcp_address"]==before_status["tcp_address"] and after_status["udp_address"]==before_status["udp_address"]
                batch=client.get(url+"quick-ping/batch/status",params=scope,headers=headers).json()
                assert batch["status"]=="completed" and all((row["task_id"],row["session_id"]) not in completed for row in batch["items"])
                assert len(ping_runs)==6 and len(heartbeat_runs)==(9 if multi_hb else 3)
                resumed_message=b"<34>Dec 22 12:00:00 host resume-round"
                with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as udp:
                    udp.sendto(resumed_message,("127.0.0.1",config.port))
                _wait(lambda:client.get(url+"syslog/status",params=scope,headers=headers).json()["traffic"]["UDP"]["raw_confirmed_records"]==3)
                if local_stop_mode=="resumed":
                    assert observed["cycle"]["local_stop_available"] and observed["cycle"]["syslog_ownership"]=="OWNED"
                    generation=observed["cycle"]["generation"]
                    _wait(lambda:client.post(url+"unattended/cycle/stop",params=scope,headers=headers,json={"generation":generation}).status_code==200)
                    terminal=client.get(url+"unattended/status",params=scope,headers=headers).json()
                    assert terminal["state"]=="OPEN" and terminal["cycle"]["state"]=="STOPPED"
                    assert client.get(url+"syslog/status",params=scope,headers=headers).json()["state"]=="STOPPED"
                _wait(lambda:client.post(url+"unattended/stop",params=scope,headers=headers).status_code==200)
                terminal=client.get(url+"unattended/status",params=scope,headers=headers).json()
                assert terminal["state"]=="DRAINED" and not terminal["cycle"]["active"]
                assert len(list(control.glob("syslog-runtime-*-closed.proof")))==1
                from test_v2_persistent_syslog_raw_run import assert_synthetic_syslog_raw_hashes
                assert_synthetic_syslog_raw_hashes(leaf, (b"<34>Dec 22 12:00:00 host round-1", b"<34>Dec 22 12:00:00 host round-2", resumed_message), expected_runs=1)
                return
        else:
            assert client.get(url+"unattended/status",params=scope,headers=headers).json()["cycle"]["state"]=="WAITING"
        _wait(lambda: client.post(url+"unattended/stop",params=scope,headers=headers).status_code==200)
        terminal=client.get(url+"unattended/status",params=scope,headers=headers).json()
        assert terminal["state"]=="DRAINED" and not terminal["cycle"]["active"]
        assert terminal["cycle"]["rounds_completed"]==2
        if not disk_hold:
            assert terminal["cycle"]["state"]=="STOPPED" and terminal["cycle"]["rounds_started"]==2
        assert len(set(completed))==4 and len(set(heartbeat_ids))==(6 if multi_hb else 2)
        assert sorted(heartbeat_runs)==(sorted(["127.0.0.1","192.0.2.1","192.0.2.3"]*2) if multi_hb else ["127.0.0.1"]*2)
        assert sorted(ping_runs)==["127.0.0.1"]*2+["192.0.2.3"]*2
        with collector._reserve_persistent_v2_collector(external):pass
        assert len(list(control.glob("syslog-runtime-*-closed.proof")))==1
        # Read actual already-persisted Facts from both rounds through the
        # formal bounded realtime route, not a synthetic per-packet DTO.
        from netconsole.core.v2_history_index_scope import history_epoch_millis
        live_endpoint=url+"unattended/live-summary"
        now_ms=history_epoch_millis(_RAW_TIME)+6000
        monkeypatch.setattr(catalog,"time_ns",lambda:now_ms*1_000_000)
        params=scope|chosen|{"kind":"QUICK_PING","window_seconds":60}
        assert client.get(live_endpoint,params=params).status_code==401
        assert client.get(live_endpoint,params=params|{"address_id":"21"},headers=headers).status_code==403
        assert client.get(live_endpoint,params=params|{"site_id":"999"},headers=headers).status_code==409
        trend=client.get(live_endpoint,params=params,headers=headers)
        assert trend.status_code==200,trend.text
        summary=trend.json()
        assert summary["coverage"]=="COMMITTED_LOCAL_SOURCE_FACTS_ONLY" and summary["observed"]==6 and summary["lost"]==2
        assert len(summary["buckets"])==12 and summary["event_total"]==2
        has_samples=[bucket for bucket in summary["buckets"] if bucket["observed"]]
        assert len(has_samples)==1 and has_samples[0]["lost"]==2 and has_samples[0]["mean_rtt_ms"]==.1
        assert all(bucket["loss_percent"] is None and bucket["mean_rtt_ms"] is None for bucket in summary["buckets"] if not bucket["observed"])
        assert all(event["recovered_ms"] is not None and event["lost"]==1 for event in summary["events"])
        other=client.get(live_endpoint,params=scope|{"device_id":"33","address_id":"23","kind":"QUICK_PING","window_seconds":60},headers=headers)
        assert other.status_code==200 and other.json()["event_total"]==2
        assert all(event["recovered_ms"] is None for event in other.json()["events"])
        group_endpoint=url+"unattended/live-loss-groups"
        selection=scope|{"window_seconds":60}
        assert client.get(group_endpoint,params=selection).status_code==401
        result=client.get(group_endpoint,params=selection,headers=headers)
        assert result.status_code==200,result.text
        groups=result.json()
        assert groups["group_total"]==(3 if multi_hb else 2) and not groups["more_groups"]
        assert groups["end_ms"]==summary["end_ms"]
        source_groups={str(group["address_id"]):group for group in groups["groups"]}
        assert source_groups["22"]["address"]=="127.0.0.1" and source_groups["22"]["role"]=="BACKUP"
        sources={source["kind"]:source for source in source_groups["22"]["sources"]}
        assert sources["QUICK_PING"]["observed"]==6 and sources["QUICK_PING"]["lost"]==2
        assert sources["HEARTBEAT"]["status"]=="READY" and sources["HEARTBEAT"]["observed"]==0
        assert source_groups["23"]["sources"][0 if not multi_hb else 1]["status"]=="READY"
        assert client.get(group_endpoint,params=selection|{"anchor_end_ms":summary["end_ms"]-605000},headers=headers).status_code==400
        assert client.get(group_endpoint,params=selection|{"device_id":"99"},headers=headers).status_code==400

        second=client.get(live_endpoint,params=params|{"anchor_end_ms":summary["end_ms"],"event_page":2},headers=headers)
        assert second.status_code==200 and second.json()["events"]==[]
        assert client.get(live_endpoint,params=params|{"anchor_end_ms":summary["end_ms"]-605000},headers=headers).status_code==400
        now_ms=history_epoch_millis(_STAMP)+6000
        hb_trend=client.get(live_endpoint,params=scope|chosen|{"kind":"HEARTBEAT","window_seconds":60},headers=headers)
        assert hb_trend.status_code==200,hb_trend.text
        assert hb_trend.json()["observed"]==2 and hb_trend.json()["lost"]==0 and hb_trend.json()["role"]=="BACKUP"
        if multi_hb:
            primary=client.get(live_endpoint,params=scope|{"device_id":"11","address_id":"21","kind":"HEARTBEAT","window_seconds":60},headers=headers)
            assert primary.status_code==200 and primary.json()["observed"]==2 and primary.json()["role"]=="PRIMARY"
    if teardown_error is not None:
        # A drain error raised by Catalog teardown can mask a failed assertion.
        assert teardown_error.value.__context__ is None
        return
    # Cold read all four real previous native tasks from a fresh launch,
    # independently verifying commit receipts and the original raw pairs.
    pressure=False
    reopened=runtime.ProductRuntimeAdmission(owned._selection,owned._receipt,"b"*32)
    with catalog.open_v2_persistent_catalog(reopened.enrollment,session_token=token,launch_id=reopened.launch_id,
        runtime_admission=reopened,live_static_enrollment=reopened.live_static_enrollment) as app, TestClient(app) as client:
        for task,session in completed:
            history_result=client.get(url+"quick-ping/history",params=scope|{"launch_id":reopened.launch_id,
                "prior_launch_id":owned.launch_id,"task_id":task,"session_id":session,"limit":3},headers=headers)
            assert history_result.status_code==200,history_result.text
            assert len(history_result.json()["facts"])==3
        if multi_hb:
            for target in hb_targets:
                result=client.get(url+"unattended/history/export",params={
                    "site_id":scope["site_id"],"requested_launch_id":reopened.launch_id,"operation":"HEARTBEAT",
                    "from_at":"2026-01-01T04:00:00.000Z","before_at":"2026-01-01T04:00:01.000Z",
                    "role": "BACKUP" if target["address_id"] == "22" else "PRIMARY", **target,
                },headers=headers)
                assert result.status_code==200,result.text
                assert result.json()["summary"]=={"items":2,"facts":2,"complete_committed_range":True}


@pytest.mark.parametrize("interrupted_finish", [None, "before_commit", "after_commit", "blocked_until_retry"])
def test_runtime_syslog_failed_group_restart_keeps_uncertain_raw_and_reserves_new_identity(
    monkeypatch, tmp_path, enrolled, interrupted_finish,
):
    from contextlib import ExitStack, contextmanager

    from netconsole.backend import v2_product_runtime_syslog_history as replay
    from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission
    from netconsole.services.ground_unattended import integer_syslog_ingress
    from test_v2_persistent_syslog_raw_run import synthetic_syslog_admission_state, synthetic_syslog_task_rows

    owned, leaf, control, pin, protected = runtime_site_fixture(monkeypatch, tmp_path, enrolled, writable_receipt=True)
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE","desktop")
    monkeypatch.setattr(integer_syslog_ingress, "_GROUP_WAIT_SECONDS", .075)
    for module in (raw,history,segment):
        monkeypatch.setattr(module,"pin_persistent_windows_root",pin)
    for module in (raw,evidence):
        monkeypatch.setattr(module,"_write_marker_handle",lambda path,data:path.write_bytes(data))
    for module in (evidence,replay):
        monkeypatch.setattr(module,"_protected_profile",protected)
    fail_receipt = True
    same_launch_retry = interrupted_finish == "blocked_until_retry"
    block_terminal_write = same_launch_retry
    failed_admissions = []
    original_finish = raw.finish_collection_task

    def finish(site, admission, **kwargs):
        if kwargs["outcome"] != "FAILED":
            return original_finish(site, admission, **kwargs)
        assert site.active()
        failed_admissions.append((site, admission))
        if block_terminal_write:
            raise TimeoutError("injected terminal write timeout")
        if len(failed_admissions) == 1:
            if interrupted_finish == "before_commit":
                raise OSError("injected failed task interruption before commit")
            if interrupted_finish == "after_commit":
                original_finish(site, admission, **kwargs)
                raise OSError("injected failed task interruption after commit")
        return original_finish(site, admission, **kwargs)

    monkeypatch.setattr(raw, "finish_collection_task", finish)

    def write_flush(path,data):
        if fail_receipt and path.suffix == ".receipt":
            raise OSError("injected first run receipt interruption")
        path.write_bytes(data)
    monkeypatch.setattr(segment,"_publish_approved_empty_pair",lambda *a,**kw:
        pair._publish_approved_empty_pair(*a,**kw,write_and_flush=write_flush))
    token = "a"*32
    headers = {"x-netconsole-session":token}
    endpoint = "/api/v2/integer/syslog"
    scope = {"site_id":str(owned.enrollment.site_id),"launch_id":owned.launch_id}
    config = SyslogListenerConfig("127.0.0.1",_port(),True,True)

    @contextmanager
    def open_catalog(admitted, *, clean_exit):
        lifecycle = ExitStack()
        app = lifecycle.enter_context(catalog.open_v2_persistent_catalog(
            admitted.enrollment, session_token=token, launch_id=admitted.launch_id, runtime_admission=admitted,
            live_static_enrollment=admitted.live_static_enrollment,
        ))
        shutdown_error = None
        try:
            yield app
        finally:
            try:
                lifecycle.close()
            except RuntimeError as error:
                shutdown_error = str(error)
        assert shutdown_error == (None if clean_exit else "Syslog owner drain remains unconfirmed")

    def capture_new_run(client, admitted, old_admission):
        params = {"site_id": str(admitted.enrollment.site_id), "launch_id": admitted.launch_id}

        def status():
            return client.get(endpoint + "/status", params=params, headers=headers).json()

        if not status()["runtime_admission"]:
            assert client.post("/api/v2/integer/runtime/local-source", params=params, headers=headers,
                               json={"device_id": "11", "address_id": "22"}).status_code == 200
        with pytest.raises(PermissionError, match="not independently sealed"):
            replay.read_enrolled_syslog_task_raw(admitted, old_admission.task_id)
        started = client.post(endpoint + "/reopen", params=params, headers=headers)
        assert started.status_code == 200, started.text
        assert synthetic_syslog_admission_state(leaf) == (old_admission.task_id, old_admission.session_id, "FAILED")
        with socket.create_connection(("127.0.0.1", config.port), timeout=2) as tcp:
            tcp.sendall(b"9 new-first10 new-second")
        _wait(lambda: status()["storage"]["sealed_records"] == 2)
        stopped = client.post(endpoint + "/stop", params=params, headers=headers)
        assert stopped.status_code == 200, stopped.text
        assert stopped.json()["storage"]["closed"]
        committed = client.get(endpoint + "/readback", params=params, headers=headers).json()
        assert committed["count"] == 2 and {row["message"] for row in committed["readback"]} == {"new-first", "new-second"}

    with open_catalog(owned, clean_exit=same_launch_retry) as app, TestClient(app) as client:
        assert client.post("/api/v2/integer/runtime/local-source",params=scope,headers=headers,json={"device_id":"11","address_id":"22"}).status_code==200
        expected = client.get(endpoint+"/config",params=scope,headers=headers).json()["saved_listener"]["revision"]
        assert client.put(endpoint+"/config",params=scope,headers=headers,json={**config.as_settings(),"expected_revision":expected}).status_code==200
        assert client.post(endpoint+"/reopen",params=scope,headers=headers).status_code==200
        with socket.create_connection(("127.0.0.1",config.port),timeout=2) as tcp:
            tcp.sendall(b"3 old5 other")
        status = lambda: client.get(endpoint+"/status",params=scope,headers=headers).json()
        _wait(lambda: status()["loss"].get("failure_code") == "DURABILITY_UNCONFIRMED")
        assert status()["loss"]["unconfirmed_records"] == 2
        assert status()["resources_released"] is False
        assert client.post(endpoint+"/stop",params=scope,headers=headers).status_code==503
        if block_terminal_write:
            pending = status()
            assert pending["resources_released"] is False and not owned.collector_guard_drained
            assert all(pending[key] is None for key in ("address", "tcp_address", "udp_address"))
            assert client.post(endpoint+"/reopen",params=scope,headers=headers).status_code == 503
            assert len(list(control.glob("syslog-runtime-*-allocated.proof"))) == 1
            admission = failed_admissions[0][1]
            assert synthetic_syslog_admission_state(leaf) == (admission.task_id, admission.session_id, "RUNNING")
            assert runtime_syslog_finalization_rows(leaf) == ([], [])
            retries = len(failed_admissions)
            assert retries >= 3
            assert client.post(endpoint+"/stop",params=scope,headers=headers).status_code == 503
            assert len(failed_admissions) > retries and not owned.collector_guard_drained
            block_terminal_write = False
            assert client.post(endpoint+"/stop",params=scope,headers=headers).status_code == 503
            assert synthetic_syslog_admission_state(leaf) == (admission.task_id, admission.session_id, "FAILED")
            retries = len(failed_admissions)
            assert client.post(endpoint+"/stop",params=scope,headers=headers).status_code == 503
            assert len(failed_admissions) == retries
        assert owned.collector_guard_drained
        released = status()
        assert status()["storage"]["sealed_records"] == 0 and not status()["storage"]["closed"]
        assert client.get(endpoint+"/readback",params=scope,headers=headers).json()["count"] == 0
        assert released["runtime_owner"] and released["runtime_admission"]
        assert released["state"] == "UNAVAILABLE" and released["resources_released"] is True
        assert all(released[key] is None for key in ("address", "tcp_address", "udp_address"))
        assert released["loss"]["failure_code"] == "DURABILITY_UNCONFIRMED"
        old_run, = (leaf/"raw"/"syslog").glob("run-*")
        old_id = int(old_run.name.split("-")[1])
        original = {path.name:path.read_bytes() for path in old_run.iterdir()}
        assert set(original) == {"1.raw","1.receipt"} and original["1.receipt"] == b""
        assert b"oldother" in original["1.raw"]
        assert not list(control.glob("syslog-runtime-*-closed.proof"))
        assert not list(control.glob("syslog-runtime-*-1.proof"))
        original_site, original_admission = failed_admissions[0]
        assert synthetic_syslog_admission_state(leaf) == (
            original_admission.task_id, original_admission.session_id, "FAILED",
        )
        failed_task, = synthetic_syslog_task_rows(leaf, failed=True)
        assert failed_task == original_admission.task_id
        if not same_launch_retry:
            assert len(failed_admissions) == (1 if interrupted_finish is None else 2)
        assert all(pair == (original_site, original_admission) for pair in failed_admissions)
        assert runtime_syslog_finalization_rows(leaf) == ([], [("FAILED", None)])
        fail_receipt = False
        if same_launch_retry:
            capture_new_run(client, owned, original_admission)

    if not same_launch_retry:
        restarted = ProductRuntimeAdmission(owned._selection, owned._receipt, "b"*32)
        with open_catalog(restarted, clean_exit=True) as app, TestClient(app) as client:
            capture_new_run(client, restarted, original_admission)
    fresh_run, = set((leaf/"raw"/"syslog").glob("run-*"))-{old_run}
    assert int(fresh_run.name.split("-")[1])>old_id
    assert {path.name:path.read_bytes() for path in old_run.iterdir()} == original
    facts, terminal_rows = runtime_syslog_finalization_rows(leaf)
    assert len(facts) == 2
    assert terminal_rows[0] == ("FAILED", None)
    assert terminal_rows[1][0] == "OBSERVED"
    assert terminal_rows[1][1].startswith(f"syslog/run-{int(fresh_run.name.split('-')[1])}-session-")
    assert terminal_rows[1][1].endswith("/1.raw")
    fresh_binding, = control.glob("syslog-runtime-*-1.proof")
    binding = json.loads(fresh_binding.read_bytes())
    assert int(binding["task_id"]) > original_admission.task_id
    assert int(binding["task_session_id"]) > original_admission.session_id
    assert (fresh_run/"run.closed").exists()
    assert len(list(control.glob("syslog-runtime-*-allocated.proof"))) == 2
    assert len(list(control.glob("syslog-runtime-*-closed.proof"))) == 1


@pytest.mark.parametrize("failed_close_step", ["run_marker", "raw_only"])
def test_runtime_syslog_retries_original_task_after_healthy_stop_close_and_abort_fail(
    monkeypatch, tmp_path, enrolled, failed_close_step,  # noqa: F811
):
    from contextlib import ExitStack
    from hashlib import sha256

    from test_v2_persistent_syslog_raw_run import synthetic_syslog_admission_state, synthetic_syslog_task_state

    owned, leaf, control, pin, protected = runtime_site_fixture(monkeypatch, tmp_path, enrolled, writable_receipt=True)
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "desktop")
    for module in (raw, history, segment):
        monkeypatch.setattr(module, "pin_persistent_windows_root", pin)
    for module in (evidence, syslog_runtime_history):
        monkeypatch.setattr(module, "_protected_profile", protected)
    for module in (raw, evidence):
        monkeypatch.setattr(module, "_write_marker_handle", lambda path, data: path.write_bytes(data))
    monkeypatch.setattr(segment, "_publish_approved_empty_pair", lambda *args, **kwargs: pair._publish_approved_empty_pair(
        *args, **kwargs, write_and_flush=lambda path, data: path.write_bytes(data)))

    close_steps = []
    abort_attempts = []
    block_terminal_write = True
    original_finish = raw.finish_collection_task

    def write_marker(path, data):
        if path.name == "run.closed":
            close_steps.append("run_marker")
            if failed_close_step == "run_marker":
                raise OSError("injected run.closed write failure")
        path.write_bytes(data)

    def fail_raw_only(*_args, **_kwargs):
        close_steps.append("raw_only")
        raise OSError("injected RAW_ONLY failure before commit")

    def finish_collection_task(site, admission, **kwargs):
        if kwargs["outcome"] == "DRAIN_UNCONFIRMED":
            assert site.active()
            abort_attempts.append((site, admission))
            if block_terminal_write:
                raise TimeoutError("injected DRAIN_UNCONFIRMED write timeout")
        return original_finish(site, admission, **kwargs)

    token = "a" * 32
    scope = {"site_id": str(owned.enrollment.site_id), "launch_id": owned.launch_id}
    headers = {"x-netconsole-session": token}
    endpoint = "/api/v2/integer/syslog"
    config = SyslogListenerConfig("127.0.0.1", _port(), True, True)
    lifecycle = ExitStack()
    app = lifecycle.enter_context(catalog.open_v2_persistent_catalog(
        owned.enrollment, session_token=token, launch_id=owned.launch_id, runtime_admission=owned,
        live_static_enrollment=owned.live_static_enrollment,
    ))
    checked_recovery = False
    try:
        with TestClient(app) as client:
            def status():
                return client.get(endpoint + "/status", params=scope, headers=headers).json()

            source = client.post("/api/v2/integer/runtime/local-source", params=scope, headers=headers,
                                 json={"device_id": "11", "address_id": "22"})
            assert source.status_code == 200, source.text
            revision = status()["saved_listener"]["revision"]
            saved = client.put(endpoint + "/config", params=scope, headers=headers,
                               json={**config.as_settings(), "expected_revision": revision})
            assert saved.status_code == 200, saved.text
            started = client.post(endpoint + "/reopen", params=scope, headers=headers)
            assert started.status_code == 200, started.text
            with socket.create_connection(("127.0.0.1", config.port), timeout=2) as tcp:
                tcp.sendall(b"9 old-entry")
            _wait(lambda: status()["storage"]["sealed_records"] == 1)
            assert not status()["loss"].get("failure_code")
            task, session, state = synthetic_syslog_admission_state(leaf)
            assert state == "RUNNING"
            old_run, = (leaf / "raw" / "syslog").glob("run-*")
            bound_proof, = control.glob("syslog-runtime-*-1.proof")
            raw_file = old_run / "1.raw"
            receipt_file = old_run / "1.receipt"
            marker = old_run / "run.closed"
            retained = {path: path.read_bytes() for path in (raw_file, receipt_file, bound_proof)}
            assert b"old-entry" in retained[raw_file]
            binding = json.loads(retained[bound_proof])
            assert (int(binding["task_id"]), int(binding["task_session_id"])) == (task, session)

            with monkeypatch.context() as faults:
                faults.setattr(raw, "_write_marker_handle", write_marker)
                faults.setattr(raw, "finish_native_syslog_raw_batch", fail_raw_only)
                faults.setattr(raw, "finish_collection_task", finish_collection_task)
                for attempt in range(2):
                    previous = len(abort_attempts)
                    stopped = client.post(endpoint + "/stop", params=scope, headers=headers)
                    assert stopped.status_code == 503, stopped.text
                    pending = status()
                    assert pending["state"] == "UNAVAILABLE"
                    assert pending["resources_released"] is False
                    assert not owned.collector_guard_drained
                    assert all(pending[key] is None for key in ("address", "tcp_address", "udp_address"))
                    assert len(abort_attempts) > previous
                    if attempt == 0:
                        assert bool(marker.read_bytes()) == (failed_close_step == "raw_only")
                        retained[marker] = marker.read_bytes()
                    assert client.post(endpoint + "/reopen", params=scope, headers=headers).status_code == 503
                    assert len(list(control.glob("syslog-runtime-*-allocated.proof"))) == 1
                    assert synthetic_syslog_admission_state(leaf) == (task, session, "RUNNING")
                    assert runtime_syslog_finalization_rows(leaf) == ([], [])

                block_terminal_write = False
                assert client.post(endpoint + "/stop", params=scope, headers=headers).status_code == 503
                released = status()
                assert released["resources_released"] is True and owned.collector_guard_drained
                assert (released["state"], released["storage"]["closed"]) == ("UNAVAILABLE", False)
                assert synthetic_syslog_admission_state(leaf) == (task, session, "DRAIN_UNCONFIRMED")
                site, admission = abort_attempts[0]
                assert (admission.task_id, admission.session_id) == (task, session)
                assert all(current_site is site and current_admission == admission
                           for current_site, current_admission in abort_attempts)
                assert not site.active()
                locator = f"syslog/{old_run.name}/1.raw"
                with owned.hold_site() as (site, _, __):
                    item = syslog_runtime_history.read_collection_history_task(site, task)
                assert (item.session_id, item.outcome, item.fact_count, item.raw_locator, item.raw_receipt_sha256) == (
                    session, "DRAIN_UNCONFIRMED", 1, locator, sha256(retained[receipt_file]).hexdigest(),
                )
                assert runtime_syslog_finalization_rows(leaf) == ([], [("DRAIN_UNCONFIRMED", locator)])
                retries = len(abort_attempts)
                assert client.post(endpoint + "/stop", params=scope, headers=headers).status_code == 503
                assert len(abort_attempts) == retries
                assert close_steps == (["run_marker"] if failed_close_step == "run_marker" else ["run_marker", "raw_only"])
                assert not list(control.glob("syslog-runtime-*-closed.proof"))
                assert all(path.read_bytes() == contents for path, contents in retained.items())

            restarted = client.post(endpoint + "/reopen", params=scope, headers=headers)
            assert restarted.status_code == 200, restarted.text
            with socket.create_connection(("127.0.0.1", config.port), timeout=2) as tcp:
                tcp.sendall(b"9 new-entry")
            _wait(lambda: status()["storage"]["sealed_records"] == 1)
            fresh_proof, = set(control.glob("syslog-runtime-*-1.proof")) - {bound_proof}
            fresh_binding = json.loads(fresh_proof.read_bytes())
            assert int(fresh_binding["task_id"]) > task and int(fresh_binding["task_session_id"]) > session
            assert client.post(endpoint + "/stop", params=scope, headers=headers).status_code == 200
            assert synthetic_syslog_task_state(leaf, task) == "DRAIN_UNCONFIRMED"
            assert all(path.read_bytes() == contents for path, contents in retained.items())
            checked_recovery = True
    finally:
        try:
            lifecycle.close()
        except RuntimeError as error:
            # Preserve the original test failure if Catalog reports the same failed stop on teardown.
            if checked_recovery or str(error) != "Syslog owner drain remains unconfirmed":
                raise


@pytest.mark.parametrize("case",["complete","partial","damage","binding"])
def test_enrolled_restart_finalizes_only_verified_committed_syslog_facts(monkeypatch,tmp_path,enrolled,case):
    from netconsole.backend import v2_product_runtime_syslog_history as replay
    from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission
    from netconsole.application.rail_transit import v2_integer_syslog_desktop as desktop
    from netconsole.repositories import v2_persistent_syslog_facts as facts_repo

    owned,leaf,control,pin,protected=runtime_site_fixture(monkeypatch,tmp_path,enrolled,writable_receipt=True)
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE","desktop")
    for module in (raw,history,segment):
        monkeypatch.setattr(module,"pin_persistent_windows_root",pin)
    for module in (raw,evidence):
        monkeypatch.setattr(module,"_write_marker_handle",lambda path,data:path.write_bytes(data))
    for module in (evidence,replay):
        monkeypatch.setattr(module,"_protected_profile",protected)
    monkeypatch.setattr(segment,"_publish_approved_empty_pair",lambda *a,**kw:
        pair._publish_approved_empty_pair(*a,**kw,write_and_flush=lambda path,data:path.write_bytes(data)))
    def fail_promotion(*_a,**_kw):
        raise OSError("simulated exit after Facts publication and before terminal task")
    token="a"*32
    headers={"x-netconsole-session":token}
    endpoint="/api/v2/integer/syslog"
    scope={"site_id":str(owned.enrollment.site_id),"launch_id":owned.launch_id}
    config=SyslogListenerConfig("127.0.0.1",_port(),True,True)
    with monkeypatch.context() as persistent_failure, pytest.raises(
            RuntimeError,match="Syslog owner drain remains unconfirmed"), catalog.open_v2_persistent_catalog(
            owned.enrollment,session_token=token,launch_id=owned.launch_id,runtime_admission=owned,
            live_static_enrollment=owned.live_static_enrollment) as app,TestClient(app) as client:
        assert client.post("/api/v2/integer/runtime/local-source",params=scope,headers=headers,json={"device_id":"11","address_id":"22"}).status_code==200
        expected=client.get(endpoint+"/config",params=scope,headers=headers).json()["saved_listener"]["revision"]
        assert client.put(endpoint+"/config",params=scope,headers=headers,json={**config.as_settings(),"expected_revision":expected}).status_code==200
        assert client.post(endpoint+"/reopen",params=scope,headers=headers).status_code==200
        status=lambda:client.get(endpoint+"/status",params=scope,headers=headers).json()
        with socket.create_connection(("127.0.0.1",config.port),timeout=2) as tcp:
            tcp.sendall(b"9 preserved")
            _wait(lambda:status()["storage"]["sealed_records"]==1)
            if case=="partial":
                tcp.sendall(b"7 missing")
                _wait(lambda:status()["storage"]["sealed_records"]==2)
        with monkeypatch.context() as interruption:
            interruption.setattr(desktop._NativeRunHandoff,"_promote_collection_task",fail_promotion)
            interruption.setattr(desktop._NativeRunHandoff,"_promote_collection_group",fail_promotion)
            if case=="partial":
                # Reproduce an existing V2 pre-batch interrupted close: the
                # first exact segment committed, second never reached Facts.
                def prior_single_segment_interruption(approvals):
                    desktop.publish_closed_syslog_history(approvals[0])
                    raise OSError("fixture older V2 close interrupted between segment commits")
                interruption.setattr(desktop,"publish_closed_syslog_history_group",prior_single_segment_interruption)
            assert client.post(endpoint+"/stop",params=scope,headers=headers).status_code==503
            assert client.post(endpoint+"/stop",params=scope,headers=headers).status_code==503
            assert owned.collector_guard_drained
        # Keep the fault active through automatic shutdown so this fixture
        # reaches the cold path even when same-owner retry is available.
        persistent_failure.setattr(desktop._NativeRunHandoff,"_promote_collection_group",fail_promotion)
    old_run,=(leaf/"raw"/"syslog").glob("run-*")
    assert (old_run/"run.closed").exists()
    assert len(list(control.glob("syslog-runtime-*-closed.proof")))==1
    old_rows,before=runtime_syslog_finalization_rows(leaf)
    assert len(old_rows)==1 and all(row[0]=="RAW_ONLY" for row in before)
    if case=="damage":
        receipt=old_run/"1.receipt"
        receipt.write_bytes(receipt.read_bytes()+b"tamper")
    if case=="binding":
        proof,=control.glob("syslog-runtime-*-1.proof")
        image=json.loads(proof.read_bytes());image["task_session_id"]+=999
        proof.write_bytes(segment._canonical(image))
    original={path.name:path.read_bytes() for path in old_run.iterdir()}
    from hashlib import sha256
    from test_v2_persistent_syslog_raw_run import synthetic_syslog_task_rows
    tasks = synthetic_syslog_task_rows(leaf)
    assert len(tasks)==(2 if case=="partial" else 1)
    restarted=ProductRuntimeAdmission(owned._selection,owned._receipt,"b"*32)
    scope={"site_id":str(restarted.enrollment.site_id),"launch_id":restarted.launch_id}
    with catalog.open_v2_persistent_catalog(restarted.enrollment,session_token=token,launch_id=restarted.launch_id,
            runtime_admission=restarted,live_static_enrollment=restarted.live_static_enrollment) as app,TestClient(app) as client:
        status=lambda:client.get(endpoint+"/status",params=scope,headers=headers).json()
        if not status()["runtime_admission"]:
            assert client.post("/api/v2/integer/runtime/local-source",params=scope,headers=headers,json={"device_id":"11","address_id":"22"}).status_code==200
        # Before attempting any recovery/start, ordinary cold task read
        # exposes exact independently committed Raw-only bytes, including
        # the segment for which no Facts were ever published.
        with monkeypatch.context() as patch:
            patch.setattr(history,"_base_rows",lambda *_:pytest.fail("RAW_ONLY read attempted Facts reconstruction"))
            for task_id,locator in tasks:
                path=f"/api/v2/integer/tasks/history/{task_id}/raw"
                with restarted.hold_site() as (site,_,__):
                    selected=replay.read_collection_history_task(site,task_id)
                session,digest=selected.session_id,selected.raw_receipt_sha256
                select={"site_id":scope["site_id"],"requested_launch_id":scope["launch_id"],
                        "session_id":str(session),"receipt_sha256":digest}
                response=client.get(path,params=select,headers=headers)
                if case in {"damage","binding"}:
                    assert response.status_code==409 and "x-netconsole-raw-payload-sha256" not in response.headers
                    with pytest.raises((ValueError,PermissionError,OSError)):
                        replay.read_enrolled_syslog_task_raw(restarted,task_id)
                else:
                    item,payload=replay.read_enrolled_syslog_task_raw(restarted,task_id)
                    assert item.task_id==task_id and item.outcome=="RAW_ONLY"
                    assert payload==(leaf/"raw"/locator).read_bytes()
                    assert item.raw_receipt_sha256==sha256((leaf/"raw"/locator).with_suffix(".receipt").read_bytes()).hexdigest()
                    assert response.status_code==200 and response.content==payload
                    assert response.headers["content-type"]=="application/octet-stream"
                    assert response.headers["x-netconsole-raw-payload-sha256"]==sha256(payload).hexdigest()
                    assert response.headers["x-netconsole-raw-receipt-sha256"]==digest
                assert client.get(path,params=select).status_code==401
                assert client.get(path,params=select|{"session_id":str(session+999)},headers=headers).status_code==409
                assert client.get(path,params=select|{"receipt_sha256":"f"*64},headers=headers).status_code==409
                assert client.get(path,params=select|{"requested_launch_id":"c"*32},headers=headers).status_code==409
            assert runtime_syslog_finalization_rows(leaf)==(old_rows,before)
        if case not in {"damage","binding"}:
            close_proof,=control.glob("syslog-runtime-*-closed.proof")
            hidden=close_proof.with_suffix(".hidden")
            close_proof.rename(hidden)
            try:
                with pytest.raises((OSError,PermissionError,ValueError)):
                    replay.read_enrolled_syslog_task_raw(restarted,tasks[0][0])
            finally:hidden.rename(close_proof)
            raw_path=leaf/"raw"/tasks[-1][1]
            raw_bytes=raw_path.read_bytes()
            try:
                raw_path.write_bytes(raw_bytes+b"fixture tamper")
                with pytest.raises((OSError,PermissionError,ValueError)):
                    replay.read_enrolled_syslog_task_raw(restarted,tasks[-1][0])
            finally:raw_path.write_bytes(raw_bytes)
        with monkeypatch.context() as patch:
            # Recovery can never ask today's Static to infer old identity.
            patch.setattr(facts_repo,"_map_approved_static",lambda *_:pytest.fail("recovery remapped original Facts"))
            started=client.post(endpoint+"/reopen",params=scope,headers=headers)
            assert started.status_code==200,started.text
        expected_recovery={"complete":"RECOVERED","partial":"PARTIAL","damage":"UNCONFIRMED","binding":"UNCONFIRMED"}[case]
        assert started.json()["finalization_recovery"]["state"]==expected_recovery
        assert started.json()["finalization_recovery"]["promoted_segments"]==(0 if case in {"damage","binding"} else 1)
        recovered_rows,after=runtime_syslog_finalization_rows(leaf)
        assert recovered_rows==old_rows
        assert after==([("OBSERVED",before[0][1]),*before[1:]] if case not in {"damage","binding"} else before)
        if case not in {"damage","binding"}:
            item,payload=replay.read_enrolled_syslog_task_raw(restarted,tasks[0][0])
            assert item.outcome=="OBSERVED" and payload==(leaf/"raw"/tasks[0][1]).read_bytes()
        assert client.post(endpoint+"/stop",params=scope,headers=headers).status_code==200
    assert {path.name:path.read_bytes() for path in old_run.iterdir()}==original


@pytest.mark.parametrize("failure", [
    "earlier_group", "final_group", "after_commit", "aggregate_final_group", "aggregate_earlier_group",
    "aggregate_independent", "aggregate_independent_facts_after_commit", "aggregate_independent_facts_before_commit",
    "aggregate_independent_facts_after_commit_close_read_failure",
    "aggregate_independent_facts_after_commit_close_sharing_failure",
    "aggregate_independent_facts_before_commit_close_read_failure",
])
def test_runtime_syslog_retries_only_exact_final_group(monkeypatch, tmp_path, enrolled, failure):  # noqa: F811
    from contextlib import ExitStack, contextmanager

    from netconsole.application.rail_transit import v2_integer_syslog_desktop as desktop
    from netconsole.backend import v2_product_runtime_syslog_history as replay
    from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission

    owned, leaf, control, pin, protected = runtime_site_fixture(monkeypatch, tmp_path, enrolled, writable_receipt=True)
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "desktop")
    monkeypatch.setattr(desktop, "NATIVE_SYSLOG_FACTS_GROUP", 2)
    for module in (raw, history, segment):
        monkeypatch.setattr(module, "pin_persistent_windows_root", pin)
    for module in (raw, evidence):
        monkeypatch.setattr(module, "_write_marker_handle", lambda path, data: path.write_bytes(data))
    for module in (evidence, replay):
        monkeypatch.setattr(module, "_protected_profile", protected)
    monkeypatch.setattr(segment, "_publish_approved_empty_pair", lambda *a, **kw:
        pair._publish_approved_empty_pair(*a, **kw, write_and_flush=lambda path, data: path.write_bytes(data)))

    token = "a" * 32
    headers = {"x-netconsole-session": token}
    endpoint = "/api/v2/integer/syslog"
    scope = {"site_id": str(owned.enrollment.site_id), "launch_id": owned.launch_id}
    config = SyslogListenerConfig("127.0.0.1", _port(), True, True)
    fails_early = failure in {"earlier_group", "aggregate_earlier_group"}
    aggregate_recovery = failure.startswith("aggregate_")
    independent = failure.startswith("aggregate_independent")
    facts_interrupted = "_facts_" in failure
    facts_missing = "_facts_before_commit" in failure
    close_sharing_interrupted = failure.endswith("_close_sharing_failure")
    close_read_interrupted = close_sharing_interrupted or failure.endswith("_close_read_failure")
    close_read_failed = False
    last_publication_failed = False
    promote = desktop._NativeRunHandoff._promote_collection_group
    publish = desktop.publish_closed_syslog_history_group
    read_close = evidence.ProtectedSyslogSegmentEvidence.read_close

    def fail_promotion(owner, entries):
        current = entries[0][1].slot.segment_id
        if current != (1 if fails_early else 3):
            return promote(owner, entries)
        if failure == "after_commit":
            promote(owner, entries)
        raise OSError("injected collection group promotion failure")

    def fail_facts_publication(approvals):
        nonlocal last_publication_failed
        if approvals[0].slot.segment_id != 3:
            return publish(approvals)
        if not facts_missing:
            publish(approvals)
        last_publication_failed = True
        raise OSError("injected Facts publication failure")

    def fail_close_once(owner, **kwargs):
        nonlocal close_read_failed
        if last_publication_failed and not close_read_failed:
            close_read_failed = True
            if close_sharing_interrupted:
                error = PermissionError("injected Windows sharing violation")
                error.winerror = 32
                raise error
            raise OSError("injected transient retained close read failure")
        return read_close(owner, **kwargs)

    @contextmanager
    def open_catalog():
        lifecycle = ExitStack()
        app = lifecycle.enter_context(catalog.open_v2_persistent_catalog(
            owned.enrollment, session_token=token, launch_id=owned.launch_id, runtime_admission=owned,
            live_static_enrollment=owned.live_static_enrollment,
        ))
        shutdown_error = None
        try:
            yield app
        finally:
            try:
                lifecycle.close()
            except RuntimeError as error:
                shutdown_error = str(error)
        assert shutdown_error == ("Syslog owner drain remains unconfirmed" if fails_early or facts_missing else None)

    with open_catalog() as app, TestClient(app) as client:
        assert client.post("/api/v2/integer/runtime/local-source", params=scope, headers=headers,
                           json={"device_id": "11", "address_id": "22"}).status_code == 200
        revision = client.get(endpoint + "/config", params=scope, headers=headers).json()["saved_listener"]["revision"]
        saved = client.put(endpoint + "/config", params=scope, headers=headers,
                           json={**config.as_settings(), "expected_revision": revision})
        assert saved.status_code == 200
        aggregate_endpoint = "/api/v2/integer/unattended"
        if aggregate_recovery:
            selection = {"quick_ping_targets": [], "heartbeat_targets": [], "syslog": True,
                         "syslog_revision": saved.json()["saved_listener"]["revision"]}
            if independent:
                assert client.post(endpoint + "/reopen", params=scope, headers=headers).status_code == 200
                tasks = client.get(aggregate_endpoint + "/tasks", params=scope, headers=headers).json()
                run_info, = (run for run in tasks["other_runs"] if run["owner"] == "syslog")
                ground_run = {key: run_info[key] for key in ("run_id", "session_id")}
            else:
                started = client.post(aggregate_endpoint + "/start", params=scope, headers=headers, json=selection)
                assert started.status_code == 202, started.text
                ground_run = started.json()["ground_syslog_run"]
            retry_endpoint = aggregate_endpoint + f"/syslog-runs/{ground_run['run_id']}/stop"
            retry_scope = {**scope, "session_id": ground_run["session_id"]}
            first_stop_endpoint = aggregate_endpoint + "/stop"
        else:
            assert client.post(endpoint + "/reopen", params=scope, headers=headers).status_code == 200
            retry_endpoint = first_stop_endpoint = endpoint + "/stop"
            retry_scope = scope

        def sealed():
            return client.get(endpoint + "/status", params=scope, headers=headers).json()["storage"]["sealed_records"]

        with socket.create_connection(("127.0.0.1", config.port), timeout=2) as tcp:
            for count in range(1, 5):
                tcp.sendall(f"1 {count}".encode())
                _wait(lambda: sealed() == count)

        with monkeypatch.context() as interruption:
            if facts_interrupted:
                interruption.setattr(desktop, "publish_closed_syslog_history_group", fail_facts_publication)
                if close_read_interrupted:
                    interruption.setattr(evidence.ProtectedSyslogSegmentEvidence, "read_close", fail_close_once)
            else:
                interruption.setattr(desktop._NativeRunHandoff, "_promote_collection_group", fail_promotion)
            if aggregate_recovery and not facts_interrupted:
                # Another owner without drain proof must prevent a terminal retry receipt.
                with monkeypatch.context() as pending_owner:
                    pending_owner.setattr(catalog.ProductQuickPingBatch, "shutdown_drained", lambda _: False)
                    pending_stop = client.post(first_stop_endpoint, params=scope, headers=headers)
                    assert pending_stop.status_code == 202, pending_stop.text
                    assert "ground_syslog_terminal_recovery" not in pending_stop.json()
            failed_stop = client.post(first_stop_endpoint, params=scope, headers=headers)
            assert failed_stop.status_code == 503, failed_stop.text
            assert close_read_failed == close_read_interrupted
            if aggregate_recovery:
                assert failed_stop.json()["state"] == "DRAIN_FAILED" and failed_stop.json()["terminal_for_launch"]
                assert failed_stop.json()["owners"]["syslog"]["drain"] == "FINALIZATION_FAILED"
                if fails_early or (facts_missing and not close_read_interrupted):
                    assert "ground_syslog_terminal_recovery" not in failed_stop.json()
                else:
                    retry_receipt = {"run_id": ground_run["run_id"], "session_id": ground_run["session_id"],
                                     "state": "RETRY_AVAILABLE", "previous_drain": "FINALIZATION_FAILED"}
                    if independent:
                        retry_receipt["origin"] = "INDEPENDENT"
                        assert "ground_syslog_run" not in failed_stop.json()
                    assert failed_stop.json()["ground_syslog_terminal_recovery"] == retry_receipt
                    assert client.post(retry_endpoint, params={**retry_scope, "session_id": str(int(ground_run["session_id"]) + 1)},
                                       headers=headers).status_code == 403
                    assert client.post(retry_endpoint, params={**retry_scope, "launch_id": "b" * 32}, headers=headers).status_code == 409
        assert owned.collector_guard_drained
        run, = (leaf / "raw" / "syslog").glob("run-*")
        raw_before = {path.name: path.read_bytes() for path in run.iterdir()}
        old_rows, before = runtime_syslog_finalization_rows(leaf)
        if fails_early:
            assert len(old_rows) == 2 and [row[0] for row in before] == ["RAW_ONLY"] * 4
            assert client.post(retry_endpoint, params=retry_scope, headers=headers).status_code == 503
            assert runtime_syslog_finalization_rows(leaf) == (old_rows, before)
        elif facts_missing:
            assert len(old_rows) == 2 and [row[0] for row in before] == ["OBSERVED"] * 2 + ["RAW_ONLY"] * 2
            for _ in range(2):
                denied = client.post(retry_endpoint, params=retry_scope, headers=headers)
                assert denied.status_code == 503 and not denied.json()["archive_confirmed"], denied.text
            assert runtime_syslog_finalization_rows(leaf) == (old_rows, before)
        else:
            assert len(old_rows) == 4 and [row[0] for row in before] == (
                ["OBSERVED"] * 4 if failure == "after_commit" else ["OBSERVED"] * 2 + ["RAW_ONLY"] * 2
            )
            close_proof, = control.glob("syslog-runtime-*-closed.proof")
            segment_proof, = control.glob("syslog-runtime-*-4.proof")
            for proof in (close_proof, segment_proof):
                original = proof.read_bytes()
                try:
                    value = json.loads(original)
                    if proof == segment_proof:
                        value["task_session_id"] += 999
                    else:
                        value["chain_sha256"] = "f" * 64
                    proof.write_bytes(segment._canonical(value))
                    assert client.post(retry_endpoint, params=retry_scope, headers=headers).status_code == 503
                    assert runtime_syslog_finalization_rows(leaf) == (old_rows, before)
                    if aggregate_recovery:
                        assert client.post(first_stop_endpoint, params=scope, headers=headers).status_code == 503
                finally:
                    proof.write_bytes(original)
            response = client.post(retry_endpoint, params=retry_scope, headers=headers)
            assert response.status_code == 200, response.text
            if aggregate_recovery:
                assert response.json()["archive_confirmed"] and response.json()["drain"] == "DRAINED"
                assert (response.json()["run_id"], response.json()["session_id"]) == (ground_run["run_id"], ground_run["session_id"])
            else:
                assert response.json()["storage"]["closed"]
                readback = client.get(endpoint + "/readback", params=scope, headers=headers).json()
                assert readback["count"] == 4 and [row["message"] for row in readback["readback"]] == list("1234")
            rows, after = runtime_syslog_finalization_rows(leaf)
            assert rows == old_rows and [row[0] for row in after] == ["OBSERVED"] * 4
            assert after[:2] == before[:2]
            if failure == "after_commit":
                assert after == before
            assert client.post(retry_endpoint, params=retry_scope, headers=headers).status_code == 200
            assert runtime_syslog_finalization_rows(leaf) == (rows, after)
            if aggregate_recovery:
                for aggregate in (client.get(aggregate_endpoint + "/status", params=scope, headers=headers),
                                  client.post(first_stop_endpoint, params=scope, headers=headers)):
                    assert aggregate.status_code == 200, aggregate.text
                    assert aggregate.json()["state"] == "DRAINED" and aggregate.json()["terminal_for_launch"]
                    assert not aggregate.json()["aggregate_start_available"]
                    assert all(owner["drain"] == "DRAINED" for owner in aggregate.json()["owners"].values() if owner["configured"])
                    if independent:
                        assert "ground_syslog_run" not in aggregate.json()
                    else:
                        assert aggregate.json()["ground_syslog_run"] == {**ground_run, "state": "ARCHIVED"}
                    assert aggregate.json()["ground_syslog_terminal_recovery"] == {**retry_receipt, "state": "RECOVERED"}
                assert app.state.probe_owned_shutdown() == "closed"
                assert client.post(aggregate_endpoint + "/start", params=scope, headers=headers, json=selection).status_code == 409
                assert client.post(endpoint + "/reopen", params=scope, headers=headers).status_code == 503
        assert list((leaf / "raw" / "syslog").glob("run-*")) == [run]
        assert {path.name: path.read_bytes() for path in run.iterdir()} == raw_before

    if fails_early:
        restarted = ProductRuntimeAdmission(owned._selection, owned._receipt, "b" * 32)
        scope = {"site_id": str(restarted.enrollment.site_id), "launch_id": restarted.launch_id}
        with catalog.open_v2_persistent_catalog(
            restarted.enrollment, session_token=token, launch_id=restarted.launch_id, runtime_admission=restarted,
            live_static_enrollment=restarted.live_static_enrollment,
        ) as app, TestClient(app) as client:
            if not client.get(endpoint + "/status", params=scope, headers=headers).json()["runtime_admission"]:
                assert client.post("/api/v2/integer/runtime/local-source", params=scope, headers=headers,
                                   json={"device_id": "11", "address_id": "22"}).status_code == 200
            started = client.post(endpoint + "/reopen", params=scope, headers=headers)
            assert started.status_code == 200, started.text
            recovery = started.json()["finalization_recovery"]
            assert recovery["state"] == "PARTIAL" and recovery["promoted_segments"] == 2
            rows, after = runtime_syslog_finalization_rows(leaf)
            assert rows == old_rows and [row[0] for row in after] == ["OBSERVED"] * 2 + ["RAW_ONLY"] * 2
            assert client.post(endpoint + "/stop", params=scope, headers=headers).status_code == 200


def _insert_syslog_history_scope(leaf, *, run_id, session_id, stream_id):
    from contextlib import closing
    import sqlite3

    from netconsole.repositories.v2_persistent_syslog_facts import _INSERT

    with closing(sqlite3.connect(leaf / "history.sqlite3")) as db, db:
        db.execute(_INSERT, (
            session_id, stream_id, 1, run_id, 1, "UDP", "127.0.0.1", 5514,
            1, 1, "a" * 64, "b" * 64, "synthetic", "UNINTERPRETED", None,
            None, None, None, None, None, None, "UNMAPPED",
        ))


@pytest.mark.parametrize("highest_column", [None, "run_id", "session_id", "stream_id"])
def test_runtime_syslog_high_water_streams_all_reserved_native_names(monkeypatch,tmp_path,enrolled,highest_column):
    import os

    owned,leaf,control,pin,protected=runtime_site_fixture(monkeypatch,tmp_path,enrolled,writable_receipt=True)
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE","desktop")
    for module in (raw,history,segment):
        monkeypatch.setattr(module,"pin_persistent_windows_root",pin)
    for module in (raw,evidence):
        monkeypatch.setattr(module,"_write_marker_handle",lambda path,data:path.write_bytes(data))
    monkeypatch.setattr(evidence,"_protected_profile",protected)
    # Reserved names are conservative high-water evidence, even for an
    # interrupted allocation whose contents or Raw scope are incomplete.
    marker=control/f"syslog-runtime-site-{owned.enrollment.site_id}-run-9000-allocated.proof"
    marker.write_bytes(b"interrupted fixture allocation")
    parent=leaf/"raw"/"syslog"
    parent.mkdir(exist_ok=True)
    incomplete=parent/"run-6000-session-9500-stream-8000"
    incomplete.mkdir()
    (parent/"run-99999-session-1-stream-1-unrelated").mkdir()
    if highest_column is not None:
        original_scan = os.scandir
        committed = False

        def scan(path):
            nonlocal committed
            if path == parent and not committed:
                scope_ids = dict(run_id=9501, session_id=9501, stream_id=9501)
                scope_ids[highest_column] = 9700
                _insert_syslog_history_scope(leaf, **scope_ids)
                committed = True
            return original_scan(path)

        monkeypatch.setattr(os, "scandir", scan)
    token="a"*32;headers={"x-netconsole-session":token}
    endpoint="/api/v2/integer/syslog";scope={"site_id":str(owned.enrollment.site_id),"launch_id":owned.launch_id}
    config=SyslogListenerConfig("127.0.0.1",_port(),False,True)
    with catalog.open_v2_persistent_catalog(owned.enrollment,session_token=token,launch_id=owned.launch_id,
            runtime_admission=owned,live_static_enrollment=owned.live_static_enrollment) as app,TestClient(app) as client:
        assert client.post("/api/v2/integer/runtime/local-source",params=scope,headers=headers,json={"device_id":"11","address_id":"22"}).status_code==200
        rev=client.get(endpoint+"/config",params=scope,headers=headers).json()["saved_listener"]["revision"]
        assert client.put(endpoint+"/config",params=scope,headers=headers,json={**config.as_settings(),"expected_revision":rev}).status_code==200
        started=client.post(endpoint+"/reopen",params=scope,headers=headers)
        assert started.status_code==200,started.text
        expected_id = 9501 if highest_column is None else 9701
        assert (parent / f"run-{expected_id}-session-{expected_id}-stream-{expected_id}").is_dir()
        assert (control / f"syslog-runtime-site-{scope['site_id']}-run-{expected_id}-allocated.proof").is_file()
        assert client.post(endpoint+"/stop",params=scope,headers=headers).status_code==200
    assert marker.read_bytes()==b"interrupted fixture allocation" and incomplete.is_dir()


@pytest.mark.parametrize("collision_stage", ["after-allocation-proof", "after-raw-writer-open"])
def test_runtime_syslog_rechecks_history_after_choosing_new_scope(monkeypatch, tmp_path, enrolled, collision_stage):
    from contextlib import contextmanager

    from netconsole.application.rail_transit import v2_integer_syslog_desktop as desktop
    from netconsole.backend import v2_product_runtime_syslog as syslog_runtime
    from netconsole.services.ground_unattended import integer_syslog_ingress as ingress

    owned, leaf, control, pin, protected = runtime_site_fixture(monkeypatch, tmp_path, enrolled, writable_receipt=True)
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "desktop")
    for module in (raw, history, segment):
        monkeypatch.setattr(module, "pin_persistent_windows_root", pin)
    for module in (raw, evidence):
        monkeypatch.setattr(module, "_write_marker_handle", lambda path, data: path.write_bytes(data))
    monkeypatch.setattr(evidence, "_protected_profile", protected)

    insertions = []

    def insert(scope_id):
        _insert_syslog_history_scope(leaf, run_id=7, session_id=8, stream_id=scope_id)
        insertions.append(scope_id)

    def unexpected_bind(*args, **kwargs):
        pytest.fail("Syslog attempted to bind with an occupied History scope")

    token = "a" * 32
    headers = {"x-netconsole-session": token}
    scope = {"site_id": str(owned.enrollment.site_id), "launch_id": owned.launch_id}
    endpoint = "/api/v2/integer/syslog"
    config = SyslogListenerConfig("127.0.0.1", _port(), False, True)
    with catalog.open_v2_persistent_catalog(
        owned.enrollment, session_token=token, launch_id=owned.launch_id,
        runtime_admission=owned, live_static_enrollment=owned.live_static_enrollment,
    ) as app, TestClient(app) as client:
        local = client.post("/api/v2/integer/runtime/local-source", params=scope, headers=headers,
                            json={"device_id": "11", "address_id": "22"})
        assert local.status_code == 200, local.text
        saved = client.get(endpoint + "/config", params=scope, headers=headers)
        assert saved.status_code == 200, saved.text
        saved = client.put(endpoint + "/config", params=scope, headers=headers, json={
            **config.as_settings(), "expected_revision": saved.json()["saved_listener"]["revision"],
        })
        assert saved.status_code == 200, saved.text
        with monkeypatch.context() as fault:
            fault.setattr(ingress, "bind_syslog_listeners", unexpected_bind)
            write_proof = syslog_runtime._write_proof
            open_writer = desktop.open_persistent_syslog_raw_run

            def write_and_insert(root, path, record, forbidden):
                write_proof(root, path, record, forbidden)
                assert record["kind"] == "netconsole-v2-runtime-syslog-allocation"
                insert(int(record["run_id"]))

            @contextmanager
            def open_and_insert(approval):
                with open_writer(approval) as writer:
                    insert(approval.scope.run_id)
                    yield writer

            if collision_stage == "after-allocation-proof":
                fault.setattr(syslog_runtime, "_write_proof", write_and_insert)
            else:
                fault.setattr(desktop, "open_persistent_syslog_raw_run", open_and_insert)
            rejected = client.post(endpoint + "/reopen", params=scope, headers=headers)
            assert rejected.status_code == 503, rejected.text
        assert insertions == [1]
        allocated = control / f"syslog-runtime-site-{scope['site_id']}-run-1-allocated.proof"
        assert json.loads(allocated.read_bytes())["run_id"] == "1"
        reopened = client.post(endpoint + "/reopen", params=scope, headers=headers)
        assert reopened.status_code == 200, reopened.text
        assert (leaf / "raw" / "syslog" / "run-9-session-9-stream-9").is_dir()
        stopped = client.post(endpoint + "/stop", params=scope, headers=headers)
        assert stopped.status_code == 200 and stopped.json()["confirmed_facts"] == 0, stopped.text


def test_runtime_syslog_bounded_preview_retains_every_fact_for_cold_paging(monkeypatch,tmp_path,enrolled):
    from netconsole.backend import v2_product_runtime_syslog_history as replay
    from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission
    from netconsole.application.rail_transit import v2_integer_syslog_desktop as desktop
    from netconsole.services.local_network_services.syslog_facts_parser import _payload_fields

    # Scoped retained Python object-size sample, excluding allocator/RSS/OS cache.
    from dataclasses import fields, is_dataclass
    from sys import getsizeof
    owners=[]
    begin=desktop._NativeRunHandoff.begin
    def remember_owner(self):
        begin(self);owners.append(self)
    monkeypatch.setattr(desktop._NativeRunHandoff,"begin",remember_owner)
    def retained_size(*roots):
        seen=set()
        def visit(obj):
            if id(obj) in seen:return 0
            seen.add(id(obj));size=getsizeof(obj)
            if isinstance(obj,dict):return size+sum(visit(k)+visit(v) for k,v in obj.items())
            if isinstance(obj,(tuple,list,set,frozenset)):return size+sum(map(visit,obj))
            if is_dataclass(obj) and not isinstance(obj,type):
                return size+sum(visit(getattr(obj,f.name)) for f in fields(obj))
            return size
        return sum(map(visit,roots))
    owned,leaf,control,pin,protected=runtime_site_fixture(monkeypatch,tmp_path,enrolled,writable_receipt=True)
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE","desktop")
    for module in (raw,history,segment):
        monkeypatch.setattr(module,"pin_persistent_windows_root",pin)
    for module in (raw,evidence):
        monkeypatch.setattr(module,"_write_marker_handle",lambda path,data:path.write_bytes(data))
    for module in (evidence,replay):
        monkeypatch.setattr(module,"_protected_profile",protected)
    monkeypatch.setattr(segment,"_publish_approved_empty_pair",lambda *a,**kw:
        pair._publish_approved_empty_pair(*a,**kw,write_and_flush=lambda path,data:path.write_bytes(data)))
    token="a"*32
    headers={"x-netconsole-session":token}
    endpoint="/api/v2/integer/syslog"
    scope={"site_id":str(owned.enrollment.site_id),"launch_id":owned.launch_id}
    config=SyslogListenerConfig("127.0.0.1",_port(),False,True)
    amount=desktop._READBACK_PREVIEW_LIMIT+32
    payloads=[f"<34>Dec 22 12:00:00 host sample-{i}".encode() for i in range(amount)]
    messages=[_payload_fields(payload)["message"] for payload in payloads]
    with catalog.open_v2_persistent_catalog(owned.enrollment,session_token=token,launch_id=owned.launch_id,
            runtime_admission=owned,live_static_enrollment=owned.live_static_enrollment) as app,TestClient(app) as client:
        assert client.post("/api/v2/integer/runtime/local-source",params=scope,headers=headers,json={"device_id":"11","address_id":"22"}).status_code==200
        expected=client.get(endpoint+"/config",params=scope,headers=headers).json()["saved_listener"]["revision"]
        assert client.put(endpoint+"/config",params=scope,headers=headers,json={**config.as_settings(),"expected_revision":expected}).status_code==200
        assert client.post(endpoint+"/reopen",params=scope,headers=headers).status_code==200
        status=lambda:client.get(endpoint+"/status",params=scope,headers=headers).json()
        def current_tasks():
            response=client.get("/api/v2/integer/unattended/tasks",params=scope,headers=headers)
            assert response.status_code==200,response.text
            return next(run for run in response.json()["other_runs"] if run["owner"]=="syslog")
        first_ids=[]
        with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as udp:
            for i,payload in enumerate(payloads,1):
                udp.sendto(payload,("127.0.0.1",config.port))
                # One actual durable segment per send: emulate sparse long-running
                # capture rather than one burst coalesced into a handful of tasks.
                _wait(lambda:status()["storage"]["sealed_segments"]==i)
                if i in (1,128,129,amount):
                    preview=current_tasks()
                    assert preview["tasks_total_count"]==i
                    assert preview["tasks_has_more"]==(i>128)
                    assert len(preview["tasks"])==min(i,128)
                    assert all(row["state"]=="RUNNING" for row in preview["tasks"])
                    if i==128:first_ids=[row["task_id"] for row in preview["tasks"]]
                    if i==129:assert [row["task_id"] for row in preview["tasks"][:-1]]==first_ids[1:]
        _wait(lambda:status()["live_raw_preview"]["total_count"]==amount)
        live=status()["live_raw_preview"]
        assert live["coverage"]=="LATEST_CONFIRMED_RAW_PREVIEW" and live["has_more"]
        assert len(live["items"])==32
        assert [int(row["sequence"]) for row in live["items"]]==list(range(amount-31,amount+1))
        assert [row["text_preview"] for row in live["items"]]==[payload.decode() for payload in payloads[-32:]]
        assert status()["confirmed_facts"]==0
        writer=owners[0].writer
        print("SYSLOG_RETAINED_ACTIVE",retained_size(writer._collection_tasks,writer._collection_entries))
        del writer
        stopped=client.post(endpoint+"/stop",params=scope,headers=headers)
        assert stopped.status_code==200,stopped.text
        assert stopped.json()["confirmed_facts"]==amount
        print("SYSLOG_RETAINED_CLOSED",retained_size(owners[0]._collection_tasks,owners[0]._collection_entries))
        assert not owners[0]._collection_entries  # enrolled owner uses durable cold History instead
        assert len(owners[0].collection_tasks())==amount
        preview=current_tasks()
        assert preview["tasks_total_count"]==amount and preview["tasks_has_more"]
        assert len(preview["tasks"])==128 and all(row["outcome"]=="OBSERVED" for row in preview["tasks"])
        assert first_ids[0] not in [row["task_id"] for row in preview["tasks"]]
        # Hidden older tasks were not discarded: exact durable rows survive.
        all_facts,all_tasks=runtime_syslog_finalization_rows(leaf)
        assert len(all_facts)==len(all_tasks)==amount
        assert all(outcome=="OBSERVED" for outcome,_locator in all_tasks)
        data=client.get(endpoint+"/readback",params=scope,headers=headers).json()
        assert data["coverage"]=="LATEST_COMMITTED_PREVIEW" and data["has_more"]
        assert data["count"]==desktop._READBACK_PREVIEW_LIMIT and data["total_count"]==amount
        assert [row["message"] for row in data["readback"]]==messages[-desktop._READBACK_PREVIEW_LIMIT:]
        facts=client.get(endpoint+"/facts",params=scope,headers=headers).json()
        assert facts["facts"]==data["readback"] and facts["total_count"]==amount and facts["has_more"]
    reopened=ProductRuntimeAdmission(owned._selection,owned._receipt,"b"*32)
    low,high=runtime_syslog_test_receive_bounds(leaf)
    scope={"site_id":str(reopened.enrollment.site_id),"requested_launch_id":reopened.launch_id,
           "device_id":"11","address_id":"22","received_from_ns":str(low),
           "received_before_ns":str(high+1),"limit":32}
    with catalog.open_v2_persistent_catalog(reopened.enrollment,session_token=token,launch_id=reopened.launch_id,
            runtime_admission=reopened,live_static_enrollment=reopened.live_static_enrollment) as app,TestClient(app) as client:
        rows=[]
        cursor={}
        while True:
            page=client.get("/api/v2/integer/history-index/syslog-facts",params=scope|cursor,headers=headers)
            assert page.status_code==200,page.text
            body=page.json();rows.extend(body["items"])
            assert len(rows)<=amount
            if not body["has_more"]:break
            cursor={f"after_{key}":str(value) for key,value in body["next_cursor"].items()}
        assert [row["message"] for row in rows]==messages
        assert [int(row["sequence"]) for row in rows]==list(range(1,amount+1))


@pytest.mark.parametrize("missing", ["TCP", "UDP"])
def test_runtime_syslog_retries_only_missing_protocol_on_live_admitted_run(monkeypatch,tmp_path,enrolled,missing):
    owned,leaf,control,pin,protected=runtime_site_fixture(monkeypatch,tmp_path,enrolled,writable_receipt=True)
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE","desktop")
    for module in (raw,history,segment):
        monkeypatch.setattr(module,"pin_persistent_windows_root",pin)
    for module in (raw,evidence):
        monkeypatch.setattr(module,"_write_marker_handle",lambda path,data:path.write_bytes(data))
    monkeypatch.setattr(evidence,"_protected_profile",protected)
    monkeypatch.setattr(segment,"_publish_approved_empty_pair",lambda *a,**kw:
        pair._publish_approved_empty_pair(*a,**kw,write_and_flush=lambda path,data:path.write_bytes(data)))
    token="a"*32; headers={"x-netconsole-session":token}
    scope={"site_id":str(owned.enrollment.site_id),"launch_id":owned.launch_id}
    url="/api/v2/integer/syslog"
    port=_port()
    config=SyslogListenerConfig("127.0.0.1",port,True,True)
    address=("127.0.0.1",port)
    from contextlib import ExitStack
    with ExitStack() as sockets:
        obstacle=sockets.enter_context(socket.socket(socket.AF_INET,socket.SOCK_STREAM if missing=="TCP" else socket.SOCK_DGRAM))
        obstacle.bind(address)
        if missing=="TCP": obstacle.listen()
        with catalog.open_v2_persistent_catalog(owned.enrollment,session_token=token,launch_id=owned.launch_id,
                runtime_admission=owned,live_static_enrollment=owned.live_static_enrollment) as app,TestClient(app) as client:
            assert client.post("/api/v2/integer/runtime/local-source",params=scope,headers=headers,json={"device_id":"11","address_id":"22"}).status_code==200
            rev=client.get(url+"/config",params=scope,headers=headers).json()["saved_listener"]["revision"]
            assert client.put(url+"/config",params=scope,headers=headers,json={**config.as_settings(),"expected_revision":rev}).status_code==200
            started=client.post(url+"/reopen",params=scope,headers=headers)
            assert started.status_code==200,started.text
            state=started.json()
            assert state["state"]=="PARTIAL" and set(state["bind_errors"])=={missing}
            assert state[missing.lower()+"_address"] is None
            parent=leaf/"raw"/"syslog"
            directories=set(parent.glob("run-*"))
            assert len(directories)==1
            healthy=sockets.enter_context(socket.socket(socket.AF_INET,socket.SOCK_DGRAM) if missing=="TCP" else socket.create_connection(address,timeout=2))
            def send(peer,payload,transport):
                if transport=="TCP": peer.sendall(str(len(payload)).encode()+b" "+payload)
                else: peer.sendto(payload,address)
            healthy_protocol="UDP" if missing=="TCP" else "TCP"
            status=lambda:client.get(url+"/status",params=scope,headers=headers).json()
            send(healthy,b"<34>Dec 22 12:00:00 host before",healthy_protocol)
            _wait(lambda:status()["traffic"][healthy_protocol]["raw_confirmed_records"]==1)
            assert status()["storage"]["sealed_records"]==1
            assert client.post(url+"/retry-missing",params=scope|{"port":"514"},headers=headers).status_code==400
            blocked=client.post(url+"/retry-missing",params=scope,headers=headers).json()
            assert blocked["recovered"] is False and blocked["state"]=="PARTIAL" and set(blocked["bind_errors"])=={missing}
            obstacle.close()
            from netconsole.backend import v2_persistent_collection_admission as resources
            for action in ("STOP_CAPTURE", "HOLD_NEW_CAPTURE"):
                with monkeypatch.context() as resource_hold:
                    resource_hold.setattr(resources, "catalog_disk_resource_status", lambda _, policy=action: {"action": policy})
                    rejected = client.post(url+"/retry-missing", params=scope, headers=headers)
                    assert rejected.status_code == 409, rejected.text
                    current = status()
                    assert current["state"] == "PARTIAL"
                    assert current[missing.lower()+"_address"] is None
                    assert current[healthy_protocol.lower()+"_address"] == {"host": address[0], "port": port}
                    assert current["storage"]["sealed_records"] == 1
                    assert set(parent.glob("run-*")) == directories
            retried=client.post(url+"/retry-missing",params=scope,headers=headers)
            assert retried.status_code==200,retried.text
            state=retried.json()
            assert state["state"]=="RUNNING" and state["recovered"] is True and state["bind_errors"]=={}
            assert state["tcp_address"]==state["udp_address"]=={"host":address[0],"port":port}
            assert state["traffic"][healthy_protocol]["raw_confirmed_records"]==1
            assert state["traffic"][missing]["received_records"]==0
            assert set(parent.glob("run-*"))==directories
            assert client.post(url+"/retry-missing",params=scope,headers=headers).status_code==409
            with socket.create_connection(address,timeout=2) as malformed:
                malformed.sendall(b"10 abc")
                malformed.shutdown(socket.SHUT_WR)
                _wait(lambda:status()["loss"]["tcp_framing_rejections"]==1)
                assert status()["loss"]["tcp_truncated_octet_frames"]==1
                assert status()["storage"]["sealed_records"]==1
            # The original TCP connection in UDP-failure case, or the same
            # healthy UDP socket in TCP-failure case, remains usable.
            send(healthy,b"<34>Dec 22 12:00:00 host after",healthy_protocol)
            restored=sockets.enter_context(socket.create_connection(address,timeout=2) if missing=="TCP" else socket.socket(socket.AF_INET,socket.SOCK_DGRAM))
            send(restored,b"<34>Dec 22 12:00:00 host recovered",missing)
            _wait(lambda:status()["storage"]["sealed_records"]==3)
            stopped=client.post(url+"/stop",params=scope,headers=headers)
            assert stopped.status_code==200,stopped.text
            assert stopped.json()["storage"]["closed"] and stopped.json()["confirmed_facts"]==3
            assert stopped.json()["loss"]["tcp_framing_rejections"]==1
            traffic=stopped.json()["traffic"]
            assert traffic[healthy_protocol]["received_records"]==traffic[healthy_protocol]["raw_confirmed_records"]==2
            assert traffic[missing]["received_records"]==traffic[missing]["raw_confirmed_records"]==1
            assert traffic["TCP"]["accepted_connections"]==2 and traffic["TCP"]["active_connections"]==0
            assert client.post(url+"/retry-missing",params=scope,headers=headers).status_code==409
            assert set(parent.glob("run-*"))==directories
            readback=client.get(url+"/readback",params=scope,headers=headers).json()["readback"]
            assert sorted((row["message"],row["transport"]) for row in readback)==sorted([
                ("before",healthy_protocol),("after",healthy_protocol),("recovered",missing)])


@pytest.mark.parametrize("case", ["success","save-failure","shutdown","start-blocked","partial"])
def test_live_syslog_reconfigure_explicit_drain_commit_restart(monkeypatch,tmp_path,enrolled,case):
    from netconsole.backend.v2_product_runtime_syslog import ProductRuntimeSyslog
    from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission
    from netconsole.backend import v2_product_runtime_syslog_history as replay
    from netconsole.application.rail_transit import v2_integer_syslog_desktop as desktop
    owned,leaf,control,pin,protected=runtime_site_fixture(monkeypatch,tmp_path,enrolled,writable_receipt=True)
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE","desktop")
    for module in (raw,history,segment):
        monkeypatch.setattr(module,"pin_persistent_windows_root",pin)
    for module in (raw,evidence):
        monkeypatch.setattr(module,"_write_marker_handle",lambda path,data:path.write_bytes(data))
    for module in (evidence,replay):
        monkeypatch.setattr(module,"_protected_profile",protected)
    monkeypatch.setattr(segment,"_publish_approved_empty_pair",lambda *a,**kw:
        pair._publish_approved_empty_pair(*a,**kw,write_and_flush=lambda path,data:path.write_bytes(data)))
    token="a"*32;headers={"x-netconsole-session":token}
    scope={"site_id":str(owned.enrollment.site_id),"launch_id":owned.launch_id}
    url="/api/v2/integer/syslog"
    old=SyslogListenerConfig("127.0.0.1",_port(),True,True)
    new=SyslogListenerConfig("127.0.0.1",_port(),True,True)
    assert new.port!=old.port
    parent=leaf/"raw"/"syslog"
    def send(config,prefix):
        with socket.create_connection(("127.0.0.1",config.port),timeout=2) as tcp,socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as udp:
            message=f"<34>Dec 22 12:00:00 host {prefix} TCP".encode()
            tcp.sendall(str(len(message)).encode()+b" "+message)
            udp.sendto(f"<34>Dec 22 12:00:00 host {prefix} UDP".encode(),("127.0.0.1",config.port))
    with catalog.open_v2_persistent_catalog(owned.enrollment,session_token=token,launch_id=owned.launch_id,
            runtime_admission=owned,live_static_enrollment=owned.live_static_enrollment) as app,TestClient(app) as client:
        assert client.post("/api/v2/integer/runtime/local-source",params=scope,headers=headers,json={"device_id":"11","address_id":"22"}).status_code==200
        rev=client.get(url+"/config",params=scope,headers=headers).json()["saved_listener"]["revision"]
        old_saved=client.put(url+"/config",params=scope,headers=headers,json={**old.as_settings(),"expected_revision":rev}).json()["saved_listener"]
        assert client.post(url+"/reopen",params=scope,headers=headers).status_code==200
        send(old,"old")
        status=lambda:client.get(url+"/status",params=scope,headers=headers).json()
        _wait(lambda:status()["storage"]["sealed_records"]==2)
        (old_dir,)=list(parent.glob("run-*"))
        payload={**new.as_settings(),"expected_revision":old_saved["revision"],"confirm_restart":True}
        restart=lambda body:client.post(url+"/config/restart",params=scope,headers=headers,json=body)
        assert restart({**payload,"confirm_restart":False}).status_code==400
        assert restart({**payload,"expected_revision":"f"*64}).status_code==409
        assert status()["state"]=="RUNNING" and not (old_dir/"run.closed").exists()
        # The existing drain call must positively confirm before any mutation.
        with monkeypatch.context() as delayed:
            delayed.setattr(desktop.IntegerSyslogIngress,"stop",lambda *a,**kw:False)
            refused=restart(payload)
            assert refused.status_code==200,refused.text
            assert refused.json()["restart_stage"]=="DRAIN_UNCONFIRMED"
            assert refused.json()["saved_listener"]==old_saved
            assert set(parent.glob("run-*"))=={old_dir} and not (old_dir/"run.closed").exists()
        if case=="save-failure":
            with monkeypatch.context() as fault:
                def fail_save(*a,**kw): raise OSError("fixture save failure")
                fault.setattr(ProductRuntimeSyslog,"save_config",fail_save)
                result=restart(payload)
            assert result.status_code==200,result.text
            assert result.json()["restart_stage"]=="SAVE_UNCONFIRMED"
            assert result.json()["saved_listener"]==old_saved
            assert result.json()["state"]=="STOPPED"
        elif case=="shutdown":
            from threading import Event,Thread
            stop=ProductRuntimeSyslog.stop
            drained,shutdown_sent=Event(),Event()
            def concurrent_shutdown():
                assert drained.wait(3)
                app.state.request_quick_ping_shutdown()
                shutdown_sent.set()
            shutdown_thread=Thread(target=concurrent_shutdown)
            shutdown_thread.start()
            with monkeypatch.context() as shutting:
                def stop_then_shutdown(self):
                    completed=stop(self)
                    drained.set()
                    assert shutdown_sent.wait(3)
                    return completed
                shutting.setattr(ProductRuntimeSyslog,"stop",stop_then_shutdown)
                result=restart(payload)
            shutdown_thread.join(timeout=3)
            assert not shutdown_thread.is_alive()
            assert result.status_code==200,result.text
            assert result.json()["restart_stage"]=="STOPPED_INTERRUPTED"
            assert result.json()["saved_listener"]==old_saved
        elif case=="start-blocked":
            from netconsole.backend import v2_persistent_collection_admission
            with monkeypatch.context() as resource_hold:
                resource_hold.setattr(v2_persistent_collection_admission,"catalog_disk_resource_status",lambda *_:{"action":"HOLD_NEW_CAPTURE"})
                result=restart(payload)
            assert result.status_code==200,result.text
            assert result.json()["restart_stage"]=="START_UNCONFIRMED"
            assert result.json()["saved_listener"]["port"]==new.port
            assert result.json()["state"]=="STOPPED"
        else:
            if case=="partial":
                with socket.socket() as occupied:
                    occupied.bind((new.address,new.port)); occupied.listen()
                    restarted=restart(payload)
                    result=restarted.json()
                    assert result["restart_stage"]=="RESTARTED_PARTIAL" and result["state"]=="PARTIAL"
                    assert result["tcp_address"] is None and result["udp_address"]=={"host":new.address,"port":new.port}
                    assert set(result["bind_errors"])=={"TCP"}
                recovered=client.post(url+"/retry-missing",params=scope,headers=headers)
                assert recovered.status_code==200 and recovered.json()["recovered"] is True
            else:
                restarted=restart(payload)
                result=restarted.json()
                assert result["restart_stage"]=="RESTARTED" and result["state"]=="RUNNING"
                assert result["tcp_address"]==result["udp_address"]=={"host":new.address,"port":new.port}
            assert restarted.status_code==200,restarted.text
            assert result["saved_listener"]["port"]==new.port
            assert result["saved_listener"]["revision"]!=old_saved["revision"]
            assert restart(payload).status_code==409
            (new_dir,)=set(parent.glob("run-*"))-{old_dir}
            assert new_dir!=old_dir
            send(new,"new")
            _wait(lambda:status()["storage"]["sealed_records"]==2)
            stopped=client.post(url+"/stop",params=scope,headers=headers)
            assert stopped.status_code==200,stopped.text
            assert stopped.json()["storage"]["closed"] and stopped.json()["confirmed_facts"]==2
            assert (new_dir/"run.closed").is_file()
        assert (old_dir/"run.closed").is_file()
        assert len(list(parent.glob("run-*")))==(2 if case in {"success","partial"} else 1)
        if case == "success":
            # Another approved change puts both runs behind the current
            # generation, with the earlier run crossing two protected edges.
            updated = client.put(url+"/config", params=scope, headers=headers, json={
                **new.as_settings(), "udp_enabled": False,
                "expected_revision": status()["saved_listener"]["revision"],
            })
            assert updated.status_code == 200, updated.text
    # Reopen a different launch and prove all original Facts still belong to
    # the original registered device/address, with independent run identities.
    reopened=ProductRuntimeAdmission(owned._selection,owned._receipt,"b"*32)
    low,high=runtime_syslog_test_receive_bounds(leaf)
    query={"site_id":str(reopened.enrollment.site_id),"requested_launch_id":reopened.launch_id,
           "device_id":"11","address_id":"22","received_from_ns":str(low),
           "received_before_ns":str(high+1),"limit":32}
    with catalog.open_v2_persistent_catalog(reopened.enrollment,session_token=token,launch_id=reopened.launch_id,
            runtime_admission=reopened,live_static_enrollment=reopened.live_static_enrollment) as app,TestClient(app) as client:
        endpoint = "/api/v2/integer/history-index/syslog-facts"
        page=client.get(endpoint,params=query,headers=headers)
        assert page.status_code==200,page.text
        rows=page.json()["items"]
        expected={"old TCP","old UDP"}|({"new TCP","new UDP"} if case in {"success","partial"} else set())
        assert {row["message"] for row in rows}==expected
        assert len(rows)==len(expected)
        assert len({row["run_id"] for row in rows})==(2 if case in {"success","partial"} else 1)
        assert len({row["session_id"] for row in rows})==(2 if case in {"success","partial"} else 1)
        assert all(str(row["device_id"])=="11" and str(row["address_id"])=="22" for row in rows)
        if case == "success":
            from test_v2_persistent_syslog_raw_run import synthetic_syslog_task_rows

            old_run = next(row["run_id"] for row in rows if row["message"] == "old TCP")
            (task_id, locator), = [(task_id, locator) for task_id, locator in synthetic_syslog_task_rows(leaf)
                                  if locator.split("/")[1] == old_dir.name]
            with reopened.hold_site() as (site, _, __):
                task = replay.read_collection_history_task(site, task_id)
            raw_endpoint = f"/api/v2/integer/tasks/history/{task_id}/raw"
            raw_query = {"site_id": query["site_id"], "requested_launch_id": query["requested_launch_id"],
                         "session_id": str(task.session_id), "receipt_sha256": task.raw_receipt_sha256}
            original = client.get(raw_endpoint, params=raw_query, headers=headers)
            assert original.status_code == 200, original.text
            assert original.content == (leaf / "raw" / locator).read_bytes()
            allocation = control / f"syslog-runtime-site-{owned.enrollment.site_id}-run-{old_run}-allocated.proof"
            allocated = json.loads(allocation.read_bytes())
            assert allocated["schema"] == 2
            edge = control / f"primary-static-successor-{allocated['ready_marker_sha256']}.json"
            edge_bytes = edge.read_bytes()
            # Retain the v1 allocation fields to exercise existing history.
            previous = {key: value for key, value in allocated.items()
                        if key not in {"ready_marker_sha256", "static_snapshot_sha256"}}
            allocation.write_bytes(segment._canonical(dict(previous, schema=1)))
            legacy = client.get(endpoint, params=query, headers=headers)
            assert legacy.status_code == 200, legacy.text
            assert legacy.json()["items"] == rows
            allocation.write_bytes(segment._canonical(dict(allocated, static_snapshot_sha256="0"*64)))
            assert client.get(endpoint, params=query, headers=headers).status_code == 403
            assert client.get(raw_endpoint, params=raw_query, headers=headers).status_code == 409
            allocation.write_bytes(segment._canonical(allocated))
            absent = edge.with_suffix(".absent")
            edge.rename(absent)
            try:
                assert client.get(endpoint, params=query, headers=headers).status_code == 403
            finally:
                absent.rename(edge)
            broken = json.loads(edge_bytes)
            broken["next_static_sha256"] = "f"*64
            edge.write_bytes(segment._canonical(broken))
            try:
                assert client.get(endpoint, params=query, headers=headers).status_code == 403
            finally:
                edge.write_bytes(edge_bytes)


@pytest.mark.parametrize("newer_missing,damaged,checkpoint_fault",[(1,False,None),(1,True,None),(4,False,None),(4,True,"torn"),(4,False,"generation"),(4,False,"write")])
def test_native_syslog_recovery_does_not_starve_older_verified_run(monkeypatch,tmp_path,enrolled,newer_missing,damaged,checkpoint_fault):
    from netconsole.backend import v2_product_runtime_syslog_history as replay
    from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission
    from netconsole.application.rail_transit import v2_integer_syslog_desktop as desktop
    from netconsole.repositories import v2_persistent_syslog_facts as facts_repo
    from netconsole.storage.v2_catalog_operator_receipt import read_approved_catalog_receipt
    from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
    from contextlib import contextmanager
    from threading import Event

    owned,leaf,control,pin,protected=runtime_site_fixture(monkeypatch,tmp_path,enrolled,writable_receipt=True)
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE","desktop")
    for module in (raw,history,segment):
        monkeypatch.setattr(module,"pin_persistent_windows_root",pin)
    for module in (raw,evidence):
        monkeypatch.setattr(module,"_write_marker_handle",lambda path,data:path.write_bytes(data))
    for module in (evidence,replay):
        monkeypatch.setattr(module,"_protected_profile",protected)
    monkeypatch.setattr(segment,"_publish_approved_empty_pair",lambda *a,**kw:
        pair._publish_approved_empty_pair(*a,**kw,write_and_flush=lambda path,data:path.write_bytes(data)))
    token="a"*32;headers={"x-netconsole-session":token};url="/api/v2/integer/syslog"
    runs=[]
    def admit(launch_id):
        selection = owned._selection
        receipt = read_approved_catalog_receipt(selection.location, expected_site_id=selection.site_id,
                                                expected_site_schema=owned.static_receipt.site_schema)
        current = ProductRuntimeAdmission(selection, receipt, launch_id)

        # The generic synthetic Catalog scope is bound to the original owner.
        # This test reopens with a freshly read receipt after each publication.
        @contextmanager
        def live(candidate, *, hold_files=True):
            assert candidate == current.live_static_enrollment and not hold_files
            closed = Event()
            try:
                yield _ReadOnlySite(leaf, candidate.catalog.site_id, closed, ("static",))
            finally:
                closed.set()

        monkeypatch.setattr(catalog, "open_pinned_live_static_catalog_scope", live)
        return current
    def fail(*_a,**_kw): raise OSError("fixture interrupted close")
    # Build actual V2 closed runs with one original committed Fact and newer
    # runs that retain Raw but have no Facts. Earlier recovery unavailable.
    with monkeypatch.context() as unavailable:
        unavailable.setattr(replay,"recover_latest_closed_syslog_finalization",
                            lambda *a,**kw:{"state":"UNCONFIRMED","promoted_segments":0})
        for index in range(newer_missing+1):
            runtime=admit(format(index+1,"x")*32)
            scope={"site_id":str(runtime.enrollment.site_id),"launch_id":runtime.launch_id}
            config=SyslogListenerConfig("127.0.0.1",_port(),True,True)
            parent=leaf/"raw"/"syslog"
            before=set(parent.glob("run-*"))
            with monkeypatch.context() as interruption, pytest.raises(
                    RuntimeError,match="Syslog owner drain remains unconfirmed"),catalog.open_v2_persistent_catalog(
                    runtime.enrollment,session_token=token,launch_id=runtime.launch_id,runtime_admission=runtime,
                    live_static_enrollment=runtime.live_static_enrollment) as app,TestClient(app) as client:
                status=lambda:client.get(url+"/status",params=scope,headers=headers).json()
                if not status()["runtime_admission"]:
                    assert client.post("/api/v2/integer/runtime/local-source",params=scope,headers=headers,json={"device_id":"11","address_id":"22"}).status_code==200
                rev=status()["saved_listener"]["revision"]
                assert client.put(url+"/config",params=scope,headers=headers,json={**config.as_settings(),"expected_revision":rev}).status_code==200
                assert client.post(url+"/reopen",params=scope,headers=headers).status_code==200
                with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as udp:
                    udp.sendto(f"<34>Dec 22 12:00:00 host evidence-{index}".encode(),("127.0.0.1",config.port))
                _wait(lambda:status()["storage"]["sealed_records"]==1)
                # Keep the interruption active through catalog shutdown so
                # same-owner retry cannot consume the cold recovery fixture.
                if index==0:
                    interruption.setattr(desktop._NativeRunHandoff,"_promote_collection_task",fail)
                    interruption.setattr(desktop._NativeRunHandoff,"_promote_collection_group",fail)
                else:
                    interruption.setattr(desktop._NativeRunHandoff,"history",fail)
                assert client.post(url+"/stop",params=scope,headers=headers).status_code==503
                assert runtime.collector_guard_drained
            run,=set(parent.glob("run-*"))-before
            assert (run/"run.closed").exists()
            runs.append(run)
    if damaged:
        receipt=runs[-1]/"1.receipt"
        receipt.write_bytes(receipt.read_bytes()+b"fixture damage")
    original={path:path.read_bytes() for run in runs for path in run.iterdir()}
    old_rows,old_tasks=runtime_syslog_finalization_rows(leaf)
    assert len(old_rows)==1 and len(old_tasks)==newer_missing+1 and all(row[0]=="RAW_ONLY" for row in old_tasks)
    def launch_new(launch_id):
        current=admit(launch_id)
        scope={"site_id":str(current.enrollment.site_id),"launch_id":current.launch_id}
        with catalog.open_v2_persistent_catalog(current.enrollment,session_token=token,launch_id=current.launch_id,
                runtime_admission=current,live_static_enrollment=current.live_static_enrollment) as app,TestClient(app) as client:
            status=client.get(url+"/status",params=scope,headers=headers).json()
            if not status["runtime_admission"]:
                assert client.post("/api/v2/integer/runtime/local-source",params=scope,headers=headers,json={"device_id":"11","address_id":"22"}).status_code==200
                status=client.get(url+"/status",params=scope,headers=headers).json()
            config=SyslogListenerConfig("127.0.0.1",_port(),True,True)
            assert client.put(url+"/config",params=scope,headers=headers,json={**config.as_settings(),"expected_revision":status["saved_listener"]["revision"]}).status_code==200
            with monkeypatch.context() as forbid_remap:
                forbid_remap.setattr(facts_repo,"_map_approved_static",lambda *_:pytest.fail("old recovery must not remap Facts"))
                started=client.post(url+"/reopen",params=scope,headers=headers)
            assert started.status_code==200,started.text
            assert client.post(url+"/stop",params=scope,headers=headers).status_code==200
            return started.json()["finalization_recovery"]
    checkpoint=control/f"syslog-recovery-site-{owned.enrollment.site_id}.json"
    if checkpoint_fault=="write":
        from netconsole.backend import v2_product_runtime_heartbeat as native_io
        writer=native_io._write_marker_handle
        def interrupted(path,value):
            if path==checkpoint:
                path.write_bytes(value[:14])
                raise OSError("fixture interrupted checkpoint write")
            return writer(path,value)
        with monkeypatch.context() as stop_checkpoint:
            stop_checkpoint.setattr(native_io,"_write_marker_handle",interrupted)
            result=launch_new("c"*32)
        assert result["checkpoint_state"]=="UNCONFIRMED"
    else:
        result=launch_new("c"*32)
        assert result["checkpoint_state"]=="VERIFIED"
    if newer_missing==4:
        assert result["state"]=="UNCONFIRMED" and result["examined_runs"]==4 and result["promoted_segments"]==0 and result["more_candidates"]
        if checkpoint_fault=="torn":
            checkpoint.write_bytes(b'{"schema":')
        elif checkpoint_fault=="generation":
            stale=json.loads(checkpoint.read_bytes())
            stale["generation_id"]=str(int(stale["generation_id"])+1)
            checkpoint.write_bytes(json.dumps(stale,sort_keys=True,separators=(",",":")).encode())
        if checkpoint_fault:
            # Bad/partial checkpoint cannot skip anything or hide uncertainty;
            # an independent launch repeats only the bounded first page.
            retry=launch_new("f"*32)
            assert retry["checkpoint_state"]=="RESET" and retry["examined_runs"]==4 and retry["more_candidates"]
            assert retry["promoted_segments"]==0 and retry["state"]=="UNCONFIRMED"
        assert json.loads(checkpoint.read_bytes())["before_run_id"] is not None
        # Process-owned runtime is destroyed, not a second call on the same object.
        result=launch_new("e"*32)
        assert result["checkpoint_state"]=="VERIFIED"
        assert json.loads(checkpoint.read_bytes())["before_run_id"] is None
        assert result["state"]=="RECOVERED" and result["examined_runs"]==1
    else:
        assert result["state"]=="PARTIAL" and result["examined_runs"]==2 and result["unconfirmed_runs"]==1
    assert result["promoted_segments"]==1
    rows,after=runtime_syslog_finalization_rows(leaf)
    assert rows==old_rows
    assert after==[("OBSERVED",old_tasks[0][1]),*old_tasks[1:]]
    assert all(path.read_bytes()==data for path,data in original.items())
    cold=admit("d"*32)
    low,high=runtime_syslog_test_receive_bounds(leaf)
    query={"site_id":str(cold.enrollment.site_id),"requested_launch_id":cold.launch_id,"device_id":"11",
           "address_id":"22","received_from_ns":str(low),"received_before_ns":str(high+1),"limit":32}
    with catalog.open_v2_persistent_catalog(cold.enrollment,session_token=token,launch_id=cold.launch_id,
            runtime_admission=cold,live_static_enrollment=cold.live_static_enrollment) as app,TestClient(app) as client:
        page=client.get("/api/v2/integer/history-index/syslog-facts",params=query,headers=headers)
        assert page.status_code==200,page.text
        assert [row["message"] for row in page.json()["items"]]==["evidence-0"]


def test_native_syslog_complete_history_keeps_primary_backup_and_cross_run_cursors_separate(monkeypatch,tmp_path,enrolled):
    """Two actual closed native runs from distinct registered addresses, then cold query."""
    from test_v2_product_runtime_heartbeat import seed_runtime_heartbeat_catalog as seed
    from netconsole.backend import v2_product_runtime_syslog_history as replay
    from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission

    def two_loopbacks(directory):
        seed(directory,first_primary="127.0.0.2")
    monkeypatch.setattr("test_v2_product_runtime_heartbeat.seed_runtime_heartbeat_catalog",two_loopbacks)
    owned,leaf,control,pin,protected=runtime_site_fixture(monkeypatch,tmp_path,enrolled,writable_receipt=True)
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE","desktop")
    for module in (raw,history,segment):
        monkeypatch.setattr(module,"pin_persistent_windows_root",pin)
    for module in (raw,evidence):
        monkeypatch.setattr(module,"_write_marker_handle",lambda path,data:path.write_bytes(data))
    for module in (evidence,replay):
        monkeypatch.setattr(module,"_protected_profile",protected)
    monkeypatch.setattr(segment,"_publish_approved_empty_pair",lambda *a,**kw:
        pair._publish_approved_empty_pair(*a,**kw,write_and_flush=lambda path,data:path.write_bytes(data)))
    token="a"*32;headers={"x-netconsole-session":token};url="/api/v2/integer/syslog"
    scope={"site_id":str(owned.enrollment.site_id),"launch_id":owned.launch_id}
    with catalog.open_v2_persistent_catalog(owned.enrollment,session_token=token,launch_id=owned.launch_id,
            runtime_admission=owned,live_static_enrollment=owned.live_static_enrollment) as app,TestClient(app) as client:
        assert client.post("/api/v2/integer/runtime/local-source",params=scope,headers=headers,json={"device_id":"11","address_id":"22"}).status_code==200
        for index in range(2):
            status=lambda:client.get(url+"/status",params=scope,headers=headers).json()
            config=SyslogListenerConfig("127.0.0.1",_port(),True,True)
            assert client.put(url+"/config",params=scope,headers=headers,json={**config.as_settings(),
                "expected_revision":status()["saved_listener"]["revision"]}).status_code==200
            assert client.post(url+"/reopen",params=scope,headers=headers).status_code==200
            destination=("127.0.0.1",config.port)
            with socket.create_connection(destination,timeout=2,source_address=("127.0.0.2",0)) as tcp, \
                    socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as udp:
                udp.bind(("127.0.0.1",0))
                primary=f"<34>Dec 22 12:00:00 host primary-{index}".encode()
                tcp.sendall(str(len(primary)).encode()+b" "+primary)
                udp.sendto(f"<34>Dec 22 12:00:00 host backup-{index}".encode(),destination)
            _wait(lambda:status()["storage"]["sealed_records"]==2)
            stopped=client.post(url+"/stop",params=scope,headers=headers)
            assert stopped.status_code==200 and stopped.json()["confirmed_facts"]==2,stopped.text
    cold=ProductRuntimeAdmission(owned._selection,owned._receipt,"b"*32)
    low,high=runtime_syslog_test_receive_bounds(leaf)
    base={"site_id":str(cold.enrollment.site_id),"requested_launch_id":cold.launch_id,"device_id":"11",
        "received_from_ns":str(low),"received_before_ns":str(high+1),"limit":1}
    endpoint="/api/v2/integer/history-index/syslog-facts"
    with catalog.open_v2_persistent_catalog(cold.enrollment,session_token=token,launch_id=cold.launch_id,
            runtime_admission=cold,live_static_enrollment=cold.live_static_enrollment) as app,TestClient(app) as client:
        for address_id,prefix,transport,ip in (("21","primary","TCP","127.0.0.2"),("22","backup","UDP","127.0.0.1")):
            params={**base,"address_id":address_id}
            first=client.get(endpoint,params=params,headers=headers)
            assert first.status_code==200,first.text
            page=first.json()
            assert page["has_more"] and len(page["items"])==1
            cursor={f"after_{key}":str(value) for key,value in page["next_cursor"].items()}
            wrong_address="22" if address_id=="21" else "21"
            wrong=client.get(endpoint,params={**params,**cursor,"address_id":wrong_address},headers=headers)
            assert wrong.status_code in {400,403,409},wrong.text
            second=client.get(endpoint,params={**params,**cursor},headers=headers)
            assert second.status_code==200 and not second.json()["has_more"],second.text
            rows=page["items"]+second.json()["items"]
            assert [row["message"] for row in rows]==[prefix+"-0",prefix+"-1"]
            assert len({row["run_id"] for row in rows})==2
            assert all(str(row["address_id"])==address_id and row["transport"]==transport and row["source_ip"]==ip
                       and row["origin"]=="NATIVE_CAPTURE" for row in rows)


def test_native_syslog_live_protocol_traffic_remains_readable_while_raw_flush_blocks(monkeypatch,tmp_path,enrolled):
    """Application counts must advance before disk receipt, not wait behind its lock."""
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    from netconsole.backend import v2_product_runtime_syslog_history as replay

    owned,leaf,control,pin,protected=runtime_site_fixture(monkeypatch,tmp_path,enrolled,writable_receipt=True)
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE","desktop")
    for module in (raw,history,segment):
        monkeypatch.setattr(module,"pin_persistent_windows_root",pin)
    for module in (raw,evidence):
        monkeypatch.setattr(module,"_write_marker_handle",lambda path,data:path.write_bytes(data))
    for module in (evidence,replay):
        monkeypatch.setattr(module,"_protected_profile",protected)
    monkeypatch.setattr(segment,"_publish_approved_empty_pair",lambda *a,**kw:
        pair._publish_approved_empty_pair(*a,**kw,write_and_flush=lambda path,data:path.write_bytes(data)))
    entered,release=Event(),Event()
    original=raw._seal_prepared_segment
    def slow(*a,**kw):
        if not entered.is_set():
            entered.set()
            if not release.wait(10): raise RuntimeError("fixture flush not released")
        return original(*a,**kw)
    monkeypatch.setattr(raw,"_seal_prepared_segment",slow)
    proof_entered,proof_release=Event(),Event()
    retain=evidence.ProtectedSyslogSegmentEvidence.retain
    def slow_proof(self,batch):
        if not proof_entered.is_set():
            proof_entered.set()
            if not proof_release.wait(10):raise RuntimeError("fixture proof not released")
        return retain(self,batch)
    monkeypatch.setattr(evidence.ProtectedSyslogSegmentEvidence,"retain",slow_proof)
    token="a"*32;headers={"x-netconsole-session":token};url="/api/v2/integer/syslog"
    scope={"site_id":str(owned.enrollment.site_id),"launch_id":owned.launch_id}
    tcp_first=b"<34>Dec 22 12:00:00 host TCP-first"
    tcp_second=b"<34>Dec 22 12:00:00 host TCP-reconnect <script>\x00\xff"+b"x"*300
    udp_first=b"<34>Dec 22 12:00:00 host UDP-first"
    with catalog.open_v2_persistent_catalog(owned.enrollment,session_token=token,launch_id=owned.launch_id,
            runtime_admission=owned,live_static_enrollment=owned.live_static_enrollment) as app,TestClient(app) as client:
        def status():
            response=client.get(url+"/status",params=scope,headers=headers)
            assert response.status_code==200,response.text
            return response.json()
        def bind_new():
            config=SyslogListenerConfig("127.0.0.1",_port(),True,True)
            saved=client.put(url+"/config",params=scope,headers=headers,json={**config.as_settings(),
                "expected_revision":status()["saved_listener"]["revision"]})
            assert saved.status_code==200,saved.text
            started=client.post(url+"/reopen",params=scope,headers=headers)
            assert started.status_code==200,started.text
            assert started.json()["traffic"]["TCP"]["accepted_connections"]==0
            assert all(started.json()["traffic"][protocol]["received_records"]==0 for protocol in ("TCP","UDP"))
            return ("127.0.0.1",config.port)
        assert status()["traffic"]=={}
        assert client.post("/api/v2/integer/runtime/local-source",params=scope,headers=headers,json={"device_id":"11","address_id":"22"}).status_code==200
        addr=bind_new()
        with socket.create_connection(addr,timeout=2) as tcp,socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as udp,ThreadPoolExecutor(max_workers=1) as worker:
            tcp.sendall(str(len(tcp_first)).encode()+b" "+tcp_first)
            assert entered.wait(2)
            udp.sendto(udp_first,addr)
            def wait_observed():
                _wait(lambda:status()["traffic"]["UDP"]["received_records"]==1)
                return status()
            read=worker.submit(wait_observed)
            try:
                pending=read.result(timeout=2)
                assert pending["traffic"]["TCP"]=={"received_records":1,"received_payload_bytes":len(tcp_first),
                    "raw_confirmed_records":0,"raw_confirmed_payload_bytes":0,"rejected_before_admission":0,
                    "active_connections":1,"accepted_connections":1}
                assert pending["traffic"]["UDP"]=={"received_records":1,"received_payload_bytes":len(udp_first),
                    "raw_confirmed_records":0,"raw_confirmed_payload_bytes":0,"rejected_before_admission":0}
                assert pending["storage"]["sealed_records"]==0
                assert pending["live_raw_preview"]=={"items":[],"total_count":0,"has_more":False,"coverage":"LATEST_CONFIRMED_RAW_PREVIEW"}
                def read_tasks():
                    response=client.get("/api/v2/integer/unattended/tasks",params=scope,headers=headers)
                    assert response.status_code==200,response.text
                    return next(row for row in response.json()["other_runs"] if row["owner"]=="syslog")
                tasks=worker.submit(read_tasks).result(timeout=2)
                assert tasks["tasks_total_count"]==1 and not tasks["tasks_has_more"]
                assert len(tasks["tasks"])==1 and tasks["tasks"][0]["state"]=="RUNNING"
            finally:
                release.set()
            assert proof_entered.wait(2)
            try:
                while_proof=worker.submit(status).result(timeout=2)
                assert while_proof["storage"]["sealed_records"]>=1
                assert while_proof["live_raw_preview"]["items"]==[]  # Raw sealed alone is insufficient
            finally:proof_release.set()
            _wait(lambda:all(status()["traffic"][p]["raw_confirmed_records"]==1 for p in ("TCP","UDP")))
            live=status()["live_raw_preview"]
            assert live["total_count"]==2 and not live["has_more"]
            assert {(row["transport"],row["text_preview"]) for row in live["items"]}=={("TCP",tcp_first.decode()),("UDP",udp_first.decode())}
            assert all(row["source_ip"]=="127.0.0.1" and int(row["received_ns"])>0 for row in live["items"])
            assert status()["confirmed_facts"]==0
            assert client.get(url+"/status",params=scope).status_code==401
            assert client.get(url+"/status",params={**scope,"launch_id":"b"*32},headers=headers).status_code==409
            assert client.get(url+"/status",params={**scope,"device_id":"11"},headers=headers).status_code==400
        _wait(lambda:status()["traffic"]["TCP"]["active_connections"]==0)
        with socket.create_connection(addr,timeout=2) as tcp:
            tcp.sendall(str(len(tcp_second)).encode()+b" "+tcp_second)
            _wait(lambda:status()["traffic"]["TCP"]["raw_confirmed_records"]==2)
            live=status()["live_raw_preview"]
            assert status()["traffic"]["TCP"]["accepted_connections"]==2
            assert live["total_count"]==3
            last=live["items"][-1]
            assert last["transport"]=="TCP" and last["raw_byte_length"]==len(tcp_second) and last["truncated"]
            assert "<script>\\x00�" in last["text_preview"] and "\x00" not in last["text_preview"]
            stopped=client.post(url+"/stop",params=scope,headers=headers)
            assert stopped.status_code==200,stopped.text
            terminal=stopped.json()
            assert terminal["traffic"]["TCP"]["active_connections"]==0
            assert terminal["traffic"]["TCP"]["raw_confirmed_payload_bytes"]==len(tcp_first)+len(tcp_second)
            assert terminal["traffic"]["UDP"]["raw_confirmed_payload_bytes"]==len(udp_first)
            assert terminal["storage"]["sealed_records"]==terminal["confirmed_facts"]==3
            assert terminal["storage"]["message_payload_bytes"]==len(tcp_first)+len(tcp_second)+len(udp_first)
        assert "live_raw_preview" not in status()
        addr=bind_new()
        assert status()["live_raw_preview"]["total_count"]==0
        with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as udp:
            udp.sendto(udp_first,addr)
            _wait(lambda:status()["traffic"]["UDP"]["raw_confirmed_records"]==1)
        stopped=client.post(url+"/stop",params=scope,headers=headers)
        assert stopped.status_code==200 and stopped.json()["confirmed_facts"]==1
        assert stopped.json()["traffic"]["TCP"]["accepted_connections"]==0
    from test_v2_persistent_syslog_raw_run import assert_synthetic_syslog_raw_hashes
    assert_synthetic_syslog_raw_hashes(leaf,(tcp_first,tcp_second,udp_first,udp_first))


@pytest.mark.parametrize("boundary",["native-msg-trunc","winsock-size-error","invalid-source"])
def test_native_syslog_rejects_incomplete_udp_input_without_disrupting_other_protocol(monkeypatch,tmp_path,enrolled,boundary):
    from netconsole.backend import v2_product_runtime_syslog_history as replay
    from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission
    from netconsole.services.ground_unattended import integer_syslog_ingress as ingress_module
    from netconsole.services.ground_unattended import syslog_udp_transport as udp_transport

    owned,leaf,control,pin,protected=runtime_site_fixture(monkeypatch,tmp_path,enrolled,writable_receipt=True)
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE","desktop")
    for module in (raw,history,segment):
        monkeypatch.setattr(module,"pin_persistent_windows_root",pin)
    for module in (raw,evidence):
        monkeypatch.setattr(module,"_write_marker_handle",lambda path,data:path.write_bytes(data))
    for module in (evidence,replay):
        monkeypatch.setattr(module,"_protected_profile",protected)
    monkeypatch.setattr(segment,"_publish_approved_empty_pair",lambda *a,**kw:
        pair._publish_approved_empty_pair(*a,**kw,write_and_flush=lambda path,data:path.write_bytes(data)))
    # Actual socket traffic. Deliberately reduce the receive boundary for this
    # isolated fixture only; production still receives IPv4 max-size datagrams.
    monkeypatch.setattr(ingress_module,"UDP_MAX_PAYLOAD",32)
    if boundary=="winsock-size-error":
        class WinsockReceive:
            def __init__(self,sock): self.sock=sock
            def recvfrom(self,limit):
                payload,address=self.sock.recvfrom(limit+1)
                if len(payload)>limit:
                    raise OSError(10040,"fixture Winsock WSAEMSGSIZE")
                return payload,address
        monkeypatch.setattr(ingress_module,"receive_complete_udp_datagram",lambda sock,limit:
            udp_transport.receive_complete_udp_datagram(WinsockReceive(sock),limit))
    elif boundary=="invalid-source":
        def invalid_source(sock,limit):
            payload,address=udp_transport.receive_complete_udp_datagram(sock,limit)
            return (payload,(address[0],0)) if payload==b"invalid-source" else (payload,address)
        monkeypatch.setattr(ingress_module,"receive_complete_udp_datagram",invalid_source)
    elif not hasattr(socket.socket,"recvmsg") or not hasattr(socket,"MSG_TRUNC"):
        pytest.skip("real MSG_TRUNC requires platform recvmsg; Winsock boundary separately injected")
    token="a"*32;headers={"x-netconsole-session":token};url="/api/v2/integer/syslog"
    scope={"site_id":str(owned.enrollment.site_id),"launch_id":owned.launch_id}
    good_udp=b"<34>Dec 22 12:00:00 h UDP-ok"
    good_tcp=b"<34>Dec 22 12:00:00 h TCP-ok"
    bad=b"invalid-source" if boundary=="invalid-source" else b"x"*64
    count_key="udp_invalid_source_datagrams" if boundary=="invalid-source" else "udp_truncated_datagrams"
    with catalog.open_v2_persistent_catalog(owned.enrollment,session_token=token,launch_id=owned.launch_id,
            runtime_admission=owned,live_static_enrollment=owned.live_static_enrollment) as app,TestClient(app) as client:
        assert client.post("/api/v2/integer/runtime/local-source",params=scope,headers=headers,json={"device_id":"11","address_id":"22"}).status_code==200
        status=lambda:client.get(url+"/status",params=scope,headers=headers).json()
        config=SyslogListenerConfig("127.0.0.1",_port(),True,True)
        saved=client.put(url+"/config",params=scope,headers=headers,json={**config.as_settings(),
            "expected_revision":status()["saved_listener"]["revision"]})
        assert saved.status_code==200,saved.text
        assert client.post(url+"/reopen",params=scope,headers=headers).status_code==200
        addr=("127.0.0.1",config.port)
        with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as udp,socket.create_connection(addr,timeout=2) as tcp:
            udp.sendto(good_udp,addr)
            udp.sendto(bad,addr)
            tcp.sendall(str(len(good_tcp)).encode()+b" "+good_tcp)
            _wait(lambda:status()["loss"][count_key]==1)
            _wait(lambda:status()["traffic"]["TCP"]["raw_confirmed_records"]==1
                and status()["traffic"]["UDP"]["raw_confirmed_records"]==1)
            # Recovery does not create a new run or require rebind: the next
            # valid payload from the same actual UDP socket is persisted.
            udp.sendto(good_udp,addr)
            _wait(lambda:status()["traffic"]["UDP"]["raw_confirmed_records"]==2)
            assert status()["state"]=="RUNNING"
        stopped=client.post(url+"/stop",params=scope,headers=headers)
        assert stopped.status_code==200,stopped.text
        end=stopped.json()
        assert end["loss"][count_key]==1 and "failure_code" not in end["loss"]
        assert end["storage"]["sealed_records"]==end["confirmed_facts"]==3
        assert end["storage"]["message_payload_bytes"]==2*len(good_udp)+len(good_tcp)
        assert end["traffic"]["UDP"]["received_records"]==2
    cold=ProductRuntimeAdmission(owned._selection,owned._receipt,"b"*32)
    low,high=runtime_syslog_test_receive_bounds(leaf)
    query={"site_id":str(cold.enrollment.site_id),"requested_launch_id":cold.launch_id,"device_id":"11",
        "address_id":"22","received_from_ns":str(low),"received_before_ns":str(high+1),"limit":32}
    with catalog.open_v2_persistent_catalog(cold.enrollment,session_token=token,launch_id=cold.launch_id,
            runtime_admission=cold,live_static_enrollment=cold.live_static_enrollment) as app,TestClient(app) as client:
        result=client.get("/api/v2/integer/history-index/syslog-facts",params=query,headers=headers)
        assert result.status_code==200,result.text
        from hashlib import sha256
        from collections import Counter
        assert Counter((row["message"],row["transport"]) for row in result.json()["items"])==Counter(
            [("UDP-ok","UDP"),("TCP-ok","TCP"),("UDP-ok","UDP")])
        from contextlib import closing
        with cold.hold_site() as (site, _, _), closing(site._open("history")) as db:
            assert Counter(row[0] for row in db.execute("SELECT raw_sha256 FROM syslog_facts"))==Counter(
                [sha256(good_udp).hexdigest(),sha256(good_tcp).hexdigest(),sha256(good_udp).hexdigest()])


@pytest.mark.parametrize("dual",[True,False])
def test_native_syslog_runtime_udp_receive_fault_isolated_and_verified_prefix_archives(monkeypatch,tmp_path,enrolled,dual):
    import errno
    from netconsole.backend import v2_product_runtime_syslog_history as replay
    from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission
    from netconsole.services.ground_unattended import integer_syslog_ingress as ingress_module
    owned,leaf,control,pin,protected=runtime_site_fixture(monkeypatch,tmp_path,enrolled,writable_receipt=True)
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE","desktop")
    for module in (raw,history,segment):
        monkeypatch.setattr(module,"pin_persistent_windows_root",pin)
    for module in (raw,evidence):
        monkeypatch.setattr(module,"_write_marker_handle",lambda path,data:path.write_bytes(data))
    for module in (evidence,replay):
        monkeypatch.setattr(module,"_protected_profile",protected)
    monkeypatch.setattr(segment,"_publish_approved_empty_pair",lambda *a,**kw:
        pair._publish_approved_empty_pair(*a,**kw,write_and_flush=lambda path,data:path.write_bytes(data)))
    recv=ingress_module.receive_complete_udp_datagram
    def failed_receive(sock,limit):
        result=recv(sock,limit)
        if result[0]==b"fixture-receive-failure":
            raise OSError(errno.EIO,"fixture UDP transport failure")
        return result
    monkeypatch.setattr(ingress_module,"receive_complete_udp_datagram",failed_receive)
    token="a"*32;headers={"x-netconsole-session":token};url="/api/v2/integer/syslog"
    scope={"site_id":str(owned.enrollment.site_id),"launch_id":owned.launch_id}
    udp_before=b"<34>Dec 22 12:00:00 host udp-before"
    udp_after=b"<34>Dec 22 12:00:00 host udp-recovered"
    tcp_during=b"<34>Dec 22 12:00:00 host tcp-during"
    tcp_before=b"<34>Dec 22 12:00:00 host tcp-before"
    expected=[("udp-before","UDP")]
    from contextlib import ExitStack
    with catalog.open_v2_persistent_catalog(owned.enrollment,session_token=token,launch_id=owned.launch_id,
            runtime_admission=owned,live_static_enrollment=owned.live_static_enrollment) as app,TestClient(app) as client,ExitStack() as sockets:
        assert client.post("/api/v2/integer/runtime/local-source",params=scope,headers=headers,json={"device_id":"11","address_id":"22"}).status_code==200
        status=lambda:client.get(url+"/status",params=scope,headers=headers).json()
        config=SyslogListenerConfig("127.0.0.1",_port(),dual,True)
        addr=("127.0.0.1",config.port)
        assert client.put(url+"/config",params=scope,headers=headers,json={**config.as_settings(),
            "expected_revision":status()["saved_listener"]["revision"]}).status_code==200
        assert client.post(url+"/reopen",params=scope,headers=headers).status_code==200
        run_dirs=set((leaf/"raw"/"syslog").glob("run-*"))
        udp=sockets.enter_context(socket.socket(socket.AF_INET,socket.SOCK_DGRAM))
        if dual:
            tcp=sockets.enter_context(socket.create_connection(addr,timeout=2))
            tcp.sendall(str(len(tcp_before)).encode()+b" "+tcp_before)
            _wait(lambda:status()["traffic"]["TCP"]["raw_confirmed_records"]==1)
            expected.append(("tcp-before","TCP"))
        udp.sendto(udp_before,addr)
        _wait(lambda:status()["traffic"]["UDP"]["raw_confirmed_records"]==1)
        udp.sendto(b"fixture-receive-failure",addr)
        _wait(lambda:status()["state"]!="RUNNING")
        failed=status()
        assert failed["state"]==("PARTIAL" if dual else "UNAVAILABLE")
        assert failed["udp_address"] is None and failed["receive_errors"]=={"UDP":errno.EIO}
        assert failed["loss"]["udp_receive_errors"]==1 and "failure_code" not in failed["loss"]
        if dual:
            assert failed["tcp_address"]=={"host":addr[0],"port":addr[1]}
            tcp.sendall(str(len(tcp_during)).encode()+b" "+tcp_during)
            _wait(lambda:status()["traffic"]["TCP"]["raw_confirmed_records"]==2)
            expected.append(("tcp-during","TCP"))
            # A real independent UDP bind conflict must not interrupt healthy TCP.
            with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as blocker:
                blocker.bind(addr)
                unavailable=client.post(url+"/retry-missing",params=scope,headers=headers)
                assert unavailable.status_code==200 and unavailable.json()["recovered"] is False,unavailable.text
                assert unavailable.json()["state"]=="PARTIAL" and unavailable.json()["traffic"]["TCP"]["raw_confirmed_records"]==2
            restored=client.post(url+"/retry-missing",params=scope,headers=headers)
            assert restored.status_code==200 and restored.json()["recovered"] is True,restored.text
            assert restored.json()["receive_errors"]=={} and restored.json()["bind_errors"]=={}
            udp.sendto(udp_after,addr)
            _wait(lambda:status()["traffic"]["UDP"]["raw_confirmed_records"]==2)
            expected.append(("udp-recovered","UDP"))
        else:
            assert client.post(url+"/retry-missing",params=scope,headers=headers).status_code==409
        assert set((leaf/"raw"/"syslog").glob("run-*"))==run_dirs
        stopped=client.post(url+"/stop",params=scope,headers=headers)
        assert stopped.status_code==200,stopped.text
        end=stopped.json()
        assert end["state"]=="STOPPED" and end["confirmed_facts"]==len(expected)
        assert end["storage"]["closed"] and end["storage"]["sealed_records"]==len(expected)
        assert end["loss"]["udp_receive_errors"]==1
    cold=ProductRuntimeAdmission(owned._selection,owned._receipt,"b"*32)
    low,high=runtime_syslog_test_receive_bounds(leaf)
    query={"site_id":str(cold.enrollment.site_id),"requested_launch_id":cold.launch_id,"device_id":"11",
        "address_id":"22","received_from_ns":str(low),"received_before_ns":str(high+1),"limit":32}
    with catalog.open_v2_persistent_catalog(cold.enrollment,session_token=token,launch_id=cold.launch_id,
            runtime_admission=cold,live_static_enrollment=cold.live_static_enrollment) as app,TestClient(app) as client:
        page=client.get("/api/v2/integer/history-index/syslog-facts",params=query,headers=headers)
        assert page.status_code==200,page.text
        assert sorted((row["message"],row["transport"]) for row in page.json()["items"])==sorted(expected)


@pytest.mark.parametrize("dual",[True,False])
def test_native_syslog_accept_fault_isolated_until_retired_tcp_handlers_drain(monkeypatch,tmp_path,enrolled,dual):
    import errno
    from threading import Event
    from contextlib import ExitStack
    from netconsole.backend import v2_product_runtime_syslog_history as replay
    from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission
    owned,leaf,control,pin,protected=runtime_site_fixture(monkeypatch,tmp_path,enrolled,writable_receipt=True)
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE","desktop")
    for module in (raw,history,segment):
        monkeypatch.setattr(module,"pin_persistent_windows_root",pin)
    for module in (raw,evidence):
        monkeypatch.setattr(module,"_write_marker_handle",lambda path,data:path.write_bytes(data))
    for module in (evidence,replay):
        monkeypatch.setattr(module,"_protected_profile",protected)
    monkeypatch.setattr(segment,"_publish_approved_empty_pair",lambda *a,**kw:
        pair._publish_approved_empty_pair(*a,**kw,write_and_flush=lambda path,data:path.write_bytes(data)))
    config=SyslogListenerConfig("127.0.0.1",_port(),True,dual)
    addr=("127.0.0.1",config.port)
    armed,failed=Event(),Event()
    original_accept=socket.socket.accept
    def faulted_accept(sock):
        if armed.is_set() and not failed.is_set() and sock.getsockname()==addr:
            failed.set()
            raise OSError(errno.EIO,"fixture fatal TCP accept fault")
        return original_accept(sock)
    monkeypatch.setattr(socket.socket,"accept",faulted_accept)
    entered,release=Event(),Event()
    original_seal=raw._seal_prepared_segment
    block_next=Event()
    def slow_seal(*a,**kw):
        if block_next.is_set() and not entered.is_set():
            entered.set()
            if not release.wait(10): raise RuntimeError("fixture release expired")
        return original_seal(*a,**kw)
    monkeypatch.setattr(raw,"_seal_prepared_segment",slow_seal)
    token="a"*32;headers={"x-netconsole-session":token};url="/api/v2/integer/syslog"
    scope={"site_id":str(owned.enrollment.site_id),"launch_id":owned.launch_id}
    tcp_before=b"<34>Dec 22 12:00:00 host tcp-before"
    tcp_pending=b"<34>Dec 22 12:00:00 host tcp-pending"
    tcp_after=b"<34>Dec 22 12:00:00 host tcp-restored"
    udp_during=b"<34>Dec 22 12:00:00 host udp-during"
    expected=[("tcp-before","TCP"),("tcp-pending","TCP")]
    with catalog.open_v2_persistent_catalog(owned.enrollment,session_token=token,launch_id=owned.launch_id,
            runtime_admission=owned,live_static_enrollment=owned.live_static_enrollment) as app,TestClient(app) as client,ExitStack() as sockets:
        assert client.post("/api/v2/integer/runtime/local-source",params=scope,headers=headers,json={"device_id":"11","address_id":"22"}).status_code==200
        status=lambda:client.get(url+"/status",params=scope,headers=headers).json()
        assert client.put(url+"/config",params=scope,headers=headers,json={**config.as_settings(),
            "expected_revision":status()["saved_listener"]["revision"]}).status_code==200
        assert client.post(url+"/reopen",params=scope,headers=headers).status_code==200
        run_dirs=set((leaf/"raw"/"syslog").glob("run-*"))
        def send(peer,payload): peer.sendall(str(len(payload)).encode()+b" "+payload)
        tcp=sockets.enter_context(socket.create_connection(addr,timeout=2))
        send(tcp,tcp_before)
        _wait(lambda:status()["traffic"]["TCP"]["raw_confirmed_records"]==1)
        tcp.shutdown(socket.SHUT_WR);tcp.close()
        _wait(lambda:status()["traffic"]["TCP"]["active_connections"]==0)
        blocked=sockets.enter_context(socket.create_connection(addr,timeout=2))
        block_next.set()
        send(blocked,tcp_pending)
        blocked.shutdown(socket.SHUT_WR);blocked.close()
        assert entered.wait(2)
        try:
            armed.set()
            # The real next TCP connection makes the listener readable; its
            # accept seam now reports a fatal OS error.
            sockets.enter_context(socket.create_connection(addr,timeout=2))
            assert failed.wait(2)
            _wait(lambda:status()["state"]!="RUNNING")
            failure=status()
            assert failure["state"]==("PARTIAL" if dual else "UNAVAILABLE")
            assert failure["tcp_address"] is None and failure["receive_errors"]=={"TCP":errno.EIO}
            assert failure["loss"]["tcp_listener_errors"]==1 and "failure_code" not in failure["loss"]
            assert failure["traffic"]["TCP"]["raw_confirmed_records"]==1
            if dual:
                udp=sockets.enter_context(socket.socket(socket.AF_INET,socket.SOCK_DGRAM))
                udp.sendto(udp_during,addr)
                _wait(lambda:status()["traffic"]["UDP"]["received_records"]==1)
                expected.append(("udp-during","UDP"))
                pending=client.post(url+"/retry-missing",params=scope,headers=headers)
                assert pending.status_code==200 and pending.json()["recovered"] is False,pending.text
                assert status()["state"]=="PARTIAL"
            else:
                assert client.post(url+"/retry-missing",params=scope,headers=headers).status_code==409
        finally:
            release.set()
        _wait(lambda:status()["traffic"]["TCP"]["raw_confirmed_records"]==2)
        _wait(lambda:status()["traffic"]["TCP"]["active_connections"]==0)
        if dual:
            _wait(lambda:status()["traffic"]["UDP"]["raw_confirmed_records"]==1)
            # Actual same-port bind after the retired TCP handlers drained.
            restored=client.post(url+"/retry-missing",params=scope,headers=headers)
            assert restored.status_code==200 and restored.json()["recovered"] is True,restored.text
            assert restored.json()["receive_errors"]=={}
            with socket.create_connection(addr,timeout=2) as new_tcp:
                send(new_tcp,tcp_after)
                _wait(lambda:status()["traffic"]["TCP"]["raw_confirmed_records"]==3)
            expected.append(("tcp-restored","TCP"))
        assert set((leaf/"raw"/"syslog").glob("run-*"))==run_dirs
        stopped=client.post(url+"/stop",params=scope,headers=headers)
        assert stopped.status_code==200,stopped.text
        result=stopped.json()
        assert result["state"]=="STOPPED" and result["storage"]["closed"]
        assert result["storage"]["sealed_records"]==result["confirmed_facts"]==len(expected)
        assert result["loss"]["tcp_listener_errors"]==1
        assert result["traffic"]["TCP"]["active_connections"]==0
    cold=ProductRuntimeAdmission(owned._selection,owned._receipt,"b"*32)
    low,high=runtime_syslog_test_receive_bounds(leaf)
    query={"site_id":str(cold.enrollment.site_id),"requested_launch_id":cold.launch_id,"device_id":"11",
        "address_id":"22","received_from_ns":str(low),"received_before_ns":str(high+1),"limit":32}
    with catalog.open_v2_persistent_catalog(cold.enrollment,session_token=token,launch_id=cold.launch_id,
            runtime_admission=cold,live_static_enrollment=cold.live_static_enrollment) as app,TestClient(app) as client:
        result=client.get("/api/v2/integer/history-index/syslog-facts",params=query,headers=headers)
        assert result.status_code==200,result.text
        assert sorted((row["message"],row["transport"]) for row in result.json()["items"])==sorted(expected)


def test_selected_syslog_message_export_spans_days_without_widening_mixed_segment(monkeypatch,tmp_path,enrolled):
    """Actual native mixed-address segment, controlled receive clocks, exact original bytes."""
    from threading import Barrier, Event
    import base64
    from collections import deque
    from hashlib import sha256
    from test_v2_product_runtime_heartbeat import seed_runtime_heartbeat_catalog as seed
    from netconsole.backend import v2_product_runtime_syslog_history as replay, v2_wmesh_event_export as selected_export
    from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission
    from netconsole.services.ground_unattended import integer_syslog_ingress as ingress_module
    from netconsole.services.local_network_services import syslog_tcp_transport
    from netconsole.core.v2_history_index_scope import history_epoch_millis
    def two_loopbacks(directory):
        seed(directory,first_primary="127.0.0.2")
    monkeypatch.setattr("test_v2_product_runtime_heartbeat.seed_runtime_heartbeat_catalog",two_loopbacks)
    owned,leaf,control,pin,protected=runtime_site_fixture(monkeypatch,tmp_path,enrolled,writable_receipt=True)
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE","desktop")
    for module in (raw,history,segment):
        monkeypatch.setattr(module,"pin_persistent_windows_root",pin)
    for module in (raw,evidence):
        monkeypatch.setattr(module,"_write_marker_handle",lambda path,data:path.write_bytes(data))
    for module in (evidence,replay):
        monkeypatch.setattr(module,"_protected_profile",protected)
    from netconsole.storage import v2_catalog_operator_receipt as controls
    monkeypatch.setattr(controls,"_protected_profile",protected)
    monkeypatch.setattr(segment,"_publish_approved_empty_pair",lambda *a,**kw:
        pair._publish_approved_empty_pair(*a,**kw,write_and_flush=lambda path,data:path.write_bytes(data)))
    from_at,before_at="2026-12-21T00:00:00.000Z","2026-12-23T00:00:00.000Z"
    start=history_epoch_millis(from_at)*1_000_000
    before=history_epoch_millis(before_at)*1_000_000
    ticks=deque((start-1,start,before-1,before))
    monkeypatch.setattr(ingress_module,"time_ns",lambda:ticks.popleft())
    monkeypatch.setattr(syslog_tcp_transport,"time_ns",lambda:start+1)
    # Queue all four physical UDP datagrams before the first worker reads;
    # synchronize the two actual transport handoffs to make the single mixed
    # Raw segment deterministic rather than dependent on the busy test host.
    datagrams_queued=Event()
    both_transports=Barrier(2)
    receive=ingress_module.receive_complete_udp_datagram
    def receive_after_queue(sock,max_payload):
        assert datagrams_queued.wait(3)
        return receive(sock,max_payload)
    monkeypatch.setattr(ingress_module,"receive_complete_udp_datagram",receive_after_queue)
    original_handoff=ingress_module.IntegerSyslogIngress._group_handoff_records
    def synchronized_handoff(owner,records,**kwargs):
        both_transports.wait(3)
        return original_handoff(owner,records,**kwargs)
    monkeypatch.setattr(ingress_module.IntegerSyslogIngress,"_group_handoff_records",synchronized_handoff)
    monkeypatch.setattr(ingress_module,"_GROUP_WAIT_SECONDS",0.5)
    token="a"*32;headers={"x-netconsole-session":token};url="/api/v2/integer/syslog"
    scope={"site_id":str(owned.enrollment.site_id),"launch_id":owned.launch_id}
    inside=b"<34>Dec 22 12:00:00 h duplicate\x00\xff"
    primary=b"<34>Dec 22 12:00:00 h other-address"
    with catalog.open_v2_persistent_catalog(owned.enrollment,session_token=token,launch_id=owned.launch_id,
            runtime_admission=owned,live_static_enrollment=owned.live_static_enrollment) as app,TestClient(app) as client:
        assert client.post("/api/v2/integer/runtime/local-source",params=scope,headers=headers,json={"device_id":"11","address_id":"22"}).status_code==200
        status=lambda:client.get(url+"/status",params=scope,headers=headers).json()
        config=SyslogListenerConfig("127.0.0.1",_port(),True,True)
        assert client.put(url+"/config",params=scope,headers=headers,json={**config.as_settings(),
            "expected_revision":status()["saved_listener"]["revision"]}).status_code==200
        assert client.post(url+"/reopen",params=scope,headers=headers).status_code==200
        addr=("127.0.0.1",config.port)
        with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as udp, socket.create_connection(addr,timeout=2,source_address=("127.0.0.2",0)) as tcp:
            udp.bind(("127.0.0.1",0))
            for payload in (b"<34>Dec 20 12:00:00 h before",inside,inside,b"<34>Dec 23 12:00:00 h exclusive-end"):
                udp.sendto(payload,addr)
            datagrams_queued.set()
            tcp.sendall(str(len(primary)).encode()+b" "+primary)
            _wait(lambda:status()["storage"]["sealed_records"]==5)
        stopped=client.post(url+"/stop",params=scope,headers=headers)
        assert stopped.status_code==200,stopped.text
        assert stopped.json()["storage"]["sealed_segments"]==1 and stopped.json()["confirmed_facts"]==5
        assert not ticks
    cold=ProductRuntimeAdmission(owned._selection,owned._receipt,"b"*32)
    query={"site_id":str(cold.enrollment.site_id),"requested_launch_id":cold.launch_id,"device_id":"11","address_id":"22",
           "role":"BACKUP","from_at":from_at,"before_at":before_at,"event_type":"SYSLOG_ALL","format":"json"}
    path="/api/v2/integer/history-index/wmesh-event-export"
    with catalog.open_v2_persistent_catalog(cold.enrollment,session_token=token,launch_id=cold.launch_id,
            runtime_admission=cold,live_static_enrollment=cold.live_static_enrollment) as app,TestClient(app) as client:
        whole=client.get("/api/v2/integer/unattended/history/export",params={k:query[k] for k in
            ("site_id","requested_launch_id","from_at","before_at","format")}|{"operation":"SYSLOG"},headers=headers)
        assert whole.status_code==409 and "截断" in whole.text
        assert client.get(path,params=query).status_code==401
        response=client.get(path,params=query,headers=headers)
        assert response.status_code==200,response.text
        assert int(response.headers["content-length"])==len(response.content)
        assert "netconsole-v2-syslog-messages.json" in response.headers["content-disposition"]
        doc=response.json()
        assert doc["model"]=="netconsole-v2-syslog-message-history"
        assert doc["interval"]=={"from_ns":str(start),"before_ns":str(before),"time_basis":"ORIGINAL_RECEIVED_NS","before_exclusive":True}
        assert doc["summary"]=={"scanned_committed_rows":2,"matched_rows":2,"complete_selected_committed_range":True}
        rows=doc["items"]
        assert [row["received_ns"] for row in rows]==[str(start),str(before-1)]
        assert all(str(row["address_id"])=="22" and base64.b64decode(row["original_payload_base64"])==inside
                   and row["raw_sha256"]==sha256(inside).hexdigest() for row in rows)
        assert len({(row["session_id"],row["raw_stream_id"],row["sequence"]) for row in rows})==2
        assert client.get(path,params=query|{"role":"PRIMARY"},headers=headers).status_code==403
        other=client.get(path,params=query|{"address_id":"21","role":"PRIMARY"},headers=headers)
        assert other.status_code==200 and [base64.b64decode(row["original_payload_base64"]) for row in other.json()["items"]]==[primary]
        assert client.get(path,params=query|{"event_type":"WMESH_ALL"},headers=headers).status_code==409
        full_month=client.get(path,params=query|{"from_at":"2026-12-01T00:00:00.000Z","before_at":"2027-01-01T00:00:00.000Z"},headers=headers)
        assert full_month.status_code==200 and full_month.json()["summary"]["matched_rows"]==4
        assert client.get(path,params=query|{"from_at":"2026-12-01T00:00:00.000Z","before_at":"2027-01-01T00:00:00.001Z"},headers=headers).status_code==409
        for invalid in ({"keyword":"duplicate"},{"mac":"0200-0000-0001"},{"mac_field":"PEER"}):
            assert client.get(path,params=query|invalid,headers=headers).status_code in {400,409}
        with monkeypatch.context() as patch:
            patch.setattr(selected_export,"_PAGE",1)
            assert client.get(path,params=query,headers=headers).content==response.content
            patch.setattr(selected_export,"_MAX_SCAN",1)
            limited=client.get(path,params=query,headers=headers)
            assert limited.status_code==409 and "content-disposition" not in limited.headers
            patch.setattr(selected_export,"_MAX_SCAN",4096)
            patch.setattr(selected_export,"_MAX_BYTES",100)
            oversized=client.get(path,params=query,headers=headers)
            assert oversized.status_code==409 and "content-disposition" not in oversized.headers
        raw_file,=(leaf/"raw"/"syslog").glob("run-*/*.raw")
        original=raw_file.read_bytes()
        try:
            raw_file.write_bytes(original+b"fixture tamper")
            damaged=client.get(path,params=query,headers=headers)
            assert damaged.status_code in {403,409,503} and "content-disposition" not in damaged.headers
        finally:
            raw_file.write_bytes(original)


def test_enrolled_syslog_literal_protocol_filters_paginate_exact_cold_committed_facts(monkeypatch,tmp_path,enrolled):
    """Actual same-address TCP/UDP and equal-ns ties across independent days."""
    import sqlite3
    from test_v2_product_runtime_heartbeat import seed_runtime_heartbeat_catalog as seed
    from netconsole.backend import v2_product_runtime_syslog_history as replay
    from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission
    from netconsole.services.ground_unattended import integer_syslog_ingress as ingress
    from netconsole.services.local_network_services import syslog_tcp_transport as tcp_transport
    def two_loopbacks(directory):
        seed(directory,first_primary="127.0.0.2")
    monkeypatch.setattr("test_v2_product_runtime_heartbeat.seed_runtime_heartbeat_catalog",two_loopbacks)
    owned,leaf,control,pin,protected=runtime_site_fixture(monkeypatch,tmp_path,enrolled,writable_receipt=True)
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE","desktop")
    for module in (raw,history,segment):monkeypatch.setattr(module,"pin_persistent_windows_root",pin)
    for module in (raw,evidence):monkeypatch.setattr(module,"_write_marker_handle",lambda path,data:path.write_bytes(data))
    for module in (evidence,replay):monkeypatch.setattr(module,"_protected_profile",protected)
    monkeypatch.setattr(segment,"_publish_approved_empty_pair",lambda *a,**kw:pair._publish_approved_empty_pair(
        *a,**kw,write_and_flush=lambda path,data:path.write_bytes(data)))
    ticks=[1766275200000000000]
    for module in (ingress,tcp_transport):monkeypatch.setattr(module,"time_ns",lambda:ticks[0])
    token="a"*32;headers={"x-netconsole-session":token};url="/api/v2/integer/syslog"
    scope={"site_id":str(owned.enrollment.site_id),"launch_id":owned.launch_id}
    with catalog.open_v2_persistent_catalog(owned.enrollment,session_token=token,launch_id=owned.launch_id,
            runtime_admission=owned,live_static_enrollment=owned.live_static_enrollment) as app,TestClient(app) as client:
        assert client.post("/api/v2/integer/runtime/local-source",params=scope,headers=headers,json={"device_id":"11","address_id":"22"}).status_code==200
        for day in range(2):
            ticks[0]=1766275200000000000+day*86400*10**9
            status=lambda:client.get(url+"/status",params=scope,headers=headers).json()
            config=SyslogListenerConfig("127.0.0.1",_port(),True,True)
            assert client.put(url+"/config",params=scope,headers=headers,json={**config.as_settings(),
                "expected_revision":status()["saved_listener"]["revision"]}).status_code==200
            assert client.post(url+"/reopen",params=scope,headers=headers).status_code==200
            destination=("127.0.0.1",config.port)
            def payload(text):return f"<34>Dec 22 12:00:00 host {text}".encode()
            with socket.create_connection(destination,timeout=2,source_address=("127.0.0.1",0)) as tcp, socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as udp, socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as other:
                udp.bind(("127.0.0.1",0));other.bind(("127.0.0.2",0))
                for text in (f"error%literal-{day}",f"errorXliteral-{day}",f"error%literal-{day}",f"ERROR%literal-{day}"):
                    udp.sendto(payload(text),destination)
                text=payload(f"error%literal-tcp-{day}")
                tcp.sendall(str(len(text)).encode()+b" "+text)
                other.sendto(payload(f"error%literal-other-{day}"),destination)
            _wait(lambda:status()["storage"]["sealed_records"]==6)
            stopped=client.post(url+"/stop",params=scope,headers=headers)
            assert stopped.status_code==200 and stopped.json()["confirmed_facts"]==6,stopped.text
    cold=ProductRuntimeAdmission(owned._selection,owned._receipt,"b"*32)
    low,high=runtime_syslog_test_receive_bounds(leaf)
    base={"site_id":str(cold.enrollment.site_id),"requested_launch_id":cold.launch_id,"device_id":"11","address_id":"22",
        "received_from_ns":str(low),"received_before_ns":str(high+1),"limit":1}
    endpoint="/api/v2/integer/history-index/syslog-facts"
    with catalog.open_v2_persistent_catalog(cold.enrollment,session_token=token,launch_id=cold.launch_id,
            runtime_admission=cold,live_static_enrollment=cold.live_static_enrollment) as app,TestClient(app) as client:
        def pages(selection):
            cursor={};results=[]
            while True:
                response=client.get(endpoint,params=selection|cursor,headers=headers)
                assert response.status_code==200,response.text
                body=response.json();results.extend(body["items"])
                if not body["has_more"]:return results
                cursor={f"after_{key}":str(value) for key,value in body["next_cursor"].items()}
                assert len(results)<=12
        chosen=base|{"transport":"UDP","keyword":"error%literal"}
        results=pages(chosen)
        assert [row["message"] for row in results]==["error%literal-0"]*2+["error%literal-1"]*2
        assert [row["received_ns"] for row in results]==[str(low)]*2+[str(high)]*2
        assert len({(row["session_id"],row["raw_stream_id"],row["sequence"]) for row in results})==4
        assert all(row["transport"]=="UDP" and str(row["address_id"])=="22" for row in results)
        first=client.get(endpoint,params=chosen,headers=headers).json()
        assert first["filter"]=={"transport":"UDP","keyword":"error%literal"}
        cursor={f"after_{key}":str(value) for key,value in first["next_cursor"].items()}
        assert client.get(endpoint,params=chosen|cursor|{"transport":"TCP"},headers=headers).status_code==403
        assert client.get(endpoint,params=chosen|cursor|{"keyword":"ERROR%literal"},headers=headers).status_code==403
        assert len(pages(base|{"transport":"TCP","keyword":"error%literal"}))==2
        assert len(pages(base|{"transport":"UDP"}))==8
        assert len(pages(base|{"keyword":"error%literal"}))==6
        assert len(pages(base))==10
        assert len(pages(base|{"keyword":"no literal match"}))==0
        for invalid in ({"transport":"tcp"},{"keyword":"x"*129},{"keyword":"bad\x00text"}):
            assert client.get(endpoint,params=base|invalid,headers=headers).status_code==400

        row = results[1]
        raw_evidence = row["raw_evidence"]
        exact = {f"raw_{key}": str(row[key]) for key in ("run_id", "segment_id", "session_id", "sequence", "received_ns", "origin")}
        exact.update(raw_stream_id=str(row["raw_stream_id"]), raw_sha256=raw_evidence["sha256"],
                     segment_receipt_sha256=raw_evidence["segment_receipt_sha256"])
        packet = client.get(endpoint, params=chosen | cursor | exact, headers=headers)
        assert packet.status_code == 200, packet.text
        assert packet.content == payload("error%literal-0")
        assert raw_evidence["size"] == len(packet.content)
        assert packet.headers["content-type"] == "application/octet-stream"
        assert packet.headers["cache-control"] == "no-store"
        assert packet.headers["x-netconsole-raw-payload-sha256"] == raw_evidence["sha256"]
        assert packet.headers["x-netconsole-raw-receipt-sha256"] == raw_evidence["segment_receipt_sha256"]
        assert client.get(endpoint, params=chosen | exact, headers=headers).status_code == 403
        assert client.get(endpoint, params=chosen | cursor | {"raw_sequence": exact["raw_sequence"]}, headers=headers).status_code == 400
        for mismatch in ({"raw_session_id": "999"}, {"raw_stream_id": "999"}, {"raw_sequence": "999"},
                         {"raw_run_id": "999"}, {"raw_segment_id": "999"}, {"raw_received_ns": str(low + 1)},
                         {"raw_origin": "MACHINE_RETURN"}, {"raw_sha256": "0" * 64}, {"segment_receipt_sha256": "0" * 64},
                         {"address_id": "23"}, {"device_id": "999"}):
            rejected = client.get(endpoint, params=chosen | cursor | exact | mismatch, headers=headers)
            assert rejected.status_code == 403, (mismatch, rejected.text)
        assert client.get(endpoint, params=chosen | cursor | exact | {"site_id": "999"}, headers=headers).status_code == 409
        assert client.get(endpoint, params=chosen | cursor | exact | {"requested_launch_id": "c" * 32}, headers=headers).status_code == 409
        assert client.get(endpoint, params=chosen | cursor | exact).status_code == 401


def test_selected_unassociated_export_keeps_source_and_saved_state_independent(monkeypatch,tmp_path,enrolled):
    """One real IP changes from unmapped to ambiguous; old immutable facts are never remapped."""
    import sqlite3,base64
    from contextlib import closing
    from hashlib import sha256
    from netconsole.backend import v2_product_runtime_syslog_history as replay, v2_wmesh_event_export as exporter
    from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission
    from netconsole.storage import v2_catalog_operator_receipt as controls
    owned,leaf,control,pin,protected=runtime_site_fixture(monkeypatch,tmp_path,enrolled,writable_receipt=True)
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE","desktop")
    for module in (raw,history,segment):monkeypatch.setattr(module,"pin_persistent_windows_root",pin)
    for module in (raw,evidence):monkeypatch.setattr(module,"_write_marker_handle",lambda path,data:path.write_bytes(data))
    for module in (evidence,replay,controls):monkeypatch.setattr(module,"_protected_profile",protected)
    monkeypatch.setattr(segment,"_publish_approved_empty_pair",lambda *a,**kw:pair._publish_approved_empty_pair(
        *a,**kw,write_and_flush=lambda path,data:path.write_bytes(data)))
    token="a"*32;headers={"x-netconsole-session":token};url="/api/v2/integer/syslog"
    scope={"site_id":str(owned.enrollment.site_id),"launch_id":owned.launch_id}
    samples={}
    history_endpoint = "/api/v2/integer/history-index/syslog-unassociated-facts"
    raw_endpoint = "/api/v2/integer/history-index/syslog-facts"

    def raw_selection(row):
        return {**{f"raw_{key}": str(row[key]) for key in ("run_id", "segment_id", "session_id", "sequence", "received_ns", "origin")},
                "raw_stream_id": str(row["raw_stream_id"]), "raw_sha256": row["raw_evidence"]["sha256"],
                "segment_receipt_sha256": row["raw_evidence"]["segment_receipt_sha256"]}

    previous_raw = None
    with catalog.open_v2_persistent_catalog(owned.enrollment,session_token=token,launch_id=owned.launch_id,
            runtime_admission=owned,live_static_enrollment=owned.live_static_enrollment) as app,TestClient(app) as client:
        assert client.post("/api/v2/integer/runtime/local-source",params=scope,headers=headers,json={"device_id":"11","address_id":"22"}).status_code==200
        for expected in ("UNMAPPED","AMBIGUOUS"):
            if expected=="AMBIGUOUS":
                # Publish the synthetic ambiguous addresses as a new approved
                # generation without touching old Facts or the local source.
                from test_v2_persistent_syslog_raw_run import set_synthetic_syslog_ambiguous_source
                with owned.metadata_writer().open(runtime=owned) as writer:
                    writer.mutate(lambda site: set_synthetic_syslog_ambiguous_source(site.directory))
            status=lambda:client.get(url+"/status",params=scope,headers=headers).json()
            config=SyslogListenerConfig("127.0.0.1",_port(),True,True)
            assert client.put(url+"/config",params=scope,headers=headers,json={**config.as_settings(),
                "expected_revision":status()["saved_listener"]["revision"]}).status_code==200
            assert client.post(url+"/reopen",params=scope,headers=headers).status_code==200
            if previous_raw is not None:
                blocked = client.get(raw_endpoint, params=previous_raw, headers=headers)
                assert blocked.status_code in {403,503} and blocked.headers["content-type"] == "application/json"
            destination=("127.0.0.1",config.port)
            samples[expected]=(f"<34>Dec 22 12:00:00 host {expected}-TCP".encode(),f"<34>Dec 22 12:00:00 host {expected}-UDP".encode()+b"\x00\xff")
            tcp_text,udp_text=samples[expected]
            with socket.create_connection(destination,timeout=2,source_address=("127.0.0.3",0)) as tcp, socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as udp, socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as other:
                udp.bind(("127.0.0.3",0));other.bind(("127.0.0.4",0))
                tcp.sendall(str(len(tcp_text)).encode()+b" "+tcp_text)
                udp.sendto(udp_text,destination)
                other.sendto(b"<34>Dec 22 12:00:00 other-source",destination)
            _wait(lambda:status()["storage"]["sealed_records"]==3)
            active_export=client.get("/api/v2/integer/history-index/syslog-unassociated-export",params={
                "site_id":scope["site_id"],"requested_launch_id":scope["launch_id"],"source_ip":"127.0.0.3",
                "mapping_state":expected,"from_at":"2026-12-01T00:00:00.000Z","before_at":"2027-01-01T00:00:00.000Z","format":"json"},headers=headers)
            assert active_export.status_code in {403,409,503} and "content-disposition" not in active_export.headers
            stopped=client.post(url+"/stop",params=scope,headers=headers)
            assert stopped.status_code==200 and stopped.json()["confirmed_facts"]==3,stopped.text
            if expected == "UNMAPPED":
                low, high = runtime_syslog_test_receive_bounds(leaf)
                current_query = {"site_id": scope["site_id"], "requested_launch_id": scope["launch_id"],
                                 "source_ip": "127.0.0.3", "mapping_state": expected,
                                 "received_from_ns": str(low), "received_before_ns": str(high + 1)}
                current_page = client.get(history_endpoint, params=current_query, headers=headers)
                assert current_page.status_code == 200, current_page.text
                previous_raw = current_query | raw_selection(current_page.json()["items"][0])
    cold=ProductRuntimeAdmission(owned._selection,owned._receipt,"b"*32)
    low,high=runtime_syslog_test_receive_bounds(leaf)
    from datetime import UTC,datetime
    utc=lambda n:datetime.fromtimestamp(n/1000,UTC).isoformat(timespec="milliseconds").replace("+00:00","Z")
    base={"site_id":str(cold.enrollment.site_id),"requested_launch_id":cold.launch_id,"source_ip":"127.0.0.3",
          "from_at":utc(low//1_000_000),"before_at":utc(high//1_000_000+1),"format":"json"}
    endpoint="/api/v2/integer/history-index/syslog-unassociated-export"
    # Populate the same TEST History with the shape of older archive Facts.
    # The archived rows have no native collection index and share the first
    # native receive timestamp and source. Verify the seek on that timestamp.
    archived_run = 1001
    with closing(sqlite3.connect(leaf / "history.sqlite3")) as db, db:
        captured = db.execute("SELECT * FROM syslog_facts WHERE source_ip=? AND mapping_state='UNMAPPED' "
                              "ORDER BY received_ns,session_id,raw_stream_id,sequence", ("127.0.0.3",)).fetchall()
        assert len(captured) == 2
        archived = [(archived_run, archived_run, i, archived_run, 1, *captured[0][5:11], "e"*64,
                     *captured[0][12:16], "archived WMESH", *captured[0][17:]) for i in (1, 2)]
        db.executemany("INSERT INTO syslog_facts VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", archived)
    with catalog.open_v2_persistent_catalog(cold.enrollment,session_token=token,launch_id=cold.launch_id,
            runtime_admission=cold,live_static_enrollment=cold.live_static_enrollment) as app,TestClient(app) as client:
        history_query = {key: base[key] for key in ("site_id", "requested_launch_id", "source_ip")}
        history_query.update(mapping_state="UNMAPPED", limit=1, received_from_ns=str(low), received_before_ns=str(high+1))
        first = client.get(history_endpoint, params=history_query, headers=headers)
        assert first.status_code == 200, first.text
        page = first.json()
        assert page["has_more"] and page["items"][0]["origin"] == "NATIVE_CAPTURE"
        cursor = {f"after_{key}": value for key, value in page["next_cursor"].items()}
        continued = client.get(history_endpoint, params=history_query | cursor, headers=headers)
        assert continued.status_code == 200, continued.text
        tail = continued.json()
        assert len(tail["items"]) == 1 and not tail["has_more"] and tail["next_cursor"] is None
        assert tail["items"][0]["origin"] == "NATIVE_CAPTURE"
        assert tail["items"][0]["sequence"] != page["items"][0]["sequence"]
        for replay_page, seek in ((page, {}), (tail, cursor)):
            row = replay_page["items"][0]
            raw_query = history_query | seek | raw_selection(row)
            verified = client.get(raw_endpoint, params=raw_query, headers=headers)
            payload = samples["UNMAPPED"][row["transport"] == "UDP"]
            assert verified.status_code == 200 and verified.content == payload
            assert verified.headers["x-netconsole-raw-payload-sha256"] == sha256(payload).hexdigest()
            assert verified.headers["x-netconsole-raw-receipt-sha256"] == raw_query["segment_receipt_sha256"]
            assert verified.headers["content-type"] == "application/octet-stream" and verified.headers["cache-control"] == "no-store"
        assert client.get(raw_endpoint, params=history_query | raw_selection(tail["items"][0]), headers=headers).status_code == 403
        assert client.get(raw_endpoint, params=raw_query).status_code == 401
        for change, code in (
            ({"site_id": "999"}, 409), ({"requested_launch_id": "d" * 32}, 409),
            ({"source_ip": "127.0.0.4"}, 403), ({"mapping_state": "AMBIGUOUS"}, 403),
            ({"mapping_state": "MAPPED"}, 400), ({"device_id": "11", "address_id": "22"}, 400),
            ({"run_id": str(row["run_id"])}, 400), ({"transport": row["transport"]}, 400),
            ({"raw_segment_id": "99"}, 403), ({"raw_sequence": "99"}, 403), ({"raw_origin": "MACHINE_RETURN"}, 403),
            ({"raw_sha256": "e" * 64}, 403), ({"segment_receipt_sha256": "e" * 64}, 403),
        ):
            denied = client.get(raw_endpoint, params=raw_query | change, headers=headers)
            assert denied.status_code == code, denied.text
        excluded_cursor = {"after_received_ns": str(captured[0][8]), "after_session_id": archived_run,
                           "after_raw_stream_id": archived_run, "after_sequence": 1}
        assert client.get(history_endpoint, params=history_query | excluded_cursor, headers=headers).status_code == 403
        whole_site_query = {key: base[key] for key in ("site_id", "requested_launch_id", "from_at", "before_at")}
        whole_site = client.get("/api/v2/integer/unattended/history/export", headers=headers,
                                params=whole_site_query | {"operation": "SYSLOG"})
        assert whole_site.status_code == 200, whole_site.text
        assert whole_site.json()["summary"]["facts"] == 6
        for expected,payloads in samples.items():
            params=base|{"mapping_state":expected}
            response=client.get(endpoint,params=params,headers=headers)
            assert response.status_code==200,response.text
            assert "netconsole-v2-syslog-unassociated.json" in response.headers["content-disposition"]
            assert int(response.headers["content-length"])==len(response.content)
            doc=response.json()
            assert doc["model"]=="netconsole-v2-syslog-unassociated-history"
            assert doc["source_ip"]=="127.0.0.3" and doc["mapping_state"]==expected and "current_catalog_role" not in doc
            assert doc["summary"]=={"scanned_committed_rows":2,"matched_rows":2,"complete_selected_committed_range":True}
            assert {row["transport"] for row in doc["items"]}=={"TCP","UDP"}
            assert all(row["device_id"] is None and row["address_id"] is None and row["mapping_state"]==expected and row["source_ip"]=="127.0.0.3" for row in doc["items"])
            assert {base64.b64decode(row["original_payload_base64"]) for row in doc["items"]}==set(payloads)
            assert {row["raw_sha256"] for row in doc["items"]}=={sha256(payload).hexdigest() for payload in payloads}
            with monkeypatch.context() as patch:
                patch.setattr(exporter,"_PAGE",1)
                assert client.get(endpoint,params=params,headers=headers).content==response.content
                patch.setattr(exporter,"_MAX_SCAN",1)
                limited=client.get(endpoint,params=params,headers=headers)
                assert limited.status_code==409 and "content-disposition" not in limited.headers
                patch.setattr(exporter,"_MAX_SCAN",4096);patch.setattr(exporter,"_MAX_BYTES",100)
                oversized=client.get(endpoint,params=params,headers=headers)
                assert oversized.status_code==409 and "content-disposition" not in oversized.headers
        assert client.get(endpoint,params=base|{"mapping_state":"UNMAPPED"}).status_code==401
        assert client.get(endpoint,params=base|{"mapping_state":"UNMAPPED","requested_launch_id":"c"*32},headers=headers).status_code==409
        for invalid in ({"mapping_state":"MAPPED"},{"source_ip":"127.000.0.3"},{"device_id":"11"},{"role":"PRIMARY"},{"keyword":"raw"}):
            assert client.get(endpoint,params=base|{"mapping_state":"UNMAPPED"}|invalid,headers=headers).status_code==400
        other=client.get(endpoint,params=base|{"source_ip":"127.0.0.4","mapping_state":"UNMAPPED"},headers=headers)
        assert other.status_code==200 and other.json()["summary"]["matched_rows"]==2
        row=doc["items"][0]
        ambiguous_query = history_query | {"mapping_state": "AMBIGUOUS"}
        ambiguous_page = client.get(history_endpoint, params=ambiguous_query, headers=headers)
        assert ambiguous_page.status_code == 200, ambiguous_page.text
        ambiguous_row = ambiguous_page.json()["items"][0]
        ambiguous_raw = ambiguous_query | raw_selection(ambiguous_row)
        verified_ambiguous = client.get(raw_endpoint, params=ambiguous_raw, headers=headers)
        assert verified_ambiguous.status_code == 200
        assert verified_ambiguous.content == samples["AMBIGUOUS"][ambiguous_row["transport"] == "UDP"]
        path=leaf/"raw"/"syslog"/f'run-{row["run_id"]}-session-{row["session_id"]}-stream-{row["raw_stream_id"]}'/f'{row["segment_id"]}.raw'
        initial=path.read_bytes()
        try:
            path.write_bytes(initial+b"fixture tamper")
            damaged=client.get(endpoint,params=base|{"mapping_state":"AMBIGUOUS"},headers=headers)
            assert damaged.status_code in {403,409,503} and "content-disposition" not in damaged.headers
            damaged_raw = client.get(raw_endpoint, params=ambiguous_raw, headers=headers)
            assert damaged_raw.status_code in {403,503} and damaged_raw.headers["content-type"] == "application/json"
        finally:path.write_bytes(initial)


@pytest.mark.parametrize("case", ["bound", "old_proof", "wrong_task", "bounded", "marker_only", "marker_wrong_launch",
                                     "partial_raw_close", "busy_released", "busy_held", "busy_proof_changed",
                                     "retired_writer", "retired_writer_damaged_raw"])
def test_native_syslog_abandoned_confirmed_segment_preserves_actual_task_without_inventing_archive(monkeypatch,tmp_path,enrolled,case):
    """Recover actual socket ingress and durable Raw evidence after simulated process loss."""
    import sqlite3
    from contextlib import closing
    from netconsole.backend import v2_product_runtime_syslog_history as replay
    from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission
    from netconsole.application.rail_transit import v2_integer_syslog_desktop as desktop
    from netconsole.repositories.v2_persistent_collection_tasks import read_native_syslog_abandoned_prefix
    from hashlib import sha256
    owned,leaf,control,pin,protected=runtime_site_fixture(monkeypatch,tmp_path,enrolled,writable_receipt=True)
    partial_close = case == "partial_raw_close"
    interrupted_close = case in {"marker_only", "marker_wrong_launch", "partial_raw_close"}
    segment_count = 2 if case == "bounded" or partial_close else 1
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE","desktop")
    for module in (raw,history,segment):monkeypatch.setattr(module,"pin_persistent_windows_root",pin)
    for module in (raw,evidence):monkeypatch.setattr(module,"_write_marker_handle",lambda path,data:path.write_bytes(data))
    for module in (evidence,replay):monkeypatch.setattr(module,"_protected_profile",protected)
    monkeypatch.setattr(segment,"_publish_approved_empty_pair",lambda *a,**kw:pair._publish_approved_empty_pair(
        *a,**kw,write_and_flush=lambda path,data:path.write_bytes(data)))
    finish_raw_batch = raw.finish_native_syslog_raw_batch

    def interrupt_batch(site, entries):
        if partial_close and entries[0].raw_locator.endswith("/1.raw"):
            return finish_raw_batch(site, entries)
        raise OSError("fixture process loss before Raw Task finalization")

    def process_loss(self,*,clean):
        if self.writer is None:
            return
        # Simulate OS handle loss without the normal Python close/abort
        # callbacks. Not an OS subprocess-kill claim; actual socket/Raw/SQLite
        # writes already completed, all volatile writer state is discarded.
        try:
            if interrupted_close:
                self.writer.close()
        finally:
            self.writer = None
            self.resources.close()
            self.stop_failed = True
        raise OSError("fixture process loss before Raw close")
    headers={"x-netconsole-session":"a"*32};url="/api/v2/integer/syslog"
    scope={"site_id":str(owned.enrollment.site_id),"launch_id":owned.launch_id}
    config=SyslogListenerConfig("127.0.0.1",_port(),True,True)
    with monkeypatch.context() as loss:
        loss.setattr(desktop._NativeRunHandoff,"finish",process_loss)
        if interrupted_close:
            loss.setattr(raw,"finish_native_syslog_raw_batch",interrupt_batch)
        if partial_close:
            loss.setattr(raw, "NATIVE_SYSLOG_RAW_FINALIZATION_BATCH", 1)
        with pytest.raises(RuntimeError,match="Syslog owner drain remains unconfirmed"), catalog.open_v2_persistent_catalog(
                owned.enrollment,session_token="a"*32,launch_id=owned.launch_id,runtime_admission=owned,
                live_static_enrollment=owned.live_static_enrollment) as app,TestClient(app) as client:
            assert client.post("/api/v2/integer/runtime/local-source",params=scope,headers=headers,json={"device_id":"11","address_id":"22"}).status_code==200
            status=lambda:client.get(url+"/status",params=scope,headers=headers).json()
            assert client.put(url+"/config",params=scope,headers=headers,json={**config.as_settings(),
                "expected_revision":status()["saved_listener"]["revision"]}).status_code==200
            assert client.post(url+"/reopen",params=scope,headers=headers).status_code==200
            with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as udp:
                for step in range(segment_count):
                    udp.sendto(f"<34>Dec 22 12:00:00 host process-loss-{step}".encode(),("127.0.0.1",config.port))
                    _wait(lambda:status()["traffic"]["UDP"]["raw_confirmed_records"]==step+1)
            assert status()["confirmed_facts"]==0
            assert client.post(url+"/stop",params=scope,headers=headers).status_code==503
            assert owned.collector_guard_drained
    old_run,=(leaf/"raw"/"syslog").glob("run-*")
    original={path.name:path.read_bytes() for path in old_run.iterdir()}
    expected_files = {"1.raw", "1.receipt"}
    if segment_count == 2:
        expected_files.update(("2.raw", "2.receipt"))
    if interrupted_close:
        expected_files.add("run.closed")
    assert set(original) == expected_files
    assert not list(control.glob("syslog-runtime-*-closed.proof"))
    target_segment = 2 if partial_close else 1
    proof,=control.glob(f"syslog-runtime-*-{target_segment}.proof")
    image=json.loads(proof.read_bytes());assert image["schema"]==2
    from test_v2_persistent_syslog_raw_run import synthetic_syslog_admission_state, synthetic_syslog_task_state, set_synthetic_syslog_history_stamp
    prefix_rows = []
    if partial_close:
        first_task, _, first_state = synthetic_syslog_admission_state(leaf)
        assert first_state == "RAW_ONLY"
        task, session = int(image["task_id"]), int(image["task_session_id"])
        assert task != first_task
        state = synthetic_syslog_task_state(leaf, task)
        prefix_rows = [("RAW_ONLY", f"syslog/{old_run.name}/1.raw")]
    else:
        task, session, state = synthetic_syslog_admission_state(leaf)
    assert state=="RUNNING" and int(image["task_id"])==task and int(image["task_session_id"])==session
    assert runtime_syslog_finalization_rows(leaf)==([],prefix_rows)
    if case=="old_proof":
        image["schema"]=1;del image["task_id"];del image["task_session_id"]
        proof.write_bytes(segment._canonical(image))
    elif case=="wrong_task":
        image["task_session_id"]=session+999
        proof.write_bytes(segment._canonical(image))
    before_proof=proof.read_bytes()
    if case=="bounded" or partial_close:
        monkeypatch.setattr(replay,"_ABANDONED_SEGMENT_BUDGET",1)
    if interrupted_close:
        from netconsole.backend import v2_product_runtime_syslog as runtime_syslog
        monkeypatch.setattr(runtime_syslog, "_ABANDONED_RUN_BUDGET", 1)
    run_id = int(old_run.name.split("-")[1])
    close_prefix = f"syslog-runtime-site-{owned.enrollment.site_id}-run-{run_id}"
    if case == "marker_wrong_launch":
        # Inert name collision. The real launch's close proof remains absent.
        (control / f"{close_prefix}-{'f' * 32}-closed.proof").mkdir()
    retired_writer = case.startswith("retired_writer")
    if retired_writer:
        monkeypatch.setattr(ProductRuntimeAdmission, "recovered_writer_launch_id", property(
            lambda self: owned.launch_id if self.launch_id == "b" * 32 else None,
        ), raising=False)
        if case == "retired_writer_damaged_raw":
            (old_run / "1.raw").write_bytes(original["1.raw"] + b"fixture damage")
    restarted=ProductRuntimeAdmission(owned._selection,owned._receipt,"b"*32)
    if case == "retired_writer_damaged_raw":
        assert synthetic_syslog_task_state(leaf, task) == "RUNNING"
        (old_run / "1.raw").write_bytes(original["1.raw"])
        assert replay.recover_verified_writer_syslog(restarted)["abandoned_confirmed_segments"] == 1
    recoverable = retired_writer or interrupted_close or case in {"bound", "bounded", "busy_released"}
    scope={"site_id":str(restarted.enrollment.site_id),"launch_id":restarted.launch_id}
    with catalog.open_v2_persistent_catalog(restarted.enrollment,session_token="a"*32,launch_id=restarted.launch_id,
            runtime_admission=restarted,live_static_enrollment=restarted.live_static_enrollment) as app,TestClient(app) as client:
        if retired_writer:
            item, payload = replay.read_enrolled_syslog_task_raw(restarted, task)
            path = f"/api/v2/integer/tasks/history/{task}/raw"
            task_scope = {"site_id": scope["site_id"], "requested_launch_id": scope["launch_id"]}
            def summary():
                response = client.get("/api/v2/integer/tasks/history", params=task_scope | {"operation": "SYSLOG"}, headers=headers)
                assert response.status_code == 200
                entry, = response.json()["items"]
                assert (int(entry["task_id"]), int(entry["session_id"]), entry["outcome"]) == (task, session, "DRAIN_UNCONFIRMED")
                return entry
            assert summary()["raw_receipt_sha256"] == item.raw_receipt_sha256
            select = task_scope | {"session_id": str(session), "receipt_sha256": item.raw_receipt_sha256}
            response = client.get(path, params=select, headers=headers)
            assert response.status_code == 200 and response.content == payload == original["1.raw"]
            assert client.get(path, params=select | {"session_id": str(session + 999)}, headers=headers).status_code == 409
            assert client.get(path, params=select | {"receipt_sha256": "f" * 64}, headers=headers).status_code == 409
            interrupted_proof = control / f"{close_prefix}-{owned.launch_id}-interrupted.proof"
            original_interrupted = interrupted_proof.read_bytes()
            interrupted_proof.write_bytes(original_interrupted + b"fixture damage")
            try:
                assert summary()["raw_receipt_sha256"] is None
                assert client.get(path, params=select, headers=headers).status_code == 409
            finally:
                interrupted_proof.write_bytes(original_interrupted)
        if partial_close:
            with restarted.hold_site() as (site, _, __):
                assert read_native_syslog_abandoned_prefix(site, run_id) == 1
            stamp = set_synthetic_syslog_history_stamp(leaf, first_task)
            try:
                with restarted.hold_site() as (site, _, __):
                    assert read_native_syslog_abandoned_prefix(site, run_id) == 0
            finally:
                set_synthetic_syslog_history_stamp(leaf, first_task, stamp=stamp)
        if case.startswith("busy_"):
            attempts = []
            finish = replay.finish_collection_task
            tasks_uri = (leaf / "tasks.sqlite3").as_uri() + "?mode=ro"
            with closing(sqlite3.connect(tasks_uri, uri=True, isolation_level=None, check_same_thread=False)) as reader:
                reader.execute("BEGIN")
                assert reader.execute("SELECT state FROM tasks WHERE task_id=?", (task,)).fetchone() == ("RUNNING",)

                def record_terminal_attempt(site, admission, **kwargs):
                    assert (admission.task_id, admission.session_id) == (task, session)
                    try:
                        finish(site, admission, **kwargs)
                    except sqlite3.OperationalError as exc:
                        assert exc.sqlite_errorcode == sqlite3.SQLITE_BUSY
                        attempts.append("busy")
                        raise
                    attempts.append("committed")

                def release_at_retry(seconds):
                    assert seconds == 0.05 and attempts == ["busy"]
                    if case != "busy_held":
                        reader.rollback()
                    if case == "busy_proof_changed":
                        proof.write_bytes(before_proof[:-1])

                with monkeypatch.context() as contention:
                    contention.setattr(replay, "finish_collection_task", record_terminal_attempt)
                    contention.setattr(replay, "sleep", release_at_retry)
                    started = client.post(url + "/reopen", params=scope, headers=headers)
            assert attempts == {"busy_released": ["busy", "committed"], "busy_held": ["busy", "busy"],
                                "busy_proof_changed": ["busy"]}[case]
            if case == "busy_proof_changed":
                assert proof.read_bytes() == before_proof[:-1]
                proof.write_bytes(before_proof)
        else:
            started = client.post(url + "/reopen", params=scope, headers=headers)
        assert started.status_code==200,started.text
        recovery=started.json()["finalization_recovery"]
        assert recovery["abandoned_recovery_state"]=="UNCONFIRMED"
        assert recovery["abandoned_confirmed_segments"]==(1 if recoverable and not retired_writer else 0)
        if case in {"bounded", "busy_held", "busy_proof_changed"}:
            assert recovery["abandoned_more_segments"]
        state=synthetic_syslog_task_state(leaf, task)
        assert state==("DRAIN_UNCONFIRMED" if recoverable else "RUNNING")
        if recoverable:
            with restarted.hold_site() as (site,_,__):
                item=replay.read_collection_history_task(site,task)
                assert item.outcome=="DRAIN_UNCONFIRMED" and item.fact_count==1
                assert (item.task_id, item.session_id) == (task, session)
                assert item.raw_receipt_sha256==sha256(original[f"{target_segment}.receipt"]).hexdigest()
            if not retired_writer:
                with pytest.raises(PermissionError, match="not independently sealed"):
                    replay.read_enrolled_syslog_task_raw(restarted, task)
        assert client.post(url+"/stop",params=scope,headers=headers).status_code==200
        if interrupted_close:
            again = client.post(url + "/reopen", params=scope, headers=headers)
            assert again.status_code == 200, again.text
            second_recovery = again.json()["finalization_recovery"]
            assert second_recovery["abandoned_recovery_state"] == "UNCONFIRMED"
            assert second_recovery["abandoned_confirmed_segments"] == 0
            assert not second_recovery["abandoned_more_segments"]
            assert client.post(url + "/stop", params=scope, headers=headers).status_code == 200
    if case=="bounded":
        third=ProductRuntimeAdmission(owned._selection,owned._receipt,"c"*32)
        scope={"site_id":str(third.enrollment.site_id),"launch_id":third.launch_id}
        with catalog.open_v2_persistent_catalog(third.enrollment,session_token="a"*32,launch_id=third.launch_id,
                runtime_admission=third,live_static_enrollment=third.live_static_enrollment) as app,TestClient(app) as client:
            run_id=int(old_run.name.split("-")[1])
            with third.hold_site() as (site,_,__):
                assert read_native_syslog_abandoned_prefix(site,run_id)==1
            # Corrupt only the isolated fixture's cross-domain terminal
            # timestamp. Cursor may not skip divergent Tasks/History rows.
            stamp = set_synthetic_syslog_history_stamp(leaf, task)
            try:
                with third.hold_site() as (site,_,__):
                    assert read_native_syslog_abandoned_prefix(site,run_id)==0
            finally:
                set_synthetic_syslog_history_stamp(leaf, task, stamp=stamp)
            next_run=client.post(url+"/reopen",params=scope,headers=headers)
            assert next_run.status_code==200,next_run.text
            assert next_run.json()["finalization_recovery"]["abandoned_confirmed_segments"]==1
            with third.hold_site() as (site,_,__):
                assert read_native_syslog_abandoned_prefix(site,int(old_run.name.split("-")[1]))==2
            assert client.post(url+"/stop",params=scope,headers=headers).status_code==200
    assert {path.name:path.read_bytes() for path in old_run.iterdir()}==original
    if retired_writer:
        third = ProductRuntimeAdmission(owned._selection, owned._receipt, "c" * 32)
        assert replay.read_enrolled_syslog_task_raw(third, task) == (item, original["1.raw"])
    assert proof.read_bytes()==before_proof
    assert not (control / f"{close_prefix}-{owned.launch_id}-closed.proof").exists()
    rows,history_rows=runtime_syslog_finalization_rows(leaf)
    assert history_rows[:len(prefix_rows)] == prefix_rows
    expected_outcomes = [item[0] for item in prefix_rows]
    if recoverable:
        expected_outcomes.extend(["DRAIN_UNCONFIRMED"] * (2 if case == "bounded" else 1))
    assert rows==[] and [item[0] for item in history_rows]==expected_outcomes


@pytest.mark.parametrize("paging", ["same_page", "next_launch", "torn_cursor"])
def test_native_syslog_abandoned_recovery_skips_damaged_newer_run(monkeypatch, tmp_path, enrolled, paging):
    from hashlib import sha256

    from netconsole.application.rail_transit import v2_integer_syslog_desktop as desktop
    from netconsole.backend import v2_product_runtime_syslog_history as replay
    from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission
    from test_v2_persistent_syslog_raw_run import synthetic_syslog_task_state

    owned, leaf, control, pin, protected = runtime_site_fixture(monkeypatch, tmp_path, enrolled, writable_receipt=True)
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "desktop")
    for module in (raw, history, segment):
        monkeypatch.setattr(module, "pin_persistent_windows_root", pin)
    for module in (raw, evidence):
        monkeypatch.setattr(module, "_write_marker_handle", lambda path, data: path.write_bytes(data))
    for module in (evidence, replay):
        monkeypatch.setattr(module, "_protected_profile", protected)
    monkeypatch.setattr(segment, "_publish_approved_empty_pair", lambda *a, **kw: pair._publish_approved_empty_pair(
        *a, **kw, write_and_flush=lambda path, data: path.write_bytes(data)))

    def process_loss(self, *, clean):
        if self.writer is not None:
            self.writer = None
            self.resources.close()
            self.stop_failed = True
            raise OSError("fixture process loss before Raw close")

    headers = {"x-netconsole-session": "a" * 32}
    url = "/api/v2/integer/syslog"
    config = SyslogListenerConfig("127.0.0.1", _port(), True, True)

    def scope(runtime):
        return {"site_id": str(runtime.enrollment.site_id), "launch_id": runtime.launch_id}

    def open_catalog(runtime):
        return catalog.open_v2_persistent_catalog(
            runtime.enrollment, session_token="a" * 32, launch_id=runtime.launch_id,
            runtime_admission=runtime, live_static_enrollment=runtime.live_static_enrollment,
        )

    def leave_abandoned(runtime, *, initialize=False):
        with monkeypatch.context() as loss:
            loss.setattr(desktop._NativeRunHandoff, "finish", process_loss)
            if not initialize:
                def unavailable(*_args):
                    raise OSError("fixture recovery temporarily unavailable")

                loss.setattr(replay, "recover_latest_unclosed_syslog_tasks", unavailable)
            with pytest.raises(RuntimeError, match="Syslog owner drain remains unconfirmed"), open_catalog(
                runtime
            ) as app, TestClient(app) as client:
                params = scope(runtime)

                def status():
                    return client.get(url + "/status", params=params, headers=headers).json()

                if initialize:
                    assert client.post("/api/v2/integer/runtime/local-source", params=params, headers=headers,
                                       json={"device_id": "11", "address_id": "22"}).status_code == 200
                    assert client.put(url + "/config", params=params, headers=headers, json={
                        **config.as_settings(), "expected_revision": status()["saved_listener"]["revision"],
                    }).status_code == 200
                start = client.post(url + "/reopen", params=params, headers=headers)
                assert start.status_code == 200, start.text
                with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
                    udp.sendto(b"<34>Dec 22 12:00:00 host process-loss", ("127.0.0.1", config.port))
                    _wait(lambda: status()["traffic"]["UDP"]["raw_confirmed_records"] == 1)
                assert client.post(url + "/stop", params=params, headers=headers).status_code == 503
                assert runtime.collector_guard_drained

    leave_abandoned(owned, initialize=True)
    middle = ProductRuntimeAdmission(owned._selection, owned._receipt, "b" * 32)
    leave_abandoned(middle)
    old, newer = sorted((leaf / "raw" / "syslog").glob("run-*"))
    old_id, newer_id = (int(path.name.split("-")[1]) for path in (old, newer))
    old_proof, = control.glob(f"syslog-runtime-*-run-{old_id}-*-1.proof")
    newer_proof, = control.glob(f"syslog-runtime-*-run-{newer_id}-*-1.proof")
    old_image = json.loads(old_proof.read_bytes())
    bad_image = json.loads(newer_proof.read_bytes())
    assert old_image["schema"] == bad_image["schema"] == 2
    old_task, newer_task = int(old_image["task_id"]), int(bad_image["task_id"])
    assert synthetic_syslog_task_state(leaf, old_task) == synthetic_syslog_task_state(leaf, newer_task) == "RUNNING"
    bad_image["task_session_id"] = str(int(bad_image["task_session_id"]) + 999)
    newer_proof.write_bytes(segment._canonical(bad_image))
    before = {path: path.read_bytes() for path in (*old.iterdir(), *newer.iterdir(), old_proof, newer_proof)}

    def check_newest(launch):
        first = ProductRuntimeAdmission(owned._selection, owned._receipt, launch)
        with open_catalog(first) as app, TestClient(app) as client:
            started = client.post(url + "/reopen", params=scope(first), headers=headers)
            assert started.status_code == 200, started.text
            page = started.json()["finalization_recovery"]
            assert page["abandoned_more_segments"] and page["abandoned_confirmed_segments"] == 0
            assert synthetic_syslog_task_state(leaf, old_task) == "RUNNING"
            assert client.post(url + "/stop", params=scope(first), headers=headers).status_code == 200

    checkpoint = control / f"syslog-abandoned-site-{owned.enrollment.site_id}.json"
    if paging != "same_page":
        from netconsole.backend import v2_product_runtime_syslog as listener
        monkeypatch.setattr(listener, "_ABANDONED_RUN_BUDGET", 1)
        check_newest("d" * 32)
        assert json.loads(checkpoint.read_bytes())["before_run_id"] == newer_id
        if paging == "torn_cursor":
            checkpoint.write_bytes(b'{"schema":')
            check_newest("e" * 32)

    restarted = ProductRuntimeAdmission(owned._selection, owned._receipt, "c" * 32)
    with open_catalog(restarted) as app, TestClient(app) as client:
        started = client.post(url + "/reopen", params=scope(restarted), headers=headers)
        assert started.status_code == 200, started.text
        recovery = started.json()["finalization_recovery"]
        assert recovery["abandoned_recovery_state"] == "UNCONFIRMED"
        assert recovery["abandoned_more_segments"]
        assert recovery["abandoned_confirmed_segments"] == 1
        assert synthetic_syslog_task_state(leaf, old_task) == "DRAIN_UNCONFIRMED"
        assert synthetic_syslog_task_state(leaf, newer_task) == "RUNNING"
        with restarted.hold_site() as (site, _, __):
            item = replay.read_collection_history_task(site, old_task)
            assert (item.session_id, item.outcome, item.fact_count, item.raw_locator, item.raw_receipt_sha256) == (
                int(old_image["task_session_id"]), "DRAIN_UNCONFIRMED", 1, f"syslog/{old.name}/1.raw",
                sha256(before[old / "1.receipt"]).hexdigest(),
            )
            assert replay.read_collection_history_task(site, newer_task) is None
        assert client.post(url + "/stop", params=scope(restarted), headers=headers).status_code == 200

    assert {path for run in (old, newer) for path in run.iterdir()} == set(before) - {old_proof, newer_proof}
    assert all(path.read_bytes() == data for path, data in before.items())
    rows, history_rows = runtime_syslog_finalization_rows(leaf)
    assert rows == [] and [item[0] for item in history_rows] == ["DRAIN_UNCONFIRMED"]
    if paging != "same_page":
        assert json.loads(checkpoint.read_bytes())["before_run_id"] is None
    assert len(tuple((leaf / "raw" / "syslog").glob("run-*"))) == {"same_page": 3, "next_launch": 4, "torn_cursor": 5}[paging]


@pytest.mark.parametrize("one_shot,independent_during_cycle,terminal_stop", [
    (False, False, False), (True, False, False), (False, True, False),
    (False, False, True),
])
def test_ground_single_syslog_plan_stops_exact_run(monkeypatch, tmp_path, enrolled, one_shot, independent_during_cycle, terminal_stop):
    from hashlib import sha256
    import sqlite3
    from netconsole.application.rail_transit import (
        v2_persistent_quick_ping_facts as qp_facts,v2_persistent_quick_ping_raw as qp_raw,
        v2_persistent_quick_ping_raw_provision as qp_provision,v2_persistent_quick_ping_runner as qp_runner,
        v2_persistent_quick_ping_native as qp_native,
    )
    from netconsole.backend import electron_integer_quick_ping as qp_desktop
    from test_v2_persistent_collector_lease import _RAW_TIME
    owned,leaf,control,pin,protected=runtime_site_fixture(monkeypatch,tmp_path,enrolled,writable_receipt=True)
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE","desktop")
    for module in (raw,history,segment,qp_facts,qp_raw,qp_runner,qp_provision):monkeypatch.setattr(module,"pin_persistent_windows_root",pin)
    for module in (raw,evidence,qp_raw,qp_provision):monkeypatch.setattr(module,"_write_marker_handle",lambda path,data:path.write_bytes(data))
    monkeypatch.setattr(segment,"_publish_approved_empty_pair",lambda *a,**kw:pair._publish_approved_empty_pair(*a,**kw,write_and_flush=lambda path,data:path.write_bytes(data)))
    monkeypatch.setattr(evidence,"_protected_profile",protected)
    monkeypatch.setattr(qp_desktop,"runtime_mode",lambda:qp_desktop.RuntimeMode.DESKTOP)
    monkeypatch.setattr(qp_native,"runtime_mode",lambda:qp_desktop.RuntimeMode.DESKTOP)
    class QuickChild:
        def __init__(self,target):self.target=target
        def records(self):
            for seq in range(3):
                yield (json.dumps({"resp":{"host":self.target,"seq":seq,"size":72,"rtt":.1}})+"\n").encode(),_RAW_TIME,100
            yield (json.dumps({"summary":{"host":self.target,"xmt":3,"rcv":3,"loss":0}})+"\n").encode(),"2026-12-21T00:01:01.123+08:00",100
        def request_stop(self):pass
        def finish(self):return 0
    monkeypatch.setattr(qp_native,"_spawn_desktop",lambda target,*_:QuickChild(target))
    scope={"site_id":str(owned.enrollment.site_id),"launch_id":owned.launch_id};headers={"x-netconsole-session":"a"*32}
    chosen={"device_id":"11","address_id":"22"}
    config=SyslogListenerConfig("127.0.0.1",_port(),True,True)
    path="/api/v2/integer/"
    with catalog.open_v2_persistent_catalog(owned.enrollment,session_token="a"*32,launch_id=owned.launch_id,
            runtime_admission=owned,live_static_enrollment=owned.live_static_enrollment) as app,TestClient(app) as client:
        assert client.post(path+"runtime/local-source",params=scope,headers=headers,json=chosen).status_code==200
        rev=client.get(path+"syslog/config",params=scope,headers=headers).json()["saved_listener"]["revision"]
        saved=client.put(path+"syslog/config",params=scope,headers=headers,json={**config.as_settings(),"expected_revision":rev})
        assert saved.status_code==200,saved.text
        if independent_during_cycle:
            plan={"quick_ping_targets":[chosen],"heartbeat_targets":[],"syslog":False,"syslog_revision":None,"period_seconds":3600}
            started=client.post(path+"unattended/start",params=scope,headers=headers,json=plan)
            assert started.status_code==202
            _wait(lambda:client.get(path+"unattended/status",params=scope,headers=headers).json()["cycle"]["rounds_completed"]==1)
            previous=client.get(path+"unattended/status",params=scope,headers=headers).json()
            assert previous["cycle"]["active"] and previous["cycle"]["syslog_ownership"]=="NONE"
            assert client.post(path+"syslog/reopen",params=scope,headers=headers).status_code==200
            assert client.get(path+"unattended/status",params=scope,headers=headers).json()["cycle"]["active"]
            payload=b"<34>Dec 22 12:00:00 host independent-during-finite-cycle"
            with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as udp:udp.sendto(payload,("127.0.0.1",config.port))
            _wait(lambda:client.get(path+"syslog/status",params=scope,headers=headers).json()["traffic"]["UDP"]["raw_confirmed_records"]==1)
            _wait(lambda:client.post(path+"unattended/cycle/stop",params=scope,headers=headers,json={"generation":previous["cycle"]["generation"]}).status_code==200)
            assert client.get(path+"syslog/status",params=scope,headers=headers).json()["state"]=="RUNNING"
            _wait(lambda:client.post(path+"unattended/stop",params=scope,headers=headers).status_code==200)
            with sqlite3.connect(leaf/"history.sqlite3") as db:
                assert db.execute("SELECT raw_sha256 FROM syslog_facts").fetchall()==[(sha256(payload).hexdigest(),)]
            return
        plan={"quick_ping_targets":[chosen] if one_shot else [],"heartbeat_targets":[],"syslog":True,
              "syslog_revision":saved.json()["saved_listener"]["revision"]}
        started=client.post(path+"unattended/start",params=scope,headers=headers,json=plan)
        assert started.status_code==202,started.text
        assert started.json()["cycle"]["state"]=="IDLE"
        ground=started.json()["ground_syslog_run"]
        assert ground["state"]=="STOP_AVAILABLE"
        if one_shot:
            assert client.get(path+"quick-ping/batch/status",params=scope,headers=headers).json()["items"][0]["facts"]==3
        payload=b"<34>Dec 22 12:00:00 host syslog-only-plan"
        with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as udp:udp.sendto(payload,("127.0.0.1",config.port))
        _wait(lambda:client.get(path+"syslog/status",params=scope,headers=headers).json()["traffic"]["UDP"]["raw_confirmed_records"]==1)
        if terminal_stop:
            from netconsole.backend.v2_product_runtime_syslog import ProductRuntimeSyslog
            from test_v2_persistent_syslog_raw_run import assert_synthetic_syslog_raw_hashes

            endpoint = path + "unattended/stop"
            with monkeypatch.context() as delay:
                delay.setattr(ProductRuntimeSyslog, "stop", lambda self: False)
                pending = client.post(endpoint, params=scope, headers=headers)
                assert pending.status_code == 202, pending.text
                assert "ground_syslog_run" not in pending.json()
                assert not list(control.glob("syslog-runtime-*-closed.proof"))
            for _ in range(2):
                stopped = client.post(endpoint, params=scope, headers=headers)
                assert stopped.status_code == 200 and stopped.json()["state"] == "DRAINED", stopped.text
                assert stopped.json()["ground_syslog_run"] == {**ground, "state": "ARCHIVED"}
            status = client.get(path + "unattended/status", params=scope, headers=headers)
            assert status.json()["ground_syslog_run"] == {**ground, "state": "ARCHIVED"}
            assert len(list(control.glob("syslog-runtime-*-closed.proof"))) == 1
            assert_synthetic_syslog_raw_hashes(leaf, (payload,))
            assert owned.collector_guard_drained
            return
        stop_path=path+"unattended/syslog-runs/"+str(ground["run_id"])+"/stop"
        assert client.post(stop_path,params={**scope,"session_id":str(int(ground["session_id"])+1)},headers=headers).status_code==403
        from netconsole.backend.v2_product_runtime_syslog import ProductRuntimeSyslog
        with monkeypatch.context() as delay:
            delay.setattr(ProductRuntimeSyslog,"stop",lambda self:False)
            stopped=client.post(stop_path,params={**scope,"session_id":str(ground["session_id"])},headers=headers)
            assert stopped.status_code==202 and not stopped.json()["archive_confirmed"]
            assert client.get(path+"unattended/status",params=scope,headers=headers).json()["ground_syslog_run"]["state"]=="UNCONFIRMED"
        _wait(lambda:client.post(stop_path,params={**scope,"session_id":str(ground["session_id"])},headers=headers).status_code==200)
        status=client.get(path+"unattended/status",params=scope,headers=headers).json()
        assert status["state"]=="OPEN" and status["ground_syslog_run"]["state"]=="ARCHIVED"
        assert client.post(path+"syslog/reopen",params=scope,headers=headers).status_code==200
        assert "ground_syslog_run" not in client.get(path+"unattended/status",params=scope,headers=headers).json()
        assert client.post(stop_path,params={**scope,"session_id":str(ground["session_id"])},headers=headers).status_code==403
        assert client.get(path+"syslog/status",params=scope,headers=headers).json()["state"]=="RUNNING"
        _wait(lambda:client.post(path+"unattended/stop",params=scope,headers=headers).status_code==200)
        from test_v2_persistent_syslog_raw_run import assert_synthetic_syslog_raw_hashes
        assert_synthetic_syslog_raw_hashes(leaf, (payload,))
