from contextlib import closing
import json

import pytest

from netconsole.repositories import v2_integer_foundation as foundation
from netconsole.repositories.v2_persistent_rail_placement import add_rail_placement
from netconsole.application.rail_transit.v2_frozen_static_scope import (
    FrozenStaticScopeDriftError,
    capture_frozen_static_scope,
    revalidate_frozen_static_scope,
)


@pytest.fixture
def site(tmp_path, monkeypatch):
    for key, value in (
        ("NETCONSOLE_RUNTIME_MODE", "test"),
        ("NETCONSOLE_STORAGE_MODE", "isolated_test"),
        ("NETCONSOLE_COLLECTION_MODE", "disabled"),
        ("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0"),
    ):
        monkeypatch.setenv(key, value)
    monkeypatch.delenv("NETCONSOLE_DEV_REAL_DATA", raising=False)
    root = tmp_path / "_runs" / "d-035" / "fixture"
    root.mkdir(parents=True)
    return foundation.initialize_integer_site(root, 735)


def _add_device(site, name, kind, address=None):
    device_id = site.register_device(name, kind=kind)
    if address is not None:
        site.register_management_address(device_id, "PRIMARY", address)
    return device_id


def _associate(site, fit_ap_id, ac_id):
    with closing(site._open("static", writable=True)) as db, db:
        db.execute(
            "INSERT INTO fit_ap_ac(fit_ap_id,ac_id) VALUES (?,?)", (fit_ap_id, ac_id)
        )


def test_capture_is_deterministic_static_only_and_keeps_unready_targets_visible(
    site, monkeypatch
):
    ac_id = _add_device(site, "AC-1", "ac", "192.0.2.1")
    fit_ap_id = _add_device(site, "AP-1", "fit_ap", "192.0.2.2")
    switch_id = _add_device(site, "SW-1", "switch", "192.0.2.3")
    missing_id = _add_device(site, "SW-no-address", "switch")
    missing_ac_id = _add_device(site, "AP-no-AC", "fit_ap")
    _associate(site, fit_ap_id, ac_id)

    calls = []
    original_open = foundation.IntegerSite._open

    def static_only(instance, store, *, writable=False):
        calls.append(store)
        assert store == "static"
        return original_open(instance, store, writable=writable)

    monkeypatch.setattr(foundation.IntegerSite, "_open", static_only)
    first = capture_frozen_static_scope(site)
    second = capture_frozen_static_scope(site)

    assert first == second
    assert first.scope_snapshot_id == second.scope_snapshot_id
    assert calls == ["static", "static"]
    assert [(target.kind, target.device_id) for target in first.targets] == [
        ("fit_ap", str(fit_ap_id)),
        ("fit_ap", str(missing_ac_id)),
        ("switch", str(switch_id)),
        ("switch", str(missing_id)),
    ]
    by_id = {target.device_id: target for target in first.targets}
    assert by_id[str(fit_ap_id)].ready is True
    assert by_id[str(fit_ap_id)].ac_id == str(ac_id)
    assert by_id[str(fit_ap_id)].addresses[0].role == "PRIMARY"
    assert by_id[str(missing_id)].address_state == "missing"
    assert by_id[str(missing_id)].ready is False
    assert by_id[str(missing_ac_id)].ac_state == "missing"
    assert by_id[str(missing_ac_id)].address_state == "missing"


def test_scope_id_ignores_unrelated_static_revision_but_revalidation_catches_scope_drift(
    site,
):
    switch_id = _add_device(site, "SW-1", "switch", "192.0.2.10")
    first = capture_frozen_static_scope(site)
    with closing(site._open("static", writable=True)) as db, db:
        db.execute("INSERT INTO devices(name,kind) VALUES ('unrelated MR','mr')")
    unrelated_change = capture_frozen_static_scope(site)
    assert unrelated_change.static_revision != first.static_revision
    assert unrelated_change.scope_snapshot_id == first.scope_snapshot_id
    assert revalidate_frozen_static_scope(site, first) == unrelated_change

    _add_device(site, "SW-2", "switch", "192.0.2.11")
    with pytest.raises(FrozenStaticScopeDriftError) as raised:
        revalidate_frozen_static_scope(site, first)
    assert raised.value.expected_scope_snapshot_id == first.scope_snapshot_id
    assert raised.value.actual_scope_snapshot_id != first.scope_snapshot_id
    assert switch_id in {int(target.device_id) for target in first.targets}


def test_frozen_scope_keeps_its_projection_after_fit_ap_segment_period_registration(site):
    line = site.register_organization("Line", "line")
    start = site.register_organization("A", "station", line)
    end = site.register_organization("B", "station", line)
    segment = site.register_rail_segment(start, end, "UP")
    ac = _add_device(site, "AC-1", "ac", "192.0.2.16")
    ap = _add_device(site, "AP-1", "fit_ap", "192.0.2.17")
    _associate(site, ap, ac)
    before = capture_frozen_static_scope(site)
    narrow_snapshot = site.export_static_snapshot()

    assert add_rail_placement(site, ap, segment, allow_period_schema=True)

    assert revalidate_frozen_static_scope(site, before) == before
    assert site.export_static_snapshot() == narrow_snapshot
    archive = json.loads(site.export_static_snapshot(include_rail=True))
    assert archive["schema"] == 16
    assert archive["records"]["fit_ap_segment_assignment_periods"][0]["fit_ap_id"] == ap


@pytest.mark.parametrize("change", ("address", "association"))
def test_scope_id_changes_when_exact_address_or_fit_ap_ac_identity_changes(
    site, change
):
    ac_one = _add_device(site, "AC-1", "ac")
    ac_two = _add_device(site, "AC-2", "ac")
    fit_ap_id = _add_device(site, "AP-1", "fit_ap", "192.0.2.20")
    _associate(site, fit_ap_id, ac_one)
    original = capture_frozen_static_scope(site)

    with closing(site._open("static", writable=True)) as db, db:
        if change == "address":
            db.execute(
                "UPDATE management_addresses SET address='192.0.2.21' WHERE device_id=? AND role='PRIMARY'",
                (fit_ap_id,),
            )
        else:
            db.execute(
                "UPDATE fit_ap_ac SET ac_id=? WHERE fit_ap_id=?", (ac_two, fit_ap_id)
            )

    changed = capture_frozen_static_scope(site)
    assert changed.scope_snapshot_id != original.scope_snapshot_id
    with pytest.raises(FrozenStaticScopeDriftError):
        revalidate_frozen_static_scope(site, original)


def test_selected_address_role_and_ambiguous_address_are_explicit(site):
    switch_id = _add_device(site, "SW-1", "switch", "192.0.2.30")
    site.register_management_address(switch_id, "PRIMARY", "192.0.2.31")
    site.register_management_address(switch_id, "BACKUP", "192.0.2.32")

    primary = capture_frozen_static_scope(site, address_role="PRIMARY")
    backup = capture_frozen_static_scope(site, address_role="BACKUP")
    target = primary.targets[0]
    assert target.address_state == "ambiguous"
    assert len(target.addresses) == 2
    assert {item.address for item in backup.targets[0].addresses} == {"192.0.2.32"}
    assert primary.scope_snapshot_id != backup.scope_snapshot_id

    with pytest.raises(ValueError, match="PRIMARY or BACKUP"):
        capture_frozen_static_scope(site, address_role="UNKNOWN")
