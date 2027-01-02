"""Consumer regression: CAPWAP reports never cross immutable capture identities."""
from dataclasses import replace
from datetime import UTC, datetime

import pytest

from netconsole.application.rail_transit.v2_fit_ap_connection_time_updates import (
    project_capwap_establishment_updates, read_verified_connection_times,
)
from netconsole.application.rail_transit.v2_persistent_fit_ap_resources import (
    CONNECTION_RECORD_COMMAND, FIT_AP_CAPTURE_IDENTITY, IntegerAcResourceCapture,
    _raw_payload, _resource_rows, fit_ap_serial_fingerprint,
)
from hashlib import sha256
import json


_AP = 9_007_199_254_740_993
_BASE_NS = int(datetime(2026, 12, 28, 7, tzinfo=UTC).timestamp()) * 1_000_000_000
_CAPTURE = IntegerAcResourceCapture(11, 12, 13, 14, 15, "PRIMARY", "192.0.2.14")


def _verified_snapshot(index, *, capture=_CAPTURE, command=True, state="Run"):
    # This consumer accepts Raw/Facts already reconciled by its caller. Keep
    # original bytes and proof distinct; do not infer a device year/time zone.
    observed = _BASE_NS + index * 1_000_000_000
    outputs = {
        "display wlan ap all": "AP name APID State Model Serial ID Group name Online time\n"
                               "AP-01 7 R/M WA6624X SN-01 default 1:00:00\n",
        "display wlan ap all address": "AP name IP address MAC address\n"
                                       "AP-01 192.0.2.41 0011-2233-4455\n",
        "display wlan ap all radio": "AP name RID State Channel BW Usage TxPower Clients\n"
                                     "AP-01 1 Up 149 40 27 17 0\n",
        FIT_AP_CAPTURE_IDENTITY: json.dumps({fit_ap_serial_fingerprint("SN-01"): _AP}, separators=(",", ":")),
    }
    if command:
        outputs[CONNECTION_RECORD_COMMAND] = (
            "AP name IP address State Time\n"
            f"AP-01 192.0.2.41 {state} 12-28 15:00:0{index}\n"
        )
    payload = _raw_payload(outputs)
    snapshot = {
        "task_id": 100 + index, "session_id": 200 + index, "observed_at_ns": observed,
        "address_role_revision": 5, "resources": list(_resource_rows(outputs, capture.ac_id, observed)),
        "evidence": sha256(payload).hexdigest(), "raw_receipt_sha256": str(index) * 64,
    }
    return read_verified_connection_times(snapshot, outputs, capture)


def test_capwap_consumer_preserves_reported_time_exact_ids_and_both_raw_proofs():
    previous, current = _verified_snapshot(1), _verified_snapshot(2)
    update, = project_capwap_establishment_updates(previous, current)
    assert update == {
        "ac_id": 14, "address_id": 15, "source_id": 12, "generation_id": 13,
        "role": "PRIMARY", "address": "192.0.2.14", "apid": 7, "ap_name": "AP-01",
        "ap_mac": "001122334455", "fit_ap_id": str(_AP), "fit_ap_assignment_period": "0",
        "device_time_source": "AC_CONNECTION_RECORD", "observed_at_source": "AC_RESOURCE_CAPTURE",
        "previous_device_time": "12-28 15:00:01", "device_time": "12-28 15:00:02",
        **{f"previous_{key}": value for key, value in previous.proof.items()}, **current.proof,
    }
    assert "resolved_time" not in update


@pytest.mark.parametrize("changes", [
    {"site_id": 21}, {"source_id": 22}, {"generation_id": 23}, {"ac_id": 24},
    {"address_id": 25}, {"role": "BACKUP"}, {"approved_address": "192.0.2.24"},
])
def test_capwap_consumer_never_bridges_capture_identity(changes):
    previous = _verified_snapshot(1)
    current = _verified_snapshot(2, capture=replace(_CAPTURE, **changes))
    assert project_capwap_establishment_updates(previous, current) == []


@pytest.mark.parametrize("changes", [
    {"address_role_revision": 6}, {"address_role_revision": None},
    {"observed_at_ns": _BASE_NS + 1_000_000_000}, {"observed_at_ns": _BASE_NS},
])
def test_capwap_consumer_rejects_revised_or_nonincreasing_capture(changes):
    previous, current = _verified_snapshot(1), _verified_snapshot(2)
    assert project_capwap_establishment_updates(previous, replace(current, **changes)) == []


@pytest.mark.parametrize("changes", [
    {"assignment": (_AP, 1)}, {"assignment": (_AP + 1, 0)},
    {"mac": "001122334466"}, {"serial_key": "SN-02"},
])
def test_capwap_consumer_never_joins_replaced_ap_or_assignment(changes):
    previous, current = _verified_snapshot(1), _verified_snapshot(2)
    row = current.reported_times[7]
    current = replace(current, reported_times={7: replace(row, **changes)})
    assert project_capwap_establishment_updates(previous, current) == []


@pytest.mark.parametrize("options", [{"command": False}, {"state": "Join"}])
def test_capwap_consumer_unavailable_record_cannot_invent_a_transition(options):
    previous, current = _verified_snapshot(1), _verified_snapshot(2, **options)
    assert project_capwap_establishment_updates(previous, current) == []
    assert project_capwap_establishment_updates(current, previous) == []
    assert project_capwap_establishment_updates(None, previous) == []
    assert project_capwap_establishment_updates(previous, None) == []
