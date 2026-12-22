from contextlib import closing
from dataclasses import dataclass, field
import json
from pathlib import Path

import pytest

from netconsole.repositories import v2_integer_foundation as foundation
from netconsole.repositories import v2_static_catalog_export as exporter
from netconsole.repositories.v2_static_catalog_export import export_static_catalog
from netconsole.core.v2_integer_identity import JSON_MAX_SAFE_ID


@pytest.fixture
def isolated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    run = tmp_path / "_runs" / "integer" / "fixture"
    run.mkdir(parents=True)
    monkeypatch.setattr(foundation, "test_data_root_base", lambda: tmp_path)
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "test")
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    monkeypatch.delenv("NETCONSOLE_DEV_REAL_DATA", raising=False)
    return run


@dataclass
class _AuthorizedSyntheticScope:
    site: foundation.IntegerSite
    site_id: int
    calls: list[str] = field(default_factory=list)

    def active(self) -> bool:
        return True

    def _open(self, store: str):
        self.calls.append(store)
        if store != "static":
            raise AssertionError("Static export opened a non-Static store")
        return self.site._open(store)


def test_schema3_export_reads_only_authorized_static_catalog_and_preserves_full_inventory(isolated, tmp_path):
    site_id = JSON_MAX_SAFE_ID + 101
    org_id = JSON_MAX_SAFE_ID + 201
    depot_id = JSON_MAX_SAFE_ID + 202
    ac_id = JSON_MAX_SAFE_ID + 301
    fit_ap_id = JSON_MAX_SAFE_ID + 302
    primary_id = JSON_MAX_SAFE_ID + 401
    backup_id = JSON_MAX_SAFE_ID + 402
    port_id = JSON_MAX_SAFE_ID + 501
    vehicle_id = JSON_MAX_SAFE_ID + 601
    site = foundation.initialize_integer_site(isolated, site_id)

    with closing(site._open("static", writable=True)) as connection, connection:
        connection.executemany(
            "INSERT INTO organizations(org_id,parent_org_id,kind,name) VALUES (?,?,?,?)",
            [
                (org_id, None, "line", "Line"),
                (depot_id, org_id, "depot", "Depot"),
            ],
        )
        connection.executemany(
            "INSERT INTO devices(device_id,name,kind,org_id,retired) VALUES (?,?,?,?,?)",
            [
                (ac_id, "AC", "ac", depot_id, 0),
                (fit_ap_id, "FIT-AP", "fit_ap", depot_id, 1),
            ],
        )
        connection.executemany(
            "INSERT INTO management_addresses(address_id,device_id,role,address) VALUES (?,?,?,?)",
            [
                (primary_id, ac_id, "PRIMARY", "192.0.2.10"),
                (backup_id, ac_id, "BACKUP", "192.0.2.11"),
            ],
        )
        connection.execute("INSERT INTO ports(port_id,device_id,name) VALUES (?,?,?)", (port_id, ac_id, "GigabitEthernet1/0/1"))
        connection.execute("INSERT INTO fit_ap_ac(fit_ap_id,ac_id) VALUES (?,?)", (fit_ap_id, ac_id))
        connection.execute("INSERT INTO site_profile VALUES (?,?,?)", (site_id, "Synthetic site", org_id))
        connection.execute("INSERT INTO vehicles VALUES (?,?,?)", (vehicle_id, "V-001", depot_id))

    scope = _AuthorizedSyntheticScope(site, site_id)
    destination = tmp_path / "existing-export.json"
    destination.write_bytes(b"keep this unrelated file")

    exported = export_static_catalog(scope, site_id=site_id)
    body = json.loads(exported)

    assert exported == site.export_static_snapshot(include_site_profile=True)
    assert body["schema"] == 3
    assert body["site_id"] == str(site_id)
    assert body["records"]["organizations"] == [
        {"org_id": str(org_id), "parent_org_id": None, "kind": "line", "name": "Line"},
        {"org_id": str(depot_id), "parent_org_id": str(org_id), "kind": "depot", "name": "Depot"},
    ]
    assert body["records"]["devices"] == [
        {"device_id": str(ac_id), "name": "AC", "kind": "ac", "org_id": str(depot_id), "retired": False},
        {"device_id": str(fit_ap_id), "name": "FIT-AP", "kind": "fit_ap", "org_id": str(depot_id), "retired": True},
    ]
    assert body["records"]["management_addresses"] == [
        {"address_id": str(primary_id), "device_id": str(ac_id), "role": "PRIMARY", "address": "192.0.2.10"},
        {"address_id": str(backup_id), "device_id": str(ac_id), "role": "BACKUP", "address": "192.0.2.11"},
    ]
    assert body["records"]["ports"] == [
        {"port_id": str(port_id), "device_id": str(ac_id), "name": "GigabitEthernet1/0/1"},
    ]
    assert body["records"]["fit_ap_ac"] == [{"fit_ap_id": str(fit_ap_id), "ac_id": str(ac_id)}]
    assert body["records"]["site_profile"] == [
        {"site_id": str(site_id), "display_name": "Synthetic site", "line_org_id": str(org_id)},
    ]
    assert body["records"]["vehicles"] == [
        {"vehicle_id": str(vehicle_id), "fleet_code": "V-001", "home_org_id": str(depot_id)},
    ]
    assert set(body["records"]) == {
        "organizations", "devices", "management_addresses", "ports", "fit_ap_ac",
        "rail_segments", "fit_ap_segments", "site_profile", "vehicles",
    }
    assert scope.calls == ["static"]
    assert destination.read_bytes() == b"keep this unrelated file"
    assert b"raw" not in exported and b"history" not in exported and b"credential" not in exported


def test_schema3_export_rejects_cross_site_scope_before_opening(isolated):
    site = foundation.initialize_integer_site(isolated, 2)
    scope = _AuthorizedSyntheticScope(site, 2)

    with pytest.raises(ValueError, match="different site"):
        export_static_catalog(scope, site_id=1)
    assert scope.calls == []


def test_export_rejects_aggregate_byte_overflow_without_materializing_later_rows(isolated, monkeypatch):
    site = foundation.initialize_integer_site(isolated, 1)
    with closing(site._open("static", writable=True)) as connection, connection:
        connection.executemany(
            "INSERT INTO devices(device_id,name,kind,org_id,retired) VALUES (?,?,?,?,?)",
            [(i, "测" * 220, "switch", None, 0) for i in range(1, 65)],
        )

    visited = []

    class CountedScope(_AuthorizedSyntheticScope):
        def _open(self, store):
            connection = super()._open(store)

            def count_device_rows(cursor, row):
                if cursor.description[0][0] == "device_id":
                    visited.append(row[0])
                return row

            connection.row_factory = count_device_rows
            return connection

    monkeypatch.setattr(exporter, "_STATIC_EXPORT_BYTES", 4096)
    with pytest.raises(ValueError, match="exceeds its byte limit"):
        export_static_catalog(CountedScope(site, 1), site_id=1)
    assert 0 < len(visited) < 10


def test_export_rejects_an_oversized_sqlite_value_without_materializing_it(isolated):
    site = foundation.initialize_integer_site(isolated, 1)
    with closing(site._open("static", writable=True)) as connection, connection:
        connection.execute("PRAGMA ignore_check_constraints=ON")  # corrupt synthetic input only
        connection.execute(
            "INSERT INTO devices(device_id,name,kind,org_id,retired) VALUES (1,?,'switch',NULL,0)",
            ("x" * 16384,),
        )

    class OversizeGuardScope(_AuthorizedSyntheticScope):
        def _open(self, store):
            connection = super()._open(store)

            def reject_materialized_device(cursor, row):
                assert cursor.description[0][0] != "device_id", "oversized data reached Python"
                return row

            connection.row_factory = reject_materialized_device
            return connection

    with pytest.raises(ValueError, match="exceeds its byte limit"):
        export_static_catalog(OversizeGuardScope(site, 1), site_id=1)
