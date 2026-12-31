"""D195 consumer contract only; no Product observation persistence is implied."""

from contextlib import nullcontext
from copy import deepcopy
from types import SimpleNamespace

import pytest

from netconsole.application.rail_transit.v2_fit_ap_wireless import read_fit_ap_wireless
from test_v2_fit_ap_current_observation import current_site  # noqa: F401


@pytest.fixture
def wireless():
    site = SimpleNamespace(site_id=1, active=lambda: True, transaction_guard=nullcontext)
    # Ordinary AC 1 and AP 1 are independent same-number entities.
    detail = {"entity_kind": "FIT_AP", "ac_id": 1, "fit_ap_id": 1, "name": "AP", "retired": False}
    def read_detail(actual, *, ac_id, fit_ap_id):
        assert actual is site
        if (ac_id, fit_ap_id) != (detail["ac_id"], detail["fit_ap_id"]):
            raise LookupError("AP is not under this AC")
        return deepcopy(detail)
    def read_members(actual, *, ac_id, fit_ap_id):
        assert actual is site and (ac_id, fit_ap_id) == (1, 1)
        return {"radio_ids": (2, 1), "wlan_ids": (7,)}
    return site, detail, dict(read_detail=read_detail, read_members=read_members)


def test_membership_is_not_online_optical_or_radio_wlan_parent(wireless):
    site, _, readers = wireless
    result = read_fit_ap_wireless(site, ac_id=1, fit_ap_id=1, **readers)
    assert result == {"site_id": 1, "entity_kind": "FIT_AP", "ac_id": 1, "fit_ap_id": 1,
                      "radios": [{"radio_id": 1, "observation": None}, {"radio_id": 2, "observation": None}],
                      "wlans": [{"wlan_id": 7, "observation": None}],
                      "observations_status": "unavailable", "observations": None}
    assert "radio_id" not in result["wlans"][0]
    assert not {"device_id", "address_id", "current_ip", "online", "rx_dbm"} & result.keys()


@pytest.mark.parametrize("ac,ap", [(2, 1), (1, 2)])
def test_wrong_parent_or_ap_does_not_read_members_or_observations(wireless, ac, ap):
    site, _, readers = wireless
    def forbidden(*args, **kwargs):
        pytest.fail("out-of-scope reader called")
    readers["read_members"] = forbidden
    with pytest.raises(LookupError):
        read_fit_ap_wireless(site, ac_id=ac, fit_ap_id=ap, read_observations=forbidden, **readers)


@pytest.mark.parametrize("change", [{"entity_kind": "DEVICE"}, {"retired": True}, {"ac_id": 2}])
def test_same_number_ordinary_or_retired_entity_is_not_ap(wireless, change):
    site, detail, readers = wireless
    detail.update(change)
    if "ac_id" in change:
        readers["read_detail"] = lambda *a, **k: detail
    with pytest.raises(PermissionError):
        read_fit_ap_wireless(site, ac_id=1, fit_ap_id=1, **readers)


def test_verified_owner_projection_is_copied_not_mutated(wireless):
    site, _, readers = wireless
    original = {"site_id": 1, "entity_kind": "FIT_AP", "ac_id": 1, "fit_ap_id": 1,
                "task_id": 9, "state_raw": "R/M", "radios": [{"radio_id": 1, "channel": 36}]}
    result = read_fit_ap_wireless(site, ac_id=1, fit_ap_id=1, read_observations=lambda *a, **k: original, **readers)
    assert result["observations_status"] == "owner_verified"
    result["observations"]["radios"][0]["channel"] = 1
    assert original["radios"][0]["channel"] == 36
    # A missing subsequent observation cannot write to or erase a prior source.
    missing = read_fit_ap_wireless(site, ac_id=1, fit_ap_id=1, read_observations=lambda *a, **k: None, **readers)
    assert missing["observations"] is None and original["state_raw"] == "R/M"


def test_reader_failure_propagates_without_mutating_current(wireless):
    site, _, readers = wireless
    current = {"state_raw": "R/M", "rx_dbm": -7.5}
    def failed(*args, **kwargs):
        raise ValueError("receipt unverified")
    with pytest.raises(ValueError, match="receipt"):
        read_fit_ap_wireless(site, ac_id=1, fit_ap_id=1, read_observations=failed, **readers)
    assert current == {"state_raw": "R/M", "rx_dbm": -7.5}


@pytest.mark.parametrize("ids", [(1, 1), (0,), (True,), tuple(range(1, 1026))])
def test_ambiguous_invalid_or_unbounded_membership_is_rejected(wireless, ids):
    site, _, readers = wireless
    readers["read_members"] = lambda *a, **k: {"radio_ids": ids, "wlan_ids": ()}
    with pytest.raises(ValueError):
        read_fit_ap_wireless(site, ac_id=1, fit_ap_id=1, **readers)


def test_reassignment_during_observation_read_is_rejected(wireless):
    site, detail, readers = wireless
    def moved(*args, **kwargs):
        detail["ac_id"] = 2
        return None
    with pytest.raises((LookupError, PermissionError)):
        read_fit_ap_wireless(site, ac_id=1, fit_ap_id=1, read_observations=moved, **readers)


@pytest.mark.parametrize("field,value", [("site_id", 2), ("ac_id", 2), ("fit_ap_id", 2),
                                        ("entity_kind", "DEVICE"), ("fit_ap_id", True)])
def test_observation_same_number_or_wrong_scope_never_leaks(wireless, field, value):
    site, _, readers = wireless
    observed = {"site_id": 1, "ac_id": 1, "fit_ap_id": 1, "entity_kind": "FIT_AP"}
    observed[field] = value
    with pytest.raises(PermissionError, match="typed target"):
        read_fit_ap_wireless(site, ac_id=1, fit_ap_id=1, read_observations=lambda *a, **k: observed, **readers)


def test_actual_current_adapter_preserves_members_and_original_inventory(current_site):  # noqa: F811
    from contextlib import closing
    import sqlite3

    from netconsole.application.rail_transit.v2_fit_ap_wireless import read_current_fit_ap_wireless

    folder, site, root, query, _ = current_site
    with closing(sqlite3.connect(folder / "static.sqlite3")) as db, db:
        db.execute("INSERT INTO fit_ap_radios VALUES (1,1)")
        db.execute("INSERT INTO fit_ap_wlans VALUES (1,7)")
    before = {p: p.read_bytes() for p in folder.rglob("*") if p.is_file()}
    result = read_current_fit_ap_wireless(site, root, **query)
    assert result["fit_ap_id"] == result["ac_id"] == 1
    assert result["radios"] == [{"radio_id": 1, "observation": None}]
    assert result["wlans"] == [{"wlan_id": 7, "observation": None}]
    assert result["observations_status"] == "owner_verified"
    evidence = result["observations"]["evidence"]
    assert evidence["task_id"] == query["expected_task_id"]
    assert evidence["receipt_sha256"] == query["expected_receipt_sha256"]
    assert result["observations"]["inventory"]["state_raw"]
    assert {p: p.read_bytes() for p in before} == before


@pytest.mark.parametrize("fault", ["wrong_ac", "stale", "raw_changed", "reassigned", "missing_subject",
                                  "failed", "missing_row"])
def test_actual_current_adapter_rejects_unverified_scope_without_writes(current_site, fault):  # noqa: F811
    from contextlib import closing
    import sqlite3

    from netconsole.application.rail_transit.v2_fit_ap_wireless import read_current_fit_ap_wireless

    folder, site, root, query, path = current_site
    if fault == "wrong_ac":
        query = query | {"ac_id": 2}
    elif fault == "stale":
        query = query | {"expected_task_id": 999}
    elif fault == "raw_changed":
        path.write_bytes(path.read_bytes() + b" ")
    else:
        domain = "static" if fault == "reassigned" else "dynamic" if fault == "missing_row" else "history"
        with closing(sqlite3.connect(folder / f"{domain}.sqlite3")) as db, db:
            sql = {"reassigned": "UPDATE fit_ap_devices SET ac_id=2 WHERE fit_ap_id=1",
                   "missing_subject": "DELETE FROM collection_fit_ap_subjects",
                   "failed": "UPDATE collection_history_index SET outcome='FAILED'",
                   "missing_row": "UPDATE fit_ap_resource_current SET resources_json='[]'"}
            db.execute(sql[fault])
    before = {p: p.read_bytes() for p in folder.rglob("*") if p.is_file()}
    with pytest.raises((LookupError, PermissionError, ValueError)):
        read_current_fit_ap_wireless(site, root, **query)
    assert {p: p.read_bytes() for p in before} == before
