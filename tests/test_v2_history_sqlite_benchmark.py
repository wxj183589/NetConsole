from scripts.dev.v2_history_sqlite_benchmark import run


def test_v2_history_sqlite_benchmark_keeps_site_syslog_rows_and_integrity(tmp_path):
    report = run(tmp_path / "benchmark", rows=1_000, rounds=10)

    assert report["syslog_rows"] == 500
    assert report["page_size"] == 100
    assert report["sqlite_quick_check"] == "ok"
    assert report["database_bytes"] > 0
    assert any("collection_history_target_time" in step for step in report["query_plan"])
    assert not any("TEMP B-TREE" in step for step in report["query_plan"])
    assert report["lock_probe_count"] == report["lock_failures"] == 10
