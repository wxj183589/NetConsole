import sqlite3

from netconsole.application.rail_transit.v2_vehicle_history_location import resolve_vehicle_history_location
from netconsole.repositories.v2_integer_foundation import _VEHICLE_ASSIGNMENT_RANGE_DDL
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


def test_reads_exact_native_static_assignments_even_with_more_than_5000_unrelated_rows(tmp_path):
    path = tmp_path / "static.sqlite3"
    with sqlite3.connect(path) as db:
        db.executescript("""
            CREATE TABLE vehicles (vehicle_id INTEGER PRIMARY KEY, fleet_code TEXT NOT NULL);
            CREATE TABLE vehicle_device_address_assignments (
                assignment_id INTEGER PRIMARY KEY, vehicle_id INTEGER, device_id INTEGER, address_id INTEGER,
                role TEXT, effective_from TEXT, effective_until TEXT
            );
            INSERT INTO vehicles VALUES (71, '车组71'), (72, '车组72');
            WITH RECURSIVE unrelated(n) AS (
                SELECT 1 UNION ALL SELECT n + 1 FROM unrelated WHERE n < 5001
            )
            INSERT INTO vehicle_device_address_assignments
                SELECT n, 72, 100 + n, 100 + n, 'PRIMARY', '2026-12-21T00:00:00.000Z', NULL FROM unrelated;
            INSERT INTO vehicle_device_address_assignments VALUES
                (6001, 71, 21, 31, 'PRIMARY', '2026-12-21T00:00:00.000Z', NULL),
                (6002, 72, 21, 31, 'PRIMARY', '2026-12-20T00:00:00.000Z', '2026-12-21T00:00:00.000Z'),
                (6003, 72, 21, 31, 'BACKUP', '2026-12-21T00:00:00.000Z', NULL),
                (6004, 72, 21, 32, 'PRIMARY', '2026-12-21T00:00:00.000Z', NULL),
                (6005, 72, 21, 31, 'PRIMARY', '2026-12-21T00:00:02.000Z', NULL);
        """)
        db.execute(_VEHICLE_ASSIGNMENT_RANGE_DDL)

    class StaticSite:
        def _open(self, store):
            assert store == "static"
            return sqlite3.connect(path)

    first_received = "2026-12-21T00:00:00.000Z"
    matches = read_vehicle_device_address_assignments(
        StaticSite(), device_id=21, address_id=31, role="PRIMARY",
        first_received_utc=first_received, last_received_utc="2026-12-21T00:00:01.000Z",
    )
    assert matches == (_assignment(effective_until=None),)
    assert resolve_vehicle_history_location(
        matches, device_id=21, address_id=31, role="PRIMARY", received_at=first_received,
    ) == {"status": "MATCHED", "vehicle_id": 71, "fleet_code": "车组71"}
