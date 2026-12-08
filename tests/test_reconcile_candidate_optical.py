import sqlite3

from scripts.maintenance.reconcile_candidate_optical import evidence_paths, reconcile


def test_reconcile_retains_registered_same_side_ap_without_original_raw(tmp_path):
    database = tmp_path / "candidate.db"
    with sqlite3.connect(database) as conn:
        conn.executescript("""
            CREATE TABLE optical_current (
              id INTEGER PRIMARY KEY, site_id TEXT, ap_identity TEXT, side TEXT,
              ap_uuid TEXT, collected_at TEXT, rx_dbm TEXT,
              UNIQUE(site_id, ap_identity, side)
            );
            CREATE TABLE ac_fit_ap_optical (
              id INTEGER PRIMARY KEY, ap_uuid TEXT, ac_device_uuid TEXT,
              collected_at TEXT, source TEXT, status TEXT, raw_log_path TEXT,
              interface_name TEXT, rx_power TEXT, collect_run_uuid TEXT
            );
            CREATE TABLE ac_fit_ap_resources (ap_uuid TEXT, ac_device_uuid TEXT);
            CREATE TABLE collect_runs (collect_run_uuid TEXT, collect_type TEXT, status TEXT);
            CREATE TABLE devices (device_uuid TEXT, name TEXT, device_type TEXT);
            CREATE TABLE device_optical_modules (device_uuid TEXT, collect_run_uuid TEXT, site_id TEXT);
            INSERT INTO optical_current VALUES
              (1, 'site', 'ap-1', 'AP', 'ap-1', '2026-12-01T10:00:00', '-8'),
              (2, 'site', 'ap-1', 'SWITCH', 'ap-1', '2026-12-01T10:00:00', '-8'),
              (3, 'site', 'ap-2', 'AP', 'ap-2', '2026-12-01T10:00:00', '-12');
            INSERT INTO ac_fit_ap_resources VALUES ('ap-1', 'ac-1'), ('ap-2', 'ac-1');
            INSERT INTO collect_runs VALUES ('run-1', 'fit_ap_optical', 'success');
            INSERT INTO ac_fit_ap_optical VALUES
              (1, 'ap-1', 'ac-1', '2026-12-01T10:00:00', 'ap_optical_diag', 'success',
               '', 'GE1/0/1', '-8 dBm', 'run-1'),
              (2, 'ap-2', 'ac-1', '2026-12-01T10:00:00', 'ap_optical_diag', 'success',
               '', 'GE1/0/1', '-17 dBm', 'run-1');
        """)
    manifest = tmp_path / "manifest.jsonl"
    counts = reconcile(database, tmp_path, "site", manifest)
    assert counts == {
        "AP_RETAINED_RAW_UNAVAILABLE": 1,
        "LEGACY_SWITCH_WITHOUT_STABLE_ENDPOINT": 1,
        "AP_RAW_MEASUREMENT_UNVERIFIED": 1,
    }
    with sqlite3.connect(database) as conn:
        assert conn.execute(
            "SELECT id, side, rx_dbm FROM optical_current"
        ).fetchall() == [(1, "AP", "-8")]
    assert len(manifest.read_text(encoding="utf-8").splitlines()) == 6


def test_raw_reference_cannot_cross_site_or_traverse(tmp_path):
    assert not evidence_paths(
        tmp_path, "site", r"G:\data\sites\other\files\evidence.txt"
    )
    assert not evidence_paths(tmp_path, "site", r"files\..\evidence.txt")


def test_reentry_keeps_verified_switch_and_previous_over_stale_manifest(tmp_path):
    import json

    database = tmp_path / "candidate.db"
    with sqlite3.connect(database) as conn:
        conn.executescript("""
            CREATE TABLE optical_current (
              id INTEGER PRIMARY KEY, site_id TEXT, ap_identity TEXT, side TEXT,
              switch_device_id TEXT, switch_interface TEXT, collected_at TEXT,
              rx_dbm TEXT, tx_dbm TEXT, previous_collected_at TEXT
            );
            CREATE TABLE devices (device_uuid TEXT, name TEXT, device_type TEXT);
            CREATE TABLE collect_runs (collect_run_uuid TEXT, collect_type TEXT, status TEXT);
            CREATE TABLE device_optical_modules (
              id INTEGER, device_uuid TEXT, collect_run_uuid TEXT, site_id TEXT,
              interface_name TEXT, collected_at TEXT, raw_log_path TEXT,
              rx_power TEXT, tx_power TEXT, status TEXT
            );
            INSERT INTO devices VALUES ('switch-1', 'switch', 'SW');
            INSERT INTO collect_runs VALUES ('run-1', 'trackside_switch_optical', 'success');
            INSERT INTO device_optical_modules VALUES (
              1, 'switch-1', 'run-1', 'site', 'GigabitEthernet1/0/1',
              '2026-12-01T10:01:00', '', '-8', '-2', 'success'
            );
            INSERT INTO optical_current VALUES (
              1, 'site', 'switch:switch-1:gigabitethernet1/0/1', 'SWITCH',
              'switch-1', 'GigabitEthernet1/0/1', '2026-12-01T10:01:00',
              '-8', '-2', '2026-12-01T10:00:00'
            );
        """)
        conn.row_factory = sqlite3.Row
        before = dict(conn.execute("SELECT * FROM optical_current").fetchone())
    original = tmp_path / "original.jsonl"
    original.write_text(
        json.dumps({"row": {**before, "switch_device_id": "", "rx_dbm": "-22"}}),
        encoding="utf-8",
    )
    for run in range(2):
        counts = reconcile(
            database, tmp_path, "site", tmp_path / f"result-{run}.jsonl", original
        )
        assert counts["SWITCH_RETAINED"] == 1
        with sqlite3.connect(database) as conn:
            conn.row_factory = sqlite3.Row
            assert (
                dict(conn.execute("SELECT * FROM optical_current").fetchone()) == before
            )


def test_previous_restores_latest_distinct_ap_and_survives_reopen(tmp_path):
    import json

    from scripts.maintenance.reconcile_candidate_optical import restore_previous

    database = tmp_path / "candidate.db"
    with sqlite3.connect(database) as conn:
        conn.executescript("""
            CREATE TABLE optical_current (
              site_id TEXT, ap_identity TEXT, side TEXT, endpoint_id TEXT,
              collected_at TEXT, rx_dbm TEXT, tx_dbm TEXT, status TEXT,
              previous_collected_at TEXT DEFAULT '', previous_state_json TEXT
            );
            CREATE TABLE optical_history (
              id INTEGER PRIMARY KEY, site_id TEXT, ap_identity TEXT, side TEXT,
              source TEXT, ap_uuid TEXT, collected_at TEXT, rx_dbm TEXT, tx_dbm TEXT,
              status TEXT, state_json TEXT, payload_json TEXT
            );
            CREATE TABLE devices (device_uuid TEXT, device_type TEXT);
            CREATE TABLE collect_runs (collect_run_uuid TEXT, collect_type TEXT, status TEXT);
            CREATE TABLE device_optical_modules_history (device_uuid TEXT, collect_run_uuid TEXT, site_id TEXT);
            CREATE TABLE ac_fit_ap_resources (ap_uuid TEXT, ac_device_uuid TEXT);
            INSERT INTO collect_runs VALUES ('run-1', 'fit_ap_optical', 'success');
            INSERT INTO ac_fit_ap_resources VALUES ('ap-1', 'ac-1');
            INSERT INTO optical_current VALUES (
              'site', 'ap-1', 'AP', 'ap-1', '2026-12-01T10:03:00', '-8', '-2', 'normal', '', '{}'
            );
        """)
        for minute, rx in [(0, "-10"), (1, "-12"), (2, "-8")]:
            at = f"2026-12-01T10:0{minute}:00"
            state = {"rx_dbm": rx, "tx_dbm": "-2", "status": "normal"}
            payload = dict(
                ap_uuid="ap-1",
                ac_device_uuid="ac-1",
                collect_run_uuid="run-1",
                interface_name="GE1/0/1",
                status="success",
                collected_at=at,
                rx_power=rx,
                tx_power="-2",
            )
            conn.execute(
                "INSERT INTO optical_history VALUES (?, 'site', 'ap-1', 'AP', 'ap_optical_diag', 'ap-1', ?, ?, '-2', 'normal', ?, ?)",
                (minute, at, rx, json.dumps(state), json.dumps(payload)),
            )
    assert (
        restore_previous(database, "site", tmp_path / "previous.jsonl")["AP_restored"]
        == 1
    )
    assert (
        restore_previous(database, "site", tmp_path / "repeat.jsonl").get(
            "AP_restored", 0
        )
        == 0
    )
    with sqlite3.connect(database) as conn:
        current, previous, state = conn.execute(
            "SELECT rx_dbm, previous_collected_at, previous_state_json FROM optical_current"
        ).fetchone()
        assert (current, previous, json.loads(state)["rx_dbm"]) == (
            "-8",
            "2026-12-01T10:01:00",
            "-12",
        )
