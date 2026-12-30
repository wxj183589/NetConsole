import json
from threading import Event

import pytest
from fastapi.testclient import TestClient

from netconsole.application.rail_transit.v2_static_catalog_import import _snapshot_preview
from netconsole.application.rail_transit.v2_static_catalog_upgrade import compare_static_upgrade
from netconsole.backend import v2_persistent_catalog as persistent_catalog
from netconsole.backend.v2_persistent_catalog_child import _machine_resources
from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission
from netconsole.core.v2_static_snapshot_validation import preflight_static_snapshot
from netconsole.repositories import v2_integer_foundation as foundation
from netconsole.repositories import v2_persistent_fit_ap_controller_history as controller_history
from netconsole.repositories import v2_persistent_fit_ap_mac_periods as mac_periods
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.repositories.v2_persistent_device_batch import retire_device_selection
from netconsole.repositories.v2_persistent_fit_ap_assignment import register_fit_ap_controller, replace_fit_ap_controller
from netconsole.repositories.v2_static_catalog_export import export_static_catalog
from netconsole.repositories.v2_static_resource_pack import UnsupportedStaticMetadataTransfer
from test_v2_runtime_metadata_write import admitted  # noqa: F401


@pytest.fixture
def catalog(tmp_path, monkeypatch):
    run = tmp_path / "_runs" / "fit-ap-mac-periods" / "isolated"
    run.mkdir(parents=True)
    monkeypatch.setattr(foundation, "test_data_root_base", lambda: tmp_path)
    site = foundation.initialize_integer_site(run, 1)
    line = site.register_organization("fixture line", "line")
    site.register_site_profile("fixture site", line)
    site.set_syslog_settings()
    ac, secondary = [site.register_device("controller", kind="ac") for _ in range(2)]
    ap, other, third = [site.register_device("AP", kind="fit_ap") for _ in range(3)]
    site.enroll_fit_ap(ap, ac)
    site.enroll_fit_ap(other, ac)
    site.enroll_fit_ap(third, secondary)
    monkeypatch.setattr(mac_periods, "time_ns", lambda: 100)
    view = _ReadOnlySite(site.directory, site.site_id, Event(), domains=("static",))
    return site, view, (ac, secondary), (ap, other, third)


def _add(site, ap, ac, mac, **fields):
    values = {"assignment_period": 0, "vendor": "H3C", "mac": mac,
              "effective_from_ns": None, "effective_until_ns": None,
              "evidence_reference": "verified field record 1", "allow_mac_period_schema": True}
    return mac_periods.add_fit_ap_mac_period(site, ap, ac, **(values | fields))


def _read(site, mac, at_ns, *, kind="MESH_PEER_MAC"):
    return mac_periods.read_fit_ap_mac_periods_at(site, mac_kind=kind, mac=mac, at_ns=at_ns)


def test_verified_physical_evidence_and_h3c_exact_rules(catalog):
    site, view, (ac, secondary), (ap, other, third) = catalog
    path = site.directory / "static.sqlite3"
    before = path.read_bytes()
    assert _read(view, "0211-2233-440f", 100) == ()
    assert path.read_bytes() == before
    with pytest.raises(mac_periods.FitApMacPeriodSchemaRequired):
        _add(site, ap, ac, "0211-2233-4400", allow_mac_period_schema=False)
    with pytest.raises(mac_periods.FitApMacPeriodConflict):
        _add(site, ap, ac, "0211-2233-4400", effective_from_ns=99)
    assert path.read_bytes() == before

    saved = _add(site, ap, ac, "02:11:22:33:44:00")
    _add(site, other, ac, "0211-2233-4430", vendor="Other vendor")
    _add(site, third, secondary, "0211-2233-44f0")
    assert (saved.effective_from_ns, saved.recorded_at_ns, saved.mac) == (100, 100, "021122334400")
    assert _read(view, saved.mac, 100, kind="AP_CHASSIS_MAC") == (saved,)
    assert _read(view, saved.mac, 100) == ()
    assert _read(view, "0211-2233-440f", 99) == ()
    assert _read(view, "0211-2233-440f", 100)[0].matched_radio_id == 1
    assert _read(view, "0211-2233-441f", 100, kind="MESH_PEER_RADIO_MAC")[0].matched_radio_id == 2
    assert _read(view, "0211-2233-440f", 100, kind="BASE_BSSID") == ()
    assert _read(view, "0211-2233-443f", 100) == ()
    assert _read(view, "0211-2233-44ff", 100)[0].matched_radio_id == 1
    assert _read(view, "0211-2233-450f", 100) == ()


def test_competing_radio_derivations_and_physical_collision_are_retained(catalog):
    site, view, (ac, secondary), (ap, other, third) = catalog
    _add(site, ap, ac, "0211-2233-4400")
    _add(site, other, ac, "0211-2233-4410")
    _add(site, third, secondary, "0211-2233-440f")
    assert {(r.fit_ap_id, r.matched_radio_id) for r in _read(view, "0211-2233-441f", 100)} == {(ap, 2), (other, 1)}
    assert {(r.fit_ap_id, r.matched_radio_id) for r in _read(view, "0211-2233-440f", 100)} == {(ap, 1), (third, None)}


def test_close_keeps_half_open_original_audit_and_rejects_overlap(catalog, monkeypatch):
    site, view, (ac, _), (ap, other, _) = catalog
    saved = _add(site, ap, ac, "0211-2233-4400")
    monkeypatch.setattr(mac_periods, "time_ns", lambda: 120)
    with pytest.raises(mac_periods.FitApMacPeriodConflict):
        _add(site, other, ac, saved.mac)
    with pytest.raises(mac_periods.FitApMacPeriodConflict):
        _add(site, ap, ac, "0211-2233-4450")
    with pytest.raises(ValueError):
        mac_periods.close_fit_ap_mac_period(site, saved.period_id, fit_ap_id=ap, ac_id=ac, assignment_period=0,
                                          effective_until_ns=100, evidence_reference="invalid closure")
    closed = mac_periods.close_fit_ap_mac_period(site, saved.period_id, fit_ap_id=ap, ac_id=ac, assignment_period=0,
                                               effective_until_ns=120, evidence_reference="verified removal 1")
    assert (closed.evidence_reference, closed.recorded_at_ns) == (saved.evidence_reference, 100)
    assert (closed.close_evidence_reference, closed.closed_at_ns) == ("verified removal 1", 120)
    assert _read(view, "0211-2233-440f", 119)[0].period_id == saved.period_id
    assert _read(view, "0211-2233-440f", 120) == ()
    successor = _add(site, other, ac, saved.mac)
    assert _read(view, "0211-2233-440f", 120)[0].period_id == successor.period_id
    cold = _ReadOnlySite(site.directory, site.site_id, Event(), domains=("static",))
    assert _read(cold, "0211-2233-440f", 119)[0].fit_ap_id == ap


def test_witnessed_controller_bounds_limit_both_registration_and_matching(catalog, monkeypatch):
    site, view, (ac, secondary), _ = catalog
    ap = site.register_device("verified AP", kind="fit_ap")
    monkeypatch.setattr(controller_history, "time_ns", lambda: 80)
    register_fit_ap_controller(site, ap, "verified AP", None, ac, "controller", None, None, None,
                               allow_history_schema=True)
    with pytest.raises(mac_periods.FitApMacPeriodConflict):
        _add(site, ap, ac, "0211-2233-4400", effective_from_ns=79)
    first = _add(site, ap, ac, "0211-2233-4400", effective_from_ns=80)
    monkeypatch.setattr(controller_history, "time_ns", lambda: 110)
    replace_fit_ap_controller(site, ap, "verified AP", None, secondary, "controller", None, None, None,
                              expected_ac_id=ac, expected_assignment_period=0)
    previous = _read(view, "0211-2233-440f", 109)[0]
    assert (previous.ac_id, previous.effective_until_ns, previous.closed_at_ns) == (ac, 110, 110)
    assert previous.close_evidence_reference == "Native Static FIT-AP controller reassignment"
    assert _read(view, "0211-2233-440f", 110) == ()
    monkeypatch.setattr(mac_periods, "time_ns", lambda: 120)
    _add(site, ap, secondary, first.mac, assignment_period=1, effective_from_ns=110)
    assert _read(view, "0211-2233-440f", 110)[0].ac_id == secondary


@pytest.mark.parametrize("batch", [False, True])
def test_native_retirement_preserves_old_matches_and_releases_mac(catalog, monkeypatch, batch):
    site, view, (ac, secondary), (ap, other, third) = catalog
    first = _add(site, ap, ac, "0211-2233-4400", effective_until_ns=200)
    monkeypatch.setattr(mac_periods, "time_ns", lambda: 110)
    if batch:
        assert retire_device_selection(site, (
            (ac, "controller", "ac", None, None, None), (ap, "AP", "fit_ap", None, None, None),
            (other, "AP", "fit_ap", None, None, None),
        )) == [ac, ap, other]
    else:
        assert site.retire_managed_device(ap)
    previous = _read(view, "0211-2233-440f", 105)[0]
    assert (previous.period_id, previous.effective_until_ns, previous.closed_at_ns) == (first.period_id, 110, 110)
    assert previous.close_evidence_reference == "Native Static device retirement"
    assert _read(view, "0211-2233-440f", 110) == ()
    assert _add(site, third, secondary, first.mac).effective_from_ns == 110
    assert _read(view, "0211-2233-440f", 110)[0].fit_ap_id == third


def test_complete_snapshot_roundtrip_and_incremental_upgrade_refusal(catalog):
    site, _, (ac, _), (ap, _, _) = catalog
    before = site._export_complete_static_snapshot()
    saved = _add(site, ap, ac, "0211-2233-4400")
    snapshot = site._export_complete_static_snapshot()
    parsed = preflight_static_snapshot(snapshot, expected_site_id=site.site_id)
    assert parsed.schema == 25
    assert parsed.records["fit_ap_mac_periods"][0]["period_id"] == saved.period_id
    restored_root = site.root.parent / "static-roundtrip"
    restored_root.mkdir()
    restored = foundation.initialize_integer_site_from_snapshot(restored_root, site.site_id, snapshot)
    view = _ReadOnlySite(restored.directory, site.site_id, Event(), domains=("static",))
    assert _read(view, "0211-2233-440f", 100)[0].fit_ap_id == ap
    assert restored._export_complete_static_snapshot() == snapshot
    with pytest.raises(ValueError, match="cannot change verified FIT-AP physical MAC"):
        compare_static_upgrade(before, snapshot, site_id=site.site_id, allow_existing=True)
    malformed = json.loads(snapshot)
    periods = malformed["records"]["fit_ap_mac_periods"]
    periods.append({**periods[0], "period_id": 2, "mac": "021122334410"})
    with pytest.raises(ValueError, match="overlaps existing evidence"):
        preflight_static_snapshot(json.dumps(malformed, sort_keys=True, separators=(",", ":")).encode(),
                                  expected_site_id=site.site_id)


def test_snapshot_capacity_rejection_rolls_back_first_schema(catalog, monkeypatch):
    site, view, (ac, _), (ap, _, _) = catalog
    before = site._export_complete_static_snapshot()
    rows = sum(map(len, json.loads(before)["records"].values()))
    monkeypatch.setattr(foundation, "_STATIC_EXPORT_LIMIT", rows)
    with pytest.raises(ValueError, match="total record limit"):
        _add(site, ap, ac, "0211-2233-4400")
    assert site._export_complete_static_snapshot() == before
    assert _read(view, "0211-2233-440f", 100) == ()


def test_native_catalog_registers_and_closes_physical_evidence(request, monkeypatch):
    fixture = request.getfixturevalue("admitted")
    owner = fixture.owner
    with owner.metadata_writer().open(runtime=owner) as writer:
        ap = writer.mutate(lambda site: site.register_device("AP from field record", kind="fit_ap"))
        ac = writer.mutate(lambda site: site.register_device("AC from field record", kind="ac"))
        writer.mutate(lambda site: site.enroll_fit_ap(ap, ac))

    monkeypatch.setattr(mac_periods, "time_ns", lambda: 100)
    token = "a" * 32
    headers = {"x-netconsole-session": token}
    query = {"site_id": "8", "requested_launch_id": owner.launch_id, "ac_id": str(ac), "assignment_period": "0"}
    path = f"/api/v2/integer/catalog/devices/{ap}/fit-ap-mac-period"
    evidence = {"vendor": "H3C", "mac": "02-11-22-33-44-00", "evidence_reference": "Field record AP-001"}
    old_static = (fixture.site.directory / "static.sqlite3").read_bytes()
    with persistent_catalog.open_v2_persistent_catalog(
        owner.enrollment, session_token=token, launch_id=owner.launch_id, runtime_admission=owner,
        live_static_enrollment=owner.live_static_enrollment,
    ) as app, TestClient(app) as client:
        before = client.get(path, params=query, headers=headers)
        assert before.status_code == 200 and before.json()["period"] is None, before.text
        assert client.post(path, params=query, json=evidence).status_code == 401
        for stale in ({"site_id": "9"}, {"requested_launch_id": "0" * 32}, {"ac_id": str(ap)}, {"assignment_period": "1"}):
            assert client.post(path, params=query | stale, headers=headers, json=evidence).status_code == 409
        assert client.post(path, params=query, headers=headers, json=evidence | {"effective_from_ns": "10"}).status_code == 422
        assert not tuple(fixture.control.glob("fit-ap-mac-periods-before-8-*.sqlite3"))

        created = client.post(path, params=query, headers=headers, json=evidence)
        assert created.status_code == 200, created.text
        period = created.json()["period"]
        assert (period["mac"], period["effective_from_ns"], period["evidence_reference"]) == (
            "021122334400", "100", evidence["evidence_reference"],
        )
        assert client.get(path, params=query, headers=headers).json()["period"] == period
        with owner.hold_site() as (site, _, __):
            snapshot = export_static_catalog(site, site_id=8)
            parsed = preflight_static_snapshot(snapshot, expected_site_id=8)
            assert _snapshot_preview(snapshot, parsed, "fixture.json").fit_ap_mac_periods == 1
            with pytest.raises(UnsupportedStaticMetadataTransfer, match="physical MAC evidence"):
                _machine_resources(site)
        assert client.post(path, params=query, headers=headers, json=evidence).status_code == 409
        assert client.put(path, params=query, headers=headers, json={
            "period_id": str(int(period["period_id"]) + 1), "evidence_reference": "old label retired",
        }).status_code == 409
        backup, = fixture.control.glob("fit-ap-mac-periods-before-8-*.sqlite3")
        assert backup.read_bytes() == old_static

        monkeypatch.setattr(mac_periods, "time_ns", lambda: 110)
        closed = client.put(path, params=query, headers=headers, json={
            "period_id": str(period["period_id"]), "evidence_reference": "Field removal AP-001",
        })
        assert closed.status_code == 200 and closed.json()["period"]["effective_until_ns"] == "110", closed.text
        assert client.get(path, params=query, headers=headers).json()["period"] is None
        assert client.post("/api/v2/integer/catalog/devices", params={"site_id": "8"}, headers=headers, json={
            "name": "Spare switch", "kind": "switch", "org_id": fixture.line,
            "primary_address": "192.0.2.10", "backup_address": None,
        }).status_code == 200

    restarted = ProductRuntimeAdmission(fixture.selection, owner.static_receipt, "b" * 32)
    with restarted.hold_site() as (site, _, __):
        assert _read(site, "0211-2233-440f", 99) == ()
        row, = _read(site, "0211-2233-440f", 109)
        assert (row.fit_ap_id, row.ac_id, row.assignment_period, row.evidence_reference, row.close_evidence_reference) == (
            ap, ac, 0, evidence["evidence_reference"], "Field removal AP-001",
        )
        assert _read(site, "0211-2233-440f", 110) == ()
