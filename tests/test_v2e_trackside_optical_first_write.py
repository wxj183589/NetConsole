"""E16: real registered trackside update job and HTTP readback, with simulated H3C CLI only."""

from __future__ import annotations

import json

import pytest
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from functools import wraps
from threading import Event, Lock, local
from time import perf_counter, thread_time

from fastapi.testclient import TestClient

from netconsole.backend.api.main import create_app
from netconsole.core import performance_profiling
from netconsole.core.database import Database
from netconsole.core.paths import PathResolver
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.models.device import Device
from netconsole.repositories.ac_repository import AcRepository, TRACKSIDE_AP_PLAN_MODE
from netconsole.repositories.ap_identity_repository import ApIdentityRepository
from netconsole.repositories.device_fact_repository import DeviceFactRepository
from netconsole.repositories.device_group_repository import DeviceGroupRepository
from netconsole.repositories.device_repository import DeviceRepository
from netconsole.repositories.trackside_switch_publication import TracksideSwitchPublicationRepository
from netconsole.services import h3c_ac_collect_service as h3c
from netconsole.services.job_center.job_context import JobContext
from netconsole.services.job_center.job_registry import get_handler
from netconsole.services.rail_transit import trackside_ap_update_job as job
from netconsole.services.rail_transit import trackside_optical_collection as collector
from tests.test_ac_management import FakeOpticalConnection
from tests.test_trackside_ap_plan_endpoint_stability import _NoopAsyncService
from tests.test_trackside_ap_web import _stable_station_id


SITE = "demo"
SWITCH_HOST = "192.0.2.250"
AC_HOST = "192.0.2.251"
SWITCH_ID = "00000000-0000-4000-8000-000000000001"
AC_ID = "00000000-0000-4000-8000-000000000002"
ROW_URL = "/api/rail-transit/trackside-ap-business/rows"


def _name(n):
    return f"E16AP{n:03d}"


def _addr(n):
    return f"198.51.100.{n}"


def _mac(n):
    return f"0200-0000-{n:04x}"


def _rows(count):
    return [
        {
            "ap_uuid": f"smoke-e16-ap-{n}",
            "ap_name": _name(n),
            "ap_ip": _addr(n),
            "ap_mac": _mac(n),
            "serial_number": f"FIXTURE{n:08d}",
            "apid": str(n),
            "state": "R/M",
            "model": "WA6638",
        }
        for n in range(1, count + 1)
    ]


class _SimulatedCli(FakeOpticalConnection):
    def __init__(self, host, rows):
        self.host = host
        self.commands = []
        self.disconnected = False
        self.rows = rows

    def send_command(self, command, **kwargs):
        self.commands.append(command)
        if self.host == AC_HOST:
            if command == "display version":
                return "H3C Comware Software, Version 7.1.070, Release 6607P20"
            if command == "display wlan ap all":
                return (
                    "AP name APID State Model Serial ID Group name Online time Clients Mode IP address\n"
                    + "\n".join(
                        f"{r['ap_name']} {r['apid']} R/M WA6638 {r['serial_number']} TRACK 1:02:03:04 0 Fit {r['ap_ip']}"
                        for r in self.rows
                    )
                )
            if command == "display wlan ap all address":
                return "AP name IP address MAC address\n" + "\n".join(
                    f"{r['ap_name']} {r['ap_ip']} {r['ap_mac']}" for r in self.rows
                )
            return f"<E16AC>{command}\nCommand Result=Success\n<E16AC>"
        if self.host == SWITCH_HOST and command == "display lldp neighbor-information list":
            return "Local Interface    Chassis ID          Port ID             System Name\n" + "\n".join(
                f"GE1/0/{r['apid']:<11} {r['ap_mac']:<19} GigabitEthernet1/0/2 {r['ap_name']}" for r in self.rows
            )
        if self.host == SWITCH_HOST and command == "display interface brief":
            return (
                "Brief information on interfaces in bridge mode:\n"
                "Link: ADM - administratively down; Stby - standby\n"
                "Interface            Link Speed   Duplex Type PVID Description\n"
                + "\n".join(f"GE1/0/{r['apid']:<14} UP   1G      F(a)   A    921  To AP" for r in self.rows)
            )
        reply = super().send_command(command, **kwargs)
        if self.host != SWITCH_HOST and command == "display transceiver diagnosis interface":
            return reply.replace("-6.10", "-17.10")
        if self.host != SWITCH_HOST and command == "display lldp neighbor-information list":
            return ""
        return reply

    def send_command_timing(self, command, **kwargs):
        return self.send_command(command, **kwargs)


def _setup(tmp_path, monkeypatch, count, *, retired=False):
    paths = PathResolver(app_root=tmp_path, data_root=tmp_path / "data")
    db = Database(paths.site_db_path(SITE))
    db.initialize()
    devices = DeviceRepository(db)
    station = DeviceGroupRepository(db, SITE).create("车站")
    for name, host, device_id, device_type, group in [
        ("E16SW", SWITCH_HOST, SWITCH_ID, "SW", station.id),
        ("E16AC", AC_HOST, AC_ID, "AC", None),
    ]:
        devices.create(Device(
            name=name, station="E16验证站" if group else "", device_uuid=device_id,
            group_id=group, device_type=device_type, device_vendor="H3C", project_phase="phase_1",
            work_scope_status="included", primary_address=host,
            ssh_enabled=1, ssh_port=22, ssh_username="fixture", ssh_password="fixture",
        ))
    rows = _rows(count)
    ac = AcRepository(db)
    ac.replace_fit_ap_resources(AC_ID, rows)
    node_id = "e16-station"
    station_id = _stable_station_id(node_id)
    result = ac.import_ap_extension_points([
        {"site_id": SITE, "belong_type": "__base_station__", "station_id": station_id,
         "station_name": "E16验证站", "raw_payload_json": json.dumps({
             "node_uid": node_id, "canonical_station_name": "E16验证站", "sort_order": 1,
         })},
        *[
            {"site_id": SITE, "belong_type": "station", "station_id": station_id,
             "station_name": "E16验证站", "ap_name": r["ap_name"], "ap_mac_display": r["ap_mac"],
             "raw_payload_json": json.dumps({
                 "station_node_uid": node_id, "operation_status": "in_service",
                 "project_id": SITE, "ap_uuid": r["ap_uuid"],
             })}
            for r in rows
        ],
    ])
    assert result["success_rows"] == count + 1
    ac.replace_trackside_ap_plan_rows(TRACKSIDE_AP_PLAN_MODE, [{
        "station_id": station_id, "station_name": "E16验证站", "sequence_no": 1,
        "ap_count": count, "management_vlan": 921, "ap_management_vlans": "921", "sort_order": 0,
    }])
    if retired:
        with closing(db.connect()) as conn:
            conn.execute("DROP TABLE ac_fit_ap_optical_history")
            conn.execute("DROP TABLE ap_optical_history")
            conn.commit()
    facts = DeviceFactRepository(db)
    facts.replace_device_interfaces(SWITCH_ID, [
        {"interface_name": f"GE1/0/{n}", "link_status": "UP", "pvid": "921", "description": "To AP"}
        for n in range(1, count + 1)
    ])
    facts.replace_lldp_neighbors(SWITCH_ID, [
        {"local_interface": f"GE1/0/{r['apid']}", "neighbor_mac": r["ap_mac"]}
        for r in rows
    ], preserve_existing=False)
    paths.config_dir.mkdir(parents=True, exist_ok=True)
    paths.app_config_path.write_text(json.dumps({"current_site": SITE}), encoding="utf-8")
    connections = []

    def connect(**kwargs):
        host = kwargs["host"]
        assert host in {SWITCH_HOST, AC_HOST, *(r["ap_ip"] for r in rows)}
        connection = _SimulatedCli(host, rows)
        connections.append(connection)
        return connection

    monkeypatch.setattr(collector.netmiko_connection, "ConnectHandler", connect)
    return paths, db, connections


class _Profile:
    def __init__(self, monkeypatch, *, use_previous_lookup=False):
        self.local = local()
        self.lock = Lock()
        self.statements = defaultdict(Counter)
        self.time = defaultdict(Counter)
        self.slowest = defaultdict(dict)
        self.wait_start = {}
        self.wait_finish = {}
        profile_sql = performance_profiling._profile_sql

        def measured_sql(operation, *args):
            stage = getattr(self.local, "stage", None)
            if not stage:
                return profile_sql(operation, *args)
            sql = " ".join(args[0].split())
            keyword = sql.split(" ", 3)[2] if sql.startswith("INSERT INTO ") else sql
            hook = self.wait_start.get((stage, keyword))
            finish = self.wait_finish.get((stage, keyword))
            if hook:
                hook()
            elapsed = perf_counter()
            cpu = thread_time()
            try:
                return profile_sql(operation, *args)
            finally:
                delta = (perf_counter() - elapsed) * 1000
                cpu_delta = (thread_time() - cpu) * 1000
                with self.lock:
                    self.statements[stage][sql] += 1
                    self.time[stage]["sql_wall"] += delta
                    self.time[stage]["sql_cpu"] += cpu_delta
                    self.slowest[stage][sql] = max(delta, self.slowest[stage].get(sql, 0))
                if finish:
                    finish.set()

        monkeypatch.setattr(performance_profiling, "_profile_sql", measured_sql)
        if use_previous_lookup:
            _force_previous_lifecycle_read(monkeypatch)
        for owner, name, label in [
            (job, "load_trackside_ap_business_snapshot", "snapshot"),
            (Database, "initialize", "schema_initialize"),
            (collector, "_persist_result", "switch_write"),
            (collector, "collect_h3c_ac_resources", "ac_refresh"),
            (h3c, "_collect_single_fit_ap_optical", "ap_transport"),
            (AcRepository, "replace_fit_ap_optical", "ap_write"),
            (ApIdentityRepository, "rebuild_index", "identity"),
        ]:
            self._wrap(monkeypatch, owner, name, label)

    def _wrap(self, monkeypatch, owner, name, label):
        original = getattr(owner, name)

        @wraps(original)
        def timed(*args, **kwargs):
            previous = getattr(self.local, "stage", None)
            self.local.stage = label
            elapsed = perf_counter()
            cpu = thread_time()
            try:
                return original(*args, **kwargs)
            finally:
                wall_delta = (perf_counter() - elapsed) * 1000
                cpu_delta = (thread_time() - cpu) * 1000
                with self.lock:
                    self.time[label]["calls"] += 1
                    self.time[label]["wall"] += wall_delta
                    self.time[label]["cpu"] += cpu_delta
                self.local.stage = previous

        monkeypatch.setattr(owner, name, timed)

    def receipt(self):
        return {
            stage: {
                **{name: round(value, 3) for name, value in times.items()},
                "sql_calls": self.statements[stage].total(),
                "historical_table_probes": sum(
                    calls for sql, calls in self.statements[stage].items()
                    if "name IN ('ac_fit_ap_optical_history', 'ap_optical_history')" in sql
                ),
                "current_side_scopes": sum(
                    calls for sql, calls in self.statements[stage].items()
                    if "(ap_identity=? OR ap_uuid=?)" in sql
                ),
                "top_counts": [(sql[:230], n) for sql, n in self.statements[stage].most_common(5)],
                "slowest_sql": [(sql[:230], round(t, 3))
                                for sql, t in sorted(self.slowest[stage].items(), key=lambda p: -p[1])[:4]],
            }
            for stage, times in self.time.items()
        }


def _run(paths, db, tag):
    context = JobContext(
        f"e16-{tag}", "trackside_ap_optical_update",
        {"site_name": SITE, "db_path": str(db.path), "concurrency": 10, "runtime_concurrency_limit": 2},
        None, None, paths,
    )
    return get_handler(context.task_type)(context)


def _client(paths, tmp_path):
    app = create_app(
        RuntimeMode.TEST, paths=paths, agent_service=_NoopAsyncService(),
        traffic_service=_NoopAsyncService(), frontend_dist=tmp_path / "missing-frontend",
    )
    return TestClient(app)


def _readback(client):
    response = client.get(ROW_URL, params={"query": "E16AP001"})
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.parametrize(
    "retired, warm_page, previous",
    [(False, True, True), (False, True, False), (True, False, False)],
    ids=("legacy-warm-previous", "legacy-warm-candidate", "native-cold-candidate"),
)
def test_first_and_followup_registered_optical_job(tmp_path, monkeypatch, retired, warm_page, previous):
    paths, db, connections = _setup(tmp_path, monkeypatch, count=16, retired=retired)
    client = _client(paths, tmp_path)
    if warm_page:
        before, = _readback(client)["items"]
        assert before["switch_optical"]["rx_power"] == before["ap_optical"]["rx_power"] == ""

    for label in ("first", "repeat"):
        with monkeypatch.context() as measure:
            profile = _Profile(measure, use_previous_lookup=previous)
            started = perf_counter()
            result = _run(paths, db, label)
            duration = (perf_counter() - started) * 1000
            print("registered", retired, warm_page, previous, label, "job_ms", round(duration, 3), result["status"])
            print(label, "task_receipt", json.dumps(result, ensure_ascii=False, sort_keys=True))
            metrics = profile.receipt()
            print(label, json.dumps(metrics, ensure_ascii=False))
        assert "schema_initialize" not in metrics
        assert metrics["ap_write"]["current_side_scopes"] == (32 if previous else 16)
        assert result["switch_success_count"] == 1
        assert result["fit_ap_success_count"] == 16
        assert result["error_code"] == "" and not result["persistence_errors"]
        with closing(db.connect_readonly()) as conn:
            assert conn.execute("SELECT count(*) FROM ac_fit_ap_optical WHERE ac_device_uuid=?", (AC_ID,)).fetchone()[0] == 16
            assert conn.execute("SELECT count(*) FROM trackside_ap_optical_lifecycle").fetchone()[0] >= 1
            assert bool(conn.execute("SELECT count(*) FROM optical_history").fetchone()[0]) is retired
        dto = _readback(client)
        print(label, "full_rows_dto", json.dumps(dto, ensure_ascii=False, sort_keys=True))
        row, = dto["items"]
        assert row["switch_optical"]["rx_power"] == "-6.10"
        assert row["ap_optical"]["rx_power"] == "-17.10"
    client.close()
    assert all(c.disconnected for c in connections)


@pytest.mark.parametrize("hold_to_deadline", (False, True), ids=("released", "busy-timeout"))
@pytest.mark.parametrize("previous", (False, True), ids=("candidate", "previous"))
def test_wal_readback_while_switch_write_waits_for_external_writer(tmp_path, monkeypatch, hold_to_deadline, previous):
    paths, db, _connections = _setup(tmp_path, monkeypatch, count=3)
    ap_may_refresh = Event()
    if hold_to_deadline:
        refresh = collector.collect_h3c_ac_resources

        def after_external_writer(*args, **kwargs):
            assert ap_may_refresh.wait(20)
            return refresh(*args, **kwargs)

        monkeypatch.setattr(collector, "collect_h3c_ac_resources", after_external_writer)
    client = _client(paths, tmp_path)
    profile = _Profile(monkeypatch, use_previous_lookup=previous)
    before_begin = Event()
    writer_ready = Event()
    writing = Event()
    finished = Event()
    statement = ("switch_publication_begin", "BEGIN IMMEDIATE")
    original_finish = TracksideSwitchPublicationRepository.finish

    @wraps(original_finish)
    def observe_switch_finish(repository, *args, **kwargs):
        if repository._table != "trackside_switch_publications" or kwargs.get("state") != "published":
            return original_finish(repository, *args, **kwargs)
        prior = getattr(profile.local, "stage", None)
        profile.local.stage = statement[0]
        try:
            return original_finish(repository, *args, **kwargs)
        finally:
            profile.local.stage = prior

    monkeypatch.setattr(TracksideSwitchPublicationRepository, "finish", observe_switch_finish)

    def position_before_begin():
        # Pause before the worker gets its transaction. Pausing at an INSERT
        # inside finish() deadlocks the independent writer against the worker.
        profile.wait_start.pop(statement)
        before_begin.set()
        assert writer_ready.wait(5)
        writing.set()

    profile.wait_start[statement] = position_before_begin
    profile.wait_finish[statement] = finished
    with ThreadPoolExecutor(max_workers=1) as executor, closing(db.connect()) as writer:
        future = executor.submit(_run, paths, db, "wal-writer-held")
        try:
            assert before_begin.wait(5)
            assert writer.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
            writer.execute("BEGIN IMMEDIATE")
            writer_ready.set()
            assert writing.wait(5)
            before, = _readback(client)["items"]
            assert not finished.is_set(), "switch write transaction began while the independent WAL writer held its lock"
            assert before["switch_optical"]["rx_power"] == ""
            if hold_to_deadline:
                assert finished.wait(15), "expected the original SQLite busy timeout"
        finally:
            writer.rollback()
            writer_ready.set()
            ap_may_refresh.set()
        result = future.result(timeout=15)
    assert finished.is_set()
    assert result["fit_ap_success_count"] == 3
    after, = _readback(client)["items"]
    if hold_to_deadline:
        assert result["status"] == "FAILED" and result["error_code"] == "TRACKSIDE_PERSISTENCE_FAILED"
        failure, = result["persistence_errors"]
        assert failure["stage"] == "switch_optical.persist" and failure["sqlite_errorname"] == "SQLITE_BUSY"
        assert before["switch_optical"] == after["switch_optical"]
    else:
        assert result["switch_success_count"] == 1 and result["status"] == "SUCCESS"
        assert result["error_code"] == "" and not result["persistence_errors"]
        assert after["switch_optical"]["rx_power"] == "-6.10"
    assert after["ap_optical"]["rx_power"] == "-17.10"
    client.close()
    print("writer-held", previous, hold_to_deadline, json.dumps(profile.receipt(), ensure_ascii=False))


def _force_previous_lifecycle_read(monkeypatch):
    """Old arm: only restore the duplicate SELECT, with the same production function and inputs."""
    from netconsole.core.storage import optical_retention

    project = getattr(optical_retention, "_update_trackside_ap_optical_lifecycle", None)
    if project is not None:
        def reread(*args, **kwargs):
            kwargs["observed"] = None
            return project(*args, **kwargs)

        monkeypatch.setattr(optical_retention, "_update_trackside_ap_optical_lifecycle", reread)


def _clone_seed(paths, isolated_root):
    from shutil import copy2

    arm_paths = PathResolver(app_root=isolated_root, data_root=isolated_root / "data")
    db = Database(arm_paths.site_db_path(SITE))
    db.path.parent.mkdir(parents=True)
    copy2(paths.site_db_path(SITE), db.path)
    arm_paths.config_dir.mkdir(parents=True)
    copy2(paths.app_config_path, arm_paths.app_config_path)
    return arm_paths, db


def _ledger(db):
    with closing(db.connect_readonly()) as conn:
        return {
            table: [dict(row) for row in conn.execute(f"SELECT * FROM {table} ORDER BY id").fetchall()]
            for table in ("optical_current", "optical_history", "ap_optical_treatment",
                          "ap_optical_treatment_events", "trackside_ap_optical_lifecycle", "ac_fit_ap_optical")
        }


def test_same_full_optical_http_and_ledger_with_and_without_transaction_read_reuse(tmp_path, monkeypatch):
    from datetime import datetime, timezone
    from hashlib import sha256
    from itertools import count
    from uuid import UUID

    from netconsole.core.storage import optical_retention
    from netconsole.services import trackside_ap_export_service as snapshot
    from netconsole.services.ap_identity import ApIdentityQueryService
    from netconsole.services.rail_transit import trackside_ap_runtime_snapshot

    def digest(value):
        return sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()

    class FixedSnapshotTime(datetime):
        @classmethod
        def now(cls, tz=None):
            fixed = datetime(2027, 1, 4, 10, tzinfo=timezone.utc)
            return fixed.astimezone(tz) if tz else fixed.astimezone().replace(tzinfo=None)

    paths, seed, _connections = _setup(tmp_path / "seed", monkeypatch, count=3, retired=True)
    ApIdentityQueryService(seed).rebuild_index("synthetic-seed")
    with closing(seed.connect()) as conn:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    seed_hash = sha256(seed.path.read_bytes()).hexdigest()
    monkeypatch.setattr(snapshot, "datetime", FixedSnapshotTime)
    monkeypatch.setattr(trackside_ap_runtime_snapshot, "datetime", FixedSnapshotTime)
    monkeypatch.setattr(snapshot, "perf_counter", lambda: 0.0)
    monkeypatch.setattr(snapshot, "uuid4", lambda: UUID(int=1))
    monkeypatch.setattr(AcRepository, "_now", staticmethod(lambda: "2027-01-04T10:00:00+00:00"))
    common = {
        **_rows(3)[0],
        "status": "success", "tx_power": "-3.30",
        "switch_device_id": SWITCH_ID, "switch_interface": "GE1/0/1",
        "switch_collected_at": "2027-01-04T08:00:00+00:00", "switch_rx_power": "-9.80", "switch_tx_power": "-2.40",
    }
    sequence = [
        {**common, "rx_power": "-18.45", "collected_at": "2027-01-04T08:01:00+00:00"},
        {**common, "rx_power": "-18.45", "collected_at": "2027-01-04T08:02:00+00:00"},
        {**common, "rx_power": "-6.85", "collected_at": "2027-01-04T08:00:30+00:00"},
        {**common, "rx_power": None, "status": "timeout", "collected_at": "2027-01-04T08:03:00+00:00"},
        {**common, "rx_power": "0", "collected_at": "2027-01-04T08:04:00+00:00"},
        {**common, "rx_power": "-18.70", "collected_at": "2027-01-04T08:05:00+00:00"},
    ]
    results, scopes = {}, {}
    for label, previous in (("repeat-read", True), ("reuse-in-transaction", False)):
        arm_paths, db = _clone_seed(paths, tmp_path / label)
        assert sha256(db.path.read_bytes()).hexdigest() == seed_hash
        repo = AcRepository(db)
        client = _client(arm_paths, tmp_path)
        receipts = []
        with monkeypatch.context() as arm:
            event_uuids = count(1024)
            arm.setattr(optical_retention, "uuid4", lambda: UUID(int=next(event_uuids)))
            profile = _Profile(arm, use_previous_lookup=previous)
            for row in sequence:
                repo.replace_fit_ap_optical(AC_ID, [row])
                issues = client.get(f"{ROW_URL.rsplit('/', 1)[0]}/issues",
                                    params={"ap_uuid": row["ap_uuid"], "expected_site": SITE})
                wrong = client.get(f"{ROW_URL.rsplit('/', 1)[0]}/issues",
                                   params={"ap_uuid": row["ap_uuid"], "expected_site": "other"})
                assert issues.status_code == 200 and wrong.status_code == 409
                receipts.append((_ledger(db), _readback(client), issues.json(), wrong.json()))
            scopes[label] = profile.receipt()["ap_write"]["current_side_scopes"]
        results[label] = receipts
        client.close()
    def differences(left, right, path=()):
        if type(left) is not type(right):
            return [(path, left, right)]
        if isinstance(left, dict) and left.keys() == right.keys():
            return [diff for k in left for diff in differences(left[k], right[k], (*path, k))]
        if isinstance(left, (list, tuple)) and len(left) == len(right):
            return [diff for n, pair in enumerate(zip(left, right, strict=True))
                    for diff in differences(*pair, (*path, n))]
        return [(path, left, right)] if left != right else []

    mismatches = differences(results["repeat-read"], results["reuse-in-transaction"])
    assert not mismatches, mismatches[:15]
    assert scopes == {"repeat-read": 8, "reuse-in-transaction": 4}
    receipts = results["reuse-in-transaction"]
    assert receipts[0][0]["trackside_ap_optical_lifecycle"][0]["status"] == "ACTIVE"
    assert receipts[4][0]["trackside_ap_optical_lifecycle"][0]["status"] == "RECOVERED"
    assert receipts[5][0]["trackside_ap_optical_lifecycle"][0]["status"] == "ACTIVE"
    assert [row["event_status"] for row in receipts[-1][0]["ap_optical_treatment_events"]] == ["RESOLVED", "OPEN"]
    assert {(r["side"], r["rx_dbm"]) for r in receipts[0][0]["optical_current"]} == {("AP", "-18.45"), ("SWITCH", "-9.8")}
    print("differential", seed_hash, digest(receipts), scopes)


def test_different_legacy_identity_and_autocommit_keep_separate_read(tmp_path, monkeypatch):
    from netconsole.core.storage import optical_retention
    from netconsole.services.ap_identity import ApIdentityQueryService

    _paths, db, _connections = _setup(tmp_path, monkeypatch, count=1, retired=True)
    ApIdentityQueryService(db).rebuild_index("synthetic-seed")
    ap_uuid = _rows(1)[0]["ap_uuid"]
    row = {**_rows(1)[0], "rx_power": "-17", "status": "success", "switch_device_id": SWITCH_ID,
           "switch_interface": "GE1/0/1", "switch_rx_power": "-18",
           "collected_at": "2027-01-05T01:05:00+00:00", "switch_collected_at": "2027-01-05T00:00:00+00:00"}
    now = "2027-01-05T02:00:00+00:00"
    with closing(db.connect()) as conn:
        for side in ("AP", "SWITCH"):
            optical_retention.upsert_optical_current_and_history(conn, row, site_id=SITE, now=now, side=side)
        calls = []
        original = optical_retention._current_side_rows

        def recorded(*args, **kwargs):
            calls.append((args[1:], kwargs))
            return original(*args, **kwargs)

        monkeypatch.setattr(optical_retention, "_current_side_rows", recorded)
        optical_retention.update_ap_optical_treatment(
            conn, site_id=SITE, ap_identity=ap_uuid, source_row={**row, "ap_identity": "legacy-other"}, now=now,
        )
        assert [call[0][1] for call in calls] == [ap_uuid, "legacy-other"]
        conn.commit()
        calls.clear()
        assert not conn.in_transaction
        optical_retention.update_ap_optical_treatment(conn, site_id=SITE, ap_identity=ap_uuid, source_row=row, now=now)
        assert [call[0][1] for call in calls] == [ap_uuid, ap_uuid]
        conn.rollback()


def test_optical_uuid_index_is_experimental_and_preserves_complete_query(tmp_path):
    from netconsole.core.storage.optical_retention import _current_side_rows

    db = Database(tmp_path / "optical-index-experiment.sqlite")
    db.initialize()
    sql = (
        "SELECT * FROM optical_current WHERE site_id=? AND (ap_identity=? OR ap_uuid=?) "
        "ORDER BY updated_at ASC, id ASC"
    )
    indexed_sql = (
        "SELECT * FROM optical_current WHERE site_id=? AND ap_identity=? "
        "UNION ALL SELECT * FROM optical_current WHERE site_id=? AND ap_uuid=? AND ap_identity IS NOT ? "
        "ORDER BY updated_at ASC, id ASC"
    )
    insert = (
        "INSERT INTO optical_current (site_id, ap_identity, ap_uuid, side, rx_dbm, updated_at) "
        "VALUES (?,?,?,?,?,?)"
    )
    with closing(db.connect()) as conn:
        test_rows = [
            (SITE, f"synthetic-{i}", f"synthetic-{i}", "AP", "-9", "2027-01-06T00:00:00+00:00")
            for i in range(5_000)
        ]
        conn.executemany(insert, test_rows)
        conn.executemany(insert, [
            (SITE, "target", "target", "AP", "0", "2027-01-06T00:00:00+00:00"),
            (SITE, "legacy-alias", "target", "AP", "-8", "2027-01-06T00:00:00+00:00"),
            (SITE, "switch:sample:port-1", "target", "SWITCH", "-16", "2027-01-06T00:10:00+00:00"),
            (SITE, "switch:sample:port-2", "target", "SWITCH", "-17", "2027-01-06T00:10:00+00:00"),
            ("other", "target", "target", "AP", "-99", "2027-01-07T00:00:00+00:00"),
        ])
        conn.commit()

        def measure(query=sql, params=(SITE, "target", "target")):
            plan = [tuple(r) for r in conn.execute("EXPLAIN QUERY PLAN " + query, params)]
            samples = 0

            def count_sample():
                nonlocal samples
                samples += 1
                return 0

            read_start = perf_counter()
            conn.set_progress_handler(count_sample, 100)
            try:
                for _ in range(100):
                    raw = [dict(row) for row in conn.execute(query, params).fetchall()]
            finally:
                conn.set_progress_handler(None, 0)
            read_ms = (perf_counter() - read_start) * 1000
            write_start = perf_counter()
            conn.executemany(
                "UPDATE optical_current SET ap_uuid=?, updated_at=? WHERE site_id=? AND ap_identity=? AND side='AP'",
                [(f"synthetic-{i}", "2027-01-06T00:01:00+00:00", SITE, f"synthetic-{i}") for i in range(5000)],
            )
            conn.rollback()
            write_ms = (perf_counter() - write_start) * 1000
            return raw, _current_side_rows(conn, SITE, "target", ap_uuid="target"), {
                "plan": plan, "sampled_read_vm_100_calls": samples * 100,
                "read_ms_100_calls": round(read_ms, 3), "write_rollback_ms_5000_updates": round(write_ms, 3),
            }

        before_pages = conn.execute("PRAGMA page_count").fetchone()[0]
        page_size = conn.execute("PRAGMA page_size").fetchone()[0]
        before = measure()
        file_before = conn.execute("PRAGMA freelist_count").fetchone()[0]
        started = perf_counter()
        conn.execute("CREATE INDEX e16_experimental_optical_ap_uuid ON optical_current(site_id, ap_uuid)")
        elapsed = (perf_counter() - started) * 1000
        index_only = measure()
        after = measure(indexed_sql, (SITE, "target", SITE, "target", "target"))
        after_pages = conn.execute("PRAGMA page_count").fetchone()[0]
        assert index_only[:2] == after[:2] == before[:2] and len(after[0]) == 4
        assert after[1]["SWITCH"]["rx_dbm"] == "-17" and after[1]["AP"]["rx_dbm"] == "-8"
        assert after[2]["sampled_read_vm_100_calls"] < before[2]["sampled_read_vm_100_calls"] // 20
        conn.execute("DROP INDEX e16_experimental_optical_ap_uuid")
        assert conn.execute("PRAGMA freelist_count").fetchone()[0] > file_before
        assert measure()[:2] == before[:2]
    print("index-experiment", before[2], index_only[2], after[2], "create_ms", round(elapsed, 3),
          "allocated_growth_bytes", (after_pages - before_pages) * page_size)


def test_registered_h3c_optical_failure_retry_preserves_raw_and_sample_time(tmp_path, monkeypatch):
    import os
    from pathlib import Path
    from tempfile import TemporaryDirectory

    from netconsole.services.h3c_command_journal import IsolatedH3CJournal

    if os.name != "posix":
        pytest.skip("isolated H3C journal requires POSIX directory fsync")
    paths, db, connections = _setup(tmp_path, monkeypatch, count=1)
    original_send = _SimulatedCli.send_command
    fail_switch_lldp = True
    write_time = "2026-12-19T18:00:00+00:00"

    def send_with_fault(self, command, **kwargs):
        if fail_switch_lldp and self.host == SWITCH_HOST and command == "display lldp neighbor-information list":
            raise ConnectionError("synthetic LLDP failure after confirmed DOM")
        return original_send(self, command, **kwargs)

    monkeypatch.setattr(_SimulatedCli, "send_command", send_with_fault)
    monkeypatch.setattr(collector, "_now", lambda: write_time)

    with TemporaryDirectory(prefix="nc-g05b-h3c-", dir="/tmp") as root, _client(paths, tmp_path) as client:
        journal = IsolatedH3CJournal(Path(root))
        monkeypatch.setattr(collector, "isolated_factory_from_environment", lambda *_: journal.bind)

        failed = _run(paths, db, "failed-after-dom")
        assert (failed["switch_success_count"], failed["switch_failed_count"]) == (0, 1)
        first_session = failed["session_id"]
        first_dom = journal.read(SITE, first_session, SWITCH_ID, 3)
        first_lldp = journal.read(SITE, first_session, SWITCH_ID, 4)
        assert first_dom.selector == "optical"
        assert first_dom.text and "-6.10" in first_dom.text
        assert first_lldp.failure_type == "ConnectionError" and first_lldp.text is None
        first_row, = _readback(client)["items"]
        assert not first_row["switch_optical"]["rx_power"]
        assert not first_row["switch_optical"]["collected_at"]
        assert not first_row["switch_optical_updated_at"]

        fail_switch_lldp = False
        retried = _run(paths, db, "retried")
        assert (retried["switch_success_count"], retried["switch_failed_count"]) == (1, 0)
        second_session = retried["session_id"]
        assert second_session != first_session
        second_dom = journal.read(SITE, second_session, SWITCH_ID, 3)
        assert second_dom.text == first_dom.text
        assert journal.read(SITE, first_session, SWITCH_ID, 3) == first_dom
        assert journal.read(SITE, first_session, SWITCH_ID, 4) == first_lldp

        row, = _readback(client)["items"]
        assert row["switch_optical"]["rx_power"] == "-6.10"
        assert row["switch_optical_updated_at"] == write_time
        assert row["switch_optical"]["collected_at"] == second_dom.observed_at_utc
        assert row["local_sample_time"] == second_dom.observed_at_utc
        assert row["switch_optical_updated_at"] != row["switch_optical"]["collected_at"]
    assert all(connection.disconnected for connection in connections)
