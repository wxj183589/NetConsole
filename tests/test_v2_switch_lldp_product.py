"""Actual Device Task Center standalone LLDP worker; no real client invocation."""

from __future__ import annotations

import json
import os
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from uuid import UUID

import pytest

from netconsole.core.database import Database
from netconsole.core.paths import PathResolver
from netconsole.core.runtime_environment import repository_workspace_root
from netconsole.core.v2_identity_contract import ObservationKey, StreamKey
from netconsole.models.device import Device
from netconsole.parsers.h3c import lldp_parser
from netconsole.repositories.device_repository import DeviceRepository
from netconsole.services import device_task_service as tasks
from netconsole.services.job_center.job_context import (
    BackgroundTaskCancelled,
    JobContext,
)
from netconsole.services.switch_lldp_v2 import SwitchLldpV2Port
from netconsole.storage.v2_collection_file_raw import FileReceiptSink


_COMMANDS = (
    "display lldp neighbor-information list",
    "display lldp neighbor-information verbose",
)
_LIST = (
    "<TEST-SW>display lldp neighbor-information list\r\n"
    "Local Interface    Neighbor Sysname    Neighbor Interface    Management Address\r\n"
    "GE1/0/1            NEIGHBOR            GE1/0/2               192.0.2.20\r\n"
    "<TEST-SW>\r\n"
)
_VERBOSE = "中国·端口示例\r\n"
_PATH = ("demo", str(UUID(int=71)))
_DEVICE = "0b7aef6a-deaa-4303-bb31-0e144b3167f8"


class FakeConnection:
    def __init__(self, observer=None, outputs=(_LIST, _VERBOSE)):
        self.commands = []
        self.closed = False
        self.observer = observer
        self.outputs = outputs

    def send_command_timing(self, command, **_options):
        self.commands.append(command)
        if self.observer:
            self.observer(command)
        result = self.outputs[len(self.commands) - 1]
        if isinstance(result, Exception):
            raise result
        return result

    def disconnect(self):
        self.closed = True


@pytest.fixture
def isolated(monkeypatch):
    if os.name != "posix":
        pytest.skip("POSIX private V2 receipt store")
    task = (
        repository_workspace_root() / "test-data" / "NetConsole" / "_runs" / "c10-lldp"
    )
    task.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=task) as work:
        root = Path(work)
        active = root / "active"
        monkeypatch.setenv("NETCONSOLE_DATA_ROOT", str(active))
        monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
        monkeypatch.setattr(
            tasks,
            "run_netmiko_with_retry",
            lambda *_a, **_kw: pytest.fail("live connection attempted"),
        )
        paths = PathResolver(root / "app", active)
        database = Database(paths.site_db_path("demo"))
        database.initialize()
        dev = DeviceRepository(database).create(
            Device(
                device_uuid=_DEVICE,
                name="TEST SW",
                primary_address="192.0.2.11",
                device_type="SW",
                device_vendor="H3C",
            ),
        )
        ctx = JobContext(
            job_id="lldp-task-1",
            task_type=tasks.DEVICE_TASK_TYPE,
            params={
                "site_name": "demo",
                "kind": "lldp",
                "device_uuids": [dev.device_uuid],
                "concurrency": 1,
            },
            progress_callback=None,
            should_cancel=lambda: False,
            paths=paths,
        )

        def port(connection):
            return SwitchLldpV2Port(
                *_PATH,
                str(dev.device_uuid),
                _DEVICE,
                root / "v2-capture",
                lambda: connection,
            )

        yield ctx, port


def _replay(port, count):
    [descriptor] = list(port.capture_root.glob("*/source.json"))
    scope = json.loads(descriptor.read_bytes())
    stream = StreamKey(**scope["stream"])
    sink = FileReceiptSink(port.capture_root, stream)
    assert stream.site_id == port.site_uuid
    assert scope["metadata"]["device_key"] == port.device_key
    return [
        sink.replay(ObservationKey(stream, n)).received for n in range(1, count + 1)
    ]


def test_real_worker_acknowledges_list_before_verbose_and_both_before_parser(
    isolated, monkeypatch
):
    context, factory = isolated

    def before_command(command):
        if command == _COMMANDS[1]:
            [event] = _replay(port, 1)
            assert event.capture.payload == _LIST.encode()

    conn = FakeConnection(before_command)
    port = factory(conn)
    old = lldp_parser.parse_lldp_neighbors

    def parse(list_output, verbose_output):
        left, right = _replay(port, 2)
        assert (
            left.selector == "switch_lldp_list"
            and right.selector == "switch_lldp_verbose"
        )
        assert (
            left.capture.format.value
            == right.capture.format.value
            == "cli_response_text"
        )
        assert (
            left.capture.payload == _LIST.encode()
            and right.capture.payload == _VERBOSE.encode()
        )
        assert left.key != right.key
        return old(list_output, verbose_output)

    monkeypatch.setattr(lldp_parser, "parse_lldp_neighbors", parse)
    result = tasks.run_device_maintenance_collection(context, lldp_v2_port=port)
    assert result["business_status"] == "SUCCESS"
    item = result["items"][0]
    assert (
        item["record_count"] == 1 and item["records"][0]["neighbor_ip"] == "192.0.2.20"
    )
    assert conn.closed and tuple(conn.commands) == _COMMANDS


@pytest.mark.parametrize("cancel", [True, False])
def test_cancel_or_late_transport_failure_does_not_erase_first_receipt(
    isolated, cancel
):
    context, factory = isolated
    stop = Event()

    def before_command(command):
        if cancel and command == _COMMANDS[0]:
            stop.set()

    conn = FakeConnection(
        before_command, outputs=(_LIST, EOFError("mock transport closed"))
    )
    port = factory(conn)
    context = replace(context, should_cancel=stop.is_set)
    if cancel:
        with pytest.raises(BackgroundTaskCancelled):
            tasks.run_device_maintenance_collection(context, lldp_v2_port=port)
        assert tuple(conn.commands) == _COMMANDS[:1]
    else:
        result = tasks.run_device_maintenance_collection(context, lldp_v2_port=port)
        assert result["business_status"] == "PARTIAL_SUCCESS"
        assert result["items"][0]["record_count"] == 1
    [event] = _replay(port, 1)
    assert event.capture.payload == _LIST.encode() and conn.closed
    with pytest.raises(FileNotFoundError):
        _replay(port, 2)


def test_second_receipt_failure_refuses_business_result(isolated, monkeypatch):
    context, factory = isolated
    conn = FakeConnection()
    port = factory(conn)
    commit = FileReceiptSink.commit

    def disk_failure(sink, item):
        if item.key.sequence == 2:
            raise OSError("this private failure should not escape")
        return commit(sink, item)

    monkeypatch.setattr(FileReceiptSink, "commit", disk_failure)
    monkeypatch.setattr(
        lldp_parser,
        "parse_lldp_neighbors",
        lambda *_: pytest.fail("unacknowledged response reached parser"),
    )
    result = tasks.run_device_maintenance_collection(context, lldp_v2_port=port)
    assert result["business_status"] == "FAILED"
    assert "LLDP_V2_RECEIPT_FAILED" in result["primary_failure_reason"]
    assert "private failure" not in result["primary_failure_reason"]
    assert conn.closed and _replay(port, 1)[0].capture.payload == _LIST.encode()


def test_unpinned_target_or_other_task_never_calls_mock_factory(isolated):
    context, factory = isolated
    port = replace(
        factory(FakeConnection()),
        simulated_connection=lambda: pytest.fail("mock transport unexpectedly opened"),
    )
    for params in (
        {**context.params, "kind": "configuration"},
        {**context.params, "site_name": "other"},
        {**context.params, "device_uuids": ["other-device"]},
    ):
        with pytest.raises(PermissionError):
            tasks.run_device_maintenance_collection(
                replace(context, params=params), lldp_v2_port=port
            )
    assert not port.capture_root.exists()
