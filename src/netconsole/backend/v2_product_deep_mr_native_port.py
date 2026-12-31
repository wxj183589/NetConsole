"""TEST-only falsification of a native stop/commit boundary, not a launch port.

One late native attempt disproves the proposed boundary. A quiet fixture does
not establish atomicity, production I/O timing, or drain.
"""

from collections.abc import Callable
from enum import StrEnum
from threading import Event, Thread

from netconsole.core.runtime_environment import runtime_mode
from netconsole.core.runtime_mode import RuntimeMode


class ShortCommitFinding(StrEnum):
    LATE_NATIVE_ATTEMPT = "LATE_NATIVE_ATTEMPT"
    NO_LATE_ATTEMPT_OBSERVED = "NO_LATE_ATTEMPT_OBSERVED"


def probe_fixture_stop_before_native_attempt(
    fixture: Callable[[Event, Callable[[], None], Callable[[], None]], None],
    *, wait_seconds: float = 2,
) -> ShortCommitFinding:
    """Stop a fixture paused at its last observed pre-native boundary.

    Call only with a fixture that replaces the actual native operation with
    an observation. Hooks run on the fixture worker. Missing coverage,
    timeout and unexpected fixture errors never count as a finding.
    """
    if runtime_mode() is not RuntimeMode.TEST:
        raise PermissionError("short-commit probe is for isolated TEST fixtures only")
    stop, at_boundary, resume = Event(), Event(), Event()
    attempted_after_stop = Event()
    errors: list[BaseException] = []

    def pause() -> None:
        if at_boundary.is_set():
            raise RuntimeError("fixture must visit a single pre-native boundary")
        at_boundary.set()
        if not resume.wait(wait_seconds):
            raise TimeoutError("fixture pre-native boundary was not released")

    def native_attempt() -> None:
        if not at_boundary.is_set():
            raise RuntimeError("native attempt did not follow the observed pre-native boundary")
        if stop.is_set():
            attempted_after_stop.set()

    def run() -> None:
        try:
            fixture(stop, pause, native_attempt)
        except BaseException as error:
            errors.append(error)

    worker = Thread(target=run, daemon=True)
    worker.start()
    try:
        covered = at_boundary.wait(wait_seconds)
        if covered:
            stop.set()
    finally:
        resume.set()
        worker.join(wait_seconds)
    if worker.is_alive():
        raise TimeoutError("native boundary fixture did not exit")
    if errors:
        raise errors[0]
    if not covered:
        raise RuntimeError("fixture did not reach the pre-native boundary")
    if attempted_after_stop.is_set():
        return ShortCommitFinding.LATE_NATIVE_ATTEMPT
    return ShortCommitFinding.NO_LATE_ATTEMPT_OBSERVED
