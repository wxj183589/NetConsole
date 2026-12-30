from threading import Event

import pytest

from netconsole.repositories import v2_integer_foundation as foundation
from netconsole.repositories import v2_persistent_fit_ap_controller_history as controller_history
from netconsole.repositories import v2_persistent_fit_ap_mac_periods as mac_periods
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.repositories.v2_persistent_fit_ap_assignment import register_fit_ap_controller, replace_fit_ap_controller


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
    assert _read(view, "0211-2233-440f", 109)[0].ac_id == ac
    assert _read(view, "0211-2233-440f", 110) == ()
    monkeypatch.setattr(mac_periods, "time_ns", lambda: 120)
    mac_periods.close_fit_ap_mac_period(site, first.period_id, fit_ap_id=ap, ac_id=ac, assignment_period=0,
                                      effective_until_ns=110, evidence_reference="verified controller transfer")
    _add(site, ap, secondary, first.mac, assignment_period=1, effective_from_ns=110)
    assert _read(view, "0211-2233-440f", 110)[0].ac_id == secondary
