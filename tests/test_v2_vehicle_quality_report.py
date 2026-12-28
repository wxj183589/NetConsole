from contextlib import contextmanager, nullcontext
from hashlib import sha256
from types import SimpleNamespace

from openpyxl import load_workbook
import pytest

from netconsole.backend.v2_vehicle_quality_report import build_vehicle_quality_report
from netconsole.services.export.common_exporters import ExportCancelled


SITE_ID = 41
LAUNCH_ID = "b" * 32
START = "2026-12-01T00:00:00.000Z"
BEFORE = "2026-12-02T00:00:00.000Z"


class FakeSite:
    site_id = SITE_ID

    def active(self):
        return True

    def transaction_guard(self):
        return nullcontext()


class FakeRuntime:
    enrollment = SimpleNamespace(site_id=SITE_ID)
    launch_id = LAUNCH_ID

    @contextmanager
    def hold_site(self):
        yield FakeSite(), object(), object()


def _item(index, *, status="MATCHED", kind="QUICK_PING"):
    origin = "NATIVE_CAPTURE" if index % 2 == 0 else "MACHINE_RETURN"
    receipt = f"{index:064x}"
    sequence = index % 3 if kind == "QUICK_PING" else index + 1
    collection_id = str((1 << 53) + index)
    location = {
        "status": status,
        "vehicle_id": 11 if status == "MATCHED" else None,
        "fleet_code": "=2+2" if status == "MATCHED" else None,
        "assignment_ids": [17] if status == "MATCHED" else [18, 19] if status == "AMBIGUOUS" else [],
    }
    fact = {
        "kind": kind, "outcome": "NO_REPLY" if index % 2 else "REPLY",
        "rtt_ms": None if index % 2 else float(index), "origin": origin, "receipt_sha256": receipt,
        "task_id": str((1 << 53) + 101 + index), "session_id" if kind == "QUICK_PING" else "run_id": collection_id,
        "sequence": sequence,
    }
    return {
        "received_utc": f"2026-12-01T00:{index // 60:02d}:{index % 60:02d}.000Z",
        "vehicle_location": location, "fact": fact,
        "source_id": str((1 << 53) + (31 if origin == "NATIVE_CAPTURE" else 32)),
        "generation_id": str((1 << 53) + (41 if origin == "NATIVE_CAPTURE" else 42)),
        "device_id": 21, "address_id": 23, "role": "PRIMARY",
        "raw_ref": {"kind": kind, "task_id": fact["task_id"], "collection_id": collection_id,
                    "sequence": sequence, "receipt_sha256": receipt,
                    **({"capture_launch_id": "c" * 32} if kind == "QUICK_PING" else {})},
    }


def _build(staging, runtime=None, **changes):
    selection = {
        "vehicle_id": 11, "assignment_id": 17, "kind": "QUICK_PING",
        "received_from": START, "received_before": BEFORE,
    } | changes
    return build_vehicle_quality_report(runtime or FakeRuntime(), staging, **selection)


def _empty_page(query):
    return {
        "site_id": SITE_ID, "launch_id": LAUNCH_ID, "vehicle_id": query["vehicle_id"],
        "assignment_id": query["assignment_id"], "kind": query["kind"],
        "received_from": query["received_from"], "received_before": query["received_before"],
        "items": [], "has_more": False, "next_cursor": None,
    }


def test_report_reads_multiple_pages_preserves_exact_evidence_and_excludes_unknown_aggregates(monkeypatch, tmp_path):
    import netconsole.backend.v2_vehicle_quality_report as report

    rows = [_item(index) for index in range(32)] + [_item(32, status="AMBIGUOUS"), _item(33, status="UNASSIGNED")]
    calls = []
    closed_raw_pins = []

    def read_page(_site, _root, held, **query):
        assert len(closed_raw_pins) == len(calls)
        calls.append(query)
        held.callback(closed_raw_pins.append, len(calls))
        offset = 0 if query["cursor"] is None else query["cursor"].collection_id - (1 << 53) + 1
        items = rows[offset:offset + query["limit"]]
        more = offset + len(items) < len(rows)
        last = items[-1] if items else None
        return {
            **_empty_page(query), "items": items, "has_more": more,
            "next_cursor": None if not more else {
                "received_utc": last["received_utc"], "collection_id": last["raw_ref"]["collection_id"],
                "sequence": last["raw_ref"]["sequence"],
            },
        }

    monkeypatch.setattr(report, "_read_vehicle_history_page", read_page)
    staging = tmp_path / "report.xlsx"
    result = _build(staging)

    assert len(calls) == 2
    assert calls[0]["cursor"] is None
    assert calls[1]["cursor"].collection_id == (1 << 53) + 31
    assert calls[1]["cursor"].sequence == 1
    assert closed_raw_pins == [1, 2]
    assert result.row_count == 34
    assert result.size_bytes == staging.stat().st_size
    assert result.sha256 == sha256(staging.read_bytes()).hexdigest()
    workbook = load_workbook(staging, read_only=False, data_only=False)
    try:
        assert workbook.sheetnames == ["报告范围", "质量汇总", "观测明细"]
        assert workbook["报告范围"]["B9"].value == 34
        summary = list(workbook["质量汇总"].iter_rows(values_only=True))
        assert len(summary) == 3
        assert sum(row[3] for row in summary[1:]) == 32
        assert sum(row[4] for row in summary[1:]) == 16
        assert summary[1] == ("MACHINE_RETURN", str((1 << 53) + 32), str((1 << 53) + 42), 16, 16, 1, 0, None, None)
        assert summary[2] == ("NATIVE_CAPTURE", str((1 << 53) + 31), str((1 << 53) + 41), 16, 0, 0, 16, 15, 30)
        assert workbook["观测明细"]["D2"].value == "=2+2"
        assert workbook["观测明细"]["D2"].data_type == "s"
        assert workbook["观测明细"]["P2"].value == str(1 << 53)
        assert workbook["观测明细"]["H2"].value == "PRIMARY"
        assert workbook["观测明细"]["H34"].value == "PRIMARY"
        assert workbook["观测明细"]["E34"].value == "18, 19"
        assert workbook["观测明细"]["R2"].value == "c" * 32
        assert workbook["观测明细"]["S34"].value == f"{32:064x}"
        assert workbook["观测明细"]["B35"].value == "UNASSIGNED"
        assert workbook["观测明细"].freeze_panes == "A2"
        assert workbook["观测明细"].auto_filter.ref == "A1:S35"
    finally:
        workbook.close()


@pytest.mark.parametrize("changes", [
    {"vehicle_id": 0},
    {"assignment_id": -1},
    {"kind": "MR_MESH_LINK"},
    {"received_from": "2026-12-01T00:00:00Z"},
    {"received_before": "2027-01-05T00:00:00.000Z"},
])
def test_report_rejects_invalid_scope_before_opening_runtime(changes, tmp_path):
    class RuntimeMustNotOpen:
        enrollment = SimpleNamespace(site_id=SITE_ID)
        launch_id = LAUNCH_ID

        def hold_site(self):
            raise AssertionError("invalid report scope reached Product runtime")

    staging = tmp_path / "report.xlsx"
    with pytest.raises(ValueError):
        _build(staging, RuntimeMustNotOpen(), **changes)
    assert not staging.exists()


def test_report_rejects_history_failure_without_leaving_a_completed_staging_file(monkeypatch, tmp_path):
    import netconsole.backend.v2_vehicle_quality_report as report

    def fail_read(*_args, **_kwargs):
        raise PermissionError("history authority was revoked")

    monkeypatch.setattr(report, "_read_vehicle_history_page", fail_read)
    staging = tmp_path / "report.xlsx"
    with pytest.raises(PermissionError, match="revoked"):
        _build(staging, kind="HEARTBEAT")
    assert not staging.exists()


def test_report_fails_if_a_page_crosses_the_exclusive_end(monkeypatch, tmp_path):
    import netconsole.backend.v2_vehicle_quality_report as report

    item = _item(0) | {"received_utc": BEFORE}
    monkeypatch.setattr(report, "_read_vehicle_history_page", lambda *_args, **query: {
        **_empty_page(query), "items": [item],
    })
    staging = tmp_path / "report.xlsx"
    with pytest.raises(ValueError, match="escaped the selected receive window"):
        _build(staging)
    assert not list(tmp_path.iterdir())


def test_empty_report_records_zero_verified_observations(monkeypatch, tmp_path):
    import netconsole.backend.v2_vehicle_quality_report as report

    monkeypatch.setattr(report, "_read_vehicle_history_page", lambda *_args, **query: _empty_page(query))
    staging = tmp_path / "report.xlsx"
    assert _build(staging).row_count == 0
    workbook = load_workbook(staging)
    try:
        assert workbook["报告范围"]["B9"].value == 0
        assert workbook["观测明细"].max_row == 1
    finally:
        workbook.close()


@pytest.fixture
def one_probe(monkeypatch):
    import netconsole.backend.v2_vehicle_quality_report as report

    monkeypatch.setattr(report, "_read_vehicle_history_page", lambda *_args, **query: {
        **_empty_page(query), "items": [_item(0, kind=query["kind"])],
    })
    return report


def test_report_removes_partial_staging_file_after_write_failure(monkeypatch, tmp_path, one_probe):

    def fail_after_create(book, handle):
        handle.write(b"partial")
        raise OSError("staging volume stopped accepting writes")

    monkeypatch.setattr(one_probe.Workbook, "save", fail_after_create)
    staging = tmp_path / "report.xlsx"
    with pytest.raises(OSError, match="stopped accepting"):
        _build(staging)
    assert not list(tmp_path.iterdir())


def test_report_does_not_overwrite_an_existing_staging_file(tmp_path, one_probe):
    staging = tmp_path / "report.xlsx"
    staging.write_bytes(b"existing file")
    with pytest.raises(FileExistsError):
        _build(staging)
    assert staging.read_bytes() == b"existing file"


def test_concurrent_staging_collision_preserves_existing_file(monkeypatch, tmp_path, one_probe):
    staging = tmp_path / "report.xlsx"
    save = one_probe.Workbook.save

    def create_collision(book, handle):
        save(book, handle)
        staging.write_bytes(b"other attempt")

    monkeypatch.setattr(one_probe.Workbook, "save", create_collision)
    with pytest.raises(FileExistsError):
        _build(staging)
    assert staging.read_bytes() == b"other attempt"
    assert list(tmp_path.iterdir()) == [staging]


def test_late_cancellation_discards_written_report(tmp_path, one_probe):
    staging = tmp_path / "report.xlsx"
    with pytest.raises(ExportCancelled):
        _build(staging, should_cancel=staging.exists)
    assert not list(tmp_path.iterdir())


def test_revocation_after_staging_discards_written_report(tmp_path, one_probe):
    class RevokedRuntime(FakeRuntime):
        @contextmanager
        def hold_site(self):
            yield FakeSite(), object(), object()
            raise PermissionError("report lease revoked")

    staging = tmp_path / "report.xlsx"
    with pytest.raises(PermissionError, match="lease revoked"):
        _build(staging, RevokedRuntime())
    assert not list(tmp_path.iterdir())


def test_heartbeat_report_preserves_run_id_and_leaves_capture_launch_blank(tmp_path, one_probe):
    staging = tmp_path / "report.xlsx"
    assert _build(staging, kind="HEARTBEAT").row_count == 1
    workbook = load_workbook(staging)
    try:
        detail = workbook["观测明细"]
        assert (detail["I2"].value, detail["P2"].value, detail["Q2"].value, detail["R2"].value) == (
            "HEARTBEAT", str(1 << 53), "1", None,
        )
    finally:
        workbook.close()
