"""Read-only business projection from synthetic current integer facts."""
from contextlib import closing, contextmanager
from functools import partial
import json
from threading import Event
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from netconsole.backend.desktop_session import DESKTOP_SESSION_HEADER, DesktopSessionMiddleware
from netconsole.backend.v2_persistent_trackside_ap import install_persistent_trackside_ap_route
from netconsole.core.v2_integer_identity import SourceDeviceKey
from netconsole.repositories import v2_integer_foundation as foundation
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.repositories.v2_persistent_fit_ap_optical import _publish_verified_fit_ap_optical
from netconsole.repositories.v2_persistent_management_address import MANAGEMENT_ADDRESS_PERIODS_DDL
from netconsole.repositories.v2_persistent_switch_lldp import _publish_verified_switch_lldp
from netconsole.repositories.v2_persistent_trackside_ap import read_trackside_ap_business
from test_v2_integer_foundation import isolated  # noqa: F401
from test_v2_runtime_metadata_write import admitted  # noqa: F401

_TOKEN, _LAUNCH = "b"*32, "a"*32
_PATH = "/api/v2/integer/catalog/trackside-ap"
_COLUMNS = {
    "site", "device_name", "switch_vendor", "interface_name", "link_status", "ap_mac", "ap_name", "switch_rx_power",
    "switch_port_status", "switch_optical_status", "ap_rx_power", "ap_optical_status", "updated_at",
}


def test_trackside_switch_role_swap_preserves_current_and_capture_history(admitted, monkeypatch):
    from netconsole.application.rail_transit import v2_persistent_switch_lldp as lldp
    from netconsole.application.rail_transit import v2_persistent_switch_port_capture as port_raw
    from netconsole.application.rail_transit import v2_persistent_switch_ports as ports
    from netconsole.backend import v2_persistent_catalog as catalog
    from netconsole.backend import v2_product_runtime_admission as admission
    from netconsole.backend import v2_product_switch_lldp_approval as lldp_approval
    from netconsole.backend import v2_product_switch_ports_approval as port_approval
    from netconsole.backend.v2_product_runtime_switch_lldp import ProductRuntimeSwitchLldpCoordinator
    from netconsole.backend.v2_product_runtime_switch_ports import ProductRuntimeSwitchPortCoordinator
    from netconsole.core.runtime_mode import RuntimeMode
    from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample
    from netconsole.repositories.v2_persistent_device_metadata import write_device_metadata
    from test_v2_persistent_management_address import _role_swap_request
    from test_v2_persistent_switch_ports import _FRAMED_LLDP, _INTERFACE, _OPTICAL
    from test_v2_runtime_metadata_write import _configure_native_fit_ap_fixture

    runtime = admitted.owner
    switch_ip = "192.0.2.19"
    _configure_native_fit_ap_fixture(monkeypatch)
    for module in (lldp, port_raw, lldp_approval, port_approval):
        monkeypatch.setattr(module, "pin_persistent_windows_root", admission.pin_persistent_windows_root)
    for module in (lldp, port_raw, ports):
        monkeypatch.setattr(module, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    def write_payload(path, payload):
        path.write_bytes(payload)

    for module in (lldp, port_raw):
        monkeypatch.setattr(module, "_publish_approved_empty_pair",
                            partial(module._publish_approved_empty_pair, write_and_flush=write_payload))

    def register(site):
        switch = site.register_device("Trackside switch", kind="switch")
        site.register_management_address(switch, "PRIMARY", "192.0.2.18")
        ac = site.register_device("Trackside controller", kind="ac")
        ap = site.register_device("Trackside AP", kind="fit_ap")
        site.enroll_fit_ap(ap, ac)
        site.register_management_address(ap, "PRIMARY", "192.0.2.20")
        return switch, ap, site.register_management_address(switch, "BACKUP", switch_ip)

    with runtime.metadata_writer().open(runtime=runtime) as writer:
        switch, ap, address = writer.mutate(register)
        writer.mutate(lambda site: write_device_metadata(
            site, switch, vendor="H3C", model=None, serial=None, expected_updated_at_ns=None,
        ), device_metadata=True)
    runtime.register_local_source(admitted.device, 1)

    outputs = dict(zip(ports._COMMANDS, (_INTERFACE, _FRAMED_LLDP, _OPTICAL), strict=True))

    @contextmanager
    def ssh(slot, *, credential_provider, **_kwargs):
        assert credential_provider(slot).slot == slot and slot.approved_address in {switch_ip, "192.0.2.29"}
        yield SimpleNamespace(host=slot.approved_address, send_command_timing=lambda command, **_opts: outputs[command])

    for module in (lldp_approval, port_approval):
        monkeypatch.setattr(module, "open_native_switch_ssh_session", ssh)

    capture_specs = (
        ("SWITCH_LLDP", "switch-lldp", "x-netconsole-switch-request", ProductRuntimeSwitchLldpCoordinator),
        ("SWITCH_PORT_INVENTORY", "switch-port-inventory", "x-netconsole-switch-port-request", ProductRuntimeSwitchPortCoordinator),
    )

    def application(owner):
        budget = ResourceBudget()
        owners = {operation: factory(owner, operation, budget=budget, sample=lambda: ResourceSample(1 << 40))
                  for operation, _, _, factory in capture_specs}
        return owners, catalog.open_v2_persistent_catalog(
            owner.enrollment, session_token=_TOKEN, launch_id=owner.launch_id, runtime_admission=owner,
            live_static_enrollment=owner.live_static_enrollment, runtime_finite_owners=owners,
        )

    headers = {DESKTOP_SESSION_HEADER: _TOKEN}
    scope = {"site_id": "8", "requested_launch_id": runtime.launch_id}
    target = {"device_id": str(switch), "address_id": str(address)}
    base = "/api/v2/integer/catalog"
    roles_path = f"{base}/devices/{switch}/management-address-roles"
    swap_path = f"{base}/devices/{switch}/swap-management-address-roles"
    history = "/api/v2/integer/tasks/history"
    history_kinds = {"SWITCH_LLDP": "switch-lldp-neighbors", "SWITCH_PORT_INVENTORY": "switch-port-facts"}

    def trackside_row(client):
        response = client.get(_PATH, params=scope, headers=headers)
        assert response.status_code == 200, response.text
        return next(row for row in response.json()["items"] if int(row["fit_ap_id"]) == ap)

    def history_evidence(client, item, kind):
        evidence = scope | {"session_id": str(item["session_id"]), "receipt_sha256": item["raw_receipt_sha256"]}
        raw = client.get(f"{history}/{item['task_id']}/raw", params=evidence, headers=headers)
        assert raw.status_code == 200, raw.text
        facts = client.get(f"{history}/{item['task_id']}/{kind}", params=evidence, headers=headers)
        assert facts.status_code == 200, facts.text
        proof = facts.json()
        for key in ("task_id", "session_id", "address_id", "role"):
            assert proof[key] == item[key]
        assert proof["receipt_sha256"] == item["raw_receipt_sha256"]
        return item["task_id"], item["session_id"], item["raw_receipt_sha256"], raw.content, proof["items"]

    def role_history(client, operation, kind, role, captured_target=target):
        result = client.get(history, params=scope | captured_target | {"operation": operation, "role": role}, headers=headers)
        assert result.status_code == 200, result.text
        item, = result.json()["items"]
        assert (item["role"], str(item["address_id"]), item["outcome"]) == (role, captured_target["address_id"], "OBSERVED")
        return history_evidence(client, item, kind)

    def capture_operations(client, owners, capture_target, first_token):
        for index, (operation, route, header, _) in enumerate(capture_specs, first_token):
            coordinator = owners[operation]
            token = f"{index:032x}"
            prepared = coordinator.prepare(switch, int(capture_target["address_id"]), token)
            coordinator.provide(token, prepared, 22, "fixture", "synthetic")
            response = client.post(f"{base}/{route}/collect", params=scope | capture_target, headers=headers | {header: token})
            assert response.status_code == 200 and response.json()["status"] == "observed", response.text

    owners, opened = application(runtime)
    with opened as app, TestClient(app) as client:
        capture_operations(client, owners, target, 1)
        initial = trackside_row(client)
        assert initial["association_state"] == "reported_ip_match"
        assert (int(initial["switch_device_id"]), int(initial["switch_address_id"])) == (switch, address)
        assert (initial["link_status"], initial["switch_rx_power"]) == ("UP", -2.1)
        backup_histories = {operation: role_history(client, operation, kind, "BACKUP") for operation, kind in history_kinds.items()}
        roles = client.get(roles_path, params=scope, headers=headers)
        assert roles.status_code == 200, roles.text
        swapped = client.post(swap_path, params=scope, headers=headers, json=_role_swap_request(roles.json()))
        assert swapped.status_code == 200, swapped.text
        assert int(swapped.json()["primary_address_id"]) == address

    fresh = admitted.admission()
    cold = admission.ProductRuntimeAdmission(admitted.selection, fresh.static_receipt, "c" * 32)
    scope["requested_launch_id"] = cold.launch_id
    owners, opened = application(cold)
    with opened as app, TestClient(app) as client:
        for operation, kind in history_kinds.items():
            assert role_history(client, operation, kind, "BACKUP") == backup_histories[operation]
        assert trackside_row(client) == initial
        for _, route, _, _ in capture_specs:
            current = client.get(f"{base}/{route}", params=scope | target, headers=headers)
            assert current.status_code == 200 and current.json()["status"] == "observed", current.text

        stamp = int(initial["switch_port_observed_at_ns"])
        optical_query = scope | target | {"interface": initial["interface_name"], "from_ns": str(stamp),
                                          "before_ns": str(stamp + 1)}
        optical_path = f"{base}/switch-port-inventory/optical-history"
        optical = client.get(optical_path, params=optical_query, headers=headers)
        assert optical.status_code == 200, optical.text
        point, = optical.json()["items"]
        assert (point["role"], point["captured_address"], point["rx_dbm"]) == ("BACKUP", switch_ip, -2.1)

        capture_operations(client, owners, target, 3)
        primary_histories = {operation: role_history(client, operation, kind, "PRIMARY") for operation, kind in history_kinds.items()}
        cutover = client.post(f"{base}/devices/{switch}/change-primary-address", params=scope, headers=headers, json={
            "expected_primary_address_id": str(address), "expected_primary_address": switch_ip,
            "replacement_primary_address": "192.0.2.29",
        })
        assert cutover.status_code == 200, cutover.text
        successor = str(cutover.json()["address_id"])
        assert successor != str(address)
        closed = trackside_row(client)
        assert closed["association_state"] == "not_observed"
        assert closed["switch_device_id"] is None and closed["switch_rx_power"] is None
        for _, route, _, _ in capture_specs:
            path = f"{base}/{route}"
            assert client.get(path, params=scope | target, headers=headers).status_code == 403
            current = client.get(path, params=scope | target | {"address_id": successor}, headers=headers)
            assert current.status_code == 200 and current.json()["status"] == "absent", current.text
        for operation, kind in history_kinds.items():
            assert role_history(client, operation, kind, "BACKUP") == backup_histories[operation]
        assert client.get(optical_path, params=optical_query, headers=headers).json()["items"] == [point]
        assert client.get(optical_path, params=optical_query | {"address_id": successor}, headers=headers).json()["items"] == []

        successor_target = target | {"address_id": successor}
        capture_operations(client, owners, successor_target, 5)

    reopened = admitted.admission()
    cold = admission.ProductRuntimeAdmission(admitted.selection, reopened.static_receipt, "d" * 32)
    scope["requested_launch_id"] = cold.launch_id
    _, opened = application(cold)
    with opened as app, TestClient(app) as client:
        for operation, kind in history_kinds.items():
            unrelated = role_history(client, operation, kind, "PRIMARY", successor_target)
            params = scope | target | {"operation": operation, "limit": 1}
            items = []
            for _ in range(10):
                response = client.get(history, params=params, headers=headers)
                assert response.status_code == 200, response.text
                page = response.json()
                items.extend(page["items"])
                if page["next_cursor"] is None:
                    break
                params["before_session_id"] = str(page["next_cursor"])
            else:
                pytest.fail("exact switch address history cursor did not terminate")
            assert [item["role"] for item in items] == ["PRIMARY", "BACKUP"]
            assert all(str(item["address_id"]) == target["address_id"] and item["task_id"] != unrelated[0] for item in items)
            assert [history_evidence(client, item, kind) for item in items] == [primary_histories[operation], backup_histories[operation]]
            assert role_history(client, operation, kind, "PRIMARY") == primary_histories[operation]
            assert role_history(client, operation, kind, "BACKUP") == backup_histories[operation]

        for invalid in (
            target,
            target | {"operation": "QUICK_PING"},
            {"operation": "SWITCH_LLDP", "address_id": target["address_id"]},
            {"operation": "SWITCH_LLDP", "device_id": target["device_id"], "role": "PRIMARY"},
        ):
            assert client.get(history, params=scope | invalid, headers=headers).status_code == 409


@pytest.fixture
def inventory(isolated):  # noqa: F811
    site = foundation.initialize_integer_site(isolated, 9007199254740993)
    station = site.register_organization("TEST station", "station")
    other_station = site.register_organization("TEST other", "station")
    segment = site.register_rail_segment(station, other_station, "up")
    switch = site.register_device("TEST switch", kind="switch", org_id=station)
    switch_zero = site.register_device("TEST zero switch", kind="switch", org_id=station)
    ac = site.register_device("TEST AC", kind="ac")
    ap = site.register_device("TEST unplanned AP", kind="fit_ap", org_id=station)
    missing = site.register_device("TEST planned missing AP", kind="fit_ap")
    retired = site.register_device("TEST retired AP", kind="fit_ap")
    site.retire_device(retired)
    site.enroll_fit_ap(ap, ac)
    site.assign_fit_ap_segment(missing, segment)
    sw_addr = site.register_management_address(switch, "PRIMARY", "192.0.2.10")
    zero_addr = site.register_management_address(switch_zero, "PRIMARY", "192.0.2.11")
    ap_addr = site.register_management_address(ap, "PRIMARY", "192.0.2.21")
    missing_addr = site.register_management_address(missing, "PRIMARY", "192.0.2.22")
    source = site.register_source("TEST collector")
    generation = site.enroll_source_generation(source)
    for i, dev in enumerate([switch, switch_zero, ac, ap], 1):
        site.bind_source_device(SourceDeviceKey(source, generation, i), dev)
    scope = _ReadOnlySite(site.directory, site.site_id, Event())

    def lldp(neighbor, *, stamp=100):
        data = json.dumps(neighbor, sort_keys=True, separators=(",", ":"))
        _publish_verified_switch_lldp(scope, (switch, sw_addr, source, generation, stamp, "a"*64, data))

    def optics(*, interface="GE1/0/2", stamp=101, rx=-7.5):
        assert _publish_verified_fit_ap_optical(scope, ((
            ap, ap_addr, interface, ac, source, generation, stamp, rx, -4.0, "unknown", "unknown", "b"*64,
        ),))

    peer = {"neighbor_ip": "192.0.2.21", "neighbor_mac": "aa:bb:cc:dd:ee:ff", "local_interface": "GE1/0/1"}
    lldp([peer])
    _publish_verified_switch_lldp(scope, (switch_zero, zero_addr, source, generation, 100, "c"*64, "[]"))
    optics()
    return site, scope, ap, missing, missing_addr, ac, source, peer, lldp, optics


@pytest.mark.parametrize("stamp,expected_match", [(100, False), (199, False), (200, False), (299, False), (300, True), (301, True)])
@pytest.mark.parametrize("period_evidence", ["complete", "missing", "overlap", "multiple_current"])
def test_trackside_dhcp_round_trip_requires_current_address_period(inventory, monkeypatch, stamp, expected_match, period_evidence):
    from netconsole.repositories import v2_persistent_management_address as addresses

    site, scope, ap, _, _, _, _, peer, lldp, _ = inventory
    site.register_site_profile("D194 fixture", site.register_organization("D194 line", "line"))
    site.set_syslog_settings(bind_address="127.0.0.1", tcp_enabled=False, udp_enabled=True)
    with closing(site._open("static")) as db:
        original = db.execute("SELECT address_id FROM management_addresses WHERE device_id=?", (ap,)).fetchone()[0]
    monkeypatch.setattr(addresses, "time_ns", lambda: 200)
    middle = addresses.change_management_address(
        site, ap, role="PRIMARY", expected_address_id=original, expected_address=peer["neighbor_ip"],
        replacement_address="192.0.2.23", allow_period_schema=True, verified_fit_ap_observation=True,
    )
    monkeypatch.setattr(addresses, "time_ns", lambda: 300)
    current = addresses.change_management_address(
        site, ap, role="PRIMARY", expected_address_id=middle, expected_address="192.0.2.23",
        replacement_address=peer["neighbor_ip"], verified_fit_ap_observation=True,
    )
    assert original < middle < current
    if period_evidence != "complete":
        with closing(site._open("static", writable=True)) as db, db:
            if period_evidence == "missing":
                db.execute("DELETE FROM management_address_periods WHERE address_id=?", (current,))
            elif period_evidence == "overlap":
                db.execute("UPDATE management_address_periods SET closed_at_ns=400 WHERE address_id=?", (original,))
            else:
                db.execute("INSERT INTO management_addresses(device_id,role,address) VALUES (?,'PRIMARY',?)", (ap, peer["neighbor_ip"]))
        expected_match = False
    lldp([peer], stamp=stamp)
    before = {p.name: p.read_bytes() for p in site.directory.glob("*.sqlite3")}
    # Both the ordinary page and filtered/windowed projection must fence the
    # same prior generation, including the exclusive close/inclusive open edge.
    for filters in ({}, {"query": "unplanned"}):
        row = next(row for row in read_trackside_ap_business(scope, **filters)["items"] if row["fit_ap_id"] == ap)
        ambiguous = period_evidence in {"missing", "multiple_current"} or period_evidence == "overlap" and stamp >= 300
        assert row["association_state"] == ("reported_ip_match" if expected_match else "ambiguous" if ambiguous else "not_observed")
        assert (row["switch_device_id"] is not None) is expected_match
        assert (row["switch_address_id"] is not None) is expected_match
        assert row["lldp_observed_at_ns"] == (str(stamp) if expected_match else None)
    assert before == {p.name: p.read_bytes() for p in site.directory.glob("*.sqlite3")}


@pytest.mark.parametrize("with_current", [False, True])
def test_trackside_closed_middle_address_does_not_poison_current_association(inventory, monkeypatch, with_current):
    from netconsole.repositories import v2_persistent_management_address as addresses

    site, scope, ap, _, _, _, source, peer, lldp, _ = inventory
    site.register_site_profile("D194 fixture", site.register_organization("D194 line", "line"))
    site.set_syslog_settings(bind_address="127.0.0.1", tcp_enabled=False, udp_enabled=True)
    with closing(site._open("static")) as db:
        original = db.execute("SELECT address_id FROM management_addresses WHERE device_id=?", (ap,)).fetchone()[0]
    monkeypatch.setattr(addresses, "time_ns", lambda: 200)
    middle = addresses.change_management_address(
        site, ap, role="PRIMARY", expected_address_id=original, expected_address=peer["neighbor_ip"],
        replacement_address="192.0.2.23", allow_period_schema=True, verified_fit_ap_observation=True,
    )
    monkeypatch.setattr(addresses, "time_ns", lambda: 300)
    addresses.change_management_address(
        site, ap, role="PRIMARY", expected_address_id=middle, expected_address="192.0.2.23",
        replacement_address=peer["neighbor_ip"], verified_fit_ap_observation=True,
    )
    old_switch = site.register_device("D194 old B switch", kind="switch")
    old_address = site.register_management_address(old_switch, "PRIMARY", "192.0.2.24")
    site.bind_source_device(SourceDeviceKey(source, 1, 99), old_switch)
    old_peer = peer | {"neighbor_ip": "192.0.2.23", "local_interface": "GE1/0/9"}
    _publish_verified_switch_lldp(scope, (old_switch, old_address, source, 1, 250, "d" * 64, json.dumps([old_peer])))
    lldp([peer] if with_current else [], stamp=301)
    before = {p.name: p.read_bytes() for p in site.directory.glob("*.sqlite3")}
    for filters in ({}, {"query": "unplanned"}):
        row = next(row for row in read_trackside_ap_business(scope, **filters)["items"] if row["fit_ap_id"] == ap)
        assert row["association_state"] == ("reported_ip_match" if with_current else "not_observed")
        assert row["lldp_observed_at_ns"] == ("301" if with_current else None)
        assert row["interface_name"] == ("GE1/0/1" if with_current else None)
        assert row["switch_device_id"] != old_switch
        assert row["switch_address_id"] != old_address
    assert before == {p.name: p.read_bytes() for p in site.directory.glob("*.sqlite3")}


def test_trackside_reused_address_keeps_old_observation_out_of_successor_consumers(inventory):
    from io import BytesIO

    from openpyxl import load_workbook

    from netconsole.application.rail_transit.v2_trackside_ap_export import build_trackside_ap_workbook

    site, scope, original, unaffected, _, ac, source, peer, lldp, _ = inventory
    with closing(site._open("static")) as static:
        station, = static.execute("SELECT org_id FROM devices WHERE device_id=?", (original,)).fetchone()
    alternative = site.save_device("TEST duplicate MAC AP", kind="fit_ap", org_id=station,
                                   primary_address="192.0.2.29")
    for local_id, ap in ((5, alternative), (6, unaffected)):
        site.enroll_fit_ap(ap, ac)
        site.bind_source_device(SourceDeviceKey(source, 1, local_id), ap)
    unique_mac = "aa:bb:cc:dd:ee:01"
    lldp([
        peer,
        peer | {"neighbor_ip": "192.0.2.29", "local_interface": "GE1/0/9"},
        peer | {"neighbor_ip": "192.0.2.22", "neighbor_mac": unique_mac, "local_interface": "GE1/0/7"},
    ], stamp=102)
    publish_trackside_ap_states(inventory, [
        {"ap_mac": peer["neighbor_mac"], "state_raw": "R/M"},
        {"ap_mac": unique_mac, "state_raw": "R/M"},
    ])
    protected = {path: path.read_bytes() for path in site.directory.glob("*.sqlite3") if path.name != "static.sqlite3"}

    app = FastAPI()
    app.add_middleware(DesktopSessionMiddleware, token=_TOKEN)
    install_persistent_trackside_ap_route(app, scope, _LAUNCH)
    params = {"site_id": str(site.site_id), "requested_launch_id": _LAUNCH}
    headers = {DESKTOP_SESSION_HEADER: _TOKEN}
    with TestClient(app) as client:
        def status_counts(**filters):
            response = client.get(_PATH + "/summary", params=params | filters, headers=headers)
            assert response.status_code == 200, response.text
            summary = response.json()
            return summary["last_reported_online_count"], summary["last_reported_offline_count"], summary["unknown_count"]

        initial = client.get(_PATH, params=params, headers=headers)
        assert initial.status_code == 200, initial.text
        old = next(row for row in initial.json()["items"] if row["fit_ap_id"] == original)
        assert old["association_state"] == "reported_ip_match" and old["lldp_observed_at_ns"] == "102"
        assert status_counts(ap_name="duplicate MAC AP") == (0, 0, 1)
        with pytest.raises(ValueError, match="requires no collection evidence"):
            site.save_device("TEST unplanned AP", kind="fit_ap", org_id=station, device_id=original,
                             primary_address="192.0.2.23", backup_address=None)
        assert site.retire_managed_device(original)
        successor = site.save_device("TEST replacement AP", kind="fit_ap", org_id=station,
                                     primary_address=peer["neighbor_ip"])
        site.enroll_fit_ap(successor, ac)
        site.bind_source_device(SourceDeviceKey(source, 1, 7), successor)

        response = client.get(_PATH, params=params, headers=headers)
        assert response.status_code == 200, response.text
        rows = {row["fit_ap_id"]: row for row in response.json()["items"]}
        assert set(rows) == {unaffected, alternative, successor}
        assert rows[unaffected]["association_state"] == "reported_ip_match"
        assert rows[unaffected]["interface_name"] == "GE1/0/7"
        assert rows[alternative]["association_state"] == "reported_ip_match"
        assert rows[alternative]["interface_name"] == "GE1/0/9"
        row = rows[successor]
        assert row["association_state"] == "ambiguous"
        assert all(row[key] is None for key in ("switch_device_id", "switch_address_id", "device_name",
                                               "interface_name", "ap_mac", "lldp_observed_at_ns"))
        assert status_counts(ap_name="replacement") == (0, 0, 1)
        assert status_counts(ap_name="duplicate MAC AP") == (0, 0, 1)
        assert status_counts(ap_name="planned missing AP") == (1, 0, 0)
        assert status_counts() == (1, 0, 2)

    export = build_trackside_ap_workbook(scope, launch_id=_LAUNCH, selected_ids=(successor,))
    workbook = load_workbook(BytesIO(export.data), data_only=True)
    try:
        business = workbook["轨旁AP业务"]
        assert {business.cell(2, column).value for column in (2, 4, 6)} == {"未知"}
        evidence = workbook["观测证据"]
        assert evidence.cell(2, 2).value == str(successor)
        assert evidence.cell(2, 5).value == "ambiguous" and evidence.cell(2, 7).value is None
    finally:
        workbook.close()
    assert all(path.read_bytes() == data for path, data in protected.items())


def test_planning_filter_reads_static_without_inventing_runtime_association(inventory):
    site, scope, ap, missing, *_ = inventory
    before={p.name:p.read_bytes() for p in site.directory.glob("*.sqlite3")}
    live=_ReadOnlySite(site.directory,site.site_id,Event(),domains=frozenset({"static"}))
    app=FastAPI()
    app.add_middleware(DesktopSessionMiddleware,token=_TOKEN)
    install_persistent_trackside_ap_route(app,live,_LAUNCH)
    with TestClient(app) as client:
        query={"site_id":str(site.site_id),"requested_launch_id":_LAUNCH,"planning_state":"not_recorded"}
        headers={DESKTOP_SESSION_HEADER:_TOKEN}
        response=client.get(_PATH,params=query,headers=headers)
        assert response.status_code==200,response.text
        page=response.json()
        assert [row["fit_ap_id"] for row in page["items"]]==[ap]
        assert page["facts_status"]=="unavailable" and page["items"][0]["association_state"]=="unavailable"
        assert client.get(_PATH,params={**query,"association_state":"not_observed"},headers=headers).status_code==503
        got=client.get(_PATH,params={**query,"planning_state":"segment_recorded"},headers=headers).json()
        assert [row["fit_ap_id"] for row in got["items"]]==[missing]
        assert client.get(_PATH,params={**query,"planning_state":"unplanned_online"},headers=headers).status_code==400
    assert before=={p.name:p.read_bytes() for p in site.directory.glob("*.sqlite3")}


def test_exact_business_columns_and_unplanned_first_discovery_from_current_facts(inventory):
    site, scope, ap, missing, *_ = inventory
    before = {p.name: p.read_bytes() for p in site.directory.glob("*.sqlite3")}
    page = read_trackside_ap_business(scope)
    assert page["facts_status"] == "available" and page["verified_zero_switch_observations"] == 1
    assert [row["fit_ap_id"] for row in page["items"]] == [ap, missing]
    row, absent = page["items"]
    assert {k: row[k] for k in _COLUMNS} == {
        "site": "TEST station", "device_name": "TEST switch", "switch_vendor": None,
        "interface_name": "GE1/0/1", "link_status": None, "ap_mac": "aa:bb:cc:dd:ee:ff",
        "ap_name": "TEST unplanned AP", "switch_rx_power": None, "switch_port_status": None,
        "switch_optical_status": None,
        "ap_rx_power": -7.5, "ap_optical_status": None, "updated_at": "101",
    }
    assert row["planning_state"] == "not_recorded" and row["association_state"] == "reported_ip_match"
    assert row["lldp_observed_at_ns"] == "100" and row["ap_optical_observed_at_ns"] == "101"
    assert row["ap_optical_state"] == "observed"
    assert absent["planning_state"] == "segment_recorded"
    assert absent["association_state"] == absent["ap_optical_state"] == "not_observed"
    assert absent["device_name"] is absent["link_status"] is absent["ap_rx_power"] is absent["updated_at"] is None
    assert before == {p.name: p.read_bytes() for p in site.directory.glob("*.sqlite3")}


def test_global_query_searches_projected_switch_interface_mac_and_ap_across_inventory(inventory):
    _, scope, ap, missing, *_ = inventory

    for query in ("test switch", "ge1/0/1", "AA:BB:CC:DD:EE:FF", "unplanned ap"):
        page = read_trackside_ap_business(scope, query=query)
        assert [row["fit_ap_id"] for row in page["items"]] == [ap]
        assert page["next_cursor"] is None

    page = read_trackside_ap_business(scope, query="planned missing")
    assert [row["fit_ap_id"] for row in page["items"]] == [missing]

    with pytest.raises(ValueError):
        read_trackside_ap_business(scope, query="x" * 201)


@pytest.mark.parametrize("kind", ["station", "depot", "parking_yard", "line", "other", None])
def test_conflicting_formal_stations_never_authorize_switch_location(inventory, kind):
    site, scope, ap, _, _, _, _, _, _, _ = inventory
    # Same display text cannot reconcile different formal station identities.
    parent = site.register_organization("TEST another line", "line")
    organization = site.register_organization("TEST station", kind, parent) if kind is not None else None
    site.save_device("TEST unplanned AP", kind="fit_ap", org_id=organization, device_id=ap)
    before={p.name:p.read_bytes() for p in site.directory.glob("*.sqlite3")}
    conflict = kind in {"station", "depot", "parking_yard"}
    for filters in ({}, {"ap_name": "unplanned"}, {"organization_id": organization} if organization else {}):
        row=next(row for row in read_trackside_ap_business(scope, **filters)["items"] if row["fit_ap_id"]==ap)
        assert row["association_state"]==("ambiguous" if conflict else "reported_ip_match")
        if conflict:
            assert all(row[key] is None for key in ("switch_device_id", "switch_address_id", "device_name",
                "interface_name", "ap_mac", "lldp_observed_at_ns", "link_status", "switch_rx_power"))
        assert row["ap_optical_state"]=="observed" and row["ap_rx_power"]==-7.5
    assert before=={p.name:p.read_bytes() for p in site.directory.glob("*.sqlite3")}


def test_business_page_carries_one_pinned_optical_settings_snapshot(inventory):
    _, scope, *_ = inventory

    page = read_trackside_ap_business(
        scope, optical_threshold_dbm=-12.5, optical_settings_version="a" * 64,
    )

    assert page["optical_threshold_dbm"] == -12.5
    assert page["optical_settings_version"] == "a" * 64

    unknown = read_trackside_ap_business(scope)
    assert unknown["optical_threshold_dbm"] is None
    assert unknown["optical_settings_version"] is None


def test_business_optical_status_uses_confirmed_model_and_strict_threshold(inventory):
    from netconsole.repositories.v2_persistent_device_metadata import write_device_metadata

    site, scope, ap, *_ = inventory
    write_device_metadata(site, ap, vendor=None, model="WA6521", serial=None, expected_updated_at_ns=None)
    row = read_trackside_ap_business(
        scope, optical_threshold_dbm=-7.5, optical_settings_version="c" * 64,
    )["items"][0]
    assert row["ap_business_optical_status"] == "normal"
    assert row["ap_business_optical_reason"] == "rx_at_or_above_threshold"

    inventory[-1](stamp=102, rx=-7.51)
    row = read_trackside_ap_business(
        scope, optical_threshold_dbm=-7.5, optical_settings_version="c" * 64,
    )["items"][0]
    assert row["ap_business_optical_status"] == "abnormal"
    assert row["ap_business_optical_reason"] == "rx_below_threshold"


def test_business_optical_status_preserves_nonapplicable_unknown_and_failed_provenance(inventory):
    from netconsole.repositories.v2_persistent_device_metadata import write_device_metadata

    site, scope, ap, *_ = inventory
    row = read_trackside_ap_business(
        scope, optical_threshold_dbm=-7.5, optical_settings_version="c" * 64,
    )["items"][0]
    assert row["ap_business_optical_status"] == "unknown"
    assert row["ap_business_optical_reason"] == "confirmed_model_unavailable"

    write_device_metadata(site, ap, vendor=None, model="WA6522", serial=None, expected_updated_at_ns=None)
    page = read_trackside_ap_business(
        scope, optical_threshold_dbm=-7.5, optical_settings_version="c" * 64,
    )
    row = page["items"][0]
    assert row["ap_business_optical_status"] == "normal"
    assert row["ap_business_optical_reason"] == "model_not_optically_applicable"

    row = read_trackside_ap_business(
        scope, optical_threshold_dbm=-7.5, optical_settings_version="c" * 64,
        _verify_optical=lambda *_: False,
    )["items"][0]
    assert row["ap_business_optical_status"] == "unknown"
    assert row["ap_business_optical_reason"] == "optical_evidence_unverified"


@pytest.mark.parametrize("field,value", [
    ("ap_optical_module_status", "no module"),
    ("ap_device_optical_status", "no transceiver"),
    ("switch_port_status", "no-transceiver"),
    ("switch_optical_status", "未插光模块"),
    ("switch_device_optical_status", "光模块不存在"),
])
def test_current_optical_abnormal_predicate_excludes_v1_no_module_statuses(field, value):
    from netconsole.repositories.v2_persistent_trackside_ap import is_current_optical_abnormal_row

    row = {
        "model": "WA6521", "association_state": "reported_ip_match",
        "ap_mac": "aa:bb:cc:dd:ee:ff", "ap_name": "TEST AP",
        "ap_business_optical_status": "abnormal", field: value,
    }
    assert not is_current_optical_abnormal_row(row)


@pytest.mark.parametrize("field,value", [
    ("switch_optical_collection_status", "FAILED"),
    ("switch_collection_status", "connection_failed"),
    ("switch_port_status", "device_unreachable"),
    ("switch_optical_status", "timeout"),
    ("switch_device_optical_status", "auth_failed"),
])
def test_current_optical_abnormal_predicate_excludes_v1_switch_collection_failures(field, value):
    from netconsole.repositories.v2_persistent_trackside_ap import is_current_optical_abnormal_row

    row = {
        "model": "WA6521", "association_state": "reported_ip_match",
        "ap_mac": "aa:bb:cc:dd:ee:ff", "ap_name": "TEST AP",
        "ap_business_optical_status": "abnormal", field: value,
    }
    assert not is_current_optical_abnormal_row(row)


def test_current_optical_abnormal_predicate_keeps_v1_applicability_and_binding_gates():
    from netconsole.repositories.v2_persistent_trackside_ap import is_current_optical_abnormal_row

    row = {
        "model": "WA6521", "association_state": "reported_ip_match",
        "ap_mac": "aa:bb:cc:dd:ee:ff", "ap_name": "TEST AP",
        "ap_business_optical_status": "abnormal",
    }
    assert is_current_optical_abnormal_row(row)
    assert not is_current_optical_abnormal_row(row | {"model": "WA6522"})
    assert not is_current_optical_abnormal_row(row | {"association_state": "ambiguous"})
    assert not is_current_optical_abnormal_row(row | {"link_status": "DOWN"})
    assert not is_current_optical_abnormal_row(row | {"ap_mac": None, "ap_name": "—"})
    assert is_current_optical_abnormal_row(row | {"switch_optical_status": "no_light"})
    assert not is_current_optical_abnormal_row(row | {
        "switch_optical_status": "no_light", "ap_mac": None, "ap_name": "—",
    })


def test_conflicting_station_candidate_does_not_fall_back_to_another_switch(inventory):
    site, scope, ap, _, _, _, source, peer, _, _ = inventory
    with closing(site._open("static")) as db:
        switch, address=db.execute("SELECT d.device_id,a.address_id FROM devices d JOIN management_addresses a USING(device_id) WHERE d.name='TEST zero switch'").fetchone()
    other=site.register_organization("Another station", "station")
    site.save_device("TEST zero switch",kind="switch",org_id=other,device_id=switch)
    data=json.dumps([peer],sort_keys=True,separators=(",",":"))
    _publish_verified_switch_lldp(scope,(switch,address,source,1,102,"e"*64,data))
    row=read_trackside_ap_business(scope)["items"][0]
    assert row["fit_ap_id"]==ap and row["association_state"]=="ambiguous"
    assert row["switch_device_id"] is row["switch_address_id"] is None
    with closing(site._open("dynamic")) as db:
        assert json.loads(db.execute("SELECT neighbors_json FROM switch_lldp_current WHERE device_id=?",(switch,)).fetchone()[0])==[peer]


def test_equivalent_ipv6_management_address_matches_current_lldp_without_rewriting_report(inventory):
    site, scope, ap, _, _, _, _, peer, lldp, _ = inventory
    site.register_management_address(ap, "BACKUP", "2001:db8::21")
    reported = peer | {"neighbor_ip": "2001:0DB8:0000:0000:0000:0000:0000:0021"}
    lldp([reported], stamp=102)

    row = read_trackside_ap_business(scope)["items"][0]

    assert row["association_state"] == "reported_ip_match"
    assert row["interface_name"] == reported["local_interface"]
    with closing(site._open("static")) as db:
        [(switch,)] = db.execute("SELECT device_id FROM devices WHERE name='TEST switch'").fetchall()
    with closing(site._open("dynamic")) as db:
        [(raw_json,)] = db.execute("SELECT neighbors_json FROM switch_lldp_current WHERE device_id=?", (switch,)).fetchall()
    assert json.loads(raw_json) == [reported]


def test_unconfirmed_lldp_candidate_never_promotes_other_candidate_or_erases_optical(inventory):
    from netconsole.repositories.v2_persistent_trackside_ap import read_trackside_ap_inventory_summary

    site, scope, ap, missing, _, ac, source, peer, lldp, _ = inventory
    with closing(site._open("static")) as db:
        switch, address = db.execute("SELECT d.device_id,a.address_id FROM devices d JOIN management_addresses a USING(device_id) WHERE d.name='TEST zero switch'").fetchone()
    data = json.dumps([peer], sort_keys=True, separators=(",", ":"))
    _publish_verified_switch_lldp(scope, (switch, address, source, 1, 102, "e"*64, data))
    page = read_trackside_ap_business(scope, _verify_lldp=lambda row: row[0] != switch)
    row, absent = page["items"]
    assert row["fit_ap_id"] == ap and row["association_state"] == "unavailable"
    assert row["switch_device_id"] is row["interface_name"] is row["link_status"] is None
    assert row["ap_optical_state"] == "observed" and row["ap_rx_power"] == -7.5
    assert absent["fit_ap_id"] == missing and absent["association_state"] == "not_observed"
    other_mac = "02:00:00:00:00:07"
    site.enroll_fit_ap(missing, ac)
    site.bind_source_device(SourceDeviceKey(source, 1, 5), missing)
    lldp([peer, {"neighbor_ip": "192.0.2.22", "neighbor_mac": other_mac, "local_interface": "GE1/0/7"}], stamp=103)
    publish_trackside_ap_states(inventory, [{"ap_mac": peer["neighbor_mac"], "state_raw": "OFFLINE"},
        {"ap_mac": other_mac, "state_raw": "R/M"}])
    summary = read_trackside_ap_inventory_summary(scope, _verify_lldp=lambda row: row[0] != switch)
    assert summary["last_reported_offline_count"] == 0 and summary["unknown_count"] == 1
    assert summary["last_reported_online_count"] == 1


def test_unconfirmed_zero_is_excluded_from_verified_zero_count(inventory):
    _, scope, *_ = inventory
    seen = []

    def verify(row):
        seen.append(row)
        return row[5] != "c"*64

    page = read_trackside_ap_business(scope, _verify_lldp=verify)
    assert page["verified_zero_switch_observations"] == 0
    assert page["items"][0]["association_state"] == "reported_ip_match"
    assert len(seen) == 2


def test_trackside_native_lldp_verifier_preserves_unindexed_legacy(inventory, monkeypatch):
    from netconsole.backend import v2_persistent_trackside_ap as routes

    _, scope, *_ = inventory

    @contextmanager
    def profile(runtime):
        yield None, None, None, None

    monkeypatch.setattr(routes, "hold_profile", profile)
    with routes._hold_native_trackside_lldp_verifier(SimpleNamespace(_local_profile_id=None), scope, None) as verify:
        page = read_trackside_ap_business(scope, _verify_lldp=verify)
    assert page["items"][0]["association_state"] == "reported_ip_match"
    assert page["verified_zero_switch_observations"] == 1


def test_zero_replaces_old_neighbors_and_stale_generation_never_reappears(inventory):
    site, scope, ap, _, _, _, source, _, lldp, _ = inventory
    lldp([], stamp=102)
    page = read_trackside_ap_business(scope)
    row = next(row for row in page["items"] if row["fit_ap_id"] == ap)
    assert row["association_state"] == "not_observed" and row["device_name"] is None and row["link_status"] is None
    assert row["ap_rx_power"] == -7.5 and page["verified_zero_switch_observations"] == 2
    site.enroll_source_generation(source)
    row = read_trackside_ap_business(scope)["items"][0]
    assert row["association_state"] == row["ap_optical_state"] == "not_observed"
    assert row["ap_rx_power"] is None


def test_duplicate_ip_multiple_ports_and_optical_interfaces_are_not_guessed(inventory):
    site, scope, ap, missing, _, _, _, peer, lldp, optics = inventory
    site.register_management_address(missing, "BACKUP", "192.0.2.21")
    data = read_trackside_ap_business(scope)["items"]
    assert [row["association_state"] for row in data] == ["ambiguous", "ambiguous"]
    assert all(row["device_name"] is None and row["ap_mac"] is None for row in data)

    # Another exact AP address can be reported by multiple switch ports.
    addr = site.register_management_address(ap, "BACKUP", "192.0.2.23")
    assert addr > 0
    lldp([
        peer | {"neighbor_ip": "192.0.2.23"},
        peer | {"neighbor_ip": "192.0.2.23", "local_interface": "GE1/0/3"},
    ], stamp=105)
    optics(interface="GE1/0/8", stamp=106)
    row = read_trackside_ap_business(scope)["items"][0]
    assert row["association_state"] == row["ap_optical_state"] == "ambiguous"
    assert row["device_name"] is row["interface_name"] is row["ap_rx_power"] is row["updated_at"] is None


def test_live_static_only_remains_useful_and_invalid_dynamic_is_not_zero(inventory):
    site, scope, *_ = inventory
    live = _ReadOnlySite(site.directory, site.site_id, Event(), domains=("static",))
    for source in (live, scope):
        if source is scope:
            with closing(site._open("dynamic", writable=True)) as db, db:
                db.execute("UPDATE switch_lldp_current SET neighbors_json='BAD JSON' WHERE neighbors_json != '[]'")
        page = read_trackside_ap_business(source)
        assert page["facts_status"] == "unavailable" and page["verified_zero_switch_observations"] is None
        assert len(page["items"]) == 2
        assert all(row["association_state"] == row["ap_optical_state"] == "unavailable" for row in page["items"])


def test_actual_authenticated_route_exact_site_cursor_and_no_planning_gate(inventory):
    site, scope, ap, missing, *_ = inventory
    app = FastAPI()
    app.add_middleware(DesktopSessionMiddleware, token=_TOKEN)
    install_persistent_trackside_ap_route(app, scope, _LAUNCH)
    params = {"site_id": str(site.site_id), "requested_launch_id": _LAUNCH, "limit": "1"}
    headers = {DESKTOP_SESSION_HEADER: _TOKEN}
    with TestClient(app) as client:
        assert client.get(_PATH, params=params).status_code == 401
        assert client.get(_PATH, params=params | {"site_id": "1"}, headers=headers).status_code == 409
        assert client.get(_PATH, params=params | {"after_id": "01"}, headers=headers).status_code == 400
        assert client.get(_PATH, params=params | {"arbitrary_path": "other"}, headers=headers).status_code == 400
        first = client.get(_PATH, params=params, headers=headers)
        assert first.status_code == 200, first.text
        p = first.json()
        assert p["site_id"] == str(site.site_id) and p["next_cursor"] == ap and p["items"][0]["planning_state"] == "not_recorded"
        second = client.get(_PATH, params=params | {"after_id": str(p["next_cursor"])}, headers=headers).json()
        assert second["next_cursor"] is None and second["items"][0]["fit_ap_id"] == missing


def test_name_only_neighbor_cannot_become_an_identity_and_zero_power_is_valid(inventory):
    _, scope, ap, _, _, _, _, peer, lldp, optics = inventory
    lldp([peer | {"neighbor_ip": None, "neighbor_sysname": "TEST unplanned AP"}], stamp=103)
    optics(stamp=104, rx=0)
    row = next(item for item in read_trackside_ap_business(scope)["items"] if item["fit_ap_id"] == ap)
    assert row["association_state"] == "not_observed" and row["device_name"] is row["ap_mac"] is None
    assert row["ap_optical_state"] == "observed" and row["ap_rx_power"] == 0


def test_empty_inventory_is_not_a_claim_that_all_switches_are_unobserved(inventory):
    site, scope, ap, missing, *_ = inventory
    site.retire_device(ap)
    site.retire_device(missing)
    page = read_trackside_ap_business(scope)
    assert page["items"] == [] and page["facts_status"] == "available"
    assert page["verified_zero_switch_observations"] == 1


def test_inventory_filter_applied_before_cursor_without_planning_requirement(inventory):
    site, scope, ap, missing, *_ = inventory
    app = FastAPI()
    app.add_middleware(DesktopSessionMiddleware, token=_TOKEN)
    install_persistent_trackside_ap_route(app, scope, _LAUNCH)
    params = {"site_id": str(site.site_id), "requested_launch_id": _LAUNCH, "limit": "1"}
    headers = {DESKTOP_SESSION_HEADER: _TOKEN}
    with TestClient(app) as client:
        page = client.get(_PATH, params=params | {"ap_name": "UNPLANNED", "station": "TEST station"}, headers=headers)
        assert page.status_code == 200, page.text
        assert [row["fit_ap_id"] for row in page.json()["items"]] == [ap]
        assert page.json()["items"][0]["planning_state"] == "not_recorded"
        assert page.json()["next_cursor"] is None
        later = client.get(_PATH, params=params | {"ap_name": "unplanned", "after_id": str(ap)}, headers=headers)
        assert later.status_code == 200 and later.json()["items"] == []
        invalid = client.get(_PATH, params=params | {"station": " TEST station"}, headers=headers)
        assert invalid.status_code == 400
        assert client.get(_PATH, params=params | {"station": "other"}, headers=headers).json()["items"] == []


def test_actual_filtered_inventory_summary_distinguishes_resources_from_online(inventory):
    site, scope, *_ = inventory
    app = FastAPI()
    app.add_middleware(DesktopSessionMiddleware, token=_TOKEN)
    install_persistent_trackside_ap_route(app, scope, _LAUNCH)
    params = {"site_id": str(site.site_id), "requested_launch_id": _LAUNCH}
    headers = {DESKTOP_SESSION_HEADER: _TOKEN}
    before = {file.name: file.read_bytes() for file in site.directory.glob("*.sqlite3")}
    with TestClient(app) as client:
        assert client.get(_PATH + "/summary", params=params).status_code == 401
        assert client.get(_PATH + "/summary", params=params | {"requested_launch_id": "wrong"}, headers=headers).status_code == 409
        result = client.get(_PATH + "/summary", params=params, headers=headers)
        assert result.status_code == 200
        assert result.json() == {"site_id": str(site.site_id), "launch_id": _LAUNCH, "inventory_count": 2,
            "planned_count": 1, "assigned_station_count": 1, "linked_ac_count": 1,
            "planning_target_count": None, "completion_rate": None,
            "status_basis": "last_verified_observation", "status_facts": "available",
            "last_reported_online_count": 0, "last_reported_offline_count": 0, "unknown_count": 2,
            "oldest_status_observed_at_ns": None, "newest_status_observed_at_ns": None}
        filtered = client.get(_PATH + "/summary", params=params | {"ap_name": "unplanned", "station": "TEST station"}, headers=headers).json()
        assert filtered["inventory_count"] == filtered["assigned_station_count"] == filtered["linked_ac_count"] == 1
        assert filtered["planned_count"] == 0
        assert client.get(_PATH + "/summary", params=params | {"after_id": "1"}, headers=headers).status_code == 400
        assert client.get(_PATH + "/summary", params=params | {"station": " other"}, headers=headers).status_code == 400
    assert before == {file.name: file.read_bytes() for file in site.directory.glob("*.sqlite3")}


def publish_trackside_ap_states(inventory, items, *, stamp=110, backup=False):
    from netconsole.repositories.v2_persistent_fit_ap_resources import publish_fit_ap_resource_snapshot

    site, scope, _, _, _, ac, source, *_ = inventory
    role, ip = ("BACKUP", "192.0.2.201") if backup else ("PRIMARY", "192.0.2.200")
    with closing(site._open("static")) as db:
        row = db.execute("SELECT address_id FROM management_addresses WHERE device_id=? AND role=?", (ac, role)).fetchone()
    address = row[0] if row else site.register_management_address(ac, role, ip)
    publish_fit_ap_resource_snapshot(scope, task_id=stamp, session_id=stamp + 1000, ac_id=ac, address_id=address,
        source_id=source, generation_id=1, observed_at_ns=stamp, evidence="d"*64, resources=items)


@pytest.mark.parametrize(("state", "online", "offline"), [
    ("R/M", 1, 0), ("R/B", 1, 0), ("OFFLINE", 0, 1), ("DOWN", 0, 1),
    ("Idle", 0, 0), ("Join", 0, 0), ("unrecognized", 0, 0),
])
def test_last_reported_states_require_full_mac_without_planning(inventory, state, online, offline):
    from netconsole.repositories.v2_persistent_trackside_ap import read_trackside_ap_inventory_summary

    site, scope, *_ = inventory
    publish_trackside_ap_states(inventory, [{"ap_mac": "aabb.ccdd.eeff", "state_raw": state}])
    before = {file.name: file.read_bytes() for file in site.directory.glob("*.sqlite3")}
    summary = read_trackside_ap_inventory_summary(scope, ap_name="unplanned")
    assert summary["inventory_count"] == 1 and summary["planned_count"] == 0
    assert summary["planning_target_count"] is summary["completion_rate"] is None
    assert summary["last_reported_online_count"] == online
    assert summary["last_reported_offline_count"] == offline
    assert summary["unknown_count"] == 1 - online - offline
    assert summary["newest_status_observed_at_ns"] == ("110" if online or offline else None)
    assert summary["status_basis"] == "last_verified_observation"
    assert before == {file.name: file.read_bytes() for file in site.directory.glob("*.sqlite3")}


@pytest.mark.parametrize("items", [
    [{"ap_name": "TEST unplanned AP", "ip": "192.0.2.21", "state_raw": "OFFLINE"}],
    [{"ap_mac": "bb:cc:dd:ee:ff:00", "state_raw": "OFFLINE"}],
    [{"ap_mac": "aa:bb:cc:dd:ee:ff", "state_raw": "OFFLINE", "state": "R/M"}],
    [{"ap_mac": "aa:bb:cc:dd:ee:ff", "online": True, "radio_status": "UP"}],
    [{"ap_mac": "aa:bb:cc:dd:ee:ff", "state_raw": "OFFLINE"}]*2,
    [],
])
def test_absent_conflicting_or_name_only_status_is_unknown(inventory, items):
    from netconsole.repositories.v2_persistent_trackside_ap import read_trackside_ap_inventory_summary

    _, scope, *_ = inventory
    publish_trackside_ap_states(inventory, items)
    result = read_trackside_ap_inventory_summary(scope)
    assert result["last_reported_online_count"] == result["last_reported_offline_count"] == 0
    assert result["unknown_count"] == 2


def test_stale_generation_unavailable_and_failed_collection_never_mean_offline(inventory):
    from netconsole.repositories.v2_persistent_trackside_ap import read_trackside_ap_inventory_summary

    site, scope, _, _, _, _, source, *_ = inventory
    publish_trackside_ap_states(inventory, [{"ap_mac": "aa:bb:cc:dd:ee:ff", "state_raw": "R/M"}])
    # An unrelated failed capture does not publish a replacement or change sample time.
    with pytest.raises(ValueError):
        publish_trackside_ap_states(inventory, [{"state_raw": object()}], stamp=111)
    first = read_trackside_ap_inventory_summary(scope)
    assert first["last_reported_online_count"] == 1 and first["newest_status_observed_at_ns"] == "110"
    site.enroll_source_generation(source)
    stale = read_trackside_ap_inventory_summary(scope)
    assert stale["unknown_count"] == 2 and stale["last_reported_offline_count"] == 0
    live = _ReadOnlySite(site.directory, site.site_id, Event(), domains=("static",))
    unavailable = read_trackside_ap_inventory_summary(live)
    assert unavailable["status_facts"] == "unavailable" and unavailable["unknown_count"] == 2
    with closing(site._open("dynamic", writable=True)) as db, db:
        db.execute("UPDATE fit_ap_resource_current SET resources_json='invalid'")
    # Re-admit the recorded generation to exercise corrupt payload fail-closed.
    with closing(site._open("static", writable=True)) as db, db:
        db.execute("DELETE FROM source_generations WHERE generation_id=2")
    corrupt = read_trackside_ap_inventory_summary(scope)
    assert corrupt["status_facts"] == "unavailable" and corrupt["unknown_count"] == 2


def test_latest_ac_address_report_wins_and_equal_time_conflicts_remain_unknown(inventory):
    from netconsole.repositories.v2_persistent_trackside_ap import read_trackside_ap_inventory_summary

    _, scope, *_ = inventory
    publish_trackside_ap_states(inventory, [{"ap_mac": "aa:bb:cc:dd:ee:ff", "state_raw": "R/M"}])
    publish_trackside_ap_states(inventory, [{"ap_mac": "aabb.ccdd.eeff", "state_raw": "OFFLINE"}], stamp=111, backup=True)
    summary = read_trackside_ap_inventory_summary(scope)
    assert summary["last_reported_offline_count"] == 1 and summary["newest_status_observed_at_ns"] == "111"
    site = inventory[0]
    with closing(site._open("dynamic", writable=True)) as db, db:
        db.execute("UPDATE fit_ap_resource_current SET observed_at_ns=111")
    assert read_trackside_ap_inventory_summary(scope)["unknown_count"] == 2
    # A newer complete zero snapshot invalidates the previous presence,
    # without turning absence into explicit offline evidence.
    publish_trackside_ap_states(inventory, [], stamp=112, backup=True)
    absent = read_trackside_ap_inventory_summary(scope)
    assert absent["unknown_count"] == 2 and absent["last_reported_offline_count"] == 0


def test_status_summary_spans_pages_and_deduplicates_shared_mac(inventory, monkeypatch):
    from netconsole.repositories.v2_persistent_trackside_ap import read_trackside_ap_inventory_summary
    from netconsole.repositories import v2_persistent_fit_ap_resources as resources_repository

    site, scope, _, _, _, ac, source, peer, lldp, _ = inventory
    peers = [peer]
    resources = [{"ap_mac": peer["neighbor_mac"], "state_raw": "R/M"}]
    for index in range(40):
        ap = site.register_device(f"TEST additional AP {index}", kind="fit_ap")
        site.enroll_fit_ap(ap, ac)
        site.bind_source_device(SourceDeviceKey(source, 1, 20 + index), ap)
        ip, mac = f"198.51.100.{index + 1}", f"02:00:00:00:00:{index:02x}"
        site.register_management_address(ap, "PRIMARY", ip)
        peers.append({"neighbor_ip": ip, "neighbor_mac": mac, "local_interface": f"GE1/0/{index + 2}"})
        resources.append({"ap_mac": mac, "state_raw": "R/B"})
    lldp(peers, stamp=109)
    publish_trackside_ap_states(inventory, resources)
    original = resources_repository._resources_json
    parsed = []

    def canonical_resources(items):
        parsed.append(len(items))
        return original(items)

    monkeypatch.setattr(resources_repository, "_resources_json", canonical_resources)
    result = read_trackside_ap_inventory_summary(scope)
    assert parsed == [41]  # The shared AC payload is validated only once across pages.
    assert result["inventory_count"] == 42
    assert result["last_reported_online_count"] == 41 and result["unknown_count"] == 1
    # One full MAC shared by two Static APs cannot count twice, even across pages.
    peers[-1]["neighbor_mac"] = peer["neighbor_mac"]
    lldp(peers, stamp=111)
    result = read_trackside_ap_inventory_summary(scope)
    assert result["last_reported_online_count"] == 39 and result["unknown_count"] == 3


@pytest.mark.parametrize("separate_ac", [False, True])
def test_status_mac_owners_are_site_wide_even_with_name_or_station_filter(inventory, separate_ac, monkeypatch):
    from netconsole.repositories import v2_persistent_trackside_ap as repository
    from netconsole.repositories.v2_persistent_trackside_ap import read_trackside_ap_inventory_summary
    from netconsole.repositories.v2_persistent_fit_ap_resources import publish_fit_ap_resource_snapshot

    site, scope, ap, _, _, ac, source, peer, _, _ = inventory
    monkeypatch.setattr(repository, "_MAX_PAGE", 1)
    other_station = site.register_organization("TEST duplicate station", "station")
    duplicate = site.register_device("TEST duplicate AP", kind="fit_ap", org_id=other_station)
    site.bind_source_device(SourceDeviceKey(source, 1, 30), duplicate)
    site.register_management_address(duplicate, "PRIMARY", "198.51.100.7")
    controller = site.register_device("TEST second AC", kind="ac") if separate_ac else ac
    site.enroll_fit_ap(duplicate, controller)
    switch = site.register_device("TEST second switch", kind="switch", org_id=other_station)
    switch_address = site.register_management_address(switch, "PRIMARY", "198.51.100.10")
    site.bind_source_device(SourceDeviceKey(source, 1, 32), switch)
    data = json.dumps([peer | {"neighbor_ip": "198.51.100.7", "local_interface": "GE1/0/7"}],
        sort_keys=True, separators=(",", ":"))
    _publish_verified_switch_lldp(scope, (switch, switch_address, source, 1, 109, "e" * 64, data))
    items = [{"ap_mac": peer["neighbor_mac"], "state_raw": "R/M"}]
    publish_trackside_ap_states(inventory, items)
    if separate_ac:
        site.bind_source_device(SourceDeviceKey(source, 1, 31), controller)
        address = site.register_management_address(controller, "PRIMARY", "198.51.100.200")
        publish_fit_ap_resource_snapshot(scope, task_id=120, session_id=1120, ac_id=controller, address_id=address,
            source_id=source, generation_id=1, observed_at_ns=120, evidence="e"*64, resources=items)
    with closing(site._open("static")) as db:
        station = db.execute("SELECT org_id FROM devices WHERE device_id=?", (ap,)).fetchone()[0]
    for filters, count in (({}, 3), ({"ap_name": "unplanned"}, 1), ({"station_id": station}, 1),
                           ({"ap_name": "duplicate AP"}, 1), ({"station_id": other_station}, 1)):
        for verify in (None, lambda row: row[0] != switch):
            summary = read_trackside_ap_inventory_summary(scope, _verify_lldp=verify, **filters)
            assert summary["inventory_count"] == summary["unknown_count"] == count
            assert summary["last_reported_online_count"] == summary["last_reported_offline_count"] == 0


def test_status_without_lldp_does_not_trust_name_ip_or_ac_membership(inventory):
    from netconsole.repositories.v2_persistent_trackside_ap import read_trackside_ap_inventory_summary

    _, scope, _, _, _, _, _, peer, lldp, _ = inventory
    publish_trackside_ap_states(inventory, [{"ap_mac": peer["neighbor_mac"], "state_raw": "OFFLINE",
        "ap_name": "TEST unplanned AP", "ip": "192.0.2.21"}])
    lldp([], stamp=111)
    summary = read_trackside_ap_inventory_summary(scope, ap_name="unplanned")
    assert summary["unknown_count"] == 1 and summary["last_reported_offline_count"] == 0


def test_status_same_name_aps_keep_exact_mac_states_separate(inventory):
    from netconsole.repositories.v2_persistent_trackside_ap import read_trackside_ap_inventory_summary

    site, scope, _, _, _, ac, source, peer, lldp, _ = inventory
    duplicate = site.register_device("TEST unplanned AP", kind="fit_ap")
    site.enroll_fit_ap(duplicate, ac)
    site.bind_source_device(SourceDeviceKey(source, 1, 30), duplicate)
    site.register_management_address(duplicate, "PRIMARY", "198.51.100.7")
    lldp([peer, {"neighbor_ip": "198.51.100.7", "neighbor_mac": "02:00:00:00:00:07",
                 "local_interface": "GE1/0/7"}], stamp=109)
    publish_trackside_ap_states(inventory, [{"ap_mac": peer["neighbor_mac"], "state_raw": "OFFLINE"},
        {"ap_mac": "02:00:00:00:00:07", "state_raw": "R/M"}])
    summary = read_trackside_ap_inventory_summary(scope, ap_name="unplanned")
    assert summary["inventory_count"] == 2 and summary["unknown_count"] == 0
    assert summary["last_reported_online_count"] == summary["last_reported_offline_count"] == 1


def test_status_native_verifier_receives_exact_current_and_rejects_without_older_fallback(inventory):
    from netconsole.repositories.v2_persistent_trackside_ap import read_trackside_ap_inventory_summary

    _, scope, _, _, _, ac, source, *_ = inventory
    items = [{"ap_mac": "aa:bb:cc:dd:ee:ff", "state_raw": "R/M"}]
    publish_trackside_ap_states(inventory, items)
    publish_trackside_ap_states(inventory, items, stamp=111, backup=True)
    currents = []

    def verify(current):
        currents.append(current)
        return None if current["observed_at_ns"] == 111 else {}

    summary = read_trackside_ap_inventory_summary(scope, _verify_resources=verify)
    assert summary["status_facts"] == "unavailable" and summary["unknown_count"] == 2
    assert summary["last_reported_online_count"] == 0
    assert currents[-1]["ac_id"] == ac and currents[-1]["source_id"] == source
    assert currents[-1]["status"] == "observed" and currents[-1]["items"] == items
    assert currents[-1]["generation_id"] == 1 and currents[-1]["evidence"] == "d"*64


@pytest.mark.parametrize("failure", [None, "profile_missing", "cold_profile_missing", "profile_changed", "identity_changed",
                                      "generation_changed", "wrong_kind", "raw_missing"])
def test_status_native_proof_helper_uses_existing_ac_verifier(inventory, monkeypatch, failure):
    from netconsole.backend import v2_persistent_trackside_ap as routes

    site, _, _, _, _, ac, source, *_ = inventory
    runtime = SimpleNamespace(_local_profile_id=None if failure == "cold_profile_missing" else "profile-id")
    local = SimpleNamespace(source_id=source, generation_id=1, name="TEST local", state="COMMITTED")
    current = {"ac_id": ac, "address_id": 123, "source_id": source, "generation_id": 1}
    if failure == "generation_changed":
        current["generation_id"] = 2

    @contextmanager
    def hold_profile(_):
        yield None, None, None if failure in {"profile_missing", "cold_profile_missing"} else local, (
            "changed" if failure == "profile_changed" else "profile-id")

    calls = []

    def verify(*args, **kwargs):
        calls.append((args, kwargs))
        if failure == "raw_missing":
            raise PermissionError("native Raw no longer available")
        return b"{}"

    monkeypatch.setattr(routes, "hold_profile", hold_profile)
    monkeypatch.setattr(routes, "read_local_source_identity", lambda *args: failure != "identity_changed")
    monkeypatch.setattr(routes, "preview_runtime_target", lambda *args: SimpleNamespace(
        kind="switch" if failure == "wrong_kind" else "ac", role="PRIMARY", address="192.0.2.200"))
    monkeypatch.setattr(routes, "verify_native_ac_current", verify)
    root, handles = object(), object()
    with routes._hold_native_trackside_status_verifier(runtime, site, root, handles) as check:
        assert check(current) == ({} if failure is None else None)
    if failure in (None, "raw_missing"):
        assert calls == [((site, root, handles, current), {"role": "PRIMARY", "address": "192.0.2.200"})]
    else:
        assert calls == []


def test_formal_summary_route_reads_native_runtime_facts_with_static_fallback(inventory, monkeypatch):
    from netconsole.backend import v2_persistent_trackside_ap as routes

    site, scope, _, _, _, _, source, *_ = inventory
    publish_trackside_ap_states(inventory, [{"ap_mac": "aa:bb:cc:dd:ee:ff", "state_raw": "R/B"}])
    live = _ReadOnlySite(site.directory, site.site_id, Event(), domains=("static",))
    failed = False
    profile_missing = False
    local = SimpleNamespace(source_id=source, generation_id=1, name="TEST local", state="COMMITTED")

    @contextmanager
    def hold_profile(runtime):
        yield None, None, None if profile_missing else local, "profile-id"

    monkeypatch.setattr(routes, "hold_profile", hold_profile)
    monkeypatch.setattr(routes, "read_local_source_identity", lambda *args: True)
    monkeypatch.setattr(routes, "verify_native_ac_current", lambda *args, **kwargs: b"{}")
    monkeypatch.setattr(routes, "_verify_native_lldp_current", lambda *args, **kwargs: None)

    @contextmanager
    def hold_site(**kwargs):
        if failed:
            raise PermissionError("runtime temporarily unavailable")
        yield scope, None, None

    runtime = SimpleNamespace(enrollment=SimpleNamespace(site_id=site.site_id, root=site.directory.parent),
        matches=lambda *_: True, hold_site=hold_site, _local_profile_id="profile-id")
    app = FastAPI()
    app.add_middleware(DesktopSessionMiddleware, token=_TOKEN)
    install_persistent_trackside_ap_route(app, live, _LAUNCH, runtime=runtime)
    with TestClient(app) as client:
        params = {"site_id": str(site.site_id), "requested_launch_id": _LAUNCH, "ap_name": "unplanned"}
        result = client.get(_PATH + "/summary", params=params, headers={DESKTOP_SESSION_HEADER: _TOKEN})
        assert result.status_code == 200 and result.json()["last_reported_online_count"] == 1
        assert result.json()["planned_count"] == 0 and result.json()["planning_target_count"] is None
        profile_missing = True
        for remembered_profile in ("profile-id", None):
            runtime._local_profile_id = remembered_profile
            result = client.get(_PATH + "/summary", params=params, headers={DESKTOP_SESSION_HEADER: _TOKEN})
            assert result.status_code == 200 and result.json()["unknown_count"] == 1
            assert result.json()["last_reported_online_count"] == 0 and result.json()["status_facts"] == "unavailable"
        failed = True
        result = client.get(_PATH + "/summary", params=params, headers={DESKTOP_SESSION_HEADER: _TOKEN})
        assert result.status_code == 200 and result.json()["inventory_count"] == 1
        assert result.json()["unknown_count"] == 1 and result.json()["status_facts"] == "unavailable"


@pytest.mark.parametrize("history_origin", ["unindexed_peer", "unindexed_local", "exact_peer", "local", "previous_peer_generation"])
def test_formal_summary_checks_peer_ac_current_against_original_history(inventory, monkeypatch, history_origin):
    from netconsole.backend import v2_persistent_trackside_ap as routes
    from netconsole.repositories.v2_persistent_collection_tasks import admit_collection_task, transition_collection_task
    from netconsole.repositories.v2_persistent_fit_ap_resources import (
        commit_terminal_fit_ap_resource_snapshot, publish_fit_ap_resource_snapshot,
    )

    site, scope, ap, _, _, ac, source, *_ = inventory
    address = site.register_management_address(ac, "PRIMARY", "192.0.2.200")
    peer = site.register_source("TEST independent peer")
    peer_generation = site.enroll_source_generation(peer)
    for local_id, device in enumerate((ac, ap), 1):
        site.bind_source_device(SourceDeviceKey(peer, peer_generation, local_id), device)
    items = [{"ap_mac": "aa:bb:cc:dd:ee:ff", "state_raw": "OFFLINE"}]
    if history_origin in {"unindexed_peer", "unindexed_local"}:
        current_source, current_generation = (source, 1) if history_origin == "unindexed_local" else (peer, peer_generation)
        publish_fit_ap_resource_snapshot(scope, task_id=110, session_id=111, ac_id=ac, address_id=address,
            source_id=current_source, generation_id=current_generation, observed_at_ns=110, evidence="d" * 64, resources=items)
    else:
        original_source, original_generation = (source, 1) if history_origin == "local" else (peer, peer_generation)
        admitted = admit_collection_task(scope, operation="AC_FIT_AP_RESOURCES", session_id=None,
            source_id=original_source, generation_id=original_generation, device_id=ac, address_id=address,
            role="PRIMARY", admitted_at_ns=109)
        transition_collection_task(scope, admitted, expected="ADMITTED", state="DISPATCH_CLAIMED")
        transition_collection_task(scope, admitted, expected="DISPATCH_CLAIMED", state="RUNNING")
        commit_terminal_fit_ap_resource_snapshot(scope, admitted, observed_at_ns=110,
            evidence="d" * 64, resources=items, raw_receipt_sha256="e" * 64, raw_file_id="f" * 32, receipt_file_id="a" * 32)
        if history_origin == "previous_peer_generation":
            peer_generation = site.enroll_source_generation(peer)
            for local_id, device in enumerate((ac, ap), 1):
                site.bind_source_device(SourceDeviceKey(peer, peer_generation, local_id), device)
        if history_origin in {"local", "previous_peer_generation"}:
            with closing(site._open("dynamic", writable=True)) as db, db:
                db.execute("UPDATE fit_ap_resource_current SET source_id=?,generation_id=? WHERE ac_id=? AND address_id=?",
                    (peer, peer_generation, ac, address))

    @contextmanager
    def hold_profile(_runtime):
        yield None, None, SimpleNamespace(source_id=source, generation_id=1, name="TEST collector", state="COMMITTED"), "profile-id"

    @contextmanager
    def hold_site():
        yield scope, None, None

    monkeypatch.setattr(routes, "hold_profile", hold_profile)
    monkeypatch.setattr(routes, "read_local_source_identity", lambda *_: True)
    monkeypatch.setattr(routes, "_verify_native_lldp_current", lambda *args, **kwargs: None)
    runtime = SimpleNamespace(enrollment=SimpleNamespace(site_id=site.site_id, root=site.directory.parent),
        matches=lambda *_: True, hold_site=hold_site, _local_profile_id="profile-id")
    live = _ReadOnlySite(site.directory, site.site_id, Event(), domains=("static",))
    app = FastAPI()
    app.add_middleware(DesktopSessionMiddleware, token=_TOKEN)
    install_persistent_trackside_ap_route(app, live, _LAUNCH, runtime=runtime)
    with TestClient(app) as client:
        result = client.get(_PATH + "/summary", params={
            "site_id": str(site.site_id), "requested_launch_id": _LAUNCH, "ap_name": "unplanned",
        }, headers={DESKTOP_SESSION_HEADER: _TOKEN})
    assert result.status_code == 200, result.text
    summary = result.json()
    unavailable = history_origin in {"unindexed_local", "local", "previous_peer_generation"}
    assert summary["last_reported_online_count"] == 0
    assert summary["last_reported_offline_count"] == (0 if unavailable else 1)
    assert summary["unknown_count"] == (1 if unavailable else 0)
    assert summary["status_facts"] == ("unavailable" if unavailable else "available")
    assert summary["newest_status_observed_at_ns"] == (None if unavailable else "110")


def test_status_reports_remain_independent_of_unavailable_optical_store(inventory):
    from netconsole.repositories.v2_persistent_trackside_ap import read_trackside_ap_inventory_summary

    site, scope, *_ = inventory
    publish_trackside_ap_states(inventory, [{"ap_mac": "aa:bb:cc:dd:ee:ff", "state_raw": "R/M"}])
    with closing(site._open("dynamic", writable=True)) as db, db:
        db.execute("DROP TABLE fit_ap_optical_current")
    summary = read_trackside_ap_inventory_summary(scope)
    assert summary["last_reported_online_count"] == 1 and summary["unknown_count"] == 1


def test_station_identity_filters_distinguish_same_name_organizations(inventory):
    site, scope, ap, *_ = inventory
    with closing(site._open("static")) as static:
        original_org = static.execute("SELECT org_id FROM devices WHERE device_id=?", (ap,)).fetchone()[0]
    other_org = site.register_organization("TEST station", "depot")
    other_ap = site.register_device("TEST depot AP", kind="fit_ap", org_id=other_org)
    app = FastAPI()
    app.add_middleware(DesktopSessionMiddleware, token=_TOKEN)
    install_persistent_trackside_ap_route(app, scope, _LAUNCH)
    params = {"site_id": str(site.site_id), "requested_launch_id": _LAUNCH}
    headers = {DESKTOP_SESSION_HEADER: _TOKEN}
    with TestClient(app) as client:
        for organization, device in ((original_org, ap), (other_org, other_ap)):
            filtered = params | {"station_id": str(organization)}
            result = client.get(_PATH, params=filtered, headers=headers)
            assert result.status_code == 200 and [row["fit_ap_id"] for row in result.json()["items"]] == [device]
            assert client.get(_PATH + "/summary", params=filtered, headers=headers).json()["inventory_count"] == 1
        named = params | {"station": "TEST station"}
        assert client.get(_PATH + "/summary", params=named, headers=headers).json()["inventory_count"] == 2
        assert client.get(_PATH, params=named | {"station_id": str(other_org)}, headers=headers).status_code == 400
        assert client.get(_PATH + "/summary", params=params | {"station_id": "01"}, headers=headers).status_code == 400


@pytest.mark.parametrize("alias", [False, True])
def test_exact_switch_detail_identity_disambiguates_management_address_observation(inventory, alias):
    site, scope, ap, _, _, _, source, peer, _, _ = inventory
    initial = read_trackside_ap_business(scope)["items"][0]
    switch = initial["switch_device_id"]
    assert initial["fit_ap_id"] == ap and switch is not None
    original_address = initial["switch_address_id"]
    assert original_address is not None
    backup = site.register_management_address(switch, "BACKUP", "192.0.2.19")
    generation = 1  # inventory enrolls the source once
    if alias:
        peer = peer | {"local_interface": "GigabitEthernet1/0/1", "neighbor_mac": "aabb.ccdd.eeff"}
    data = json.dumps([peer], sort_keys=True, separators=(",", ":"))
    _publish_verified_switch_lldp(scope, (switch, backup, source, generation, 100, "b"*64, data))
    tied = read_trackside_ap_business(scope)["items"][0]
    assert tied["association_state"] == "reported_ip_match" and tied["switch_device_id"] == switch
    assert tied["switch_address_id"] is None
    _publish_verified_switch_lldp(scope, (switch, backup, source, generation, 102, "c"*64, data))
    newest = read_trackside_ap_business(scope)["items"][0]
    assert newest["switch_address_id"] == backup and newest["lldp_observed_at_ns"] == "102"


def publish_trackside_switch_port(inventory, *, ports, stamp=103, task=901, backup=False):
    from netconsole.repositories.v2_persistent_switch_ports import publish_switch_port_snapshot

    site, scope, ap, _, _, _, source, *_ = inventory
    current = next(row for row in read_trackside_ap_business(scope)["items"] if row["fit_ap_id"] == ap)
    switch = current["switch_device_id"]
    address = current["switch_address_id"]
    if backup:
        address = site.register_management_address(switch, "BACKUP", "192.0.2.99")
    with closing(site._open("static")) as db:
        generation = db.execute("SELECT max(generation_id) FROM source_generations WHERE source_id=?", (source,)).fetchone()[0]
    return publish_switch_port_snapshot(
        scope, task_id=task, session_id=task + 1, device_id=switch, address_id=address,
        source_id=source, generation_id=generation, observed_at_ns=stamp, evidence="d"*64, ports=ports,
    )


def test_port_proof_rejection_preserves_lldp_and_independent_ap_optical(inventory):
    from netconsole.repositories.v2_persistent_trackside_ap import iter_trackside_ap_snapshot_pages

    _, scope, *_ = inventory
    publish_trackside_switch_port(inventory, ports=[{"interface_name": "GE1/0/1", "link_status": "UP", "rx_power": "-3"}])
    calls = []

    def reject(row):
        calls.append(row)
        return False

    before = read_trackside_ap_business(scope)["items"][0]
    page = read_trackside_ap_business(scope, _verify_ports=reject)
    after = page["items"][0]
    assert before["switch_rx_power"] == -3 and before["link_status"] == "UP"
    assert after["switch_rx_power"] is after["link_status"] is after["switch_port_observed_at_ns"] is None
    assert after["association_state"] == "reported_ip_match" and after["ap_rx_power"] == -7.5
    assert page["facts_status"] == "available"
    assert list(iter_trackside_ap_snapshot_pages(scope, _verify_ports=reject))[0] == page
    assert read_trackside_ap_business(scope, ap_name="unplanned", association_state="reported_ip_match",
        _verify_ports=reject)["items"][0] == after
    assert len(calls) == 3 and all(row[4] == 103 and row[5] == "d"*64 for row in calls)


@pytest.mark.parametrize("failure", [None, "profile_missing", "generation_changed", "wrong_kind", "raw_missing"])
def test_port_proof_helper_reuses_native_verifier_and_checks_each_snapshot_once(inventory, monkeypatch, failure):
    from netconsole.backend import v2_persistent_trackside_ap as routes

    site, _, _, _, _, _, source, *_ = inventory
    local = SimpleNamespace(source_id=source, generation_id=1, name="TEST local", state="COMMITTED")
    runtime = SimpleNamespace(_local_profile_id="profile-id")

    @contextmanager
    def profile(_):
        yield None, None, None if failure == "profile_missing" else local, "profile-id"

    calls = []

    def native(*args, **kwargs):
        calls.append((args, kwargs))
        if failure == "raw_missing":
            raise ValueError("native receipt differs")

    monkeypatch.setattr(routes, "hold_profile", profile)
    monkeypatch.setattr(routes, "read_local_source_identity", lambda *args: True)
    monkeypatch.setattr(routes, "preview_runtime_target", lambda *args: SimpleNamespace(
        kind="ac" if failure == "wrong_kind" else "switch", role="PRIMARY", address="192.0.2.10"))
    monkeypatch.setattr(routes, "_verified_native_port_current", native)
    raw = json.dumps([{"interface_name": "GE1/0/1", "link_status": "UP"}])
    row = (1, 1, source, 2 if failure == "generation_changed" else 1, 103, "d"*64, raw)
    root = object()
    with routes._hold_native_trackside_port_verifier(runtime, site, root) as verify:
        assert verify(row) is (failure is None)
        assert verify(row) is (failure is None)
    if failure in (None, "raw_missing"):
        assert len(calls) == 1
        args, kwargs = calls[0]
        assert args[:2] == (site, root) and args[2]["observed_at_ns"] == "103"
        assert args[2]["items"][0]["link_status"] == "UP"
        assert kwargs == {"device_id": 1, "address_id": 1, "role": "PRIMARY",
                          "address": "192.0.2.10", "source": source, "generation": 1, "native_required": True}
    else:
        assert calls == []


def test_native_page_and_export_use_same_port_proof_callback(inventory, monkeypatch):
    from io import BytesIO
    from openpyxl import load_workbook
    from netconsole.backend import v2_persistent_trackside_ap as routes
    from netconsole.repositories import v2_persistent_collection_tasks as collection_tasks
    from netconsole.repositories.v2_persistent_device_metadata import write_device_metadata

    monkeypatch.setattr(collection_tasks, "read_latest_collection_history",
        lambda *_args, **_kwargs: SimpleNamespace(outcome="OBSERVED", observed_at_ns=101))

    site, scope, ap, *_ = inventory
    write_device_metadata(site, ap, vendor=None, model="WA6521", serial=None, expected_updated_at_ns=None)
    publish_trackside_switch_port(inventory, ports=[{"interface_name": "GE1/0/1", "link_status": "UP", "rx_power": "-3"}])
    live = _ReadOnlySite(site.directory, site.site_id, Event(), domains=("static",))
    calls = []
    optical_calls = []
    active_verifiers = set()
    root_path = site.directory.parent

    def open_checked(path, _held, *, directory, read_control):
        assert path == root_path / "config" and directory and read_control
        if not path.is_dir():
            raise FileNotFoundError(path)
        return 1, SimpleNamespace(volume=1)

    root = SimpleNamespace(canonical_root=root_path, api=SimpleNamespace(open_checked=open_checked),
                           acl=SimpleNamespace(check=lambda *_, **__: None), volume_id="0000000000000001")

    @contextmanager
    def hold_site(**kwargs):
        yield scope, root, None

    @contextmanager
    def port_verifier(*args):
        def reject(row):
            assert active_verifiers == {"optical", "ports"}
            calls.append(row[:6])
            return False
        active_verifiers.add("ports")
        try:
            yield reject
        finally:
            active_verifiers.remove("ports")

    @contextmanager
    def optical_verifier(*args):
        def verify(ap, address, observations):
            assert active_verifiers == {"optical", "ports"}
            optical_calls.append((ap, address, observations))
            return True
        active_verifiers.add("optical")
        try:
            yield verify
        finally:
            active_verifiers.remove("optical")

    @contextmanager
    def lldp_verifier(*args):
        yield lambda *_: True

    monkeypatch.setattr(routes, "_hold_native_trackside_optical_verifier", optical_verifier)
    monkeypatch.setattr(routes, "_hold_native_trackside_lldp_verifier", lldp_verifier)
    monkeypatch.setattr(routes, "_hold_native_trackside_port_verifier", port_verifier)
    runtime = SimpleNamespace(enrollment=SimpleNamespace(site_id=site.site_id, root=site.directory.parent),
        matches=lambda *_: True, hold_site=hold_site, collector_guard_drained=True)
    app = FastAPI()
    app.add_middleware(DesktopSessionMiddleware, token=_TOKEN)
    install_persistent_trackside_ap_route(app, live, _LAUNCH, runtime=runtime)
    params = {"site_id": str(site.site_id), "requested_launch_id": _LAUNCH}
    headers = {DESKTOP_SESSION_HEADER: _TOKEN}
    with TestClient(app) as client:
        settings_endpoint = _PATH + "/optical-settings"
        denied = client.get(settings_endpoint, params=params)
        assert denied.status_code == 401
        wrong_launch = client.get(settings_endpoint, params=params | {"requested_launch_id": "c"*32}, headers=headers)
        assert wrong_launch.status_code == 409
        repeated = client.get(settings_endpoint, params=[*params.items(), ("site_id", str(site.site_id))], headers=headers)
        assert repeated.status_code == 400
        wrong_root = site.directory
        with monkeypatch.context() as patch:
            patch.setattr(root, "canonical_root", wrong_root)
            assert client.get(settings_endpoint, params=params, headers=headers).status_code == 503
        initial = client.get(settings_endpoint, params=params, headers=headers)
        assert initial.status_code == 200 and initial.headers["cache-control"] == "no-store"
        assert initial.json() == {"threshold_dbm": None, "version": None, "default_threshold_dbm": -13.99}
        invalid = client.put(settings_endpoint, params=params, headers=headers,
                             json={"threshold_dbm": True, "expected_version": None})
        assert invalid.status_code == 400
        nonfinite = client.put(settings_endpoint, params=params, headers=headers | {"Content-Type": "application/json"},
                               content='{"threshold_dbm": 1e400, "expected_version": null}')
        assert nonfinite.status_code == 400
        assert not (root_path / "config").exists()

        unconfigured = client.get(_PATH, params=params, headers=headers)
        assert unconfigured.status_code == 200 and unconfigured.json()["optical_settings_version"] is None
        assert unconfigured.json()["items"][0]["ap_business_optical_status"] == "unknown"
        unconfigured_exports = (
            params | {"mode": "selected", "selected_ids": str(ap), "expected_optical_settings_version": "none"},
            params | {"mode": "filtered", "ap_name": "unplanned", "expected_optical_settings_version": "none"},
        )
        for export_query in unconfigured_exports:
            exported = client.get(_PATH + "/export", params=export_query, headers=headers)
            assert exported.status_code == 200, exported.text
            loaded = load_workbook(BytesIO(exported.content))
            try:
                assert loaded["观测证据"].cell(2, 12).value == "unknown"
                assert dict(loaded["证据范围"].values)["Optical settings version"] is None
            finally:
                loaded.close()
        invalid_anomaly_query = unconfigured_exports[1] | {"optical_anomaly_only": "1"}
        assert client.get(_PATH + "/export", params=invalid_anomaly_query, headers=headers).status_code == 400

        first_body = {"threshold_dbm": -7.5, "expected_version": None}
        first = client.put(settings_endpoint, params=params, headers=headers, json=first_body)
        assert first.status_code == 200, first.text
        first_version = first.json()["version"]
        for export_query in unconfigured_exports:
            conflict = client.get(_PATH + "/export", params=export_query, headers=headers)
            assert conflict.status_code == 409 and conflict.headers["cache-control"] == "no-store"
        stale_write = client.put(settings_endpoint, params=params, headers=headers, json=first_body)
        assert stale_write.status_code == 409
        page = client.get(_PATH, params=params, headers=headers)
        assert page.status_code == 200 and page.json()["items"][0]["switch_rx_power"] is None
        assert page.json()["items"][0]["ap_rx_power"] == -7.5
        assert page.json()["items"][0]["ap_business_optical_status"] == "normal"
        assert page.json()["optical_settings_version"] == first_version

        updated = client.put(settings_endpoint, params=params, headers=headers,
                             json={"threshold_dbm": -7, "expected_version": first_version})
        assert updated.status_code == 200, updated.text
        updated_version = updated.json()["version"]
        assert updated_version != first_version
        searched = client.get(_PATH, params=params | {"query": "ge1/0/1"}, headers=headers)
        assert searched.status_code == 200
        assert [row["fit_ap_id"] for row in searched.json()["items"]] == [ap]
        assert searched.json()["optical_threshold_dbm"] == -7
        assert searched.json()["optical_settings_version"] == updated_version
        assert searched.json()["items"][0]["ap_business_optical_status"] == "abnormal"
        export_params = params | {"mode": "filtered", "ap_name": "unplanned", "optical_anomaly_only": "1"}
        stale_export = client.get(_PATH + "/export", params=export_params | {"expected_optical_settings_version": first_version}, headers=headers)
        assert stale_export.status_code == 409
        workbook = client.get(_PATH + "/export", params=export_params | {"expected_optical_settings_version": updated_version}, headers=headers)
        assert workbook.status_code == 200
        loaded = load_workbook(BytesIO(workbook.content))
        try:
            assert loaded["轨旁AP业务"].cell(2, 8).value is None
            assert loaded["轨旁AP业务"].cell(2, 11).value == -7.5
            assert loaded["观测证据"].cell(2, 12).value == "abnormal"
            notes = dict(loaded["证据范围"].values)
            assert notes["Optical threshold dBm"] == -7
            assert notes["Optical settings version"] == updated_version
        finally:
            loaded.close()
        searched_workbook = client.get(_PATH + "/export", params=params | {"mode": "filtered", "query": "ge1/0/1"}, headers=headers)
        assert searched_workbook.status_code == 200
    assert len(calls) == 7 and all(call == calls[0] for call in calls)
    assert len(optical_calls) == 7 and all(call == optical_calls[0] for call in optical_calls)
    assert not active_verifiers


def test_current_native_port_fact_projects_only_exact_unique_verified_switch_address_and_interface(inventory):
    site, scope, ap, missing, *_ = inventory
    rows = [
        {"interface_name": "GigabitEthernet1/0/1", "link_status": "UP", "rx_power": "0", "status": "module_ready",
         "neighbor_ip": "192.0.2.21", "neighbor_mac": "aabb.ccdd.eeff"},
        {"interface_name": "GigabitEthernet1/0/2", "link_status": "DOWN", "rx_power": "-99"},
    ]
    assert publish_trackside_switch_port(inventory, ports=rows) == 2
    # A newer snapshot at another management address must never supply this row.
    publish_trackside_switch_port(inventory, ports=[rows[0] | {"rx_power": "-55"}], backup=True, stamp=105, task=903)
    before = {p.name: p.read_bytes() for p in site.directory.glob("*.sqlite3")}
    app = FastAPI()
    app.add_middleware(DesktopSessionMiddleware, token=_TOKEN)
    install_persistent_trackside_ap_route(app, scope, _LAUNCH)
    with TestClient(app) as client:
        result = client.get(_PATH, params={"site_id": str(site.site_id), "requested_launch_id": _LAUNCH},
                            headers={DESKTOP_SESSION_HEADER: _TOKEN})
        assert result.status_code == 200
        current, absent = result.json()["items"]
        assert current["fit_ap_id"] == ap and absent["fit_ap_id"] == missing
        assert (current["link_status"], current["switch_rx_power"], current["switch_port_observed_at_ns"]) == ("UP", 0, "103")
        assert current["switch_port_status"] == "module_ready"
        assert (current["updated_at"], current["lldp_observed_at_ns"], current["ap_optical_observed_at_ns"]) == ("103", "100", "101")
        assert current["switch_optical_status"] is None
        assert absent["link_status"] is absent["switch_rx_power"] is absent["switch_port_observed_at_ns"] is None
    assert before == {p.name: p.read_bytes() for p in site.directory.glob("*.sqlite3")}


@pytest.mark.parametrize("ports,stamp", [
    ([{"interface_name": "GE1/0/1", "link_status": "UP", "rx_power": "-4.5"}], 99),
    ([{"interface_name": "GE1/0/2", "link_status": "UP", "rx_power": "-4.5"}], 103),
    ([{"interface_name": "GE1/0/1", "link_status": "UP", "rx_power": "-4.5", "neighbor_ip": "192.0.2.22"}], 103),
    ([{"interface_name": "GE1/0/1", "link_status": "UP", "rx_power": "-4.5", "neighbor_mac": "11:22:33:44:55:66"}], 103),
    ([{"interface_name": "GE1/0/1", "link_status": "UP"}, {"interface_name": "GigabitEthernet1/0/1", "link_status": "DOWN"}], 103),
])
def test_current_switch_port_projection_rejects_stale_wrong_interface_peer_or_alias_collision(inventory, ports, stamp):
    _, scope, *_ = inventory
    publish_trackside_switch_port(inventory, ports=ports, stamp=stamp)
    row = read_trackside_ap_business(scope)["items"][0]
    assert row["link_status"] is row["switch_rx_power"] is row["switch_port_observed_at_ns"] is None
    assert row["association_state"] == "reported_ip_match" and row["ap_rx_power"] == -7.5
    assert row["updated_at"] == "101"


def test_switch_port_invalid_power_generation_and_missing_snapshot_never_fake_current_data(inventory):
    site, scope, _, _, _, _, source, *_ = inventory
    publish_trackside_switch_port(inventory, ports=[{
        "interface_name": "GE1/0/1", "link_status": "DOWN", "rx_power": "-12", "status": "no_module",
    }])
    row = read_trackside_ap_business(scope)["items"][0]
    assert (row["link_status"], row["switch_rx_power"], row["switch_port_observed_at_ns"]) == ("DOWN", None, "103")
    assert row["switch_port_status"] == "no_module"
    # A malformed optional snapshot must not invalidate separate verified AP/LLDP data.
    with closing(site._open("dynamic", writable=True)) as db, db:
        db.execute("UPDATE switch_port_current SET ports_json='{}'")
    row = read_trackside_ap_business(scope)["items"][0]
    assert row["link_status"] is row["switch_rx_power"] is None
    assert row["association_state"] == "reported_ip_match" and row["ap_rx_power"] == -7.5
    site.enroll_source_generation(source)
    row = read_trackside_ap_business(scope)["items"][0]
    assert row["switch_port_observed_at_ns"] is None and row["association_state"] == "not_observed"


def test_switch_port_status_alone_is_retained_as_exact_port_observation(inventory):
    _, scope, *_ = inventory
    publish_trackside_switch_port(inventory, ports=[{
        "interface_name": "GE1/0/1", "status": "no_module",
    }])
    row = read_trackside_ap_business(scope)["items"][0]
    assert row["switch_port_status"] == "no_module"
    assert row["switch_port_observed_at_ns"] == "103"
    assert row["link_status"] is row["switch_rx_power"] is None


def test_organization_subtree_filter_and_exact_persisted_placement_on_live_static(inventory):
    site, _, ap, missing, *_ = inventory
    with closing(site._open("static")) as db:
        station = db.execute("SELECT org_id FROM devices WHERE device_id=?", (ap,)).fetchone()[0]
        original_segment = db.execute("SELECT segment_id FROM fit_ap_segments WHERE fit_ap_id=?", (missing,)).fetchone()[0]
    child = site.register_organization("TEST group", "other", parent_id=station)
    same_name_other = site.register_organization("TEST group", "other")
    child_ap = site.register_device("child AP", kind="fit_ap", org_id=child)
    unrelated = site.register_device("unrelated", kind="fit_ap", org_id=same_name_other)
    site.assign_fit_ap_segment(child_ap, original_segment)
    site.assign_fit_ap_segment(ap, original_segment)
    view = _ReadOnlySite(site.directory, site.site_id, Event(), domains=("static",))
    app = FastAPI()
    app.add_middleware(DesktopSessionMiddleware, token=_TOKEN)
    install_persistent_trackside_ap_route(app, view, _LAUNCH)
    headers = {DESKTOP_SESSION_HEADER: _TOKEN}
    params = {"site_id": str(site.site_id), "requested_launch_id": _LAUNCH}
    before = {p.name: p.read_bytes() for p in site.directory.glob("*.sqlite3")}
    with TestClient(app) as client:
        direct = client.get(_PATH, params=params | {"organization_id": str(station)}, headers=headers).json()
        assert [r["fit_ap_id"] for r in direct["items"]] == [ap]
        expanded = client.get(_PATH, params=params | {"organization_id": str(station), "include_descendants": "1"}, headers=headers)
        assert expanded.status_code == 200
        assert [r["fit_ap_id"] for r in expanded.json()["items"]] == [ap, child_ap]
        assert expanded.json()["facts_status"] == "unavailable"
        assigned = expanded.json()["items"][1]
        assert assigned["organization"] == {"org_id": child, "name": "TEST group", "kind": "other"}
        assert assigned["site"] is None and assigned["planning_count"] == 1
        assert assigned["link_status"] is None
        other = client.get(_PATH, params=params | {"organization_id": str(same_name_other)}, headers=headers).json()
        assert [r["fit_ap_id"] for r in other["items"]] == [unrelated]
        summary = client.get(_PATH + "/summary", params=params | {"organization_id": str(station), "include_descendants": "1"}, headers=headers).json()
        assert summary["inventory_count"] == 2 and summary["planned_count"] == 2 and summary["assigned_station_count"] == 1
        assert client.get(_PATH, params=params | {"organization_id": str(station), "station_id": str(station)}, headers=headers).status_code == 400
        assert client.get(_PATH, params=params | {"include_descendants": "1"}, headers=headers).status_code == 400
        for device, relation in ((ap, "endpoint"), (child_ap, "not_endpoint"), (missing, "unassigned")):
            query = params | {"fit_ap_id": str(device)}
            placement = client.get(_PATH + "/placement", params=query, headers=headers)
            assert placement.status_code == 200
            body = placement.json()
            assert body["fit_ap_id"] == device and body["planning_count"] == 1
            item = body["items"][0]
            assert item["from_organization"]["org_id"] == station and item["direction"] == "up"
            assert item["organization_relation"] == relation
            assert body["next_cursor"] is None
        empty = client.get(_PATH + "/placement", params=params | {"fit_ap_id": str(unrelated)}, headers=headers).json()
        assert empty["planning_count"] == 0 and empty["items"] == []
        assert client.get(_PATH + "/placement", params=params | {"fit_ap_id": "999"}, headers=headers).status_code == 404
        assert client.get(_PATH + "/placement", params=params | {"fit_ap_id": str(ap)}, headers={}).status_code == 401
        assert client.get(_PATH + "/placement", params=params | {"fit_ap_id": str(ap), "requested_launch_id": "c"*32}, headers=headers).status_code == 409
    assert before == {p.name: p.read_bytes() for p in site.directory.glob("*.sqlite3")}


def test_whole_station_selection_previews_all_exact_targets_no_collection(inventory):
    site, scope, ap, missing, _, ac, *_ = inventory
    with closing(site._open("static")) as db:
        station = db.execute("SELECT org_id FROM devices WHERE device_id=?", (ap,)).fetchone()[0]
    subgroup = site.register_organization("Subgroup", "other", station)
    fallback = site.register_device("Only primary", kind="fit_ap", org_id=station)
    site.enroll_fit_ap(fallback, ac)
    site.register_management_address(fallback, "PRIMARY", "198.51.100.1")
    original = site.register_management_address(ap, "BACKUP", "192.0.2.23")
    good = site.register_management_address(ap, "BACKUP", "192.0.2.24")
    ambiguous = site.register_device("Ambiguous", kind="fit_ap", org_id=subgroup)
    site.enroll_fit_ap(ambiguous, ac)
    site.register_management_address(ambiguous, "BACKUP", "198.51.100.2")
    site.register_management_address(ambiguous, "BACKUP", "198.51.100.3")
    with closing(site._open("static", writable=True)) as db, db:
        db.execute(MANAGEMENT_ADDRESS_PERIODS_DDL)
        db.execute("INSERT INTO management_address_periods(address_id,closed_at_ns,successor_address_id) VALUES (?,?,?)",
                   (original, 100, good))
        db.execute("INSERT INTO management_address_periods(address_id,opened_at_ns) VALUES (?,?)", (good, 100))
        db.executemany("INSERT INTO devices(name,kind,org_id) VALUES(?,'fit_ap',?)", ((f"Bulk {i}", subgroup) for i in range(45)))
    before = {p.name:p.read_bytes() for p in site.directory.glob("*.sqlite3")}
    app = FastAPI()
    app.add_middleware(DesktopSessionMiddleware, token=_TOKEN)
    install_persistent_trackside_ap_route(app, scope, _LAUNCH)
    headers = {DESKTOP_SESSION_HEADER: _TOKEN}
    path = _PATH + "/selection"
    query = {"site_id": str(site.site_id), "requested_launch_id": _LAUNCH, "organization_id": str(station),
             "include_descendants": "1", "role": "BACKUP"}
    with TestClient(app) as client:
        assert client.get(path, params=query).status_code == 401
        response = client.get(path, params=query, headers=headers)
        assert response.status_code == 200, response.text
        result = response.json()
        assert result["target_count"] == 48 and result["ready_count"] == 1
        rows = {int(row["device_id"]): row for row in result["items"]}
        assert missing not in rows
        assert rows[ap]["state"] == "ready" and int(rows[ap]["address_id"]) == good
        assert rows[ap]["address"] == "192.0.2.24"
        assert rows[fallback]["state"] == "missing_address" and rows[fallback]["address"] is None
        assert rows[ambiguous]["state"] == "ambiguous_address" and rows[ambiguous]["address_id"] is None
        partial = client.get(path, params=query | {"include_descendants":"0"}, headers=headers).json()
        assert partial["target_count"] == 2
        for invalid, status in (({"requested_launch_id":"b"*32},409),({"role":"BOTH"},400),
                                ({"organization_id":"01"},400),({"source_id":"1"},400)):
            assert client.get(path, params=query | invalid, headers=headers).status_code == status
    assert before == {p.name:p.read_bytes() for p in site.directory.glob("*.sqlite3")}


def test_confirmed_switch_vendor_only_on_exact_current_association(inventory):
    from netconsole.repositories.v2_persistent_device_metadata import write_device_metadata
    site,scope,ap,missing,_,_,source,_,lldp,_=inventory
    original=read_trackside_ap_business(scope)["items"][0]
    switch=original["switch_device_id"]
    metadata=write_device_metadata(site,switch,vendor="User verified vendor",model=None,serial=None,expected_updated_at_ns=None)
    before={p.name:p.read_bytes() for p in site.directory.glob("*.sqlite3")}
    app=FastAPI();app.add_middleware(DesktopSessionMiddleware,token=_TOKEN)
    install_persistent_trackside_ap_route(app,scope,_LAUNCH)
    with TestClient(app) as client:
        page=client.get(_PATH,params={"site_id":str(site.site_id),"requested_launch_id":_LAUNCH},headers={DESKTOP_SESSION_HEADER:_TOKEN}).json()
        row,absent=page["items"]
        assert row["switch_vendor"]=="User verified vendor" and row["switch_vendor_source"]=="USER_CONFIRMED"
        assert row["switch_vendor_updated_at_ns"]==str(metadata.updated_at_ns)
        assert row["updated_at"]==original["updated_at"]
        assert absent["switch_vendor"] is absent["switch_vendor_source"] is None
    assert before=={p.name:p.read_bytes() for p in site.directory.glob("*.sqlite3")}
    # The same metadata must never attach to a missing/stale LLDP relation.
    site.enroll_source_generation(source)
    row=read_trackside_ap_business(scope)["items"][0]
    assert row["association_state"]=="not_observed" and row["switch_vendor"] is None


def test_business_optical_anomaly_filter_pages_verified_matches(inventory, monkeypatch):
    from netconsole.backend import v2_persistent_trackside_ap as routes
    from netconsole.repositories.v2_persistent_device_metadata import write_device_metadata

    site, scope, ap, missing, _, ac, source, peer, lldp, optics = inventory
    write_device_metadata(site, ap, vendor=None, model="WA6521", serial=None, expected_updated_at_ns=None)
    optics(stamp=102, rx=-8.0)
    late = site.register_device("TEST late AP", kind="fit_ap")
    site.enroll_fit_ap(late, ac)
    address = site.register_management_address(late, "PRIMARY", "192.0.2.23")
    write_device_metadata(site, late, vendor=None, model="WA6521", serial=None, expected_updated_at_ns=None)
    with closing(site._open("static")) as db:
        generation = db.execute("SELECT max(generation_id) FROM source_generations WHERE source_id=?", (source,)).fetchone()[0]
    site.bind_source_device(SourceDeviceKey(source, generation, 5), late)
    assert _publish_verified_fit_ap_optical(scope, ((late, address, "GE1/0/2", ac, source, generation,
        102, -9.0, -4.0, "unknown", "unknown", "d" * 64),))
    lldp([peer, {"neighbor_ip": "192.0.2.23", "neighbor_mac": "aa:bb:cc:dd:ee:01", "local_interface": "GE1/0/3"}], stamp=103)

    monkeypatch.setattr(routes, "read_optical_rx_threshold_snapshot", lambda _: (-7.5, "d" * 64))
    runtime = SimpleNamespace(enrollment=SimpleNamespace(site_id=site.site_id, root=site.directory.parent), matches=lambda *_: True)
    app = FastAPI()
    app.add_middleware(DesktopSessionMiddleware, token=_TOKEN)
    install_persistent_trackside_ap_route(app, scope, _LAUNCH, runtime=runtime)
    headers = {DESKTOP_SESSION_HEADER: _TOKEN}
    query = {"site_id": str(site.site_id), "requested_launch_id": _LAUNCH, "optical_anomaly_only": "1"}
    with TestClient(app) as client:
        response = client.get(_PATH, params=query | {"limit": 1}, headers=headers)
        assert response.status_code == 200, response.text
        page = response.json()
        assert [row["fit_ap_id"] for row in page["items"]] == [ap]
        assert page["items"][0]["optical_abnormal"] is True
        assert page["next_cursor"] == ap and page["scanned_count"] == 3
        next_page = client.get(_PATH, params=query | {"limit": 1, "after_id": ap}, headers=headers).json()
        assert [row["fit_ap_id"] for row in next_page["items"]] == [late]
        assert next_page["next_cursor"] is None
        planned = client.get(_PATH, params=query | {"planning_state": "segment_recorded"}, headers=headers).json()
        assert planned["items"] == []
        unfiltered = client.get(_PATH, params=query | {"optical_anomaly_only": "0"}, headers=headers).json()
        assert [row["fit_ap_id"] for row in unfiltered["items"]] == [ap, missing, late]
        assert client.get(_PATH, params=query | {"optical_anomaly_only": "x"}, headers=headers).status_code == 400
        assert client.get(_PATH, params=query | {"site_id": "1"}, headers=headers).status_code == 409
        assert client.get(_PATH + "/export", params=query | {"mode": "filtered", "planning_state": "not_recorded"},
            headers=headers).status_code == 400
        monkeypatch.setattr(routes, "read_optical_rx_threshold_snapshot", lambda _: (None, None))
        assert client.get(_PATH, params=query, headers=headers).status_code == 503

    static_only = _ReadOnlySite(site.directory, site.site_id, scope.closed, domains=("static",))
    with pytest.raises(ValueError, match="evidence unavailable"):
        read_trackside_ap_business(static_only, optical_anomaly_only=True,
            optical_threshold_dbm=-7.5, optical_settings_version="d" * 64)
    with pytest.raises(ValueError, match="anomaly filter"):
        read_trackside_ap_business(scope, optical_anomaly_only="1")


@pytest.mark.parametrize("extra",[121,1001])
def test_native_filter_crosses_empty_pages_before_actual_matches_and_rejects_scan_limit(inventory,monkeypatch,extra):
    from netconsole.repositories import v2_persistent_trackside_ap as reader

    site,scope,first,_,_,ac,source,*_=inventory
    from netconsole.repositories.v2_persistent_fit_ap_optical import _publish_verified_fit_ap_optical
    # A sparse matching row beyond multiple ordinary inventory pages.
    for i in range(extra):
        late=site.register_device(f"Scope AP {i:03}",kind="fit_ap")
    with closing(site._open("static")) as db:
        generation=db.execute("SELECT max(generation_id) FROM source_generations WHERE source_id=?",(source,)).fetchone()[0]
    site.enroll_fit_ap(late,ac)
    address=site.register_management_address(late,"PRIMARY","192.0.2.200")
    site.bind_source_device(SourceDeviceKey(source,generation,50),late)
    assert _publish_verified_fit_ap_optical(scope,((late,address,"GE1/0/1",ac,source,generation,105,-8.5,-4.0,"unknown","unknown","d"*64),))
    app=FastAPI();app.add_middleware(DesktopSessionMiddleware,token=_TOKEN)
    install_persistent_trackside_ap_route(app,scope,_LAUNCH)
    headers={DESKTOP_SESSION_HEADER:_TOKEN}
    query={"site_id":str(site.site_id),"requested_launch_id":_LAUNCH,"limit":"1","optical_state":"observed"}
    from time import perf_counter
    with TestClient(app) as client:
        start=perf_counter()
        got=client.get(_PATH,params=query,headers=headers)
        first_elapsed=perf_counter()-start
        assert got.status_code==200,got.text
        page=got.json()
        assert [item["fit_ap_id"] for item in page["items"]]==[first]
        assert page["next_cursor"]==first and page["scanned_count"]==extra+2
        start=perf_counter()
        got=client.get(_PATH,params={**query,"after_id":str(first)},headers=headers)
        print(f"AP evidence filter inventory={extra+2} first_http_ms={first_elapsed*1000:.3f} next_http_ms={(perf_counter()-start)*1000:.3f}")
        assert got.status_code==200,got.text
        page=got.json()
        assert [item["fit_ap_id"] for item in page["items"]]==[late]
        assert page["next_cursor"] is None and page["scanned_count"]==extra+1
        assert page["items"][0]["ap_rx_power"]==-8.5
        monkeypatch.setattr(reader,"_MAX_FILTER_SCAN",40)
        assert client.get(_PATH,params=query,headers=headers).status_code==409
        assert client.get(_PATH,params={**query,"association_state":"offline"},headers=headers).status_code==400
    # Do not present missing Dynamic as "not observed" or zero matches.
    static_only=_ReadOnlySite(site.directory,site.site_id,scope.closed,domains=("static",))
    static_app=FastAPI();static_app.add_middleware(DesktopSessionMiddleware,token=_TOKEN)
    install_persistent_trackside_ap_route(static_app,static_only,_LAUNCH)
    with TestClient(static_app) as client:
        assert client.get(_PATH,params={**query,"optical_state":"not_observed"},headers=headers).status_code==503
        got=client.get(_PATH,params={**query,"optical_state":"unavailable"},headers=headers)
        assert got.status_code==200,got.text
        page=got.json()
        assert page["facts_status"]=="unavailable" and page["scanned_count"]==2 and page["next_cursor"]==first
        assert page["items"][0]["ap_optical_state"]=="unavailable"
