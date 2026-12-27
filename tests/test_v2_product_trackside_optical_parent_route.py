from __future__ import annotations

from contextlib import contextmanager
from types import SimpleNamespace
from threading import Event

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from netconsole.repositories import v2_integer_foundation as foundation
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.backend.v2_product_trackside_optical_parent_route import (
    _children,
    install_persistent_trackside_optical_parent_route,
)
from netconsole.repositories.v2_persistent_trackside_ap import read_trackside_ap_selection


@pytest.fixture
def route_runtime(tmp_path, monkeypatch):
    for key, value in (
        ("NETCONSOLE_RUNTIME_MODE", "test"),
        ("NETCONSOLE_STORAGE_MODE", "isolated_test"),
        ("NETCONSOLE_COLLECTION_MODE", "disabled"),
        ("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0"),
    ):
        monkeypatch.setenv(key, value)
    test_root = tmp_path / "container"
    monkeypatch.setattr(foundation, "test_data_root_base", lambda: test_root)
    run_root = test_root / "_runs" / "a-parent-route" / "fixture"
    run_root.mkdir(parents=True)
    site = foundation.initialize_integer_site(run_root, 733)
    device_id = site.register_device("SW-1", kind="switch")
    site.register_management_address(device_id, "PRIMARY", "192.0.2.33")
    site.register_management_address(device_id, "BACKUP", "192.0.2.34")

    class Runtime:
        enrollment = type("Enrollment", (), {"site_id": site.site_id})()

        @contextmanager
        def hold_site(self):
            yield site, None, None

    return site, Runtime()


def _client(site, runtime, monkeypatch):
    app = FastAPI()

    @app.middleware("http")
    async def desktop_auth(request, call_next):
        request.state.desktop_session_authenticated = True
        return await call_next(request)

    from netconsole.backend import v2_product_trackside_optical_parent_route as route

    def no_dispatch(self, native_site, parent, scope, *, request_id_factory):
        return parent, ()

    monkeypatch.setattr(route.TracksideOpticalParentService, "start_pending", no_dispatch)
    install_persistent_trackside_optical_parent_route(app, site, "a" * 32, runtime=runtime, adapters={})
    return TestClient(app)


def test_optical_parent_scope_over_journal_bound_returns_client_error():
    targets = tuple(
        SimpleNamespace(
            kind="switch", device_id=device_id, organization_id=None,
            addresses=(SimpleNamespace(address_id=device_id, role="PRIMARY", address=f"10.0.{device_id // 250}.{device_id % 250 + 1}"),),
            address_state="ready", name=f"SW-{device_id}",
        )
        for device_id in range(1, 5002)
    )
    scope = SimpleNamespace(targets=targets)

    with pytest.raises(HTTPException) as failure:
        _children(
            scope, ap_name=None, allowed=None, ac_addresses={}, preview_fingerprint=None,
        )

    assert failure.value.status_code == 422
    assert failure.value.detail["code"] == "FIT_AP_OPTICAL_SCOPE_TOO_LARGE"


@pytest.mark.parametrize(
    ("address_state", "addresses", "expected_state"),
    [("missing", (), "missing_address"), ("ambiguous", ("a", "b"), "ambiguous_address")],
)
def test_whole_site_scope_rejects_switches_without_one_selected_address(
    address_state, addresses, expected_state,
):
    target = SimpleNamespace(
        kind="switch", device_id="42", name="SW-42", organization_id=None,
        addresses=tuple(
            SimpleNamespace(address_id=str(index + 1), role="PRIMARY", address=f"192.0.2.{index + 10}")
            for index, _address in enumerate(addresses)
        ),
        address_state=address_state,
    )

    with pytest.raises(HTTPException) as failure:
        _children(
            SimpleNamespace(targets=(target,)), ap_name=None, allowed=None,
            ac_addresses={}, preview_fingerprint=None,
        )

    assert failure.value.status_code == 422
    assert failure.value.detail["code"] == "SWITCH_OPTICAL_SCOPE_INCOMPLETE"
    assert failure.value.detail["details"]["switches"] == [
        {"device_id": 42, "name": "SW-42", "address_state": expected_state}
    ]


def test_start_rejects_missing_switch_address_without_creating_parent(route_runtime, monkeypatch):
    site, runtime = route_runtime
    switch_id = site.register_device("SW-2", kind="switch")
    client = _client(site, runtime, monkeypatch)
    base = "/api/v2/integer/catalog/fit-ap-optical/parent"
    scope = f"site_id={site.site_id}&requested_launch_id={'a' * 32}"
    response = client.post(
        f"{base}/start?{scope}",
        headers={"Idempotency-Key": "523456789abc123456789abc12345678"},
        json={"organization_id": None, "include_descendants": True, "ap_name": None, "role": "PRIMARY"},
    )

    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "SWITCH_OPTICAL_SCOPE_INCOMPLETE"
    assert response.json()["detail"]["details"]["switches"] == [
        {"device_id": switch_id, "name": "SW-2", "address_state": "missing_address"}
    ]
    current = client.get(f"{base}/current?{scope}").json()
    assert current["status"] == "idle" and current["items"] == []


def test_real_http_start_current_status_stop_and_idempotent_replay(route_runtime, monkeypatch):
    site, runtime = route_runtime
    client = _client(site, runtime, monkeypatch)
    base = "/api/v2/integer/catalog/fit-ap-optical/parent"
    scope = f"site_id={site.site_id}&requested_launch_id={'a' * 32}"

    idle = client.get(f"{base}/current?{scope}").json()
    assert idle["status"] == "idle" and idle["parent_task_id"] is None
    assert idle["summary"]["total"] == 0 and idle["items"] == []
    assert set(idle["summary"]["by_kind"]) == {"FIT_AP_OPTICAL", "AC_RESOURCES", "SWITCH_PORT_INVENTORY", "SWITCH_LLDP"}

    headers = {"Idempotency-Key": "123456789abc123456789abc12345678"}
    body = {"organization_id": None, "include_descendants": True, "ap_name": None, "role": "PRIMARY"}
    started = client.post(f"{base}/start?{scope}", headers=headers, json=body)
    assert started.status_code == 202
    payload = started.json()
    assert payload["status"] == "preparing"
    assert payload["items"][0]["address"] == "192.0.2.33"
    assert {item["kind"] for item in payload["items"]} == {"SWITCH_PORT_INVENTORY", "SWITCH_LLDP"}
    assert payload["summary"]["by_kind"]["SWITCH_PORT_INVENTORY"]["total"] == 1
    assert payload["summary"]["by_kind"]["SWITCH_LLDP"]["total"] == 1
    parent_id = payload["parent_task_id"]

    replay = client.post(f"{base}/start?{scope}", headers=headers, json=body)
    assert replay.status_code == 202 and replay.json()["parent_task_id"] == parent_id
    assert client.get(f"{base}/current?{scope}").json()["parent_task_id"] == parent_id
    status_response = client.get(f"{base}/status?{scope}&parent_task_id={parent_id}")
    assert status_response.status_code == 200 and status_response.json()["parent_task_id"] == parent_id
    for invalid in (f"0{parent_id}", f"%2B{parent_id}", "0", "-1", "9223372036854775808"):
        assert client.get(f"{base}/status?{scope}&parent_task_id={invalid}").status_code == 400
        assert client.post(f"{base}/stop?{scope}&parent_task_id={invalid}").status_code == 400

    stopped = client.post(f"{base}/stop?{scope}&parent_task_id={parent_id}")
    assert stopped.status_code == 200 and stopped.json()["status"] == "cancelled"
    assert stopped.json()["items"][0]["state"] == "cancelled"
    assert client.get(f"{base}/current?{scope}").json()["status"] == "idle"


def test_start_returns_before_slow_child_dispatch(route_runtime, monkeypatch):
    site, runtime = route_runtime
    client = _client(site, runtime, monkeypatch)
    from netconsole.backend import v2_product_trackside_optical_parent_route as route

    entered = Event()
    release = Event()

    def slow_dispatch(self, journal_site, parent, scope, *, request_id_factory):
        entered.set()
        assert release.wait(timeout=5)
        return parent, ()

    monkeypatch.setattr(route.TracksideOpticalParentService, "start_pending", slow_dispatch)
    base = "/api/v2/integer/catalog/fit-ap-optical/parent/start"
    scope = f"site_id={site.site_id}&requested_launch_id={'a' * 32}"
    try:
        with client:
            response = client.post(
                f"{base}?{scope}",
                headers={"Idempotency-Key": "123456789abc123456789abc12345678"},
                json={"organization_id": None, "include_descendants": True, "ap_name": None, "role": "PRIMARY"},
            )
            assert response.status_code == 202
            assert entered.wait(timeout=2)
    finally:
        release.set()
        client.close()


def test_route_rejects_changed_idempotency_scope_and_invalid_role(route_runtime, monkeypatch):
    site, runtime = route_runtime
    client = _client(site, runtime, monkeypatch)
    base = "/api/v2/integer/catalog/fit-ap-optical/parent/start"
    scope = f"site_id={site.site_id}&requested_launch_id={'a' * 32}"
    headers = {"Idempotency-Key": "123456789abc123456789abc12345678"}
    primary = {"organization_id": None, "include_descendants": True, "ap_name": None, "role": "PRIMARY"}
    backup = {**primary, "role": "BACKUP"}
    assert client.post(f"{base}?{scope}", headers=headers, json=primary).status_code == 202
    assert client.post(f"{base}?{scope}", headers=headers, json=backup).status_code == 409
    assert client.post(f"{base}?{scope}", headers={"Idempotency-Key": "bad"}, json=primary).status_code == 422
    assert client.post(f"{base}?{scope}", headers={"Idempotency-Key": "223456789abc123456789abc12345678"}, json={**primary, "role": "BOTH"}).status_code == 422


def test_start_matches_case_insensitive_ap_name_preview_and_exact_descendant_scope(route_runtime, monkeypatch):
    site, runtime = route_runtime
    organization_id = site.register_organization("Station", "station")
    subgroup_id = site.register_organization("Subgroup", "other", organization_id)
    ac_id = site.register_device("AC", kind="ac", org_id=organization_id)
    site.register_management_address(ac_id, "PRIMARY", "192.0.2.80")
    ap_ids = []
    for name, org_id, address in (
        ("AP A", organization_id, "192.0.2.81"),
        ("AP B", subgroup_id, "192.0.2.82"),
        ("Not selected", subgroup_id, "192.0.2.83"),
    ):
        ap_id = site.register_device(name, kind="fit_ap", org_id=org_id)
        site.enroll_fit_ap(ap_id, ac_id)
        site.register_management_address(ap_id, "PRIMARY", address)
        ap_ids.append(ap_id)

    preview = read_trackside_ap_selection(
        _ReadOnlySite(site.directory, site.site_id, Event()), role="PRIMARY", organization_id=organization_id,
        include_descendants=True, ap_name="ap",
    )
    assert [int(row["device_id"]) for row in preview["items"]] == ap_ids[:2]
    client = _client(site, runtime, monkeypatch)
    base = "/api/v2/integer/catalog/fit-ap-optical/parent/start"
    scope = f"site_id={site.site_id}&requested_launch_id={'a' * 32}"
    response = client.post(
        f"{base}?{scope}",
        headers={"Idempotency-Key": "323456789abc123456789abc12345678"},
        json={
            "organization_id": str(organization_id),
            "include_descendants": True,
            "ap_name": "ap",
            "role": "PRIMARY",
            "preview_fingerprint": preview["preview_fingerprint"],
        },
    )
    assert response.status_code == 202, response.text
    items = response.json()["items"]
    fit_ap_ids = {int(row["scope_target_id"]) for row in items if row["kind"] == "FIT_AP_OPTICAL"}
    assert fit_ap_ids == set(ap_ids[:2])
    assert not any(row["kind"] == "SWITCH_LLDP" for row in items)


def test_start_rejects_optical_scope_changed_after_preview(route_runtime, monkeypatch):
    site, runtime = route_runtime
    organization_id = site.register_organization("Station", "station")
    ac_id = site.register_device("AC", kind="ac", org_id=organization_id)
    site.register_management_address(ac_id, "PRIMARY", "192.0.2.80")
    ap_id = site.register_device("AP A", kind="fit_ap", org_id=organization_id)
    site.enroll_fit_ap(ap_id, ac_id)
    site.register_management_address(ap_id, "PRIMARY", "192.0.2.81")
    preview = read_trackside_ap_selection(
        _ReadOnlySite(site.directory, site.site_id, Event()),
        role="PRIMARY", organization_id=organization_id, ap_name="AP",
    )
    changed_id = site.register_device("AP B", kind="fit_ap", org_id=organization_id)
    site.enroll_fit_ap(changed_id, ac_id)
    site.register_management_address(changed_id, "PRIMARY", "192.0.2.82")

    client = _client(site, runtime, monkeypatch)
    base = "/api/v2/integer/catalog/fit-ap-optical/parent/start"
    scope = f"site_id={site.site_id}&requested_launch_id={'a' * 32}"
    response = client.post(
        f"{base}?{scope}",
        headers={"Idempotency-Key": "423456789abc123456789abc12345678"},
        json={"organization_id": str(organization_id), "include_descendants": False,
              "ap_name": "AP", "role": "PRIMARY", "preview_fingerprint": preview["preview_fingerprint"]},
    )
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "OPTICAL_AP_SCOPE_CHANGED"
    current = "/api/v2/integer/catalog/fit-ap-optical/parent/current"
    assert client.get(f"{current}?{scope}").json()["status"] == "idle"
