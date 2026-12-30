from __future__ import annotations

import sqlite3
from pathlib import Path

from netconsole.services import mesh_report_process, online_mr_analysis_report_exporter, online_mr_chart_builder


class _TrackingReadConnection:
    def __init__(self, *, fail: bool = False) -> None:
        self.close_calls = 0
        self.row_factory = None
        self.fail = fail

    def execute(self, *_args, **_kwargs):
        if self.fail:
            raise sqlite3.OperationalError("synthetic read failure")
        return self

    def fetchall(self):
        return []

    def close(self) -> None:
        self.close_calls += 1


def test_online_mr_report_query_closes_on_success_and_sql_error(tmp_path: Path, monkeypatch) -> None:
    db_path = tmp_path / "online_diagnosis.sqlite"
    db_path.touch()
    exporter = online_mr_analysis_report_exporter.OnlineMrAnalysisReportExporter()

    for fail in (False, True):
        connection = _TrackingReadConnection(fail=fail)
        monkeypatch.setattr(
            online_mr_analysis_report_exporter.sqlite3,
            "connect",
            lambda *_args, connection=connection, **_kwargs: connection,
        )

        rows = exporter._mesh_main_link_rows(db_path)

        assert rows
        assert connection.close_calls == 1


def test_online_mr_chart_query_closes_connection(tmp_path: Path, monkeypatch) -> None:
    db_path = tmp_path / "online_diagnosis.sqlite"
    db_path.touch()
    connection = _TrackingReadConnection()
    monkeypatch.setattr(
        online_mr_chart_builder.sqlite3,
        "connect",
        lambda *_args, **_kwargs: connection,
    )

    assert online_mr_chart_builder.OnlineMrChartBuilder(db_path)._query("SELECT 1") == []
    assert connection.close_calls == 1


def test_mesh_report_source_listing_closes_connection(tmp_path: Path, monkeypatch) -> None:
    db_path = tmp_path / "mesh.sqlite"
    db_path.touch()
    connection = _TrackingReadConnection()
    monkeypatch.setattr(
        mesh_report_process.sqlite3,
        "connect",
        lambda *_args, **_kwargs: connection,
    )

    assert mesh_report_process._list_source_files(db_path) == []
    assert connection.close_calls == 1
