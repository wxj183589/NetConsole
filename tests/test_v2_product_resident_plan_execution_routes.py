from contextlib import closing
import sqlite3

from fastapi import FastAPI
from fastapi.testclient import TestClient

from netconsole.backend import v2_product_resident_plan_execution_routes as routes
from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission
from test_v2_persistent_collector_lease import enrolled  # noqa: F401
from test_v2_resident_mixed_syslog_probe_recovery_gap import mixed_probe_site, probe_site  # noqa: F401


def test_opted_in_first_page_reads_latest_completed_without_changing_pagination(mixed_probe_site, monkeypatch):  # noqa: F811
    owner = mixed_probe_site.original
    cold = ProductRuntimeAdmission(owner._selection, owner.static_receipt, "e" * 32)
    quick_ping = next(row for row in mixed_probe_site.initial_tasks if row[0] == "QUICK_PING")
    task_id, session_id = quick_ping[1:3]
    with cold.hold_site() as (site, _, __), site.transaction_guard():
        with closing(sqlite3.connect(site.directory / "tasks.sqlite3")) as tasks, tasks:
            completed_at, = tasks.execute("SELECT MAX(completed_at_ns)+1 FROM collection_admissions").fetchone()
            tasks.execute("UPDATE collection_admissions SET completed_at_ns=? WHERE task_id=?", (completed_at, task_id))
        with closing(sqlite3.connect(site.directory / "history.sqlite3")) as history, history:
            history.execute("UPDATE collection_history_index SET observed_at_ns=? WHERE task_id=?", (completed_at, task_id))

    app = FastAPI()

    @app.middleware("http")
    async def desktop_session(request, call_next):
        request.state.desktop_session_authenticated = request.headers.get("x-fixture-session") == "valid"
        return await call_next(request)

    routes.install_resident_plan_execution_routes(app, cold, lease_active=lambda: True)
    query = {"site_id": str(cold.enrollment.site_id), "launch_id": cold.launch_id, "plan_generation": "1", "limit": "1"}
    path = "/api/v2/integer/unattended/plan/executions"
    with TestClient(app, headers={"x-fixture-session": "valid"}) as client:
        ordinary = client.get(path, params=query)
        assert ordinary.status_code == 200, ordinary.text
        first = ordinary.json()
        assert first["items"][0]["source"] == "SYSLOG"
        assert "latest_completed" not in first
        assert first["next_cursor"]

        latest_page = client.get(path, params=query | {"include_latest": "1"})
        assert latest_page.status_code == 200, latest_page.text
        assert latest_page.headers["Cache-Control"] == "no-store"
        with_latest = latest_page.json()
        latest = with_latest.pop("latest_completed")
        assert with_latest == first
        assert (latest["source"], latest["state"], latest["plan_generation"], latest["origin_launch_id"]) == (
            "QUICK_PING", "COMPLETED", "1", owner.launch_id,
        )
        assert latest["completed_at_ns"] == str(completed_at)
        assert (latest["tasks"][0]["task_id"], latest["tasks"][0]["session_id"]) == (str(task_id), str(session_id))

        all_generations = client.get(path, params={
            "site_id": query["site_id"], "launch_id": query["launch_id"], "include_latest": "1",
        })
        assert all_generations.status_code == 200 and all_generations.json()["latest_completed"] == latest
        no_generation = client.get(path, params=query | {"plan_generation": "2", "include_latest": "1"})
        assert no_generation.status_code == 200 and no_generation.json()["latest_completed"] is None

        def fail_latest(*args, **kwargs):
            raise sqlite3.OperationalError("fixture latest evidence unavailable")

        monkeypatch.setattr(routes, "read_latest_resident_plan_execution", fail_latest)
        for invalid in ({"include_latest": "0"}, {"include_latest": "1", "cursor": first["next_cursor"]}):
            rejected = client.get(path, params=query | invalid)
            assert (rejected.status_code, rejected.headers["Cache-Control"]) == (400, "no-store")
        duplicate = client.get(path, params=[*query.items(), ("include_latest", "1"), ("include_latest", "1")])
        assert duplicate.status_code == 400

        failed = client.get(path, params=query | {"include_latest": "1"})
        assert (failed.status_code, failed.headers["Cache-Control"]) == (409, "no-store")
        default_page = client.get(path, params=query)
        assert default_page.status_code == 200 and default_page.json() == first
        next_page = client.get(path, params=query | {"cursor": first["next_cursor"]})
        assert next_page.status_code == 200 and "latest_completed" not in next_page.json()
