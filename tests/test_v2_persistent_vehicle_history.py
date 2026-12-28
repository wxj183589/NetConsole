from contextlib import contextmanager
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient

from netconsole.backend.desktop_session import DesktopSessionMiddleware
from netconsole.backend.v2_persistent_vehicle_history import (
    _assignment_status,
    _assignment_status_ns,
    _read_fact,
    _read_vehicle_history_page,
    install_persistent_vehicle_history_route,
)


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


def test_vehicle_mr_history_assignment_join_uses_nanosecond_half_open_intervals():
    from netconsole.core.v2_history_index_scope import history_epoch_millis

    start = assignment(11, 7, "2026-12-01T00:00:00.000Z", "2026-12-02T00:00:00.000Z")
    inside_ns = history_epoch_millis("2026-12-01T12:00:00.000Z") * 1_000_000
    boundary_ns = history_epoch_millis("2026-12-02T00:00:00.000Z") * 1_000_000
    matched = _assignment_status_ns(
        (start,), vehicle_id=7, device_id=21, address_id=23, role="PRIMARY",
        received_ns=inside_ns,
    )
    boundary = _assignment_status_ns(
        (start,), vehicle_id=7, device_id=21, address_id=23, role="PRIMARY",
        received_ns=boundary_ns,
    )

    assert matched["status"] == "MATCHED"
    assert boundary["status"] == "UNASSIGNED"


def test_vehicle_mr_history_assignment_join_preserves_overlapping_assignment_ambiguity():
    from netconsole.core.v2_history_index_scope import history_epoch_millis

    rows = (assignment(11, 7), assignment(12, 8))

    result = _assignment_status_ns(
        rows, vehicle_id=7, device_id=21, address_id=23, role="PRIMARY",
        received_ns=history_epoch_millis("2026-12-01T12:00:00.000Z") * 1_000_000,
    )

    assert result == {
        "status": "AMBIGUOUS", "vehicle_id": None, "fleet_code": None,
        "assignment_ids": [11, 12],
    }


def test_vehicle_mr_history_page_uses_exact_native_mesh_identity_and_receipt(monkeypatch):
    import netconsole.backend.v2_persistent_vehicle_history as history
    from netconsole.core.v2_history_index_scope import history_epoch_millis

    selected = assignment(81, 7)
    item = SimpleNamespace(
        task_id=51, session_id=61, site_id=41, operation="MR_MESH_LINK", source_id=31,
        generation_id=41, device_id=21, address_id=23, role="PRIMARY",
        observed_at_ns=history_epoch_millis("2026-12-01T12:00:00.000Z") * 1_000_000 + 123_456_789,
        outcome="OBSERVED", fact_count=1,
        raw_receipt_sha256="a" * 64, raw_locator="mr_mesh_link/session-61/1.raw",
    )
    calls = {}
    monkeypatch.setattr(history, "_read_assignment", lambda *args, **kwargs: selected)
    monkeypatch.setattr(history, "_read_overlapping_assignments", lambda *args, **kwargs: (selected,))
    def read_page(site, **kwargs):
        calls.update(kwargs)
        return (item,), False
    monkeypatch.setattr(history, "read_native_mesh_history_page", read_page)
    monkeypatch.setattr(
        "netconsole.backend.v2_product_runtime_mr_history._verified_command",
        lambda site, root, selected_item, **kwargs: {
            "origin": "NATIVE_CAPTURE", "observation_semantics": "OBSERVATION_ONLY",
            "observations": [{"reported_rssi": -54}],
        },
    )
    site = SimpleNamespace(transaction_guard=lambda: _Guard())

    page = history._read_vehicle_mr_history_page(
        site, object(), source_id=31, generation_id=41, site_id=41, launch_id="b" * 32,
        vehicle_id=7, assignment_id=81, kind="MR_MESH_LINK",
        received_from="2026-12-01T00:00:00.000Z", received_before="2026-12-03T00:00:00.000Z",
        cursor=(history_epoch_millis("2026-12-01T11:59:00.000Z") * 1_000_000, 50), limit=32,
    )

    assert calls["operation"] == "MR_MESH_LINK"
    assert calls["device_id"] == selected["device_id"]
    assert calls["address_id"] == selected["address_id"]
    assert calls["role"] == selected["role"]
    assert calls["source_id"] == 31 and calls["generation_id"] == 41
    assert calls["after"] == (history_epoch_millis("2026-12-01T11:59:00.000Z") * 1_000_000, 50)
    assert page["items"][0]["fact"]["observation_semantics"] == "OBSERVATION_ONLY"
    assert page["items"][0]["raw_ref"]["receipt_sha256"] == "a" * 64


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


def test_native_vehicle_history_export_binds_exact_task_and_pages_native_facts(monkeypatch, tmp_path):
    import json
    import netconsole.backend.v2_persistent_vehicle_history as history

    enrollment = SimpleNamespace(site_id=41)
    site = SimpleNamespace()

    class Admission:
        @contextmanager
        def hold_site(self):
            yield site, object(), object()

    pages = []

    def read_page(actual_site, root, held, **kwargs):
        assert actual_site is site
        pages.append(kwargs)
        if kwargs["cursor"] is None:
            return {
                "items": [{
                    "received_utc": "2026-12-01T00:00:00.000Z",
                    "vehicle_location": {"status": "MATCHED", "vehicle_id": 7, "fleet_code": "T-7"},
                    "device_id": 21, "address_id": 23, "role": "PRIMARY",
                    "source_id": 31, "generation_id": 41,
                    "fact": {
                        "kind": "QUICK_PING", "outcome": "REPLY", "rtt_ms": 3.5,
                        "task_id": 51, "session_id": 61, "sequence": 1,
                        "origin": "native_probe", "receipt_sha256": "a" * 64,
                    },
                }],
                "has_more": True,
                "next_cursor": {
                    "received_utc": "2026-12-01T00:00:00.000Z", "collection_id": 61, "sequence": 1,
                },
            }
        return {"items": [], "has_more": False, "next_cursor": None}

    monkeypatch.setattr(history, "_read_vehicle_history_page", read_page)
    service_calls = []

    class ExportService:
        def start_native_vehicle_quality_history_export(self, site_id, *, query, source_preparer):
            service_calls.append((site_id, query, source_preparer))
            return SimpleNamespace(
                task_id="task-1", status="RUNNING", action="export",
                artifact_id="artifact-1", artifact_name="history.csv",
            )

    server = FastAPI()
    server.state.rail_transit_web_application_service = ExportService()
    server.add_middleware(DesktopSessionMiddleware, token="s" * 32)
    install_persistent_vehicle_history_route(
        server, enrollment, "b" * 32, lease_active=lambda: True, runtime_admission=Admission(),
    )
    path = "/api/v2/integer/history-index/vehicle-assignment/export"
    params = {
        "site_id": "41", "requested_launch_id": "b" * 32,
    }
    body = {
        "vehicle_id": "7", "assignment_id": "11", "kind": "QUICK_PING",
        "received_from": "2026-12-01T00:00:00.000Z",
        "received_before": "2026-12-02T00:00:00.000Z",
    }

    with TestClient(server) as client:
        assert client.post(path, params=params, json=body).status_code == 401
        invalid = client.post(
            path, params=params, json=body | {"received_before": body["received_from"]},
            headers={"x-netconsole-session": "s" * 32},
        )
        response = client.post(path, params=params, json=body, headers={"x-netconsole-session": "s" * 32})

    assert invalid.status_code == 400
    assert response.status_code == 200, response.text
    assert response.json()["task_id"] == "task-1"
    assert service_calls[0][0] == "41"
    assert service_calls[0][1] == {
        "site_id": "41", "requested_launch_id": "b" * 32, "vehicle_id": "7",
        "assignment_id": "11", "kind": "QUICK_PING",
        "received_from": body["received_from"], "received_before": body["received_before"],
    }
    source_path = tmp_path / "native-history.jsonl"
    source_preparer = service_calls[0][2]
    source_preparer(
        SimpleNamespace(params={"payload": {"source": {"result_file": str(source_path)}}}),
        lambda: False, lambda *_args: None,
    )
    rows = [json.loads(line) for line in source_path.read_text(encoding="utf-8").splitlines()]
    assert len(pages) == 2 and pages[1]["cursor"] is not None
    assert rows == [{
        "received_utc": "2026-12-01T00:00:00.000Z", "vehicle_status": "MATCHED",
        "vehicle_id": 7, "fleet_code": "T-7", "device_id": 21, "address_id": 23,
        "role": "PRIMARY", "kind": "QUICK_PING", "outcome": "REPLY",
        "rtt_ms": 3.5, "source_id": 31, "generation_id": 41, "task_id": 51,
        "collection_id": 61, "sequence": 1, "origin": "native_probe",
        "receipt_sha256": "a" * 64,
    }]


def test_vehicle_mr_history_route_uses_local_source_and_nanosecond_task_cursor(monkeypatch):
    import netconsole.backend.v2_persistent_vehicle_history as history

    enrollment = SimpleNamespace(site_id=41)
    site = SimpleNamespace()
    admission = SimpleNamespace()

    @contextmanager
    def hold_site():
        yield site, object(), object()

    @contextmanager
    def hold_local_source(actual_site):
        assert actual_site is site
        yield SimpleNamespace(source_id=31, generation_id=41)

    admission.hold_site = hold_site
    admission.hold_local_source = hold_local_source
    selected = {}

    def read_page(actual_site, root, **kwargs):
        selected.update(kwargs)
        return {
            "site_id": 41, "launch_id": "b" * 32, "vehicle_id": kwargs["vehicle_id"],
            "assignment_id": kwargs["assignment_id"], "kind": kwargs["kind"],
            "received_from": kwargs["received_from"], "received_before": kwargs["received_before"],
            "items": [], "has_more": False, "next_cursor": None,
        }

    monkeypatch.setattr(history, "_read_vehicle_mr_history_page", read_page)
    server = FastAPI()
    server.add_middleware(DesktopSessionMiddleware, token="s" * 32)
    install_persistent_vehicle_history_route(
        server, enrollment, "b" * 32, lease_active=lambda: True, runtime_admission=admission,
    )
    path = "/api/v2/integer/history-index/vehicle-assignment"
    params = {
        "site_id": "41", "requested_launch_id": "b" * 32, "vehicle_id": "7",
        "assignment_id": "11", "kind": "MR_MESH_LINK",
        "received_from": "2026-12-01T00:00:00.000Z",
        "received_before": "2026-12-02T00:00:00.000Z",
        "after_received_ns": "1796126400123456789", "after_task_id": "51",
    }

    with TestClient(server) as client:
        response = client.get(path, params=params, headers={"x-netconsole-session": "s" * 32})
        invalid = client.get(
            path, params=params | {"after_received_utc": "2026-12-01T12:00:00.000Z"},
            headers={"x-netconsole-session": "s" * 32},
        )
        for invalid_range in (
            {"received_from": params["received_before"]},
            {"after_received_ns": "9223372036854775808"},
            {"after_received_ns": "1796169600000000000"},  # Exactly at the exclusive end.
        ):
            assert client.get(path, params=params | invalid_range,
                              headers={"x-netconsole-session": "s" * 32}).status_code == 400

    assert response.status_code == 200, response.text
    assert invalid.status_code == 400
    assert selected["source_id"] == 31 and selected["generation_id"] == 41
    assert selected["cursor"] == (1_796_126_400_123_456_789, 51)


def test_vehicle_mr_channel_busy_history_route_uses_exact_local_source(monkeypatch):
    import netconsole.backend.v2_persistent_vehicle_history as history

    enrollment = SimpleNamespace(site_id=41)
    site = SimpleNamespace()
    admission = SimpleNamespace()

    @contextmanager
    def hold_site():
        yield site, object(), object()

    @contextmanager
    def hold_local_source(actual_site):
        assert actual_site is site
        yield SimpleNamespace(source_id=31, generation_id=41)

    admission.hold_site = hold_site
    admission.hold_local_source = hold_local_source
    selected = {}

    def read_page(actual_site, root, **kwargs):
        selected.update(kwargs)
        return {
            "site_id": 41, "launch_id": "b" * 32, "vehicle_id": kwargs["vehicle_id"],
            "assignment_id": kwargs["assignment_id"], "kind": kwargs["kind"],
            "received_from": kwargs["received_from"], "received_before": kwargs["received_before"],
            "items": [], "has_more": False, "next_cursor": None,
        }

    monkeypatch.setattr(history, "_read_vehicle_mr_history_page", read_page)
    server = FastAPI()
    server.add_middleware(DesktopSessionMiddleware, token="s" * 32)
    install_persistent_vehicle_history_route(
        server, enrollment, "b" * 32, lease_active=lambda: True, runtime_admission=admission,
    )
    params = {
        "site_id": "41", "requested_launch_id": "b" * 32, "vehicle_id": "7",
        "assignment_id": "11", "kind": "MR_CHANNEL_BUSY",
        "received_from": "2026-12-01T00:00:00.000Z",
        "received_before": "2026-12-02T00:00:00.000Z",
    }

    with TestClient(server) as client:
        response = client.get(
            "/api/v2/integer/history-index/vehicle-assignment",
            params=params, headers={"x-netconsole-session": "s" * 32},
        )

    assert response.status_code == 200, response.text
    assert selected["kind"] == "MR_CHANNEL_BUSY"
    assert selected["source_id"] == 31 and selected["generation_id"] == 41
