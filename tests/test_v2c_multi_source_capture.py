from __future__ import annotations

import os
import tempfile
from dataclasses import replace
from pathlib import Path
from threading import Event, Thread
from uuid import UUID

import pytest

from netconsole.application.rail_transit.v2_multi_source_capture import (
    CaptureLane,
    MultiSourceCapturePlan,
    execute_capture_plan,
)
from netconsole.core.runtime_environment import repository_workspace_root
from netconsole.core.v2_collection_engine import Capture, CollectionEngine, CollectionIssue, Limits, SegmentState
from netconsole.core.v2_identity_contract import CaptureFormat, ObservationKey, StreamKey, TargetRole
from netconsole.storage.v2_collection_file_raw import FileReceiptSink

pytestmark = pytest.mark.skipif(os.name != "posix", reason="guarded POSIX TEST capture")


def uid(n):
    return str(UUID(int=n))


@pytest.fixture
def lanes(monkeypatch):
    for name, value in {
        "NETCONSOLE_RUNTIME_MODE": "test",
        "NETCONSOLE_ALLOW_PRODUCTION_WRITE": "0",
        "NETCONSOLE_COLLECTION_MODE": "disabled",
    }.items():
        monkeypatch.setenv(name, value)
    task = repository_workspace_root() / "test-data/NetConsole/_runs/c16-plan"
    task.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=task) as candidate:
        root = Path(candidate)
        monkeypatch.setenv("NETCONSOLE_DATA_ROOT", str(root / "active"))
        common = b"<145>synthetic\xff\x00\r\n"
        lanes = []
        for offset, (name, kind, role) in enumerate((
            ("quick-ping", CaptureFormat.PROCESS_OUTPUT_BYTES, TargetRole.PRIMARY),
            ("syslog", CaptureFormat.SYSLOG_APPLICATION_BYTES, TargetRole.UNKNOWN),
        )):
            stream = StreamKey(uid(1), uid(2 + offset), uid(4 + offset), uid(6 + offset))
            sink = FileReceiptSink(root / "v2-capture", stream)
            def read(_selector, _timeout, _stop, *, fmt=kind, identity=role):
                return Capture(common, fmt, identity)
            lanes.append(CaptureLane(name, stream, ("first", "second"), read, sink.commit, kind, role, sink))
        yield tuple(lanes), common


def test_all_started_lanes_overlap_stop_then_drain_before_terminal(lanes):
    enrolled, fixture = lanes
    entering = [Event(), Event()]
    can_return, stop, durable_entered, hold_durable = (Event(), Event(), Event(), Event())
    traced, observed, lane_snapshots, final = [], [], [], []
    def read(base, index):
        def effect(selector, timeout, current_stop):
            traced.append((index, selector))
            assert current_stop is stop and 0 < timeout <= 5
            entering[index].set()
            assert can_return.wait(3)
            return base.read(selector, timeout, current_stop)
        return effect
    def slow_confirm(item):
        durable_entered.set()
        assert hold_durable.wait(3)
        return enrolled[1].confirm(item)

    quick, syslog = (replace(base, read=read(base, i)) for i, base in enumerate(enrolled))
    plan = MultiSourceCapturePlan(uid(1), (quick, replace(syslog, confirm=slow_confirm)))
    engine = CollectionEngine()
    caller = Thread(target=lambda: final.append(
        execute_capture_plan(plan, engine=engine, stop=stop, observe=observed.append, observe_sources=lane_snapshots.append)
    ), daemon=True)
    caller.start()
    try:
        assert all(signal.wait(2) for signal in entering)
        assert execute_capture_plan(plan, engine=engine, stop=Event()).progress.last_issue is CollectionIssue.BUSY
        stop.set()
        can_return.set()
        assert durable_entered.wait(2)
        assert caller.is_alive() and not final
    finally:
        can_return.set()
        hold_durable.set()
        caller.join(5)
    assert not caller.is_alive()
    result = final[0]
    assert result.progress.last_issue is CollectionIssue.CANCELLED
    assert result.progress.received == result.progress.persisted == 2
    assert result.progress.parsed == result.progress.projected == 0
    assert result.progress.raw_segment_state is None
    assert sorted(traced) == [(0, "first"), (1, "first")]
    assert [p.progress.raw_segment_state for p in result.sources] == [SegmentState.SEALED_PARTIAL] * 2
    assert [p.progress.persisted for p in result.sources] == [1, 1]
    assert observed == sorted(observed, key=lambda p: (p.received, p.persisted))
    assert [snap.progress for snap in lane_snapshots] == observed
    assert len(lane_snapshots[0].sources) == 1
    assert lane_snapshots[-1] == result
    replayed = [lane.segment.replay(ObservationKey(lane.stream, 1)) for lane in enrolled]
    assert replayed[0].receipt.raw.sha256 == replayed[1].receipt.raw.sha256
    assert [r.received.capture.payload for r in replayed] == [fixture, fixture]
    assert [r.received.key.stream for r in replayed] == [lane.stream for lane in enrolled]
    assert [r.received.capture.format for r in replayed] == [lane.expected_format for lane in enrolled]


def test_failed_raw_write_does_not_hide_good_other_source_or_falsely_seal(lanes):
    enrolled, _ = lanes
    def failed(item):
        if item.key.sequence == 2:
            raise OSError("bounded injected fixture write fault")
        return enrolled[0].confirm(item)

    result = execute_capture_plan(
        MultiSourceCapturePlan(uid(1), (replace(enrolled[0], confirm=failed), enrolled[1])),
        engine=CollectionEngine(), stop=Event(),
    )
    assert result.progress.last_issue is CollectionIssue.DURABILITY_UNCONFIRMED
    assert (result.progress.received, result.progress.persisted, result.progress.failed) == (4, 3, 1)
    assert result.progress.raw_segment_state is None
    bad, good = result.sources
    assert bad.progress.raw_segment_state is SegmentState.NOT_SEALED
    assert good.progress.raw_segment_state is SegmentState.SEALED
    assert enrolled[1].segment.verify_seal().confirmed_count == 2
    assert enrolled[0].segment.replay(ObservationKey(bad.stream, 1)).receipt.raw
    with pytest.raises(FileNotFoundError):
        enrolled[0].segment.replay(ObservationKey(bad.stream, 2))


def test_identity_and_budget_preflight_deny_before_any_read(lanes, monkeypatch):
    enrolled, _ = lanes
    marked, untouched = Event(), Event()
    def forbidden(*_args):
        marked.set()
        pytest.fail("adapter must not be reached")

    a, b = (replace(lane, read=forbidden, segment=None) for lane in enrolled)
    with pytest.raises(ValueError, match="mixed site"):
        MultiSourceCapturePlan(uid(1), (a, replace(b, stream=replace(b.stream, site_id=uid(9)))))
    with pytest.raises(ValueError, match="overlapping"):
        MultiSourceCapturePlan(uid(1), (a, replace(b, stream=replace(b.stream, source_id=a.stream.source_id))))
    with pytest.raises(ValueError, match="overlapping"):
        MultiSourceCapturePlan(uid(1), (a, replace(b, name=a.name)))
    plan = MultiSourceCapturePlan(uid(1), (a, b))
    with pytest.raises(ValueError, match="engine budget"):
        execute_capture_plan(plan, engine=CollectionEngine(Limits(concurrent=1)), stop=untouched)
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "1")
    with pytest.raises(ValueError, match="isolated"):
        execute_capture_plan(plan, engine=CollectionEngine(), stop=untouched)
    assert not marked.is_set()
