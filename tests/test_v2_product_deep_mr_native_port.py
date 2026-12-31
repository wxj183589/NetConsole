"""Drive native source control flow with no real socket or child process."""

from inspect import getsourcelines
from pathlib import Path
from sys import gettrace, settrace
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from netconsole.application.rail_transit import v2_fit_ap_host_session as ssh
from netconsole.backend.v2_product_deep_mr_native_port import (
    ShortCommitFinding,
    probe_fixture_stop_before_native_attempt,
)
from netconsole.core.ping import fping_v5_runner as fping
from netconsole.core.runtime_mode import RuntimeMode


class _FixtureNativeBoundaryEntered(Exception):
    """The surrogate saw the irreversible attempt and stopped before I/O."""


def _pause_at_source_line(function, prefix, pause, action):
    lines, first = getsourcelines(function)
    offsets = [offset for offset, line in enumerate(lines) if line.lstrip().startswith(prefix)]
    if len(offsets) != 1:
        raise AssertionError(f"locate exactly one {prefix!r} in the pinned native function")
    target_line = first + offsets[0]
    paused = False

    def trace(frame, event, arg):
        nonlocal paused
        if frame.f_code is not function.__code__:
            return None
        # A multiline call can report its opening line more than once.
        if not paused and event == "line" and frame.f_lineno == target_line:
            paused = True
            pause()
        return trace

    previous = gettrace()
    try:
        settrace(trace)
        action()
    finally:
        settrace(previous)


class TestShortCommitNativePort(TestCase):
    def test_existing_fping_can_enter_popen_after_last_stop_check(self):
        def fixture(stop, pause, native_attempt):
            def fake_popen(*args, **kwargs):
                native_attempt()
                raise _FixtureNativeBoundaryEntered

            with (
                patch.object(fping, "resolve_fping_v5_paths", return_value=SimpleNamespace(fping_path=Path("fixture.exe"))),
                patch.object(fping.subprocess, "Popen", side_effect=fake_popen) as popen,
            ):
                with self.assertRaises(_FixtureNativeBoundaryEntered):
                    _pause_at_source_line(
                        fping.run_fping_v5_json, "process = subprocess.Popen(", pause,
                        lambda: list(fping.run_fping_v5_json(target="192.0.2.1", stop_event=stop)),
                    )
                popen.assert_called_once()

        self.assertIs(probe_fixture_stop_before_native_attempt(fixture), ShortCommitFinding.LATE_NATIVE_ATTEMPT)

    def test_existing_ssh_can_enter_socket_connect_after_preflight_stop(self):
        def fixture(stop, pause, native_attempt):
            def fake_connect(*args, **kwargs):
                native_attempt()
                raise _FixtureNativeBoundaryEntered

            with (
                patch.object(ssh.socket, "create_connection", side_effect=fake_connect) as connect,
                patch.object(ssh, "_close_socket", side_effect=AssertionError("no socket was opened")),
            ):
                # Normalized cancellation is not proof no connect was attempted.
                with self.assertRaises(InterruptedError):
                    _pause_at_source_line(
                        ssh._establish_target_ssh, "owned = socket.create_connection(", pause,
                        lambda: ssh._establish_target_ssh(
                            "192.0.2.1", 22, stop, {"conn_timeout": 1},
                            lambda **_: self.fail("no SSH fixture connector may run"), None,
                        ),
                    )
                connect.assert_called_once()

        self.assertIs(probe_fixture_stop_before_native_attempt(fixture), ShortCommitFinding.LATE_NATIVE_ATTEMPT)

    def test_quiet_fixture_is_not_certification_and_missing_boundary_is_rejected(self):
        def no_attempt(stop, pause, native_attempt):
            pause()
            self.assertTrue(stop.is_set())

        self.assertIs(
            probe_fixture_stop_before_native_attempt(no_attempt), ShortCommitFinding.NO_LATE_ATTEMPT_OBSERVED,
        )
        with self.assertRaisesRegex(RuntimeError, "did not reach"):
            probe_fixture_stop_before_native_attempt(lambda *_: None, wait_seconds=0.02)

    def test_non_test_mode_does_not_invoke_fixture(self):
        with (
            patch("netconsole.backend.v2_product_deep_mr_native_port.runtime_mode", return_value=RuntimeMode.DESKTOP),
            self.assertRaises(PermissionError),
        ):
            probe_fixture_stop_before_native_attempt(lambda *_: self.fail("not a TEST fixture"))
