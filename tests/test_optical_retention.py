from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from netconsole.core.database import Database
from netconsole.repositories.ac_repository import AcRepository
from netconsole.core.storage.optical_retention import (
    build_optical_projection,
    update_ap_optical_treatment,
    upsert_optical_current_and_history,
)
from netconsole.services.ap_business_optical import evaluate_ap_business_rx


def _optical_row(ap_uuid: str, rx: str, collected_at: str) -> dict[str, object]:
    return {
        "ap_uuid": ap_uuid,
        "ap_name": f"AP-{ap_uuid}",
        "ap_mac": "0011-2233-4455",
        "rx_power": rx,
        "tx_power": "-5.0",
        "status": "success",
        "collected_at": collected_at,
    }


def test_optical_current_keeps_only_previous_and_current_state(tmp_path) -> None:
    repository = AcRepository(Database(tmp_path / "devices.db"))
    repository.database.initialize()
    row = _optical_row("ap-1", "-10.00", "2026-08-01T00:00:00")
    for index in range(1000):
        repository.replace_fit_ap_optical(
            "ac-1",
            [{**row, "collected_at": f"2026-08-01T00:{index // 60:02d}:{index % 60:02d}"}],
        )
    with repository.database.connect_readonly() as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM optical_current WHERE ap_identity='ap-1' AND side='AP'"
        ).fetchone()[0] == 1
        assert connection.execute(
            "SELECT COUNT(*) FROM optical_history WHERE ap_identity='ap-1' AND side='AP'"
        ).fetchone()[0] == 0
        current = connection.execute(
            "SELECT rx_dbm, previous_state_json, previous_collected_at, last_changed_at "
            "FROM optical_current WHERE ap_identity='ap-1' AND side='AP'"
        ).fetchone()
        assert current[0] == "-10"
        assert current[2] == ""
        assert current[3] == ""
        assert current[1] == '{}'

    for index in range(11):
        repository.replace_fit_ap_optical(
            "ac-1",
            [{**row, "rx_power": f"{-10.1 - index:.2f}", "collected_at": f"2026-08-02T00:00:{index:02d}"}],
        )
    with repository.database.connect_readonly() as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM optical_history WHERE ap_identity='ap-1' AND side='AP'"
        ).fetchone()[0] == 0
        current = connection.execute(
            "SELECT rx_dbm, previous_state_json, previous_collected_at, last_changed_at "
            "FROM optical_current WHERE ap_identity='ap-1' AND side='AP'"
        ).fetchone()
        assert current[0] == "-20.1"
        assert '"rx_dbm":"-19.1"' in current[1]
        assert current[2] == "2026-08-02T00:00:09"
        assert current[3] == "2026-08-02T00:00:10"


def test_ap_optical_treatment_is_one_row_across_abnormal_recovery_and_recurrence(tmp_path) -> None:
    repository = AcRepository(Database(tmp_path / "devices.db"))
    repository.database.initialize()
    base = {"ap_uuid": "ap-1", "ap_name": "AP-1", "ap_mac": "0011-2233-4455"}
    for rx, timestamp in (
        ("-14.00", "2026-08-01T00:00:00"),
        ("-14.10", "2026-08-01T00:01:00"),
        ("-10.00", "2026-08-01T00:02:00"),
        ("-14.20", "2026-08-01T00:03:00"),
    ):
        repository.replace_fit_ap_optical("ac-1", [{**base, "rx_power": rx, "status": "success", "collected_at": timestamp}])

    treatment = repository.list_ap_optical_treatments()
    assert len(treatment) == 1
    assert treatment[0]["recurrence_count"] == 1
    assert treatment[0]["current_status"] == "ABNORMAL"
    assert treatment[0]["treatment_status"] == "RECURRENT"
    assert treatment[0]["first_detected_at"] == "2026-08-01T00:00:00"
    assert treatment[0]["first_resolved_at"] == "2026-08-01T00:02:00"

    for index in range(100):
        repository.replace_fit_ap_optical(
            "ac-1",
            [{**base, "rx_power": "-14.30", "status": "success", "collected_at": f"2026-08-02T00:01:{index:02d}"}],
        )
    assert len(repository.list_ap_optical_treatments()) == 1


def test_treatment_unique_key_scales_to_1500_aps(tmp_path) -> None:
    database = Database(tmp_path / "devices.db")
    database.initialize()
    with database.connect() as connection:
        for index in range(1500):
            row = _optical_row(f"ap-{index}", "-14.00", "2026-08-01T00:00:00")
            projection = upsert_optical_current_and_history(
                connection, row, site_id="scale-site", side="AP", now="2026-08-01T00:00:00"
            )
            update_ap_optical_treatment(
                connection,
                site_id="scale-site",
                ap_identity=str(projection["ap_identity"]),
                source_row=row,
                now="2026-08-01T00:00:00",
            )
        connection.commit()
        assert connection.execute(
            "SELECT COUNT(*) FROM ap_optical_treatment WHERE site_id='scale-site'"
        ).fetchone()[0] == 1500
        assert connection.execute(
            "SELECT COUNT(*) FROM ap_optical_treatment WHERE site_id='scale-site' GROUP BY site_id, ap_identity HAVING COUNT(*) > 1"
        ).fetchone() is None


def test_no_module_without_measurement_does_not_create_current_and_keeps_threshold() -> None:
    projection = build_optical_projection(
        {
            "ap_uuid": "ap-wa6522",
            "ap_name": "WA6522",
            "status": "no_module",
        },
        site_id="site-1",
        side="AP",
        now="2026-08-26T00:00:00",
    )

    assert projection is None
    assert evaluate_ap_business_rx("-13.90") == "normal"

def test_endpoint_readings_remain_independent_after_restart(tmp_path) -> None:
    database = Database(tmp_path / "devices.db")
    database.initialize()
    repository = AcRepository(database)
    t1, t2 = "2026-12-01T12:00:00", "2026-12-01T12:01:00"
    first = _optical_row("ap-1", "-9", t1)
    repository.replace_fit_ap_optical("ac-1", [first])
    assert [row["side"] for row in repository.list_optical_current("ap-1")] == ["AP"]
    switch_sample = {
        **first,
        "neighbor_rx_power": "-18",
        "switch_collected_at": "2026-12-01T11:59:00",
        "switch_device_id": "switch-1",
        "switch_interface": "GE1/0/1",
    }
    repository.replace_fit_ap_optical("ac-1", [switch_sample])
    switch_rows = [row for row in repository.list_optical_current("ap-1") if row["side"] == "SWITCH"]
    assert len(switch_rows) == 1
    assert switch_rows[0]["ap_identity"] == "switch:switch-1:gigabitethernet1/0/1"
    assert switch_rows[0]["rx_dbm"] == "-18"
    repository.replace_fit_ap_optical("ac-1", [_optical_row("ap-1", "-7", t2)])
    repository.list_optical_current("ap-1")
    failed_at = "2026-12-01T12:02:00"
    repository.replace_fit_ap_optical("ac-1", [{
        "ap_uuid": "ap-1", "status": "timeout", "collected_at": failed_at
    }])
    reopened = AcRepository(Database(database.path))
    attempt = reopened.get_fit_ap_optical_by_uuid("ac-1", "ap-1")
    assert attempt is not None
    assert (attempt["status"], attempt["collected_at"], attempt["rx_power"]) == ("timeout", failed_at, "-7")
    rows = {r["side"]: (r["rx_dbm"], r["collected_at"]) for r in reopened.list_optical_current("ap-1")}
    assert rows == {"AP": ("-7", t2), "SWITCH": ("-18", "2026-12-01T11:59:00")}
    script = """
import json, sys
from netconsole.core.database import Database
from netconsole.repositories.ac_repository import AcRepository
repo = AcRepository(Database(sys.argv[1]))
rows = repo.list_optical_current()
print(json.dumps([{
    'identity': row['ap_identity'], 'side': row['side'], 'rx': row['rx_dbm'],
    'collected_at': row['collected_at'], 'endpoint_id': row['endpoint_id'],
} for row in rows], sort_keys=True))
"""
    project_root = str(Path(__file__).resolve().parents[1])
    environment = dict(os.environ)
    environment["PYTHONPATH"] = os.pathsep.join(
        filter(None, (project_root, environment.get("PYTHONPATH", "")))
    )
    output = subprocess.check_output(
        [sys.executable, "-c", script, str(database.path)],
        cwd=project_root,
        env=environment,
        text=True,
    )
    persisted = json.loads(output)
    by_side = {row["side"]: row for row in persisted}
    assert by_side["AP"]["rx"] == "-7"
    assert by_side["AP"]["collected_at"] == t2
    assert by_side["SWITCH"]["rx"] == "-18"
    assert by_side["SWITCH"]["collected_at"] == "2026-12-01T11:59:00"
    assert by_side["SWITCH"]["identity"] == "switch:switch-1:gigabitethernet1/0/1"

def test_optical_projection_uses_committed_revision_across_repository_instances(tmp_path, monkeypatch) -> None:
    db = Database(tmp_path / "devices.db")
    db.initialize()
    original_connect = db.connect_readonly
    statements = []

    def traced_connection():
        connection = original_connect()
        connection.set_trace_callback(statements.append)
        return connection

    monkeypatch.setattr(db, "connect_readonly", traced_connection)
    repository = AcRepository(db)
    sample = _optical_row("ap-1", "-9", "2026-12-01T12:00:00")
    repository.replace_fit_ap_optical("ac-1", [{
        **sample,
        "neighbor_rx_power": "-18",
        "switch_collected_at": "2026-12-01T12:00:00",
        "switch_device_id": "switch-1",
        "switch_interface": "GE1/0/1",
    }])
    initial = repository.list_optical_current("ap-1")
    initial[0]["rx_dbm"] = "caller mutation"
    assert AcRepository(db).list_optical_current("ap-1")[0]["rx_dbm"] == "-9"
    assert sum("SELECT * FROM optical_current WHERE" in sql for sql in statements) == 1

    with db.connect() as writer:
        writer.execute("UPDATE optical_current SET rx_dbm='-11' WHERE side='AP'")
        assert repository.list_optical_current("ap-1")[0]["rx_dbm"] == "-9"
        writer.rollback()
        assert repository.list_optical_current("ap-1")[0]["rx_dbm"] == "-9"
        writer.execute("UPDATE optical_current SET rx_dbm='-12' WHERE side='AP'")
        writer.commit()

    assert {
        row["side"]: row["rx_dbm"] for row in AcRepository(db).list_optical_current("ap-1")
    } == {"AP": "-12", "SWITCH": "-18"}
    assert sum("SELECT * FROM optical_current WHERE" in sql for sql in statements) == 2


def test_legacy_switch_projection_requires_evidence_from_that_side() -> None:
    from netconsole.core.storage.optical_retention import verified_endpoint_reading

    legacy = {"side": "SWITCH", "source": "ap_optical_diag", "rx_dbm": "-7",
              "tx_dbm": "-3", "status": "normal", "payload_json": '{"rx_power":"-7"}'}
    projected = verified_endpoint_reading(legacy)
    assert (projected["rx_dbm"], projected["tx_dbm"], projected["status"]) == ("", "", "unverified")
    assert legacy["rx_dbm"] == "-7"
    legacy["payload_json"] = '{"neighbor_rx_power":"-7"}'
    assert verified_endpoint_reading(legacy)["rx_dbm"] == "-7"



def test_offset_timestamp_cannot_replace_newer_ap_observation(tmp_path):
    repo = AcRepository(Database(tmp_path / "devices.db"))
    repo.database.initialize()
    recent = _optical_row("ap-1", "-8", "2026-08-01T04:00:00Z")
    late = _optical_row("ap-1", "-12", "2026-08-01T11:00:00+08:00")
    for row in (recent, late):
        repo.replace_fit_ap_optical("ac-1", [row])
    with repo.database.connect_readonly() as conn:
        for table, field in (("optical_current", "rx_dbm"), ("ac_fit_ap_optical", "rx_power")):
            item = conn.execute(f"SELECT {field}, collected_at FROM {table}").fetchone()
            assert tuple(item) == ("-8", recent["collected_at"])
