from __future__ import annotations

import time
from dataclasses import dataclass, field
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from queue import Queue
from threading import Event, Lock, Thread
from typing import Callable, Protocol

from netconsole.models.online_mr_models import (
    CONFIG_COLLECT_COMMANDS,
    EVENT_COMMAND_FAILED,
    EVENT_RECONNECT,
    INIT_COMMANDS,
    TERMINAL_MONITOR_INIT_COMMANDS,
    STATE_COLLECTING,
    STATE_CONNECTING,
    STATE_FAILED,
    STATE_FORCED_STOPPED,
    STATE_INITIALIZING,
    STATE_RECONNECTING,
    STATE_STOPPED,
    STATE_STOPPING,
    TASK_AP_RADIO_STATISTICS,
    TASK_CHANNEL_BUSY,
    TASK_CONFIG_COLLECT,
    TASK_COMMANDS,
    TASK_INTERFACE_RATE,
    TASK_MESH_LINK,
    TASK_SWITCH_HISTORY,
    TASK_WIRELESS_STATUS,
    repeat_command_group,
    OnlineMrConnection,
    OnlineMrConnectionConfig,
    OnlineMrSessionMeta,
    OnlineMrSnapshot,
    OnlineMrStats,
)
from netconsole.core.v2_collection_engine import CollectionIssue
from netconsole.core.v2_identity_contract import TargetRole
from netconsole.services.online_mr.v2_mesh_stream import MrChannelBusyStreamCapture, MrMeshStreamCapture
from netconsole.services.online_mr.v2_switch_history import MrSwitchHistoryCapture, MrV2CaptureBlocked
from netconsole.services.online_mr_parser import parse_channel_busy_text, parse_mesh_link_text, summarize_active
from netconsole.services.online_mr.collection_commands import (
    NORMAL_DISPLAY_PREPARE_COMMANDS,
    PROBE_STREAM_PREPARE_COMMANDS as PROBE_STREAM_PREPARE_COMMANDS,
    stream_prepare_commands,
)
from netconsole.services.online_mr_session_store import OnlineMrSession, OnlineMrSessionStore
from netconsole.services import netmiko_connection
from netconsole.services.netmiko_connection import (
    ConnectionTarget,
    H3C_DEFAULT_ENCODING,
    build_netmiko_params,
    normalize_command_output,
)
from netconsole.core.mr_collect.scheduler import MRClientScheduler
from netconsole.services.online_mr.core.event_model import (
    EVENT_BUSY_SAMPLE,
    EVENT_INTERFACE_SAMPLE,
    EVENT_MESH_SAMPLE,
    EVENT_RAW_LINE,
    EVENT_STATS_SAMPLE,
    OnlineMrEvent,
)
from netconsole.services.online_mr.core.realtime_cache import OnlineMrRealtimeCache, OnlineMrRawEvent
from netconsole.services.ssh_tunnel import TunnelManager, TunnelSession


class ConnectionFactory(Protocol):
    def __call__(self, config: OnlineMrConnectionConfig) -> OnlineMrConnection:
        ...


class OnlineMrConnectionError(RuntimeError):
    pass


def _is_mesh_config(config: OnlineMrConnectionConfig) -> bool:
    return str(config.safe_mr_name or "").strip().casefold() == "ac-mesh-link"


STREAM_PREPARE_COMMANDS: tuple[str, ...] = NORMAL_DISPLAY_PREPARE_COMMANDS
PREPARE_FAILURE_MARKERS: tuple[str, ...] = (
    "% unrecognized command",
    "% incomplete command",
    "permission denied",
    "error:",
)
MAX_MESH_STREAM_BUFFER_LINES = 80
MAX_MESH_STREAM_BUFFER_BYTES = 16 * 1024


class NetmikoShellConnection(OnlineMrConnection):
    def __init__(self, config: OnlineMrConnectionConfig) -> None:
        self.connection = None
        self._tunnel_session: TunnelSession | None = None
        last_error: Exception | None = None
        for target in self._targets_from_config(config):
            try:
                prepared = self._prepare_target(target)
                with netmiko_connection.ssh_connection_context(
                    "mesh" if _is_mesh_config(config) else "online_mr",
                    "collect",
                    device_uuid=str(config.mr_id or config.device_id or ""),
                    site_id=str(config.site or ""),
                    paths=getattr(config, "paths", None),
                ):
                    self.connection = netmiko_connection.ConnectHandler(
                        **build_netmiko_params(prepared)
                    )
                config.connection_method = prepared.method
                self.target_protocol = str(target.protocol).casefold()
                # Successful target, not config.host or the first attempted route.
                # Use the original target: tunnel preparation may rewrite host/port.
                self.target_role = {
                    "primary": TargetRole.PRIMARY, "backup": TargetRole.BACKUP,
                }.get(str(target.target_role or "").lower(), TargetRole.UNKNOWN)
                return
            except Exception as exc:
                last_error = exc
                self._close_tunnel()
        raise OnlineMrConnectionError(str(last_error) if last_error else "all connection attempts failed")

    def send_command(self, command: str, timeout: int) -> str:
        return normalize_command_output(self._receive_command(command, timeout))

    def receive_decoded_command(self, command: str, timeout: int) -> str:
        """Adapter text before legacy cleanup; neither SSH wire bytes nor packets."""
        value = self._receive_command(command, timeout)
        if type(value) is not str:
            raise MrV2CaptureBlocked("MR adapter did not return decoded text")
        return value

    def _receive_command(self, command: str, timeout: int) -> object:
        if self.connection is None:
            raise OnlineMrConnectionError("connection is closed")
        try:
            output = self.connection.send_command_timing(
                command,
                read_timeout=timeout,
                strip_prompt=False,
                strip_command=False,
            )
        except Exception as exc:
            if getattr(self.connection, "_netconsole_ssh_mode", "") == "jump":
                from netconsole.services.site_ssh_relay import SiteSSHRelayError

                raise SiteSSHRelayError(
                    "TARGET_COMMAND_FAILED",
                    "目标设备 SSH 命令执行失败",
                ) from exc
            raise
        return output

    def is_alive(self) -> bool:
        if self.connection is None:
            return False
        checker = getattr(self.connection, "is_alive", None)
        if not callable(checker):
            return True
        value = checker()
        if isinstance(value, dict):
            return bool(value.get("is_alive"))
        return bool(value)

    def run_repeat_stream(
        self,
        commands: tuple[str, ...],
        raw_path: Path,
        stop_event: Event,
        timeout: int,
        line_callback: Callable[[datetime, str], None] | None = None,
        persisted_line_callback: Callable[[datetime, str, int, int], None]
        | None = None,
        *,
        raw_fragment_callback: Callable[[object], None] | None = None,
    ) -> None:
        if self.connection is None:
            raise OnlineMrConnectionError("connection is closed")
        writer = getattr(self.connection, "write_channel", None)
        reader = getattr(self.connection, "read_channel", None)
        if not callable(writer) or not callable(reader):
            raise OnlineMrConnectionError("interactive shell is unavailable")
        raw_path.parent.mkdir(parents=True, exist_ok=True)
        write_queue: Queue[
            tuple[str, Callable[[int, int], None] | None] | None
        ] = Queue(maxsize=64 if raw_fragment_callback is not None else 20000)
        writer_error: list[Exception] = []

        def write_loop() -> None:
            try:
                with raw_path.open("a", encoding="utf-8") as file:
                    while True:
                        item = write_queue.get()
                        if item is None:
                            break
                        text, on_persisted = item
                        if on_persisted is not None:
                            file.flush()
                        offset_start = raw_path.stat().st_size
                        file.write(text)
                        if on_persisted is not None or write_queue.empty():
                            file.flush()
                        if on_persisted is not None:
                            on_persisted(offset_start, raw_path.stat().st_size)
                    file.flush()
            except Exception as exc:
                writer_error.append(exc)

        writer_thread = Thread(target=write_loop, name="online-mr-raw-writer", daemon=True)
        writer_thread.start()

        def enqueue(
            text: str,
            on_persisted: Callable[[int, int], None] | None = None,
        ) -> None:
            try:
                write_queue.put_nowait((text, on_persisted))
            except Exception:
                if raw_fragment_callback is not None:
                    raise MrV2CaptureBlocked("MR V2 repeat legacy analysis queue saturated")
                # Leave the legacy unguarded archival policy unchanged.
                pass

        try:
            enqueue(f"{datetime.now():%Y-%m-%d %H:%M:%S} [collector=repeat] START commands:\n")
            for command in commands:
                if raw_fragment_callback is not None and stop_event.is_set():
                    break
                enqueue(f"{command}\n")
                writer(f"{command}\n")
                time.sleep(0.05)
            idle_started = time.monotonic()
            while not stop_event.is_set():
                chunk = reader()
                if raw_fragment_callback is not None and type(chunk) is not str:
                    raise MrV2CaptureBlocked("MR V2 repeat adapter did not return decoded text")
                if chunk:
                    if raw_fragment_callback is not None:
                        raw_fragment_callback(chunk)
                    idle_started = time.monotonic()
                    stamp_dt = datetime.now()
                    stamp = stamp_dt.isoformat(sep=" ", timespec="milliseconds")
                    for line in normalize_command_output(chunk).splitlines():
                        if line_callback is not None:
                            line_callback(stamp_dt, line)
                        on_persisted = (
                            (
                                lambda start, end, *, value=line, observed_at=stamp_dt: persisted_line_callback(
                                    observed_at,
                                    value,
                                    start,
                                    end,
                                )
                            )
                            if persisted_line_callback is not None
                            else None
                        )
                        enqueue(
                            f"{stamp} [collector=repeat] RX {line}\n",
                            on_persisted,
                        )
                    continue
                if time.monotonic() - idle_started > max(3, timeout):
                    enqueue(f"{datetime.now():%Y-%m-%d %H:%M:%S} [collector=repeat] WARNING no output for {timeout}s\n")
                    idle_started = time.monotonic()
                time.sleep(0.05)
            try:
                writer("\x03")
                enqueue(f"{datetime.now():%Y-%m-%d %H:%M:%S} [collector=repeat] STOP Ctrl+C sent\n")
            except Exception as exc:
                if raw_fragment_callback is not None:
                    raise MrV2CaptureBlocked("MR V2 repeat stop write unavailable") from exc
        finally:
            try:
                write_queue.put(None, timeout=1)
            except Exception:
                pass
            writer_thread.join(timeout=3)
        if raw_fragment_callback is not None and (writer_error or writer_thread.is_alive()):
            raise MrV2CaptureBlocked("MR V2 repeat legacy analysis did not drain")

    def run_terminal_monitor_stream(
        self,
        commands: tuple[str, ...],
        stop_event: Event,
        timeout: int,
        line_callback: Callable[[str], None] | None = None,
    ) -> None:
        if self.connection is None:
            raise OnlineMrConnectionError("connection is closed")
        writer = getattr(self.connection, "write_channel", None)
        reader = getattr(self.connection, "read_channel", None)
        if not callable(writer) or not callable(reader):
            raise OnlineMrConnectionError("interactive shell is unavailable")
        for command in commands:
            writer(f"{command}\n")
            time.sleep(0.05)
        idle_started = time.monotonic()
        while not stop_event.is_set():
            chunk = reader()
            if chunk:
                idle_started = time.monotonic()
                if line_callback is not None:
                    line_callback(normalize_command_output(chunk))
                continue
            if time.monotonic() - idle_started > max(3, timeout):
                idle_started = time.monotonic()
            time.sleep(0.05)

    def close(self) -> None:
        if self.connection is not None:
            self.connection.disconnect()
            self.connection = None
        self._close_tunnel()

    def _targets_from_config(self, config: OnlineMrConnectionConfig) -> tuple[ConnectionTarget, ...]:
        if config.connection_targets:
            return tuple(target for target in config.connection_targets if isinstance(target, ConnectionTarget))
        device_type = "hp_comware_telnet" if config.protocol.lower() == "telnet" else "hp_comware"
        return (
            ConnectionTarget(
                protocol=config.protocol,
                device_type=device_type,
                host=config.host,
                port=int(config.port),
                username=config.username,
                password=config.password,
                encoding=H3C_DEFAULT_ENCODING,
                method="primary_direct",
            ),
        )

    def _prepare_target(self, target: ConnectionTarget) -> ConnectionTarget:
        if not target.via_tunnel:
            return target
        if target.tunnel is None:
            raise OnlineMrConnectionError("Tunnel target is missing tunnel profile")
        self._tunnel_session = TunnelManager().open_tunnel(target.tunnel, target.host, target.port)  # type: ignore[arg-type]
        return ConnectionTarget(
            protocol=target.protocol,
            device_type=target.device_type,
            host=self._tunnel_session.local_host,
            port=self._tunnel_session.local_port,
            username=target.username,
            password=target.password,
            encoding=target.encoding,
            method=target.method,
            via_tunnel=True,
            tunnel=target.tunnel,
        )

    def _close_tunnel(self) -> None:
        if self._tunnel_session is not None:
            self._tunnel_session.close()
            self._tunnel_session = None


@dataclass
class OnlineMrScheduler:
    intervals: dict[str, int]
    next_due: dict[str, float] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.next_due:
            now = time.monotonic()
            self.next_due = {task: now for task in self.intervals}

    def due_tasks(self, now: float) -> list[str]:
        return [task for task in self.intervals if now >= self.next_due.get(task, 0.0)]

    def mark_ran(self, task: str, now: float) -> None:
        previous = self.next_due.get(task, now)
        interval = float(self.intervals[task])
        next_due = previous + interval
        if next_due <= now:
            next_due = now + interval
        self.next_due[task] = next_due


class OnlineMrCollector:
    def __init__(
        self,
        config: OnlineMrConnectionConfig,
        store: OnlineMrSessionStore,
        connection_factory: ConnectionFactory | None = None,
        realtime_cache: OnlineMrRealtimeCache | None = None,
        clock: Callable[[], float] | None = None,
        sleeper: Callable[[float], None] | None = None,
        session_created_callback: Callable[[OnlineMrSessionMeta], None] | None = None,
        v2_switch_history: MrSwitchHistoryCapture | None = None,
        v2_mesh_stream: MrMeshStreamCapture | None = None,
        v2_channel_busy_stream: MrChannelBusyStreamCapture | None = None,
    ) -> None:
        self.config = config
        self.store = store
        self.connection_factory = connection_factory or (lambda cfg: NetmikoShellConnection(cfg))
        self.realtime_cache = realtime_cache
        self.clock = clock or time.monotonic
        self.sleeper = sleeper or time.sleep
        self.session_created_callback = session_created_callback
        if v2_switch_history is not None and type(v2_switch_history) is not MrSwitchHistoryCapture:
            raise ValueError("expected a TEST-scoped switch-history binding")
        self.v2_switch_history = v2_switch_history
        if v2_mesh_stream is not None and type(v2_mesh_stream) is not MrMeshStreamCapture:
            raise ValueError("expected a TEST-scoped vehicle MESH binding")
        if v2_channel_busy_stream is not None and type(v2_channel_busy_stream) is not MrChannelBusyStreamCapture:
            raise ValueError("expected a TEST-scoped Channel Busy binding")
        if v2_mesh_stream is not None and v2_channel_busy_stream is not None:
            raise ValueError("run the two native MR repeat lanes independently")
        self._repeat_v2 = v2_mesh_stream or v2_channel_busy_stream
        self._repeat_v2_failed = Event()
        self._repeat_v2_drained = Event()
        self._repeat_v2_forced = Event()
        self._repeat_v2_terminal_lock = Lock()
        self._repeat_v2_thread: Thread | None = None
        self.session: OnlineMrSession | None = None
        self.connection: OnlineMrConnection | None = None
        self.stats = OnlineMrStats()
        enabled_intervals = {
            task: interval
            for task, interval in config.intervals.as_dict().items()
            if task in config.tasks.enabled_tasks()
        }
        self.scheduler = MRClientScheduler.from_intervals(enabled_intervals, clock=self.clock)
        self.cancelled = False
        self.status = "CREATED"
        self.started_monotonic = self.clock()
        self.latest_snapshot: OnlineMrSnapshot | None = None
        self._stream_event_callback: Callable[[OnlineMrEvent], None] | None = None
        self._uses_default_connection_factory = connection_factory is None
        self._stream_stop = Event()
        self._stream_threads: list[Thread] = []
        self._stream_connections: list[OnlineMrConnection] = []
        self._collector_output_queue: Queue[tuple[datetime | None, str] | None] = Queue(maxsize=20000)
        self._collector_output_writer_thread: Thread | None = None
        self._device_terminal_queue: Queue[str | None] = Queue(maxsize=20000)
        self._device_terminal_writer_thread: Thread | None = None
        self._streaming_mode = False
        self._mesh_stream_buffers: dict[str, list[tuple[str, int, int]]] = {}
        self._mesh_stream_buffer_bytes: dict[str, int] = {}

    def start(self) -> OnlineMrSessionMeta:
        if self._repeat_v2 is not None:
            if (not self._uses_default_connection_factory or self._repeat_v2.task not in self.config.tasks.enabled_tasks()
                    or self.config.collect_config_on_start):
                raise MrV2CaptureBlocked("MR V2 repeat requires the actual streaming worker without config capture")
            self._repeat_v2.begin(self.config.site, self.config.device_id, self.store.paths.data_root)
        if self.v2_switch_history is not None:
            if TASK_SWITCH_HISTORY not in self.config.tasks.enabled_tasks() or self.config.collect_config_on_start:
                raise MrV2CaptureBlocked("enable switch history without config capture for this V2 TEST slice")
            self.v2_switch_history.begin(self.config.site, self.config.device_id, self.store.paths.data_root)
        self.session = self.store.create_session(
            self.config,
            session_type="realtime",
            config_collect_enabled=self.config.collect_config_on_start,
        )
        self._register_realtime_session()
        if self.session_created_callback is not None:
            self.session_created_callback(self.session.meta)
        if self.config.collect_config_on_start:
            self._record_startup("config_collect_start")
            self.collect_current_configuration()
            self._record_startup("config_collect_finished", status=self.session.meta.config_collect_status)
        else:
            self.session.update_config_collect(enabled=False, status="skipped", error=None)
            self._record_startup("config_collect_skipped", status="skipped")
        self._set_status(STATE_CONNECTING)
        self._record_startup("ssh_connect_start")
        self.connection = self.connection_factory(self.config)
        self._record_startup("ssh_login_success")
        if self.config.connection_method:
            self.session.meta.connection_method = self.config.connection_method
            self.session.write_meta()
        self.initialize_connection()
        if self.cancelled or self._stream_stop.is_set():
            self._set_status(STATE_STOPPING)
            return self.session.meta
        self._set_status(STATE_COLLECTING)
        self._record_startup("collector_status_collecting")
        return self.session.meta

    def collect_config_only(self) -> OnlineMrSessionMeta:
        self.session = self.store.create_session(
            self.config,
            session_type="config_only",
            config_collect_enabled=True,
        )
        self._register_realtime_session(session_type="config_only")
        self._set_status(STATE_INITIALIZING)
        self.collect_current_configuration()
        final_status = STATE_STOPPED if self.session.meta.config_collect_status == "success" else STATE_FAILED
        self.session.finish(final_status, self.stats.as_dict())
        self.status = final_status
        if self.realtime_cache:
            self.realtime_cache.close_session(self.session.meta.session_id)
        return self.session.meta

    def collect_current_configuration(self) -> Path | None:
        session = self._session()
        session.update_config_collect(enabled=True, status="collecting", error=None)
        connection: OnlineMrConnection | None = None
        command_outputs: list[str] = []
        collected_at = datetime.now()
        try:
            connection = self.connection_factory(self.config)
            for command in CONFIG_COLLECT_COMMANDS:
                raw = connection.send_command(command, self.config.command_timeout)
                command_outputs.append(f">>> {command}\n{raw.rstrip()}")
            payload = "\n".join(command_outputs).rstrip() + "\n"
            session.append_raw(TASK_CONFIG_COLLECT, "\n".join(CONFIG_COLLECT_COMMANDS), payload, collected_at)
            path = session.write_current_configuration(payload)
            session.update_config_collect(status="success", file_path=path, error=None)
            session.log("INFO", f"config_collect_status=success path={path}")
            return path
        except Exception as exc:
            session.update_config_collect(status="failed", error=str(exc))
            session.log("WARNING", f"config_collect_status=failed error={exc}")
            return None
        finally:
            if connection is not None:
                try:
                    connection.close()
                except Exception:
                    pass

    def initialize_connection(self) -> None:
        if self.connection is None:
            raise OnlineMrConnectionError("connection is not ready")
        if self.cancelled or self._stream_stop.is_set():
            return
        self._set_status(STATE_INITIALIZING)
        self._record_startup("init_commands_start")
        self._run_init_commands(self.connection, record_meta=True)
        self._record_startup("init_commands_finished")

    def _run_init_commands(self, connection: OnlineMrConnection, *, record_meta: bool = False) -> None:
        if self.cancelled or self._stream_stop.is_set():
            return
        session = self._session()
        started_at = datetime.now()
        status = "success"
        errors: list[str] = []
        for command in INIT_COMMANDS:
            if self.cancelled or self._stream_stop.is_set():
                return
            try:
                connection.send_command(command, self.config.command_timeout)
            except Exception as exc:
                if self.cancelled or self._stream_stop.is_set():
                    return
                status = "failed"
                errors.append(f"{command}: {exc}")
                self._record_command_failure("init", command, exc)
                continue
        ended_at = datetime.now()
        error_message = "; ".join(errors) if errors else None
        session.log("INFO" if status == "success" else "WARNING", f"init_status={status}" + (f" error={error_message}" if error_message else ""))
        if record_meta:
            session.update_init_status(
                status=status,
                started_at=started_at,
                ended_at=ended_at,
                commands=INIT_COMMANDS,
                error_message=error_message,
            )

    def run_due_tasks(self, now: float | None = None) -> list[str]:
        if self.session is None:
            self.start()
        ran: list[str] = []
        current = self.clock() if now is None else now
        for task in self.scheduler.due_tasks(current):
            if self.cancelled:
                break
            self.run_once(task)
            self.scheduler.mark_ran(task, current, current if now is not None else self.clock())
            ran.append(task)
        return ran

    def run_once(self, task_type: str) -> int:
        if self._repeat_v2 is not None and task_type == self._repeat_v2.task:
            raise MrV2CaptureBlocked("MR V2 must use the actual bounded repeat stream")
        session = self._session()
        if self.connection is None:
            self._ensure_task_connection(task_type)
        collected_at = datetime.now()
        raw_parts: list[str] = []
        commands = self._task_commands(task_type)
        command_text = "\n".join(commands)
        capture_complete = False
        try:
            if task_type == TASK_SWITCH_HISTORY and self.v2_switch_history is not None:
                outcome, original = self.v2_switch_history.acquire(
                    getattr(self.connection, "target_role", TargetRole.UNKNOWN), self.config.command_timeout,
                    self._stream_stop, getattr(self.connection, "receive_decoded_command", None),
                )
                if outcome.last_issue in (CollectionIssue.CANCELLED, CollectionIssue.DEADLINE):
                    self._inc(task_type, False)
                    self._update_meta()
                    return -1
                if outcome.last_issue is CollectionIssue.RECEIVE_FAILED:
                    # Re-enter the existing reconnect policy, but do not echo device text/errors.
                    raise OnlineMrConnectionError("MR V2 switch-history response unavailable")
                if outcome.persisted != len(commands):
                    raise MrV2CaptureBlocked("MR V2 switch-history durability unconfirmed")
                capture_complete = True
                raw_parts = [normalize_command_output(text) for text in original]
            else:
                for command in commands:
                    raw_parts.append(self._send(command))
            raw_text = "\n".join(raw_parts)
            if task_type == TASK_SWITCH_HISTORY:
                raw_file, start, end = session.replace_switch_history_latest(
                    collected_at,
                    raw_text,
                )
            else:
                raw_file, start, end = session.append_raw(
                    task_type,
                    command_text,
                    raw_text,
                    collected_at,
                )
            sample_id = self._persist_task_result(task_type, collected_at, command_text, raw_file, start, end, raw_text)
            self._inc(task_type, True)
            self._update_meta()
            return sample_id
        except MrV2CaptureBlocked:
            # A sink/identity failure cannot be repaired by re-connecting to a device.
            self._inc(task_type, False)
            self._update_meta()
            raise
        except Exception as exc:
            self._inc(task_type, False)
            if capture_complete:
                self.stats.parse_failed += 1
                session.log("WARNING", "MR V2 switch-history legacy processing failed; prior raw receipts retained")
                self._update_meta()
                return -1
            self._record_command_failure(task_type, command_text, exc)
            self._update_meta()
            if self.config.auto_reconnect:
                self._reconnect_task_connection(task_type)
            return -1

    def run_forever(
        self,
        snapshot_callback: Callable[[OnlineMrSnapshot], None] | None = None,
        stream_event_callback: Callable[[OnlineMrEvent], None] | None = None,
        should_cancel: Callable[[], bool] | None = None,
        before_stop: Callable[[], None] | None = None,
    ) -> None:
        try:
            if self.session is None:
                self.start()
            self._stream_event_callback = stream_event_callback
            if self._uses_default_connection_factory:
                self._run_streaming_collectors(snapshot_callback, should_cancel)
                return
            while not self.cancelled:
                if should_cancel is not None and should_cancel():
                    self.request_stop()
                    break
                self.run_due_tasks()
                if snapshot_callback and self.latest_snapshot is not None:
                    snapshot_callback(self.latest_snapshot)
                self.sleeper(0.2)
        except Exception as exc:
            self._session().log("ERROR", str(exc)) if self.session else None
            self.status = STATE_FAILED
            if self.session:
                self.session.finish(STATE_FAILED, self.stats.as_dict())
        finally:
            if self.status not in {STATE_STOPPED, STATE_FORCED_STOPPED}:
                try:
                    if before_stop is not None:
                        before_stop()
                finally:
                    if self.status == STATE_FAILED:
                        self.close_resources()
                    else:
                        self.stop()

    def stop(self) -> None:
        self.close_resources()
        unfinished = False
        seal = None
        repeat_capture = self._repeat_v2
        if self._repeat_v2_thread is not None:
            self._repeat_v2_thread.join(timeout=3)
            unfinished = self._repeat_v2_thread.is_alive()
        if (repeat_capture is not None and self._repeat_v2_drained.is_set()
                and not unfinished and not self._repeat_v2_failed.is_set() and not self._repeat_v2_forced.is_set()):
            try:
                seal = repeat_capture.seal()
            except MrV2CaptureBlocked:
                self._repeat_v2_failed.set()
                if self.session:
                    self.session.log("WARNING", "MR V2 repeat seal unconfirmed; Raw receipts retained")
        status = STATE_FAILED if unfinished or self._repeat_v2_failed.is_set() else STATE_STOPPED
        with self._repeat_v2_terminal_lock:
            if self._repeat_v2_forced.is_set():
                return
            if self.session:
                self.session.finish(status, self.stats.as_dict())
                if self.realtime_cache:
                    self.realtime_cache.close_session(self.session.meta.session_id)
            self.status = status
            if seal is not None and repeat_capture is not None and status == STATE_STOPPED:
                repeat_capture._confirm_product_stop(seal)

    def close_resources(self) -> None:
        """关闭采集线程和连接，但保留当前会话状态。"""

        self.request_stop()
        self._join_stream_threads(3)
        self._stop_collector_output_writer()
        self._stop_device_terminal_writer()
        self._close_stream_connections()
        self._close_main_connection()

    def fail_start(self, error_message: str) -> None:
        """收口已创建会话的启动失败，不进入正常停止语义。"""

        self.cancelled = True
        self._stream_stop.set()
        self._stop_collector_output_writer()
        self._stop_device_terminal_writer()
        self._close_stream_connections()
        self._close_main_connection()
        self.status = STATE_FAILED
        if self.session:
            try:
                self.session.log("ERROR", f"startup_failed={error_message}")
            except Exception:
                pass
            self.session.finish(STATE_FAILED, self.stats.as_dict())
            if self.realtime_cache:
                self.realtime_cache.close_session(self.session.meta.session_id)

    def request_stop(self) -> None:
        self.cancelled = True
        self._stream_stop.set()
        if self.session and self.status not in {STATE_FAILED, STATE_STOPPED, STATE_FORCED_STOPPED}:
            self._set_status(STATE_STOPPING)

    def force_stop(self, reason: str = "force_stop") -> None:
        if self._repeat_v2 is not None:
            with self._repeat_v2_terminal_lock:
                self._repeat_v2_forced.set()
        self.cancelled = True
        self._stream_stop.set()
        if self.session:
            self.session.log("WARNING", f"STOP: force closing online MR collection reason={reason}")
        for stream_connection in list(self._stream_connections):
            self._interrupt_connection(stream_connection)
        self._stream_connections.clear()
        if self.connection is not None:
            self._interrupt_connection(self.connection)
            self.connection = None
        self._collector_output_queue.put(None)
        self._device_terminal_queue.put(None)
        if self.session:
            self.session.finish(STATE_FORCED_STOPPED, self.stats.as_dict())
            if self.realtime_cache:
                self.realtime_cache.close_session(self.session.meta.session_id)
        self.status = STATE_FORCED_STOPPED

    def _join_stream_threads(self, timeout: float) -> None:
        for thread in list(self._stream_threads):
            thread.join(timeout=timeout)
        self._stream_threads.clear()

    def _close_stream_connections(self) -> None:
        for stream_connection in list(self._stream_connections):
            try:
                stream_connection.close()
            except Exception:
                pass
        self._stream_connections.clear()

    def _close_main_connection(self) -> None:
        if self.connection is not None:
            try:
                self.connection.close()
            except Exception:
                pass
            self.connection = None

    def _interrupt_connection(self, connection: OnlineMrConnection) -> None:
        send_command = getattr(connection, "send_command", None)
        if callable(send_command):
            for command in ("\x03", "quit"):
                try:
                    send_command(command, 1)
                except Exception:
                    pass
        try:
            connection.close()
        except Exception:
            pass

    def snapshot(self) -> OnlineMrSnapshot:
        collected = (
            self.stats.mesh_link_success
            + self.stats.channel_busy_success
            + self.stats.ap_radio_statistics_success
            + self.stats.switch_history_success
            + self.stats.interface_rate_success
            + self.stats.wireless_status_success
        )
        failed = (
            self.stats.mesh_link_failed
            + self.stats.channel_busy_failed
            + self.stats.ap_radio_statistics_failed
            + self.stats.switch_history_failed
            + self.stats.interface_rate_failed
            + self.stats.wireless_status_failed
        )
        if self.latest_snapshot is not None:
            snapshot = replace(self.latest_snapshot)
        elif self.session is not None:
            snapshot = OnlineMrSnapshot(
                self.session.meta.session_id,
                self.status,
                device_id=self.config.device_id,
                device_name=self.config.device_name,
                host=self.config.host,
            )
        else:
            snapshot = OnlineMrSnapshot(
                f"pending:{self.config.device_id}" if self.config.device_id is not None else "",
                self.status,
                device_id=self.config.device_id,
                device_name=self.config.device_name,
                host=self.config.host,
            )
        snapshot.status = self.status
        snapshot.device_id = self.config.device_id
        snapshot.device_name = self.config.device_name
        snapshot.host = self.config.host
        snapshot.collected_count = collected
        snapshot.failed_count = failed
        snapshot.reconnect_count = self.stats.reconnect_count
        snapshot.uptime_seconds = int(self.clock() - self.started_monotonic)
        if self.session is not None:
            snapshot.config_collect_status = self.session.meta.config_collect_status
            snapshot.config_file_path = self.session.meta.config_file_path
        if self.realtime_cache and snapshot.session_id:
            self.realtime_cache.update_snapshot(snapshot)
        return snapshot

    def _persist_task_result(self, task_type: str, collected_at: datetime, command_text: str, raw_file: str, start: int, end: int, raw_text: str) -> int:
        session = self._session()
        if task_type == TASK_MESH_LINK:
            records, parse_status, error = parse_mesh_link_text(raw_text, collected_at)
            sample_id = session.append_sample(task_type, collected_at, command_text, raw_file, start, end, parse_status, error)
            if records:
                session.append_mesh_links(sample_id, records)
                active = summarize_active(records)
                if active is not None:
                    self.latest_snapshot = OnlineMrSnapshot(
                        session.meta.session_id,
                        self.status,
                        device_id=self.config.device_id,
                        device_name=self.config.device_name,
                        host=self.config.host,
                        active_peer=active.peer_mac_raw,
                        peer_name=str(active.metrics.get("peer_name") or ""),
                        peer_station=str(active.metrics.get("peer_station") or active.metrics.get("peer_site") or ""),
                        peer_site=str(active.metrics.get("peer_station") or active.metrics.get("peer_site") or ""),
                        local_rssi=active.metrics.get("local_rssi_db"),
                        peer_rssi=active.metrics.get("peer_rssi_db"),
                        local_tx_busy=active.metrics.get("local_tx_busy"),
                        local_rx_busy=active.metrics.get("local_rx_busy"),
                        last_collection_time=collected_at.isoformat(sep=" ", timespec="seconds"),
                    )
                    self.latest_snapshot.config_collect_status = session.meta.config_collect_status
                    self.latest_snapshot.config_file_path = session.meta.config_file_path
                    if self.realtime_cache:
                        self.realtime_cache.update_snapshot(self.latest_snapshot)
            if parse_status == "FAILED":
                self.stats.parse_failed += 1
            return sample_id
        if task_type == TASK_SWITCH_HISTORY:
            return session.replace_current_sample(
                task_type,
                collected_at,
                command_text,
                raw_file,
                start,
                end,
                "OK",
            )
        sample_id = session.append_sample(task_type, collected_at, command_text, raw_file, start, end, "OK")
        if task_type == TASK_CHANNEL_BUSY:
            session.append_channel_busy(sample_id, parse_channel_busy_text(raw_text))
        elif task_type == TASK_INTERFACE_RATE:
            session.append_interface_rates(sample_id, collected_at, raw_text)
        return sample_id

    def _send(self, command: str) -> str:
        if self.connection is None:
            raise OnlineMrConnectionError("connection is closed")
        return self.connection.send_command(command, self.config.command_timeout)

    def _task_commands(self, task_type: str) -> tuple[str, ...]:
        radio = self.config.radio.normalized()
        if task_type == TASK_CHANNEL_BUSY:
            return ("display clock", f"display ar5drv {radio.channel_busy_radio} channelbusy")
        if task_type == TASK_AP_RADIO_STATISTICS:
            return ("display clock", f"display ar5drv {radio.ap_radio_statistics_radio} statistics")
        if task_type == TASK_WIRELESS_STATUS:
            return (
                "display clock",
                f"display ar5drv {radio.wireless_status_radio} client all rssi",
                f"display ar5drv {radio.wireless_status_radio} client all status",
            )
        return TASK_COMMANDS[task_type]

    def _repeat_commands(self, task_type: str) -> tuple[str, ...]:
        intervals = self.config.intervals.normalized()
        radio = self.config.radio.normalized()
        if task_type == TASK_CHANNEL_BUSY:
            return repeat_command_group(task_type, interval=intervals.channel_busy, radio_id=radio.channel_busy_radio)
        if task_type == TASK_AP_RADIO_STATISTICS:
            return repeat_command_group(task_type, interval=intervals.ap_radio_statistics, radio_id=radio.ap_radio_statistics_radio)
        if task_type == TASK_WIRELESS_STATUS:
            return repeat_command_group(task_type, interval=intervals.wireless_status, radio_id=radio.wireless_status_radio)
        if task_type == TASK_INTERFACE_RATE:
            return repeat_command_group(task_type, interval=intervals.interface_rate)
        if task_type == TASK_MESH_LINK:
            return repeat_command_group(task_type, interval=intervals.mesh_link)
        return repeat_command_group(task_type, interval=intervals.switch_history)

    def _run_streaming_collectors(
        self,
        snapshot_callback: Callable[[OnlineMrSnapshot], None] | None = None,
        should_cancel: Callable[[], bool] | None = None,
    ) -> None:
        if self.cancelled or self._stream_stop.is_set():
            return
        self._streaming_mode = True
        stream_tasks = [
            TASK_MESH_LINK,
            TASK_CHANNEL_BUSY,
            TASK_AP_RADIO_STATISTICS,
            TASK_INTERFACE_RATE,
            TASK_WIRELESS_STATUS,
        ]
        enabled = self.config.tasks.enabled_tasks()
        self._start_collector_output_writer()
        self._start_device_terminal_writer()
        if TASK_SWITCH_HISTORY in enabled and not self._replace_main_connection_for_stream_task(TASK_SWITCH_HISTORY):
            enabled.discard(TASK_SWITCH_HISTORY)
        self._start_terminal_monitor_thread()
        for task_type in stream_tasks:
            if self.cancelled or self._stream_stop.is_set():
                break
            if task_type in enabled:
                self._start_repeat_thread(task_type)
        while not self.cancelled:
            if self._repeat_v2_failed.is_set():
                raise MrV2CaptureBlocked("MR V2 repeat stream stopped with unconfirmed output")
            if should_cancel is not None and should_cancel():
                self.request_stop()
                break
            if TASK_SWITCH_HISTORY in enabled:
                for task in self.scheduler.due_tasks(self.clock()):
                    if task == TASK_SWITCH_HISTORY:
                        self.run_once(TASK_SWITCH_HISTORY)
                        self.scheduler.mark_ran(task, self.clock(), self.clock())
            if snapshot_callback:
                snapshot_callback(self.snapshot())
            self.sleeper(0.2)

    def _ensure_task_connection(self, task_type: str) -> None:
        if self._streaming_mode and task_type == TASK_SWITCH_HISTORY:
            if not self._replace_main_connection_for_stream_task(task_type):
                raise OnlineMrConnectionError(f"{task_type} prepare failed")
            return
        self._reconnect()

    def _reconnect_task_connection(self, task_type: str) -> None:
        if self._streaming_mode and task_type == TASK_SWITCH_HISTORY:
            self._replace_main_connection_for_stream_task(task_type)
            return
        self._reconnect()

    def _start_repeat_thread(self, task_type: str) -> None:
        if self.cancelled or self._stream_stop.is_set():
            return
        session = self._session()
        commands = self._repeat_commands(task_type)
        raw_path = session.session_dir / "raw" / {
            TASK_MESH_LINK: "mesh_link_raw.log",
            TASK_CHANNEL_BUSY: "channel_busy_raw.log",
            TASK_AP_RADIO_STATISTICS: "ap_radio_statistics_raw.log",
            TASK_INTERFACE_RATE: "interface_rate_raw.log",
            TASK_WIRELESS_STATUS: "wireless_status_raw.log",
        }[task_type]
        repeat_capture = self._repeat_v2 if self._repeat_v2 is not None and self._repeat_v2.task == task_type else None

        def target() -> None:
            connection: OnlineMrConnection | None = None
            repeat_drained = False
            try:
                if self.cancelled or self._stream_stop.is_set():
                    return
                connection = self.connection_factory(self.config)
                if self.cancelled or self._stream_stop.is_set():
                    self._interrupt_connection(connection)
                    return
                self._stream_connections.append(connection)
                if not self._prepare_stream_connection(connection, task_type):
                    if repeat_capture is not None and not self._stream_stop.is_set():
                        raise MrV2CaptureBlocked("MR V2 repeat stream preparation unavailable")
                    return
                if self.cancelled or self._stream_stop.is_set():
                    return
                self._enqueue_collector_output_raw(
                    f"[collector=repeat] START task={task_type}\n" + "\n".join(commands) + "\n"
                )
                runner = getattr(connection, "run_repeat_stream", None)
                if not callable(runner):
                    raise OnlineMrConnectionError("interactive repeat stream is unavailable")
                if repeat_capture is not None:
                    if type(connection) is not NetmikoShellConnection:
                        raise MrV2CaptureBlocked("MR V2 repeat requires the confirmed Netmiko route")
                    intervals = self.config.intervals.normalized()
                    channel_busy = task_type == TASK_CHANNEL_BUSY
                    before_fragment = repeat_capture.bind(
                        connection.target_role, connection.target_protocol, commands,
                        intervals.channel_busy if channel_busy else intervals.mesh_link,
                        radio=self.config.radio.normalized().channel_busy_radio if channel_busy else None,
                    )
                    # No signature fallback: unacknowledged V2 input is never projected.
                    runner(
                        commands, raw_path, self._stream_stop, self.config.command_timeout,
                        line_callback=lambda stamp, line: self._publish_stream_line(task_type, stamp, line, persist=False),
                        persisted_line_callback=lambda stamp, line, start, end: self._persist_stream_line(
                            task_type, stamp, line, f"raw/{raw_path.name}", start, end,
                        ),
                        raw_fragment_callback=before_fragment,
                    )
                    repeat_drained = True
                    return
                try:
                    runner(
                        commands,
                        raw_path,
                        self._stream_stop,
                        self.config.command_timeout,
                        line_callback=lambda stamp, line: self._publish_stream_line(
                            task_type,
                            stamp,
                            line,
                            persist=False,
                        ),
                        persisted_line_callback=lambda stamp, line, start, end: self._persist_stream_line(
                            task_type,
                            stamp,
                            line,
                            f"raw/{raw_path.name}",
                            start,
                            end,
                        ),
                    )
                except TypeError:
                    try:
                        runner(
                            commands,
                            raw_path,
                            self._stream_stop,
                            self.config.command_timeout,
                            line_callback=lambda stamp, line: self._publish_stream_line(
                                task_type,
                                stamp,
                                line,
                                persist=False,
                            ),
                        )
                    except TypeError:
                        runner(
                            commands,
                            raw_path,
                            self._stream_stop,
                            self.config.command_timeout,
                        )
            except Exception as exc:
                if repeat_capture is not None:
                    self._repeat_v2_failed.set()
                    self._stream_stop.set()
                    self._inc(task_type, False)
                    self._record_command_failure(
                        task_type, "vehicle_mr_repeat", MrV2CaptureBlocked("MR V2 isolated repeat stream failed"),
                    )
                elif not self.cancelled and not self._stream_stop.is_set():
                    self._record_command_failure(task_type, "\n".join(commands), exc)
            finally:
                if repeat_capture is not None and connection is not None:
                    try:
                        connection.close()
                    except Exception:
                        if repeat_drained:
                            self._repeat_v2_failed.set()
                            self._stream_stop.set()
                    else:
                        if repeat_drained:
                            self._repeat_v2_drained.set()

        thread = Thread(target=target, name=f"online-mr-{task_type}", daemon=True)
        self._stream_threads.append(thread)
        if repeat_capture is not None:
            self._repeat_v2_thread = thread
        thread.start()
        self._record_startup(f"{task_type}_collector_thread_started")

    def _replace_main_connection_for_stream_task(self, task_type: str) -> bool:
        self._close_main_connection()
        if self.cancelled or self._stream_stop.is_set():
            return False
        try:
            self.connection = self.connection_factory(self.config)
            if self.cancelled or self._stream_stop.is_set():
                self._close_main_connection()
                return False
            if not self._prepare_stream_connection(self.connection, task_type):
                self._close_main_connection()
                return False
            return True
        except Exception as exc:
            self._record_command_failure(task_type, "\n".join(stream_prepare_commands(task_type)), exc)
            self._close_main_connection()
            return False

    def _prepare_stream_connection(self, connection: OnlineMrConnection, task_type: str) -> bool:
        commands = stream_prepare_commands(task_type)
        for command in commands:
            if self.cancelled or self._stream_stop.is_set():
                return False
            try:
                output = connection.send_command(command, self.config.command_timeout)
            except Exception as exc:
                if self.cancelled or self._stream_stop.is_set():
                    return False
                if self.session:
                    self.session.log("WARNING", f"collector={task_type} prepare_status=failed reason={self._prepare_failure_reason(command)} command={command} error={exc}")
                self._inc(task_type, False)
                self._update_meta()
                return False
            reason = self._prepare_failure_from_output(command, output)
            if reason:
                if self.session:
                    self.session.log(
                        "WARNING",
                        f"collector={task_type} prepare_status=failed reason={reason} command={command} output={self._compact_prepare_output(output)}",
                    )
                self._inc(task_type, False)
                self._update_meta()
                return False
        if self.session:
            self.session.log("INFO", f"collector={task_type} prepare_status=success commands={' | '.join(commands)}")
        return True

    def _prepare_failure_from_output(self, command: str, output: str) -> str | None:
        normalized = output.lower()
        if any(marker in normalized for marker in PREPARE_FAILURE_MARKERS):
            return self._prepare_failure_reason(command)
        return None

    def _prepare_failure_reason(self, command: str) -> str:
        if command == "probe":
            return "probe_failed"
        if command == "system-view":
            return "system_view_failed"
        return "prepare_failed"

    def _compact_prepare_output(self, output: str) -> str:
        return " ".join(output.split())[:300]

    def _publish_stream_line(
        self,
        task_type: str,
        timestamp: datetime,
        line: str,
        *,
        persist: bool = True,
    ) -> None:
        if self.session is None:
            return
        module_event = {
            TASK_MESH_LINK: ("mesh", EVENT_MESH_SAMPLE),
            TASK_CHANNEL_BUSY: ("busy", EVENT_BUSY_SAMPLE),
            TASK_AP_RADIO_STATISTICS: ("stats", EVENT_STATS_SAMPLE),
            TASK_INTERFACE_RATE: ("interface_rate", EVENT_INTERFACE_SAMPLE),
            TASK_WIRELESS_STATUS: ("wireless_status", EVENT_RAW_LINE),
        }.get(task_type)
        if module_event is None:
            return
        module, event_type = module_event
        event = OnlineMrEvent(
            timestamp=timestamp,
            session_id=self.session.meta.session_id,
            device_id=self.config.device_id,
            source="ssh_stream",
            module=module,
            event_type=event_type,
            payload={"task_type": task_type, "line": line},
            raw=line,
        )
        if persist and task_type == TASK_MESH_LINK:
            raw_file, start, end = self.session.append_raw(
                task_type,
                "stream",
                line,
                timestamp,
            )
            self._persist_stream_line(
                task_type,
                timestamp,
                line,
                raw_file,
                start,
                end,
            )
        self._enqueue_collector_output_raw(f"[collector=repeat] {task_type} {line}", timestamp)
        if self.realtime_cache:
            self.realtime_cache.append_raw_event(
                event.session_id,
                OnlineMrRawEvent(
                    timestamp=timestamp,
                    session_id=event.session_id,
                    device_id=event.device_id,
                    source=event.source,
                    raw=line,
                    task_type=task_type,
                ),
            )
        if self._stream_event_callback is not None:
            self._stream_event_callback(event)

    def _persist_stream_line(
        self,
        task_type: str,
        timestamp: datetime,
        line: str,
        raw_file: str,
        raw_offset_start: int,
        raw_offset_end: int,
    ) -> None:
        if self.session is None or task_type != TASK_MESH_LINK:
            return
        try:
            buffer = self._mesh_stream_buffers.setdefault(task_type, [])
            buffer_bytes = self._mesh_stream_buffer_bytes.get(task_type, 0)
            buffer.append((line, raw_offset_start, raw_offset_end))
            buffer_bytes += len(line.encode("utf-8", errors="replace"))
            while (
                len(buffer) > MAX_MESH_STREAM_BUFFER_LINES
                or buffer_bytes > MAX_MESH_STREAM_BUFFER_BYTES
            ):
                removed, _start, _end = buffer.pop(0)
                buffer_bytes -= len(removed.encode("utf-8", errors="replace"))
            self._mesh_stream_buffer_bytes[task_type] = max(0, buffer_bytes)
            records, parse_status, error = parse_mesh_link_text(
                "\n".join(item[0] for item in buffer),
                timestamp,
            )
            if not records:
                return
            sample_id = self.session.append_sample(
                task_type,
                timestamp,
                "stream",
                raw_file,
                buffer[0][1],
                buffer[-1][2],
                parse_status,
                error,
            )
            self.session.append_mesh_links(sample_id, records)
            buffer.clear()
            self._mesh_stream_buffer_bytes[task_type] = 0
        except Exception as exc:
            self.session.log("WARNING", f"stream mesh persistence failed: {exc}")

    def _start_terminal_monitor_thread(self) -> None:
        session = self._session()
        connection: OnlineMrConnection | None = None

        def target() -> None:
            nonlocal connection
            while not self._stream_stop.is_set():
                if self.cancelled:
                    return
                if connection is None:
                    try:
                        connection = self.connection_factory(self.config)
                        if self.cancelled or self._stream_stop.is_set():
                            self._interrupt_connection(connection)
                            return
                        self._stream_connections.append(connection)
                    except Exception as exc:
                        session.log("WARNING", f"terminal monitor connection failed: {exc}")
                        if not self.config.auto_reconnect:
                            return
                        self.sleeper(float(self.config.reconnect_interval))
                        continue
                try:
                    if self.cancelled or self._stream_stop.is_set():
                        return
                    runner = getattr(connection, "run_terminal_monitor_stream", None)
                    if callable(runner):
                        runner(
                            TERMINAL_MONITOR_INIT_COMMANDS,
                            self._stream_stop,
                            self.config.command_timeout,
                            line_callback=self._enqueue_device_terminal_monitor_raw,
                        )
                    else:
                        for command in TERMINAL_MONITOR_INIT_COMMANDS:
                            if self.cancelled or self._stream_stop.is_set():
                                return
                            connection.send_command(command, self.config.command_timeout)
                        session.log("WARNING", "terminal monitor stream unavailable on connection")
                    return
                except Exception as exc:
                    session.log("WARNING", f"terminal monitor stream failed: {exc}")
                    if not self.config.auto_reconnect or self._stream_stop.is_set():
                        return
                    self.sleeper(float(self.config.reconnect_interval))
                    try:
                        connection.close()
                    except Exception:
                        pass
                    connection = None
                    continue

        thread = Thread(target=target, name="online-mr-terminal-monitor", daemon=True)
        self._stream_threads.append(thread)
        thread.start()

    def _reconnect(self) -> None:
        if self.cancelled or self._stream_stop.is_set():
            raise OnlineMrConnectionError("collection is stopping")
        if not self.config.auto_reconnect:
            raise OnlineMrConnectionError("connection failed and auto reconnect disabled")
        if self.config.max_reconnect is not None and self.stats.reconnect_count >= self.config.max_reconnect:
            raise OnlineMrConnectionError("max reconnect reached")
        self._set_status(STATE_RECONNECTING)
        if self.connection is not None:
            try:
                self.connection.close()
            except Exception:
                pass
        self.connection = None
        self.sleeper(float(self.config.reconnect_interval))
        self.stats.reconnect_count += 1
        self._session().append_reconnect(f"reconnect_count={self.stats.reconnect_count}")
        self._session().append_event(EVENT_RECONNECT)
        self.connection = self.connection_factory(self.config)
        if self.config.connection_method:
            self._session().meta.connection_method = self.config.connection_method
            self._session().write_meta()
        if self.cancelled or self._stream_stop.is_set():
            return
        self.initialize_connection()
        self._set_status(STATE_COLLECTING)

    def _record_command_failure(self, task_type: str, command: str, exc: Exception) -> None:
        self.stats.command_failed += 1
        if self.session:
            self.session.log("WARNING", f"command failed task={task_type} command={command} error={exc}")
            self.session.append_event(EVENT_COMMAND_FAILED, details_json=f'{{"task": "{task_type}", "command": "{command}"}}')

    def _inc(self, task_type: str, success: bool) -> None:
        suffix = "success" if success else "failed"
        attr = {
            TASK_MESH_LINK: f"mesh_link_{suffix}",
            TASK_CHANNEL_BUSY: f"channel_busy_{suffix}",
            TASK_AP_RADIO_STATISTICS: f"ap_radio_statistics_{suffix}",
            TASK_SWITCH_HISTORY: f"switch_history_{suffix}",
            TASK_INTERFACE_RATE: f"interface_rate_{suffix}",
            TASK_WIRELESS_STATUS: f"wireless_status_{suffix}",
        }[task_type]
        setattr(self.stats, attr, getattr(self.stats, attr) + 1)

    def _set_status(self, status: str) -> None:
        self.status = status
        if self.session:
            self.session.update_status(status)

    def _record_startup(self, stage: str, *, status: str = "ok", message: str = "") -> None:
        if self.session is None:
            return
        self.session.record_startup_milestone(
            stage,
            elapsed_ms=int((self.clock() - self.started_monotonic) * 1000),
            status=status,
            message=message,
        )

    def _update_meta(self) -> None:
        session = self._session()
        session.meta.stats = self.stats.as_dict()
        session.write_meta()

    def _start_collector_output_writer(self) -> None:
        if self._collector_output_writer_thread is not None and self._collector_output_writer_thread.is_alive():
            return

        def write_loop() -> None:
            while True:
                item = self._collector_output_queue.get()
                if item is None:
                    break
                stamp, text = item
                try:
                    if self.session is not None:
                        self.session.append_collector_output_raw(text, stamp)
                except Exception as exc:
                    if self.session is not None:
                        try:
                            self.session.log("WARNING", f"collector output writer failed: {exc}")
                        except Exception:
                            pass

        self._collector_output_writer_thread = Thread(target=write_loop, name="online-mr-collector-output-writer", daemon=True)
        self._collector_output_writer_thread.start()

    def _enqueue_collector_output_raw(self, text: str, stamp: datetime | None = None) -> None:
        try:
            self._collector_output_queue.put_nowait((stamp, text))
        except Exception:
            pass

    def _stop_collector_output_writer(self) -> None:
        if self._collector_output_writer_thread is None:
            return
        try:
            self._collector_output_queue.put(None, timeout=1)
        except Exception:
            pass
        self._collector_output_writer_thread.join(timeout=3)
        self._collector_output_writer_thread = None

    def _start_device_terminal_writer(self) -> None:
        if self._device_terminal_writer_thread is not None and self._device_terminal_writer_thread.is_alive():
            return

        def write_loop() -> None:
            while True:
                text = self._device_terminal_queue.get()
                if text is None:
                    break
                try:
                    if self.session is not None:
                        self.session.append_device_terminal_monitor_raw(text)
                except Exception as exc:
                    if self.session is not None:
                        try:
                            self.session.log("WARNING", f"device terminal monitor writer failed: {exc}")
                        except Exception:
                            pass

        self._device_terminal_writer_thread = Thread(target=write_loop, name="online-mr-device-terminal-writer", daemon=True)
        self._device_terminal_writer_thread.start()

    def _enqueue_device_terminal_monitor_raw(self, text: str) -> None:
        if not text:
            return
        try:
            self._device_terminal_queue.put_nowait(text)
        except Exception:
            pass

    def _stop_device_terminal_writer(self) -> None:
        if self._device_terminal_writer_thread is None:
            return
        try:
            self._device_terminal_queue.put(None, timeout=1)
        except Exception:
            pass
        self._device_terminal_writer_thread.join(timeout=3)
        self._device_terminal_writer_thread = None

    def _register_realtime_session(self, session_type: str = "realtime") -> None:
        if self.realtime_cache is None or self.session is None:
            return
        self.realtime_cache.register_session(
            site_id=self.config.site,
            session_id=self.session.meta.session_id,
            device_id=self.config.device_id,
            session_type=session_type,
            snapshot=OnlineMrSnapshot(
                self.session.meta.session_id,
                self.status,
                device_id=self.config.device_id,
                device_name=self.config.device_name,
                host=self.config.host,
            ),
        )

    def _session(self) -> OnlineMrSession:
        if self.session is None:
            raise RuntimeError("session is not created")
        return self.session


class OnlineMrCollectionManager:
    """遗留 UI 注册表；生产 Online MR 页面已改用 ApplicationService 操作引用。"""

    def __init__(self, max_concurrent: int = 2) -> None:
        self.max_concurrent = max_concurrent
        self._running: dict[str, object] = {}
        self.running_collectors: dict[int, object] = {}
        self._lock = Lock()

    def can_start(self) -> bool:
        with self._lock:
            return self._running_total() < self.max_concurrent

    def can_start_slots(self, count: int = 1) -> bool:
        with self._lock:
            return self._running_total() + max(0, int(count)) <= self.max_concurrent

    def register(self, session_id: str, worker: object) -> None:
        with self._lock:
            if worker not in self.running_collectors.values() and self._running_total() >= self.max_concurrent:
                raise RuntimeError("online_mr.max_two_running")
            self._running[session_id] = worker

    def unregister(self, session_id: str) -> None:
        with self._lock:
            self._running.pop(session_id, None)

    def register_device(self, device_id: int, worker: object) -> None:
        with self._lock:
            if device_id in self.running_collectors:
                self.running_collectors[device_id] = worker
                return
            if max(len(self._running), len(self.running_collectors) + 1) > self.max_concurrent:
                raise RuntimeError("online_mr.max_two_running")
            self.running_collectors[device_id] = worker

    def unregister_device(self, device_id: int) -> None:
        with self._lock:
            self.running_collectors.pop(device_id, None)

    def stop_devices(self, device_ids: list[int]) -> None:
        for worker in self.get_status_snapshot(device_ids).values():
            cancel = getattr(worker, "cancel", None) or getattr(worker, "stop", None)
            if callable(cancel):
                cancel()

    def stop_all(self) -> None:
        self.stop_devices(list(self.running_collectors))
        for worker in list(self._running.values()):
            cancel = getattr(worker, "cancel", None) or getattr(worker, "stop", None)
            if callable(cancel):
                cancel()

    def get_status_snapshot(self, device_ids: list[int] | None = None) -> dict[int, object]:
        with self._lock:
            if device_ids is None:
                return dict(self.running_collectors)
            wanted = set(device_ids)
            return {device_id: worker for device_id, worker in self.running_collectors.items() if device_id in wanted}

    def running_count(self) -> int:
        with self._lock:
            return self._running_total()

    def _running_total(self) -> int:
        return max(len(self._running), len(self.running_collectors))


class RepeatSshSession:
    def __init__(self, connection: OnlineMrConnection, task_type: str, interval: int, radio_id: int = 1, timeout: int = 15) -> None:
        self.connection = connection
        self.task_type = task_type
        self.interval = interval
        self.radio_id = radio_id
        self.timeout = timeout
        self.started = False
        self.stopped = False

    def command_group(self) -> tuple[str, ...]:
        return repeat_command_group(self.task_type, interval=self.interval, radio_id=self.radio_id)

    def start(self) -> list[str]:
        outputs: list[str] = []
        for command in self.command_group():
            outputs.append(self.connection.send_command(command, self.timeout))
        self.started = True
        return outputs

    def stop(self) -> None:
        try:
            self.connection.send_command("\x03", self.timeout)
        finally:
            self.stopped = True
            self.connection.close()
