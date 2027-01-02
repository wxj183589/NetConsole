"""Product Heartbeat prelaunch cancellation through the authorized runtime."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from io import BytesIO
import sqlite3
from threading import Event
from types import SimpleNamespace

from fastapi.testclient import TestClient

from netconsole.application.rail_transit import v2_persistent_heartbeat_desktop as adapter
from netconsole.backend import v2_persistent_catalog as catalog
from netconsole.backend import v2_product_runtime_heartbeat as runtime_heartbeat
from netconsole.core.ping import fping_v5_runner as fping
from netconsole.core.v2_collection_scheduler import CollectionScheduler
from test_v2_persistent_collector_lease import enrolled as enrolled
from test_v2_product_runtime_heartbeat import runtime_site_fixture


def test_direct_heartbeat_stop_during_raw_preparation_never_admits_window(monkeypatch, tmp_path, enrolled):
    owned, leaf, control, _, _ = runtime_site_fixture(monkeypatch, tmp_path, enrolled)
    prepared, cancelled, resume = Event(), Event(), Event()
    launched = Event()
    prepare = runtime_heartbeat.prepare_runtime_heartbeat
    cancel_owned = CollectionScheduler.cancel_owned

    def hold_prepared_window(*args):
        factory = prepare(*args)
        prepared.set()
        assert resume.wait(5)
        return factory

    def cancel_window(self, job_id, token):
        result = cancel_owned(self, job_id, token)
        if result:
            cancelled.set()
        return result

    def run_fping(**_):
        launched.set()
        return iter(())

    monkeypatch.setattr(runtime_heartbeat, "prepare_runtime_heartbeat", hold_prepared_window)
    monkeypatch.setattr(CollectionScheduler, "cancel_owned", cancel_window)
    monkeypatch.setattr(adapter, "run_fping_v5_json", run_fping)
    token = "a" * 32
    headers = {"x-netconsole-session": token}
    params = {"site_id": str(owned.enrollment.site_id), "launch_id": owned.launch_id}
    chosen = {"device_id": "11", "address_id": "22"}
    base = "/api/v2/integer/"
    with catalog.open_v2_persistent_catalog(
        owned.enrollment, session_token=token, launch_id=owned.launch_id,
        runtime_admission=owned, live_static_enrollment=owned.live_static_enrollment,
    ) as app, TestClient(app) as client, ThreadPoolExecutor(max_workers=2) as pool:
        assert client.post(base + "runtime/local-source", params=params, headers=headers, json=chosen).status_code == 200
        start = pool.submit(client.post, base + "heartbeat/start", params=params, headers=headers, json=chosen)
        try:
            assert prepared.wait(5)
            stop = pool.submit(client.post, base + "heartbeat/stop", params=params, headers=headers)
            assert cancelled.wait(5)
        finally:
            resume.set()
        started = start.result(timeout=5)
        stopped = stop.result(timeout=5)
        assert started.status_code == 503, started.text
        assert stopped.status_code == 200 and stopped.json()["drained"], stopped.text
        assert stopped.json()["run_id"] is None and not launched.is_set()
        assert owned.collector_guard_drained

    assert len(list(control.glob("heartbeat-runtime-*-allocated.proof"))) == 1
    assert not list(control.glob("heartbeat-runtime-*-consumed.proof"))
    raw_run, = (leaf / "raw" / "heartbeat").glob("run-*")
    assert {path.name: path.stat().st_size for path in raw_run.iterdir()} == {
        f"{sequence}.{suffix}": 0 for sequence in range(1, 17) for suffix in ("raw", "receipt")
    }
    with closing(sqlite3.connect(leaf / "tasks.sqlite3")) as db:
        for table in ("tasks", "sessions", "collection_admissions"):
            assert db.execute(f"SELECT count(*) FROM {table}").fetchone() == (0,)
    with closing(sqlite3.connect(leaf / "dynamic.sqlite3")) as db:
        assert db.execute("SELECT count(*) FROM heartbeat_current").fetchone() == (0,)
    with closing(sqlite3.connect(leaf / "history.sqlite3")) as db:
        assert db.execute("SELECT count(*) FROM heartbeat_facts").fetchone() == (0,)
        assert db.execute("SELECT count(*) FROM collection_history_index").fetchone() == (0,)


def test_unattended_heartbeat_stop_during_fping_path_resolution_never_spawns(monkeypatch, tmp_path, enrolled):
    owned, leaf, _, _, _ = runtime_site_fixture(monkeypatch, tmp_path, enrolled)
    resolving, resume, tools_released = Event(), Event(), Event()
    captured_stop, launches = [], []
    executable = tmp_path / "fping.exe"

    def pin_tools(held):
        held.callback(tools_released.set)
        return executable

    def resolve_paths(_project, selected):
        assert selected == executable
        resolving.set()
        assert resume.wait(5)
        return fping.FpingV5Paths(executable, tmp_path / "cygwin1.dll")

    def run_fping(**kwargs):
        captured_stop.append(kwargs["stop_event"])
        return fping.run_fping_v5_json(**kwargs)

    def spawn(args, **_kwargs):
        launches.append(args)
        return SimpleNamespace(pid=123456789, stdout=BytesIO(), poll=lambda: 0)

    monkeypatch.setattr(adapter, "_pin_tools", pin_tools)
    monkeypatch.setattr(adapter, "run_fping_v5_json", run_fping)
    monkeypatch.setattr(fping, "resolve_fping_v5_paths", resolve_paths)
    monkeypatch.setattr(fping, "subprocess", SimpleNamespace(**{**vars(fping.subprocess), "Popen": spawn}))
    token = "a" * 32
    headers = {"x-netconsole-session": token}
    params = {"site_id": str(owned.enrollment.site_id), "launch_id": owned.launch_id}
    chosen = {"device_id": "11", "address_id": "22"}
    base = "/api/v2/integer/"
    with catalog.open_v2_persistent_catalog(
        owned.enrollment, session_token=token, launch_id=owned.launch_id,
        runtime_admission=owned, live_static_enrollment=owned.live_static_enrollment,
    ) as app, TestClient(app) as client, ThreadPoolExecutor(max_workers=1) as pool:
        assert client.post(base + "runtime/local-source", params=params, headers=headers, json=chosen).status_code == 200
        started = client.post(base + "heartbeat/start", params=params, headers=headers, json=chosen)
        assert started.status_code == 202, started.text
        try:
            assert resolving.wait(5)
            request = pool.submit(client.post, base + "unattended/stop", params=params, headers=headers)
            assert captured_stop[0].wait(5)
        finally:
            resume.set()
        stopped = request.result(timeout=5)
        assert stopped.status_code == 200 and stopped.json()["state"] == "DRAINED", stopped.text
        assert launches == [], "fping was launched after the accepted Heartbeat stop"
        assert tools_released.is_set() and owned.collector_guard_drained

    with sqlite3.connect(leaf / "history.sqlite3") as db:
        assert db.execute("SELECT count(*) FROM heartbeat_facts").fetchone() == (0,)
        assert db.execute("SELECT outcome, count(*) FROM collection_history_index GROUP BY outcome").fetchall() == [
            ("CANCELLED", 16),
        ]
    with sqlite3.connect(leaf / "tasks.sqlite3") as db:
        assert db.execute("SELECT state, count(*) FROM tasks GROUP BY state").fetchall() == [("CANCELLED", 16)]
