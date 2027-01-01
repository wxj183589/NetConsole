"""Fixed-worker isolation after Future terminal publication (no native resources)."""
from concurrent.futures import Future
import logging
from threading import Event
import threading

import pytest

from netconsole.core.v2_collection_scheduler import CollectionScheduler, ScheduleAdmission


_LOGGER = "netconsole.core.v2_collection_scheduler"


def _assert_drained(scheduler):
    budget = scheduler.budget_snapshot()
    assert budget["dispatched_slots"] == 0
    assert budget["pending_tickets"] == 0
    assert budget["parked_native_slots"] == 0
    assert budget["reserved_raw_bytes"] == 0
    assert not any(worker.is_alive() for worker in scheduler._workers)


@pytest.mark.parametrize("owner_failed,callback_error", [
    (False, SystemExit("successful completion callback")),
    (True, KeyboardInterrupt("failed completion callback")),
    (False, RuntimeError("ordinary completion callback")),
], ids=["success-systemexit", "failure-keyboardinterrupt", "ordinary-exception"])
def test_terminal_callback_failure_preserves_fixed_worker(monkeypatch, caplog, owner_failed, callback_error):
    escaped = []
    monkeypatch.setattr(threading, "excepthook", lambda args: escaped.append(args.exc_value))
    caplog.set_level(logging.ERROR)
    scheduler = CollectionScheduler(max_active=1, max_queue=2, raw_budget_bytes=10)
    entered, release, callback_entered, next_entered = Event(), Event(), Event(), Event()
    result = object()
    failure = ValueError("original Owner failure")

    def owner(_stop):
        entered.set()
        assert release.wait(3)
        if owner_failed:
            raise failure
        return result

    def callback(_future):
        callback_entered.set()
        raise callback_error

    def following(_stop):
        next_entered.set()
        return "following Owner completed"

    try:
        admission, first = scheduler.submit("one", "device-one", owner, estimated_raw_bytes=4)
        assert admission == ScheduleAdmission.ACCEPTED and first is not None
        assert entered.wait(3)
        first.add_done_callback(callback)
        admission, second = scheduler.submit("two", "device-two", following, estimated_raw_bytes=6)
        assert admission == ScheduleAdmission.ACCEPTED and second is not None
        assert scheduler.pending_count == 1
        release.set()
        assert callback_entered.wait(3)
        assert first.done() and not first.cancelled()
        if owner_failed:
            assert first.exception(timeout=3) is failure
        else:
            assert first.result(timeout=3) is result
        assert second.result(timeout=3) == "following Owner completed"
        assert next_entered.is_set()
        assert not escaped
        source = "concurrent.futures" if isinstance(callback_error, Exception) else _LOGGER
        assert any(r.name == source and r.exc_info and r.exc_info[1] is callback_error for r in caplog.records)
    finally:
        release.set()
        scheduler.shutdown()
        _assert_drained(scheduler)


@pytest.mark.parametrize("wrong_terminal", [False, True], ids=["not-completed", "wrong-result"])
def test_unproven_terminal_publication_failure_is_not_swallowed(monkeypatch, caplog, wrong_terminal):
    caplog.set_level(logging.ERROR, logger=_LOGGER)
    escaped, exited = [], Event()

    def observe_exit(args):
        escaped.append(args.exc_value)
        exited.set()

    monkeypatch.setattr(threading, "excepthook", observe_exit)
    scheduler = CollectionScheduler(max_active=1, max_queue=1, raw_budget_bytes=10)
    entered, release = Event(), Event()
    expected, wrong = object(), object()
    fault = SystemExit("publication fault, not a verified callback failure")
    real_set_result = Future.set_result

    def owner(_stop):
        entered.set()
        assert release.wait(3)
        return expected

    def reject_publication(future, value):
        assert value is expected
        if wrong_terminal:
            real_set_result(future, wrong)
        raise fault

    try:
        admission, future = scheduler.submit("one", "device-one", owner, estimated_raw_bytes=4)
        assert admission == ScheduleAdmission.ACCEPTED and future is not None
        assert entered.wait(3)
        monkeypatch.setattr(Future, "set_result", reject_publication)
        release.set()
        assert exited.wait(3)
        assert escaped == [fault]
        assert future.done() is wrong_terminal
        if wrong_terminal:
            assert future.result(timeout=3) is wrong
        assert any(r.name == _LOGGER and r.exc_info and r.exc_info[1] is fault for r in caplog.records)
    finally:
        release.set()
        scheduler.shutdown()
        _assert_drained(scheduler)
