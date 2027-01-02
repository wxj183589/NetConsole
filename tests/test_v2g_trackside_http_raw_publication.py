"""Ordinary trackside HTTP update with a private synthetic H3C Raw authority."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

from netconsole.application.rail_transit.web_application_service import RailTransitWebApplicationService
from netconsole.core.i18n import I18n
from netconsole.repositories.device_fact_repository import DeviceFactRepository
from netconsole.services.h3c_command_journal import IsolatedH3CJournal
from netconsole.services.job_center.job_registry import dispatch_job
from netconsole.services.trackside_ap_business import TRACKSIDE_AP_BUSINESS_EXPORT_COLUMNS
from netconsole.utils.interface_normalize import normalize_interface_name
from tests.support.job_process_test_support import FakeExportProcessAdapter, FakeLocalProcessAdapter
from tests.test_trackside_ap_business_export_web import _enable_feature
from tests.test_v2e_trackside_optical_first_write import SITE, SWITCH_HOST, SWITCH_ID, _SimulatedCli, _client, _setup
from tests.test_v2f_typed_trackside_acceptance import current_workbook
from tests.test_v2g_trackside_publication import _port, _switch_result


@pytest.mark.skipif(os.name != "posix", reason="private TEST H3C Raw journal requires POSIX")
def test_trackside_http_update_requires_raw_before_replacing_latest_zero_and_export(tmp_path, monkeypatch):
    paths, db, _ = _setup(tmp_path, monkeypatch, count=1)
    monkeypatch.setattr("netconsole.backend.api.main.find_iperf_tool", lambda *_: None)
    monkeypatch.setenv("NETCONSOLE_DATA_ROOT", str(paths.data_root))
    monkeypatch.setenv("NETCONSOLE_V2_H3C_SITE_KEY", SITE)
    current_send = _SimulatedCli.send_command
    zero = drop_receipt = False
    zero_reads = []
    jobs = []

    def read_cli(self, command, **options):
        if zero and self.host == SWITCH_HOST and command == "display lldp neighbor-information list":
            return "Total neighbors: 0"
        return current_send(self, command, **options)

    monkeypatch.setattr(_SimulatedCli, "send_command", read_cli)
    with TemporaryDirectory(prefix="nc-trackside-http-raw-", dir="/tmp") as journal_dir, _client(paths, tmp_path) as client:
        journal = IsolatedH3CJournal(Path(journal_dir))
        monkeypatch.setenv("NETCONSOLE_V2_H3C_CAPTURE_ROOT", journal_dir)
        native_bind = IsolatedH3CJournal.bind
        app = client.app
        tasks = app.state.task_service
        process, export = FakeLocalProcessAdapter(tasks), FakeExportProcessAdapter(tasks)
        app.state.rail_transit_web_application_service = RailTransitWebApplicationService(
            paths, tasks, process_adapter=process, export_adapter=export,
        )
        for feature in ("module.trackside_ap", "capability.trackside_ap.update",
                        "capability.trackside_ap.export", "capability.rail_transit.task_control"):
            _enable_feature(app, feature)

        def bind(owner, site, session, device):
            assert owner.workspace == Path(journal_dir)
            assert site == SITE and device == SWITCH_ID
            persist = native_bind(owner, site, session, device)

            def commit(observation):
                if zero and observation.sequence == 4:
                    assert observation.text == "Total neighbors: 0"
                    zero_reads.append(session)
                    if drop_receipt:
                        raise OSError("synthetic LLDP Raw receipt unavailable")
                persist(observation)

            return commit

        # Keep the real Worker factory and TEST site/DataRoot admission. Only
        # simulate a sink failure after the approved factory opens its journal.
        monkeypatch.setattr(IsolatedH3CJournal, "bind", bind)

        def submit():
            response = client.post("/api/rail-transit/trackside-ap-business/update",
                                   json={"station": "E16验证站", "concurrency": 10})
            assert response.status_code == 202, response.text
            task_id = response.json()["task_id"]
            job = process.jobs[task_id]
            assert job.task_type == "trackside_ap_optical_update"
            assert job.params["site_name"] == SITE and Path(job.params["db_path"]) == db.path
            assert job.params["station"] == "E16验证站" and job.trigger_source == "api"
            assert journal_dir not in repr(job.params)
            jobs.append(task_id)
            result = dispatch_job(job)
            process.complete(task_id, result)
            return result

        def export_port():
            header, *rows = current_workbook(client, app, export)["轨旁AP业务"]
            labels, keys = zip(*TRACKSIDE_AP_BUSINESS_EXPORT_COLUMNS, strict=True)
            assert len(header) == 12 and tuple(header) == tuple(I18n().t(label) for label in labels)
            index = keys.index("interface_name")
            [row] = [row for row in rows if normalize_interface_name(row[index]) == normalize_interface_name("GE1/0/1")]
            return dict(zip(keys, row, strict=True))

        assert _switch_result(submit())["state"] == "published"
        [before] = DeviceFactRepository(db).list_lldp_neighbors(SWITCH_ID)
        assert before["neighbor_present"] == 1 and _port(client)["lldp_match_status"] == "MATCHED"
        old_ap = export_port()["ap_mac"]
        assert old_ap not in (None, "", "-")

        zero = drop_receipt = True
        failed = submit()
        assert _switch_result(failed)["state"] == "failed" and failed["switch_success_count"] == 0
        with pytest.raises(FileNotFoundError):
            journal.read(SITE, failed["session_id"], SWITCH_ID, 4)
        assert DeviceFactRepository(db).list_lldp_neighbors(SWITCH_ID) == [before]
        assert _port(client)["lldp_match_status"] == "MATCHED" and export_port()["ap_mac"] == old_ap

        drop_receipt = False
        accepted = submit()
        receipt = _switch_result(accepted)
        assert receipt["state"] == "published" and receipt["lldp_status"] == "CONFIRMED_ZERO"
        assert journal.read(SITE, accepted["session_id"], SWITCH_ID, 4).text == "Total neighbors: 0"
        [after] = DeviceFactRepository(db).list_lldp_neighbors(SWITCH_ID)
        assert after["neighbor_mac"] == before["neighbor_mac"] and after["neighbor_present"] == 0
        assert _port(client)["lldp_match_status"] == "NO_NEIGHBOR" and export_port()["ap_mac"] in (None, "", "-")
        assert len(set(jobs)) == 3 and zero_reads == [failed["session_id"], accepted["session_id"]]
