import copy
import json

import pytest

from netconsole.core.v2_integer_identity import JSON_MAX_SAFE_ID, encode_id
from netconsole.core import v2_static_snapshot_validation as validation


def _wire(payload: dict) -> bytes:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _payload() -> dict:
    large = JSON_MAX_SAFE_ID + 1
    return {
        "kind": "netconsole-v2-static-snapshot",
        "schema": 1,
        "site_id": 7,
        "records": {
            "organizations": [
                {"org_id": 1, "parent_org_id": None, "kind": "line", "name": "线路"},
                {"org_id": str(large), "parent_org_id": 1, "kind": "station", "name": "车站"},
            ],
            "devices": [
                {"device_id": 1, "name": "ac", "kind": "ac", "org_id": str(large), "retired": False},
                {"device_id": 2, "name": "fit", "kind": "fit_ap", "org_id": str(large), "retired": True},
            ],
            "management_addresses": [
                {"address_id": 1, "device_id": 1, "role": "PRIMARY", "address": "192.0.2.1"},
                {"address_id": 2, "device_id": 1, "role": "BACKUP", "address": "192.0.2.2"},
            ],
            "ports": [{"port_id": 1, "device_id": 1, "name": "GigabitEthernet1/0/1"}],
            "fit_ap_ac": [{"fit_ap_id": 2, "ac_id": 1}],
        },
    }


def test_accepts_producer_shape_and_keeps_large_id_exact() -> None:
    result = validation.preflight_static_snapshot(_wire(_payload()), expected_site_id=7)

    large = JSON_MAX_SAFE_ID + 1
    assert result.site_id == 7
    assert result.total_rows == 8
    assert result.records["organizations"][1]["org_id"] == large
    assert encode_id(result.records["organizations"][1]["org_id"]) == str(large)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda p: p.update(schema=999), "contract"),
        (lambda p: p.update(schema=5), "tables approved"),
        (lambda p: p.update(site_id=8), "different site"),
        (lambda p: p["records"].update(sources=[]), "tables approved"),
        (lambda p: p["records"]["devices"][0].update(source_id=1), "unknown or missing fields"),
    ],
)
def test_rejects_wrong_contract_site_and_opaque_fields(change, message: str) -> None:
    payload = _payload()
    change(payload)
    with pytest.raises(ValueError, match=message):
        validation.preflight_static_snapshot(_wire(payload), expected_site_id=7)


@pytest.mark.parametrize(
    "mutate",
    [
        lambda p: p["records"]["organizations"].__setitem__(1, {**p["records"]["organizations"][1], "org_id": JSON_MAX_SAFE_ID + 1}),
        lambda p: p["records"]["organizations"].__setitem__(1, {**p["records"]["organizations"][1], "org_id": "09007199254740992"}),
        lambda p: p["records"]["devices"].__setitem__(0, {**p["records"]["devices"][0], "device_id": True}),
    ],
)
def test_rejects_noncanonical_ids(mutate) -> None:
    payload = _payload()
    mutate(payload)
    with pytest.raises(ValueError, match="canonical positive V2 ID|invalid Static snapshot"):
        validation.preflight_static_snapshot(_wire(payload), expected_site_id=7)


def test_rejects_noncanonical_bytes_and_duplicate_keys() -> None:
    raw = _wire(_payload())
    with pytest.raises(ValueError, match="invalid Static snapshot bytes"):
        validation.preflight_static_snapshot(raw + b"\n", expected_site_id=7)
    with pytest.raises(ValueError, match="invalid Static snapshot bytes"):
        validation.preflight_static_snapshot(b'{"kind":"x","kind":"x"}', expected_site_id=7)


@pytest.mark.parametrize(
    "mutate",
    [
        lambda p: p["records"]["organizations"][0].update(parent_org_id=str(JSON_MAX_SAFE_ID + 10)),
        lambda p: (
            p["records"]["organizations"][0].update(parent_org_id=2),
            p["records"]["organizations"][1].update(parent_org_id=1),
        ),
        lambda p: p["records"]["devices"][0].update(org_id=99),
        lambda p: p["records"]["management_addresses"][0].update(device_id=99),
        lambda p: p["records"]["ports"][0].update(device_id=99),
        lambda p: p["records"]["fit_ap_ac"][0].update(ac_id=99),
        lambda p: p["records"]["devices"][1].update(kind="ac"),
        lambda p: p["records"]["management_addresses"][0].update(role="SIDE"),
    ],
)
def test_rejects_relationship_and_role_violations(mutate) -> None:
    payload = _payload()
    mutate(payload)
    with pytest.raises(ValueError):
        validation.preflight_static_snapshot(_wire(payload), expected_site_id=7)


def test_rejects_duplicate_or_unsorted_rows() -> None:
    duplicate = _payload()
    duplicate["records"]["devices"].append(copy.deepcopy(duplicate["records"]["devices"][0]))
    with pytest.raises(ValueError, match="unique and ascending"):
        validation.preflight_static_snapshot(_wire(duplicate), expected_site_id=7)

    unsorted = _payload()
    unsorted["records"]["devices"] = list(reversed(unsorted["records"]["devices"]))
    with pytest.raises(ValueError, match="unique and ascending"):
        validation.preflight_static_snapshot(_wire(unsorted), expected_site_id=7)

    duplicate_address = _payload()
    duplicate_address["records"]["management_addresses"].append(
        {"address_id": 3, "device_id": 1, "role": "PRIMARY", "address": "192.0.2.1"}
    )
    with pytest.raises(ValueError, match="duplicate management address"):
        validation.preflight_static_snapshot(_wire(duplicate_address), expected_site_id=7)

    duplicate_port = _payload()
    duplicate_port["records"]["ports"].append(
        {"port_id": 2, "device_id": 1, "name": "GigabitEthernet1/0/1"}
    )
    with pytest.raises(ValueError, match="duplicate device port"):
        validation.preflight_static_snapshot(_wire(duplicate_port), expected_site_id=7)


def test_enforces_payload_and_row_bounds(monkeypatch) -> None:
    raw = _wire(_payload())
    monkeypatch.setattr(validation, "MAX_SNAPSHOT_BYTES", len(raw) - 1)
    with pytest.raises(ValueError, match="bytes are outside"):
        validation.preflight_static_snapshot(raw, expected_site_id=7)

    monkeypatch.setattr(validation, "MAX_SNAPSHOT_BYTES", len(raw))
    monkeypatch.setattr(validation, "MAX_SNAPSHOT_ROWS", 7)
    with pytest.raises(ValueError, match="record limit"):
        validation.preflight_static_snapshot(raw, expected_site_id=7)


def test_validates_actual_isolated_integer_static_export(tmp_path, monkeypatch):
    from netconsole.repositories import v2_integer_foundation as foundation

    base = tmp_path
    run = base / "_runs" / "integer-static-validator" / "fixture"
    run.mkdir(parents=True)
    monkeypatch.setattr(foundation, "test_data_root_base", lambda: base)
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "test")
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    monkeypatch.delenv("NETCONSOLE_DEV_REAL_DATA", raising=False)
    site_id = JSON_MAX_SAFE_ID + 1
    site = foundation.initialize_integer_site(run, site_id)
    org = site.register_organization("Station", "station")
    ac = site.register_device("AP controller", kind="ac", org_id=org)
    ap = site.register_device("FIT AP", kind="fit_ap", org_id=org)
    site.register_management_address(ac, "PRIMARY", "192.0.2.17")
    site.register_port(ac, "port1")
    site.enroll_fit_ap(ap, ac)
    site.register_source("private test source")
    data = site.export_static_snapshot()
    proof = validation.preflight_static_snapshot(data, expected_site_id=site_id)
    assert proof.site_id == site_id
    assert proof.total_rows == 6
    assert proof.records["fit_ap_ac"] == ({"fit_ap_id": ap, "ac_id": ac},)
    assert "sources" not in proof.records
    assert b"private test source" not in data


def test_deep_acyclic_organization_hierarchy_is_accepted():
    payload = _payload()
    payload["records"] = {table: [] for table in payload["records"]}
    payload["records"]["organizations"] = [
        {"org_id": index, "parent_org_id": index + 1 if index < 5000 else None,
         "kind": "other", "name": "node"}
        for index in range(1, 5001)
    ]
    proof = validation.preflight_static_snapshot(_wire(payload), expected_site_id=7)
    assert proof.total_rows == 5000


def test_schema_11_round_trips_device_engineering_reason_extension() -> None:
    payload = _payload()
    payload["schema"] = 11
    payload["records"].update({
        "rail_segments": [], "fit_ap_segments": [],
        "site_profile": [{"site_id": 7, "display_name": "Test Site", "line_org_id": 1}],
        "vehicles": [],
        "syslog_settings": [{"site_id": 7, "bind_address": "0.0.0.0", "port": 514,
                             "tcp_enabled": False, "udp_enabled": True}],
    })
    payload["records"]["device_engineering_reasons"] = [
        {"device_id": 1, "work_scope_reason": "现场联调阶段", "updated_at_ns": 12},
    ]

    proof = validation.preflight_static_snapshot(_wire(payload), expected_site_id=7)

    assert proof.records["device_engineering_reasons"] == (
        {"device_id": 1, "work_scope_reason": "现场联调阶段", "updated_at_ns": 12},
    )
