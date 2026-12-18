"""Real trackside collection code, isolated repository and pretend decoded CLI replies."""

import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import BoundedSemaphore, Event

import pytest

from netconsole.core.database import Database
from netconsole.core.paths import PathResolver
from netconsole.models.device import Device
from netconsole.repositories.device_group_repository import DeviceGroupRepository
from netconsole.repositories.device_repository import DeviceRepository
from netconsole.services.h3c_command_journal import IsolatedH3CJournal
from netconsole.services.rail_transit import trackside_optical_collection as svc


@pytest.fixture
def repo(tmp_path):
    db = Database(tmp_path / "sites/demo/db/devices.db")
    db.initialize()
    repository = DeviceRepository(db)
    group = DeviceGroupRepository(db, "demo").create("车站")
    for n in range(1, 8):
        repository.create(Device(
            name=f"switch-{n}", group_id=group.id, device_type="SW", device_vendor="H3C",
            primary_address=f"192.0.2.{n}", ssh_enabled=1, ssh_username="fixture",
            ssh_password="fixture", ssh_port=22,
        ))
    return repository


class Channel:
    def __init__(self, on_reply=None):
        self.on_reply = on_reply
        self.commands = []
        self.closed = False

    def send_command_timing(self, command, **kwargs):
        self.commands.append(command)
        if self.on_reply:
            self.on_reply(len(self.commands))
        return f"样本-{len(self.commands)}\r\n"

    def disconnect(self):
        self.closed = True


def test_product_collector_bounds_outstanding_work_and_drains_every_device(repo, tmp_path, monkeypatch):
    submitted = []
    yielded = set()
    depths = []
    channels = {}
    wait = svc.wait

    class CountExecutor(ThreadPoolExecutor):
        def submit(self, fn, *args, **kwargs):
            future = super().submit(fn, *args, **kwargs)
            if fn is svc._collect_one_target:
                submitted.append(future)
                depths.append(len(submitted) - len(yielded))
            return future

    def measured_wait(futures, **kwargs):
        done, waiting = wait(futures, **kwargs)
        assert set(submitted) - yielded == futures
        yielded.update(done)
        return done, waiting

    def connect(**params):
        channel = Channel()
        channels[params["host"]] = channel
        return channel

    monkeypatch.setattr(svc, "ThreadPoolExecutor", CountExecutor)
    monkeypatch.setattr(svc, "wait", measured_wait)
    monkeypatch.setattr(svc.netmiko_connection, "ConnectHandler", connect)
    result = svc.collect_trackside_optical(
        repo, "demo", PathResolver(tmp_path), [], concurrency=20, runtime_concurrency_limit=2,
    )
    assert len(submitted) == len(yielded) == 7 and max(depths) == 2
    assert result.success_count == len(channels) == 7 and result.failed_count == 0
    assert len({item.target.device_uuid for item in result.results}) == 7
    assert all(c.closed and len(c.commands) == 4 for c in channels.values())


@pytest.mark.skipif(os.name != "posix", reason="isolated H3C journal requires POSIX")
def test_cancelled_wave_keeps_returned_response_and_does_not_start_other_targets(repo, tmp_path, monkeypatch):
    stop = Event()
    channels = []

    def connect(**params):
        channel = Channel(lambda n: stop.set() if n == 2 else None)
        channels.append(channel)
        return channel

    monkeypatch.setattr(svc.netmiko_connection, "ConnectHandler", connect)
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    with TemporaryDirectory(prefix="d16-journal-", dir="/tmp") as folder:
        journal = IsolatedH3CJournal(Path(folder))
        result = svc.collect_trackside_optical(
            repo, "demo", PathResolver(tmp_path), [], concurrency=20, runtime_concurrency_limit=1,
            cancel_event=stop, h3c_response_sink_factory=journal.bind,
        )
        [channel] = channels
        assert channel.closed and len(channel.commands) == 2 and result.status == "CANCELLED"
        [partial] = result.results
        assert not partial.success
        assert {s.name for s in result.skipped if s.reason == "cancelled"} == {
            d.name for d in repo.list() if d.device_uuid != partial.target.device_uuid
        }
        scope = ("demo", result.session_id, partial.target.device_uuid)
        reopened = IsolatedH3CJournal(Path(folder))
        assert [reopened.read(*scope, i).text for i in (1, 2)] == ["样本-1\r\n", "样本-2\r\n"]
        with pytest.raises(FileNotFoundError):
            reopened.read(*scope, 3)


@pytest.mark.parametrize("release_during_cancel", [False, True])
def test_cancel_while_waiting_for_cross_branch_permit_never_opens_connection(
    repo, monkeypatch, release_during_cancel,
):
    stop = Event()
    entered = Event()
    calls = []

    class ObservedPermit(BoundedSemaphore):
        def acquire(self, *args, **kwargs):
            entered.set()
            return super().acquire(*args, **kwargs)

    permit = ObservedPermit(1)
    assert permit.acquire(blocking=False)
    entered.clear()
    target = svc.build_station_switch_targets(repo, "demo")[0][0]
    monkeypatch.setattr(svc.netmiko_connection, "ConnectHandler", lambda **kw: calls.append(kw))
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(svc._collect_one_target, target, cancel_event=stop, connection_semaphore=permit)
        try:
            assert entered.wait(5)
            stop.set()
            if release_during_cancel:
                permit.release()
            result = pending.result(timeout=5)
            assert result.skipped_reason == "cancelled" and not result.success and not calls
        finally:
            if not release_during_cancel:
                permit.release()
    assert permit.acquire(blocking=False)
    assert not permit.acquire(blocking=False)
    permit.release()


@pytest.mark.skipif(os.name != "posix", reason="isolated H3C journal requires POSIX")
def test_job_marker_cancels_without_progress_and_seals_returned_response(repo, tmp_path, monkeypatch):
    """Drive the registered job handler; only snapshot selection and last transport are fixtures."""
    import json
    from types import SimpleNamespace

    from netconsole.services.job_center.job_context import JobContext
    from netconsole.services.job_center.job_registry import get_handler
    from netconsole.services.rail_transit import trackside_ap_update_job as job

    paths = PathResolver(tmp_path)
    devices = repo.list()
    requested = Event()
    # Observe the same Event used by both real worker branches. A progress callback
    # alone cannot satisfy this while the only switch is blocked inside command two.
    observed = Event()
    monkeypatch.setattr(job, "Event", lambda: observed)
    monkeypatch.setattr(job, "load_trackside_ap_business_snapshot", lambda *a, **kw: SimpleNamespace(
        partial_data=False, rows=[{"device_uuid": d.device_uuid} for d in devices],
    ))
    channels = []

    def reply(n):
        if n == 2:
            requested.set()
            assert observed.wait(5), "quiet command never received job cancellation"

    def connect(**kw):
        channel = Channel(reply)
        channels.append(channel)
        return channel

    monkeypatch.setattr(svc.netmiko_connection, "ConnectHandler", connect)
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    monkeypatch.setenv("NETCONSOLE_V2_H3C_SITE_KEY", "demo")
    with TemporaryDirectory(prefix="d16-job-", dir="/tmp") as folder:
        monkeypatch.setenv("NETCONSOLE_V2_H3C_CAPTURE_ROOT", folder)
        ctx = JobContext(
            "d16-test", "trackside_ap_optical_update",
            {"site_name": "demo", "db_path": str(repo.database.path), "runtime_concurrency_limit": 1},
            None, requested.is_set, paths,
        )
        result = get_handler(ctx.task_type)(ctx)
        [channel] = channels
        assert channel.closed and len(channel.commands) == 2
        assert result["terminal_state"] == "CANCELLED" and result["switch_failed_count"] == 1
        assert result["skipped_reason_counts"]["cancelled"] == 6
        session = result["session_id"]
        meta = json.loads((paths.trackside_ap_update_session_dir("demo", session) / "session_meta.json").read_bytes())
        assert meta["status"] == "CANCELLED" and meta["station_switch_total"] == 7
        switch = next(d for d in devices if d.name == "switch-1")
        journal = IsolatedH3CJournal(Path(folder))
        assert journal.read("demo", session, switch.device_uuid, 2).text == "样本-2\r\n"
