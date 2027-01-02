from dataclasses import replace
from threading import Event, Thread
from uuid import UUID

import pytest

from netconsole.core.v2_collection_engine import (
    Capture,
    CollectionEngine,
    CollectionIssue,
    CollectionMode,
    DurableReceipt,
    Limits,
    Received,
    RetryableCaptureError,
    VerifiedReplay,
)
from netconsole.core.v2_identity_contract import CaptureFormat, ObservationKey, RawObject, StreamKey, TargetRole


def uid(n):
    return str(UUID(int=n))


def stream(site=1):
    return StreamKey(uid(site), uid(2), uid(3), uid(4))


def data(text=b"response", role=TargetRole.PRIMARY):
    return Capture(text, CaptureFormat.CLI_RESPONSE_TEXT, role)


def ack(response):
    return DurableReceipt(response.key, RawObject.from_bytes(response.key.stream.site_id, response.capture.payload))


def capture_args(**extra):
    return dict(stream=stream(), stop=Event(), timeout_s=2, selectors=("first", "second"),
                acquire=lambda _s, _t, _e: data(), persist=ack) | extra


@pytest.mark.parametrize("wrong_scope", [None, "stream", "sequence", "selector", "attempt"])
def test_source_recorded_ingress_clock_is_preserved_only_for_exact_admitted_observation(wrong_scope):
    assigned = ObservationKey(stream(), 1)
    original = Received(
        ObservationKey(stream(site=9) if wrong_scope == "stream" else stream(), 2 if wrong_scope == "sequence" else 1),
        "other" if wrong_scope == "selector" else "first",
        2 if wrong_scope == "attempt" else 1, data(), 123456789,
    )
    persisted = []

    def commit(item):
        persisted.append(item)
        return ack(item)

    report = CollectionEngine().execute(CollectionMode.COLLECT_ONLY, **capture_args(
        selectors=("first",), acquire=lambda *_: original, persist=commit,
    ))
    if wrong_scope is None:
        assert persisted == [original] and persisted[0].key == assigned
        assert report.received == report.persisted == 1 and report.last_issue is None
    else:
        assert not persisted and report.received == report.persisted == 0
        assert report.last_issue is CollectionIssue.RECEIVE_FAILED


def test_standard_acknowledges_before_parse_or_next_receive():
    calls = []

    def acquire(s, _timeout, _stop):
        calls.append(("read", s))
        return data()

    def persist(response):
        calls.append(("durable", response.selector))
        return ack(response)

    def parse(response):
        calls.append(("parse", response.selector))
        return response.key.sequence

    engine = CollectionEngine()
    summary = engine.execute(CollectionMode.STANDARD, **capture_args(
        acquire=acquire, persist=persist, parse=parse, project=lambda _key, n: calls.append(("project", n)),
    ))
    assert calls == [("read", "first"), ("durable", "first"), ("parse", "first"), ("project", 1),
                     ("read", "second"), ("durable", "second"), ("parse", "second"), ("project", 2)]
    assert (summary.received, summary.persisted, summary.parsed, summary.projected) == (2, 2, 2, 2)


def test_collect_only_rejects_parser_without_open_and_counts_durable_only():
    opened = []
    options = capture_args(acquire=lambda *_a: opened.append(1) or data())
    with pytest.raises(ValueError, match="collect-only"):
        CollectionEngine().execute(CollectionMode.COLLECT_ONLY, **options, parse=lambda _: None)
    assert not opened
    seen = CollectionEngine().execute(CollectionMode.COLLECT_ONLY, **options)
    assert (seen.received, seen.persisted, seen.parsed, seen.projected) == (2, 2, 0, 0)


def test_stop_mid_receive_still_commits_completed_response():
    event, written = Event(), []

    def acquire(*_args):
        event.set()
        return data(b"keep")

    summary = CollectionEngine().execute(CollectionMode.COLLECT_ONLY, **capture_args(
        acquire=acquire, stop=event, persist=lambda r: written.append(r.capture.payload) or ack(r),
    ))
    assert written == [b"keep"]
    assert summary.persisted == 1 and summary.last_issue is CollectionIssue.CANCELLED


def test_sink_failure_stops_next_command_and_never_parses_unconfirmed_bytes():
    calls = []

    def persist(response):
        if response.key.sequence == 2:
            raise OSError("synthetic disk failure")
        return ack(response)

    summary = CollectionEngine().execute(CollectionMode.STANDARD, **capture_args(
        selectors=("first", "second", "third"), persist=persist,
        parse=lambda r: calls.append(r.selector), project=lambda *_a: None,
    ))
    assert calls == ["first"] and summary.unfinished_raw == 1
    assert summary.last_issue is CollectionIssue.DURABILITY_UNCONFIRMED


def test_retry_is_bounded_and_reuses_unreceived_sequence():
    attempts, receipts = [], []

    def acquire(s, *_a):
        attempts.append(s)
        if len(attempts) == 1:
            raise RetryableCaptureError()
        return data()

    engine = CollectionEngine(Limits(retries=1))
    outcome = engine.execute(CollectionMode.COLLECT_ONLY, **capture_args(
        selectors=("first",), acquire=acquire, persist=lambda r: receipts.append(r) or ack(r),
    ))
    assert len(attempts) == 2 and receipts[0].attempt == 2 and receipts[0].key.sequence == 1
    assert outcome.persisted == 1


def test_offline_forbids_live_and_checks_verified_bytes_order_and_scope():
    row = Received(ObservationKey(stream(), 1), "first", 1, data(), 100)
    pair = VerifiedReplay(row, ack(row))
    args = dict(stream=stream(), stop=Event(), timeout_s=1,
                parse=lambda r: r.capture.payload, project=lambda *_a: None)
    engine = CollectionEngine()
    with pytest.raises(ValueError, match="offline"):
        engine.execute(CollectionMode.OFFLINE_REPLAY, **args, replay=[pair], acquire=lambda *_a: pytest.fail())
    good = engine.execute(CollectionMode.OFFLINE_REPLAY, **args, replay=[pair])
    assert good.projected == 1
    for bad in ([pair, pair], [None], [replace(pair, received=replace(row, capture=data(b"changed")))]):
        checked = engine.execute(CollectionMode.OFFLINE_REPLAY, **args, replay=bad)
        assert checked.last_issue is CollectionIssue.INVALID_REPLAY
    other = engine.execute(CollectionMode.OFFLINE_REPLAY, **(args | dict(stream=stream(8))), replay=[pair])
    assert other.projected == 0 and other.last_issue is CollectionIssue.INVALID_REPLAY


def test_backpressure_is_immediate_no_queued_or_extra_adapter_call():
    engine = CollectionEngine(Limits(concurrent=1, max_steps=1))
    entered, resume = Event(), Event()

    def hold(*_a):
        entered.set()
        assert resume.wait(2)
        return data()

    t = Thread(target=lambda: engine.execute(
        CollectionMode.COLLECT_ONLY, **capture_args(selectors=("first",), acquire=hold),
    ))
    t.start()
    try:
        assert entered.wait(2)
        next_task = engine.execute(CollectionMode.COLLECT_ONLY, **capture_args(
            selectors=("first",), acquire=lambda *_a: pytest.fail("second adapter ran"),
        ))
        assert next_task.last_issue is CollectionIssue.BUSY
    finally:
        resume.set()
        t.join(3)
    assert not t.is_alive()


def test_bad_mode_invalid_limits_and_large_response():
    engine = CollectionEngine(Limits(max_response_bytes=2))
    with pytest.raises(ValueError, match="explicit mode"):
        engine.execute("OFFLINE_REPLAY", **capture_args())
    summary = engine.execute(CollectionMode.COLLECT_ONLY, **capture_args(persist=lambda _r: pytest.fail()))
    assert summary.last_issue is CollectionIssue.RAW_LIMIT and summary.persisted == 0
    with pytest.raises(ValueError, match="aggregate raw"):
        Limits(concurrent=64, max_response_bytes=4 * 1024 * 1024)


def test_resource_pressure_holds_new_capture_but_never_drops_a_received_response():
    from netconsole.core.v2_collection_resources import Pressure, ResourceAction

    state = ResourceAction.NORMAL
    calls = []

    def acquire(selector, *_a):
        nonlocal state
        calls.append(selector)
        state = ResourceAction.STOP_CAPTURE
        return data(b"drain-even-under-pressure")

    progress = CollectionEngine().execute(CollectionMode.COLLECT_ONLY, **capture_args(
        acquire=acquire, pressure=lambda: Pressure(state, ("DISK_RESERVE",)),
    ))
    assert calls == ["first"]
    assert (progress.received, progress.persisted, progress.last_issue) == (1, 1, CollectionIssue.RESOURCE_STOP)

    def unavailable():
        raise OSError("mount gone")

    denied = CollectionEngine().execute(CollectionMode.COLLECT_ONLY, **capture_args(
        acquire=lambda *_a: pytest.fail("raw directory unavailable"),
        pressure=unavailable,
    ))
    assert denied.last_issue is CollectionIssue.RESOURCE_UNAVAILABLE and denied.received == 0


def test_soft_pressure_preserves_standard_raw_for_later_replay_without_parsing():
    from netconsole.core.v2_collection_resources import Pressure, ResourceAction

    result = CollectionEngine().execute(CollectionMode.STANDARD, **capture_args(
        pressure=lambda: Pressure(ResourceAction.DEFER_ANALYSIS, ("CPU_SOFT",)),
        parse=lambda _: pytest.fail("pressure must defer business processing"),
        project=lambda *_a: pytest.fail("pressure must defer business projection"),
    ))
    assert (result.received, result.persisted, result.parsed, result.deferred) == (2, 2, 0, 2)
    assert result.last_issue is CollectionIssue.ANALYSIS_DEFERRED


def test_live_stage_observer_reports_unconfirmed_receipt_and_cannot_block_durability():
    observed = []

    def observer(stage):
        observed.append((stage.received, stage.persisted))
        raise RuntimeError("live telemetry dropped")

    result = CollectionEngine().execute(CollectionMode.COLLECT_ONLY, **capture_args(
        selectors=("first",), observe=observer,
    ))
    assert observed == [(1, 0), (1, 1)]
    assert result.persisted == 1 and result.last_issue is None
