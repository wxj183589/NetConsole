"""Real Windows process-death checks for FIT-AP MAC Catalog publication."""

from contextlib import closing
from hashlib import sha256
import http.client
import json
import os
import sqlite3

import pytest

from netconsole.backend import v2_product_static_publication as publication
from netconsole.backend.v2_product_primary_anchor import verify_site_static_ancestor
from netconsole.core.v2_static_snapshot_validation import preflight_static_snapshot
from netconsole.repositories.v2_integer_foundation import PersistentIntegerSite
from test_v2_device_replacement_publication_recovery import _call, _close, _native_publication_product
from test_v2_fit_ap_mac_periods import catalog  # noqa: F401
from test_v2_product_quick_ping_native_control import control_temp  # noqa: F401


_REGISTRATION = {"vendor": "H3C", "mac": "02-11-22-33-44-00", "evidence_reference": "Verified fixture label"}
_CLOSURE_EVIDENCE = "Verified fixture removal"


@pytest.fixture
def mac_product(control_temp, catalog):  # noqa: F811
    source, _, (ac, _), (ap, _, _) = catalog
    product = _native_publication_product(
        control_temp, snapshot=source._export_complete_static_snapshot(), operation=publication.FIT_AP_MAC_PERIOD,
    )
    return product, ap, ac


@pytest.mark.skipif(os.name != "nt", reason="requires native protected Windows startup and exclusive guards")
@pytest.mark.parametrize("fault", ["before-marker", "partial-receipt", "close-before-marker",
                                   "missing-proof", "tampered-proof", "tampered-static"])
def test_mac_publication_recovers_only_the_exact_native_generation(mac_product, fault):
    (start, arm, receipt, selection), ap, ac = mac_product
    initial = receipt()
    site = PersistentIntegerSite(initial.root, initial.site_id)
    control = selection.location.directory
    pending = publication.pending_publication_path(control, publication.FIT_AP_MAC_PERIOD)
    marker = initial.root / ".netconsole-v2-persistent"
    enrollment = control / "catalog-enrollment.json"
    static = site.directory / "static.sqlite3"
    route = f"/api/v2/integer/catalog/devices/{ap}/fit-ap-mac-period?site_id=1&ac_id={ac}&assignment_period=0"
    closing_period = fault == "close-before-marker"
    with start("partial-receipt" if fault == "partial-receipt" else "before-marker") as (child, announced, _):
        assert announced["event"] == "listening", announced
        assert _call(announced, "GET", "/api/v2/integer/ready")[1]["metadata_edit_enabled"]
        status, response = _call(announced, "GET", route, launch=True)
        assert status == 200 and response["period"] is None, response
        method, payload = "POST", _REGISTRATION
        if closing_period:
            status, response = _call(announced, "POST", route, payload, launch=True)
            assert status == 200, response
            opened = response["period"]
            method, payload = "PUT", {"period_id": str(opened["period_id"]), "evidence_reference": _CLOSURE_EVIDENCE}
        previous = receipt()
        before = {path: path.read_bytes() for path in (marker, enrollment, *site.directory.glob("*.sqlite3"))}
        arm.touch()
        try:
            unexpected = _call(announced, method, route, payload, launch=True)
        except (http.client.RemoteDisconnected, ConnectionResetError):
            pass
        else:
            pytest.fail(f"MAC mutation did not reach the interruption: {unexpected}")
        assert child.wait(timeout=10) == 73

    proof_raw = pending.read_bytes()
    proof = json.loads(proof_raw)
    assert proof["previous_marker"].encode() == before[marker]
    assert proof["previous_receipt"].encode() == before[enrollment]
    if fault == "partial-receipt":
        assert marker.read_bytes() == proof["next_marker"].encode()
        assert enrollment.read_bytes() == proof["next_receipt"].encode()[:41]
    else:
        assert marker.read_bytes() == before[marker]
        assert enrollment.read_bytes() == before[enrollment]
    assert static.read_bytes() != before[static]
    if not closing_period:
        backup, = control.glob("fit-ap-mac-periods-before-1-*.sqlite3")
        assert backup.read_bytes() == before[static]
    committed = site._export_complete_static_snapshot()
    record, = preflight_static_snapshot(committed, expected_site_id=site.site_id).records["fit_ap_mac_periods"]
    assert (record["fit_ap_id"], record["ac_id"], record["assignment_period"]) == (ap, ac, 0)
    assert (record["mac"], record["evidence_reference"]) == ("021122334400", _REGISTRATION["evidence_reference"])
    if closing_period:
        assert record["period_id"] == int(opened["period_id"])
        assert record["effective_from_ns"] == int(opened["effective_from_ns"])
        assert record["effective_until_ns"] > record["effective_from_ns"]
        assert record["close_evidence_reference"] == _CLOSURE_EVIDENCE
    else:
        assert record["effective_until_ns"] is None
    assert all(path.read_bytes() == content for path, content in before.items()
               if path not in (marker, enrollment, static))

    if fault == "missing-proof":
        pending = pending.rename(pending.with_suffix(".retained"))
    elif fault == "tampered-proof":
        proof["data_ids"]["static"] = "2" * 32
        pending.write_bytes(json.dumps(proof, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode())
    elif fault == "tampered-static":
        with closing(sqlite3.connect(static)) as db, db:
            db.execute("UPDATE fit_ap_mac_periods SET evidence_reference=? WHERE fit_ap_id=?",
                       ("Changed outside publication", ap))
    if fault in {"missing-proof", "tampered-proof", "tampered-static"}:
        at_restart = {path: path.read_bytes() for path in (*before, pending)}
        with start("current") as (child, announced, _):
            assert announced == {"event": "startup-blocked"}, announced
            assert child.wait(timeout=10) == 1
        assert all(path.read_bytes() == content for path, content in at_restart.items())
        return

    with start("current") as (child, announced, events):
        assert announced["event"] == "listening", announced
        status, ready = _call(announced, "GET", "/api/v2/integer/ready")
        assert status == 200 and ready["metadata_edit_enabled"], ready
        status, response = _call(announced, "GET", route, launch=True)
        assert status == 200, response
        if closing_period:
            assert response["period"] is None
        else:
            assert response["period"]["period_id"] == record["period_id"]
            assert response["period"]["mac"] == record["mac"]
        current = receipt()
        assert sha256(committed).hexdigest() == current.static_snapshot_sha256
        assert sha256(marker.read_bytes()).hexdigest() == current.ready_marker_sha256
        assert (marker.read_bytes(), enrollment.read_bytes()) == (proof["next_marker"].encode(), proof["next_receipt"].encode())
        assert site._export_complete_static_snapshot() == committed
        assert not pending.exists()
        archived = control / f"fit-ap-mac-period-publication-{proof['publication_id']}.json"
        assert archived.read_bytes() == proof_raw
        verify_site_static_ancestor(selection, current, previous.ready_marker_sha256, previous.static_snapshot_sha256)
        _close(child, events)
    with start("current") as (child, announced, events):
        assert announced["event"] == "listening", announced
        assert _call(announced, "GET", route, launch=True)[1]["period"] == response["period"]
        assert site._export_complete_static_snapshot() == committed
        _close(child, events)
