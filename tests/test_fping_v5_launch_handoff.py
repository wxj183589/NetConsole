"""Exercise the full fping generator with in-memory process/stream doubles."""

import io
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from netconsole.application.rail_transit import v2_integer_heartbeat_desktop as desktop
from netconsole.application.rail_transit import v2_persistent_heartbeat_desktop as native
from netconsole.core.ping import fping_v5_runner as runner
from netconsole.core.runtime_mode import RuntimeMode


class _Stream(io.BytesIO):
    def __init__(self, events):
        super().__init__(b"native output\n")
        self.events = events

    def readline(self, *args):
        self.events.append("read")
        return super().readline(*args)


class _Process:
    def __init__(self, events):
        self.stdout = _Stream(events)
        self.events = events
        self.exited = False
        self.fail_stop = False

    def poll(self):
        return 0 if self.exited else None

    def terminate(self):
        self.events.append("terminate")
        if self.fail_stop:
            raise OSError("fixture still active")
        self.exited = True

    def wait(self, *, timeout):
        return self.poll()


class TestFpingLaunchHandoff(TestCase):
    def setUp(self):
        self.events = []
        self.process = _Process(self.events)
        self.started = Event()
        self.stop = Event()
        self.fixture_exe = SimpleNamespace(fping_path=Path("fixture.exe"))
        self.addCleanup(self.process.stdout.close)

    def _popen(self, *args, **kwargs):
        self.events.append("spawn")
        self.assertIs(kwargs["stdout"], runner.subprocess.PIPE)
        self.assertFalse(kwargs["text"])
        return self.process

    def _register(self, process, name, *, kind, shutdown_policy):
        self.assertIs(process, self.process)
        self.assertEqual((name, kind, shutdown_policy), ("fping", "internal_tool", "terminate"))
        self.assertTrue(self.started.is_set())
        self.events.append("register")

    def _unregister(self, process):
        self.assertIs(process, self.process)
        self.assertTrue(process.exited)
        self.events.append("unregister")

    def _observe(self, process):
        self.assertIs(process, self.process)
        self.events.append("observe")

    def run_fixture(self, *, resolve=None, launch=None, register=None, observer=None, sink=None):
        def stop_after_sink(data):
            self.assertEqual(data, b"native output\n")
            self.events.append("persist")
            self.stop.set()

        with (
            patch.object(runner, "resolve_fping_v5_paths", side_effect=resolve or (lambda *_: self.fixture_exe)),
            patch.object(runner.subprocess, "Popen", side_effect=launch or self._popen),
            patch.object(runner.shutdown_manager, "register_process", side_effect=register or self._register),
            patch.object(runner.shutdown_manager, "unregister_process", side_effect=self._unregister),
        ):
            generated = runner.run_fping_v5_json(
                target="192.0.2.1", count_json=None, stop_event=self.stop,
                process_started_event=self.started, process_observer=observer or self._observe,
                persist_output=sink or stop_after_sink, parse_output=False,
            )
            self.assertEqual(self.events, [])
            return list(generated)

    def test_registered_original_child_is_observed_before_read_and_drained_before_unregister(self):
        self.assertEqual(self.run_fixture(), [])
        self.assertEqual(self.events, ["spawn", "register", "observe", "read", "persist", "terminate", "unregister"])
        self.assertTrue(self.process.stdout.closed)

    def test_stop_during_tool_resolution_prevents_native_attempt(self):
        def resolve(*_):
            self.stop.set()
            return self.fixture_exe

        self.assertEqual(self.run_fixture(resolve=resolve), [])
        self.assertEqual(self.events, [])
        self.assertFalse(self.started.is_set())

    def test_spawn_exception_is_not_successful_no_spawn_or_registration(self):
        failure = OSError("launch outcome unknown")

        def launch(*args, **kwargs):
            self.events.append("attempt")
            raise failure

        with self.assertRaises(OSError) as caught:
            self.run_fixture(launch=launch)
        self.assertIs(caught.exception, failure)
        self.assertEqual(self.events, ["attempt"])
        self.assertFalse(self.started.is_set())

    def test_register_and_observer_failure_still_drain_the_same_child_before_reading(self):
        def fail(*args, **kwargs):
            raise OSError("fixture callback failure")

        for callback, expected in (
            ("register", ["spawn", "terminate", "unregister"]),
            ("observer", ["spawn", "register", "terminate", "unregister"]),
        ):
            with self.subTest(callback=callback):
                self.events.clear()
                self.process = _Process(self.events)
                self.addCleanup(self.process.stdout.close)
                self.started.clear()
                with self.assertRaisesRegex(OSError, "callback failure"):
                    self.run_fixture(**{callback: fail})
                self.assertEqual(self.events, expected)
                self.assertTrue(self.process.stdout.closed)

    def test_unconfirmed_exit_never_unregisters_child_and_reports_exact_failure(self):
        self.process.fail_stop = True

        def reject(_):
            raise OSError("sink unavailable")

        with self.assertRaises(runner.FpingProcessExitUnconfirmed):
            self.run_fixture(sink=reject)
        self.assertEqual(self.events, ["spawn", "register", "observe", "read", "terminate"])
        self.assertTrue(self.process.stdout.closed)
        self.assertFalse(self.process.exited)

class TestProductionHeartbeatFpingStopGate(TestCase):
    def setUp(self):
        self.stop_at_boundary = Event()
        self.release_boundary = Event()
        self.addCleanup(self.release_boundary.set)
        self.pins_closed = Event()
        self.durable_closed = Event()
        self.durable = native.NativeHeartbeatDurable.__new__(native.NativeHeartbeatDurable)
        self.durable.approval = SimpleNamespace(window_ms=30_000)
        self.durable.admit = lambda *_: None
        self.durable.persist_raw_fact = lambda *_: None
        self.durable.close_after_confirmed_exit = self.durable_closed.set
        for mock in (
            patch.object(desktop, "runtime_mode", return_value=RuntimeMode.DESKTOP),
            patch.object(runner.shutdown_manager, "register_process"),
            patch.object(runner.shutdown_manager, "unregister_process"),
            patch.object(native, "_pin_tools", side_effect=self.pin_tools),
        ):
            mock.start()
            self.addCleanup(mock.stop)

    def pin_tools(self, held):
        held.callback(self.pins_closed.set)
        return Path("fixture.exe")

    def make_owner(self, wrapped):
        approval = desktop.TrustedIntegerHeartbeatDesktopApproval(1, 2, "192.0.2.1", 100, 100, self.durable)
        owner = desktop.IntegerHeartbeatDesktopRuntime(approval, runner=wrapped, process_budget=desktop.ProcessBudget(1))
        self.addCleanup(self.cleanup_owner, owner)
        return owner

    def cleanup_owner(self, owner):
        self.release_boundary.set()
        owner.stop(timeout=2)

    def wait_boundary(self):
        self.stop_at_boundary.set()
        if not self.release_boundary.wait(2):
            raise TimeoutError("fixture did not release native boundary")

    def test_stop_first_forecloses_the_claim_without_calling_popen(self):
        owner = self.make_owner(desktop.LaunchScopedHeartbeatRunner(native._bounded_runner))

        def resolve(*_):
            self.wait_boundary()
            return SimpleNamespace(fping_path=Path("fixture.exe"))

        with (
            patch.object(runner, "resolve_fping_v5_paths", side_effect=resolve),
            patch.object(runner.subprocess, "Popen", side_effect=AssertionError("post-stop launch")) as spawn,
        ):
            owner.start()
            try:
                self.assertTrue(self.stop_at_boundary.wait(2))
                self.assertFalse(owner.stop(timeout=0))
                self.assertEqual(owner._launch_scope.launch_observation(), (False, None))
            finally:
                self.release_boundary.set()
            self.assertTrue(owner.stop(timeout=2))
            spawn.assert_not_called()
        self.assertTrue(self.pins_closed.is_set())
        self.assertTrue(self.durable_closed.is_set())

    def test_claim_first_stays_pending_and_then_drains_original_child(self):
        owner = self.make_owner(desktop.LaunchScopedHeartbeatRunner(native._bounded_runner))
        child = _Process([])

        def spawn(*_, **__):
            self.wait_boundary()
            return child

        with (
            patch.object(runner, "resolve_fping_v5_paths", return_value=SimpleNamespace(fping_path=Path("fixture.exe"))),
            patch.object(runner.subprocess, "Popen", side_effect=spawn),
        ):
            owner.start()
            try:
                self.assertTrue(self.stop_at_boundary.wait(2))
                self.assertFalse(owner.stop(timeout=0))
                self.assertFalse(owner.release_after_confirmed_exit())
                self.assertEqual(owner._launch_scope.launch_observation(), (True, None))
                self.assertFalse(self.pins_closed.is_set())
                self.assertFalse(self.durable_closed.is_set())
            finally:
                self.release_boundary.set()
            self.assertTrue(owner.stop(timeout=2))
        self.assertEqual(owner._launch_scope.launch_observation(), (True, child))
        self.assertTrue(child.exited)
        self.assertTrue(self.pins_closed.is_set())
        self.assertTrue(self.durable_closed.is_set())

    def test_production_wrapper_releases_preclaim_failures_without_masking_original_error(self):
        for boundary in ("resolve_fping_v5_paths", "_open_text"):
            with self.subTest(boundary=boundary):
                self.pins_closed.clear()
                self.durable_closed.clear()
                owner = self.make_owner(desktop.LaunchScopedHeartbeatRunner(native._bounded_runner))
                failure = OSError(f"preclaim {boundary} failed")
                fixture_exe = SimpleNamespace(fping_path=Path("fixture.exe"))
                with (
                    patch.object(runner, "resolve_fping_v5_paths", return_value=fixture_exe),
                    patch.object(runner, boundary, side_effect=failure),
                    patch.object(runner.subprocess, "Popen", side_effect=AssertionError("preclaim failure launched")) as spawn,
                ):
                    owner.start()
                    owner._thread.join(2)
                    self.assertFalse(owner._thread.is_alive())
                    spawn.assert_not_called()
                self.assertEqual(owner.state, "FAILED")
                self.assertIs(owner._error, failure)
                self.assertEqual(owner._launch_scope.launch_observation(), (False, None))
                self.assertTrue(owner.drained, "preclaim owner retained its budget")
                self.assertTrue(owner.stop(timeout=0))
                self.assertEqual(owner.state, "FAILED")
                self.assertTrue(self.pins_closed.is_set())
                self.assertTrue(self.durable_closed.is_set())

    def test_popen_exception_after_claim_is_not_no_spawn(self):
        owner = self.make_owner(desktop.LaunchScopedHeartbeatRunner(native._bounded_runner))
        failure = OSError("native launch outcome unknown")
        with (
            patch.object(runner, "resolve_fping_v5_paths", return_value=SimpleNamespace(fping_path=Path("fixture.exe"))),
            patch.object(runner.subprocess, "Popen", side_effect=failure) as spawn,
        ):
            owner.start()
            owner._thread.join(2)
            spawn.assert_called_once()
        self.assertFalse(owner.stop(timeout=2))
        self.assertEqual(owner.state, "FAILED")
        self.assertFalse(owner.drained)
        self.assertIs(owner._error, failure)
        self.assertEqual(owner._launch_scope.launch_observation(), (True, None))
        self.assertFalse(self.pins_closed.is_set())
        self.assertFalse(self.durable_closed.is_set())

    def test_custom_four_argument_runner_keeps_exact_event_and_original_contract(self):
        seen = []

        def custom(approval, stop, observe, persist):
            seen.append((approval.run_id, type(stop), callable(observe), callable(persist)))

        owner = self.make_owner(custom)
        owner.start()
        self.assertTrue(owner.stop(timeout=2))
        self.assertEqual(seen, [(2, Event, True, True)])
        self.assertIsNone(owner._launch_scope)
