"""Pinned sanitized G0 parser evidence; no association or Product claim."""
from hashlib import sha256
import json
from pathlib import Path

import pytest

from netconsole.parsers.mesh_log_parser import MeshLogParser, parse_mesh_log_file
from netconsole.services.local_network_services.syslog_facts_parser import (
    _payload_fields, reported_device_time_with_offset,
)
from netconsole.services.local_network_services.v2_syslog_radio_event import classify_verified_syslog_radio_event

_ROOT = Path(__file__).parent / "fixtures" / "d19_g0"
_MANIFEST = json.loads((_ROOT / "manifest.json").read_text(encoding="utf-8"))
_SAMPLES = _MANIFEST["samples"]


def _verified_sample(sample):
    path = _ROOT / Path(sample["sample_path"]).name
    payload = path.read_bytes()
    assert sample["grade"] == "G0"
    assert sha256(payload).hexdigest() == sample["sanitized_copy_sha256"]
    return path, payload


@pytest.mark.parametrize("sample", [s for s in _SAMPLES if s["sample_path"].endswith(".syslog")],
                         ids=lambda s: s["dataset_id"])
def test_d19_wmesh_partial_preserves_missing_new_peer(sample):
    path, payload = _verified_sample(sample)
    fields = _payload_fields(payload)
    event = classify_verified_syslog_radio_event(payload, parsed=True)
    expected = sample["verified_fields"]
    for key, value in expected.items():
        if key == "header":
            assert {"reported_hostname": fields["reported_hostname"],
                    "reported_time_text": fields["reported_time_text"],
                    "device_time_with_offset": reported_device_time_with_offset(fields["reported_time_text"])} == value
        elif key == "missing_new_peer_mac":
            assert (event.peer_mac is None) == value
        elif key == "previous_peer_mac_present":
            assert (event.previous_peer_mac is not None) == value
        else:
            assert getattr(event, key) == value
    assert b"NA_0000-0000-0000(0)" in payload
    assert event.peer_mac is None and event.peer_radio_mac is None and event.reported_rssi is None
    assert event.previous_peer_mac == "0200-0000-0001" and event.old_active_link_missing is False
    assert fields["source_time"] is None and fields["source_timezone"] is None
    assert "actual new peer identity" in sample["unknown_fields"]
    assert path.read_bytes() == payload


@pytest.mark.parametrize("sample", [s for s in _SAMPLES if s["sample_path"].endswith(".log")],
                         ids=lambda s: s["dataset_id"])
def test_d19_offline_mesh_keeps_standy_zero_and_paired_metrics(sample):
    path, payload = _verified_sample(sample)
    _, records, issues = parse_mesh_log_file(path, source_label="D19-G0")
    zeros = list(MeshLogParser().iter_zero_observations(path))
    row, = records or zeros
    actual = {key: getattr(row, key) for key in (
        "radio", "link_state_raw", "link_state", "link_count", "duration_seconds", "metrics",
        "local_noise_dbm", "peer_noise_dbm", "local_signal_dbm", "peer_signal_dbm",
        "expected_duration_seconds", "duration_deviation_seconds",
    )}
    actual.update(valid_link_record_count=len(records), zero_observation_count=len(zeros),
                  issue_severities=[issue.severity for issue in issues],
                  sanitized_peer_mac=row.peer_mac_normalized, sample_time_text=row.sample_time.isoformat(),
                  establish_time_text=row.establish_time.isoformat() if row.establish_time else None)
    assert actual == sample["verified_fields"]
    if row.link_count == 0:
        assert not records and len(zeros) == 1
        assert row.local_signal_dbm is None and row.peer_signal_dbm is None
    if row.link_state == "STANDBY":
        assert row.link_state_raw == "Standy" and b"Standy" in payload
    assert row.sample_time.tzinfo is None
    assert row.establish_time is None or row.establish_time.tzinfo is None
    assert "actual MR/AP identity" in sample["unknown_fields"]
    assert path.read_bytes() == payload


def test_d19_g0_scope_is_exactly_five_hash_pinned_samples():
    assert _MANIFEST["source_commit"] == "d86cf8040734bf9f3c228eec638491f8c60eccb3"
    assert len(_SAMPLES) == 5 and len({s["dataset_id"] for s in _SAMPLES}) == 5
    assert {p.name for p in _ROOT.iterdir()} == {
        ".gitattributes", "manifest.json", *(Path(s["sample_path"]).name for s in _SAMPLES),
    }
