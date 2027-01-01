from dataclasses import replace

import pytest

from netconsole.core.v2_collection_resources import ResourceAction, ResourceBudget, ResourceSample, decide_pressure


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


@pytest.mark.parametrize("field", [
    "cpu_percent", "persistence_latency_ms", "sqlite_wait_ms", "durable_bytes_per_second",
])
def test_measured_integer_outside_float_range_is_rejected(field):
    with pytest.raises(ValueError, match="invalid measured resource"):
        sample(**{field: 1 << 1024})


@pytest.mark.parametrize("field", ["cpu_soft_percent", "max_raw_wait_ms", "max_sqlite_wait_ms"])
def test_threshold_integer_outside_float_range_is_rejected(field):
    with pytest.raises(ValueError, match="positive finite threshold required"):
        ResourceBudget(**{field: 1 << 1024})


def test_representable_measurement_boundary_and_integer_counts_still_accepted():
    # The largest float converted to an integer remains a finite measurement.
    # Byte/connection counts retain exact integer semantics without conversion.
    from sys import float_info

    largest_finite = int(float_info.max)
    observed = sample(cpu_percent=100, persistence_latency_ms=largest_finite,
                      sqlite_wait_ms=largest_finite, durable_bytes_per_second=largest_finite,
                      rss_bytes=1 << 1024, open_connections=0, pending_locators=0)
    budget = ResourceBudget(cpu_soft_percent=100, max_raw_wait_ms=largest_finite,
                            max_sqlite_wait_ms=largest_finite)
    assert observed.persistence_latency_ms == largest_finite
    assert observed.rss_bytes == 1 << 1024
    p = decide_pressure(observed, budget)
    assert p.action is ResourceAction.HOLD_NEW_CAPTURE
    assert p.reasons == ("PERSISTENCE_SLOW",)
    assert sample(cpu_percent=0, persistence_latency_ms=0).persistence_latency_ms == 0


@pytest.mark.parametrize("bad", [True, -1, float("nan"), float("inf"), float("-inf"), "1"])
def test_invalid_measurement_and_threshold_remain_rejected(bad):
    with pytest.raises(ValueError, match="invalid measured resource"):
        sample(persistence_latency_ms=bad)
    with pytest.raises(ValueError, match="positive finite threshold required"):
        ResourceBudget(max_raw_wait_ms=bad)


def test_cpu_is_still_normalized_and_threshold_must_be_positive():
    with pytest.raises(ValueError, match="CPU sample must be normalized"):
        sample(cpu_percent=101)
    with pytest.raises(ValueError, match="CPU threshold exceeds normalized metric"):
        ResourceBudget(cpu_soft_percent=101)
    with pytest.raises(ValueError, match="positive finite threshold required"):
        ResourceBudget(max_raw_wait_ms=0)
