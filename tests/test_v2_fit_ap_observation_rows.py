"""Original command line locations remain distinct from presentation ordering."""

from hashlib import sha256
from contextlib import closing
from contextlib import contextmanager
import json
import sqlite3
from threading import Event
from types import SimpleNamespace

import pytest

from netconsole.application.rail_transit.v2_fit_ap_observation_rows import original_inventory_rows
from netconsole.application.rail_transit.v2_persistent_ac_resources import _receipt
from netconsole.repositories.v2_persistent_fit_ap_subjects import verify_ac_subject_raw
from test_v2_product_runtime_optical import ordinary  # noqa: F401
from test_v2_persistent_fit_ap import enrolled_fit_ap  # noqa: F401


OUTPUT = ("AP name APID State Model Serial ID\r\n"
          "Z-AP 2 R/M WA SN-Z\r\n"
          "A-AP 1 R/M WA SN-A\r\n")


def test_original_line_number_not_display_sort_and_writer_round_trip():
    payload = json.dumps({"display wlan ap all": OUTPUT}).encode()
    locations = original_inventory_rows(payload)
    assert list(locations) == [("INVENTORY", 2), ("INVENTORY", 3)]
    assert locations["INVENTORY", 2]["line_sha256"] == sha256(OUTPUT.splitlines()[1].encode()).hexdigest()
    subject = {"entity_kind": "FIT_AP", "fit_ap_id": 1, "ac_id": 1,
               "observation_kind": "INVENTORY", "observation_ordinal": 2}
    # The production receipt writer uses a dataclass capture, as it does for
    # ordinary AC receipts; do not mock the encoding or verifier.
    from netconsole.application.rail_transit.v2_persistent_fit_ap_resources import IntegerAcResourceCapture
    capture = IntegerAcResourceCapture(1, 1, 1, 1, 1, "PRIMARY", "192.0.2.1")
    fields = {"task_id": 1, "fit_ap_subjects": [subject], "observation_locations": [
        {"observation_kind": "INVENTORY", "observation_ordinal": 2, **locations["INVENTORY", 2]},
    ]}
    receipt = _receipt(capture, 1, payload, 100, subject_fields=fields)
    item = SimpleNamespace(site_id=1, task_id=1, session_id=1, source_id=1, generation_id=1,
                           device_id=1, address_id=1, role="PRIMARY", observed_at_ns=100,
                           raw_locator="ac_fit_ap_resources/session-1/1.raw")
    rows = [(1, 1, "INVENTORY", 2, "FIT_AP", 1, 1)]
    verify_ac_subject_raw(item, payload, receipt, rows)
    missing_locations = _receipt(capture, 1, payload, 100,
                                 subject_fields={key: value for key, value in fields.items() if key != "observation_locations"})
    with pytest.raises(ValueError, match="row locations"):
        verify_ac_subject_raw(item, payload, missing_locations, rows)
    changed = payload.replace(b"Z-AP", b"Y-AP")
    rebound = _receipt(capture, 1, changed, 100, subject_fields=fields)
    with pytest.raises(ValueError, match="row locations"):
        verify_ac_subject_raw(item, changed, rebound, rows)


def test_frozen_subjects_feed_production_receipt_and_reassignment_blocks_current(tmp_path):
    from netconsole.core.v2_collection_targets import FitApObservationSubject
    from netconsole.repositories.v2_integer_foundation import initialize_fit_ap_split_test_site
    from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
    from netconsole.repositories.v2_persistent_collection_tasks import admit_collection_task, bind_collection_fit_ap_subject
    from netconsole.repositories.v2_persistent_fit_ap_subjects import capture_subject_receipt_fields, subjects_allow_current

    folder = initialize_fit_ap_split_test_site(tmp_path, 1)
    with closing(sqlite3.connect(folder / "static.sqlite3")) as db, db:
        db.execute("INSERT INTO devices(name,kind) VALUES ('AC','ac')")
        db.execute("INSERT INTO devices(name,kind) VALUES ('other','ac')")
        db.execute("INSERT INTO management_addresses(device_id,role,address) VALUES (1,'PRIMARY','192.0.2.1')")
        db.execute("INSERT INTO fit_ap_devices(ac_id,name) VALUES (1,'AP')")
    view = _ReadOnlySite(folder, 1, Event(), site_schema=4)
    admission = admit_collection_task(view, operation="AC_FIT_AP_RESOURCES", session_id=None,
                                     source_id=1, generation_id=1, device_id=1, address_id=1, role="PRIMARY")
    subject = FitApObservationSubject(1, 1, "INVENTORY", 2)
    bind_collection_fit_ap_subject(view, admission, subject)
    payload = json.dumps({"display wlan ap all": OUTPUT}).encode()
    fields = capture_subject_receipt_fields(view, admission, payload)
    assert fields["task_id"] == admission.task_id
    assert fields["fit_ap_subjects"][0]["fit_ap_id"] == admission.device_id == 1
    assert fields["observation_locations"][0]["line_number"] == 2
    with closing(view._open("tasks")) as db:
        assert subjects_allow_current(db, view, admission)
    with closing(sqlite3.connect(folder / "static.sqlite3")) as db, db:
        db.execute("UPDATE fit_ap_devices SET ac_id=2 WHERE fit_ap_id=1")
    with closing(view._open("tasks")) as db:
        assert not subjects_allow_current(db, view, admission)
    with pytest.raises(ValueError, match="another AC"):
        capture_subject_receipt_fields(view, admission, payload)


@pytest.mark.parametrize("failure", [OSError, RuntimeError])
def test_actual_capture_persist_retains_raw_when_subject_read_fails(ordinary, monkeypatch, failure):  # noqa: F811
    from netconsole.application.rail_transit import v2_persistent_ac_resources as raw
    from netconsole.application.rail_transit import v2_persistent_fit_ap_resources as capture
    from netconsole.backend import v2_product_runtime_admission as native
    from netconsole.backend import v2_product_ac_resources_approval as approval
    from netconsole.backend import v2_persistent_catalog as product
    from netconsole.backend.v2_product_runtime_ac_resources import ProductRuntimeAcResourceCoordinator
    from netconsole.core.runtime_mode import RuntimeMode
    from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample
    from netconsole.repositories import v2_persistent_fit_ap_subjects as subjects
    from netconsole.repositories.v2_persistent_collection_tasks import read_collection_raw_evidence
    from fastapi.testclient import TestClient
    from test_v2_product_runtime_ac_resources import _OUTPUTS

    f = ordinary
    ac = f.site.register_device("AC raw preservation", kind="ac")
    endpoint = f.site.register_management_address(ac, "PRIMARY", "192.0.2.45")
    for module in (raw, approval):
        monkeypatch.setattr(module, "pin_persistent_windows_root", native.pin_persistent_windows_root)
        monkeypatch.setattr(module, "_reserve_persistent_v2_collector", native._reserve_persistent_v2_collector)
    for module in (raw, capture):
        monkeypatch.setattr(module, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    publish = raw._publish_approved_empty_pair
    monkeypatch.setattr(raw, "_publish_approved_empty_pair", lambda *a, **kw: publish(
        *a, **kw, write_and_flush=lambda path, body: path.write_bytes(body)))

    @contextmanager
    def transport(slot, *, credential_provider, **_kwargs):
        assert credential_provider(slot).slot == slot
        yield SimpleNamespace(host="192.0.2.45", send_command_timing=lambda command, **_opts: _OUTPUTS[command])

    monkeypatch.setattr(approval, "open_native_ac_resource_ssh_session", transport)
    calls = []

    def deny_binding(*_args):
        calls.append("original-slot-binding-read")
        raise failure("isolated subject read unavailable; native slot remains authorized")

    monkeypatch.setattr(subjects, "capture_subject_receipt_fields", deny_binding)
    @contextmanager
    def live_scope(_enrollment, **_kwargs):
        from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite

        view = _ReadOnlySite(f.site.directory, f.site.site_id, Event(), domains=("static",))
        try:
            yield view
        finally:
            view.closed.set()

    monkeypatch.setattr(product, "open_pinned_live_static_catalog_scope", live_scope)
    budget = ResourceBudget()
    owner = ProductRuntimeAcResourceCoordinator(f.runtime, "AC_FIT_AP_RESOURCES", budget=budget,
        sample=lambda: ResourceSample(budget.disk_soft_bytes + 1))
    token = "c" * 32
    prepared = owner.prepare(ac, endpoint, token)
    owner.provide(token, prepared, 22, "fixture", "synthetic")
    scope = {"site_id": str(f.site.site_id), "requested_launch_id": f.launch,
             "ac_id": str(ac), "address_id": str(endpoint)}
    with product.open_v2_persistent_catalog(f.runtime.enrollment, session_token="b" * 32, launch_id=f.launch,
        live_static_enrollment=f.runtime.live_static_enrollment, runtime_admission=f.runtime,
        runtime_finite_owners={"AC_FIT_AP_RESOURCES": owner}) as app, TestClient(app) as client:
        response = client.post("/api/v2/integer/catalog/ac-fit-ap-resources/collect", params=scope,
            headers={"x-netconsole-session": "b" * 32, "x-netconsole-ac-resource-request": token})
        assert response.status_code in (200, 409, 500, 503), response.text
    with f.runtime.hold_site() as (site, _, __):
        with closing(site._open("history")) as db:
            task, = db.execute("SELECT task_id FROM collection_history_index WHERE operation='AC_FIT_AP_RESOURCES'").fetchone()
        item, payload, receipt = read_collection_raw_evidence(site, task)
        assert item.outcome == "RAW_ONLY"
        assert json.loads(payload) == _OUTPUTS
        assert "fit_ap_subjects" not in json.loads(receipt)
        assert "observation_locations" not in json.loads(receipt)
    assert calls
