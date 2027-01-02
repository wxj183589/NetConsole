from __future__ import annotations

import inspect

import pytest

from netconsole.core.database import Database
from netconsole.core.paths import PathResolver
from netconsole.services.job_center.handlers import online_mr_jobs
from netconsole.services.job_center.job_context import BackgroundTaskCancelled, JobContext
from netconsole.services.online_mr.native_tasks import (
    run_vehicle_mr_mapping_save,
    run_vehicle_mr_online_refresh_all,
    run_online_mr_collection_devices_refresh,
)
from netconsole.services.vehicle_mr_offline_excel_report import VehicleMrOfflineExcelReportExporter
from netconsole.services.vehicle_mr_online import VehicleMrOnlineStore


def _context(paths: PathResolver, task_type: str, params: dict[str, object], *, cancel=False) -> JobContext:
    return JobContext(
        job_id=f"test-{task_type}",
        task_type=task_type,
        params=params,
        progress_callback=None,
        should_cancel=(lambda: cancel),
        paths=paths,
    )


def test_mr_formal_handlers_use_native_implementations() -> None:
    task_names = (
        "vehicle_mr_mapping_import",
        "vehicle_mr_mapping_save",
        "vehicle_mr_online_refresh_all",
        "vehicle_mr_ap_mapping_refresh",
        "online_mr_parse",
        "online_mr_report_export",
        "online_mr_collection_devices_refresh",
    )

    for task_name in task_names:
        handler = online_mr_jobs.HANDLERS[task_name]
        assert handler.__module__ == "netconsole.services.online_mr.native_tasks"
        assert "legacy_tasks" not in inspect.getsource(handler)

def test_native_mapping_save_and_refresh_keep_v2_store_identity(tmp_path) -> None:
    paths = PathResolver(app_root=tmp_path, data_root=tmp_path)
    paths.ensure_site_dirs("demo")
    database = Database(paths.site_db_path("demo"))
    database.initialize()

    saved = run_vehicle_mr_mapping_save(
        _context(
            paths,
            "vehicle_mr_mapping_save",
            {
                "site_name": "demo",
                "mappings": [
                    {
                        "train_id": "列车01",
                        "train_no": "01",
                        "train_display_name": "01车",
                        "tc1_peer_name": "MR-01-CT",
                        "tc2_peer_name": "MR-01-CW",
                    }
                ],
            },
        )
    )
    assert saved["count"] == 1

    store = VehicleMrOnlineStore(paths, "demo")
    assert store.list_mappings()[0].train_id == "列车01"

    refreshed = run_vehicle_mr_online_refresh_all(
        _context(paths, "vehicle_mr_online_refresh_all", {"site_name": "demo"})
    )
    assert refreshed["mapping_lookup"]["MR-01-CT"]["train_id"] == "列车01"
    assert refreshed["registered_trains"]["列车01"]["train_no"] == "01"
    assert refreshed["devices"] == []

    device_refresh = run_online_mr_collection_devices_refresh(
        _context(paths, "online_mr_collection_devices_refresh", {"site_name": "demo"})
    )
    assert device_refresh == {"devices": [], "groups": []}


def test_native_mr_handler_honors_cancellation_before_persistence(tmp_path) -> None:
    paths = PathResolver(app_root=tmp_path, data_root=tmp_path)
    paths.ensure_site_dirs("demo")

    with pytest.raises(BackgroundTaskCancelled):
        run_vehicle_mr_mapping_save(
            _context(
                paths,
                "vehicle_mr_mapping_save",
                {"site_name": "demo", "mappings": []},
                cancel=True,
            )
        )

    assert not (paths.online_mr_root("demo") / "parsed" / "vehicle_mr_online.sqlite").exists()


def test_mr_report_export_cancellation_does_not_publish_partial_output(monkeypatch, tmp_path) -> None:
    import netconsole.services.vehicle_mr_offline_excel_report as report_module

    class FakeReportData:
        def __init__(self, *_args, **_kwargs) -> None:
            pass

        def default_sheets(self):
            return [("概览", ["字段"], [["值"]], "无数据")]

        def detail_sheets(self):
            return []

        def trend_table_sheets(self):
            return []

    monkeypatch.setattr(report_module, "_VehicleMrReportData", FakeReportData)
    output = tmp_path / "mr-report.xlsx"
    output.write_bytes(b"previous-complete-artifact")
    checks = 0

    def cancel_after_sheet() -> None:
        nonlocal checks
        checks += 1
        if checks >= 3:
            raise BackgroundTaskCancelled("synthetic report cancellation")

    with pytest.raises(BackgroundTaskCancelled, match="synthetic report cancellation"):
        VehicleMrOfflineExcelReportExporter().export(
            tmp_path / "session",
            output,
            check_cancelled=cancel_after_sheet,
        )

    assert output.read_bytes() == b"previous-complete-artifact"
    assert not list(tmp_path.glob(".mr-report.xlsx.*.tmp"))
