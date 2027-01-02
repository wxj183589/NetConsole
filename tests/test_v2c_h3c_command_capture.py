from __future__ import annotations

import os
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event

import pytest

from netconsole.adapters import trackside_switch
from netconsole.adapters.trackside_switch import H3CTracksideSwitchAdapter
from netconsole.models.device import Device
from netconsole.services.h3c_command_journal import (
    IsolatedH3CJournal,
    isolated_factory_from_environment,
)
from netconsole.services.netmiko_connection import CommandCancelled
from netconsole.services.rail_transit import trackside_optical_collection as service

SCOPE = ("site-demo", "session-demo", "386de663-b111-49e8-ae0d-573c3ce92321")
COMMANDS = (
    "screen-length disable",
    "display interface brief",
    "display transceiver diagnosis interface",
    "display lldp neighbor-information list",
)


class SimulatedChannel:
    def __init__(self, action):
        self.commands = []
        self.action = action
        self.closed = False

    def send_command_timing(self, command, **kwargs):
        self.commands.append(command)
        return self.action(len(self.commands))

    def disconnect(self):
        self.closed = True


@pytest.fixture
def workspace(monkeypatch):
    if os.name != "posix":
        pytest.skip("isolated H3C command journal requires POSIX directory fsync")
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    with TemporaryDirectory(prefix="nc-v2c-h3c-", dir="/tmp") as root:
        yield Path(root)


def dev():
    return Device(
        device_uuid=SCOPE[2], name="test-switch", device_vendor="H3C", device_type="SW"
    )


def test_product_worker_failure_preserves_completed_text_and_failure_class(
    workspace, monkeypatch
):
    journal = IsolatedH3CJournal(workspace)

    def action(n):
        if n > 1:
            assert IsolatedH3CJournal(workspace).read(*SCOPE, n - 1).text == (
                "第一\r\n" if n == 2 else ""
            )
        if n == 3:
            raise ConnectionError("private diagnostic omitted")
        return "第一\r\n" if n == 1 else ""

    channel = SimulatedChannel(action)
    monkeypatch.setattr(
        service.netmiko_connection, "ConnectHandler", lambda **kw: channel
    )
    monkeypatch.setattr(service, "build_netmiko_params", lambda _: {})
    monkeypatch.setattr(service, "choose_connection_target", lambda _: None)
    target = service.TracksideOpticalTarget(
        "test-target",
        "test-switch",
        "192.0.2.41",
        22,
        "SSH",
        "switch",
        "group",
        dev(),
        device_uuid=SCOPE[2],
    )
    result = service._collect_one_target(
        target,
        site_name=SCOPE[0],
        collection_session_id=SCOPE[1],
        h3c_response_sink_factory=journal.bind,
    )
    assert not result.success and result.error_type == "ConnectionError"
    assert channel.closed and channel.commands == list(COMMANDS[:3])
    first, second, err = (journal.read(*SCOPE, i) for i in (1, 2, 3))
    assert first.text == "第一\r\n" and first.capture_format == "cli_response_text"
    assert second.text == "" and second.failure_type is None and second.attempt == 1
    assert not first.device_time and first.observed_at_utc.endswith("+00:00")
    assert (
        err.text is None
        and err.failure_type == "ConnectionError"
        and err.page_count is None
    )
    with pytest.raises(FileNotFoundError):
        journal.read(*SCOPE, 4)
    journal.bind(*SCOPE)(first)  # exact replay is idempotent
    with pytest.raises(ValueError, match="conflict"):
        journal.bind(*SCOPE)(replace(first, text="changed"))
    with pytest.raises(FileNotFoundError):
        journal.read("another-site", *SCOPE[1:], 1)


def test_cancel_on_completed_response_still_durable(workspace):
    stop = Event()
    journal = IsolatedH3CJournal(workspace)

    def action(n):
        if n == 2:
            stop.set()
        return f"{n}"

    channel = SimulatedChannel(action)
    with pytest.raises(CommandCancelled):
        H3CTracksideSwitchAdapter(dev()).collect(
            channel, response_sink=journal.bind(*SCOPE), cancel_check=stop.is_set
        )
    assert channel.commands == list(COMMANDS[:2])
    assert [journal.read(*SCOPE, i).text for i in (1, 2)] == ["1", "2"]


def test_parser_failure_and_disk_failure(workspace, monkeypatch):
    journal = IsolatedH3CJournal(workspace)

    def bad_parser(text):
        assert journal.read(*SCOPE, 4).command == COMMANDS[3]
        raise LookupError("bad parser")

    monkeypatch.setattr(trackside_switch, "parse_h3c_interfaces", bad_parser)
    with pytest.raises(LookupError, match="bad parser"):
        H3CTracksideSwitchAdapter(dev()).collect(
            SimulatedChannel(str), response_sink=journal.bind(*SCOPE)
        )
    different = (SCOPE[0], "another-session", SCOPE[2])

    def reject(event):
        if event.sequence == 2:
            raise OSError("disk full")
        journal.bind(*different)(event)

    channel = SimulatedChannel(str)
    with pytest.raises(OSError, match="disk full"):
        H3CTracksideSwitchAdapter(dev()).collect(channel, response_sink=reject)
    assert (
        channel.commands == list(COMMANDS[:2])
        and journal.read(*different, 1).text == "1"
    )
    with pytest.raises(FileNotFoundError):
        journal.read(*different, 2)


def test_guarded_opt_in(workspace, monkeypatch):
    from netconsole.core.paths import PathResolver

    paths = PathResolver()
    assert (
        isolated_factory_from_environment(paths, "demo", paths.site_db_path("demo"))
        is None
    )
    monkeypatch.setenv("NETCONSOLE_V2_H3C_CAPTURE_ROOT", str(workspace))
    monkeypatch.setenv("NETCONSOLE_V2_H3C_SITE_KEY", "demo")
    assert callable(
        isolated_factory_from_environment(paths, "demo", paths.site_db_path("demo"))
    )
    with pytest.raises(ValueError):
        isolated_factory_from_environment(paths, "not-demo", paths.site_db_path("demo"))
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "1")
    with pytest.raises(ValueError):
        isolated_factory_from_environment(paths, "demo", paths.site_db_path("demo"))


def test_process_exit_after_ack_recovers_from_disk(workspace):
    import multiprocessing
    import os

    def run():
        def stop_on_third(n):
            if n == 3:
                os._exit(43)
            return f"r{n}"

        H3CTracksideSwitchAdapter(dev()).collect(
            SimulatedChannel(stop_on_third),
            response_sink=IsolatedH3CJournal(workspace).bind(*SCOPE),
        )

    proc = multiprocessing.get_context("fork").Process(target=run)
    proc.start()
    proc.join(timeout=10)
    assert proc.exitcode == 43
    reopened = IsolatedH3CJournal(workspace)
    for seq in (1, 2):
        event = reopened.read(*SCOPE, seq)
        assert event.text == f"r{seq}"
        reopened.bind(*SCOPE)(event)
    with pytest.raises(FileNotFoundError):
        reopened.read(*SCOPE, 3)


@pytest.mark.parametrize(
    ("transport", "netmiko_driver", "port"),
    [("SSH", "hp_comware", 22), ("Telnet", "hp_comware_telnet", 23)],
)
def test_actual_product_service_selects_opt_in_without_injected_sink(
    workspace,
    monkeypatch,
    tmp_path,
    transport,
    netmiko_driver,
    port,
):
    from netconsole.core.database import Database
    from netconsole.core.paths import PathResolver
    from netconsole.repositories.device_group_repository import DeviceGroupRepository
    from netconsole.repositories.device_repository import DeviceRepository

    monkeypatch.setenv("NETCONSOLE_DATA_ROOT", str(tmp_path))
    monkeypatch.setenv("NETCONSOLE_V2_H3C_CAPTURE_ROOT", str(workspace))
    monkeypatch.setenv("NETCONSOLE_V2_H3C_SITE_KEY", "demo")
    db = Database(tmp_path / "sites/demo/db/devices.db")
    db.initialize()
    repo = DeviceRepository(db)
    station = DeviceGroupRepository(db, "demo").create("车站")
    device = repo.create(
        Device(
            name="模拟交换机",
            group_id=station.id,
            device_type="SW",
            device_vendor="H3C",
            primary_address="192.0.2.41",
            ssh_enabled=int(transport == "SSH"),
            ssh_username="test",
            ssh_password="fixture",
            ssh_port=22,
            telnet_enabled=int(transport == "Telnet"),
            telnet_username="test",
            telnet_password="fixture",
            telnet_port=23,
        )
    )
    decoded_responses = [f"示例响应 {n}\r\n" for n in (1, 2, 3, 4)]
    channel = SimulatedChannel(lambda n: decoded_responses[n - 1])
    connection_attempts = []

    def fake_connect(**kwargs):
        connection_attempts.append(kwargs)
        return channel

    # Replace only the last constructor, not the actual configuration/transport selector.
    monkeypatch.setattr(service.netmiko_connection, "ConnectHandler", fake_connect)
    result = service.collect_trackside_optical(
        repo, "demo", PathResolver(tmp_path), [], concurrency=1
    )
    assert result.success_count == 1 and result.failed_count == 0 and channel.closed
    assert channel.commands == list(COMMANDS)
    [attempt] = connection_attempts
    assert (
        attempt["_netconsole_protocol"],
        attempt["device_type"],
        attempt["port"],
    ) == (transport, netmiko_driver, port)
    assert attempt["host"] == "192.0.2.41"
    reopened = IsolatedH3CJournal(workspace)
    receipts = [
        reopened.read("demo", result.session_id, str(device.device_uuid), n)
        for n in (1, 2, 3, 4)
    ]
    assert [item.transport for item in receipts] == [transport] * 4
    assert [item.command for item in receipts] == list(COMMANDS)
    assert [item.text for item in receipts] == decoded_responses
    assert all(
        item.capture_format == "cli_response_text" and item.failure_type is None
        for item in receipts
    )
