"""D18 G1 semantic regressions, not historical identity or Product certification."""
from hashlib import sha256
import json
from pathlib import Path
from threading import Event

import pytest

from netconsole.backend import v2_cross_source_vehicle_quality as quality
from netconsole.backend.v2_product_runtime_mr_history import wire_mesh_observations
from test_v2_persistent_ac_mesh_link import _capture, mesh, native_ac  # noqa: F401

_ROOT = Path(__file__).parent / "fixtures" / "d18_history"
_MANIFEST = json.loads((_ROOT / "manifest.json").read_text(encoding="utf-8"))


def sample(index):
    entry = _MANIFEST["samples"][index]
    payload = (_ROOT / entry["path"]).read_bytes()
    assert sha256(payload).hexdigest() == entry["sha256"]
    return json.loads(payload)


def test_d18_source_metadata_does_not_claim_raw_or_product():
    assert _MANIFEST["source_commit"] == "d86cf8040734bf9f3c228eec638491f8c60eccb3"
    assert _MANIFEST["grade"] == "G1"
    assert len(_MANIFEST["limitations"]) == 4
    assert sample(0)["observations"]["peer_current_alias_cardinality"] == 0
    assert sample(1)["observations"]["actual_event_time_relationship"] == "UNKNOWN"


def test_d18_local_only_hit_never_substitutes_peer_in_verified_history(native_ac):  # noqa: F811
    evidence = sample(0)
    assert evidence["observations"]["local_current_alias_cardinality"] == 1
    assert evidence["observations"]["peer_current_alias_cardinality"] == 0
    site, slot, raw, receipt, _, host = native_ac
    projection = _capture(slot, host)
    assert mesh.publish_ac_mesh(projection, stop=Event()) == 1
    before = (raw.read_bytes(), receipt.read_bytes())
    # Use the established V2 Raw/SQLite fixture. Its synthetic MACs are NOT
    # reconstructed identities from the sanitized D18 relationship metadata.
    records = mesh.read_ac_mesh(projection)
    observations = wire_mesh_observations("AC_MESH_LINK", tuple(row[8:17] for row in records))
    local_candidates = {"66:77:88:99:aa:bb": ("synthetic-local-only",)}
    row, = observations
    assert local_candidates.get(row["local_mac"]) == ("synthetic-local-only",)
    assert local_candidates.get(row["peer_mac"]) is None
    assert row["peer_mac"] == "00:11:22:33:44:55" != row["local_mac"]
    assert row["peer_name"] == "MR-02" and row["local_ap_name"] == "AP-01"
    assert not {"ap_device_id", "station_id", "segment_id"}.intersection(row)
    assert (raw.read_bytes(), receipt.read_bytes()) == before


@pytest.mark.parametrize("with_current_topology", [False, True])
def test_d18_matched_candidate_cannot_supply_event_time_topology(with_current_topology):
    evidence = sample(1)
    assert evidence["observations"]["stored_status"] == "matched"
    assert evidence["observations"]["current_alias_cardinality"] == 1
    assert not evidence["observations"]["site_present"] and not evidence["observations"]["section_present"]
    # These are candidate/current fields, deliberately not position_evidence.
    details = {"ap_identity_state": "MATCHED", "candidate_count": 1,
               "candidate_alias_type": "h3c_r1_derived", "candidate_ap_id": "301"}
    if with_current_topology:
        details.update(current_station_id="41", current_segment_id="51")
    before = dict(details)
    event = quality._event(source="MESH", timestamp_ns=60_000_000_000, event_id="mesh:d18",
                           event_type="mesh", state="OBSERVED", details=details)
    position = event["details"]["position_evidence"]
    assert position == {"status": "UNKNOWN", "reason": "AP_EVENT_TIME_RADIO_BSSID_BINDING_UNAVAILABLE",
                        "ap_identity_state": "MATCHED"}
    assert not {"ap_device_id", "station_id", "segment_id"}.intersection(position)
    assert details == before
    assert quality._stats([event], 0, 120_000_000_000)["MESH"]["position_evidence"] == {
        "matched": 0, "ambiguous": 0, "unknown": 1,
    }
