from __future__ import annotations

import hashlib
import json
from contextlib import closing
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from netconsole.core.database import Database
from netconsole.services.online_mr.parsed_database_upgrade import OnlineMrParsedDatabaseUpgradeService
from netconsole.services.online_mr.session_time_alignment import main_link_time_evidence
from tests.test_d31_online_mr_late_raw import _app, _fixture, URL
from tests.test_online_mr_parsed_database_upgrade import MESH_LINE


def _mesh_block(collector: str, mac: str, clock: str = "") -> str:
    lines = [
        f"2026-11-01 {collector} >>> display wlan mesh-link",
        clock,
        MESH_LINE.replace("30f5-277a-5a2f", mac),
    ]
    return "\n".join(filter(None, lines)) + "\n"


def _get_table(client, table, **params):
    response = client.get(URL + "/business-table", params={"table": table, **params})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["ok"] and body["data"]
    return body["data"]


def _clock_session(tmp_path: Path):
    paths, _site_db, session, raw = _fixture(tmp_path)
    original = (
        _mesh_block("10:00:04", "0200-0000-0101", "09:59:59 UTC Sun 11/01/2026")
        + _mesh_block("10:00:04", "0200-0000-0102", "09:59:58 CST Sun 11/01/2026")
        + _mesh_block("10:00:05", "0200-0000-0103")
        + _mesh_block("10:00:06", "0200-0000-0104", "23:59:59 UTC Sun 32/32/2026")
        + _mesh_block("10:00:07", "0200-0000-0105", "09:59:51 UTC Sun 11/01/2026")
        + _mesh_block("10:00:08", "0200-0000-0106", "09:59:52 UTC Sun 11/01/2026")
    ).encode("utf-8")
    raw.write_bytes(original)
    upgrade = OnlineMrParsedDatabaseUpgradeService(session)
    result = upgrade.rebuild(force=True)
    assert result["mesh_samples"] == 6
    # Two test-only archive inconsistencies: a conflict with the source clock,
    # and a previously persisted legacy row with no provenance declaration.
    with closing(Database(upgrade.database_path).connect()) as db, db:
        db.execute("UPDATE main_link_samples SET device_time = '2026-11-01 09:00:00' WHERE peer_mac = '0200-0000-0105'")
        db.execute("UPDATE main_link_samples SET time_source = NULL WHERE peer_mac = '0200-0000-0106'")
    return paths, raw, upgrade.database_path, original


def _receipts(client):
    return [
        _get_table(client, "main_link"),
        _get_table(client, "mesh_link"),
        _get_table(client, "main_link", limit=1, offset=0),
        _get_table(client, "main_link", limit=1, offset=1),
        _get_table(client, "main_link", start_time="2026-11-01 10:00:04.000", end_time="2026-11-01 10:00:04.000"),
        _get_table(client, "main_link", limit=2, offset=20),
        _get_table(client, "link_detail"),
    ]


def _legacy_receipt_digest(receipts) -> str:
    legacy = [
        {**page, "rows": [{key: value for key, value in row.items() if key != "time_evidence"} for row in page["rows"]]}
        for page in receipts
    ]
    return hashlib.sha256(json.dumps(legacy, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def test_actual_http_reports_only_supported_device_clock_without_changing_legacy_or_pages(tmp_path: Path) -> None:
    paths, raw, database, original = _clock_session(tmp_path)
    before = database.read_bytes()
    app, _adapter = _app(paths, tmp_path)
    with TestClient(app) as client:
        receipts = _receipts(client)
    main, alias, page0, page1, bounded, tail, detail = receipts
    # Measured through the same HTTP routes with query, parsing and clock modules from c9b6ac51.
    assert _legacy_receipt_digest(receipts) == "7b57bb104549e1dc07b5c69f514f835c92572b23e83fc6c9d4385291a2bfb8a8"
    assert main == alias
    assert main["returned_count"] == 6
    assert main["rows"][0] == page0["rows"][0] and main["rows"][1] == page1["rows"][0]
    assert page0["has_more"] and page1["has_more"] and not tail["rows"] and not tail["has_more"]
    assert bounded["rows"] == main["rows"][:2]
    assert [row["peer_mac"] for row in main["rows"]] == [f"0200-0000-010{i}" for i in range(1, 7)]
    assert [row["device_time"] for row in main["rows"]] == [
        "2026-11-01 09:59:59", "2026-11-01 09:59:58", "2026-11-01 10:00:05.000",
        "2026-11-01 10:00:06.000", "2026-11-01 09:00:00", "2026-11-01 09:59:52",
    ]
    first, same_second, collector, invalid, mismatch, undeclared = [item["time_evidence"] for item in main["rows"]]
    assert first == {
        "basis": "device_report", "reported_device_clock": "09:59:59 UTC Sun 11/01/2026",
        "collector_time": "2026-11-01 10:00:04.000",
    }
    assert same_second == {
        "basis": "device_report", "reported_device_clock": "09:59:58 CST Sun 11/01/2026",
        "collector_time": "2026-11-01 10:00:04.000",
    }
    assert collector == {
        "basis": "collector_prefix", "reported_device_clock": None, "collector_time": "2026-11-01 10:00:05.000",
    }
    assert [item["basis"] for item in (invalid, mismatch, undeclared)] == ["unconfirmed"] * 3
    assert all(item["reported_device_clock"] is None for item in (invalid, mismatch, undeclared))
    assert set(main["rows"][0]) == {
        "device_time", "radio", "link_state", "peer_name", "peer_mac", "canonical_ap_mac",
        "identity_status", "identity_source", "identity_reason", "mr_rssi", "bssid",
        "belong_station", "belong_section", "online_time", "time_evidence",
    }
    assert all("time_evidence" not in row for row in detail["rows"])
    assert [row["device_time"] for row in detail["rows"]] == [row["device_time"] for row in main["rows"]]
    assert raw.read_bytes() == original and database.read_bytes() == before


@pytest.mark.parametrize("legacy_clock", [None, "09:59:59 UTC Sun 11/01/2026"])
def test_actual_http_historical_sqlite_without_provenance_columns(tmp_path: Path, legacy_clock) -> None:
    paths, _site_db, session, raw = _fixture(tmp_path)
    database = OnlineMrParsedDatabaseUpgradeService(session).database_path
    database.parent.mkdir(parents=True, exist_ok=True)
    with closing(Database(database).connect()) as db, db:
        db.execute("CREATE TABLE main_link_samples(id INTEGER PRIMARY KEY, device_time TEXT, device_clock TEXT, peer_mac TEXT, link_state TEXT)")
        db.execute("INSERT INTO main_link_samples VALUES(1, ?, ?, ?, ?)", ("2026-11-01 09:59:59", legacy_clock, "0200-0000-0201", "ACTIVE"))
    before = database.read_bytes()
    raw_before = raw.read_bytes()
    app, _adapter = _app(paths, tmp_path)
    with TestClient(app) as client:
        main = _get_table(client, "main_link")
    assert main["rows"][0]["device_time"] == "2026-11-01 09:59:59"
    assert main["rows"][0]["time_evidence"] == {
        "basis": "unconfirmed", "reported_device_clock": None, "collector_time": None,
    }
    assert database.read_bytes() == before and raw.read_bytes() == raw_before


@pytest.mark.parametrize(
    "clock,source",
    [
        ("09:59:59 UTC\nSun 11/01/2026", "device_clock"),
        ("09:59:59 " + "Z" * 81 + " Sun 11/01/2026", "device_clock"),
        ("09:59:59 UTC Sun 11/01/2026", "derived_offset"),
        ("09:59:59 UTC Sun 11/01/2026", "collector_prefix"),
        (None, "collector_prefix"),
    ],
)
def test_unconfirmed_evidence_is_not_inferred_from_ambiguous_or_bad_source(clock, source) -> None:
    assert main_link_time_evidence({
        "collector_time": "2026-11-01?10:00:04",
        "device_time": "2026-11-01 09:59:59",
        "device_clock": clock,
        "time_source": source,
    }) == {"basis": "unconfirmed", "reported_device_clock": None, "collector_time": None}
