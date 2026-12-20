from __future__ import annotations

from pathlib import Path

import pytest

from scripts.maintenance.benchmark_tasks_db_governance import run_benchmark


def test_task_storage_benchmark_compares_all_result_layouts(tmp_path: Path) -> None:
    report = run_benchmark(
        tmp_path / "benchmark",
        task_counts=(2,),
        result_sample_counts={"small": 2, "medium": 1, "large": 1},
        progress_events=4,
    )

    assert report["phase"] == "B3_ROLLOUT_GUARDED_COMPATIBILITY_PHASE"
    assert report["default_rollout_state"] == "LEGACY_DUAL_FULL"
    assert report["task_results_dual_write_default"] is False
    comparisons = report["terminal_result_storage"]["task_count_scale"]
    assert len(comparisons) == 1
    layouts = comparisons[0]["layouts"]
    assert set(layouts) == {
        "legacy_dual_full",
        "guarded_default",
        "task_results_dual_write",
        "future_ref_only",
    }
    assert layouts["legacy_dual_full"]["results"] == 0
    assert layouts["guarded_default"]["results"] == 2
    assert layouts["guarded_default"]["measurement_state"] == "checkpointed"
    assert layouts["task_results_dual_write"]["results"] == 2
    assert layouts["future_ref_only"]["results"] == 2
    assert layouts["future_ref_only"]["read_path"] == "task_results_read_through"
    for data in layouts.values():
        assert data["wal_bytes"] == 0
        assert data["total_storage_bytes"] == data["database_bytes"]
        assert data["tasks"] == data["events"] == data["requested_tasks"] == 2
    assert layouts["legacy_dual_full"]["storage_path"] == "legacy_baseline"
    for name in ("guarded_default", "task_results_dual_write", "future_ref_only"):
        assert layouts[name]["storage_path"] == "current_repository"
    legacy = layouts["legacy_dual_full"]["total_storage_bytes"]
    current = layouts["guarded_default"]["total_storage_bytes"]
    assert comparisons[0]["storage_comparison"][
        "guarded_default_vs_legacy_percent"
    ] == round((current - legacy) * 100 / legacy, 2)

    size_samples = report["terminal_result_storage"]["result_size_samples"]
    large = next(item for item in size_samples if item["result_profile"] == "large")
    assert 4_000_000 <= large["result_canonical_bytes"] <= 5_000_000
    assert "authority" in report["terminal_result_storage"]["space_claim"].lower()
    assert report["retention"] == "KEEP_LAST_10_EFFECTIVE"
    assert report["destructive_operations"] == {
        "DELETE": "NO",
        "DROP": "NO",
        "VACUUM": "NO",
    }
    assert (tmp_path / "benchmark" / "TASKS_DB_GOVERNANCE_BENCHMARK.json").is_file()


def test_benchmark_refuses_to_reuse_existing_output_database(tmp_path: Path) -> None:
    root = tmp_path / "benchmark"
    old = root / "task-count-scale" / "terminal-small-2-legacy_dual_full.db"
    old.parent.mkdir(parents=True)
    old.write_bytes(b"original file")
    with pytest.raises(ValueError, match="fresh output database"):
        run_benchmark(
            root, task_counts=(2,),
            result_sample_counts={"small": 1, "medium": 1, "large": 1},
            progress_events=1,
        )
    assert old.read_bytes() == b"original file"
