"""Route-wide scope in the actual registered trackside worker, with no device I/O."""

from __future__ import annotations

import json
import os
import socket
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from threading import Condition, Event, Semaphore, get_ident, local
from time import monotonic

import pytest

from netconsole.adapters import trackside_switch as switch_adapter
from netconsole.core.database import Database
from netconsole.models.device import Device
from netconsole.repositories.ac_repository import AcRepository
from netconsole.repositories.device_fact_repository import DeviceFactRepository
from netconsole.repositories.device_repository import DeviceRepository
from netconsole.services import h3c_ac_collect_service as h3c
from netconsole.services.h3c_command_journal import IsolatedH3CJournal
from netconsole.services.job_center.job_context import JobContext
from netconsole.services.job_center.job_registry import get_handler
from netconsole.services.rail_transit import trackside_ap_update_job as worker
from netconsole.services.rail_transit import trackside_optical_collection as collector
from tests.test_v2e_trackside_optical_first_write import (
    AC_HOST, AC_ID, ROW_URL, SITE, SWITCH_HOST, SWITCH_ID, _client, _rows, _setup, _SimulatedCli,
)

_SWITCH_IPS = (SWITCH_HOST, "192.0.2.247", "192.0.2.248")
_SWITCH_UUIDS = (SWITCH_ID, "00000000-0000-4000-8000-000000000047", "00000000-0000-4000-8000-000000000048")
_PLAN_COUNT = 6
_LLD = "display lldp neighbor-information list"
_DOM = "display transceiver diagnosis interface"


class _TransportProbe:
    def __init__(self, monkeypatch, by_switch, ap_roster):
        self.condition = Condition()
        self.release_switch = Event()
        self.release_other_switches = Event()
        self.release_ap = Event()
        self.active = Counter()
        self.holders = Counter()
        self.waiting = 0
        self.peak = Counter()
        self.opened = []
        self.closed = []
        self.without_permit = []
        self.views = []
        self.ap_channel_threads = {}
        self.failing_ap = None
        self.lanes = {host: "switch" for host in by_switch} | {AC_HOST: "ac"} | {
            str(row["ap_ip"]): "ap" for row in ap_roster
        }
        self.by_switch = by_switch
        self.ap_roster = ap_roster
        factory = self

        class ObservedPermit(Semaphore):
            def acquire(self, *args, **kwargs):
                with factory.condition:
                    factory.waiting += 1
                    factory.condition.notify_all()
                try:
                    acquired = super().acquire(*args, **kwargs)
                    if acquired:
                        with factory.condition:
                            factory.holders[get_ident()] += 1
                    return acquired
                finally:
                    with factory.condition:
                        factory.waiting -= 1
                        factory.condition.notify_all()

            def release(self, *args, **kwargs):
                with factory.condition:
                    factory.holders[get_ident()] -= 1
                    assert factory.holders[get_ident()] == 0
                    factory.condition.notify_all()
                return super().release(*args, **kwargs)

        monkeypatch.setattr(collector, "Semaphore", ObservedPermit)
        monkeypatch.setattr(collector.netmiko_connection, "ConnectHandler", self.connect)

        def socket_forbidden(*args, **kwargs):
            raise AssertionError("network connections forbidden in F22")

        monkeypatch.setattr(socket.socket, "connect", socket_forbidden)
        monkeypatch.setattr(socket, "create_connection", socket_forbidden)

    def connect(self, **kwargs):
        host = kwargs["host"]
        assert host in self.lanes, f"unexpected synthetic TEST target: {host}"
        lane = self.lanes[host]
        channel = _Channel(self, host, lane)
        with self.condition:
            self.opened.append(host)
            if lane == "ap":
                self.ap_channel_threads[get_ident()] = host
            if self.holders[get_ident()] != 1:
                self.without_permit.append(host)
            self.active[lane] += 1
            self.peak[lane] = max(self.active[lane], self.peak[lane])
            self.peak["shared"] = max(sum(self.active.values()), self.peak["shared"])
            self.views.append(tuple(self.active[key] for key in ("switch", "ac", "ap")))
            self.condition.notify_all()
        return channel

    def wait_switch_wave(self):
        with self.condition:
            return self.condition.wait_for(lambda: self.active["switch"] == 3, timeout=8)

    def wait_mixed(self):
        with self.condition:
            return self.condition.wait_for(
                lambda: self.active["switch"] == 1 and self.active["ap"] == 2 and self.waiting > 0, timeout=8,
            )

    def assert_released(self):
        assert not any(self.active.values()) and not any(self.holders.values()) and self.waiting == 0
        assert Counter(self.closed) == Counter(self.opened)


class _Channel(_SimulatedCli):
    def __init__(self, probe, host, lane):
        self.probe = probe
        self.actual_host = host
        self.lane = lane
        super().__init__(SWITCH_HOST if lane == "switch" else host, probe.by_switch.get(host, probe.ap_roster))

    def send_command(self, command, **kwargs):
        if self.lane == "switch" and command == _LLD:
            release = self.probe.release_switch if self.actual_host == SWITCH_HOST else self.probe.release_other_switches
            assert release.wait(12), "synthetic switch drain was not released"
        if self.lane == "ap" and command == _DOM:
            assert self.probe.release_ap.wait(10), "synthetic FIT-AP drain was not released"
            if self.actual_host == self.probe.failing_ap:
                raise TimeoutError("F22 diagnostic tripwire must not escape into live progress")
        response = super().send_command(command, **kwargs)
        if self.lane == "switch" and command == _DOM:
            response += response.replace("1/0/1", "1/0/2")
        return response

    def disconnect(self):
        with self.probe.condition:
            assert not self.disconnected
            self.probe.active[self.lane] -= 1
            self.probe.closed.append(self.actual_host)
            self.probe.condition.notify_all()
        super().disconnect()


def _fixture(tmp_path, monkeypatch):
    for key in ("NETCONSOLE_V2_H3C_CAPTURE_ROOT", "NETCONSOLE_V2_H3C_SITE_KEY", "NETCONSOLE_RUNTIME_ROOT"):
        monkeypatch.delenv(key, raising=False)
    for key, value in {
        "NETCONSOLE_RUNTIME_MODE": "test", "NETCONSOLE_ALLOW_PRODUCTION_WRITE": "0",
        "NETCONSOLE_COLLECTION_MODE": "disabled", "NETCONSOLE_DATA_ROOT": str(tmp_path / "data"),
    }.items():
        monkeypatch.setenv(key, value)
    paths, db, _ = _setup(tmp_path, monkeypatch, count=_PLAN_COUNT)
    devices = DeviceRepository(db)
    template = next(device for device in devices.list() if device.device_uuid == SWITCH_ID)
    rows = _rows(_PLAN_COUNT + 1)
    facts = DeviceFactRepository(db)
    by_switch = {}
    for index, (host, device_uuid) in enumerate(zip(_SWITCH_IPS, _SWITCH_UUIDS, strict=True)):
        if index:
            devices.create(Device(
                name=f"F22-SW-{index + 1}", station=template.station, group_id=template.group_id,
                device_type="SW", device_vendor="H3C", device_uuid=device_uuid,
                work_scope_status="included", project_phase="phase_1", primary_address=host,
                ssh_enabled=1, ssh_port=22, ssh_username="synthetic", ssh_password="synthetic",
            ))
        on_switch = [dict(row, apid=str(port)) for port, row in enumerate(rows[index * 2:index * 2 + 2], start=1)]
        by_switch[host] = on_switch
        facts.replace_device_interfaces(device_uuid, [
            {"interface_name": f"GE1/0/{r['apid']}", "link_status": "UP", "pvid": "921", "description": "To AP"}
            for r in on_switch
        ])
        facts.replace_lldp_neighbors(device_uuid, [
            {"local_interface": f"GE1/0/{r['apid']}", "neighbor_mac": r["ap_mac"]} for r in on_switch
        ], preserve_existing=False)
    tripwire = Database(paths.site_db_path("f22-other"))
    tripwire.initialize()
    other = Path(tripwire.path).read_bytes()
    monkeypatch.setattr("netconsole.backend.api.main.find_iperf_tool", lambda *_: None)
    return paths, db, other, rows, _TransportProbe(monkeypatch, by_switch, rows)


@pytest.fixture
def raw_workspace():
    if os.name != "posix":
        pytest.skip("F22 uses the existing POSIX durable switch journal")
    with TemporaryDirectory(prefix="f22-switch-journal-", dir="/tmp") as workspace:
        yield Path(workspace)


def _capture_checks(monkeypatch, paths, raw_workspace, probe):
    monkeypatch.setenv("NETCONSOLE_V2_H3C_CAPTURE_ROOT", str(raw_workspace))
    monkeypatch.setenv("NETCONSOLE_V2_H3C_SITE_KEY", SITE)
    journal = IsolatedH3CJournal(raw_workspace)
    seen = local()
    originals = (IsolatedH3CJournal.bind, switch_adapter.parse_h3c_interfaces, h3c.parse_fit_ap_optical)
    checked_switches = []
    checked_aps = []

    def bound_scope(self, site, session, device):
        seen.switch_scope = (site, session, device)
        return originals[0](self, site, session, device)

    def check_switch_when_parse(raw):
        responses = [journal.read(*seen.switch_scope, ordinal) for ordinal in range(1, 5)]
        assert [event.command for event in responses] == ["screen-length disable", "display interface brief", _DOM, _LLD]
        assert all(event.transport == "SSH" for event in responses)
        assert responses[1].text == raw
        with probe.condition:
            checked_switches.append(seen.switch_scope[2])
        return originals[1](raw)

    def check_ap_when_parse(lldp, optics, *other):
        # Normal FIT-AP product flow writes per-target files after commands
        # and before parsing; this is not a per-command fsync acknowledgement.
        with probe.condition:
            fake_host = probe.ap_channel_threads[get_ident()]
        name = next(row["ap_name"] for row in probe.ap_roster if row["ap_ip"] == fake_host)
        [archived] = paths.trackside_ap_raw_dir(SITE).glob(f"ac/*/fit_ap/{name}.log")
        text = archived.read_text(encoding="utf-8")
        assert f"===== COMMAND: {_LLD} =====" in text
        assert optics and optics in text
        with probe.condition:
            checked_aps.append(fake_host)
        return originals[2](lldp, optics, *other)

    monkeypatch.setattr(IsolatedH3CJournal, "bind", bound_scope)
    monkeypatch.setattr(switch_adapter, "parse_h3c_interfaces", check_switch_when_parse)
    monkeypatch.setattr(h3c, "parse_fit_ap_optical", check_ap_when_parse)
    return journal, checked_switches, checked_aps


def _invoke(paths, db, label, probe, callback=None, cancelled=None):
    def observe_progress(stage, current, total, payload):
        if isinstance(payload, dict) and payload.get("event") == "ac_resource_refresh_completed":
            # The actual callback occurs after it returned its permit. Admit
            # the three-switch wave before the AC opens its next connection.
            assert probe.release_other_switches.wait(12)
        if callback is not None:
            callback(stage, current, total, payload)

    context = JobContext(
        f"f22-{label}", "trackside_ap_optical_update",
        {"site_name": SITE, "db_path": str(db.path), "concurrency": 20, "runtime_concurrency_limit": 3},
        observe_progress, cancelled, paths,
    )
    return get_handler(context.task_type)(context)


def test_registered_whole_scope_uses_shared_limit_planned_ap_and_actual_http(tmp_path, monkeypatch, raw_workspace):
    paths, db, other, rows, probe = _fixture(tmp_path, monkeypatch)
    _journal, checked_switches, checked_aps = _capture_checks(monkeypatch, paths, raw_workspace, probe)
    audit = []
    with ThreadPoolExecutor(max_workers=1) as harness:
        future = harness.submit(_invoke, paths, db, "whole", probe, lambda *args: audit.append(args))
        try:
            assert probe.wait_switch_wave(), (probe.views, probe.opened)
            probe.release_other_switches.set()
            assert probe.wait_mixed(), (probe.views, probe.opened)
        finally:
            probe.release_other_switches.set()
            probe.release_ap.set()
            probe.release_switch.set()
        result = future.result(timeout=12)
    probe.assert_released()
    assert (1, 0, 2) in probe.views and probe.peak["shared"] == probe.peak["switch"] == 3
    assert probe.peak["ac"] == 1 and 2 <= probe.peak["ap"] <= 3
    assert str(rows[-1]["ap_ip"]) not in probe.opened, (probe.opened, result)
    assert probe.without_permit == [], (probe.without_permit, probe.opened)
    assert result["scope"] == "all" and result["status"] == "SUCCESS", (result["failures"], result["warnings"], result["skipped"])
    assert result["requested_concurrency"] == 20
    assert result["effective_concurrency"] == result["fit_ap_effective_concurrency"] == result["platform_concurrency_limit"] == 3
    assert result["switch_total"] == result["switch_success_count"] == 3
    assert result["fit_ap_total"] == result["fit_ap_success_count"] == _PLAN_COUNT
    assert result["error_code"] == "" and result["fit_ap_failed_count"] == 0
    assert sorted(checked_switches) == sorted(_SWITCH_UUIDS)
    assert sorted(checked_aps) == sorted(row["ap_ip"] for row in rows[:-1])
    structured = [payload for _, _, _, payload in audit if isinstance(payload, dict)]
    [plan] = [event for event in structured if event.get("event") == "plan_ready"]
    assert plan["ac_device_uuid"] == AC_ID and plan["total"] == _PLAN_COUNT
    assert any(total == 10 and payload.get("total") == 6
               for _, _, total, payload in audit if isinstance(payload, dict) and payload.get("event") == "plan_ready")
    switch_events = [event for event in structured if event.get("event") == "switch_completed"]
    assert {event["device_uuid"] for event in switch_events} == {*_SWITCH_UUIDS}
    pending_aps = set()
    completed_aps = set()
    for event in structured:
        if event.get("event") == "ap_started":
            pending_aps.add(event["ap_uuid"])
            assert len(pending_aps) <= 3
        if event.get("event") == "ap_completed":
            assert event["collect_run_uuid"] == plan["collect_run_uuid"] and event["ac_device_uuid"] == AC_ID
            assert event["status"] == "success"
            pending_aps.remove(event["ap_uuid"])
            completed_aps.add(event["ap_name"])
    assert not pending_aps and completed_aps == {row["ap_name"] for row in rows[:-1]}
    fit_round, = result["round_summaries"]
    assert fit_round["ac_device_uuid"] == AC_ID and fit_round["requested_concurrency"] == 20
    assert fit_round["effective_concurrency"] == 3
    session = result["session_id"]
    meta = json.loads((paths.trackside_ap_update_session_dir(SITE, session) / "session_meta.json").read_bytes())
    assert meta["session_id"] == session and meta["site"] == SITE and meta["station_switch_total"] == 3
    with _client(paths, tmp_path) as client:
        for fixture in rows[:-1]:
            response = client.get(ROW_URL, params={"query": fixture["ap_name"], "expected_site": SITE})
            assert response.status_code == 200, response.text
            row, = response.json()["items"]
            assert row["ap_name"] == fixture["ap_name"]
            assert row["switch_optical"]["rx_power"] == "-6.10" and row["ap_optical"]["rx_power"] == "-17.10"
        wrong = client.get(ROW_URL, params={"expected_site": "f22-other"})
        assert wrong.status_code == 409
    assert paths.site_db_path("f22-other").read_bytes() == other


def test_registered_cancel_drains_admitted_replies_without_connecting_queued_aps(tmp_path, monkeypatch, raw_workspace):
    paths, db, other, _rows, probe = _fixture(tmp_path, monkeypatch)
    journal, checked_switches, checked_aps = _capture_checks(monkeypatch, paths, raw_workspace, probe)
    cancel_marker = Event()
    runtime_cancelled = Event()
    monkeypatch.setattr(worker, "Event", lambda: runtime_cancelled)
    audit = []
    with ThreadPoolExecutor(max_workers=1) as harness:
        future = harness.submit(_invoke, paths, db, "cancel", probe, lambda *args: audit.append(args), cancel_marker.is_set)
        try:
            assert probe.wait_switch_wave(), (probe.views, probe.opened)
            probe.release_other_switches.set()
            assert probe.wait_mixed(), (probe.views, probe.opened)
            admitted = tuple(probe.opened)
            assert Counter(probe.lanes[host] for host in admitted)["ap"] == 2
            started = monotonic()
            cancel_marker.set()
            assert runtime_cancelled.wait(2), "quiet device I/O did not observe task-centre cancellation"
        finally:
            probe.release_other_switches.set()
            probe.release_ap.set()
            probe.release_switch.set()
        result = future.result(timeout=8)
    probe.assert_released()
    assert probe.opened == list(admitted), (admitted, probe.opened)
    assert monotonic() - started < 8, "draining fake bounded open commands did not terminate"
    assert result["terminal_state"] == "CANCELLED"
    progress = [payload for _, _, _, payload in audit if isinstance(payload, dict)]
    assert not [e for e in progress if e.get("event") == "ap_completed" and e.get("status") != "success"]
    admitted_aps = {host for host in admitted if probe.lanes[host] == "ap"}
    assert set(checked_aps) == admitted_aps and result["fit_ap_success_count"] == 2
    assert {row["ap_ip"] for row in AcRepository(db).list_all_fit_ap_optical()} == admitted_aps
    assert SWITCH_ID not in checked_switches
    returned = journal.read(SITE, result["session_id"], SWITCH_ID, 4)
    assert returned.command == _LLD and "Local Interface" in returned.text
    meta = json.loads((paths.trackside_ap_update_session_dir(SITE, result["session_id"]) / "session_meta.json").read_bytes())
    assert meta["status"] == "CANCELLED" and meta["site"] == SITE
    assert paths.site_db_path("f22-other").read_bytes() == other


def test_planned_identity_conflict_and_mac_only_ambiguity_fail_closed():
    def row(uuid, mac, ip="198.51.100.21"):
        return {"ap_uuid": uuid, "ap_mac": mac, "ap_ip": ip}

    def no_need_to_scan():
        pytest.fail("no unresolved MAC-only authorization, no site-wide lookup")

    good = row("only-owner", "0200-0000-0021")
    known_wrong_mac = row("only-owner", "0200-0000-0042")
    known_missing_mac = row("only-owner", "")
    same_mac_other_uuid = row("other-owner", "02:00:00:00:00:21")
    missing_uuid_for_owned_mac = row("", good["ap_mac"])
    ip_only = row("", "")
    plan = [good, row("", good["ap_mac"]), ip_only]
    candidates = [good, known_wrong_mac, known_missing_mac, same_mac_other_uuid, missing_uuid_for_owned_mac, ip_only]
    assert collector._filter_planned_fit_ap_resources(candidates, plan, no_need_to_scan) == [good]
    assert not collector._filter_planned_fit_ap_resources(
        candidates, [good, known_wrong_mac], no_need_to_scan,
    )
    assert not collector._filter_planned_fit_ap_resources(
        candidates, [good, same_mac_other_uuid], no_need_to_scan,
    )
    legacy = row("first-discovered", "0200-0000-00aa")
    legacy_plan = [row("", "02:00:00:00:00:aa")]
    assert collector._filter_planned_fit_ap_resources([legacy], legacy_plan, lambda: [legacy]) == [legacy]
    alias_at_other_ac = row("second-discovered", legacy["ap_mac"], "198.51.100.22")
    assert not collector._filter_planned_fit_ap_resources(
        [legacy], legacy_plan, lambda: [legacy, alias_at_other_ac],
    )
    assert not collector._filter_planned_fit_ap_resources([legacy], legacy_plan, lambda: [])


def test_registered_failure_reports_typed_ap_status_without_command_or_secret_payload(tmp_path, monkeypatch):
    paths, db, _, rows, probe = _fixture(tmp_path, monkeypatch)
    probe.failing_ap = rows[1]["ap_ip"]
    audit = []
    original = worker.collect_trackside_optical

    def with_sensitive_fields(*args, **kwargs):
        callback = kwargs["progress_callback"]

        def guarded(current, total, details=None):
            if isinstance(details, dict):
                details = dict(details, raw_output="private-cli-tripwire", password="private-password-tripwire")
            callback(current, total, details)

        return original(*args, **{**kwargs, "progress_callback": guarded})

    monkeypatch.setattr(worker, "collect_trackside_optical", with_sensitive_fields)
    probe.release_other_switches.set()
    probe.release_switch.set()
    probe.release_ap.set()
    result = _invoke(paths, db, "failure", probe, lambda *args: audit.append(args))
    probe.assert_released()
    assert result["status"] == "PARTIAL_SUCCESS" and result["switch_success_count"] == 3
    assert result["fit_ap_failed_count"] == 1 and result["fit_ap_success_count"] == _PLAN_COUNT - 1
    failures = [payload for _, _, _, payload in audit if isinstance(payload, dict)
                and payload.get("event") == "ap_completed" and payload.get("status") == "failed"]
    assert failures and {x["ap_ip"] for x in failures} == {probe.failing_ap}
    assert all(x["message"] == "AP 侧光衰采集失败" and x.get("reason_code") for x in failures)
    assert "private-cli-tripwire" not in str(audit) and "private-password-tripwire" not in str(audit)
    assert "diagnostic tripwire" not in str(audit)


def test_concurrent_target_ap_updates_refresh_only_the_owning_ac(tmp_path, monkeypatch):
    paths, db, _ = _setup(tmp_path, monkeypatch, count=1)
    devices = DeviceRepository(db)
    second_ac_uuid = "00000000-0000-4000-8000-000000000099"
    devices.create(Device(
        name="F22-AC-2", device_type="AC", device_vendor="H3C",
        device_uuid=second_ac_uuid, work_scope_status="included",
        project_phase="phase_1", primary_address="192.0.2.249",
        ssh_enabled=1, ssh_port=22, ssh_username="synthetic", ssh_password="synthetic",
    ))
    second_ap = dict(
        _rows(1)[0], ap_uuid="f22-ap-owned-by-second-ac", ap_name="F22AP002",
        ap_mac="0200-0000-0099", serial_number="F22SECONDAC0001",
    )
    AcRepository(db).replace_fit_ap_resources(second_ac_uuid, [second_ap])
    resources_before = AcRepository(db).list_all_fit_ap_resources_with_metadata()

    entered = Condition()
    refreshed = []

    def record_resource_refresh(device, *_args, **_kwargs):
        with entered:
            refreshed.append(str(device.device_uuid))
            entered.notify_all()
            assert entered.wait_for(lambda: len(refreshed) == 2, timeout=5)
        return SimpleNamespace(success=False, error_message="synthetic resource refresh stopped")

    monkeypatch.setattr(collector, "collect_h3c_ac_resources", record_resource_refresh)
    first_ap_uuid = _rows(1)[0]["ap_uuid"]
    scopes = (("f22-ap-task-first", first_ap_uuid), ("f22-ap-task-second", second_ap["ap_uuid"]))

    def run_scope(task_id, ap_uuid):
        return collector.collect_trackside_optical(
            devices, SITE, paths, [], target_ap_uuid=ap_uuid, scope_restricted=True,
            task_id=task_id, runtime_concurrency_limit=1,
        )

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [executor.submit(run_scope, task_id, ap_uuid) for task_id, ap_uuid in scopes]
        for future in futures:
            future.result(timeout=10)

    assert Counter(refreshed) == Counter((AC_ID, second_ac_uuid))
    assert AcRepository(db).list_all_fit_ap_resources_with_metadata() == resources_before
    with db.connect_readonly() as conn:
        admitted_ac_resources = {
            (str(row["device_uuid"]), str(row["task_id"]))
            for row in conn.execute(
                "SELECT device_uuid, task_id FROM trackside_ac_resource_publications"
            )
        }
    assert admitted_ac_resources == {(AC_ID, scopes[0][0]), (second_ac_uuid, scopes[1][0])}
