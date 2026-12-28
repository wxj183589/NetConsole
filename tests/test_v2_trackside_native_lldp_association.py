"""Trackside network association must retain the original LLDP proof boundary."""
from contextlib import contextmanager
from io import BytesIO
from threading import Event

import pytest
from openpyxl import load_workbook
from fastapi import FastAPI
from fastapi.testclient import TestClient

from netconsole.application.rail_transit import v2_persistent_switch_lldp as raw
from netconsole.backend import v2_product_runtime_admission as admission
from netconsole.backend import v2_product_switch_lldp_approval as fixed
from netconsole.backend import v2_product_local_source as profile
from netconsole.backend.desktop_session import DESKTOP_SESSION_HEADER, DesktopSessionMiddleware
from netconsole.backend.v2_persistent_collection_admission import open_catalog_collection_scheduler
from netconsole.backend.v2_persistent_switch_lldp import install_persistent_switch_lldp_route
from netconsole.backend.v2_persistent_trackside_ap import install_persistent_trackside_ap_route
from netconsole.backend.v2_product_runtime_switch_lldp import ProductRuntimeSwitchLldpCoordinator
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample
from netconsole.core.v2_integer_identity import SourceDeviceKey
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.repositories.v2_persistent_device_metadata import write_device_metadata
from netconsole.repositories.v2_persistent_fit_ap_resources import publish_fit_ap_resource_snapshot
from test_v2_persistent_fit_ap import enrolled_fit_ap  # noqa: F401
from test_v2_persistent_switch_lldp import _END, _HEADER, _ROW
from test_v2_persistent_switch_ports import _zte_outputs
from test_v2_product_runtime_optical import ordinary  # noqa: F401


@pytest.mark.parametrize("damage", ["raw_missing", "raw_changed"])
@pytest.mark.parametrize("profile_missing", [False, True])
@pytest.mark.parametrize("vendor", ["H3C", "ZTE"])
def test_native_trackside_association_rejects_unconfirmed_lldp(ordinary, monkeypatch, damage, profile_missing, vendor):  # noqa: F811
    f = ordinary
    site = f.site
    station = site.register_organization("Network station", "station")
    switch = site.register_device("Network switch", kind="switch", org_id=station)
    address = site.register_management_address(switch, "PRIMARY", "192.0.2.81")
    ac = site.register_device("Network AC", kind="ac")
    ap = site.register_device("Network AP", kind="fit_ap", org_id=station)
    site.enroll_fit_ap(ap, ac)
    site.register_management_address(ap, "PRIMARY", "192.0.2.27" if vendor == "ZTE" else "192.0.2.20")
    write_device_metadata(site, switch, vendor=vendor, model=None, serial=None, expected_updated_at_ns=None)
    if vendor == "ZTE":
        # The peer AC report supplies state independently of the local switch receipt.
        ac_address = site.register_management_address(ac, "PRIMARY", "192.0.2.83")
        source = site.register_source("Peer AC fixture")
        generation = site.enroll_source_generation(source)
        for local_id, device in enumerate((ac, ap), 1):
            site.bind_source_device(SourceDeviceKey(source, generation, local_id), device)
        publish_fit_ap_resource_snapshot(_ReadOnlySite(site.directory, site.site_id, Event()),
            task_id=200, session_id=201, ac_id=ac, address_id=ac_address, source_id=source,
            generation_id=generation, observed_at_ns=202, evidence="d" * 64,
            resources=[{"ap_mac": "02aa.bbcc.0002", "state_raw": "OFFLINE"}])
    for module in (raw, fixed):
        monkeypatch.setattr(module, "pin_persistent_windows_root", admission.pin_persistent_windows_root)
        monkeypatch.setattr(module, "_reserve_persistent_v2_collector", admission._reserve_persistent_v2_collector)
    monkeypatch.setattr(raw, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    publish = raw._publish_approved_empty_pair
    monkeypatch.setattr(raw, "_publish_approved_empty_pair",
        lambda *a, **kw: publish(*a, **kw, write_and_flush=lambda path, body: path.write_bytes(body)))
    payload = _HEADER + _ROW + _END
    outputs = _zte_outputs()
    for command in raw._ZTE_LLDP_COMMANDS[1:]:
        outputs[command] = "ZXR10#" + command + "\n" + outputs[command] + "ZXR10#\n"

    class Host:
        host = "192.0.2.81"

        def send_command_timing(self, command, **kwargs):
            return outputs[command] if vendor == "ZTE" else payload.decode()

    @contextmanager
    def session(slot, *, credential_provider, **kwargs):
        assert credential_provider(slot).slot == slot
        yield Host()

    monkeypatch.setattr(fixed, "open_native_switch_ssh_session", session)
    budget = ResourceBudget()
    owner = ProductRuntimeSwitchLldpCoordinator(f.runtime, "SWITCH_LLDP", budget=budget,
        sample=lambda: ResourceSample(budget.disk_soft_bytes + 1))
    token = "b" * 32
    prepared = owner.prepare(switch, address, token)
    owner.provide(token, prepared, 22, "fixture", "synthetic")
    app = FastAPI()
    app.add_middleware(DesktopSessionMiddleware, token=token)
    view = _ReadOnlySite(site.directory, site.site_id, Event(), domains=("static",))
    headers = {DESKTOP_SESSION_HEADER: token}
    query = {"site_id": str(site.site_id), "requested_launch_id": f.launch}
    direct = "/api/v2/integer/catalog/switch-lldp"
    business = "/api/v2/integer/catalog/trackside-ap"
    with open_catalog_collection_scheduler() as scheduler:
        install_persistent_switch_lldp_route(app, view, f.launch, runtime_owner=owner, scheduler=scheduler)
        install_persistent_trackside_ap_route(app, view, f.launch, runtime=f.runtime)
        with TestClient(app) as client:
            target = query | {"device_id": str(switch), "address_id": str(address)}
            result = client.post(direct + "/collect", params=target,
                headers=headers | {"x-netconsole-switch-request": token})
            assert result.status_code == 200 and result.json()["status"] == "observed", result.text
            proof = owner.read_collection_evidence(int(result.json()["task_id"]))
            if profile_missing:
                pin_profile = profile._pin_raw_object

                def missing_profile(root, path, *args, **kwargs):
                    if path == f.profile_path:
                        raise FileNotFoundError(path)
                    return pin_profile(root, path, *args, **kwargs)

                monkeypatch.setattr(profile, "_pin_raw_object", missing_profile)
            scoped = query | {"station_id": str(station)}
            before = client.get(business, params=scoped, headers=headers)
            assert before.status_code == 200, before.text
            assert before.json()["items"][0]["association_state"] == "reported_ip_match"
            if vendor == "ZTE" and not profile_missing:
                summary = client.get(business + "/summary", params=scoped, headers=headers)
                assert summary.status_code == 200 and summary.json()["last_reported_offline_count"] == 1, summary.text
            raw_path = site.directory / "raw" / proof.item.raw_locator
            original_raw = raw_path.read_bytes()
            if damage == "raw_missing":
                raw_path.unlink()
            else:
                needle = b"PEER" if vendor == "ZTE" else b"NEIGHBOR"
                raw_path.write_bytes(original_raw.replace(needle, b"X" * len(needle)))
            assert client.get(direct, params=target, headers=headers).status_code == 503
            page = client.get(business, params=scoped, headers=headers)
            assert page.status_code == 200, page.text
            row = page.json()["items"][0]
            assert row["association_state"] == "unavailable", row
            assert row["switch_device_id"] is None and row["switch_address_id"] is None, row
            if vendor == "ZTE":
                summary = client.get(business + "/summary", params=scoped, headers=headers)
                assert summary.status_code == 200, summary.text
                assert summary.json()["last_reported_offline_count"] == 0, summary.text
                assert summary.json()["unknown_count"] == 1, summary.text
            unavailable = client.get(business, params=scoped | {"association_state": "unavailable"}, headers=headers)
            confirmed = client.get(business, params=scoped | {"association_state": "reported_ip_match"}, headers=headers)
            assert unavailable.status_code == 200 and len(unavailable.json()["items"]) == 1, unavailable.text
            assert confirmed.status_code == 200 and confirmed.json()["items"] == [], confirmed.text
            exported = client.get(business + "/export", params=query | {"mode": "selected", "selected_ids": str(ap)}, headers=headers)
            assert exported.status_code == 200, exported.text
            workbook = load_workbook(BytesIO(exported.content), read_only=True, data_only=True)
            business_sheet = workbook["轨旁AP业务"]
            assert all("Network switch" not in str(cell) for row_values in business_sheet.iter_rows(values_only=True) for cell in row_values)
            detail = workbook["观测证据"]
            assert list(detail.iter_rows(values_only=True))[1][4] == "unavailable"
            workbook.close()
            raw_path.write_bytes(original_raw)
            recovered = client.get(business, params=scoped, headers=headers)
            assert recovered.status_code == 200 and recovered.json()["items"][0]["association_state"] == "reported_ip_match", recovered.text
            if vendor == "ZTE" and not profile_missing:
                summary = client.get(business + "/summary", params=scoped, headers=headers)
                assert summary.status_code == 200 and summary.json()["last_reported_offline_count"] == 1, summary.text
