from __future__ import annotations

import sqlite3
from pathlib import Path

from scripts.maintenance.incremental_site_diff import compare_devices


def test_compare_devices_preserves_current_and_redacts_secret_values() -> None:
    current = [
        {
            "id": 1,
            "device_uuid": "11111111-1111-4111-8111-111111111111",
            "name": "SW-A",
            "mac_address": "00:11:22:33:44:55",
            "primary_address": "192.0.2.1",
            "device_type": "SW",
            "ssh_username": "admin",
            "ssh_password": "current-secret",
        }
    ]
    historical = [
        {
            "id": 7,
            "device_uuid": "legacy-id",
            "name": "SW-A-old",
            "mac_address": "0011-2233-4455",
            "primary_address": "192.0.2.1",
            "device_type": "SW",
            "ssh_username": "admin-old",
            "ssh_password": "historical-secret",
        },
        {
            "id": 8,
            "device_uuid": "22222222-2222-4222-8222-222222222222",
            "name": "SW-B",
            "primary_address": "192.0.2.2",
            "device_type": "SW",
        },
    ]

    result = compare_devices(current, historical, {}, {})

    assert result["matched_count"] == 1
    assert result["historical_only_count"] == 1
    assert result["conflict_count"] == 0
    matched = result["matched"][0]
    assert matched["match_method"] == "NON_UUID_STRONG_IDENTITY"
    assert "ssh_password" in matched["changed_fields"]
    assert "current-secret" not in str(result)
    assert "historical-secret" not in str(result)
    assert matched["field_states"]["ssh_password"] == "DIFFERENT"


def test_compare_devices_reports_ambiguous_mac_without_merging() -> None:
    current = [
        {"id": 1, "device_uuid": "a", "mac_address": "00:11:22:33:44:55", "device_type": "SW"},
        {"id": 2, "device_uuid": "b", "mac_address": "0011-2233-4455", "device_type": "SW"},
    ]
    historical = [
        {"id": 9, "device_uuid": "legacy", "mac_address": "0011.2233.4455", "device_type": "SW"},
    ]

    result = compare_devices(current, historical, {}, {})

    assert result["matched_count"] == 0
    assert result["conflict_count"] == 1
    assert result["historical_only_count"] == 0

