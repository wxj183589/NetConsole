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
