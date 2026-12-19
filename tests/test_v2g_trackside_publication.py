"""Synthetic input to the production trackside worker and business readers."""
import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, local

import pytest

from netconsole.repositories.device_fact_repository import DeviceFactRepository
from netconsole.repositories.trackside_switch_publication import TracksideSwitchPublicationRepository
from netconsole.services.h3c_command_journal import IsolatedH3CJournal
from netconsole.utils.interface_normalize import normalize_interface_name
from tests.test_v2e_trackside_optical_first_write import (
    ROW_URL, SITE, SWITCH_HOST, SWITCH_ID, _SimulatedCli, _client, _run, _setup, collector,
)


pytestmark = pytest.mark.skipif(
    os.name != "posix",
    reason="The registered-worker suite verifies the POSIX isolated H3C journal",
)

def _port(client):
    reply = client.get(ROW_URL, params={"expected_site": SITE})
    assert reply.status_code == 200, reply.text
    items = reply.json()["items"]
    matched = [item for item in items if item["switch_device_uuid"] == SWITCH_ID
               and normalize_interface_name(item["interface_name"]) == normalize_interface_name("GE1/0/1")]
    assert len(matched) == 1, [(item["switch_device_uuid"], item["interface_name"]) for item in items]
    return matched[0]


def test_registered_h3c_complete_zero_publishes_absence_not_history_removal(tmp_path, monkeypatch):
    paths, db, _ = _setup(tmp_path, monkeypatch, count=1)
    original = _SimulatedCli.send_command

    def zero(self, command, **kwargs):
        if self.host == SWITCH_HOST and command == "display lldp neighbor-information list":
            return "Total neighbors: 0"
        return original(self, command, **kwargs)

    with TemporaryDirectory(prefix="nc-trackside-publish-", dir="/tmp") as journal_root, _client(paths, tmp_path) as client:
        journal = IsolatedH3CJournal(Path(journal_root))
        monkeypatch.setattr(collector, "isolated_factory_from_environment", lambda *_: journal.bind)
        _run(paths, db, "publication-neighbor")
        assert _port(client)["lldp_match_status"] == "MATCHED"
        before, = DeviceFactRepository(db).list_lldp_neighbors(SWITCH_ID)
        assert before["neighbor_present"] == 1
        monkeypatch.setattr(_SimulatedCli, "send_command", zero)
        receipt = _run(paths, db, "publication-zero")
        evidence = journal.read(SITE, receipt["session_id"], SWITCH_ID, 4)
        assert evidence.text == "Total neighbors: 0" and evidence.failure_type is None
        after, = DeviceFactRepository(db).list_lldp_neighbors(SWITCH_ID)
        assert after["neighbor_present"] == 0
        assert after["neighbor_mac"] == before["neighbor_mac"]
        row = _port(client)
        assert row["lldp_match_status"] == "NO_NEIGHBOR" and row["lldp_history_status"] == "stale_snapshot"
        assert not row["ap_uuid"] and not row["ap_optical"]["rx_power"]
        zero_receipt = _switch_result(receipt)
        assert zero_receipt["state"] == "published" and zero_receipt["lldp_status"] == "CONFIRMED_ZERO"
        assert _export_port(client)["ap_mac"] in (None, "", "-")

        def unconfirmed(self, command, **kwargs):
            if self.host == SWITCH_HOST and command == "display lldp neighbor-information list":
                return "Total neighbors: 0\n--More--"
            return original(self, command, **kwargs)

        monkeypatch.setattr(_SimulatedCli, "send_command", unconfirmed)
        bad = _switch_result(_run(paths, db, "publication-incomplete"))
        assert bad["lldp_status"] == "UNCONFIRMED_EMPTY"
        assert DeviceFactRepository(db).list_lldp_neighbors(SWITCH_ID)[0]["neighbor_present"] == 0
        assert _port(client)["lldp_match_status"] == "NO_NEIGHBOR"

        def positive(self, command, **kwargs):
            if self.host == SWITCH_HOST and command == "display lldp neighbor-information list":
                ap = self.rows[0]
                return f"GE1/0/1 {ap['ap_mac']} GigabitEthernet1/0/2  {ap['ap_name']}"
            return original(self, command, **kwargs)

        monkeypatch.setattr(_SimulatedCli, "send_command", positive)
        returned = _switch_result(_run(paths, db, "publication-returned"))
        assert returned["state"] == "published" and returned["lldp_status"] == "OK"
        assert returned["generation"] > zero_receipt["generation"]
        assert any(row["neighbor_present"] == 1 for row in DeviceFactRepository(db).list_lldp_neighbors(SWITCH_ID))
        assert _port(client)["lldp_match_status"] == "MATCHED"
        assert _export_port(client)["ap_mac"] not in (None, "", "-")
        with closing(db.connect_readonly()) as conn:
            prior = conn.execute(
                "SELECT count(*) FROM device_lldp_neighbors_history WHERE device_uuid=? AND change_kind='missing'",
                (SWITCH_ID,),
            ).fetchone()[0]
        assert prior == 1


def _export_port(client):
    from netconsole.application.rail_transit.web_application_service import RailTransitWebApplicationService
    from netconsole.services.trackside_ap_business import TRACKSIDE_AP_BUSINESS_EXPORT_COLUMNS
    from tests.support.job_process_test_support import FakeExportProcessAdapter, FakeLocalProcessAdapter
    from tests.test_trackside_ap_business_export_web import _enable_feature
    from tests.test_v2f_typed_trackside_acceptance import current_workbook

    app = client.app
    export = FakeExportProcessAdapter(app.state.task_service)
    app.state.rail_transit_web_application_service = RailTransitWebApplicationService(
        app.state.paths, app.state.task_service,
        process_adapter=FakeLocalProcessAdapter(app.state.task_service), export_adapter=export,
    )
    for feature in ("module.trackside_ap", "capability.trackside_ap.export", "capability.rail_transit.task_control"):
        _enable_feature(app, feature)
    workbook = current_workbook(client, app, export)
    header, *rows = workbook["轨旁AP业务"]
    columns = [key for _, key in TRACKSIDE_AP_BUSINESS_EXPORT_COLUMNS]
    assert len(header) == len(columns) == 12
    ports = [dict(zip(columns, row, strict=True)) for row in rows
             if normalize_interface_name(row[columns.index("interface_name")]) == normalize_interface_name("GE1/0/1")]
    assert len(ports) == 1
    return ports[0]


def _switch_result(result):
    receipt, = result["switch_publications"]
    assert receipt["site_id"] == SITE and receipt["device_uuid"] == SWITCH_ID
    return receipt


@pytest.mark.parametrize("first_completion", ["older", "newer", "newer_failed"])
def test_registered_workers_keep_latest_admission_even_when_finishing_out_of_order(
    tmp_path, monkeypatch, first_completion,
):
    paths, db, _ = _setup(tmp_path, monkeypatch, count=1)
    entered = {name: Event() for name in ("old", "new")}
    release = {name: Event() for name in entered}
    original_target = collector._collect_one_target
    original_send = _SimulatedCli.send_command
    names = {}
    role = local()
    original_admit = TracksideSwitchPublicationRepository.admit

    def admit(self, site_id, devices, task_id, session_id):
        result = original_admit(self, site_id, devices, task_id, session_id)
        if task_id in {"e16-old", "e16-new"}:
            names[session_id] = task_id.removeprefix("e16-")
        return result

    def collect(*args, **kwargs):
        role.name = names.get(kwargs.get("collection_session_id"))
        return original_target(*args, **kwargs)

    def exchange(self, command, **kwargs):
        name = getattr(role, "name", None)
        if self.host != SWITCH_HOST:
            return original_send(self, command, **kwargs)
        if command == "display lldp neighbor-information list":
            if name is not None:
                entered[name].set()
                if not release[name].wait(15):
                    raise TimeoutError("synthetic ordering barrier")
            if name == "old":
                return "Total neighbors: 0"
            ap = self.rows[0]
            suffix = "8" if name == "new" else "2"
            return f"GE1/0/1 {ap['ap_mac']} GigabitEthernet1/0/{suffix}  {ap['ap_name']}"
        answer = original_send(self, command, **kwargs)
        if name == "new" and command == "display transceiver diagnosis interface":
            answer = answer.replace("-6.10", "-7.25")
        return answer

    monkeypatch.setattr(TracksideSwitchPublicationRepository, "admit", admit)
    monkeypatch.setattr(collector, "_collect_one_target", collect)
    monkeypatch.setattr(_SimulatedCli, "send_command", exchange)

    def facts():
        with closing(db.connect_readonly()) as conn:
            lldp = [tuple(row) for row in conn.execute(
                "SELECT neighbor_present, neighbor_interface, collect_run_uuid "
                "FROM device_lldp_neighbors WHERE device_uuid=? ORDER BY id", (SWITCH_ID,),
            )]
            modules = [tuple(row) for row in conn.execute(
                "SELECT rx_power, collect_run_uuid FROM device_optical_modules WHERE device_uuid=? ORDER BY id",
                (SWITCH_ID,),
            )]
            pointer = conn.execute("SELECT collect_run_uuid FROM device_facts WHERE device_uuid=?", (SWITCH_ID,)).fetchone()
            return lldp, modules, tuple(pointer) if pointer else None

    with TemporaryDirectory(prefix="nc-trackside-order-", dir="/tmp") as raw, _client(paths, tmp_path) as client:
        journal = IsolatedH3CJournal(Path(raw))
        monkeypatch.setattr(collector, "isolated_factory_from_environment", lambda *_: journal.bind)
        baseline_output = _run(paths, db, "baseline")
        baseline = _switch_result(baseline_output)
        before = facts()
        assert baseline["state"] == "published", [(f["reason_code"], f["message"]) for f in baseline_output["failures"]]
        assert _port(client)["switch_optical"]["rx_power"] == "-6.10"
        if first_completion == "newer_failed":
            # Only the new positive reply exercises this fault, after it has
            # already staged both the device pointer and optical module writes.
            with closing(db.connect()) as conn, conn:
                conn.execute("""
                    CREATE TRIGGER synthetic_failed_publication BEFORE UPDATE ON trackside_switch_publications
                    WHEN NEW.task_id='e16-new' AND NEW.state='published'
                    BEGIN SELECT RAISE(ABORT, 'synthetic switch publication write failure'); END
                """)
        with ThreadPoolExecutor(max_workers=2) as executor:
            old = executor.submit(_run, paths, db, "old")
            new = None
            try:
                assert entered["old"].wait(12)
                new = executor.submit(_run, paths, db, "new")
                assert entered["new"].wait(12)
                with closing(db.connect_readonly()) as conn:
                    states = conn.execute(
                        "SELECT task_id, generation, state FROM trackside_switch_publications "
                        "WHERE task_id IN ('e16-old','e16-new') ORDER BY generation"
                    ).fetchall()
                assert [(row["task_id"], row["state"]) for row in states] == [
                    ("e16-old", "admitted"), ("e16-new", "admitted"),
                ]
                if first_completion == "older":
                    release["old"].set()
                    assert _switch_result(old.result(timeout=18))["state"] == "superseded"
                    assert facts() == before
                    assert _port(client)["switch_optical"]["rx_power"] == "-6.10"
                release["new"].set()
                newer_output = new.result(timeout=18)
                newest = _switch_result(newer_output)
                latest_facts = facts()
                if first_completion == "newer_failed":
                    assert newest["state"] == "failed" and newer_output["status"] == "FAILED"
                    assert latest_facts == before
                else:
                    assert newest["state"] == "published"
                    assert latest_facts != before and latest_facts[2] == (newest["run_uuid"],)
                release["old"].set()
                old_output = old.result(timeout=18)
                older = _switch_result(old_output)
                assert older["state"] == "superseded" and old_output["status"] == "FAILED"
                assert older["generation"] < newest["generation"]
                assert facts() == latest_facts
                assert journal.read(SITE, older["session_id"], SWITCH_ID, 4).text == "Total neighbors: 0"
                assert "1/0/8" in journal.read(SITE, newest["session_id"], SWITCH_ID, 4).text
                expected = "-6.10" if first_completion == "newer_failed" else "-7.25"
                assert _port(client)["switch_optical"]["rx_power"] == expected
                assert float(_export_port(client)["switch_rx_power"]) == float(expected)
            finally:
                release["old"].set()
                release["new"].set()


def test_registered_worker_replayed_after_cold_reopen_does_not_publish_again(tmp_path, monkeypatch):
    from netconsole.core.database import Database

    paths, db, connections = _setup(tmp_path, monkeypatch, count=1)
    original = _SimulatedCli.send_command

    def zero(self, command, **kwargs):
        if self.host == SWITCH_HOST and command == "display lldp neighbor-information list":
            return "Total neighbors: 0"
        return original(self, command, **kwargs)

    monkeypatch.setattr(_SimulatedCli, "send_command", zero)
    with TemporaryDirectory(prefix="nc-trackside-replay-", dir="/tmp") as root:
        journal = IsolatedH3CJournal(Path(root))
        monkeypatch.setattr(collector, "isolated_factory_from_environment", lambda *_: journal.bind)
        with _client(paths, tmp_path) as current:
            receipt = _switch_result(_run(paths, db, "same-worker-job"))
            assert receipt["state"] == "published"
            assert _port(current)["lldp_match_status"] == "NO_NEIGHBOR"
            before = _export_port(current)
        observation = journal.read(SITE, receipt["session_id"], SWITCH_ID, 4)
        n = len(connections)
        fresh_db = Database(db.path)
        script = """
import json
import socket
import sys
from pathlib import Path
from netconsole.core.database import Database
from netconsole.core.paths import PathResolver
from tests.test_v2e_trackside_optical_first_write import _run

def blocked(*_a, **_kw):
    raise AssertionError("replayed job must not open a socket")

socket.create_connection = blocked
socket.socket.connect = blocked
paths = PathResolver(app_root=Path(sys.argv[1]), data_root=Path(sys.argv[2]))
result = _run(paths, Database(Path(sys.argv[3])), "same-worker-job")
print("PUBLICATION_REPLAY=" + json.dumps(result["switch_publications"]))
"""
        child = subprocess.run(
            [sys.executable, "-c", script, str(tmp_path), str(paths.data_root), str(db.path)],
            env={**os.environ, "NETCONSOLE_COLLECTION_MODE": "disabled", "NETCONSOLE_ALLOW_PRODUCTION_WRITE": "0"},
            capture_output=True, text=True, timeout=30, check=True,
        )
        replay_line, = [line for line in child.stdout.splitlines() if line.startswith("PUBLICATION_REPLAY=")]
        assert json.loads(replay_line.removeprefix("PUBLICATION_REPLAY=")) == [receipt]
        with _client(paths, tmp_path) as restarted:
            replay = _switch_result(_run(paths, fresh_db, "same-worker-job"))
            assert replay == receipt and len(connections) == n
            assert _port(restarted)["lldp_match_status"] == "NO_NEIGHBOR"
            assert _export_port(restarted) == before
        assert journal.read(SITE, receipt["session_id"], SWITCH_ID, 4) == observation
        with closing(fresh_db.connect_readonly()) as conn:
            assert conn.execute("SELECT count(*) FROM trackside_switch_publications").fetchone()[0] == 1
            assert conn.execute(
                "SELECT count(*) FROM device_lldp_neighbors_history WHERE device_uuid=? AND change_kind='missing'",
                (SWITCH_ID,),
            ).fetchone()[0] == 1


def test_registered_worker_cannot_publish_into_retired_site_activation(tmp_path, monkeypatch):
    from netconsole.core.database import Database
    from tests.test_v2d_trackside_site_switch import _seed_switch as seed_other_switch

    monkeypatch.setenv("NETCONSOLE_STORAGE_MODE", "persistent")
    monkeypatch.setattr("netconsole.backend.api.main.find_iperf_tool", lambda *_: None)
    paths, db, _ = _setup(tmp_path, monkeypatch, count=1)
    ready, release = Event(), Event()
    original = _SimulatedCli.send_command

    def paused(self, command, **kwargs):
        if self.host == SWITCH_HOST and command == "display lldp neighbor-information list":
            ready.set()
            if not release.wait(20):
                raise TimeoutError("synthetic site transition barrier")
            return "Total neighbors: 0"
        return original(self, command, **kwargs)

    monkeypatch.setattr(_SimulatedCli, "send_command", paused)
    from fastapi.testclient import TestClient
    from netconsole.backend.api.main import create_app
    from netconsole.core.runtime_mode import RuntimeMode
    from tests.test_trackside_ap_plan_endpoint_stability import _NoopAsyncService

    token = "synthetic-trackside-site-session"
    app = create_app(
        RuntimeMode.DESKTOP, paths=paths, desktop_session_token=token,
        agent_service=_NoopAsyncService(), traffic_service=_NoopAsyncService(),
        frontend_dist=tmp_path / "absent-frontend",
    )
    desktop = TestClient(app, base_url="http://127.0.0.1", headers={"X-NetConsole-Session": token})
    with TemporaryDirectory(prefix="nc-trackside-switch-", dir="/tmp") as root, desktop as client:
        journal = IsolatedH3CJournal(Path(root))
        monkeypatch.setattr(collector, "isolated_factory_from_environment", lambda *_: journal.bind)
        created = client.post("/api/v1/sites", json={
            "site_id": "line-b", "display_name": "TEST B", "activate": False,
        })
        assert created.status_code == 201, created.text
        seed_other_switch(paths, "line-b", "TEST second site")
        other_db = Database(paths.site_db_path("line-b"))
        with closing(other_db.connect_readonly()) as conn:
            before_other = [tuple(row) for row in conn.execute("SELECT * FROM device_interfaces ORDER BY id")]
        before = DeviceFactRepository(db).list_lldp_neighbors(SWITCH_ID)
        with ThreadPoolExecutor(max_workers=1) as executor:
            old = executor.submit(_run, paths, db, "leaving-site")
            try:
                assert ready.wait(14)
                for target in ("line-b", SITE):
                    preflight = client.post(f"/api/v1/sites/{target}/activate/preflight")
                    assert preflight.status_code == 200 and preflight.json()["ready"], preflight.text
                    changed = client.post(f"/api/v1/sites/{target}/activate", json={"confirmed": True})
                    assert changed.status_code == 200, changed.text
                release.set()
                output = old.result(timeout=20)
            finally:
                release.set()
        receipt = _switch_result(output)
        assert receipt["state"] == "site_changed" and output["status"] == "FAILED"
        assert journal.read(SITE, receipt["session_id"], SWITCH_ID, 4).text == "Total neighbors: 0"
        assert DeviceFactRepository(db).list_lldp_neighbors(SWITCH_ID) == before
        assert _port(client)["lldp_match_status"] == "MATCHED"
        assert _export_port(client)["ap_mac"] not in (None, "", "-")
        with closing(other_db.connect_readonly()) as conn:
            assert [tuple(row) for row in conn.execute("SELECT * FROM device_interfaces ORDER BY id")] == before_other


def test_registered_worker_rejects_a_different_physical_site_database_before_opening(tmp_path, monkeypatch):
    from netconsole.core.paths import PathResolver
    from netconsole.services.job_center.job_context import JobContext
    from netconsole.services.job_center.job_registry import get_handler

    paths = PathResolver(app_root=tmp_path, data_root=tmp_path / "data")
    other = paths.site_db_path("other")
    context = JobContext(
        "mismatched-site", "trackside_ap_optical_update",
        {"site_name": SITE, "db_path": str(other)}, None, None, paths,
    )
    with pytest.raises(ValueError, match="数据库与任务局点不一致"):
        get_handler(context.task_type)(context)
    assert not other.exists()
