"""Exercise the full fping generator with in-memory process/stream doubles."""

import io
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from netconsole.core.ping import fping_v5_runner as runner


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
