from __future__ import annotations

from netconsole.core.database import Database
from netconsole.repositories.ac_repository import AcRepository


def _repository(tmp_path):
    database = Database(tmp_path / "site-1" / "runtime" / "devices.db")
    database.initialize()
    return AcRepository(database)


def test_connection_record_does_not_create_identity_for_unmatched_ap(tmp_path):
    repository = _repository(tmp_path)
    repository.replace_fit_ap_resources(
        "ac-1",
        [
            {
                "ap_uuid": "ap-known",
                "ap_name": "AP-KNOWN",
                "ap_mac": "0011-2233-4455",
                "serial_number": "SN-KNOWN",
                "site_key": "site-1",
                "state": "R/M",
            }
        ],
    )

    updated = repository.apply_fit_ap_connection_records(
        "ac-1",
        [
            {
                "ap_name": "AP-UNKNOWN",
                "ap_mac": "0011-2233-9999",
                "connection_state": "Run",
                "raw_time": "12-24 10:00:00",
                "resolved_time": "2026-12-24 10:00:00",
                "collected_at": "2026-12-24 10:01:00",
                "site_key": "site-1",
            }
        ],
    )

    assert updated == 0
    assert [row["ap_uuid"] for row in repository.list_ap_entities("ac-1")] == ["ap-known"]
    assert repository.list_fit_ap_resources("ac-1")[0]["connection_state"] in (None, "")


def test_connection_record_updates_existing_identity_with_matching_site(tmp_path):
    repository = _repository(tmp_path)
    repository.replace_fit_ap_resources(
        "ac-1",
        [
            {
                "ap_uuid": "ap-known",
                "ap_name": "AP-KNOWN",
                "ap_mac": "0011-2233-4455",
                "site_key": "site-1",
                "state": "R/M",
            }
        ],
    )

    updated = repository.apply_fit_ap_connection_records(
        "ac-1",
        [
            {
                "ap_name": "AP-KNOWN",
                "ap_mac": "0011-2233-4455",
                "connection_state": "Offline",
                "raw_time": "12-24 10:00:00",
                "resolved_time": "2026-12-24 10:00:00",
                "collected_at": "2026-12-24 10:01:00",
                "site_key": "site-1",
            }
        ],
    )

    assert updated == 1
    [entity] = repository.list_ap_entities("ac-1")
    assert entity["ap_uuid"] == "ap-known"
    assert entity["connection_state"] == "Offline"
    assert entity["site_id"] == "site-1"
