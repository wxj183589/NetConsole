"""脱敏杭州9号线规模对照；不读取或迁移历史数据库。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from netconsole.repositories import v2_integer_foundation as foundation
from netconsole.services.ap_online_overview import build_ap_online_overview_rows

_FIXTURE = Path(__file__).parent / "fixtures" / "hz9" / "hz9_historical_scale.json"


def _scale() -> dict[str, object]:
    return json.loads(_FIXTURE.read_text(encoding="utf-8"))


def _isolated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    run = tmp_path / "_runs" / "hz9-scale" / "fixture"
    run.mkdir(parents=True)
    monkeypatch.setattr(foundation, "test_data_root_base", lambda: tmp_path)
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "test")
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    monkeypatch.delenv("NETCONSOLE_DEV_REAL_DATA", raising=False)
    return run


def test_hz9_historical_scale_is_reconciled_without_mixing_business_scopes() -> None:
    counts = _scale()["counts"]
    assert counts["ac_devices"] + counts["switch_devices"] + counts["cloud_ap_devices"] == counts["devices"]
    assert counts["fit_ap_online"] + counts["fit_ap_idle"] == counts["fit_ap_resources"]

    resources = [
        {"ap_uuid": f"hz9-resource-{index}", "state_raw": "R/M" if index < counts["fit_ap_online"] else "I"}
        for index in range(counts["fit_ap_resources"])
    ]
    ac_overview = build_ap_online_overview_rows(fit_ap_resources=resources)
    assert ac_overview[-1]["total"] == 683
    assert ac_overview[-1]["online"] == 675
    assert ac_overview[-1]["offline"] == 8

    capacities = {
        f"hz9-site-{index}": {"total": 190 // 7 + (index < 190 % 7)}
        for index in range(7)
    }
    trackside_overview = build_ap_online_overview_rows(
        metadata_rows=[], fit_ap_resources=resources, capacities=capacities,
    )
    assert trackside_overview[-1]["total"] == 190
    assert trackside_overview[-1]["online"] == 0
    assert trackside_overview[-1]["offline"] == 190


def test_hz9_equivalent_static_scale_keeps_integer_ids_and_relationships(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    counts = _scale()["counts"]
    site = foundation.initialize_integer_site(_isolated(tmp_path, monkeypatch), 9)
    line = site.register_organization("HZ9 line", "line")

    ac_ids = [site.register_device(f"HZ9 AC {index}", kind="ac", org_id=line) for index in range(counts["ac_devices"])]
    switch_ids = [
        site.register_device(f"HZ9 switch {index}", kind="switch", org_id=line)
        for index in range(counts["switch_devices"])
    ]
    # The legacy Cloud-AP category has no exact V2 device kind in this fixture.
    # Keep these devices distinct from the separate AC-managed FIT-AP resources.
    cloud_ap_ids = [
        site.register_device(f"HZ9 Cloud-AP {index}", kind="other", org_id=line)
        for index in range(counts["cloud_ap_devices"])
    ]
    assert len(set(ac_ids + switch_ids + cloud_ap_ids)) == counts["devices"]

    for index, device_id in enumerate(ac_ids + switch_ids, start=1):
        address = site.register_management_address(device_id, "PRIMARY", f"192.0.2.{index}")
        assert site.register_management_address(device_id, "PRIMARY", f"192.0.2.{index}") == address
    port_ids: list[int] = []
    for switch_index, switch_id in enumerate(switch_ids):
        port_count = 34 if switch_index < 20 else 33
        for port_index in range(port_count):
            port_name = f"GigabitEthernet1/0/{port_index + 1}"
            port_ids.append(site.register_port(switch_id, port_name))
    assert len(port_ids) == counts["switch_ports"]
    assert len(set(port_ids)) == counts["switch_ports"]

    snapshot = json.loads(site.export_static_snapshot())
    assert len(snapshot["records"]["devices"]) == counts["devices"]
    assert len(snapshot["records"]["management_addresses"]) == 35
    assert len(snapshot["records"]["ports"]) == counts["switch_ports"]
    assert snapshot["records"]["fit_ap_ac"] == []
    assert {row["device_id"] for row in snapshot["records"]["devices"] if row["kind"] == "other"} == set(cloud_ap_ids)
    assert all(isinstance(row["device_id"], int) for row in snapshot["records"]["devices"])
    assert all(isinstance(row["port_id"], int) for row in snapshot["records"]["ports"])
