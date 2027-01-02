"""Actual AC manual/resident workers with simulated decoded response transport."""

from __future__ import annotations

import json
import os
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from uuid import UUID

import pytest

from netconsole.core.runtime_environment import repository_workspace_root
from netconsole.core.v2_identity_contract import ObservationKey, StreamKey
from netconsole.services.ac import mesh_link_refresh_service as refresh
from netconsole.services.ac.mesh_link_query_service import AcMeshLinkQueryService
from netconsole.services.ac.mesh_link_resident_polling_service import (
    AcMeshLinkResidentPollingWorkerService,
)
from netconsole.services.ac.mesh_link_v2 import MeshLinkV2Capture
from netconsole.services.job_center.job_context import BackgroundTaskCancelled
from netconsole.storage.v2_collection_file_raw import FileReceiptSink

import test_ac_mesh_link_refresh_service as fixtures
import test_ac_mesh_link_resident_polling as resident


@pytest.fixture
def isolated(monkeypatch):
    if os.name != "posix":
        pytest.skip("POSIX private V2 receipt store")
    task = (
        repository_workspace_root()
        / "test-data"
        / "NetConsole"
        / "_runs"
        / "c08-native"
    )
    task.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=task) as work:
        scope = Path(work)
        monkeypatch.setenv("NETCONSOLE_DATA_ROOT", str(scope / "active"))
        monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
        paths = fixtures._paths(scope / "app")
        capture = MeshLinkV2Capture(
            "site-a", str(UUID(int=43)), "ac-1", str(UUID(int=44)), scope / "v2-capture"
        )
        yield paths, capture


def _scopes(capture):
    return [
        json.loads(p.read_bytes()) for p in capture.capture_root.glob("*/source.json")
    ]


def _receipts(capture, scope, count):
    stream = StreamKey(**scope["stream"])
    sink = FileReceiptSink(capture.capture_root, stream)
    return [
        sink.replay(ObservationKey(stream, n)).received for n in range(1, count + 1)
    ]


def test_real_manual_worker_durability_precedes_next_command_and_v9_parser(
    isolated, monkeypatch
):
    paths, capture = isolated
    output = fixtures.MESH_OUTPUT.replace("\n", "\r\n")
    fixtures_output = fixtures._outputs(output)
    old = refresh.H3CComwareV9VehicleMrMeshLinkParser.parse

    class Connection(fixtures._FakeConnection):
        def send_command(self, command, timeout):
            if command == refresh.MESH_LINK_REFRESH_COMMANDS[-1]:
                [scope] = _scopes(capture)
                [clock] = _receipts(capture, scope, 1)
                assert (
                    clock.capture.payload == fixtures_output["display clock"].encode()
                )
            return super().send_command(command, timeout)

    def parse(parser, text):
        [scope] = _scopes(capture)
        clock, mesh, history = _receipts(capture, scope, 3)
        assert [r.selector for r in (clock, mesh, history)] == [
            "ac_clock",
            "ac_mesh_link_v9",
            "ac_mesh_switch_history",
        ]
        assert mesh.capture.payload == output.encode()
        assert mesh.capture.format.value == "cli_response_text"
        assert mesh.capture.role.value == "UNKNOWN"
        assert "secret-value" not in json.dumps(scope)
        assert scope["metadata"]["controller_uuid"] == capture.controller_uuid
        assert scope["stream"]["site_id"] == capture.site_uuid
        return old(parser, text)

    monkeypatch.setattr(refresh.H3CComwareV9VehicleMrMeshLinkParser, "parse", parse)
    connection = Connection(fixtures_output)
    service = refresh.AcMeshLinkRefreshWorkerService(
        paths, connection_factory=lambda _: connection, v2_capture=capture
    )
    result = service.execute(fixtures._context(paths, include_history=True))
    assert result["records_count"] == 1 and connection.closed
    assert (
        AcMeshLinkQueryService(paths).list_current_links("site-a").items[0].mr_device_id
        == "mr-12"
    )


def test_v5_fallback_captures_both_responses_even_when_invalid(isolated):
    paths, capture = isolated
    invalid_v9 = "% Unrecognized command found at '^' position.\r\n"
    output = fixtures._outputs(invalid_v9)
    output[refresh.MESH_LINK_V5_COMMAND] = "unexpected V5 output\r\n"
    conn = fixtures._FakeConnection(output)
    service = refresh.AcMeshLinkRefreshWorkerService(
        paths, connection_factory=lambda _: conn, v2_capture=capture
    )
    with pytest.raises(RuntimeError):
        service.execute(fixtures._context(paths))
    [scope] = _scopes(capture)
    clock, v9, v5 = _receipts(capture, scope, 3)
    assert (
        v9.capture.payload == invalid_v9.encode() and v9.selector == "ac_mesh_link_v9"
    )
    assert (
        v5.capture.payload == output[refresh.MESH_LINK_V5_COMMAND].encode()
        and v5.selector == "ac_mesh_link_v5"
    )
    assert (
        clock.selector == "ac_clock"
        and not AcMeshLinkQueryService(paths).list_recent_snapshots("site-a").items
    )


def test_write_failure_stops_remaining_commands_and_preserves_prior_snapshot(
    isolated, monkeypatch
):
    paths, capture = isolated
    successful = refresh.AcMeshLinkRefreshWorkerService(
        paths,
        connection_factory=lambda _: fixtures._FakeConnection(fixtures._outputs()),
    )
    old_id = successful.execute(fixtures._context(paths, task_id="good"))["snapshot_id"]
    conn = fixtures._FakeConnection(fixtures._outputs())
    service = refresh.AcMeshLinkRefreshWorkerService(
        paths, connection_factory=lambda _: conn, v2_capture=capture
    )
    real = FileReceiptSink.commit

    def fail_mesh(sink, item):
        if item.key.sequence == 2:
            raise OSError("simulated disk error: secret-value")
        return real(sink, item)

    monkeypatch.setattr(FileReceiptSink, "commit", fail_mesh)
    monkeypatch.setattr(
        refresh.H3CComwareV9VehicleMrMeshLinkParser,
        "parse",
        lambda *_: pytest.fail("unacknowledged response parsed"),
    )
    with pytest.raises(RuntimeError, match="RAW_RECEIPT_FAILED") as result:
        service.execute(
            fixtures._context(paths, task_id="storage-error", include_history=True)
        )
    assert "secret-value" not in str(result.value) and conn.closed
    assert conn.commands == list(refresh.MESH_LINK_REFRESH_COMMANDS)
    [scope] = _scopes(capture)
    assert _receipts(capture, scope, 1)[0].selector == "ac_clock"
    assert (
        AcMeshLinkQueryService(paths).list_recent_snapshots("site-a").items[0].id
        == old_id
    )


@pytest.mark.parametrize("cancel", [False, True])
def test_cancel_or_transport_failure_retains_completed_clock(isolated, cancel):
    paths, capture = isolated
    stop = Event()

    class Connection(fixtures._FakeConnection):
        def send_command(self, command, timeout):
            if not cancel and command == refresh.MESH_LINK_REFRESH_COMMANDS[-1]:
                raise EOFError("simulated closed transport")
            response = super().send_command(command, timeout)
            if cancel and command == refresh.MESH_LINK_REFRESH_COMMANDS[1]:
                stop.set()
            return response

    conn = Connection(fixtures._outputs())
    service = refresh.AcMeshLinkRefreshWorkerService(
        paths, connection_factory=lambda _: conn, v2_capture=capture
    )
    context = replace(fixtures._context(paths), should_cancel=stop.is_set)
    if cancel:
        with pytest.raises(BackgroundTaskCancelled):
            service.execute(context)
    else:
        with pytest.raises(RuntimeError, match="COMMAND_FAILED"):
            service.execute(context)
    [scope] = _scopes(capture)
    assert _receipts(capture, scope, 1)[0].selector == "ac_clock"
    assert (
        conn.closed
        and not AcMeshLinkQueryService(paths).list_recent_snapshots("site-a").items
    )


def test_actual_resident_reuses_connection_but_separates_poll_receipts(isolated):
    paths, capture = isolated
    control, status = resident._control(paths)
    connection = resident._Connection()
    service = AcMeshLinkResidentPollingWorkerService(
        paths,
        connection_factory=lambda _: connection,
        v2_capture=capture,
        jitter_ratio=0,
        wait_slice_seconds=0.02,
    )
    thread, result, errors = resident._run_until(
        service,
        resident._context(paths),
        status,
        lambda row: int(row.get("success_count") or 0) >= 2,
    )
    resident._request_stop(control)
    thread.join(timeout=8)
    assert not errors and not thread.is_alive()
    assert result["connection_state"] == "STOPPED" and connection.closed_count == 1
    scopes = _scopes(capture)
    assert len(scopes) >= 2
    assert len({s["stream"]["source_id"] for s in scopes}) == 1
    assert len({s["stream"]["session_id"] for s in scopes}) == len(scopes)
    for scope in scopes:
        assert scope["metadata"]["source_type"] == "ac_resident_poll"
        assert _receipts(capture, scope, 2)[1].selector == "ac_mesh_link_v9"


def test_wrong_controller_or_default_factory_never_connects(isolated):
    paths, capture = isolated
    wrong = replace(capture, controller_key="another-ac")
    service = refresh.AcMeshLinkRefreshWorkerService(
        paths,
        connection_factory=lambda _: pytest.fail("invalid authority opened connection"),
        v2_capture=wrong,
    )
    with pytest.raises(PermissionError, match="binding"):
        service.execute(fixtures._context(paths))
    service = refresh.AcMeshLinkRefreshWorkerService(paths, v2_capture=capture)
    with pytest.raises(PermissionError, match="simulated"):
        service.execute(fixtures._context(paths))
    assert not _scopes(capture)
