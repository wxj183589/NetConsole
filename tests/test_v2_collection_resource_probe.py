from dataclasses import replace
from pathlib import Path
import shutil
from types import SimpleNamespace

import pytest

from netconsole.core.v2_collection_resources import (
    ResourceAction,
    ResourceBudget,
    decide_pressure,
)
from netconsole.services import v2_collection_resource_probe as probe
from netconsole.services.v2_collection_resource_probe import (
    IsolatedResourceProbe,
    PipelineSignals,
    ResourceProbeUnavailable,
)


@pytest.fixture
def authority(tmp_path, monkeypatch):
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    root = tmp_path / "active"
    root.mkdir()
    raw = tmp_path / "raw"
    raw.mkdir()
    monkeypatch.setenv("NETCONSOLE_DATA_ROOT", str(root))
    return root, raw


def test_reads_actual_storage_capacity_without_writes(authority):
    active, raw = authority
    before = shutil.disk_usage(raw).free
    sample = IsolatedResourceProbe(raw).sample()
    after = shutil.disk_usage(raw).free
    # The shared TEST disk may change during sampling; actual values must be in
    # the same filesystem range, not a synthetic or mount-independent constant.
    assert abs(sample.disk_free_bytes - min(before, after)) < 64 * (1024**2)
    assert sample.cpu_percent is None
    assert sample.open_connections is None and sample.pending_locators is None
    assert sample.persistence_latency_ms is None and sample.sqlite_wait_ms is None
    assert sample.durable_bytes_per_second is None
    assert not list(active.iterdir()) and not list(raw.iterdir())


def test_counter_deltas_and_unknown_reads_are_not_fabricated(authority, monkeypatch):
    _, raw = authority
    snapshots = iter(((1000, 800), (1100, 810), (1150, 850), None, (7, 1), (6, 0)))
    monkeypatch.setattr(probe, "_cpu_ticks", lambda: next(snapshots))
    monkeypatch.setattr(probe, "_rss_bytes", lambda: 33)
    p = IsolatedResourceProbe(raw)
    assert [p.sample().cpu_percent for _ in range(6)] == [
        None,
        90,
        20,
        None,
        None,
        None,
    ]


def test_pipeline_observations_feed_budget_without_losing_zero(authority, monkeypatch):
    _, raw = authority
    budget = ResourceBudget()
    free = budget.disk_soft_bytes + 1
    monkeypatch.setattr(probe, "_cpu_ticks", lambda: None)
    monkeypatch.setattr(probe, "_rss_bytes", lambda: None)
    monkeypatch.setattr(
        probe.shutil, "disk_usage", lambda target: SimpleNamespace(free=free)
    )
    signals = PipelineSignals(
        open_connections=0, pending_locators=0, durable_bytes_per_second=0
    )
    p = IsolatedResourceProbe(raw, signals=lambda: signals)
    sample = p.sample()
    assert (
        sample.open_connections
        == sample.pending_locators
        == sample.durable_bytes_per_second
        == 0
    )
    assert decide_pressure(sample, budget).action is ResourceAction.NORMAL
    signals = replace(signals, sqlite_wait_ms=budget.max_sqlite_wait_ms)
    assert decide_pressure(p.sample(), budget).action is ResourceAction.DEFER_ANALYSIS
    signals = replace(
        signals,
        pending_locators=budget.max_pending_locators,
        persistence_latency_ms=budget.max_raw_wait_ms,
    )
    held = decide_pressure(p.sample(), budget)
    assert held.action is ResourceAction.HOLD_NEW_CAPTURE
    assert held.reasons == ("DURABLE_BACKLOG_LIMIT", "PERSISTENCE_SLOW")
    free = budget.disk_reserve_bytes
    signals = replace(signals, write_failed=True)
    stopped = decide_pressure(p.sample(), budget)
    assert stopped.action is ResourceAction.STOP_CAPTURE
    assert stopped.reasons == ("WRITE_FAILED", "DISK_RESERVE")


def test_fails_closed_on_link_escape_rebind_or_io_error(authority, monkeypatch):
    active, raw = authority
    p = IsolatedResourceProbe(raw)
    with pytest.raises(ValueError, match="isolated TEST run"):
        IsolatedResourceProbe(Path(raw.anchor))
    with pytest.raises(ValueError, match="isolated TEST run"):
        IsolatedResourceProbe(raw.parents[2])
    link = active / "link"
    try:
        link.symlink_to(raw, target_is_directory=True)
    except OSError:
        pass
    else:
        with pytest.raises(ValueError, match="Reparse"):
            IsolatedResourceProbe(link)
    monkeypatch.setenv("NETCONSOLE_DATA_ROOT", str(raw))
    with pytest.raises(ResourceProbeUnavailable):
        p.sample()
    monkeypatch.setenv("NETCONSOLE_DATA_ROOT", str(active))

    def denied(root):
        raise OSError("disk measurement unavailable")

    with monkeypatch.context() as local:
        local.setattr(probe.shutil, "disk_usage", denied)
        with pytest.raises(ResourceProbeUnavailable):
            p.sample()
    raw.rename(raw.with_name("prior-raw"))
    raw.mkdir()
    with pytest.raises(ResourceProbeUnavailable):
        p.sample()


def test_persistent_authority_and_production_write_are_refused(authority, monkeypatch):
    _, raw = authority
    (raw / "runtime_mode.json").write_text('{"mode":"production"}', encoding="utf-8")
    with pytest.raises(ValueError, match="not TEST"):
        IsolatedResourceProbe(raw)
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "1")
    with pytest.raises(ValueError, match="production write denial"):
        IsolatedResourceProbe(raw)


def test_invalid_injected_signal_is_not_reported_as_a_healthy_sample(authority):
    _, raw = authority
    p = IsolatedResourceProbe(
        raw, signals=lambda: PipelineSignals(sqlite_wait_ms=float("nan"))
    )
    with pytest.raises(ResourceProbeUnavailable):
        p.sample()
