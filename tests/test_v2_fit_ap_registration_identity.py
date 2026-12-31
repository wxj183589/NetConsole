"""Application-only identity/freshness proof; no writer, allocation or new DDL."""

from dataclasses import replace
from hashlib import sha256
import json

import pytest

from netconsole.application.rail_transit.v2_fit_ap_registration_evidence import verify_fit_ap_registration_identity
from netconsole.repositories.v2_persistent_fit_ap_subjects import VerifiedAcInventoryRow


def fixture_evidence(*, serial="SN-01", mac="0011-2233-4455", extra_inventory="", extra_address=""):
    line = f"AP-01 1 R/M WA {serial} default 1:00:00"
    text = "AP name APID State Model Serial ID Group name Online time\n" + line + "\n" + extra_inventory
    payload = json.dumps({"display wlan ap all": text,
                          "display wlan ap all address": f"AP-01 192.0.2.41 {mac}\n" + extra_address}).encode()
    evidence = VerifiedAcInventoryRow(1, 7, 8, 2, 3, 1, 1, "PRIMARY", "INVENTORY", 2, 100,
                                     "a" * 64, sha256(payload).hexdigest(), sha256(text.encode()).hexdigest(),
                                     sha256(line.encode()).hexdigest(), line)
    return evidence, payload


def test_registration_identity_keeps_original_evidence_without_ap_allocation():
    evidence, payload = fixture_evidence(extra_address="Other AP 192.0.2.41 0011-2233-4466\n")
    result = verify_fit_ap_registration_identity(evidence, payload, site_id=1, ac_id=1, current=evidence)
    assert (result.apid, result.name, result.mac, result.serial) == (1, "AP-01", "001122334455", "sn-01")
    assert result.observation is evidence and not hasattr(result, "fit_ap_id")
    assert verify_fit_ap_registration_identity(evidence, payload, site_id=1, ac_id=1, current=evidence) == result


@pytest.mark.parametrize("field,value", [("task_id", 9), ("session_id", 9), ("ac_id", 2),
                                         ("source_id", 9), ("generation_id", 9), ("receipt_sha256", "b" * 64),
                                         ("observed_at_ns", 101), ("observation_ordinal", 3)])
def test_registration_identity_rejects_stale_server_observation(field, value):
    evidence, payload = fixture_evidence()
    with pytest.raises(ValueError, match="stale"):
        verify_fit_ap_registration_identity(evidence, payload, site_id=1, ac_id=1,
                                            current=replace(evidence, **{field: value}))


@pytest.mark.parametrize("fields", [
    {"serial": "-"}, {"mac": "-"}, {"mac": "0100-5e00-0001"},
    {"extra_inventory": "Other AP 2 R/M WA SN-01 default 1:00:00\n"},
    {"extra_inventory": "AP-01 2 R/M WA SN-02 default 1:00:00\n"},
    {"extra_address": "AP-01 192.0.2.42 0011-2233-4466\n"},
    {"extra_address": "Other AP 192.0.2.42 0011-2233-4455\n"},
])
def test_registration_identity_missing_or_ambiguous_never_invents_ap(fields):
    evidence, payload = fixture_evidence(**fields)
    with pytest.raises(ValueError):
        verify_fit_ap_registration_identity(evidence, payload, site_id=1, ac_id=1, current=evidence)


def test_registration_identity_rejects_changed_original_body_and_wrong_ac():
    evidence, payload = fixture_evidence()
    with pytest.raises(ValueError, match="body differs"):
        verify_fit_ap_registration_identity(evidence, payload.replace(b"SN-01", b"SN-02"),
                                            site_id=1, ac_id=1, current=evidence)
    with pytest.raises(ValueError, match="another scope"):
        verify_fit_ap_registration_identity(evidence, payload, site_id=1, ac_id=2, current=evidence)
