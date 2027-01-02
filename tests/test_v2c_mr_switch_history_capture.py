import os
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID

import pytest

from netconsole.core.paths import PathResolver
from netconsole.core.runtime_environment import repository_workspace_root
from netconsole.core.v2_identity_contract import CaptureFormat, DeviceKey, ObservationKey, StreamKey, TargetRole
from netconsole.models.online_mr_models import OnlineMrConnectionConfig, OnlineMrTaskToggles, TASK_SWITCH_HISTORY
from netconsole.services import netmiko_connection
from netconsole.services.netmiko_connection import ConnectionTarget
from netconsole.services.online_mr.v2_switch_history import MrHistoryBinding, MrSwitchHistoryCapture, MrV2CaptureBlocked
from netconsole.services.online_mr_collector import OnlineMrCollector
from netconsole.services.online_mr_session_store import OnlineMrSessionStore
from netconsole.storage.v2_collection_file_raw import FileReceiptSink

CLOCK = "22:51:17 UTC\r\n"
HISTORY = "display wlan mesh-link switch-history\r\nTotal 0\r\n"
SECRETS = "synthetic-auth-never-store-in-v2"
HISTORY_COMMAND = "display wlan mesh-link switch-history"


def uid(n):
    return str(UUID(int=n))


class SimulatedChannel:
    def __init__(self, effect=None):
        self.commands = []
        self.effect = effect

    def send_command_timing(self, command, **kwargs):
        self.commands.append(command)
        if self.effect:
            self.effect(command)
        return {"display clock": CLOCK, HISTORY_COMMAND: HISTORY}.get(command, "")

    def disconnect(self):
        pass


@pytest.fixture
def scope(monkeypatch):
    if os.name != "posix":
        pytest.skip("POSIX isolated raw receipt authority")
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    task = repository_workspace_root() / "test-data" / "NetConsole" / "_runs" / "c07-mr"
    task.mkdir(parents=True, exist_ok=True)
    binding = MrHistoryBinding("test-line", 11, DeviceKey(uid(1), uid(99)),
                               StreamKey(uid(1), uid(2), uid(3), uid(4)),
                               StreamKey(uid(1), uid(5), uid(3), uid(4)))
    with TemporaryDirectory(dir=task) as run:
        root = Path(run)
        monkeypatch.setenv("NETCONSOLE_DATA_ROOT", str(root / "active"))
        store = OnlineMrSessionStore(PathResolver(root / "active"))
        config = OnlineMrConnectionConfig(
            site="test-line", mr_id="mr-11", mr_name="MR-11", safe_mr_name="mr11",
            device_id=11, device_name="MR device", host="192.0.2.1", username="admin",
            password=SECRETS, reconnect_interval=0, command_timeout=3,
            tasks=OnlineMrTaskToggles(mesh_link=False, channel_busy=False, ap_radio_statistics=False,
                                     switch_history=True, interface_rate=False, wireless_status=False),
            connection_targets=(
                ConnectionTarget("SSH", "hp_comware", "192.0.2.1", 22, "admin", SECRETS),
                ConnectionTarget("SSH", "hp_comware", "192.0.2.2", 22, "admin", SECRETS,
                                 method="backup_direct", target_role="backup"),
            ))
        yield root / "v2-capture", store, config, binding


def replay(root, stream, n):
    return FileReceiptSink(root, stream).replay(ObservationKey(stream, n)).received


def test_actual_netmiko_product_worker_uses_backup_after_primary_failure(scope, monkeypatch):
    root, store, config, binding = scope
    bridge = MrSwitchHistoryCapture(root, binding)
    attempts = []

    def before_second(command):
        if command == HISTORY_COMMAND:
            assert replay(root, binding.backup, 1).capture.payload == CLOCK.encode()

    channel = SimulatedChannel(before_second)

    def connect(**kwargs):
        attempts.append(kwargs["host"])
        if kwargs["host"] == "192.0.2.1":
            raise OSError("simulated connection unavailable")
        return channel

    monkeypatch.setattr(netmiko_connection, "ConnectHandler", connect)
    collector = OnlineMrCollector(config, store, v2_switch_history=bridge)
    collector.start()
    # Drive the actual production scheduling path for one poll. The independent
    # terminal monitor is deliberately not exercised by this test.
    monkeypatch.setattr(collector, "_start_terminal_monitor_thread", lambda: None)
    collector.run_forever(snapshot_callback=lambda _snapshot: collector.request_stop())
    assert collector.stats.switch_history_success == 1

    assert attempts == ["192.0.2.1", "192.0.2.2"] * 2
    assert replay(root, binding.backup, 2).capture.payload == HISTORY.encode()
    response = replay(root, binding.backup, 2)
    assert response.capture.format is CaptureFormat.CLI_RESPONSE_TEXT
    assert response.capture.role is TargetRole.BACKUP
    assert response.selector == "switch_history" and response.attempt == 1
    assert response.host_received_ns > 0
    with pytest.raises(FileNotFoundError):
        replay(root, binding.primary, 1)
    for path in root.rglob("*.json"):
        assert SECRETS.encode() not in path.read_bytes()


def test_partial_primary_is_durable_then_backup_and_legacy_processing_failure(scope, monkeypatch):
    root, store, config, binding = scope
    bridge = MrSwitchHistoryCapture(root, binding)
    switched = False

    def fail_on_history(command):
        nonlocal switched
        if command == HISTORY_COMMAND:
            switched = True
            raise OSError(SECRETS)

    def connect(**kwargs):
        if kwargs["host"] == "192.0.2.1":
            if switched:
                raise OSError("primary unavailable")
            return SimulatedChannel(fail_on_history)
        return SimulatedChannel()

    monkeypatch.setattr(netmiko_connection, "ConnectHandler", connect)
    collector = OnlineMrCollector(config, store, v2_switch_history=bridge, sleeper=lambda _: None)
    collector.start()
    try:
        assert collector.run_once(TASK_SWITCH_HISTORY) == -1
        assert collector.stats.reconnect_count == 1
        assert replay(root, binding.primary, 1).capture.role is TargetRole.PRIMARY
        with pytest.raises(FileNotFoundError):
            replay(root, binding.primary, 2)

        def broken_projection(*_):
            assert replay(root, binding.backup, 1).capture.payload == CLOCK.encode()
            assert replay(root, binding.backup, 2).capture.payload == HISTORY.encode()
            raise ValueError(SECRETS)

        monkeypatch.setattr(collector, "_persist_task_result", broken_projection)
        assert collector.run_once(TASK_SWITCH_HISTORY) == -1
        assert collector.stats.reconnect_count == 1 and collector.stats.parse_failed == 1
        assert replay(root, binding.primary, 1).capture.payload == CLOCK.encode()
    finally:
        collector.stop()


def test_scope_and_storage_denial_precede_next_command(scope, monkeypatch):
    root, store, config, binding = scope
    bridge = MrSwitchHistoryCapture(root, binding)
    monkeypatch.setattr(netmiko_connection, "ConnectHandler", lambda **_: pytest.fail("wrong scope reached adapter"))
    for wrong in (replace(config, site="other-line"), replace(config, device_id=999)):
        with pytest.raises(MrV2CaptureBlocked, match="site and device"):
            OnlineMrCollector(wrong, store, v2_switch_history=bridge).start()
    channel = SimulatedChannel()
    monkeypatch.setattr(netmiko_connection, "ConnectHandler", lambda **_: channel)
    collector = OnlineMrCollector(config, store, v2_switch_history=bridge)
    collector.start()
    try:
        clone = MrSwitchHistoryCapture(root, binding)
        with pytest.raises(MrV2CaptureBlocked, match="already claimed"):
            OnlineMrCollector(config, store, v2_switch_history=clone).start()
        monkeypatch.setattr(FileReceiptSink, "commit", lambda *_: (_ for _ in ()).throw(OSError("disk full")))
        with pytest.raises(MrV2CaptureBlocked, match="durability"):
            collector.run_once(TASK_SWITCH_HISTORY)
        assert channel.commands[-1] == "display clock" and HISTORY_COMMAND not in channel.commands
        assert collector.stats.reconnect_count == 0
    finally:
        collector.stop()


def test_completed_text_is_durable_even_when_user_cancel_arrives_during_read(scope, monkeypatch):
    root, store, config, binding = scope
    bridge = MrSwitchHistoryCapture(root, binding)

    def simulation(command):
        if command == "display clock":
            collector.request_stop()

    channel = SimulatedChannel(simulation)
    monkeypatch.setattr(netmiko_connection, "ConnectHandler", lambda **_: channel)
    collector = OnlineMrCollector(config, store, v2_switch_history=bridge)
    collector.start()
    try:
        assert collector.run_once(TASK_SWITCH_HISTORY) == -1
        assert replay(root, binding.primary, 1).capture.payload == CLOCK.encode()
        assert HISTORY_COMMAND not in channel.commands
        assert collector.stats.reconnect_count == 0
    finally:
        collector.stop()


def test_projection_does_not_overwrite_confirmed_bytes_when_primary_retries(scope, monkeypatch):
    root, store, config, binding = scope
    bridge = MrSwitchHistoryCapture(root, binding)
    dropped = False

    def simulate(command):
        nonlocal dropped
        if command == HISTORY_COMMAND and not dropped:
            dropped = True
            raise OSError("once")

    monkeypatch.setattr(netmiko_connection, "ConnectHandler", lambda **_: SimulatedChannel(simulate))
    collector = OnlineMrCollector(config, store, v2_switch_history=bridge)
    collector.start()
    try:
        assert collector.run_once(TASK_SWITCH_HISTORY) == -1
        assert collector.run_once(TASK_SWITCH_HISTORY) > 0
        with pytest.raises(FileNotFoundError):
            replay(root, binding.primary, 2)
        assert replay(root, binding.primary, 1).capture.payload == CLOCK.encode()
        assert replay(root, binding.primary, 3).capture.payload == CLOCK.encode()
        assert replay(root, binding.primary, 4).capture.payload == HISTORY.encode()
    finally:
        collector.stop()


class SimulatedMeshShell(SimulatedChannel):
    def __init__(self, chunks, on_read=None):
        super().__init__()
        self.chunks = iter(chunks)
        self.on_read = on_read
        self.repeat_commands = []
        self.closed = False
        self.reads = 0

    def write_channel(self, message):
        self.repeat_commands.append(message)

    def read_channel(self):
        self.reads += 1
        fragment = next(self.chunks)
        if self.on_read:
            self.on_read(self.reads)
        return fragment

    def disconnect(self):
        self.closed = True


def mesh_only(config):
    return replace(config, tasks=replace(config.tasks, mesh_link=True, switch_history=False))


def test_actual_mesh_repeat_raw_before_legacy_event_and_ordered_seal_on_stop(scope, monkeypatch):
    from netconsole.models.online_mr_models import STATE_STOPPED
    from netconsole.services.online_mr.v2_mesh_stream import MrMeshStreamCapture, SELECTOR

    root, store, config, binding = scope
    captured = MrMeshStreamCapture(root, binding)
    collector = OnlineMrCollector(mesh_only(config), store, v2_mesh_stream=captured)
    # Splits within a semantic MESH line intentionally: neither read is a network frame or whole command.
    raw_fragments = ("[链路] A\r\nPartial ", "continuation\r\nnext")
    channel = SimulatedMeshShell(raw_fragments,
                                 lambda reads: collector.request_stop() if reads == len(raw_fragments) else None)
    attempts = []

    def connect(**kwargs):
        attempts.append(kwargs["host"])
        if kwargs["host"] == "192.0.2.1":
            raise OSError("simulated primary unavailable")
        return channel

    monkeypatch.setattr(netmiko_connection, "ConnectHandler", connect)
    monkeypatch.setattr(collector, "_start_terminal_monitor_thread", lambda: None)
    seen = []
    sink = FileReceiptSink(root, binding.backup)

    def legacy_event(event):
        seen.append(event.raw)
        n = captured.confirmed_fragments
        assert n >= 1
        assert sink.replay(ObservationKey(binding.backup, n)).received.capture.payload == raw_fragments[n-1].encode()

    collector.run_forever(stream_event_callback=legacy_event)
    assert collector.status == STATE_STOPPED and channel.closed and len(seen) >= 3
    assert attempts == ["192.0.2.1", "192.0.2.2"] * 2
    assert channel.repeat_commands == ["display clock\n", "display wlan mesh-link\n", "repeat 2 delay 1\n", "\x03"]
    for i, original in enumerate(raw_fragments, 1):
        r = replay(root, binding.backup, i)
        assert r.selector == SELECTOR and r.capture.role is TargetRole.BACKUP
        assert r.capture.format is CaptureFormat.CLI_STREAM_FRAGMENT and r.capture.payload == original.encode()
    seal = sink.verify_seal()
    assert seal.confirmed_count == 2 and seal.raw_byte_count == sum(len(s.encode()) for s in raw_fragments)
    assert seal.source_descriptor_sha256
    with pytest.raises(FileNotFoundError):
        replay(root, binding.primary, 1)


@pytest.mark.parametrize("failure", ["sink", "fragment", "legacy", "disconnect", "resource_cap"])
def test_mesh_repeat_preserves_prior_raw_and_never_falls_back_or_false_seals(failure, scope, monkeypatch):
    from netconsole.models.online_mr_models import STATE_FAILED
    from netconsole.services.online_mr import v2_mesh_stream as mesos
    from netconsole.services.online_mr.v2_mesh_stream import MrMeshStreamCapture

    if failure == "resource_cap":
        monkeypatch.setattr(mesos, "_MAX_GENERATION_FRAGMENTS", 1)
    root, store, config, binding = scope
    capture = MrMeshStreamCapture(root, binding)
    collector = OnlineMrCollector(mesh_only(config), store, v2_mesh_stream=capture)
    chunks = ["first\r\n", b"invalid-untyped-chunk" if failure == "fragment" else "second\r\n"]

    def interruption(i):
        if i == 2 and failure == "disconnect":
            raise ConnectionError(SECRETS)

    channel = SimulatedMeshShell(chunks, interruption)
    monkeypatch.setattr(netmiko_connection, "ConnectHandler", lambda **_: channel)
    monkeypatch.setattr(collector, "_start_terminal_monitor_thread", lambda: None)
    original = FileReceiptSink.commit

    def commit(self, item):
        if item.key.sequence == 2 and failure == "sink":
            raise OSError(SECRETS)
        return original(self, item)

    monkeypatch.setattr(FileReceiptSink, "commit", commit)
    events = []

    def legacy_event(event):
        events.append(event.raw)
        if failure == "legacy":
            raise TypeError(SECRETS)

    collector.run_forever(stream_event_callback=legacy_event)
    assert collector.status == STATE_FAILED and channel.closed
    assert capture.confirmed_fragments == 1
    assert events == ["first"] and channel.repeat_commands.count("display wlan mesh-link\n") == 1
    assert channel.reads == (1 if failure == "legacy" else 2)
    assert replay(root, binding.primary, 1).capture.payload == b"first\r\n"
    assert replay(root, binding.primary, 1).capture.role is TargetRole.PRIMARY
    with pytest.raises(FileNotFoundError):
        replay(root, binding.primary, 2)
    with pytest.raises(FileNotFoundError):
        FileReceiptSink(root, binding.primary).verify_seal()
