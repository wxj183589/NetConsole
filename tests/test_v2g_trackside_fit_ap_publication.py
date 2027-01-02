"""Exercise registered trackside optical publication with overlapping AP collectors."""
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from functools import wraps
from pathlib import Path
from threading import Event, local

from netconsole.repositories.ac_repository import AcRepository
from tests.test_v2g_trackside_publication import _export_port
from tests.test_v2e_trackside_optical_first_write import (
    AC_HOST, AC_ID, SWITCH_HOST, _SimulatedCli, _client, _readback, _run, _setup, collector, h3c,
)


def test_older_registered_fit_ap_batch_cannot_replace_later_task_result(tmp_path, monkeypatch):
    paths, db, _ = _setup(tmp_path, monkeypatch, count=1)
    role = local()
    roles_by_run = {}
    old_sample_entered = Event()
    release_old = Event()
    original_collect = collector.collect_h3c_fit_ap_optical
    original_round = h3c._collect_fit_ap_optical_round
    original_one = h3c._collect_single_fit_ap_optical
    original_send = _SimulatedCli.send_command
    original_now = h3c._now
    # Both samples must be fresh at readback even when this test runs months
    # later. The superseded task still supplies the later sample timestamp.
    sample_epoch = datetime.now(UTC).replace(microsecond=0) - timedelta(seconds=10)
    raw_paths = {}

    @wraps(original_collect)
    def collect(*args, **kwargs):
        role.task = kwargs.get("task_id")
        return original_collect(*args, **kwargs)

    @wraps(original_round)
    def poll_round(*args, **kwargs):
        run_uuid = args[3] if len(args) > 3 else kwargs["collect_run_uuid"]
        roles_by_run[run_uuid] = role.task
        return original_round(*args, **kwargs)

    @wraps(original_one)
    def one(ac_device, ap_row, site_name, collect_run_uuid, *args, **kwargs):
        role.task = roles_by_run[collect_run_uuid]
        try:
            if role.task == "e16-ap-old":
                old_sample_entered.set()
                assert release_old.wait(20), "new task did not finish"
            result = original_one(ac_device, ap_row, site_name, collect_run_uuid, *args, **kwargs)
            raw_paths[role.task] = paths.site_dir(site_name) / result["raw_log_path"]
            return result
        finally:
            role.task = None

    def sample_clock():
        task = getattr(role, "task", None)
        if task == "e16-ap-old":
            return (sample_epoch + timedelta(seconds=2)).isoformat()
        if task == "e16-ap-new":
            return (sample_epoch + timedelta(seconds=1)).isoformat()
        return original_now()

    def send(self, command, **kwargs):
        value = original_send(self, command, **kwargs)
        if (
            self.host not in {AC_HOST, SWITCH_HOST}
            and command == "display transceiver diagnosis interface"
            and getattr(role, "task", None) == "e16-ap-new"
        ):
            value = value.replace("-17.10", "-18.20")
        return value

    monkeypatch.setattr(collector, "collect_h3c_fit_ap_optical", collect)
    monkeypatch.setattr(h3c, "_collect_fit_ap_optical_round", poll_round)
    monkeypatch.setattr(h3c, "_collect_single_fit_ap_optical", one)
    monkeypatch.setattr(h3c, "_now", sample_clock)
    monkeypatch.setattr(_SimulatedCli, "send_command", send)
    with _client(paths, tmp_path) as client, ThreadPoolExecutor(max_workers=2) as executor:
        old = executor.submit(_run, paths, db, "ap-old")
        try:
            assert old_sample_entered.wait(12)
            new = executor.submit(_run, paths, db, "ap-new")
            newer = new.result(timeout=20)
            accepted, = newer["fit_ap_publications"]
            assert accepted["state"] == "published" and accepted["device_uuid"] == AC_ID
            positive, = AcRepository(db).list_fit_ap_optical(AC_ID)
            assert positive["rx_power"] == "-18.20"
            assert "-18.20" in Path(raw_paths["e16-ap-new"]).read_text(encoding="utf-8")
        finally:
            release_old.set()
        older = old.result(timeout=20)
        rejected, = older["fit_ap_publications"]
        assert rejected["state"] == "superseded" and older["status"] == "FAILED"
        assert older["fit_ap_success_count"] == 0 and rejected["generation"] < accepted["generation"]
        assert "-17.10" in Path(raw_paths["e16-ap-old"]).read_text(encoding="utf-8")
        current, = AcRepository(db).list_fit_ap_optical(AC_ID)
        assert current["rx_power"] == "-18.20" and current["collect_run_uuid"] == positive["collect_run_uuid"]
        row, = _readback(client)["items"]
        assert row["ap_optical"]["rx_power"] == "-18.20"
        assert float(_export_port(client)["ap_rx_power"]) == -18.20
