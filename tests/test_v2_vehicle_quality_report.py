from contextlib import closing, contextmanager, nullcontext
from hashlib import sha256
from io import BytesIO
import json
import os
from sqlite3 import connect
from subprocess import run
import sys
from threading import Event, RLock
from time import monotonic, sleep
from types import SimpleNamespace

from fastapi.testclient import TestClient
from openpyxl import load_workbook
import pytest

from netconsole.application.rail_transit import v2_persistent_heartbeat_desktop as heartbeat
from netconsole.backend import v2_persistent_catalog as catalog, v2_vehicle_quality_report as report
from netconsole.backend import v2_vehicle_quality_workbook as workbook_renderer
from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission
from netconsole.core.v2_integer_identity import encode_id
from netconsole.repositories.v2_integer_foundation import _build_integer_site, _create_vehicle_assignment_schema
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.services.export.common_exporters import ExportCancelled
from netconsole.services.export.export_job import ExportJob
from netconsole.storage.v2_catalog_operator_receipt import ApprovedCatalogSelection
from test_v2_persistent_collector_lease import enrolled  # noqa: F401
from test_v2_persistent_heartbeat import _STAMP
from test_v2_product_collector_source_prepare import native_first_source_site  # noqa: F401
from test_v2_product_heartbeat_approval import _Child
from test_v2_product_quick_ping_native_control import _acl, control_temp  # noqa: F401
from test_v2_product_runtime_heartbeat import runtime_site_fixture


SITE_ID = 41
LAUNCH_ID = "b" * 32
START = "2026-12-01T00:00:00.000Z"
BEFORE = "2026-12-02T00:00:00.000Z"
EFFECTIVE_FROM = "2026-12-01T00:01:00.000Z"
EFFECTIVE_UNTIL = "2026-12-01T00:33:00.000Z"


def _seed_assignments(directory, *, device_id, address_id, role, start=EFFECTIVE_FROM, before=EFFECTIVE_UNTIL):
    with closing(connect(directory / "static.sqlite3")) as db, db:
        _create_vehicle_assignment_schema(db)
        db.execute("INSERT INTO vehicles(vehicle_id,fleet_code) VALUES (11,'=2+2'),(12,'other')")
        db.execute("INSERT INTO vehicle_device_address_assignments VALUES (17,11,?,?,?,?,?)",
                   (device_id, address_id, role, start, before))


class _Runtime:
    launch_id = LAUNCH_ID
    enrollment = SimpleNamespace(site_id=SITE_ID)

    def __init__(self, site):
        self.site = site

    @contextmanager
    def hold_site(self):
        yield self.site, None, None


@pytest.fixture
def runtime(tmp_path):
    leaf = tmp_path / str(SITE_ID)
    leaf.mkdir()
    _build_integer_site(leaf, SITE_ID, include_formal_quick_ping=True)
    with closing(connect(leaf / "static.sqlite3")) as db, db:
        db.execute("INSERT INTO devices(device_id,name,kind) VALUES(21,'probe','mr')")
        db.execute("INSERT INTO management_addresses VALUES(23,21,'PRIMARY','192.0.2.9')")
    _seed_assignments(leaf, device_id=21, address_id=23, role="PRIMARY")
    return _Runtime(_ReadOnlySite(leaf, SITE_ID, Event(), _transaction_gate=RLock()))


def _item(index, stamp, *, device_id=21, address_id=23):
    return ((1 << 53) + index, index % 3, SITE_ID, 101 + index, 31 + index % 2,
            41 + index % 2, device_id, address_id, "PRIMARY", stamp, "NO_REPLY" if index % 2 else "REPLY",
            None if index % 2 else float(index), f"{index:064x}", "d" * 64, "c" * 32)


def _seed_probe_rows(runtime, rows):
    with closing(connect(runtime.site.directory / "history.sqlite3")) as db, db:
        db.executemany("INSERT INTO quick_ping_facts VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)


def _read_mock(site, _root, _held, item, *, kind, quick_ping_cache=None):
    # Reading Raw may involve slow I/O. The whole-workbook reader must not
    # own the Catalog gate when entering the evidence reader.
    assert not site._transaction_gate._is_owned()
    index = item.collection_id - (1 << 53)
    origin = "NATIVE_CAPTURE" if index % 2 == 0 else "MACHINE_RETURN"
    return {"kind": kind, "outcome": "NO_REPLY" if index % 2 else "REPLY",
            "rtt_ms": None if index % 2 else float(index), "origin": origin, "receipt_sha256": f"{index:064x}",
            "task_id": encode_id(item.task_id), "session_id": encode_id(item.collection_id), "sequence": item.sequence}


def _build(staging, runtime, **changes):
    selection = {"vehicle_id": 11, "assignment_id": 17, "kind": "QUICK_PING",
                 "received_from": START, "received_before": BEFORE} | changes
    source = staging.with_suffix(".json")
    digest = report.prepare_vehicle_quality_snapshot(runtime, source, **selection)
    try:
        return workbook_renderer.render_vehicle_quality_report(source, digest, staging,
                                                                should_cancel=selection.get("should_cancel"))
    finally:
        source.unlink()


@pytest.mark.parametrize("changed", ["device_id", "address_id", "role", "effective_from", "effective_until"])
def test_cross_source_snapshot_rejects_changed_admitted_assignment(monkeypatch, tmp_path, runtime, changed):
    from netconsole.backend import v2_cross_source_vehicle_quality as composite

    expected = dict(device_id=21, address_id=23, role="PRIMARY",
                    effective_from=EFFECTIVE_FROM, effective_until=EFFECTIVE_UNTIL)
    expected[changed] = {"device_id": 99, "address_id": 99, "role": "BACKUP",
                         "effective_from": START, "effective_until": BEFORE}[changed]
    reads = []
    monkeypatch.setattr(runtime, "hold_local_source", lambda site: nullcontext(
        reads.append(site) or SimpleNamespace(source_id=1, generation_id=2)), raising=False)
    for reader in ("_mr_events", "_probe_events", "_online_events"):
        monkeypatch.setattr(composite, reader, lambda *args, **kwargs: [])
    monkeypatch.setattr(composite, "_syslog_events", lambda *args, **kwargs: ([], []))
    output = tmp_path / "cross-source.json"
    with pytest.raises(ValueError, match="车辆地址分配已变化"):
        report.prepare_vehicle_quality_snapshot(
            runtime, output, vehicle_id=11, assignment_id=17, kind="CROSS_SOURCE",
            received_from=START, received_before=BEFORE, expected_assignment=expected,
        )
    assert not output.exists() and not reads


@pytest.mark.parametrize("source", ["MR", "QUICK_PING", "ONLINE_MR", "SYSLOG"])
@pytest.mark.parametrize("reader_fails", [False, True])
def test_cross_source_snapshot_aborts_assignment_drift_during_source_read(
    monkeypatch, tmp_path, runtime, source, reader_fails,
):
    from netconsole.backend import v2_cross_source_vehicle_quality as composite

    expected = dict(device_id=21, address_id=23, role="PRIMARY",
                    effective_from=EFFECTIVE_FROM, effective_until=EFFECTIVE_UNTIL)
    monkeypatch.setattr(runtime, "hold_local_source", lambda site: nullcontext(
        SimpleNamespace(source_id=1, generation_id=2)), raising=False)
    for reader in ("_mr_events", "_probe_events", "_online_events"):
        monkeypatch.setattr(composite, reader, lambda *args, **kwargs: [])
    monkeypatch.setattr(composite, "_syslog_events", lambda *args, **kwargs: ([], []))

    def drift(*args, **kwargs):
        assert not runtime.site._transaction_gate._is_owned()
        with closing(connect(runtime.site.directory / "static.sqlite3")) as db, db:
            db.execute("UPDATE vehicle_device_address_assignments SET effective_until=? WHERE assignment_id=17", (BEFORE,))
        if reader_fails:
            raise ValueError("source failed after assignment changed")
        return ([], []) if source == "SYSLOG" else []

    reader = {"MR": "_mr_events", "QUICK_PING": "_probe_events",
              "ONLINE_MR": "_online_events", "SYSLOG": "_syslog_events"}[source]
    monkeypatch.setattr(composite, reader, drift)
    output = tmp_path / "cross-source.json"
    with pytest.raises(ValueError, match="车辆地址分配已变化"):
        report.prepare_vehicle_quality_snapshot(
            runtime, output, vehicle_id=11, assignment_id=17, kind="CROSS_SOURCE",
            received_from=START, received_before=BEFORE, expected_assignment=expected,
        )
    assert not output.exists()


@pytest.mark.parametrize("with_expected", [False, True])
def test_cross_source_snapshot_preserves_matching_and_internal_calls(monkeypatch, tmp_path, runtime, with_expected):
    from netconsole.backend import v2_cross_source_vehicle_quality as composite

    expected = dict(device_id=21, address_id=23, role="PRIMARY",
                    effective_from=EFFECTIVE_FROM, effective_until=EFFECTIVE_UNTIL)
    monkeypatch.setattr(runtime, "hold_local_source", lambda site: nullcontext(
        SimpleNamespace(source_id=1, generation_id=2)), raising=False)
    for reader in ("_mr_events", "_probe_events", "_online_events"):
        monkeypatch.setattr(composite, reader, lambda *args, **kwargs: [])
    monkeypatch.setattr(composite, "_syslog_events", lambda *args, **kwargs: ([], []))
    output = tmp_path / "cross-source.json"
    digest = report.prepare_vehicle_quality_snapshot(
        runtime, output, vehicle_id=11, assignment_id=17, kind="CROSS_SOURCE",
        received_from=START, received_before=BEFORE, expected_assignment=expected if with_expected else None,
    )
    assert sha256(output.read_bytes()).hexdigest() == digest
    assert json.loads(output.read_bytes())["selection"]["assignment_id"] == 17


def test_report_freezes_scope_before_raw_reads_and_covers_more_than_one_history_page(monkeypatch, tmp_path, runtime):
    at_overlap = "2026-12-01T00:32:00.000Z"
    with closing(connect(runtime.site.directory / "static.sqlite3")) as db, db:
        db.execute("INSERT INTO vehicle_device_address_assignments VALUES (18,12,21,23,'PRIMARY',?,NULL)", (at_overlap,))
    _seed_probe_rows(runtime, [*(_item(index, EFFECTIVE_FROM) for index in range(32)),
                               _item(32, at_overlap), _item(33, EFFECTIVE_UNTIL), _item(34, START)])
    pins_closed = []
    calls = []
    caches = []

    def verify(site, root, held, item, *, kind, quick_ping_cache=None):
        assert len(pins_closed) == len(calls)
        assert quick_ping_cache is not None
        calls.append(item)
        caches.append(quick_ping_cache)
        held.callback(pins_closed.append, item.collection_id)
        if len(calls) == 1:
            _seed_probe_rows(runtime, [_item(35, EFFECTIVE_FROM)])
        return _read_mock(site, root, held, item, kind=kind)

    monkeypatch.setattr(report, "_read_fact", verify)
    staging = tmp_path / "report.xlsx"
    receipt = _build(staging, runtime)

    assert pins_closed == [(1 << 53) + index for index in range(33)]
    assert caches and all(cache is caches[0] for cache in caches)
    assert receipt.row_count == 33
    assert receipt.size_bytes == staging.stat().st_size
    assert receipt.sha256 == sha256(staging.read_bytes()).hexdigest()
    with closing(load_workbook(staging, data_only=False)) as workbook:
        assert workbook.sheetnames == ["报告范围", "质量汇总", "观测明细"]
        scope = dict(workbook["报告范围"].values)
        assert scope["请求接收时间起点（含，UTC）"] == START
        assert scope["请求接收时间终点（不含，UTC）"] == BEFORE
        assert scope["实际接收时间起点（含，UTC）"] == EFFECTIVE_FROM
        assert scope["实际接收时间终点（不含，UTC）"] == EFFECTIVE_UNTIL
        assert scope["已核验观测数"] == 33
        assert scope["归属不明确"] == 1
        assert scope["实际窗口相交的 UTC 分钟"] == 32
        assert scope["有明确归属探测的 UTC 分钟"] == 1
        assert list(workbook["质量汇总"].values)[1:] == [
            ("MACHINE_RETURN", "32", "42", 16, 16, 1, 0, None, None, 1, EFFECTIVE_FROM, EFFECTIVE_FROM),
            ("NATIVE_CAPTURE", "31", "41", 16, 0, 0, 16, 15, 30, 1, EFFECTIVE_FROM, EFFECTIVE_FROM),
        ]
        detail = workbook["观测明细"]
        assert detail["D2"].value == "=2+2"
        assert detail["D2"].data_type == "s"
        assert detail["P2"].value == str(1 << 53)
        assert detail["R2"].value == "c" * 32
        assert detail["E34"].value == "17, 18"
        assert detail["S34"].value == f"{32:064x}"
        assert detail.freeze_panes == "A2"
        assert detail.auto_filter.ref == "A1:S34"


def test_report_counts_distinct_utc_minutes_inside_the_clipped_window(monkeypatch, tmp_path, runtime):
    first = "2026-12-01T00:30:59.999Z"
    next_minute = "2026-12-01T00:31:00.000Z"
    uncertain = "2026-12-01T00:32:59.999Z"
    with closing(connect(runtime.site.directory / "static.sqlite3")) as db, db:
        db.execute("INSERT INTO vehicle_device_address_assignments VALUES (18,12,21,23,'PRIMARY',?,NULL)", (uncertain,))
    _seed_probe_rows(runtime, [_item(0, first), _item(1, first), _item(2, next_minute), _item(3, uncertain),
                               _item(4, EFFECTIVE_UNTIL)])
    monkeypatch.setattr(report, "_read_fact", _read_mock)
    staging = tmp_path / "report.xlsx"
    assert _build(staging, runtime, received_from=first).row_count == 4
    with closing(load_workbook(staging)) as workbook:
        scope = dict(workbook["报告范围"].values)
        assert scope["实际窗口相交的 UTC 分钟"] == 3
        assert scope["有明确归属探测的 UTC 分钟"] == 2
        machine, native = list(workbook["质量汇总"].values)[1:]
        assert machine[-3:] == (1, first, first)
        assert native[-3:] == (2, first, next_minute)


@pytest.mark.parametrize("changes", [
    {"vehicle_id": 0}, {"assignment_id": -1}, {"kind": "MR_MESH_LINK"},
    {"received_from": "2026-12-01T00:00:00Z"}, {"received_before": "2027-01-05T00:00:00.000Z"},
])
def test_invalid_request_never_opens_runtime(changes, tmp_path):
    class _ClosedRuntime:
        def hold_site(self):
            pytest.fail("invalid report scope reached Product runtime")

    with pytest.raises(ValueError):
        _build(tmp_path / "report.xlsx", _ClosedRuntime(), **changes)
    assert not list(tmp_path.iterdir())


def test_over_quota_never_reads_raw_or_leaves_output(monkeypatch, tmp_path, runtime):
    _seed_probe_rows(runtime, [_item(0, EFFECTIVE_FROM), _item(1, EFFECTIVE_FROM)])
    monkeypatch.setattr(report, "_REPORT_MAX_ROWS", 1)
    monkeypatch.setattr(report, "_read_fact", lambda *_args, **_kw: pytest.fail("quota checked after Raw read"))
    staging = tmp_path / "report.xlsx"
    with pytest.raises(ValueError, match="超过 1 条观测"):
        _build(staging, runtime)
    assert not staging.exists()
    assert not staging.with_suffix(".xlsx.tmp").exists()


def test_empty_report_records_zero_verified_observations(tmp_path, runtime):
    staging = tmp_path / "report.xlsx"
    assert _build(staging, runtime).row_count == 0
    with closing(load_workbook(staging)) as workbook:
        scope = dict(workbook["报告范围"].values)
        assert scope["已核验观测数"] == 0
        assert scope["有明确归属探测的 UTC 分钟"] == 0
        assert workbook["观测明细"].max_row == 1


@pytest.fixture
def one_probe(monkeypatch, runtime):
    _seed_probe_rows(runtime, [_item(0, EFFECTIVE_FROM)])
    monkeypatch.setattr(report, "_read_fact", _read_mock)
    return runtime


def test_history_revocation_never_leaves_completed_staging_file(monkeypatch, tmp_path, one_probe):
    def fail_read(*_args, **_kwargs):
        raise PermissionError("history authority was revoked")

    monkeypatch.setattr(report, "_read_fact", fail_read)
    staging = tmp_path / "report.xlsx"
    with pytest.raises(PermissionError, match="revoked"):
        _build(staging, one_probe)
    assert not staging.exists()


def test_removes_partial_output_when_workbook_save_fails(monkeypatch, tmp_path, one_probe):
    def fail_after_create(book, handle):
        handle.write(b"partial")
        raise OSError("staging volume stopped accepting writes")

    monkeypatch.setattr(workbook_renderer.Workbook, "save", fail_after_create)
    staging = tmp_path / "report.xlsx"
    with pytest.raises(OSError, match="stopped accepting"):
        _build(staging, one_probe)
    assert not list(tmp_path.glob("report.xlsx*"))


def test_concurrent_staging_collision_preserves_other_file(monkeypatch, tmp_path, one_probe):
    staging = tmp_path / "report.xlsx"
    save = workbook_renderer.Workbook.save

    def create_collision(book, handle):
        save(book, handle)
        staging.write_bytes(b"other attempt")

    monkeypatch.setattr(workbook_renderer.Workbook, "save", create_collision)
    with pytest.raises(FileExistsError):
        _build(staging, one_probe)
    assert staging.read_bytes() == b"other attempt"
    assert list(tmp_path.glob("report.xlsx*")) == [staging]


def test_cancellation_after_private_staging_discards_report(tmp_path, one_probe):
    staging = tmp_path / "report.xlsx"
    with pytest.raises(ExportCancelled):
        _build(staging, one_probe, should_cancel=staging.exists)
    assert not list(tmp_path.glob("report.xlsx*"))


def test_export_worker_uses_only_the_verified_snapshot(tmp_path, one_probe):
    source = tmp_path / "source.json"
    output = tmp_path / "report.xlsx"
    temporary_output = tmp_path / "pending.xlsx"
    digest = report.prepare_vehicle_quality_snapshot(one_probe, source, vehicle_id=11, assignment_id=17,
                                                     kind="QUICK_PING", received_from=START, received_before=BEFORE)
    one_probe.site.closed.set()
    job = ExportJob("vehicle-report", "v2_vehicle_quality_xlsx", output_path=str(output), tmp_path=str(temporary_output),
                    params={"snapshot_path": str(source), "snapshot_sha256": digest})
    job_path = tmp_path / "job.json"
    job_path.write_text(json.dumps(job.to_dict()), encoding="utf-8")
    command = [sys.executable, "-m", "netconsole.export_worker", "--job", str(job_path)]

    source_bytes = source.read_bytes()
    source.write_bytes(source_bytes + b" ")
    assert run(command, capture_output=True, timeout=30, check=False).returncode == 1
    assert not output.exists()
    assert not temporary_output.exists()

    source.write_bytes(source_bytes)
    completed = run(command, capture_output=True, timeout=30, check=False)
    assert completed.returncode == 0, completed.stderr.decode("utf-8", errors="replace")
    terminal = json.loads(completed.stdout.splitlines()[-1])
    assert (terminal["type"], terminal["job_id"]) == ("finished", job.job_id)
    assert terminal["result"] == {"row_count": 1, "size_bytes": output.stat().st_size,
                                  "sha256": sha256(output.read_bytes()).hexdigest()}
    assert not temporary_output.exists()
    with closing(load_workbook(output)) as workbook:
        assert dict(workbook["报告范围"].values)["已核验观测数"] == 1


def test_native_heartbeat_report_reads_original_committed_task_and_raw(monkeypatch, tmp_path, enrolled):  # noqa: F811
    runtime, leaf, *_ = runtime_site_fixture(monkeypatch, tmp_path, enrolled)
    start, before = "2026-01-01T00:00:00.000Z", "2026-01-02T00:00:00.000Z"
    _seed_assignments(leaf, device_id=11, address_id=22, role="BACKUP", start=start, before=before)
    enrollment, launch = runtime.enrollment, runtime.launch_id
    token = "a" * 32
    params = {"site_id": str(enrollment.site_id), "launch_id": launch}
    headers = {"x-netconsole-session": token}
    chosen = {"device_id": "11", "address_id": "22"}
    captured = Event()

    def fping(**kwargs):
        kwargs["process_observer"](_Child())
        kwargs["persist_timed_output"](b'{"timeout":{"host":"127.0.0.1","seq":1}}', _STAMP, kwargs["timeout_ms"])
        captured.set()
        assert kwargs["stop_event"].wait(4)
        return iter(())

    monkeypatch.setattr(heartbeat, "run_fping_v5_json", fping)
    with catalog.open_v2_persistent_catalog(enrollment, session_token=token, launch_id=launch,
            runtime_admission=runtime, live_static_enrollment=runtime.live_static_enrollment) as app, TestClient(app) as client:
        assert client.post("/api/v2/integer/runtime/local-source", params=params, headers=headers, json=chosen).status_code == 200
        assert client.post("/api/v2/integer/heartbeat/start", params=params, headers=headers, json=chosen).status_code == 202
        assert captured.wait(4)
        assert client.post("/api/v2/integer/heartbeat/stop", params=params, headers=headers).status_code == 200
    with closing(connect(leaf / "history.sqlite3")) as db:
        task, run, digest = db.execute(
            "SELECT task_id, session_id, raw_receipt_sha256 FROM collection_history_index WHERE operation='HEARTBEAT'",
        ).fetchone()

    staging = tmp_path / "report.xlsx"
    assert _build(staging, runtime, kind="HEARTBEAT", received_from=start, received_before=before).row_count == 1
    with closing(load_workbook(staging)) as workbook:
        detail = workbook["观测明细"]
        assert (detail["I2"].value, detail["J2"].value, detail["L2"].value) == ("HEARTBEAT", "NO_REPLY", "NATIVE_CAPTURE")
        assert (detail["O2"].value, detail["P2"].value, detail["Q2"].value, detail["R2"].value, detail["S2"].value) == (
            str(task), str(run), "1", None, digest,
        )


def test_cross_source_export_assignment_drift_fails_before_worker_publication(monkeypatch, tmp_path, enrolled):  # noqa: F811
    from netconsole.backend import v2_cross_source_vehicle_quality as composite
    from netconsole.backend import v2_vehicle_quality_exports as exports

    runtime, leaf, *_ = runtime_site_fixture(monkeypatch, tmp_path, enrolled)
    _seed_assignments(leaf, device_id=11, address_id=22, role="BACKUP")
    token = "a" * 32
    scope = {"site_id": str(runtime.enrollment.site_id), "requested_launch_id": runtime.launch_id}
    headers = {"x-netconsole-session": token}
    payload = dict(vehicle_id="11", assignment_id="17", device_id="11", address_id="22", role="BACKUP",
                   effective_from=EFFECTIVE_FROM, effective_until=EFFECTIVE_UNTIL, kind="CROSS_SOURCE",
                   received_from=START, received_before=BEFORE, request_key="6" * 32)
    workers = []
    monkeypatch.setattr(exports, "_run_worker", lambda *args: workers.append(args))
    monkeypatch.setattr(composite, "_mr_events", lambda *args, **kwargs: [])

    def changed_source(*args, **kwargs):
        with closing(connect(leaf / "static.sqlite3")) as db, db:
            db.execute("UPDATE vehicle_device_address_assignments SET effective_until=? WHERE assignment_id=17", (BEFORE,))
        return []

    monkeypatch.setattr(composite, "_probe_events", changed_source)
    route = "/api/v2/integer/vehicle-quality/exports"
    with catalog.open_v2_persistent_catalog(runtime.enrollment, session_token=token, launch_id=runtime.launch_id,
            runtime_admission=runtime, live_static_enrollment=runtime.live_static_enrollment) as app, TestClient(app) as client:
        assert client.post("/api/v2/integer/runtime/local-source",
                          params={"site_id": scope["site_id"], "launch_id": runtime.launch_id}, headers=headers,
                          json={"device_id": "11", "address_id": "22"}).status_code == 200
        admitted = client.post(route, params=scope, headers=headers, json=payload)
        assert admitted.status_code == 202, admitted.text
        task_id = admitted.json()["task_id"]
        deadline = monotonic() + 10
        while monotonic() < deadline:
            observed = client.get(f"{route}/{task_id}", params=scope, headers=headers)
            assert observed.status_code == 200, observed.text
            task = observed.json()
            if task["status"] not in {"ADMITTED", "RUNNING"}:
                break
            sleep(0.01)
        assert task["status"] == "FAILED" and task["artifact_download"] is None
    assert workers == []
    assert not list((leaf / "artifacts" / "vehicle-quality").iterdir())


def test_native_vehicle_export_publishes_exact_artifact_and_resolves_it_after_restart(monkeypatch, tmp_path, enrolled):  # noqa: F811
    runtime, leaf, *_ = runtime_site_fixture(monkeypatch, tmp_path, enrolled)
    _seed_assignments(leaf, device_id=11, address_id=22, role="BACKUP")
    enrollment, launch = runtime.enrollment, runtime.launch_id
    token = "a" * 32
    scope = {"site_id": str(enrollment.site_id), "requested_launch_id": launch}
    headers = {"x-netconsole-session": token}
    request = {
        "vehicle_id": "11", "assignment_id": "17", "device_id": "11", "address_id": "22", "role": "BACKUP",
        "effective_from": EFFECTIVE_FROM, "effective_until": EFFECTIVE_UNTIL,
        "kind": "HEARTBEAT", "received_from": START, "received_before": BEFORE, "request_key": "7" * 32,
    }
    second_request = request | {
        "kind": "QUICK_PING", "received_from": EFFECTIVE_FROM, "received_before": EFFECTIVE_UNTIL, "request_key": "8" * 32,
    }
    route = "/api/v2/integer/vehicle-quality/exports"

    def complete_export(client, payload):
        admitted = client.post(route, params=scope, headers=headers, json=payload)
        assert admitted.status_code == 202, admitted.text
        task_id = admitted.json()["task_id"]
        deadline = monotonic() + 25
        while monotonic() < deadline:
            result = client.get(f"{route}/{task_id}", params=scope, headers=headers)
            assert result.status_code == 200, result.text
            task = result.json()
            if task["status"] not in {"ADMITTED", "RUNNING"}:
                break
            sleep(0.1)
        assert task["status"] == "COMPLETED", task
        return task_id, task["artifact_download"]

    with catalog.open_v2_persistent_catalog(enrollment, session_token=token, launch_id=launch,
            runtime_admission=runtime, live_static_enrollment=runtime.live_static_enrollment) as app, TestClient(app) as client:
        local_scope = {"site_id": scope["site_id"], "launch_id": launch}
        tasks_path = leaf / "tasks.sqlite3"
        before = tasks_path.read_bytes()
        premature = client.post(route, params=scope, headers=headers, json=request)
        assert premature.status_code == 409 and "登记本机采集来源" in premature.json()["detail"]
        assert tasks_path.read_bytes() == before
        assert client.get(route, params=scope, headers=headers).json()["items"] == []
        assert client.post("/api/v2/integer/runtime/local-source", params=local_scope, headers=headers,
                           json={"device_id": "11", "address_id": "22"}).status_code == 200
        assert client.post(route, params=scope, json=request).status_code == 401
        assert client.post(route, params=scope | {"requested_launch_id": "9" * 32}, headers=headers,
                           json=request).status_code == 409
        assert client.post(route, params=scope, headers=headers, json=request | {"output_path": "escape.xlsx"}).status_code == 422
        assert client.get(route, params=scope, headers=headers).json()["items"] == []
        task_id, artifact = complete_export(client, request)
        output = client.get(artifact["api_path"], params=artifact["query"], headers=headers)
        assert output.status_code == 200, output.text
        assert output.headers["X-Content-Sha256"] == artifact["sha256"] == sha256(output.content).hexdigest()
        assert len(output.content) == artifact["size_bytes"]
        assert client.get(f"{route}/{task_id}/artifacts/{int(task_id) + 1}", params=scope, headers=headers).status_code == 404
        with closing(load_workbook(BytesIO(output.content))) as workbook:
            report_scope = dict(workbook["报告范围"].values)
            assert report_scope["已核验观测数"] == 0
        second_id, second_artifact = complete_export(client, second_request)
        assert second_id != task_id and second_artifact["sha256"] != artifact["sha256"]
    assert {path.name for path in (leaf / "artifacts" / "vehicle-quality").iterdir()} == {
        f"{task_id}.xlsx", f"{second_id}.xlsx",
    }
    with closing(connect(leaf / "static.sqlite3")) as db, db:
        db.execute("UPDATE vehicle_device_address_assignments SET effective_until=? WHERE assignment_id=17",
                   ("2026-12-01T00:31:00.000Z",))

    next_launch = "9" * 32
    restarted = type(runtime)(runtime._selection, runtime._receipt, next_launch)
    with catalog.open_v2_persistent_catalog(enrollment, session_token=token, launch_id=next_launch,
            runtime_admission=restarted, live_static_enrollment=restarted.live_static_enrollment) as app, TestClient(app) as client:
        next_scope = scope | {"requested_launch_id": next_launch}
        assert client.get(route, params=next_scope).status_code == 401
        assert client.get(route, params=scope, headers=headers).status_code == 409
        records = client.get(route, params=next_scope, headers=headers).json()["items"]
        assert [record["task_id"] for record in records] == [second_id, task_id]
        for record, payload in zip(records, (second_request, request), strict=True):
            assert record["origin_launch_id"] == launch
            assert record["selection"] == {
                key: payload[key] for key in ("vehicle_id", "assignment_id", "kind", "received_from", "received_before")
            }
        assert records[1]["artifact_evidence"] == {
            "received_from": report_scope["实际接收时间起点（含，UTC）"],
            "received_before": report_scope["实际接收时间终点（不含，UTC）"],
            "observation_count": report_scope["已核验观测数"],
        }
        assert records[0]["artifact_evidence"] == records[1]["artifact_evidence"]
        recovered_second = records[0]["artifact_download"]
        assert recovered_second == second_artifact | {"query": next_scope}
        second_output = client.get(recovered_second["api_path"], params=next_scope, headers=headers)
        assert second_output.status_code == 200 and sha256(second_output.content).hexdigest() == second_artifact["sha256"]
        recovered = records[1]["artifact_download"]
        assert recovered == artifact | {"query": next_scope}
        assert client.get(recovered["api_path"], params=scope, headers=headers).status_code == 409
        assert client.get(recovered["api_path"], params=next_scope, headers=headers).content == output.content
        artifact_file = leaf / "artifacts" / "vehicle-quality" / f"{task_id}.xlsx"
        artifact_file.write_bytes(bytes([output.content[0] ^ 1]) + output.content[1:])
        assert client.get(recovered["api_path"], params=next_scope, headers=headers).status_code == 409


def test_native_vehicle_export_cancel_persists_before_worker_drains(monkeypatch, tmp_path, enrolled):  # noqa: F811
    runtime, leaf, *_ = runtime_site_fixture(monkeypatch, tmp_path, enrolled)
    _seed_assignments(leaf, device_id=11, address_id=22, role="BACKUP")
    claimed = Event()
    cancelled = Event()

    def prepare(*_args, should_cancel, **_kwargs):
        claimed.set()
        assert cancelled.wait(5)
        assert should_cancel()
        raise ExportCancelled("cancelled")

    monkeypatch.setattr(report, "prepare_vehicle_quality_snapshot", prepare)
    token = "a" * 32
    scope = {"site_id": str(runtime.enrollment.site_id), "requested_launch_id": runtime.launch_id}
    headers = {"x-netconsole-session": token}
    route = "/api/v2/integer/vehicle-quality/exports"
    request = {
        "vehicle_id": "11", "assignment_id": "17", "device_id": "11", "address_id": "22", "role": "BACKUP",
        "effective_from": EFFECTIVE_FROM, "effective_until": EFFECTIVE_UNTIL,
        "kind": "HEARTBEAT", "received_from": START, "received_before": BEFORE, "request_key": "8" * 32,
    }
    with catalog.open_v2_persistent_catalog(runtime.enrollment, session_token=token, launch_id=runtime.launch_id,
            runtime_admission=runtime, live_static_enrollment=runtime.live_static_enrollment) as app, TestClient(app) as client:
        local_scope = {"site_id": scope["site_id"], "launch_id": scope["requested_launch_id"]}
        assert client.post("/api/v2/integer/runtime/local-source", params=local_scope, headers=headers,
                           json={"device_id": "11", "address_id": "22"}).status_code == 200
        admitted = client.post(route, params=scope, headers=headers, json=request)
        assert admitted.status_code == 202, admitted.text
        task_id = admitted.json()["task_id"]
        task_route = f"{route}/{task_id}"
        try:
            assert claimed.wait(4)
            assert client.post(f"{task_route}/cancel", params=scope, headers=headers).status_code == 200
            assert client.get(task_route, params=scope, headers=headers).json()["status"] == "CANCEL_REQUESTED"
            assert client.get(f"{task_route}/artifacts/{task_id}", params=scope, headers=headers).status_code == 404
        finally:
            cancelled.set()
        deadline = monotonic() + 5
        while monotonic() < deadline:
            task = client.get(task_route, params=scope, headers=headers).json()
            if task["status"] == "CANCELLED":
                break
            sleep(0.05)
        assert task["status"] == "CANCELLED" and task["artifact_download"] is None
        records = client.get(route, params=scope, headers=headers).json()["items"]
        assert len(records) == 1 and records[0]["task_id"] == task_id
        assert "artifact_evidence" not in records[0]
    assert not list((leaf / "artifacts" / "vehicle-quality").iterdir())


@pytest.mark.skipif(os.name != "nt", reason="requires Windows native Product pins on isolated fixture")
def test_windows_product_export_inherits_private_acl_and_reopens_original_artifact(native_first_source_site, monkeypatch):  # noqa: F811
    _, location, receipt, leaf, _, _ = native_first_source_site
    _seed_assignments(leaf, device_id=11, address_id=13, role="PRIMARY")
    selection = ApprovedCatalogSelection(location, receipt.site_id)
    runtime = ProductRuntimeAdmission(selection, receipt, LAUNCH_ID)
    token = "a" * 32
    headers = {"x-netconsole-session": token}
    scope = {"site_id": str(receipt.site_id), "requested_launch_id": LAUNCH_ID}
    route = "/api/v2/integer/vehicle-quality/exports"
    request = {
        "vehicle_id": "11", "assignment_id": "17", "device_id": "11", "address_id": "13", "role": "PRIMARY",
        "effective_from": EFFECTIVE_FROM, "effective_until": EFFECTIVE_UNTIL,
        "kind": "HEARTBEAT", "received_from": START, "received_before": BEFORE, "request_key": "2" * 32,
    }
    enrollment = runtime.enrollment
    with catalog.open_v2_persistent_catalog(enrollment, session_token=token, launch_id=LAUNCH_ID,
            runtime_admission=runtime, live_static_enrollment=runtime.live_static_enrollment) as app, TestClient(app) as client:
        rejected = client.post(route, params=scope, headers=headers, json=request)
        assert rejected.status_code == 409 and "登记本机采集来源" in rejected.json()["detail"]
        assert client.post("/api/v2/integer/runtime/local-source",
                           params={"site_id": scope["site_id"], "launch_id": LAUNCH_ID}, headers=headers,
                           json={"device_id": "11", "address_id": "13"}).status_code == 200
        created = client.post(route, params=scope, headers=headers, json=request)
        assert created.status_code == 202, created.text
        task_id = created.json()["task_id"]
        task = created.json()
        deadline = monotonic() + 25
        while task["status"] in {"ADMITTED", "RUNNING"} and monotonic() < deadline:
            sleep(0.1)
            result = client.get(f"{route}/{task_id}", params=scope, headers=headers)
            assert result.status_code == 200, result.text
            task = result.json()
        assert task["status"] == "COMPLETED", task
        artifact = task["artifact_download"]
        download = client.get(artifact["api_path"], params=scope, headers=headers)
        assert download.status_code == 200
        payload = download.content
        directory = leaf / "artifacts" / "vehicle-quality"
        assert sorted(path.name for path in directory.iterdir()) == [f"{task_id}.xlsx"]
        _acl(directory, shared=True)
        try:
            assert client.get(artifact["api_path"], params=scope, headers=headers).status_code == 409
        finally:
            _acl(directory)
        prepared = Event()
        released = Event()
        prepare = report.prepare_vehicle_quality_snapshot

        def pause_after_snapshot(*args, should_cancel, **kwargs):
            prepare(*args, should_cancel=should_cancel, **kwargs)
            prepared.set()
            assert released.wait(10) and should_cancel()
            raise ExportCancelled("cancelled")

        monkeypatch.setattr(report, "prepare_vehicle_quality_snapshot", pause_after_snapshot)
        second = client.post(route, params=scope, headers=headers, json=request | {"request_key": "3" * 32})
        assert second.status_code == 202, second.text
        second_route = f"{route}/{second.json()['task_id']}"
        try:
            assert prepared.wait(10)
            assert client.post(f"{second_route}/cancel", params=scope, headers=headers).status_code == 200
        finally:
            released.set()
        deadline = monotonic() + 10
        cancelled = client.get(second_route, params=scope, headers=headers).json()
        while cancelled["status"] != "CANCELLED" and monotonic() < deadline:
            sleep(0.05)
            cancelled = client.get(second_route, params=scope, headers=headers).json()
        assert cancelled["status"] == "CANCELLED" and cancelled["artifact_download"] is None
        assert sorted(path.name for path in directory.iterdir()) == [f"{task_id}.xlsx"]

    next_launch = "c" * 32
    restarted = ProductRuntimeAdmission(selection, receipt, next_launch)
    next_scope = scope | {"requested_launch_id": next_launch}
    with catalog.open_v2_persistent_catalog(enrollment, session_token=token, launch_id=next_launch,
            runtime_admission=restarted, live_static_enrollment=restarted.live_static_enrollment) as app, TestClient(app) as client:
        response = client.get(artifact["api_path"], params=next_scope, headers=headers)
        assert response.status_code == 200 and response.content == payload
        assert response.headers["X-Content-Sha256"] == sha256(payload).hexdigest() == artifact["sha256"]
