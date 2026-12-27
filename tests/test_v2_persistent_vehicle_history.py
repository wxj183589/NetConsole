from contextlib import contextmanager
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient

from netconsole.backend.v2_persistent_vehicle_history import (
    _assignment_status, _read_fact, _read_vehicle_history_page,
    install_persistent_vehicle_history_route,
)
from netconsole.backend.desktop_session import DesktopSessionMiddleware


def assignment(assignment_id=11, vehicle_id=7, start="2026-12-01T00:00:00.000Z", finish=None):
    return {
        "assignment_id": assignment_id, "vehicle_id": vehicle_id, "fleet_code": f"T-{vehicle_id}",
        "device_id": 21, "address_id": 23, "role": "PRIMARY",
        "effective_from": start, "effective_until": finish,
    }


def test_vehicle_history_assignment_join_is_exact_and_half_open():
    selected = assignment()
    matched = _assignment_status(
        (selected,), vehicle_id=7, device_id=21, address_id=23, role="PRIMARY",
        received_at="2026-12-01T00:00:00.000Z",
    )
    boundary = _assignment_status(
        (assignment(finish="2026-12-02T00:00:00.000Z"),), vehicle_id=7, device_id=21,
        address_id=23, role="PRIMARY", received_at="2026-12-02T00:00:00.000Z",
    )
    other_role = _assignment_status(
        (selected,), vehicle_id=7, device_id=21, address_id=23, role="BACKUP",
        received_at="2026-12-01T12:00:00.000Z",
    )

    assert matched == {
        "status": "MATCHED", "vehicle_id": 7, "fleet_code": "T-7",
        "assignment_ids": [11],
    }
    assert boundary["status"] == "UNASSIGNED"
    assert other_role["status"] == "UNASSIGNED"


def test_vehicle_history_assignment_join_exposes_overlapping_identity_as_ambiguous():
    result = _assignment_status(
        (assignment(11, 7), assignment(12, 8)), vehicle_id=7, device_id=21, address_id=23,
        role="PRIMARY", received_at="2026-12-02T00:00:00.000Z",
    )

    assert result == {
        "status": "AMBIGUOUS", "vehicle_id": None, "fleet_code": None,
        "assignment_ids": [11, 12],
    }


def test_quick_ping_history_fact_keeps_exact_source_and_raw_receipt_reference(monkeypatch):
    target = SimpleNamespace(device_id=21, address_id=23, role="PRIMARY", source_id=31, generation_id=41)
    probes = (SimpleNamespace(
        outcome="REPLY", rtt_ms=1.5, receipt_sha256="a" * 64,
        received_at="2026-12-01T00:01:00.000Z",
    ),)
    monkeypatch.setattr(
        "netconsole.backend.v2_persistent_vehicle_history.read_enrolled_quick_ping_completion",
        lambda *args, **kwargs: (((target, probes, "192.0.2.1"), "NATIVE_CAPTURE")
                                 if kwargs.get("include_origin") else (target, probes, "192.0.2.1")),
    )
    item = SimpleNamespace(
        task_id=51, collection_id=61, capture_launch_id="b" * 32, sequence=0,
        device_id=21, address_id=23, role="PRIMARY", source_id=31, generation_id=41,
        received_at="2026-12-01T00:01:00.000Z",
    )

    fact = _read_fact(object(), object(), object(), item, kind="QUICK_PING")

    assert fact == {
        "kind": "QUICK_PING", "outcome": "REPLY", "rtt_ms": 1.5,
        "receipt_sha256": "a" * 64, "origin": "NATIVE_CAPTURE",
        "task_id": 51, "session_id": 61, "capture_launch_id": "b" * 32, "sequence": 0,
    }


def test_quick_ping_history_rejects_a_fact_from_another_exact_identity(monkeypatch):
    import pytest

    target = SimpleNamespace(device_id=21, address_id=23, role="PRIMARY", source_id=31, generation_id=41)
    probe = SimpleNamespace(outcome="REPLY", rtt_ms=1.5, receipt_sha256="a" * 64,
                            received_at="2026-12-01T00:01:00.000Z")
    monkeypatch.setattr(
        "netconsole.backend.v2_persistent_vehicle_history.read_enrolled_quick_ping_completion",
        lambda *args, **kwargs: ((target, (probe,), "192.0.2.1"), "NATIVE_CAPTURE"),
    )
    item = SimpleNamespace(
        task_id=51, collection_id=61, capture_launch_id="b" * 32, sequence=0,
        device_id=21, address_id=23, role="PRIMARY", source_id=99, generation_id=41,
        received_at=probe.received_at,
    )

    with pytest.raises(ValueError, match="exact History index item"):
        _read_fact(object(), object(), object(), item, kind="QUICK_PING")


def test_heartbeat_history_fact_reads_exact_task_binding_and_receipt(monkeypatch):
    import netconsole.backend.v2_persistent_vehicle_history as history

    row = [None] * 14
    row[11], row[12], row[-1] = "NO_REPLY", None, "c" * 64
    binding = SimpleNamespace(task_id=51)
    selected = {}
    monkeypatch.setattr(history, "read_enrolled_heartbeat_fact",
                        lambda *args, **kwargs: (row, "NATIVE_CAPTURE"))
    def read_binding(site, **kwargs):
        selected.update(kwargs)
        return binding
    monkeypatch.setattr(history, "read_completed_heartbeat_raw_binding", read_binding)
    item = SimpleNamespace(
        collection_id=61, sequence=2, source_id=31, generation_id=41, device_id=21, address_id=23,
        role="BACKUP", received_utc="2026-12-01T00:01:00.000Z", received_at="local display time",
    )

    fact = _read_fact(SimpleNamespace(active=lambda: True), object(), object(), item, kind="HEARTBEAT")

    assert selected == {
        "run_id": 61, "sequence": 2, "source_id": 31, "generation_id": 41,
        "device_id": 21, "address_id": 23, "role": "BACKUP", "receipt_sha256": "c" * 64,
    }
    assert fact == {
        "kind": "HEARTBEAT", "outcome": "NO_REPLY", "rtt_ms": None,
        "receipt_sha256": "c" * 64, "origin": "NATIVE_CAPTURE",
        "task_id": 51, "run_id": 61, "sequence": 2,
    }


def test_vehicle_history_page_releases_catalog_guard_before_raw_cold_read(monkeypatch):
    import netconsole.backend.v2_persistent_vehicle_history as history

    assignment_row = assignment()
    assignment_row.update(assignment_id=81, vehicle_id=7, device_id=21, address_id=23)
    item = SimpleNamespace(
        received_at="2026-12-01T00:01:00.000Z", received_utc="2026-12-01T00:01:00.000Z",
        source_id=31, generation_id=41, device_id=21, address_id=23, role="PRIMARY",
        capture_launch_id="b" * 32,
        cursor=lambda: SimpleNamespace(received_utc="2026-12-01T00:01:00.000Z", collection_id=61, sequence=0),
    )
    monkeypatch.setattr(history, "_read_assignment", lambda *args, **kwargs: assignment_row)
    monkeypatch.setattr(history, "read_enrolled_history_index", lambda *args, **kwargs: ((item,), False))
    monkeypatch.setattr(history, "_read_overlapping_assignments", lambda *args, **kwargs: (assignment_row,))
    monkeypatch.setattr(history, "_read_fact", lambda *args, **kwargs: {
        "kind": "QUICK_PING", "task_id": 51, "session_id": 61,
        "capture_launch_id": "b" * 32, "sequence": 0, "receipt_sha256": "a" * 64,
    })
    site = SimpleNamespace(active=lambda: True, transaction_guard=lambda: _Guard())

    page = _read_vehicle_history_page(
        site, object(), object(), site_id=41, launch_id="b" * 32, vehicle_id=7, assignment_id=81,
        kind="QUICK_PING", received_from="2026-12-01T00:00:00.000Z",
        received_before="2026-12-02T00:00:00.000Z", cursor=None, limit=32,
    )

    assert page["items"][0]["vehicle_location"]["status"] == "MATCHED"
    assert page["items"][0]["raw_ref"]["task_id"] == 51


class _Guard:
    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False


def test_vehicle_history_route_requires_desktop_auth_exact_scope_and_reaches_native_reader(monkeypatch):
    import netconsole.backend.v2_persistent_vehicle_history as history

    enrollment = SimpleNamespace(site_id=41)
    site = SimpleNamespace()
    admission = SimpleNamespace()
    @contextmanager
    def hold_site():
        yield site, object(), object()
    admission.hold_site = hold_site
    selected = {}

    def read_page(actual_site, root, held, **kwargs):
        assert actual_site is site
        selected.update(kwargs)
        return {
            "site_id": 41, "launch_id": "b" * 32, "vehicle_id": kwargs["vehicle_id"],
            "assignment_id": kwargs["assignment_id"], "kind": kwargs["kind"],
            "received_from": kwargs["received_from"], "received_before": kwargs["received_before"],
            "items": [], "has_more": False, "next_cursor": None,
        }
    monkeypatch.setattr(history, "_read_vehicle_history_page", read_page)
    server = FastAPI()
    server.add_middleware(DesktopSessionMiddleware, token="s" * 32)
    install_persistent_vehicle_history_route(
        server, enrollment, "b" * 32, lease_active=lambda: True, runtime_admission=admission,
    )
    path = "/api/v2/integer/history-index/vehicle-assignment"
    params = {
        "site_id": "41", "requested_launch_id": "b" * 32, "vehicle_id": "7",
        "assignment_id": "11", "kind": "QUICK_PING",
        "received_from": "2026-12-01T00:00:00.000Z",
        "received_before": "2026-12-02T00:00:00.000Z",
    }

    with TestClient(server) as client:
        assert client.get(path, params=params).status_code == 401
        assert client.get(path, params=params | {"site_id": "42"},
                          headers={"x-netconsole-session": "s" * 32}).status_code == 409
        assert client.get(path, params=params | {"requested_launch_id": "c" * 32},
                          headers={"x-netconsole-session": "s" * 32}).status_code == 409
        response = client.get(path, params=params, headers={"x-netconsole-session": "s" * 32})

    assert response.status_code == 200, response.text
    assert response.json()["assignment_id"] == 11
    assert selected == {
        "site_id": 41, "launch_id": "b" * 32, "vehicle_id": 7, "assignment_id": 11,
        "kind": "QUICK_PING", "received_from": params["received_from"],
        "received_before": params["received_before"], "cursor": None, "limit": 32,
    }
