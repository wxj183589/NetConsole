from dataclasses import replace

import pytest

from netconsole.core.v2_collection_resources import (
    ResourceAction,
    ResourceBudget,
    ResourceSample,
    decide_pressure,
)


def sample(**kwargs):
    return ResourceSample(1024**3, **kwargs)


def test_write_failure_and_disk_reserve_override_optional_analysis_pressure():
    b = ResourceBudget()
    p = decide_pressure(replace(sample(write_failed=True, cpu_percent=99), disk_free_bytes=b.disk_reserve_bytes))
    assert p.action is ResourceAction.STOP_CAPTURE and not p.may_start_capture
    assert p.reasons == ("WRITE_FAILED", "DISK_RESERVE")


def test_backpressure_does_not_silently_discard_accepted_work():
    p = decide_pressure(sample(open_connections=16, pending_locators=128, persistence_latency_ms=200))
    assert p.action is ResourceAction.HOLD_NEW_CAPTURE and not p.may_start_analysis
    assert p.reasons == ("CONNECTION_LIMIT", "DURABLE_BACKLOG_LIMIT", "PERSISTENCE_SLOW")


def test_analysis_deferred_first_and_missing_metrics_are_not_reported_as_zero():
    p = decide_pressure(sample(sqlite_wait_ms=101, cpu_percent=88))
    assert p.action is ResourceAction.DEFER_ANALYSIS and p.may_start_capture
    assert p.reasons == ("CPU_SOFT", "SQLITE_SLOW")
    assert sample().cpu_percent is None
    assert decide_pressure(sample()).action is ResourceAction.NORMAL


@pytest.mark.parametrize("vals", [{"cpu_percent": float("nan")}, {"rss_bytes": True},
                                  {"durable_bytes_per_second": float("inf")}, {"sqlite_wait_ms": -1}])
def test_invalid_telemetry_is_rejected(vals):
    with pytest.raises(ValueError):
        sample(**vals)


def test_large_integer_sample_uses_exact_pressure_comparison():
    pressure = decide_pressure(sample(persistence_latency_ms=10**400))
    assert pressure.action is ResourceAction.HOLD_NEW_CAPTURE
    assert pressure.reasons == ("PERSISTENCE_SLOW",)


def test_large_integer_wait_budgets_use_exact_thresholds():
    bound = 10**400
    budget = ResourceBudget(max_raw_wait_ms=bound, max_sqlite_wait_ms=bound)
    assert decide_pressure(sample(persistence_latency_ms=bound - 1), budget).action is ResourceAction.NORMAL
    assert decide_pressure(sample(persistence_latency_ms=bound), budget).reasons == ("PERSISTENCE_SLOW",)
    assert decide_pressure(sample(sqlite_wait_ms=bound), budget).reasons == ("SQLITE_SLOW",)


@pytest.mark.parametrize("make", [sample, ResourceBudget], ids=["sample", "budget"])
def test_large_integer_cpu_still_fails_normalized_range(make):
    kwargs = {"cpu_percent" if make is sample else "cpu_soft_percent": 10**400}
    with pytest.raises(ValueError, match="normalized"):
        make(**kwargs)


@pytest.mark.parametrize("threshold", [True, 0, -1, float("inf"), float("nan")])
def test_invalid_wait_threshold_is_rejected(threshold):
    with pytest.raises(ValueError, match="positive finite threshold required"):
        ResourceBudget(max_raw_wait_ms=threshold)
