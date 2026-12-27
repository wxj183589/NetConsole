import sqlite3

from netconsole.application.rail_transit.v2_vehicle_history_location import resolve_vehicle_history_location
from netconsole.repositories.v2_persistent_rail_base_data import read_vehicle_device_address_assignments


def _assignment(**changes):
    return {
        "vehicle_id": 71,
        "fleet_code": "车组71",
        "device_id": 21,
        "address_id": 31,
        "role": "PRIMARY",
        "effective_from": "2026-12-21T00:00:00.000Z",
        "effective_until": "2026-12-22T00:00:00.000Z",
        **changes,
    }


def test_resolves_only_exact_device_address_role_and_half_open_effective_time():
    assignment = _assignment()

    assert resolve_vehicle_history_location(
        (assignment,), device_id=21, address_id=31, role="PRIMARY",
        received_at="2026-12-21T08:00:00.000+08:00",
    ) == {"status": "MATCHED", "vehicle_id": 71, "fleet_code": "车组71"}
    assert resolve_vehicle_history_location(
        (assignment,), device_id=21, address_id=31, role="PRIMARY",
        received_at="2026-12-22T00:00:00.000Z",
    ) == {"status": "UNLOCATED", "vehicle_id": None, "fleet_code": None}
    assert resolve_vehicle_history_location(
        (assignment,), device_id=21, address_id=32, role="PRIMARY",
        received_at="2026-12-21T12:00:00.000Z",
    ) == {"status": "UNLOCATED", "vehicle_id": None, "fleet_code": None}


def test_ambiguous_exact_history_assignment_fails_closed_as_unlocated():
    assignments = (_assignment(), _assignment(vehicle_id=72, fleet_code="车组72"))

    assert resolve_vehicle_history_location(
        assignments, device_id=21, address_id=31, role="PRIMARY",
        received_at="2026-12-21T12:00:00.000Z",
    ) == {"status": "UNLOCATED", "vehicle_id": None, "fleet_code": None}


def test_reads_vehicle_assignments_from_native_static_store(tmp_path):
    path = tmp_path / "static.sqlite3"
    with sqlite3.connect(path) as db:
        db.executescript("""
            CREATE TABLE vehicles (vehicle_id INTEGER PRIMARY KEY, fleet_code TEXT NOT NULL);
            CREATE TABLE vehicle_device_address_assignments (
                assignment_id INTEGER PRIMARY KEY, vehicle_id INTEGER, device_id INTEGER, address_id INTEGER,
                role TEXT, effective_from TEXT, effective_until TEXT
            );
            INSERT INTO vehicles VALUES (71, '车组71');
            INSERT INTO vehicle_device_address_assignments VALUES
                (91, 71, 21, 31, 'PRIMARY', '2026-12-21T00:00:00.000Z', NULL);
        """)

    class StaticSite:
        def _open(self, store):
            assert store == "static"
            return sqlite3.connect(path)

    assert read_vehicle_device_address_assignments(StaticSite()) == (_assignment(effective_until=None),)
