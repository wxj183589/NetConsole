"""Synchronized offline races against the existing-worker boundary."""

from dataclasses import replace
from threading import Event, Lock, Thread
from unittest import TestCase

from netconsole.backend.v2_product_deep_mr_contract import (
    DeepMrDispatchReadback,
    DeepMrDrainReadback,
    DeepMrEligibility,
    DeepMrProbeReadback,
    DeepMrScope,
    DeepMrState,
    DeepMrTask,
)
from netconsole.backend.v2_product_deep_mr_owner import DeepMrDispatchOwner, PreparedDeepMrLaunch
from netconsole.repositories.v2_product_runtime_targets import RuntimeCollectionTarget


class TestDeepMrDispatchOwner(TestCase):
    def setUp(self):
        self.clock_lock = Lock()
        self.tick = 100
        self.scope = DeepMrScope(
            1, "a" * 32, 2, 3, 4, RuntimeCollectionTarget(5, 6, 7, 8, 9, "PRIMARY", "192.0.2.1", "mr"), 10,
        )
        self.work = "b" * 32
        self.probe_task = DeepMrTask(12, 13)
        self.mr_task = DeepMrTask(14, 15)
        self.qualification = DeepMrEligibility(self.scope, 11, 90, 1000, True)

    def clock(self):
        with self.clock_lock:
            self.tick += 1
            return self.tick

    def ready_owner(self, prepare_native):
        owner = DeepMrDispatchOwner(
            self.scope, current_scope=self.scope, current_endpoint=self.scope.endpoint, eligibility=self.qualification,
            probe_task=self.probe_task, work_unit_id=self.work, clock_ns=self.clock, prepare_native=prepare_native,
        )
        first_sample = self.clock()
        self.probe = DeepMrProbeReadback(
            self.scope, self.work, self.probe_task, "192.0.2.1", first_sample, self.clock(), True, True,
        )
        owner.confirm_probe(self.probe)
        return owner

    def dispatch(self, owner, **changes):
        return owner.dispatch_at_worker(**({
            "current_scope": self.scope, "work_unit_id": self.work, "current_endpoint": self.scope.endpoint,
            "eligibility": self.qualification, "probe": replace(self.probe, observed_ns=self.clock()),
            "mr_task": self.mr_task,
        } | changes))

    def stop(self, owner):
        return owner.request_stop(self.scope, work_unit_id=self.work)

    def proof(self, stop_id, *, mr_task=None, mr_dispatched=None):
        return DeepMrDrainReadback(
            self.scope, self.work, stop_id, self.clock(), self.probe_task,
            mr_task, mr_dispatched, True, True, True, True, True,
        )

    def spawn(self, action):
        outcomes = []
        done = Event()

        def run():
            try:
                outcomes.append(action())
            except BaseException as exc:
                outcomes.append(exc)
            finally:
                done.set()

        thread = Thread(target=run, daemon=True)
        self.addCleanup(thread.join, 2)
        thread.start()
        return outcomes, done

    def wait(self, event):
        self.assertTrue(event.wait(timeout=2), "synchronized operation did not complete")

    def test_stop_wins_before_worker_reservation_and_never_calls_native_starter(self):
        called = Event()
        worker_ready = Event()
        allow_worker = Event()
        owner = self.ready_owner(lambda *_: PreparedDeepMrLaunch(lambda _: called.set(), lambda: None))

        def queued_worker():
            worker_ready.set()
            self.wait(allow_worker)
            return self.dispatch(owner)

        outcomes, done = self.spawn(queued_worker)
        try:
            self.wait(worker_ready)
            stop_id = self.stop(owner)
            self.assertIs(owner.state, DeepMrState.DRAIN_PENDING)
        finally:
            allow_worker.set()
        self.wait(done)
        self.assertEqual(outcomes, [False])
        self.assertFalse(called.is_set())
        owner.confirm_closed(self.proof(stop_id))
        self.assertIs(owner.state, DeepMrState.CLOSED)

    def test_stop_does_not_wait_inside_lock_and_late_dispatch_keeps_drain_pending(self):
        entered = Event()
        release = Event()
        stopped = Event()
        dispatched = []

        def prepare(scope, work, task):
            self.assertEqual((scope, work, task), (self.scope, self.work, self.mr_task))
            events = []

            def commit(stop):
                events.append(stop)
                dispatched.append(self.clock())

            def run():
                entered.set()
                self.wait(events[0])
                stopped.set()
                self.wait(release)

            return PreparedDeepMrLaunch(commit, run)

        owner = self.ready_owner(prepare)
        work_outcomes, work_done = self.spawn(lambda: self.dispatch(owner))
        try:
            self.wait(entered)
            self.assertIs(owner.state, DeepMrState.MR_AUTHORIZED)
            stop_outcomes, stop_done = self.spawn(lambda: self.stop(owner))
            self.wait(stop_done)
            self.wait(stopped)
            stop_id, = stop_outcomes
            self.assertIsInstance(stop_id, str)
            self.assertIs(owner.state, DeepMrState.DRAIN_PENDING)
            owner.confirm_mr_dispatch(DeepMrDispatchReadback(
                self.scope, self.work, self.mr_task, dispatched[0], self.clock(),
            ))
            self.assertIs(owner.state, DeepMrState.DRAIN_PENDING)
            with self.assertRaises(RuntimeError):
                owner.confirm_closed(self.proof(stop_id, mr_task=self.mr_task, mr_dispatched=True))
            self.assertFalse(work_done.is_set())
        finally:
            release.set()
        self.wait(work_done)
        self.assertEqual(work_outcomes, [True])
        owner.confirm_closed(self.proof(stop_id, mr_task=self.mr_task, mr_dispatched=True))
        self.assertIs(owner.state, DeepMrState.CLOSED)

    def test_ambiguous_starter_exception_closes_admission_without_claiming_no_dispatch(self):
        entered = Event()
        release = Event()
        calls = []
        failure = OSError("native start outcome unavailable")

        def prepare(*_):
            def commit(stop):
                calls.append((stop, self.clock()))
                entered.set()
                raise failure

            return PreparedDeepMrLaunch(commit, lambda: release.set())

        owner = self.ready_owner(prepare)
        outcomes, done = self.spawn(lambda: self.dispatch(owner))
        self.wait(entered)
        self.wait(done)
        self.assertEqual(outcomes, [failure])
        self.assertFalse(release.is_set())
        self.assertTrue(calls[0][0].is_set())
        self.assertIs(owner.state, DeepMrState.DRAIN_PENDING)
        self.assertFalse(self.dispatch(owner))
        self.assertEqual(len(calls), 1)
        stop_id = self.stop(owner)
        with self.assertRaises(PermissionError):
            owner.confirm_closed(self.proof(stop_id))
        with self.assertRaises(PermissionError):
            owner.confirm_closed(self.proof(stop_id, mr_task=self.mr_task))
        self.assertIs(owner.state, DeepMrState.DRAIN_PENDING)
        owner.confirm_mr_dispatch(DeepMrDispatchReadback(
            self.scope, self.work, self.mr_task, calls[0][1], self.clock(),
        ))
        owner.confirm_closed(self.proof(stop_id, mr_task=self.mr_task, mr_dispatched=True))
        self.assertIs(owner.state, DeepMrState.CLOSED)

    def test_exact_token_and_single_reservation_are_enforced(self):
        calls = []
        owner = self.ready_owner(lambda *args: PreparedDeepMrLaunch(lambda stop: calls.append((*args, stop)), lambda: None))
        with self.assertRaises(PermissionError):
            owner.request_stop(self.scope, work_unit_id="c" * 32)
        with self.assertRaises(PermissionError):
            self.dispatch(owner, work_unit_id="c" * 32)
        self.assertFalse(calls)
        self.assertTrue(self.dispatch(owner))
        self.assertIs(owner.state, DeepMrState.MR_AUTHORIZED)
        with self.assertRaises(RuntimeError):
            self.dispatch(owner)
        self.assertEqual(len(calls), 1)
        self.assertFalse(calls[0][-1].is_set())

    def test_stop_returns_during_inert_preparation_before_commit_never_started(self):
        entered = Event()
        release = Event()
        committed = Event()
        continued = Event()

        def prepare(*_):
            entered.set()
            self.wait(release)
            # Commit ignores cancellation on purpose. The owner must not call it.
            return PreparedDeepMrLaunch(lambda _: committed.set(), continued.set)

        owner = self.ready_owner(prepare)
        worker_outcomes, worker_done = self.spawn(lambda: self.dispatch(owner))
        try:
            self.wait(entered)
            stop_outcomes, stop_done = self.spawn(lambda: self.stop(owner))
            self.wait(stop_done)
            stop_id, = stop_outcomes
            self.assertIsInstance(stop_id, str)
            self.assertIs(owner.state, DeepMrState.DRAIN_PENDING)
            self.assertFalse(committed.is_set())
            self.assertFalse(worker_done.is_set())
        finally:
            release.set()
        self.wait(worker_done)
        self.assertEqual(worker_outcomes, [False])
        self.assertFalse(committed.is_set())
        self.assertFalse(continued.is_set())
        owner.confirm_closed(self.proof(stop_id))

    def test_bare_starter_is_not_a_valid_launch_port(self):
        called = Event()
        owner = self.ready_owner(lambda *_: called.set)
        with self.assertRaises(TypeError):
            self.dispatch(owner)
        self.assertFalse(called.is_set())
        self.assertIs(owner.state, DeepMrState.READY)
