"""Synthetic V2 AC resource Current/History projection tests."""

from contextlib import closing
from hashlib import sha256
from threading import Event

import pytest

from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.repositories.v2_persistent_collection_tasks import (
    admit_collection_task, finish_collection_task, transition_collection_task,
)
from netconsole.repositories.v2_persistent_fit_ap_resources import (
    publish_fit_ap_resource_snapshot, read_fit_ap_resource_current,
)
from test_v2_persistent_fit_ap import enrolled_fit_ap  # noqa: F401


def test_resource_snapshot_publishes_current_history_and_restarts(enrolled_fit_ap):
    site, approval, *_ = enrolled_fit_ap
    ac_address = site.register_management_address(approval.request.ac_id, "PRIMARY", "192.0.2.13")
    view = _ReadOnlySite(site.directory, site.site_id, Event())
    admission = admit_collection_task(
        view, operation="AC_FIT_AP_RESOURCES", session_id=91, source_id=approval.request.target.source_id,
        generation_id=approval.request.target.generation_id, device_id=approval.request.ac_id,
        address_id=ac_address, role="PRIMARY", admitted_at_ns=100,
    )
    transition_collection_task(view, admission, expected="ADMITTED", state="DISPATCH_CLAIMED")
    transition_collection_task(view, admission, expected="DISPATCH_CLAIMED", state="RUNNING")
    items = [{"ap_name": "AP-01", "ap_mac": "00:11:22:33:44:55", "online": True, "radio_count": 2}]
    evidence = sha256(b"ac-resource-raw").hexdigest()
    assert publish_fit_ap_resource_snapshot(
        view, task_id=admission.task_id, session_id=admission.session_id,
        ac_id=approval.request.ac_id, address_id=ac_address,
        source_id=approval.request.target.source_id, generation_id=approval.request.target.generation_id,
        observed_at_ns=101, evidence=evidence, resources=items,
    ) == 1
    finish_collection_task(
        view, admission, outcome="OBSERVED", fact_count=1,
        raw_receipt_sha256=evidence, raw_file_id="a" * 32, receipt_file_id="b" * 32,
        raw_locator="ac_fit_ap_resources/session-91/1.raw", observed_at_ns=101,
    )
    current = read_fit_ap_resource_current(view, ac_id=approval.request.ac_id, address_id=ac_address)
    assert current["status"] == "observed" and current["items"] == items
    with closing(site._open("history")) as db:
        assert db.execute(
            "SELECT task_id,ac_id,address_id,resources_json FROM fit_ap_resource_facts",
        ).fetchone()[:3] == (admission.task_id, approval.request.ac_id, ac_address)
    restarted = _ReadOnlySite(site.directory, site.site_id, Event())
    assert read_fit_ap_resource_current(restarted, ac_id=approval.request.ac_id, address_id=ac_address)["items"] == items


def test_resource_snapshot_rejects_stale_and_conflicting_task(enrolled_fit_ap):
    site, approval, *_ = enrolled_fit_ap
    ac_address = site.register_management_address(approval.request.ac_id, "PRIMARY", "192.0.2.13")
    view = _ReadOnlySite(site.directory, site.site_id, Event())
    first = admit_collection_task(
        view, operation="AC_FIT_AP_RESOURCES", session_id=92, source_id=approval.request.target.source_id,
        generation_id=approval.request.target.generation_id, device_id=approval.request.ac_id,
        address_id=ac_address, role="PRIMARY", admitted_at_ns=100,
    )
    evidence = sha256(b"first").hexdigest()
    publish_fit_ap_resource_snapshot(
        view, task_id=first.task_id, session_id=first.session_id, ac_id=approval.request.ac_id,
        address_id=ac_address, source_id=approval.request.target.source_id,
        generation_id=approval.request.target.generation_id, observed_at_ns=200, evidence=evidence,
        resources=[{"ap_name": "AP-01"}],
    )
    with pytest.raises(ValueError, match="stale"):
        publish_fit_ap_resource_snapshot(
            view, task_id=first.task_id, session_id=first.session_id, ac_id=approval.request.ac_id,
            address_id=ac_address, source_id=approval.request.target.source_id,
            generation_id=approval.request.target.generation_id, observed_at_ns=199, evidence=evidence,
            resources=[{"ap_name": "AP-02"}],
        )
    with pytest.raises(ValueError, match="evidence differs"):
        publish_fit_ap_resource_snapshot(
            view, task_id=first.task_id, session_id=first.session_id, ac_id=approval.request.ac_id,
            address_id=ac_address, source_id=approval.request.target.source_id,
            generation_id=approval.request.target.generation_id, observed_at_ns=201,
            evidence=sha256(b"second").hexdigest(), resources=[{"ap_name": "AP-02"}],
        )
