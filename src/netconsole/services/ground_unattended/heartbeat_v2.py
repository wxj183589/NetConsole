"""Explicit isolated capture port for real resident Heartbeat fping shards."""

from __future__ import annotations

import json
import os
from sqlite3 import Error as SQLiteError
import subprocess
import time
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import astuple, dataclass, field
from datetime import datetime
from hashlib import sha256
from pathlib import Path
from threading import Event, Lock, Thread, Timer
from uuid import UUID, uuid4

from netconsole.core.ping.fping_v5_runner import (
    FPING_OUTPUT_LIMIT, FpingProcessExitUnconfirmed, _stop_process, _watch_stop_event,
)
from netconsole.core.runtime_environment import app_root, is_packaged_runtime, repository_workspace_root, runtime_mode
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.shutdown_manager import shutdown_manager
from netconsole.core.test_storage import safe_path
from netconsole.core.v2_collection_engine import (
    Capture,
    CollectionEngine,
    CollectionMode,
    Limits,
    Received,
)
from netconsole.core.v2_heartbeat_shard_contract import (
    HeartbeatRoster, heartbeat_shard_descriptor, heartbeat_shard_source,
)
from netconsole.core.v2_identity_contract import CaptureFormat, ObservationKey, StreamKey, TargetRole
from netconsole.repositories.v2_integer_foundation import IntegerSite
from netconsole.repositories.v2_integer_heartbeat_test import (
    HeartbeatClaim, IntegerHeartbeatTestScope, finish_heartbeat_test_claim, publish_heartbeat_test_history,
    read_heartbeat_test_history, require_heartbeat_test_claim, require_heartbeat_test_history, reserve_heartbeat_test_claim,
    verify_heartbeat_test_running_history,
)
from netconsole.storage.v2_integer_heartbeat_test import (
    IntegerHeartbeatReplay, open_integer_heartbeat_test_raw, project_integer_heartbeat_test_facts,
    read_integer_heartbeat_test_raw, verify_heartbeat_test_running_raw,
)
from netconsole.storage.v2_collection_file_raw import FileReceiptSink
from netconsole.storage.v2_heartbeat_timing_witness import TIMED_HEARTBEAT_SELECTOR, commit_witness
from netconsole.storage.v2_syslog_test_segment import _require_test
from netconsole.storage.v2_windows_capture_probe import _Win32
from netconsole.storage.v2_windows_heartbeat_test_storage import open_private_windows_test_heartbeat


UNTIMED_HEARTBEAT_SELECTOR = "fping_combined_output"
HEARTBEAT_TEST_RECEIPTS = 4096
HEARTBEAT_TEST_PAYLOAD_BYTES = 16 * 1024 * 1024


HEARTBEAT_RAW_INCOMPLETE = "HEARTBEAT_RAW_INCOMPLETE"

_WINDOWS_LOOPBACK_ROSTER = (("127.0.0.1", "synthetic-mr", "PRIMARY"),)
# Verified source-worktree Windows 5.5 build and its same-folder Cygwin runtime.
_WINDOWS_LOOPBACK_ARTIFACTS = {
    "fping.exe": (224763, "1d9758eb14e99123f5217020cbc19d8ecfd18a5a8afcd727e9b310c6edd53c1e"),
    "cygwin1.dll": (3167285, "d5562774ec1475bd1dab84c5249b273e60cc53e6aa968981414a4d6a3f8e2bfd"),
}


@contextmanager
def _pinned_windows_loopback_exe() -> Iterator[Path]:
    directory = app_root() / "resources" / "tools" / "windows-x64" / "fping"
    with ExitStack() as pins:
        native = _Win32()
        # Walk before probing descendants. No reparse traversal or replacement
        # of either executable or runtime between verification and child exit.
        anchor, *descendants = (*reversed(directory.parents), directory)
        handle, identity = native.open_checked(anchor, pins, directory=True)
        native._require_local_ntfs(anchor.anchor, handle)
        for parent in descendants:
            _, ancestor = native.open_checked(parent, pins, directory=True)
            if ancestor.volume != identity.volume:
                raise ValueError("isolated Heartbeat fping directory crosses a volume")
        for name, (length, digest) in _WINDOWS_LOOPBACK_ARTIFACTS.items():
            handle, file_id = native.open_checked(directory / name, pins, directory=False, snapshot_reader=True)
            if file_id.volume != identity.volume or native.snapshot_length(handle, length) != length:
                raise ValueError("isolated Heartbeat fping artifact identity mismatch")
            if sha256(native.read_snapshot(handle, length)).hexdigest() != digest:
                raise ValueError("isolated Heartbeat fping build identity mismatch")
        yield directory / "fping.exe"


def _require_windows_loopback_runner() -> None:
    if os.name != "nt" or runtime_mode() is not RuntimeMode.TEST or is_packaged_runtime():
        raise PermissionError("Windows source TEST only; no product capture authority")
    _require_test()


@dataclass(frozen=True, slots=True)
class _HeartbeatStopSignals:
    requested: Event
    expired: Event

    def is_set(self) -> bool:
        return self.requested.is_set() or self.expired.is_set()

    def check(self) -> None:
        if self.requested.is_set():
            raise HeartbeatLoopbackCancelled()
        if self.expired.is_set():
            raise HeartbeatRawDrainIncomplete()


def run_windows_test_heartbeat_loopback(
    persist: Callable[[bytes, str, int], None],
    *,
    stop_event: Event | None = None,
    process_observer: Callable[[subprocess.Popen], None] | None = None,
) -> None:
    """Run only the pinned native TEST loopback and yield exact bytes to an admitted sink.

    The caller owns scope admission, clocks/receipts, and sealing after success.
    Cancellation or unconfirmed exit cannot be mistaken for a drained capture.
    """
    requested = stop_event if stop_event is not None else Event()
    signals = _HeartbeatStopSignals(requested, Event())
    signals.check()
    _require_windows_loopback_runner()
    timeout_ms = 1000
    with _pinned_windows_loopback_exe() as executable:
        signals.check()
        process = subprocess.Popen(
            [str(executable), "-J", "-D", "-b", "64", "-c", "3", "-p", "150", "-t", str(timeout_ms), "127.0.0.1"],
            cwd=executable.parent,
            env={"SystemRoot": os.environ["SystemRoot"], "NETCONSOLE_FPING_HEARTBEAT": "1"},
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        done = Event()
        watchdog = Timer(12, signals.expired.set)
        watcher = Thread(target=_watch_stop_event, args=(process, signals, done), daemon=True)
        registered = None
        try:
            registered = shutdown_manager.register_process(process, "fping-test-loopback", kind="internal_tool",
                                                           shutdown_policy="terminate")
            if registered is None:
                raise HeartbeatLoopbackCancelled()
            if process_observer is not None:
                process_observer(process)
            signals.check()
            watcher.start()
            watchdog.start()
            if process.stdout is None:
                raise HeartbeatRawDrainIncomplete()
            while line := process.stdout.readline(FPING_OUTPUT_LIMIT + 1):
                signals.check()
                if len(line) > FPING_OUTPUT_LIMIT:
                    raise HeartbeatRawDrainIncomplete()
                stamp = datetime.now().astimezone().isoformat(timespec="milliseconds")
                persist(line, stamp, timeout_ms)
                signals.check()
            signals.check()
            try:
                return_code = process.wait(timeout=1)
            except subprocess.TimeoutExpired as exc:
                raise HeartbeatRawDrainIncomplete() from exc
            signals.check()
            if return_code != 0:
                raise HeartbeatRawDrainIncomplete()
        finally:
            done.set()
            watchdog.cancel()
            if watchdog.ident is not None:
                watchdog.join()
            try:
                if watcher.ident is not None:
                    watcher.join(timeout=4.5)
                if watcher.is_alive():
                    raise FpingProcessExitUnconfirmed("isolated Heartbeat stop is still in progress")
                try:
                    _stop_process(process)
                except Exception as exc:
                    if process.poll() is None:
                        raise FpingProcessExitUnconfirmed("isolated Heartbeat exit was not confirmed") from exc
                if process.poll() is None:
                    raise FpingProcessExitUnconfirmed("isolated Heartbeat exit was not confirmed")
                if registered is not None:
                    shutdown_manager.unregister_process(process)
            finally:
                if process.stdout is not None:
                    process.stdout.close()
        signals.check()


def capture_windows_test_heartbeat_loopback(
    root: Path, stream: StreamKey, *, site_alias: str, roster: HeartbeatRoster,
    stop_event: Event | None = None,
    process_observer: Callable[[subprocess.Popen], None] | None = None,
) -> int:
    """Capture a finite real TEST subprocess, not resident/default Heartbeat."""
    _require_windows_loopback_runner()
    if stop_event is not None and stop_event.is_set():
        raise HeartbeatLoopbackCancelled()
    if roster != _WINDOWS_LOOPBACK_ROSTER:
        raise ValueError("isolated Windows Heartbeat permits only its fixed synthetic loopback roster")
    # This pins the private NTFS handles and verifies the isolated data/root
    # configuration before any subprocess can start.
    with open_private_windows_test_heartbeat(root, stream, site_alias=site_alias, roster=roster) as segment:
        segment.require_empty()
        count = size = 0

        def persist(line: bytes, stamp: str, launch_timeout_ms: int) -> None:
            nonlocal count, size
            if count >= 128 or size + len(line) > 256 * 1024:
                raise ValueError("finite Heartbeat output exceeded its TEST budget")
            observed = Received(
                ObservationKey(stream, count + 1), TIMED_HEARTBEAT_SELECTOR, 1,
                Capture(line, CaptureFormat.PROCESS_OUTPUT_BYTES, TargetRole.UNKNOWN), time.time_ns(),
            )
            segment.confirm_timed(observed, stamp, launch_timeout_ms)
            count += 1
            size += len(line)

        run_windows_test_heartbeat_loopback(persist, stop_event=stop_event, process_observer=process_observer)
        if stop_event is not None and stop_event.is_set():
            raise HeartbeatLoopbackCancelled()
        if not count:
            raise HeartbeatRawDrainIncomplete()
        segment.seal(count)
        return count


def capture_windows_test_integer_heartbeat(
    site: IntegerSite,
    scope: IntegerHeartbeatTestScope,
    *,
    stop_event: Event | None = None,
    process_observer: Callable[[subprocess.Popen], None] | None = None,
) -> IntegerHeartbeatReplay:
    """One explicitly admitted integer TEST task; Raw and History before completion."""
    _require_windows_loopback_runner()

    def check_stop() -> None:
        if stop_event is not None and stop_event.is_set():
            raise HeartbeatLoopbackCancelled()

    check_stop()
    require_heartbeat_test_claim(site, scope, HeartbeatClaim.ADMITTED, current_target=True)
    require_heartbeat_test_history(site)
    reserve_heartbeat_test_claim(site, scope)
    try:
        check_stop()
        with open_integer_heartbeat_test_raw(site, scope) as writer:
            require_heartbeat_test_claim(site, scope, HeartbeatClaim.RUNNING, current_target=True)
            check_stop()
            run_windows_test_heartbeat_loopback(
                writer.persist, stop_event=stop_event, process_observer=process_observer,
            )
            check_stop()
            writer.seal()
        replay = verify_heartbeat_test_running_raw(site, scope)
        facts = project_integer_heartbeat_test_facts(replay)
        check_stop()
        publish_heartbeat_test_history(site, scope, facts)
        check_stop()
        # Reopen both closed stores before committing the terminal Tasks marker.
        # The stores are separate; public reads must still independently verify both.
        if verify_heartbeat_test_running_raw(site, scope) != replay:
            raise ValueError("Closed Heartbeat Raw changed before completion")
        verify_heartbeat_test_running_history(site, scope, facts)
        check_stop()
        finish_heartbeat_test_claim(site, scope, HeartbeatClaim.COMPLETED)
        return replay
    except BaseException as error:
        state = HeartbeatClaim.CANCELLED if isinstance(error, HeartbeatLoopbackCancelled) else HeartbeatClaim.FAILED
        try:
            finish_heartbeat_test_claim(site, scope, state)
        except (OSError, RuntimeError, ValueError, SQLiteError) as failure:
            error.add_note(f"Heartbeat TEST terminal write unconfirmed: {type(failure).__name__}")
        raise


@dataclass(frozen=True, slots=True)
class IntegerHeartbeatTerminalWitness:
    """Derived evidence of one verified closed run, never start authority."""

    closed_raw_sha256: str
    ordered_evidence_sha256: str
    sealed_receipts: int
    published_facts: int
    published_through_receipt: int


@dataclass(frozen=True, slots=True)
class VerifiedIntegerHeartbeatHistory:
    witness: IntegerHeartbeatTerminalWitness
    facts: tuple[tuple, ...]


def _verified_closed_integer_heartbeat(site, scope) -> tuple[IntegerHeartbeatReplay, tuple[tuple, ...]]:
    replay = read_integer_heartbeat_test_raw(site, scope)
    facts = read_heartbeat_test_history(site, scope)
    if facts != project_integer_heartbeat_test_facts(replay):
        raise ValueError("Heartbeat History Facts do not match verified Raw receipts")
    return replay, facts


def read_verified_integer_heartbeat_test_facts(site, scope) -> tuple[tuple, ...]:
    """Read only completed scope-matching History that still proves its closed Raw."""
    return _verified_closed_integer_heartbeat(site, scope)[1]


def read_verified_integer_heartbeat_test_history(site, scope) -> VerifiedIntegerHeartbeatHistory:
    """Reconstruct stable, scope-bound watermarks from closed durable evidence."""
    replay, facts = _verified_closed_integer_heartbeat(site, scope)
    raw_sha = sha256(replay.raw).hexdigest()
    envelope = (
        "netconsole.heartbeat.closed_history.v1",
        astuple(replay.scope),
        raw_sha,
        tuple(astuple(receipt) for receipt in replay.receipts),
        facts,
    )
    encoded = json.dumps(envelope, ensure_ascii=True, allow_nan=False, separators=(",", ":")).encode("ascii")
    return VerifiedIntegerHeartbeatHistory(
        witness=IntegerHeartbeatTerminalWitness(
            closed_raw_sha256=raw_sha,
            ordered_evidence_sha256=sha256(encoded).hexdigest(),
            sealed_receipts=len(replay.receipts),
            published_facts=len(facts),
            published_through_receipt=facts[-1][0],
        ),
        facts=facts,
    )


class HeartbeatRawDrainIncomplete(RuntimeError):
    """A finished shard has no confirmed complete Raw generation."""

    def __init__(self) -> None:
        super().__init__(HEARTBEAT_RAW_INCOMPLETE)


class HeartbeatLoopbackCancelled(HeartbeatRawDrainIncomplete):
    """The explicit TEST owner stopped before the bounded capture was confirmed."""


@dataclass(slots=True)
class _TestBudget:
    lock: Lock = field(default_factory=Lock)
    streams: int = 0
    records: int = 0
    payload_bytes: int = 0


@dataclass(frozen=True, slots=True)
class HeartbeatOutputBinding:
    persist: Callable[[bytes], None] | None
    seal: Callable[[], None]
    persist_timed: Callable[[bytes, str, int], None] | None = None


@dataclass(frozen=True, slots=True)
class HeartbeatV2Output:
    site_alias: str
    site_uuid: str
    capture_root: Path
    mode: CollectionMode = CollectionMode.STANDARD
    _budget: _TestBudget = field(default_factory=_TestBudget, init=False, repr=False)
    engine: CollectionEngine = field(
        default_factory=lambda: CollectionEngine(
            Limits(concurrent=4, max_response_bytes=FPING_OUTPUT_LIMIT, max_steps=1),
        )
    )

    timed_witness: bool = field(default=False, kw_only=True)

    def __post_init__(self) -> None:
        if type(self.timed_witness) is not bool or self.timed_witness and self.mode is not CollectionMode.COLLECT_ONLY:
            raise ValueError("timed Heartbeat evidence requires explicit COLLECT_ONLY")
        if type(self.mode) is not CollectionMode or self.mode not in (
            CollectionMode.STANDARD,
            CollectionMode.COLLECT_ONLY,
        ):
            raise ValueError(
                "resident Heartbeat accepts STANDARD or COLLECT_ONLY, not OFFLINE_REPLAY"
            )
        if (
            not self.site_alias
            or str(UUID(self.site_uuid)) != self.site_uuid
            or not UUID(self.site_uuid).int
        ):
            raise ValueError("explicit adopted Heartbeat site mapping required")

    def guard(self, site: str, active_dir: Path, db_path: Path) -> None:
        base = safe_path(
            repository_workspace_root() / "test-data" / "NetConsole" / "_runs"
        )
        active = os.environ.get("NETCONSOLE_DATA_ROOT", "")
        if (
            os.name != "posix"
            or runtime_mode() is not RuntimeMode.TEST
            or os.environ.get("NETCONSOLE_ALLOW_PRODUCTION_WRITE") != "0"
            or site != self.site_alias
            or not active
            or not Path(active).is_absolute()
        ):
            raise PermissionError(
                "Heartbeat capture requires explicit site-bound POSIX TEST configuration"
            )
        active_root = safe_path(Path(active))
        journal_root = safe_path(self.capture_root)
        if (
            not active_root.is_relative_to(base)
            or len(active_root.relative_to(base).parts) < 3
            or not safe_path(active_dir).is_relative_to(active_root)
            or not safe_path(db_path).is_relative_to(active_root)
            or journal_root != self.capture_root
            or not journal_root.is_relative_to(base)
            or len(journal_root.relative_to(base).parts) != 3
            or journal_root.name != "v2-capture"
            or journal_root.is_relative_to(active_root)
            or active_root.is_relative_to(journal_root)
        ):
            raise PermissionError(
                "Heartbeat requires independent isolated TEST data and capture roots"
            )

    def bind(
        self, *, site: str, session: str, generation: str, roster: HeartbeatRoster
    ) -> HeartbeatOutputBinding:
        if site != self.site_alias:
            raise PermissionError("Heartbeat site mismatch")
        if not roster or any(
            not target or not mr or role not in {"PRIMARY", "BACKUP", "UNKNOWN"}
            for target, mr, role in roster
        ):
            raise ValueError("Heartbeat requires an explicit shard roster")
        with self._budget.lock:
            if self._budget.streams >= 64:
                raise RuntimeError("isolated Heartbeat capture stream budget exhausted")
            self._budget.streams += 1
        stream = StreamKey(self.site_uuid, heartbeat_shard_source(self.site_uuid, roster, timed=self.timed_witness),
                           session, generation)
        sink = FileReceiptSink(self.capture_root, stream)
        sink.register_source_descriptor(heartbeat_shard_descriptor(site, self.mode, roster, timed=self.timed_witness))
        sequence = 0
        accepted_record = Event()

        def capture(line: bytes, *, stamp: str | None = None, timeout_ms: int | None = None) -> None:
            nonlocal sequence
            with self._budget.lock:
                if (
                    self._budget.records >= HEARTBEAT_TEST_RECEIPTS
                    or self._budget.payload_bytes + len(line) > HEARTBEAT_TEST_PAYLOAD_BYTES
                ):
                    raise RuntimeError(
                        "isolated Heartbeat capture record budget exhausted"
                    )
                self._budget.records += 1
                self._budget.payload_bytes += len(line)
            # A record may be diagnostic, invalid text or any member of this shard.
            # It is not honest to claim a particular MR address role before parsing.
            def persist_received(item: Received):
                receipt = sink.commit(item)
                if self.timed_witness:
                    commit_witness(sink, item, receipt, stamp, timeout_ms)
                return receipt

            progress = self.engine.execute(
                CollectionMode.COLLECT_ONLY,
                stream=stream,
                stop=accepted_record,
                timeout_s=60,
                selectors=((TIMED_HEARTBEAT_SELECTOR if self.timed_witness else UNTIMED_HEARTBEAT_SELECTOR),),
                first_sequence=sequence + 1,
                acquire=lambda *_: Capture(
                    line, CaptureFormat.PROCESS_OUTPUT_BYTES, TargetRole.UNKNOWN
                ),
                persist=persist_received if self.timed_witness else sink.commit,
            )
            if (
                progress.persisted != 1
                or progress.failed
                or progress.last_issue is not None
            ):
                raise RuntimeError(
                    f"Heartbeat raw receipt unconfirmed: {progress.last_issue}"
                )
            sequence += 1

        def seal() -> None:
            sink.seal(first_sequence=1, confirmed_count=sequence)

        if self.timed_witness:
            return HeartbeatOutputBinding(None, seal, lambda line, stamp, timeout: capture(line, stamp=stamp, timeout_ms=timeout))
        return HeartbeatOutputBinding(capture, seal)


def capture_generation() -> str:
    return str(uuid4())
