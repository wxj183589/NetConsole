"""Ordinary AC resource parent scope, native Raw/Tasks/Facts with emulated Windows handles."""
from contextlib import closing, contextmanager
from io import StringIO
import json
import os
from pathlib import Path
import subprocess
import sys
import sqlite3
from threading import Event, RLock
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from netconsole.application.rail_transit import v2_persistent_ac_resources as raw
from netconsole.application.rail_transit import v2_persistent_fit_ap_resources as capture
from netconsole.application.rail_transit.v2_fit_ap_inventory_export import build_fit_ap_observation_workbook
from netconsole.backend import v2_product_ac_resources_approval as fixed
from netconsole.backend import v2_product_runtime_ac_resources as ac_resources_module
from netconsole.backend import v2_product_runtime_admission as admission_module
from netconsole.backend.v2_product_runtime_ac_resource_recovery import recover_prior_ac_resource_tasks
from netconsole.backend.desktop_session import DESKTOP_SESSION_HEADER
from netconsole.backend.v2_product_runtime_ac_resources import (
    ProductRuntimeAcResourceCoordinator, qualify_runtime_ac_resource, _require_parent_child_admission_metadata,
)
from netconsole.backend import v2_persistent_catalog as product
from netconsole.backend.v2_product_runtime_mesh import runtime_finite_private_command
from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.repositories import v2_persistent_collection_tasks as collection_tasks
from netconsole.repositories.v2_persistent_fit_ap_resources import read_fit_ap_resource_current
from test_v2_persistent_fit_ap import enrolled_fit_ap  # noqa: F401
from test_v2_product_runtime_heartbeat import enrolled  # noqa: F401
from test_v2_product_runtime_optical import ordinary  # noqa: F401


def test_ac_observation_workbook_exports_exact_per_ap_connection_record_match():
    from io import BytesIO
    from openpyxl import load_workbook

    current = {
        "status": "observed", "observed_at_ns": 1_000_000_000,
        "source_id": 7, "generation_id": 3, "evidence": "a" * 64,
        "items": [
            {"ap_name": "matched", "connection_record_status": "observed",
             "connection_record_observed": True, "connection_state": "Run"},
            {"ap_name": "unmatched", "connection_record_status": "observed"},
            {"ap_name": "not-captured"},
            {"ap_name": "rejected", "connection_record_status": "unsupported_or_rejected",
             "connection_record_observed": True, "connection_state": "Run"},
            {"ap_name": "unparseable", "connection_record_status": "unparseable"},
        ],
    }
    payload = build_fit_ap_observation_workbook(
        current, site_name="fixture", ac_name="AC fixture", role="PRIMARY", address="192.0.2.1",
    )
    workbook = load_workbook(BytesIO(payload), read_only=True)
    rows = iter(workbook["AC采集资源快照"].values)
    headings = next(rows)
    selected = {row[0]: dict(zip(headings, row, strict=True)) for row in rows}
    assert selected["matched"]["逐 AP 连接记录匹配"] is True
    assert selected["matched"]["连接记录证据状态"] == "observed"
    assert selected["matched"]["连接记录状态"] == "Run"
    assert selected["unmatched"]["逐 AP 连接记录匹配"] is False
    for ap_name in ("not-captured", "rejected", "unparseable"):
        assert selected[ap_name]["逐 AP 连接记录匹配"] is None
    explanation = dict(workbook["导出说明"].values)
    assert "连接记录证据状态表示命令结果" in explanation["连接记录匹配"]
    workbook.close()


def test_ac_parent_adapter_prunes_only_exact_terminal_owner_bindings(ordinary):
    coordinator = ProductRuntimeAcResourceCoordinator(
        ordinary.runtime, "AC_FIT_AP_RESOURCES", budget=ResourceBudget(), sample=lambda: ResourceSample(0),
    )

    def owner(task_id, session_id, state, *, runtime_state="STOPPED"):
        admission = SimpleNamespace(task_id=task_id, session_id=session_id)
        snapshot = {
            "status": "READ",
            "tasks": [{
                "task_id": str(task_id), "session_id": str(session_id),
                "operation": "AC_FIT_AP_RESOURCES", "state": state,
            }],
        }
        return SimpleNamespace(
            _runtime_binding=SimpleNamespace(admission=admission), unattended_state=runtime_state,
            task_snapshot=lambda: snapshot,
        )

    terminal = owner(11, 21, "COMPLETED")
    active = owner(12, 22, "RUNNING", runtime_state="BUSY")
    mismatched = owner(13, 23, "COMPLETED")
    mismatched.task_snapshot = lambda: {
        "status": "READ",
        "tasks": [{
            "task_id": "999", "session_id": "23",
            "operation": "AC_FIT_AP_RESOURCES", "state": "COMPLETED",
        }],
    }
    coordinator._prepared.update({
        "terminal": SimpleNamespace(owner=terminal),
        "active": SimpleNamespace(owner=active),
        "mismatched": SimpleNamespace(owner=mismatched),
    })

    coordinator._prune_terminal_parent_owners()

    assert set(coordinator._prepared) == {"active", "mismatched"}


@pytest.mark.parametrize("attempt,revision", [(1, 1), (3, 7)])
def test_ac_resource_parent_admission_requires_exact_attempt_metadata(attempt, revision):
    from types import SimpleNamespace
    _require_parent_child_admission_metadata(
        SimpleNamespace(child_ref="c" * 64, attempt_number=attempt, parent_revision=revision), "c" * 64,
    )


@pytest.mark.parametrize(
    "changes",
    [
        {"child_ref": "d" * 64},
        {"attempt_number": 0},
        {"attempt_number": True},
        {"parent_revision": 0},
        {"parent_revision": True},
    ],
)
def test_ac_resource_parent_admission_rejects_invalid_attempt_metadata(changes):
    from types import SimpleNamespace
    values = {"child_ref": "c" * 64, "attempt_number": 1, "parent_revision": 1} | changes
    with pytest.raises(PermissionError):
        _require_parent_child_admission_metadata(SimpleNamespace(**values), "c" * 64)


def test_ac_parent_child_dispatch_revalidates_saved_credential_after_queue(monkeypatch):
    from netconsole.backend import v2_product_runtime_ac_resources as module
    from netconsole.backend import v2_product_ac_resource_batch
    from netconsole.backend import v2_product_ssh_credentials
    from netconsole.core.v2_collection_scheduler import ScheduleAdmission

    credential_available = {"value": True}

    class Store:
        def __init__(self, _runtime):
            self.runtime = _runtime

        def resolve(self, *_args, **_kwargs):
            if credential_available["value"]:
                return SimpleNamespace(port=22, username="fixture", password="synthetic")
            return None

    class Scheduler:
        def submit(self, _job, _scope, run, **_kwargs):
            credential_available["value"] = False

            class Queued:
                def result(self, timeout=None):
                    return run(Event())

            return ScheduleAdmission.ACCEPTED, Queued()

    class Batch:
        scheduler = Scheduler()
        lease_active = staticmethod(lambda: True)

        def __init__(self):
            self.credential_reads = 0

        def _credential_key(self, _store, _target):
            self.credential_reads += 1
            return ("exact-address-scope", "AC-01")

    monkeypatch.setattr(v2_product_ssh_credentials, "ProductSshCredentialStore", Store)
    monkeypatch.setattr(v2_product_ac_resource_batch, "ProductSshCredentialStore", Store)
    coordinator = object.__new__(module.ProductRuntimeAcResourceCoordinator)
    coordinator._admission = SimpleNamespace(enrollment=SimpleNamespace(site_id=41))
    coordinator.operation = "AC_FIT_AP_RESOURCES"
    coordinator.batch = Batch()
    coordinator._lock = RLock()
    coordinator._prepared = {}
    provided = []
    coordinator.provide = lambda *args: provided.append(args)
    coordinator.run = lambda *_args, **_kwargs: True
    coordinator._parent_child_evidence = lambda _owner: SimpleNamespace(
        task_id=7, session_id=8, device_id=9, address_id=10, role="PRIMARY",
    )
    admission = SimpleNamespace(task_id=7, session_id=8)
    capture = SimpleNamespace(role="PRIMARY", approved_address="192.0.2.9")
    owner = SimpleNamespace(
        _runtime_binding=SimpleNamespace(admission=admission, slot=SimpleNamespace(capture=capture)),
        pending=SimpleNamespace(scope={"scope": "exact"}),
        _stop=Event(),
    )
    prepared = SimpleNamespace(request_id="a" * 32, device_id=9, address_id=10, owner=owner)
    coordinator._prepared[prepared.request_id] = prepared

    with pytest.raises(PermissionError, match="credential unavailable before dispatch"):
        coordinator.dispatch_parent_child(prepared)

    assert coordinator.batch.credential_reads == 2
    assert provided == []

_OUTPUTS={
    "display wlan ap all":"AP name APID State Model Serial ID Group name Online time\nAP-01 1 R/M WA6624X SN-01 default 1:00:00\n",
    "display wlan ap all address":"AP name IP address MAC address\nAP-01 192.0.2.41 0011-2233-4455\n",
    "display wlan ap all radio":"AP name RID State Channel BW Usage TxPower Clients\nAP-01 1 Up 149 40 27 17 0\nAP-01 2 Down 36 20 0 12 0\nAP-01 3 Up 52 80 11 18 4\n",
    "display wlan ap all connection-record":"AP name IP address State Time\nAP-01 192.0.2.41 Run 12-24 10:00:00\n",
    "display wlan ap unauthenticated":"Total number of connected auto APs: 2\nAP information\nAP name APID State Model Serial ID Dev-type Work-mode\n0011-2233-4466 7 J WA6624X SN-07 Common Normal\n0011-2233-4477 8 I WA6624X SN-08 Common Normal\n",
    capture.BBSSID_COMMAND: "AP name RID bbssid\nAP-01 1 0011-2233-4488\nAP-01 2 0011-2233-4499\nAP-01 2 0011-2233-44aa\n",
}


def _large_bbssid_outputs(count):
    from test_v2_ac_resource_parser_index import resource_outputs

    outputs = resource_outputs(count)
    radios = []
    connections = ["AP name IP address State Time"]
    bbssids = ["AP name RID bbssid"]
    for index in range(count):
        name = f"AP-{index:05d}"
        connections.append(f"{name} 10.2.{index//250}.{index%250+1} Run 12-24 10:00:00")
        for radio in (1, 2, 3):
            if radio != 1:
                radios.append(f"{name} {radio} Up 149 40 27 17 0")
            bbssids.append(f"{name} {radio} 0211-2233-{3 * index + radio:04x}")
            bbssids.append(f"{name} {radio} 0211-2234-{3 * index + radio:04x}")
    outputs["display wlan ap all radio"] += "\n" + "\n".join(radios)
    outputs[capture.CONNECTION_RECORD_COMMAND] = "\n".join(connections)
    outputs[capture.BBSSID_COMMAND] = "\n".join(bbssids)
    return outputs


def test_old_switch_event_does_not_inherit_same_name_successor_mac(monkeypatch):
    from netconsole.repositories import v2_persistent_collection_tasks as tasks

    event_text = ("AP name Switch-over at Switch-over Reason Switch-over result Tunnel Down Reason\n"
                  "AP-01 01-10/15:51:27 VSRP Operation failed  Backup AC closed the backup tunnel\n")
    # The report retains an older event; this inventory describes only the later capture.
    outputs = dict(_OUTPUTS)
    outputs["display wlan ap all"] = outputs["display wlan ap all"].replace("SN-01", "SN-SUCCESSOR")
    outputs["display wlan ap all address"] = outputs["display wlan ap all address"].replace(
        "0011-2233-4455", "0011-2233-4466")
    outputs[capture.SWITCH_OVER_RECORD_COMMAND] = event_text
    payload = json.dumps(outputs).encode()
    receipt = b"original synthetic receipt"
    item = SimpleNamespace(operation="AC_FIT_AP_RESOURCES", outcome="OBSERVED", observed_at_ns=123)
    original_capture = capture.IntegerAcResourceCapture(1, 2, 3, 4, 5, "BACKUP", "192.0.2.45")
    monkeypatch.setattr(tasks, "read_exact_persisted_task_raw_evidence", lambda *_: (item, payload, receipt))
    monkeypatch.setattr(raw, "verify_ac_resource_readback", lambda *_: None)
    monkeypatch.setattr(raw, "_native_capture_from_receipt", lambda *_: original_capture)
    report, returned_item, returned_payload = raw.read_ac_switch_over_report(None, 6, 7, "a" * 64)
    assert returned_item is item and returned_payload == payload
    assert json.loads(returned_payload)[capture.SWITCH_OVER_RECORD_COMMAND] == event_text
    assert (report["task_id"], report["session_id"], report["raw_receipt_sha256"]) == (6, 7, "a" * 64)
    assert (report["ac_id"], report["address_id"], report["role"], report["captured_address"]) == (
        4, 5, "BACKUP", "192.0.2.45")
    assert report["status"] == "observed"
    assert report["records"] == [{
        "reported_ap_name": "AP-01", "ap_mac": None, "device_time": "01-10/15:51:27",
        "reason": "VSRP", "result": "Operation failed", "tunnel_down_reason": "Backup AC closed the backup tunnel",
    }]


@pytest.mark.parametrize("variant,command_sent,status", [
    ("supported", True, "observed"),
    ("other_address", False, "not_captured"),
    ("wrong_model", False, "not_captured"),
    ("wrong_release", False, "not_captured"),
    ("rejected", True, "rejected"),
    ("timeout", True, "not_captured"),
    ("failed", True, "not_captured"),
    ("oversized", True, "not_captured"),
    ("empty", True, "unparseable"),
    ("malformed", True, "unparseable"),
    ("partial", True, "partial"),
    ("invalid_calendar_day", True, "unparseable"),
    ("partial_with_leap_day", True, "partial"),
    ("ambiguous", True, "observed"),
    ("bbssid_timeout", True, "observed"),
    ("bbssid_raw_budget", True, "observed"),
    ("bbssid_facts_budget", True, "observed"),
    ("bbssid_unicode_rid", True, "observed"),
    ("bbssid_oversized_rid", True, "observed"),
])
def test_switch_over_history_uses_exact_diagnostic_and_raw(ordinary, monkeypatch, tmp_path, variant, command_sent, status):
    from netmiko.exceptions import ReadTimeout

    from netconsole.application.rail_transit.v2_machine_transfer import _verify_native_base_return_projection
    from netconsole.backend import v2_product_runtime_config_snapshot as diagnostic
    from netconsole.backend.v2_persistent_collection_admission import open_catalog_collection_scheduler
    from test_v2_config_read_runtime_origin import _upgrade_diagnostic

    f = ordinary
    site = f.site
    _upgrade_diagnostic(site, tmp_path / "diagnostic-backup")
    ac = site.register_device("Fixture AC", kind="ac")
    fingerprint = capture.fit_ap_serial_fingerprint("SN-01")
    archived_identity = {fingerprint: (23, 1, 1)}
    monkeypatch.setattr(raw, "_read_fit_ap_archive_scope", lambda *_: archived_identity)
    address = site.register_management_address(ac, "BACKUP", "192.0.2.45")
    diagnostic_address = "192.0.2.46" if variant == "other_address" else "192.0.2.45"
    diagnostic_address_id = (site.register_management_address(ac, "PRIMARY", diagnostic_address)
                             if variant == "other_address" else address)
    for module in (raw, fixed):
        monkeypatch.setattr(module, "pin_persistent_windows_root", admission_module.pin_persistent_windows_root)
        monkeypatch.setattr(module, "_reserve_persistent_v2_collector", admission_module._reserve_persistent_v2_collector)
    for module in (capture, raw, diagnostic):
        monkeypatch.setattr(module, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    for module in (raw, diagnostic):
        publish = module._publish_approved_empty_pair
        monkeypatch.setattr(module, "_publish_approved_empty_pair", lambda *a, _publish=publish, **kw: _publish(
            *a, **kw, write_and_flush=lambda path, data: path.write_bytes(data),
        ))

    model = "WX3820X" if variant != "wrong_model" else "WX5820X"
    release = "1210P01" if variant != "wrong_release" else "1211P01"
    def diagnostic_command(command, **_):
        if command == "display version":
            return f"H3C Comware Software, Version 9.1.070, Release {release}\nH3C {model} uptime is 1 week\n"
        return f"{command} completed"

    monkeypatch.setattr(diagnostic, "_open_direct", lambda *_a, **_kw: (
        SimpleNamespace(host=diagnostic_address, send_command_timing=diagnostic_command), object(),
    ))
    monkeypatch.setattr(diagnostic, "_close_owned", lambda *_: None)
    budget = ResourceBudget()
    def sample():
        return ResourceSample(budget.disk_soft_bytes + 1)

    diagnostic_owner = diagnostic.ProductRuntimeConfigSnapshotCoordinator(
        f.runtime, "DEVICE_DIAGNOSTIC", budget=budget, sample=sample,
    )
    token = "d" * 32
    selected = diagnostic_owner.prepare(ac, diagnostic_address_id, token)
    diagnostic_owner.provide(token, selected, 22, "fixture", "synthetic")
    with open_catalog_collection_scheduler() as scheduler:
        result = diagnostic_owner.run_scheduled(scheduler, ac, diagnostic_address_id, token, lambda: True)
    assert result["outcome"] == "OBSERVED"

    device_time = "02-29/15:51:27" if variant == "partial_with_leap_day" else "01-10/15:51:27"
    output = ("<AC>display wlan ap statistics switch-over-record\r\n"
              "AP name     Switch-over at   Switch-over Reason  Switch-over result   Tunnel Down Reason\r\n"
              f"AP-01       {device_time}\u00a0VSRP                Operation failed     Backup AC closed the backup tunnel\r\n<AC>\r\n")
    if variant == "rejected":
        output = "% Unrecognized command found at '^' position."
    elif variant == "malformed":
        output = output.replace("01-10/15:51:27", "01-10/15:")
    elif variant == "partial":
        output = output.replace("\r\n<AC>", "\r\nAP-02     01-10/15:\r\n<AC>")
    elif variant == "invalid_calendar_day":
        output = output.replace(device_time, "02-30/15:51:27")
    elif variant == "partial_with_leap_day":
        invalid_row = "AP-02       04-31/15:51:28 VSRP                Operation failed     No reason\r\n"
        output = output.replace("\r\n<AC>", "\r\n" + invalid_row + "<AC>")
    elif variant == "empty":
        output = "<AC>display wlan ap statistics switch-over-record\r\n<AC>\r\n"
    fixture_outputs = dict(_OUTPUTS)
    if variant == "bbssid_raw_budget":
        without_bbssid = {command: text for command, text in fixture_outputs.items() if command != capture.BBSSID_COMMAND}
        without_bbssid[capture.SWITCH_OVER_RECORD_COMMAND] = output
        without_bbssid[capture.BBSSID_COMMAND] = ""
        room = capture._MAX_RAW_BYTES - len(capture._raw_payload(without_bbssid))
        fixture_outputs[capture.BBSSID_COMMAND] = "x" * room
    elif variant == "bbssid_facts_budget":
        fixture_outputs = _large_bbssid_outputs(3072)
        output = output.replace("AP-01", "AP-00000")
    elif variant in {"bbssid_unicode_rid", "bbssid_oversized_rid"}:
        rid = "\u00b2" if variant == "bbssid_unicode_rid" else "9" * 4301
        fixture_outputs[capture.BBSSID_COMMAND] = fixture_outputs[capture.BBSSID_COMMAND].replace(
            "AP name RID bbssid\n", f"AP name RID bbssid\nAP-01 {rid} 0011-2233-44bb\n",
        )

    calls = []
    def ac_command(command, **_):
        calls.append(command)
        if command == capture.SWITCH_OVER_RECORD_COMMAND:
            if variant == "timeout":
                raise ReadTimeout("synthetic optional timeout")
            if variant == "failed":
                raise OSError("synthetic optional read failure")
            if variant == "oversized":
                return "x" * (capture._MAX_RAW_BYTES + 1)
            return output
        if command == capture.BBSSID_COMMAND and variant == "bbssid_timeout":
            raise ReadTimeout("synthetic optional BBSSID timeout")
        response = fixture_outputs[command]
        if variant == "ambiguous" and command == "display wlan ap all address":
            return response + "AP-01 192.0.2.142 0011-2233-4477\n"
        return response

    @contextmanager
    def session(*_args, **_kwargs):
        yield SimpleNamespace(host="192.0.2.45", send_command_timing=ac_command)
        calls.append("closed")

    monkeypatch.setattr(fixed, "open_native_ac_resource_ssh_session", session)
    @contextmanager
    def live_scope(*_args, **_kwargs):
        view = _ReadOnlySite(site.directory, site.site_id, Event(), domains=("static",))
        try:
            yield view
        finally:
            view.closed.set()

    monkeypatch.setattr(product, "open_pinned_live_static_catalog_scope", live_scope)
    owner = ProductRuntimeAcResourceCoordinator(f.runtime, "AC_FIT_AP_RESOURCES", budget=budget, sample=sample)
    dispatch = "c" * 32
    owner.provide(dispatch, owner.prepare(ac, address, dispatch), 22, "fixture", "synthetic")
    query = {"site_id": str(site.site_id), "requested_launch_id": f.launch}
    headers = {DESKTOP_SESSION_HEADER: "b" * 32}
    with product.open_v2_persistent_catalog(f.runtime.enrollment, session_token="b" * 32, launch_id=f.launch,
        live_static_enrollment=f.runtime.live_static_enrollment, runtime_admission=f.runtime,
        runtime_finite_owners={"AC_FIT_AP_RESOURCES": owner}) as app, TestClient(app) as client:
        path = "/api/v2/integer/catalog/ac-fit-ap-resources"
        collected = client.post(path + "/collect", params=query | {"ac_id": str(ac), "address_id": str(address)},
                                headers=headers | {"x-netconsole-ac-resource-request": dispatch})
        assert collected.status_code == 200 and collected.json()["status"] == "observed", collected.text
        expected_commands = list(capture.AC_RESOURCE_CAPTURE_COMMANDS[:-1])
        if command_sent:
            expected_commands.append(capture.SWITCH_OVER_RECORD_COMMAND)
        if variant not in {"timeout", "failed"}:
            expected_commands.append(capture.BBSSID_COMMAND)
        assert calls == [*expected_commands, "closed"]
        outcome = collected.json()
        proof = owner.read_collection_evidence(int(outcome["task_id"]))
        raw_params = query | {"session_id": str(outcome["session_id"]), "receipt_sha256": outcome["raw_receipt_sha256"]}
        original = client.get(f"/api/v2/integer/tasks/history/{outcome['task_id']}/raw", params=raw_params, headers=headers)
        assert original.status_code == 200 and original.content == proof.payload
        outputs = json.loads(original.content)
        assert outputs.get(capture.SWITCH_OVER_RECORD_COMMAND) == (output if status != "not_captured" else None)
        assert capture.read_capture_fit_ap_identities(outputs) == {fingerprint: 23}
        if variant in {"bbssid_timeout", "bbssid_raw_budget", "timeout", "failed"}:
            assert capture.BBSSID_COMMAND not in outputs
        else:
            assert outputs[capture.BBSSID_COMMAND] == fixture_outputs[capture.BBSSID_COMMAND]
        report_params = raw_params | {"task_id": str(outcome["task_id"])}
        response = client.get(path + "/switch-over-report", params=report_params, headers=headers)
        assert response.status_code == 200, response.text
        report = response.json()
        assert (report["status"], report["captured_address"], report["role"]) == (status, "192.0.2.45", "BACKUP")
        assert client.get(path + "/switch-over-report", params=report_params | {"receipt_sha256": "0" * 64},
                          headers=headers).status_code == 404
        ap_name = "AP-00000" if variant == "bbssid_facts_budget" else "AP-01"
        expected = [{"reported_ap_name": ap_name, "ap_mac": None,
                     "device_time": device_time, "reason": "VSRP", "result": "Operation failed",
                     "tunnel_down_reason": "Backup AC closed the backup tunnel"}] if status in {"observed", "partial"} else []
        assert report["records"] == expected
        if variant == "bbssid_facts_budget":
            from netconsole.repositories.v2_persistent_fit_ap_resources import _resources_json

            current = client.get(path, params=query | {"ac_id": str(ac), "address_id": str(address)}, headers=headers)
            assert current.status_code == 200 and current.json()["total_count"] == 3072, current.text
            item = current.json()["items"][0]
            assert item["connection_record_status"] == "observed"
            with closing(site._open("history")) as db:
                stored = db.execute("SELECT resources_json FROM fit_ap_resource_facts WHERE task_id=?",
                                    (int(outcome["task_id"]),)).fetchone()[0]
            stored_items = json.loads(stored)
            assert len(stored_items) == 3072 and all("bbssid_observations" not in row for row in stored_items)
            assert item == stored_items[0]
            assert _resources_json(stored_items) == stored
            inventory = capture.parse_wlan_ap_list(outputs["display wlan ap all"])
            bbssids = capture._bbssid_observations(outputs[capture.BBSSID_COMMAND], inventory)
            with pytest.raises(ValueError, match="FIT-AP resource snapshot exceeds its bounded size"):
                _resources_json([{**row, "bbssid_observations": bbssids[row["ap_name"]][1]} for row in stored_items])
        if variant in {"bbssid_unicode_rid", "bbssid_oversized_rid"}:
            current = client.get(path, params=query | {"ac_id": str(ac), "address_id": str(address)}, headers=headers)
            assert current.status_code == 200 and current.json()["total_count"] == 1, current.text
            items = current.json()["items"]
            assert items[0]["bbssid_observations"] == [
                {"radio_id": 1, "status": "observed", "reported_macs": ["001122334488"]},
                {"radio_id": 2, "status": "ambiguous", "reported_macs": ["001122334499", "0011223344aa"]},
            ]
            with closing(site._open("history")) as db:
                stored = db.execute("SELECT resources_json FROM fit_ap_resource_facts WHERE task_id=?",
                                    (int(outcome["task_id"]),)).fetchone()[0]
            assert json.loads(stored) == items
        item = proof.item
        fact = {"operation": item.operation, "device_local_id": ac, "observed_at_ns": item.observed_at_ns,
                "items": list(capture._resource_rows(outputs, ac, item.observed_at_ns))}
        assert _verify_native_base_return_projection(fact, original.content, site_id=site.site_id,
            source_id=item.source_id, generation_id=item.generation_id, required=True)


def test_ordinary_ac_resources_raw_first_exact_current_and_cancel(ordinary,enrolled_fit_ap,monkeypatch):
    from netmiko.exceptions import ReadTimeout

    f=ordinary;site,old,*_=enrolled_fit_ap
    ac=old.request.ac_id
    backup=site.register_management_address(ac,"BACKUP","192.0.2.45")
    monkeypatch.setattr(raw,"pin_persistent_windows_root",admission_module.pin_persistent_windows_root)
    monkeypatch.setattr(raw,"_reserve_persistent_v2_collector",admission_module._reserve_persistent_v2_collector)
    monkeypatch.setattr(fixed,"pin_persistent_windows_root",admission_module.pin_persistent_windows_root)
    monkeypatch.setattr(fixed,"_reserve_persistent_v2_collector",admission_module._reserve_persistent_v2_collector)
    monkeypatch.setattr(raw,"runtime_mode",lambda:RuntimeMode.DESKTOP)
    monkeypatch.setattr(capture,"runtime_mode",lambda:RuntimeMode.DESKTOP)
    original=raw._publish_approved_empty_pair
    monkeypatch.setattr(raw,"_publish_approved_empty_pair",lambda *a,**kw:original(*a,**kw,write_and_flush=lambda p,b:p.write_bytes(b)))
    @contextmanager
    def external(*args):
        pytest.fail("ordinary AC resource must not open independently staged per-operation grant")
        yield
    monkeypatch.setattr(fixed,"_hold_native_grant",external)
    calls=[]; reject=False; override=None; timeout_connection_record=False
    class Host:
        host="192.0.2.45"
        def send_command_timing(self,command,**kw):
            calls.append(command)
            if timeout_connection_record and command == capture.CONNECTION_RECORD_COMMAND:
                raise ReadTimeout("synthetic connection-record timeout")
            return "% Unrecognized command" if reject else (override or _OUTPUTS)[command]
    host=Host()
    @contextmanager
    def session(slot,*,credential_provider,**kw):
        assert credential_provider(slot).slot==slot
        yield host
        calls.append("closed")
    monkeypatch.setattr(fixed,"open_native_ac_resource_ssh_session",session)
    budget=ResourceBudget()
    owner=ProductRuntimeAcResourceCoordinator(f.runtime,"AC_FIT_AP_RESOURCES",budget=budget,
        sample=lambda:ResourceSample(budget.disk_soft_bytes+1))
    output=StringIO()
    def private(message):
        assert runtime_finite_private_command(message,coordinators={"AC_FIT_AP_RESOURCES":owner},
            site_id=site.site_id,launch_id=f.launch,running=lambda:True,output=output)
        assert message=={}
        return json.loads(output.getvalue().splitlines()[-1])
    def prepare(token,target=backup):
        return private({"command":"prepare-runtime-collection","operation":"ac-fit-ap-resources",
            "request_id":token,"site_id":str(site.site_id),"launch_id":f.launch,
            "device_id":str(ac),"address_id":str(target)})
    assert prepare("a"*32,f.other_address)["status"]=="failed"
    state=prepare("b"*32)
    assert state["status"] == "prepared", state
    assert state["scope"]["role"] == "BACKUP"
    scope=state["scope"]
    assert not calls
    assert private({"command":"provide-ac-fit-ap-resources-credential","request_id":"b"*32,
        "scope":scope,"port":22,"username":"fixture","password":"synthetic"})["status"]=="accepted"
    assert "synthetic" not in output.getvalue()
    @contextmanager
    def live_scope(enrollment, **kwargs):
        view=_ReadOnlySite(site.directory,site.site_id,Event(),domains=("static",))
        try:
            yield view
        finally:
            view.closed.set()
    monkeypatch.setattr(product,"open_pinned_live_static_catalog_scope",live_scope)
    with f.runtime.hold_site() as (native_site, _, __):
        qualify_runtime_ac_resource(native_site)
    scope={"site_id":str(site.site_id),"launch_id":f.launch}
    query={"site_id":str(site.site_id),"requested_launch_id":f.launch}
    with product.open_v2_persistent_catalog(f.runtime.enrollment,session_token="b"*32,launch_id=f.launch,
        live_static_enrollment=f.runtime.live_static_enrollment,runtime_admission=f.runtime,
        runtime_finite_owners={"AC_FIT_AP_RESOURCES":owner}) as app:
        path="/api/v2/integer/catalog/ac-fit-ap-resources"
        params={"site_id":str(site.site_id),"requested_launch_id":f.launch,"ac_id":str(ac),"address_id":str(backup)}
        headers={DESKTOP_SESSION_HEADER:"b"*32}
        with TestClient(app) as client:
            status=client.get("/api/v2/integer/unattended/status",params=scope,headers=headers).json()
            assert status["owners"]["ac_fit_ap_resources"]["configured"] is True
            assert client.post(path+"/collect",params=params,headers=headers).status_code==403
            result=client.post(path+"/collect",params=params,headers={**headers,"x-netconsole-ac-resource-request":"b"*32})
            assert result.status_code==200,result.text
            assert result.json()["status"]=="observed" and result.json()["count"]==1
            proof=owner.read_collection_evidence(int(result.json()["task_id"]))
            assert json.loads(proof.payload)==_OUTPUTS and proof.task.state=="COMPLETED"
            recovered_scope = {"site_id": params["site_id"], "launch_id": f.launch,
                               "ac_id": str(ac), "address_id": str(backup)}

            def recover(dispatch, expected):
                response = client.post(path + "/collect/recover", params=params,
                                       headers=headers | {"x-netconsole-ac-resource-request": dispatch})
                assert response.status_code == 200, response.text
                assert response.headers["cache-control"] == "no-store"
                assert response.json() == recovered_scope | {"status": expected}

            recover("b" * 32, "drained")
            exact_headers = headers | {"x-netconsole-ac-resource-request": "b" * 32}
            assert client.post(path + "/collect/recover", params=params | {"address_id": str(f.other_address)},
                               headers=exact_headers).status_code == 403
            assert client.post(path + "/collect/recover", params=params | {"requested_launch_id": "e" * 32},
                               headers=exact_headers).status_code == 409
            assert client.post(path + "/collect/recover", params=params,
                               headers=headers | {"x-netconsole-ac-resource-request": "9" * 32}).status_code == 403
            task_id=str(result.json()["task_id"])
            child_evidence = owner.read_parent_child(int(task_id), proof.task.session_id)
            assert (child_evidence.task_id, child_evidence.session_id, child_evidence.operation,
                    child_evidence.device_id, child_evidence.address_id, child_evidence.outcome) == (
                proof.task.task_id, proof.task.session_id, "AC_FIT_AP_RESOURCES", ac, backup, "OBSERVED",
            )
            assert {item["kind"] for item in child_evidence.receipt_refs} == {"raw_payload", "raw_receipt"}
            retained = owner._prepared.copy()
            owner._prepared.clear()
            try:
                assert owner.read_parent_child(int(task_id), proof.task.session_id) == child_evidence
            finally:
                owner._prepared.update(retained)
            with closing(site._open("history",writable=True)) as db,db:
                original_fact=db.execute("SELECT resources_json FROM fit_ap_resource_facts WHERE task_id=?",
                    (int(task_id),)).fetchone()[0]
                db.execute("UPDATE fit_ap_resource_facts SET resources_json='[]' WHERE task_id=?",(int(task_id),))
            recover("b" * 32, "unconfirmed")
            owner._prepared.clear()
            try:
                with pytest.raises(ValueError,match="committed Fact differs from exact Raw projection"):
                    owner.read_parent_child(int(task_id),proof.task.session_id)
            finally:
                with closing(site._open("history",writable=True)) as db,db:
                    db.execute("UPDATE fit_ap_resource_facts SET resources_json=? WHERE task_id=?",
                        (original_fact,int(task_id)))
                owner._prepared.update(retained)
            with closing(site._open("tasks",writable=True)) as db,db:
                db.execute("UPDATE collection_admissions SET raw_receipt_sha256=NULL,raw_file_id=NULL,"
                    "receipt_file_id=NULL,raw_locator=NULL WHERE task_id=?",
                    (int(task_id),))
            with closing(site._open("history",writable=True)) as db,db:
                db.execute("UPDATE collection_history_index SET raw_receipt_sha256=NULL,raw_file_id=NULL,"
                    "receipt_file_id=NULL,raw_locator=NULL WHERE task_id=?",
                    (int(task_id),))
            owner._prepared.clear()
            try:
                with pytest.raises(PermissionError,match="no committed Raw receipt"):
                    owner.read_parent_child(int(task_id),proof.task.session_id)
            finally:
                with closing(site._open("tasks",writable=True)) as db,db:
                    db.execute("UPDATE collection_admissions SET raw_receipt_sha256=?,raw_file_id=?,"
                        "receipt_file_id=?,raw_locator=? WHERE task_id=?",
                        (proof.item.raw_receipt_sha256,proof.item.raw_file_id,proof.item.receipt_file_id,
                         proof.item.raw_locator,int(task_id)))
                with closing(site._open("history",writable=True)) as db,db:
                    db.execute("UPDATE collection_history_index SET raw_receipt_sha256=?,raw_file_id=?,"
                        "receipt_file_id=?,raw_locator=? WHERE task_id=?",
                        (proof.item.raw_receipt_sha256,proof.item.raw_file_id,proof.item.receipt_file_id,
                         proof.item.raw_locator,int(task_id)))
                owner._prepared.update(retained)
            snapshot=client.get("/api/v2/integer/unattended/tasks",params=scope,headers=headers).json()
            run=snapshot["other_runs"][0]
            assert run["owner"]=="ac_fit_ap_resources" and run["identity_origin"]=="HOST_BOUND_SESSION"
            assert run["tasks"][0]["operation"]=="AC_FIT_AP_RESOURCES" and str(run["tasks"][0]["task_id"])==task_id
            exact=client.get(f"/api/v2/integer/collection-tasks/{task_id}",params=query,headers=headers)
            assert exact.status_code==200 and exact.json()["state"]=="COMPLETED"
            history=client.get("/api/v2/integer/collection-history",params={**query,"operation":"AC_FIT_AP_RESOURCES",
                "device_id":str(ac),"address_id":str(backup)},headers=headers)
            assert history.status_code==200 and str(history.json()["items"][0]["task_id"])==task_id
            response=client.get(f"/api/v2/integer/collection-history/{task_id}/raw",params=query,headers=headers)
            assert response.status_code==200 and json.loads(response.content)==_OUTPUTS
            report_scope = query | {"task_id": task_id, "session_id": str(proof.item.session_id),
                                    "receipt_sha256": proof.item.raw_receipt_sha256}
            report = client.get(path + "/switch-over-report", params=report_scope, headers=headers)
            assert report.status_code == 200, report.text
            assert report.json()["status"] == "not_captured"
            assert report.json()["records"] == []
            assert report.json()["captured_address"] == "192.0.2.45"
            from hashlib import sha256
            receipt_path=(site.directory/"raw"/proof.item.raw_locator).with_suffix(".receipt")
            original_receipt=receipt_path.read_bytes()
            changed_receipt=json.loads(original_receipt)
            assert "capture" in changed_receipt, original_receipt
            changed_receipt["capture"]["ac_id"]+=1
            changed_receipt=json.dumps(changed_receipt,sort_keys=True,separators=(",",":")).encode("ascii")
            changed_digest=sha256(changed_receipt).hexdigest()
            receipt_path.write_bytes(changed_receipt)
            with closing(site._open("tasks",writable=True)) as db,db:
                db.execute("UPDATE collection_admissions SET raw_receipt_sha256=? WHERE task_id=?",
                    (changed_digest,int(task_id)))
            with closing(site._open("history",writable=True)) as db,db:
                db.execute("UPDATE collection_history_index SET raw_receipt_sha256=? WHERE task_id=?",
                    (changed_digest,int(task_id)))
            assert client.get(path,params=params,headers=headers).status_code==503
            try:
                with f.runtime.hold_site() as (read_site,_,__):
                    with pytest.raises(ValueError,match="native AC resource Raw receipt differs"):
                        collection_tasks.read_collection_raw_evidence(read_site,int(task_id))
            finally:
                receipt_path.write_bytes(original_receipt)
                with closing(site._open("tasks",writable=True)) as db,db:
                    db.execute("UPDATE collection_admissions SET raw_receipt_sha256=? WHERE task_id=?",
                        (proof.item.raw_receipt_sha256,int(task_id)))
                with closing(site._open("history",writable=True)) as db,db:
                    db.execute("UPDATE collection_history_index SET raw_receipt_sha256=? WHERE task_id=?",
                        (proof.item.raw_receipt_sha256,int(task_id)))
            current=client.get(path,params=params,headers=headers).json()
            assert current["items"][0]["bbssid_observations"] == [
                {"radio_id": 1, "status": "observed", "reported_macs": ["001122334488"]},
                {"radio_id": 2, "status": "ambiguous", "reported_macs": ["001122334499", "0011223344aa"]},
            ]
            assert "rid2_bbssid" not in current["items"][0]
            assert json.loads(original_fact) == current["items"]
            assert current["reported_states"]=={"running":1,"offline":0,"other_known":0,"unknown":0}
            assert current["group_names"]==["default"] and current["filtered_total_count"]==current["total_count"]==1
            grouped=client.get(path,params=params|{"group_name":"default"},headers=headers)
            assert grouped.status_code==200 and grouped.json()["items"]==current["items"]
            assert grouped.json()["total_count"]==1 and grouped.json()["filtered_total_count"]==1
            missing_group=client.get(path,params=params|{"group_name":"not-reported"},headers=headers)
            assert missing_group.status_code==200 and missing_group.json()["items"]==[]
            assert missing_group.json()["total_count"]==1 and missing_group.json()["filtered_total_count"]==0
            assert client.get(path,params=params|{"group_name":"default","ungrouped":"true"},headers=headers).status_code==400
            unauth_params=params|{"role":"BACKUP","address":"192.0.2.45",
                **{key:str(current[key]) for key in ("source_id","generation_id","observed_at_ns","evidence")}}
            unauth_path=path+"/unauthenticated"
            with closing(site._open("static",writable=True)) as db,db:
                db.execute("UPDATE management_addresses SET role='PRIMARY' WHERE address_id=?",(backup,))
            try:
                migrated_role=client.get(path,params=params,headers=headers)
                assert migrated_role.status_code==200,migrated_role.text
                migrated_unauth=client.get(unauth_path,params=unauth_params|{"role":"PRIMARY"},headers=headers)
                assert migrated_unauth.status_code==200,migrated_unauth.text
                assert [row["ap_name"] for row in migrated_unauth.json()["items"]]==[
                    "0011-2233-4466","0011-2233-4477"]
            finally:
                with closing(site._open("static",writable=True)) as db,db:
                    db.execute("UPDATE management_addresses SET role='BACKUP' WHERE address_id=?",(backup,))
            assert client.get(unauth_path,params=unauth_params).status_code==401
            report=client.get(unauth_path,params={**unauth_params,"limit":1},headers=headers)
            assert report.status_code==200,report.text
            body=report.json()
            assert body["status"]=="observed" and body["total_count"]==2 and body["next_offset"]==1
            second_unauth=client.get(unauth_path,params={**unauth_params,"limit":1,"offset":1},headers=headers).json()
            assert second_unauth["items"][0]["ap_name"]=="0011-2233-4477" and second_unauth["total_count"]==2 and second_unauth["next_offset"] is None
            assert body["items"][0]["ap_name"]=="0011-2233-4466"
            assert current["total_count"]==1 and current["items"][0]["ap_name"]=="AP-01"
            assert client.get(unauth_path,params={**unauth_params,"role":"PRIMARY"},headers=headers).status_code==409
            assert client.get(unauth_path,params={**unauth_params,"evidence":"0"*64},headers=headers).status_code==409
            assert client.get(unauth_path,params={**unauth_params,"offset":2},headers=headers).status_code==409
            # New coordinator has no mounted prior owner or transient proof.
            cold=ProductRuntimeAcResourceCoordinator(f.runtime,"AC_FIT_AP_RESOURCES",budget=budget,
                sample=lambda:ResourceSample(budget.disk_soft_bytes+1))
            cold_report=cold.read_unauthenticated(ac_id=ac,address_id=backup,role="BACKUP",address="192.0.2.45",
                source_id=int(current["source_id"]),generation_id=int(current["generation_id"]),
                observed_at_ns=int(current["observed_at_ns"]),evidence=current["evidence"])
            assert cold_report["items"]==body["items"]+second_unauth["items"]
            with closing(site._open("tasks",writable=True)) as db,db:
                db.execute("UPDATE collection_admissions SET raw_receipt_sha256=? WHERE task_id=?",("0"*64,int(task_id)))
            try:
                assert client.get(path,params=params,headers=headers).status_code==503
                assert client.get(unauth_path,params=unauth_params,headers=headers).status_code in (409,503)
            finally:
                with closing(site._open("tasks",writable=True)) as db,db:
                    db.execute("UPDATE collection_admissions SET raw_receipt_sha256=? WHERE task_id=?",(proof.item.raw_receipt_sha256,int(task_id)))
            raw_path=site.directory/"raw"/proof.item.raw_locator
            raw_path.write_bytes(b"modified synthetic Raw")
            try:
                recover("b" * 32, "unconfirmed")
                assert client.get(path,params=params,headers=headers).status_code==503
                assert client.get(unauth_path,params=unauth_params,headers=headers).status_code in (409,503)
            finally:
                raw_path.write_bytes(proof.payload)
            recover("b" * 32, "drained")
            # Canonical, parseable but incorrect Current is not a completed
            # observation even if its Raw digest/count remain unchanged.
            with closing(site._open("dynamic",writable=True)) as db,db:
                original_current=db.execute("SELECT resources_json FROM fit_ap_resource_current WHERE ac_id=? AND address_id=?",(ac,backup)).fetchone()[0]
                wrong=json.loads(original_current);wrong[0]["ap_name"]="NOT-THE-OBSERVED-AP"
                db.execute("UPDATE fit_ap_resource_current SET resources_json=? WHERE ac_id=? AND address_id=?",
                    (json.dumps(wrong,ensure_ascii=True,sort_keys=True,separators=(",",":")),ac,backup))
            try:
                assert client.get(path,params=params,headers=headers).status_code==503
            finally:
                with closing(site._open("dynamic",writable=True)) as db,db:
                    db.execute("UPDATE fit_ap_resource_current SET resources_json=? WHERE ac_id=? AND address_id=?",
                        (original_current,ac,backup))
            # An independently registered peer is not evidence that this
            # exact native observation was collected by that peer.
            peer = old.request.controller
            with closing(site._open("dynamic",writable=True)) as db,db:
                db.execute("UPDATE fit_ap_resource_current SET source_id=?,generation_id=? WHERE ac_id=? AND address_id=?",
                    (peer.source_id,peer.generation_id,ac,backup))
            try:
                forged=client.get(path,params=params,headers=headers)
                assert forged.status_code==503,forged.text
                # An unindexed legacy peer Current remains on its existing
                # read contract. It has no exact native History claim to
                # conflict with the source identity.
                with closing(site._open("dynamic",writable=True)) as db,db:
                    db.execute("UPDATE fit_ap_resource_current SET observed_at_ns=? WHERE ac_id=? AND address_id=?",
                        (int(current["observed_at_ns"])+1,ac,backup))
                legacy=client.get(path,params=params,headers=headers)
                assert legacy.status_code==200 and legacy.json()["source_id"]==peer.source_id,legacy.text
            finally:
                with closing(site._open("dynamic",writable=True)) as db,db:
                    db.execute("UPDATE fit_ap_resource_current SET source_id=?,generation_id=?,observed_at_ns=? WHERE ac_id=? AND address_id=?",
                        (int(current["source_id"]),int(current["generation_id"]),int(current["observed_at_ns"]),ac,backup))
            assert client.get(unauth_path,params={**unauth_params,"limit":1},headers=headers).json()==body
            from openpyxl import load_workbook
            from io import BytesIO
            export_query=params|{"role":"BACKUP","address":"192.0.2.45",
                **{key:str(current[key]) for key in ("source_id","generation_id","observed_at_ns","evidence")}}
            exported=client.get(path+"/export",params=export_query,headers=headers)
            assert exported.status_code==200,exported.text[:100]
            workbook=load_workbook(BytesIO(exported.content),read_only=True)
            headings,data=list(workbook["AC采集资源快照"].values)
            assert data[0]=="AP-01" and data[2]=="192.0.2.41"
            report_row=dict(zip(headings,data,strict=True))
            assert report_row["报告 AP 型号"]=="WA6624X"
            assert report_row["报告序列号"]=="SN-01"
            assert report_row["报告 AP 分组"]=="default"
            assert report_row["报告 AP 状态"]=="R/M"
            assert report_row["连接记录证据状态"]=="observed"
            assert report_row["逐 AP 连接记录匹配"] is True
            assert report_row["连接记录状态"]=="Run"
            assert report_row["连接记录 IP"]=="192.0.2.41"
            assert report_row["设备建链时间"]=="12-24 10:00:00"
            assert report_row["解析建链时间"]
            for rid,fields in ((1,("Up","149","40","27","17","0")),(2,("Down","36","20","0","12","0")),(3,("Up","52","80","11","18","4"))):
                assert tuple(report_row[f"Radio {rid} {label}"] for label in ("状态","信道","带宽","利用率","发送功率","客户端数"))==fields
            note=dict(workbook["导出说明"].values)
            assert note["采集管理地址"]=="192.0.2.45" and note["地址角色"]=="BACKUP"
            assert note["本次 Current 观测证据"]==current["evidence"]
            from datetime import datetime,timezone
            seconds,nanos=divmod(int(current["observed_at_ns"]),1_000_000_000)
            assert note["采集时间（UTC）"]==f"{datetime.fromtimestamp(seconds,timezone.utc).strftime('%Y-%m-%dT%H:%M:%S')}.{nanos:09d}Z"
            assert note["采集时间（Unix ns）"]==current["observed_at_ns"]
            workbook.close()
            assert client.get(path+"/export",params=export_query|{"evidence":"0"*64},headers=headers).status_code==409
            assert client.get(path+"/export",params=export_query|{"role":"PRIMARY"},headers=headers).status_code==409
            assert client.get(path,params=params,headers=headers).json()["items"][0]["ap_name"]=="AP-01"
            assert calls==[*capture.AC_RESOURCE_CAPTURE_COMMANDS,"closed"]
            reject=True
            second=prepare("c"*32)
            assert second["status"]=="prepared"
            assert private({"command":"provide-ac-fit-ap-resources-credential","request_id":"c"*32,
                "scope":second["scope"],"port":22,"username":"fixture","password":"synthetic"})["status"]=="accepted"
            raw_only=client.post(path+"/collect",params=params,headers={**headers,"x-netconsole-ac-resource-request":"c"*32})
            assert raw_only.status_code==200 and raw_only.json()["status"]=="raw_only",raw_only.text
            evidence=owner.read_collection_evidence(int(raw_only.json()["task_id"]))
            assert evidence.task.state=="RAW_ONLY" and all(value=="% Unrecognized command" for value in json.loads(evidence.payload).values())
            history_url = "/api/v2/integer/collection-history"
            history_scope = query | {
                "operation": "AC_FIT_AP_RESOURCES", "device_id": str(ac), "address_id": str(backup), "role": "BACKUP",
            }
            latest = client.get(history_url, params=history_scope, headers=headers)
            assert latest.status_code == 200, latest.text
            assert [int(row["task_id"]) for row in latest.json()["items"]] == [evidence.task.task_id]
            exact_scope = history_scope | {"task_id": task_id, "collection_id": str(proof.task.session_id)}
            first_history = client.get(history_url, params=exact_scope, headers=headers)
            assert first_history.status_code == 200, first_history.text
            assert first_history.json()["items"] == history.json()["items"]
            assert first_history.json()["next_cursor"] is None
            first_raw = client.get(f"{history_url}/{task_id}/raw", params=query, headers=headers)
            assert first_raw.status_code == 200 and json.loads(first_raw.content) == _OUTPUTS
            assert first_raw.headers["x-netconsole-raw-receipt-sha256"] == proof.item.raw_receipt_sha256
            for mismatch in ({"collection_id": str(evidence.task.session_id)}, {"role": "PRIMARY"}):
                wrong = client.get(history_url, params=exact_scope | mismatch, headers=headers)
                assert wrong.status_code == 200 and wrong.json()["items"] == []
            cursor = {"after_observed_at_ns": str(proof.item.observed_at_ns), "after_task_id": task_id}
            assert client.get(history_url, params=exact_scope | cursor, headers=headers).status_code == 400
            assert client.get(path,params=params,headers=headers).json()["items"][0]["ap_name"]=="AP-01"
            with closing(site._open("history")) as db:
                assert db.execute("SELECT count(*) FROM fit_ap_resource_facts").fetchone()==(1,)
            view=_ReadOnlySite(site.directory,site.site_id,Event())
            previous=read_fit_ap_resource_current(view,ac_id=ac,address_id=backup)
            view.closed.set()
            reject=False
            refreshed={name:value.replace("AP-01","AP-02") for name,value in _OUTPUTS.items()}
            commit_finish=collection_tasks._commit_collection_finish
            failed_tasks=[]

            def fail_after_observed_writes(db,task_site,admission,**prepared):
                commit_finish(db,task_site,admission,**prepared)
                if admission.operation=="AC_FIT_AP_RESOURCES" and prepared["outcome"]=="OBSERVED":
                    assert calls[-1]=="closed"
                    failed_tasks.append(admission.task_id)
                    raise sqlite3.OperationalError("injected AC resource terminal write failure")

            with monkeypatch.context() as fault:
                fault.setattr(collection_tasks,"_commit_collection_finish",fail_after_observed_writes)
                for name,value in refreshed.items():
                    fault.setitem(_OUTPUTS,name,value)
                retry=prepare("0123456789abcdef"*2)
                assert retry["status"]=="prepared"
                assert private({"command":"provide-ac-fit-ap-resources-credential","request_id":"0123456789abcdef"*2,
                    "scope":retry["scope"],"port":22,"username":"fixture","password":"synthetic"})["status"]=="accepted"
                failed=client.post(path+"/collect",params=params,headers={**headers,"x-netconsole-ac-resource-request":"0123456789abcdef"*2})
                assert failed.status_code==200 and failed.json()["status"]=="raw_only",failed.text

            failed_id=int(failed.json()["task_id"])
            assert failed_tasks==[failed_id]
            retained=owner.read_collection_evidence(failed_id)
            assert json.loads(retained.payload)==refreshed
            assert retained.task.state==retained.item.outcome=="RAW_ONLY"
            assert retained.item.fact_count is None
            assert retained.item.raw_receipt_sha256==failed.json()["raw_receipt_sha256"]
            recover("0123456789abcdef" * 2, "drained")
            reopened=_ReadOnlySite(site.directory,site.site_id,Event())
            recovered=read_fit_ap_resource_current(reopened,ac_id=ac,address_id=backup)
            assert recovered==previous
            with closing(reopened._open("history")) as db:
                assert db.execute("SELECT task_id FROM fit_ap_resource_facts").fetchall()==[(int(task_id),)]
                assert db.execute("SELECT outcome,fact_count,raw_receipt_sha256 FROM collection_history_index WHERE task_id=?",
                    (failed_id,)).fetchone()==("RAW_ONLY",None,retained.item.raw_receipt_sha256)
            reject=False
            bad_outputs=[
                {**_OUTPUTS,"display wlan ap all":"AP inventory format not recognized by collector"},
                {command:"unexpected firmware output" for command in _OUTPUTS},
                {**_OUTPUTS,"display wlan ap all":"Total number of APs: 0\n"},
                {**_OUTPUTS,"display wlan ap all":"Total number of APs: 2\n"+_OUTPUTS["display wlan ap all"]},
            ]
            for dispatch,override in zip(("e"*32,"f"*32,"9"*32,"7"*32),bad_outputs,strict=True):
                candidate=prepare(dispatch)
                assert candidate["status"]=="prepared"
                assert private({"command":"provide-ac-fit-ap-resources-credential","request_id":dispatch,
                    "scope":candidate["scope"],"port":22,"username":"fixture","password":"synthetic"})["status"]=="accepted"
                result_bad=client.post(path+"/collect",params=params,headers={**headers,"x-netconsole-ac-resource-request":dispatch})
                assert result_bad.status_code==200 and result_bad.json()["status"]=="raw_only",result_bad.text
                bad_task=int(result_bad.json()["task_id"])
                witness=owner.read_collection_evidence(bad_task)
                assert witness.task.state=="RAW_ONLY" and witness.item.fact_count is None
                assert json.loads(witness.payload)==override
                assert client.get(path,params=params,headers=headers).json()==current
                with closing(site._open("history")) as db:
                    assert db.execute("SELECT count(*) FROM fit_ap_resource_facts").fetchone()==(1,)
            override={**_OUTPUTS,"display wlan ap unauthenticated":"% Unrecognized command"}
            candidate=prepare("6"*32)
            assert candidate["status"]=="prepared"
            assert private({"command":"provide-ac-fit-ap-resources-credential","request_id":"6"*32,
                "scope":candidate["scope"],"port":22,"username":"fixture","password":"synthetic"})["status"]=="accepted"
            unsupported=client.post(path+"/collect",params=params,headers={**headers,"x-netconsole-ac-resource-request":"6"*32})
            assert unsupported.status_code==200 and unsupported.json()["status"]=="observed" and unsupported.json()["count"]==1
            latest=client.get(path,params=params,headers=headers).json()
            latest_params=params|{"role":"BACKUP","address":"192.0.2.45",
                **{key:str(latest[key]) for key in ("source_id","generation_id","observed_at_ns","evidence")}}
            unavailable=client.get(unauth_path,params=latest_params,headers=headers).json()
            assert unavailable["status"]=="unknown" and unavailable["reason"]=="unsupported_or_rejected" and unavailable["total_count"] is None
            assert client.get(unauth_path,params=unauth_params,headers=headers).status_code==409
            override={
                "display wlan ap all":"Total number of APs: 0\nAP name APID State Model Serial ID Group name Online time\n",
                "display wlan ap all address":"AP name IP address MAC address\n",
                "display wlan ap all radio":"AP name RID State Channel BW Usage TxPower Clients\n",
                "display wlan ap all connection-record":"AP name IP address State Time\n",
                "display wlan ap unauthenticated":"Total number of connected auto APs: 0\n",
                capture.BBSSID_COMMAND: "AP name RID bbssid\n",
            }
            candidate=prepare("8"*32)
            assert candidate["status"]=="prepared"
            assert private({"command":"provide-ac-fit-ap-resources-credential","request_id":"8"*32,
                "scope":candidate["scope"],"port":22,"username":"fixture","password":"synthetic"})["status"]=="accepted"
            empty=client.post(path+"/collect",params=params,headers={**headers,"x-netconsole-ac-resource-request":"8"*32})
            assert empty.status_code==200 and empty.json()["status"]=="observed" and empty.json()["count"]==0,empty.text
            witness=owner.read_collection_evidence(int(empty.json()["task_id"]))
            assert witness.task.state=="COMPLETED" and json.loads(witness.payload)==override
            empty_current=client.get(path,params=params,headers=headers).json()
            assert empty_current["items"]==[] and empty_current["reported_states"]=={"running":0,"offline":0,"other_known":0,"unknown":0}
            empty_params=params|{"role":"BACKUP","address":"192.0.2.45",
                **{key:str(empty_current[key]) for key in ("source_id","generation_id","observed_at_ns","evidence")}}
            empty_report=client.get(unauth_path,params=empty_params,headers=headers).json()
            assert empty_report["status"]=="observed" and empty_report["total_count"]==0 and empty_report["items"]==[]
            override = None
            timeout_connection_record = True
            calls.clear()
            timeout_request = "1a" * 16
            candidate = prepare(timeout_request)
            assert candidate["status"] == "prepared"
            assert private({"command":"provide-ac-fit-ap-resources-credential", "request_id":timeout_request,
                "scope":candidate["scope"], "port":22, "username":"fixture", "password":"synthetic"})["status"] == "accepted"
            partial = client.post(path+"/collect", params=params, headers={**headers,"x-netconsole-ac-resource-request":timeout_request})
            assert partial.status_code == 200 and partial.json()["status"] == "observed" and partial.json()["count"] == 1, partial.text
            assert calls == [*capture.FIT_AP_RESOURCE_COMMANDS, capture.CONNECTION_RECORD_COMMAND, "closed"]
            partial_task = int(partial.json()["task_id"])
            partial_proof = owner.read_collection_evidence(partial_task)
            assert partial_proof.task.state == "COMPLETED" and partial_proof.item.fact_count == 1
            assert json.loads(partial_proof.payload) == {command: _OUTPUTS[command] for command in capture.FIT_AP_RESOURCE_COMMANDS}
            assert owner.read_parent_child(partial_task, partial_proof.task.session_id).outcome == "OBSERVED"
            partial_current = client.get(path, params=params, headers=headers).json()
            assert partial_current["items"][0]["ap_name"] == "AP-01"
            assert not any(key.startswith("connection_") for key in partial_current["items"][0])
            partial_params = params | {"role":"BACKUP", "address":"192.0.2.45",
                **{key:str(partial_current[key]) for key in ("source_id","generation_id","observed_at_ns","evidence")}}
            partial_report = client.get(unauth_path, params=partial_params, headers=headers).json()
            assert partial_report["status"] == "unknown" and partial_report["reason"] == "not_captured"
            # Previously published V2 records saved the parser's actual
            # processing timestamp. Do not rewrite it and do not treat it as
            # another device observation. Verify all Raw-derived fields.
            with closing(site._open("history",writable=True)) as db,db:
                prior=json.loads(db.execute("SELECT resources_json FROM fit_ap_resource_facts WHERE task_id=?",(result.json()["task_id"],)).fetchone()[0])
                prior[0]["updated_at"]="2040-01-01T00:00:00+00:00"
                old_encoded=json.dumps(prior,ensure_ascii=True,sort_keys=True,separators=(",",":"),allow_nan=False)
                db.execute("UPDATE fit_ap_resource_facts SET resources_json=? WHERE task_id=?",(old_encoded,result.json()["task_id"]))
            retained=owner.read_collection_evidence(int(result.json()["task_id"]))
            assert retained.payload==proof.payload
            with closing(site._open("history")) as db:
                assert db.execute("SELECT resources_json FROM fit_ap_resource_facts WHERE task_id=?",(result.json()["task_id"],)).fetchone()==(old_encoded,)
            with closing(site._open("history",writable=True)) as db,db:
                prior[0]["ap_name"]="UNEXPECTED"
                db.execute("UPDATE fit_ap_resource_facts SET resources_json=? WHERE task_id=?",
                    (json.dumps(prior,ensure_ascii=True,sort_keys=True,separators=(",",":")),result.json()["task_id"]))
            with pytest.raises(ValueError,match="committed Fact differs"):
                owner.read_collection_evidence(int(result.json()["task_id"]))
            # A valid Raw digest and matching terminal index cannot hide
            # corrupted immutable business Facts.
            with closing(site._open("history",writable=True)) as db,db:
                db.execute("UPDATE fit_ap_resource_facts SET resources_json='[]' WHERE task_id=?",(result.json()["task_id"],))
            with pytest.raises(ValueError,match="committed Fact differs"):
                owner.read_collection_evidence(int(result.json()["task_id"]))
            pending_request = "4" * 32
            pending_scope = prepare(pending_request)["scope"]
            assert private({"command": "provide-ac-fit-ap-resources-credential", "request_id": pending_request,
                            "scope": pending_scope, "port": 22, "username": "fixture",
                            "password": "synthetic"})["status"] == "accepted"
            pending = owner.exact_dispatch_owner(ac, backup, pending_request)
            assert pending.pending.authorized(pending_request)
            prior_calls = calls.copy()
            recover(pending_request, "drained")
            assert not pending.pending.authorized(pending_request)
            assert client.post(path + "/collect", params=params, headers=headers | {
                "x-netconsole-ac-resource-request": pending_request,
            }).status_code == 403
            with f.runtime.hold_site() as (native, _, __):
                cancelled = collection_tasks.read_closed_collection_task(native, pending.last_task_id)
            assert (cancelled.state, cancelled.outcome) == ("CANCELLED", "CANCELLED")
            with closing(site._open("history", writable=True)) as db, db:
                db.execute("UPDATE collection_history_index SET role='PRIMARY' WHERE task_id=?", (cancelled.task_id,))
            try:
                recover(pending_request, "unconfirmed")
            finally:
                with closing(site._open("history", writable=True)) as db, db:
                    db.execute("UPDATE collection_history_index SET role='BACKUP' WHERE task_id=?", (cancelled.task_id,))
            recover(pending_request, "drained")
            assert calls == prior_calls

            from netconsole.application.rail_transit.v2_fit_ap_host_session import HostFitApSshCloseUnconfirmed

            close_confirmed = Event()

            @contextmanager
            def delayed_close(*args, **kwargs):
                with session(*args, **kwargs) as transport:
                    yield transport
                raise HostFitApSshCloseUnconfirmed("synthetic close pending", close_confirmed.is_set)

            timeout_connection_record = False
            closing_request = "5b" * 16
            closing_scope = prepare(closing_request)["scope"]
            assert private({"command": "provide-ac-fit-ap-resources-credential", "request_id": closing_request,
                            "scope": closing_scope, "port": 22, "username": "fixture",
                            "password": "synthetic"})["status"] == "accepted"
            with monkeypatch.context() as patch:
                patch.setattr(fixed, "open_native_ac_resource_ssh_session", delayed_close)
                assert client.post(path + "/collect", params=params, headers=headers | {
                    "x-netconsole-ac-resource-request": closing_request,
                }).status_code == 503
            assert owner.batch.scheduler.budget_snapshot()["parked_native_slots"] == 1
            closed = owner.exact_dispatch_owner(ac, backup, closing_request)
            with f.runtime.hold_site() as (native, _, __):
                unconfirmed = collection_tasks.read_closed_collection_task(native, closed.last_task_id)
            assert (unconfirmed.state, unconfirmed.outcome) == ("DRAIN_UNCONFIRMED", "DRAIN_UNCONFIRMED")
            assert unconfirmed.raw_receipt_sha256 is not None
            recover(closing_request, "unconfirmed")
            assert owner.batch.scheduler.budget_snapshot()["parked_native_slots"] == 1
            close_confirmed.set()
            recover(closing_request, "drained")
            recover(closing_request, "drained")
            assert owner.batch.scheduler.budget_snapshot()["parked_native_slots"] == 0
            with f.runtime.hold_site() as (native, _, __):
                failed = collection_tasks.read_closed_collection_task(native, closed.last_task_id)
            assert (failed.state, failed.outcome) == ("FAILED", "FAILED")
            assert failed.raw_receipt_sha256 == unconfirmed.raw_receipt_sha256 and failed.fact_count is None

            assert prepare("d"*32)["status"]=="prepared"
            assert private({"command":"cancel-runtime-collection","operation":"ac-fit-ap-resources","request_id":"d"*32,
                "site_id":str(site.site_id),"launch_id":f.launch})["status"]=="cancelled"
            assert owner.task_snapshot()["tasks"][0]["state"]=="CANCELLED"
            recover("d" * 32, "drained")
            stop=client.post("/api/v2/integer/unattended/stop",params=scope,headers=headers)
            assert stop.status_code==200 and stop.json()["owners"]["ac_fit_ap_resources"]["drain"]=="DRAINED"
    assert owner.shutdown_drained


@pytest.mark.parametrize(("exact_stop", "durable_raw", "race"), [
    pytest.param(False, False, False, id="recover-False"),
    pytest.param(False, True, False, id="recover-True"),
    pytest.param(True, False, False, id="task-stop-False"),
    pytest.param(True, True, False, id="task-stop-True"),
    pytest.param(True, True, True, id="task-stop-races-recover"),
])
def test_ac_resource_http_recover_repairs_missing_close_index(ordinary, monkeypatch, durable_raw, exact_stop, race):  # noqa: F811
    from concurrent.futures import ThreadPoolExecutor
    from hashlib import sha256
    from netconsole.backend import v2_product_runtime_ssh_drain as drain
    from netconsole.application.rail_transit.v2_fit_ap_host_session import HostFitApSshCloseUnconfirmed

    site, runtime = ordinary.site, ordinary.runtime
    device = site.register_device("AC close index fixture", kind="ac")
    address = site.register_management_address(device, "PRIMARY", "192.0.2.81")
    for module in (raw, fixed):
        monkeypatch.setattr(module, "pin_persistent_windows_root", admission_module.pin_persistent_windows_root)
        monkeypatch.setattr(module, "_reserve_persistent_v2_collector", admission_module._reserve_persistent_v2_collector)
    for module in (raw, capture):
        monkeypatch.setattr(module, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    publish = raw._publish_approved_empty_pair
    monkeypatch.setattr(raw, "_publish_approved_empty_pair", lambda *a, **kw: publish(
        *a, **kw, write_and_flush=lambda path, payload: path.write_bytes(payload),
    ))

    @contextmanager
    def live_scope(*_args, **_kwargs):
        view = _ReadOnlySite(site.directory, site.site_id, Event(), domains=("static",))
        try:
            yield view
        finally:
            view.closed.set()

    monkeypatch.setattr(product, "open_pinned_live_static_catalog_scope", live_scope)
    budget = ResourceBudget()
    owner = ProductRuntimeAcResourceCoordinator(runtime, "AC_FIT_AP_RESOURCES", budget=budget,
        sample=lambda: ResourceSample(budget.disk_soft_bytes + 1))
    request = "b" * 32
    previous_request = "c" * 32
    capture_previous = race
    dynamic = (site.directory / "dynamic.sqlite3").read_bytes()
    commands, exits = [], []
    confirmed = Event()
    empty_observed_at_ns = 1_700_000_000_000_000_000
    monkeypatch.setattr(fixed, "time_ns", lambda: empty_observed_at_ns)

    def send(command, **_):
        commands.append(command)
        return _OUTPUTS[command]

    def probe():
        exits.append(confirmed.is_set())
        return exits[-1]

    with closing(sqlite3.connect(site.directory / "tasks.sqlite3", check_same_thread=False)) as blocker:
        @contextmanager
        def delayed_close(slot, *, credential_provider, **_kwargs):
            assert credential_provider(slot).slot == slot
            if durable_raw:
                yield SimpleNamespace(host=slot.capture.approved_address, send_command_timing=send)
            if capture_previous:
                return
            blocker.execute("BEGIN IMMEDIATE")
            raise HostFitApSshCloseUnconfirmed("synthetic close pending", probe)

        monkeypatch.setattr(fixed, "open_native_ac_resource_ssh_session", delayed_close)
        with product.open_v2_persistent_catalog(
            runtime.enrollment, session_token="d" * 32, launch_id=ordinary.launch,
            live_static_enrollment=runtime.live_static_enrollment, runtime_admission=runtime,
            runtime_finite_owners={"AC_FIT_AP_RESOURCES": owner},
        ) as app, TestClient(app) as client:
            base = "/api/v2/integer/catalog/ac-fit-ap-resources/collect"
            query = {"site_id": str(site.site_id), "requested_launch_id": ordinary.launch,
                     "ac_id": str(device), "address_id": str(address)}
            headers = {DESKTOP_SESSION_HEADER: "d" * 32, "x-netconsole-ac-resource-request": request}

            if race:
                # Publish a real observation before this task's failing capture.
                prior_scope = owner.prepare(device, address, previous_request)
                owner.provide(previous_request, prior_scope, 22, "fixture", "synthetic")
                prior = client.post(base, params=query,
                                    headers=headers | {"x-netconsole-ac-resource-request": previous_request})
                assert prior.status_code == 200 and prior.json()["status"] == "observed", prior.text
                with runtime.hold_site() as (view, _, __):
                    assert read_fit_ap_resource_current(view, ac_id=device, address_id=address)
                dynamic = (site.directory / "dynamic.sqlite3").read_bytes()
                capture_previous = False
                commands.clear()

            scope = owner.prepare(device, address, request)
            owner.provide(request, scope, 22, "fixture", "synthetic")
            parked = owner.exact_dispatch_owner(device, address, request)
            admitted = parked._drain_admission()
            directory = site.directory / "raw" / "ac_fit_ap_resources" / f"session-{admitted.session_id}"

            def settle():
                if not exact_stop:
                    return client.post(base + "/recover", params=query, headers=headers)
                return client.post(f"/api/v2/integer/unattended/tasks/{admitted.task_id}/cancel", params={
                    "site_id": str(site.site_id), "launch_id": ordinary.launch,
                    "operation": admitted.operation, "session_id": str(admitted.session_id),
                }, headers=headers)

            def expect_pending(result):
                if exact_stop:
                    assert result.status_code == 202 and result.json()["drain"] == "DRAIN_PENDING", result.text
                else:
                    assert result.status_code == 200 and result.json()["status"] == "unconfirmed", result.text

            try:
                response = client.post(base, params=query, headers=headers)
                assert blocker.in_transaction
                assert response.status_code == 503, response.text
            finally:
                blocker.rollback()
            assert commands == (list(capture.AC_RESOURCE_CAPTURE_COMMANDS) if durable_raw else [])
            raw_before = {path.name: path.read_bytes() for path in directory.iterdir()}
            assert bool(raw_before["1.receipt"]) is durable_raw
            scheduler = owner.batch.scheduler
            key = f"{site.site_id}:{device}"
            assert scheduler.owns_parked_device(key, parked)
            if exact_stop:
                wrong = client.post(f"/api/v2/integer/unattended/tasks/{admitted.task_id}/cancel", params={
                    "site_id": str(site.site_id), "launch_id": ordinary.launch,
                    "operation": admitted.operation, "session_id": str(admitted.session_id + 1),
                }, headers=headers)
                assert wrong.status_code == 403 and not exits
                assert scheduler.owns_parked_device(key, parked)
            with runtime.hold_site() as (view, _, __):
                assert collection_tasks.read_collection_task(view, admitted.task_id).state == "RUNNING"
                assert collection_tasks.read_collection_history_task(view, admitted.task_id) is None
            expect_pending(settle())
            assert exits == [False]
            confirmed.set()

            blocker.execute("BEGIN IMMEDIATE")
            try:
                expect_pending(settle())
            finally:
                blocker.rollback()

            raw_path = directory / "1.raw"
            raw_path.write_bytes(raw_before["1.raw"] + b"changed")
            try:
                expect_pending(settle())
                assert scheduler.owns_parked_device(key, parked)
                with runtime.hold_site() as (view, _, __):
                    assert collection_tasks.read_collection_task(view, admitted.task_id).state == "RUNNING"
                    assert collection_tasks.read_collection_history_task(view, admitted.task_id) is None
            finally:
                raw_path.write_bytes(raw_before["1.raw"])

            finish = ac_resources_module.finish_collection_task

            def lose_close_index_ack(view, exact_admission, **kwargs):
                assert exact_admission == admitted and kwargs["outcome"] == "DRAIN_UNCONFIRMED"
                finish(view, exact_admission, **kwargs)
                raise OSError("synthetic lost close index acknowledgment")

            with monkeypatch.context() as retry:
                retry.setattr(ac_resources_module, "finish_collection_task", lose_close_index_ack)
                expect_pending(settle())
            assert scheduler.owns_parked_device(key, parked)
            with runtime.hold_site() as (view, _, __):
                assert collection_tasks.read_collection_task(view, admitted.task_id).state == "DRAIN_UNCONFIRMED"
                assert collection_tasks.read_collection_history_task(view, admitted.task_id).outcome == "DRAIN_UNCONFIRMED"

            if exact_stop:
                sibling_started, sibling_release = Event(), Event()
                sibling_owner = object()

                def unrelated(stop):
                    sibling_started.set()
                    assert sibling_release.wait(5)
                    return stop.is_set()

                _, sibling = scheduler.submit("fixture-unrelated", f"{site.site_id}:{ordinary.other_ac}",
                                              unrelated, owner_token=sibling_owner)
                try:
                    assert sibling is not None and sibling_started.wait(5)
                    if race:
                        terminal_entered, terminal_release = Event(), Event()
                        settlements = []
                        confirm_drain = drain.confirm_collection_drain

                        def count_terminal(view, item, **kwargs):
                            assert item == admitted
                            terminal_entered.set()
                            if not terminal_release.wait(10):
                                raise TimeoutError("fixture terminal gate not released")
                            result = confirm_drain(view, item, **kwargs)
                            settlements.append(item.task_id)
                            return result

                        monkeypatch.setattr(drain, "confirm_collection_drain", count_terminal)
                        with ThreadPoolExecutor(max_workers=2) as pool:
                            first = pool.submit(settle)
                            try:
                                assert terminal_entered.wait(5)
                                second = pool.submit(client.post, base + "/recover", params=query, headers=headers)
                                pending = second.result(timeout=5)
                                assert pending.status_code == 200 and pending.json()["status"] == "unconfirmed", pending.text
                                assert not settlements and scheduler.owns_parked_device(key, parked)
                                with runtime.hold_site() as (view, _, __):
                                    assert collection_tasks.read_collection_task(view, admitted.task_id).state == "DRAIN_UNCONFIRMED"
                                assert scheduler.owns_job("fixture-unrelated", sibling_owner)
                            finally:
                                terminal_release.set()
                            recovered = first.result(timeout=5)
                        assert settlements == [admitted.task_id]
                    else:
                        recovered = settle()
                    assert scheduler.owns_job("fixture-unrelated", sibling_owner)
                finally:
                    sibling_release.set()
                assert sibling.result(timeout=5) is False
            else:
                recovered = settle()
            key_name, expected = ("drain", "DRAINED") if exact_stop else ("status", "drained")
            assert recovered.status_code == 200 and recovered.json()[key_name] == expected, recovered.text
            assert settle().json() == recovered.json()
            if race:
                assert settlements == [admitted.task_id]
            assert exits == [False, True]
            assert commands == (list(capture.AC_RESOURCE_CAPTURE_COMMANDS) if durable_raw else [])
            assert not scheduler.owns_parked_device(key, parked) and runtime.collector_guard_drained
            with runtime.hold_site() as (view, _, __):
                task = collection_tasks.read_closed_collection_task(view, admitted.task_id)
                history = collection_tasks.read_collection_history_task(view, admitted.task_id)
            assert (task.task_id, task.session_id, task.state) == (admitted.task_id, admitted.session_id, "FAILED")
            assert (history.task_id, history.session_id, history.outcome) == (admitted.task_id, admitted.session_id, "FAILED")
            digest = sha256(raw_before["1.receipt"]).hexdigest() if durable_raw else None
            assert task.raw_receipt_sha256 == history.raw_receipt_sha256 == digest
            observed_at_ns = json.loads(raw_before["1.receipt"])["observed_at_ns"] if durable_raw else empty_observed_at_ns
            assert history.observed_at_ns == task.completed_at_ns == observed_at_ns
            assert task.fact_count is None and history.fact_count is None
            assert (site.directory / "dynamic.sqlite3").read_bytes() == dynamic
            assert {path.name: path.read_bytes() for path in directory.iterdir()} == raw_before
            assert commands == (list(capture.AC_RESOURCE_CAPTURE_COMMANDS) if durable_raw else [])


@pytest.mark.parametrize("domain,table",[("dynamic","fit_ap_resource_current"),("history","fit_ap_resource_facts")])
def test_runtime_ac_resource_capability_requires_both_actual_schemas(ordinary,domain,table):
    site=ordinary.site
    qualify_runtime_ac_resource(site)
    with closing(site._open(domain,writable=True)) as db,db:
        db.execute(f"DROP TABLE {table}")
    with pytest.raises((ValueError,RuntimeError)):
        qualify_runtime_ac_resource(site)


def test_runtime_ac_batch_exact_addresses_raw_facts_and_cold_reparse(ordinary, monkeypatch):
    from hashlib import sha256
    from itertools import count
    from threading import current_thread
    from time import monotonic,sleep
    from datetime import datetime,timedelta,timezone
    from netconsole.backend import v2_product_ssh_credentials as local_ssh
    from netconsole.backend import v2_product_local_source as profile
    from netconsole.application.rail_transit.v2_fit_ap_host_session import HostFitApSshCloseUnconfirmed
    from netconsole.backend.v2_product_ac_resource_batch import ac_resource_batch_private_command, parse_targets
    from netconsole.backend.v2_product_finite_collection_readback import read_exact_finite_collection
    from netconsole.core.v2_collection_resources import Pressure, ResourceAction
    from netconsole.services import h3c_ac_collect_service as parser
    f=ordinary;site=f.site
    targets=[]
    for name,role,ip in (("AC batch backup","BACKUP","192.0.2.81"),("AC batch primary","PRIMARY","192.0.2.82")):
        ac=site.register_device(name,kind="ac")
        if role=="BACKUP":site.register_management_address(ac,"PRIMARY","192.0.2.90")
        address=site.register_management_address(ac,role,ip)
        targets.append(dict(ac_id=str(ac),address_id=str(address),role=role,address=ip))
    vault={}
    def protect(payload,entropy):
        cipher=sha256(payload+entropy).digest();vault[(cipher,entropy)]=payload;return cipher
    monkeypatch.setattr(local_ssh,"protect_windows_data",protect)
    monkeypatch.setattr(local_ssh,"unprotect_windows_data",lambda c,e:vault[(c,e)])
    monkeypatch.setattr(local_ssh,"_protected_profile",profile._protected_profile)
    monkeypatch.setattr(local_ssh,"_write_marker_handle",lambda p,b:p.write_bytes(b))
    store=local_ssh.ProductSshCredentialStore(f.runtime)
    for item in targets:
        store.save(int(item["ac_id"]),int(item["address_id"]),local_ssh.SshConfiguration(22,"fixture","synthetic"))
    monkeypatch.setattr(raw,"pin_persistent_windows_root",admission_module.pin_persistent_windows_root)
    monkeypatch.setattr(raw,"_reserve_persistent_v2_collector",admission_module._reserve_persistent_v2_collector)
    monkeypatch.setattr(fixed,"pin_persistent_windows_root",admission_module.pin_persistent_windows_root)
    monkeypatch.setattr(fixed,"_reserve_persistent_v2_collector",admission_module._reserve_persistent_v2_collector)
    monkeypatch.setattr(raw,"runtime_mode",lambda:RuntimeMode.DESKTOP)
    monkeypatch.setattr(capture,"runtime_mode",lambda:RuntimeMode.DESKTOP)
    publish=raw._publish_approved_empty_pair
    monkeypatch.setattr(raw,"_publish_approved_empty_pair",lambda *a,**kw:publish(*a,**kw,write_and_flush=lambda p,b:p.write_bytes(b)))
    # Advancing the parser processing clock reproduces a delayed immutable Raw reparse, without sleep.
    times=count()
    monkeypatch.setattr(parser,"_now",lambda:(datetime(2040,1,1,tzinfo=timezone.utc)+timedelta(seconds=next(times))).isoformat(timespec="seconds"))
    calls=[]
    block_first, entered, release=Event(),Event(),Event()
    class Host:
        def __init__(self,address):self.host=address
        def send_command_timing(self,command,**kwargs):
            calls.append((self.host,command))
            if block_first.is_set() and self.host==targets[0]["address"] and command==capture.FIT_AP_RESOURCE_COMMANDS[0]:
                entered.set()
                assert release.wait(8),"controlled capture was not released"
            return _OUTPUTS[command]
    @contextmanager
    def session(slot,*,credential_provider,**kwargs):
        assert credential_provider(slot).slot==slot
        host=Host(slot.capture.approved_address)
        yield host
        calls.append((host.host,"closed"))
    monkeypatch.setattr(fixed,"open_native_ac_resource_ssh_session",session)
    budget=ResourceBudget()
    owner=ProductRuntimeAcResourceCoordinator(f.runtime,"AC_FIT_AP_RESOURCES",budget=budget,sample=lambda:ResourceSample(budget.disk_soft_bytes+1))
    @contextmanager
    def live_scope(enrollment,**kwargs):
        view=_ReadOnlySite(site.directory,site.site_id,Event(),domains=("static",))
        try:yield view
        finally:view.closed.set()
    monkeypatch.setattr(product,"open_pinned_live_static_catalog_scope",live_scope)
    scope={"site_id":str(site.site_id),"requested_launch_id":f.launch}
    headers={DESKTOP_SESSION_HEADER:"b"*32}
    path="/api/v2/integer/catalog/ac-fit-ap-resources"
    def start(token,items):
        output=StringIO()
        assert ac_resource_batch_private_command({"command":"start-ac-resource-batch","request_id":token,
            "site_id":str(site.site_id),"launch_id":f.launch,"targets":items},coordinator=owner,
            site_id=site.site_id,launch_id=f.launch,running=lambda:True,output=output)
        assert json.loads(output.getvalue())=={"event":"ac-resource-batch-start","request_id":token,"status":"accepted"}
    with product.open_v2_persistent_catalog(f.runtime.enrollment,session_token="b"*32,launch_id=f.launch,
        live_static_enrollment=f.runtime.live_static_enrollment,runtime_admission=f.runtime,
        runtime_finite_owners={"AC_FIT_AP_RESOURCES":owner}) as app, TestClient(app) as client:
        def finished():
            end=monotonic()+10
            while monotonic()<end:
                response=client.get(path+"/batch/status",params=scope,headers=headers)
                assert response.status_code==200,response.text
                result=response.json()
                if result["status"] not in {"running","preflight"}:return result
                sleep(.025)
            raise AssertionError("AC group did not finalize")
        # Backend must reject a forged/stale chosen address rather than collect the primary.
        start("a"*32,[targets[0]|{"address":"192.0.2.99"},targets[1]])
        blocked=finished()
        assert blocked["items"][0]["state"]=="blocked" and not calls
        start("b"*32,targets)
        result=finished()
        assert result["status"]=="completed",json.dumps(result,ensure_ascii=False)
        assert [row["state"] for row in result["items"]]==["observed","observed"]
        assert sorted(calls)==sorted((target["address"],command) for target in targets for command in (*capture.AC_RESOURCE_CAPTURE_COMMANDS,"closed"))
        for target,row in zip(targets,result["items"],strict=True):
            assert all(row[key]==target[key] for key in ("ac_id","address_id","role","address"))
            assert row["fact_count"]==1 and row["raw_receipt_sha256"]
            task_id=str(row["task_id"])
            current=client.get(path,params=scope|{"ac_id":target["ac_id"],"address_id":target["address_id"]},headers=headers)
            assert current.status_code==200 and current.json()["items"][0]["ap_name"]=="AP-01"
            history=client.get("/api/v2/integer/collection-history",params=scope|{"operation":"AC_FIT_AP_RESOURCES",
                "device_id":target["ac_id"],"address_id":target["address_id"]},headers=headers)
            assert history.status_code==200 and str(history.json()["items"][0]["task_id"])==task_id
            original=client.get(f"/api/v2/integer/collection-history/{task_id}/raw",params=scope,headers=headers)
            assert original.status_code==200 and json.loads(original.content)==_OUTPUTS
            # The subsequent read must verify the previously committed resource Fact, not a new projection.
            proof=owner.read_collection_evidence(int(task_id))
            assert json.loads(proof.payload)==_OUTPUTS and proof.task.state=="COMPLETED"
        assert len(set(row["task_id"] for row in result["items"]))==2
        def control():
            response=client.get("/api/v2/integer/unattended/tasks",params={"site_id":str(site.site_id),"launch_id":f.launch},headers=headers)
            assert response.status_code==200,response.text
            return next(run for run in response.json()["other_runs"] if run["owner"]=="ac_fit_ap_resources")["tasks"][0]
        terminal=control()
        observed=next(row for row in result["items"] if str(row["task_id"])==str(terminal["task_id"]))
        assert terminal["state"]=="COMPLETED" and terminal["raw_receipt_sha256"]==observed["raw_receipt_sha256"]
        # A changed History index may not advertise a receipt or mask the real Tasks terminal status.
        with closing(site._open("history",writable=True)) as db,db:
            db.execute("UPDATE collection_history_index SET raw_receipt_sha256=? WHERE task_id=?",("0"*64,terminal["task_id"]))
        damaged=control()
        assert damaged==terminal|{"raw_receipt_sha256":None}
        cancel=client.post(f'/api/v2/integer/unattended/tasks/{terminal["task_id"]}/cancel',
            params={"site_id":str(site.site_id),"launch_id":f.launch,"session_id":str(terminal["session_id"]),"operation":"AC_FIT_AP_RESOURCES"},headers=headers)
        assert cancel.status_code==200 and cancel.json()["drain"]=="DRAINED",cancel.text
        with closing(site._open("history",writable=True)) as db,db:
            db.execute("UPDATE collection_history_index SET raw_receipt_sha256=? WHERE task_id=?",(terminal["raw_receipt_sha256"],terminal["task_id"]))
        assert control()==terminal

        scheduler = owner.batch.scheduler
        allowed = Pressure(ResourceAction.NORMAL, ())
        connection_hold = Pressure(ResourceAction.HOLD_NEW_CAPTURE, ("CONNECTION_LIMIT",))
        mixed_hold = Pressure(ResourceAction.HOLD_NEW_CAPTURE, ("CONNECTION_LIMIT", "DURABLE_BACKLOG_LIMIT"))

        def waiting_targets():
            deadline = monotonic() + 10
            while monotonic() < deadline:
                current = owner.batch.snapshot()["items"]
                usage = scheduler.budget_snapshot()
                if (len(current) == 2 and all(row["state"] == "queued" and row["task_id"] for row in current)
                        and usage["reserved_raw_bytes"] == usage["pending_tickets"] == usage["dispatched_slots"] == 0):
                    return current
                sleep(.02)
            pytest.fail("AC targets did not wait outside the finite scheduler")

        for batch_key, prelaunch in (("1", False), ("2", True)):
            held, released = Event(), Event()
            def probe():
                if released.is_set():
                    return allowed
                if not prelaunch or current_thread().name.startswith("v2-collection-"):
                    held.set()
                return connection_hold if held.is_set() else allowed

            before_calls = len(calls)
            with monkeypatch.context() as patch:
                patch.setattr(scheduler, "_resource_probe", probe)
                start(batch_key * 32, targets)
                assert held.wait(5)
                waiting = waiting_targets()
                assert len(calls) == before_calls
                first, second = waiting
                cancel_scope = {"site_id": str(site.site_id), "launch_id": f.launch,
                                "session_id": first["session_id"], "operation": "AC_FIT_AP_RESOURCES"}
                task_path = f'/api/v2/integer/unattended/tasks/{first["task_id"]}/cancel'
                stale = client.post(task_path, params=cancel_scope | {"session_id": second["session_id"]}, headers=headers)
                assert stale.status_code == 403, stale.text
                cancelled = client.post(task_path, params=cancel_scope, headers=headers)
                assert cancelled.status_code in {200, 202} and cancelled.json()["state"] == "CANCELLED", cancelled.text
                deadline = monotonic() + 5
                while owner.batch.snapshot()["items"][0]["state"] != "cancelled" and monotonic() < deadline:
                    sleep(.02)
                drained = client.post(task_path, params=cancel_scope, headers=headers)
                assert drained.status_code == 200 and drained.json()["drain"] == "DRAINED", drained.text
                assert len(calls) == before_calls
                released.set()
                completed = finished()
            assert completed["status"] == "partial", completed
            assert [item["state"] for item in completed["items"]] == ["cancelled", "observed"]
            assert [(item["task_id"], item["session_id"]) for item in completed["items"]] == [
                (item["task_id"], item["session_id"]) for item in waiting
            ]
            assert {host for host, _ in calls[before_calls:]} == {targets[1]["address"]}
            assert scheduler.budget_snapshot()["reserved_raw_bytes"] == 0

        before_calls = len(calls)
        disk_stop = Pressure(ResourceAction.STOP_CAPTURE, ("DISK_RESERVE",))
        for batch_key, blocking_pressure in (("3", mixed_hold), ("5", disk_stop)):
            with monkeypatch.context() as patch:
                patch.setattr(scheduler, "_resource_probe", lambda: blocking_pressure)
                start(batch_key * 32, targets)
                hard_blocked = finished()
            assert [item["state"] for item in hard_blocked["items"]] == ["not_submitted", "not_submitted"]
            with f.runtime.hold_site() as (native, _, __):
                for item in hard_blocked["items"]:
                    task_id, session_id = int(item["task_id"]), int(item["session_id"])
                    task = collection_tasks.read_collection_task(native, task_id)
                    history = collection_tasks.read_collection_history_task(native, task_id)
                    assert (task.session_id, task.state, history.session_id, history.outcome) == (
                        session_id, "FAILED", session_id, "FAILED",
                    )
                    assert history.raw_receipt_sha256 is None
            assert len(calls) == before_calls
            assert scheduler.budget_snapshot()["reserved_raw_bytes"] == 0
        with monkeypatch.context() as patch:
            patch.setattr(scheduler, "_resource_probe", lambda: connection_hold)
            start("4" * 32, targets)
            waiting = waiting_targets()
            response = client.post(path + "/batch/stop", params=scope | {"batch_id": "4" * 32}, headers=headers)
            assert response.status_code == 200, response.text
            stopped = finished()
        assert stopped["status"] == "cancelled", stopped
        assert [item["state"] for item in stopped["items"]] == ["cancelled", "cancelled"]
        assert [item["task_id"] for item in stopped["items"]] == [item["task_id"] for item in waiting]
        assert len(calls) == before_calls

        # A real admitted running owner is individually canceled through the TaskCenter;
        # its unrelated target still completes the normal immutable capture.
        block_first.set()
        previous={str(item.owner.last_task_id) for item in owner._prepared.values()}
        start("c"*32,targets)
        try:
            assert entered.wait(5),"controlled native AC command was not entered"
            response=client.get("/api/v2/integer/unattended/tasks",params={"site_id":str(site.site_id),"launch_id":f.launch},headers=headers)
            assert response.status_code==200,response.text
            rows=next(run for run in response.json()["other_runs"] if run["owner"]=="ac_fit_ap_resources")["tasks"]
            running=[row for row in rows if str(row["task_id"]) not in previous and row["state"]=="RUNNING"]
            assert running,running
            first_task=next(item.owner.last_task_id for item in owner._prepared.values()
                if item.device_id==int(targets[0]["ac_id"]) and str(item.owner.last_task_id) not in previous)
            active=next(row for row in running if str(row["task_id"])==str(first_task))
            assert active["raw_receipt_sha256"] is None and active["individual_cancel_available"]
            response=client.post(f'/api/v2/integer/unattended/tasks/{active["task_id"]}/cancel',
                params={"site_id":str(site.site_id),"launch_id":f.launch,"session_id":str(active["session_id"]),"operation":"AC_FIT_AP_RESOURCES"},headers=headers)
            assert response.status_code==202 and response.json()["drain"]=="DRAIN_PENDING",response.text
        finally:release.set()
        interrupted=finished()
        assert interrupted["items"][0]["state"]=="raw_only",interrupted
        raw_task=interrupted["items"][0]["task_id"]
        assert str(raw_task)==str(active["task_id"]) and interrupted["items"][0]["fact_count"] is None
        raw_proof=owner.read_collection_evidence(int(raw_task))
        assert raw_proof.task.state=="RAW_ONLY" and raw_proof.item.outcome=="RAW_ONLY"
        assert raw_proof.item.address_id==int(targets[0]["address_id"]) and raw_proof.item.role=="BACKUP"
        assert raw_proof.payload and raw_proof.item.raw_receipt_sha256==interrupted["items"][0]["raw_receipt_sha256"]
        assert interrupted["items"][1]["state"]=="observed",interrupted
        assert interrupted["items"][1]["task_id"] not in previous
        proof=owner.read_collection_evidence(int(interrupted["items"][1]["task_id"]))
        assert json.loads(proof.payload)==_OUTPUTS and proof.task.state=="COMPLETED"
        ready=client.get("/api/v2/integer/ready",headers=headers).json()
        assert ready["collection_finite_budget"]["dispatched_slots"]==0
        assert ready["collection_finite_budget"]["reserved_raw_bytes"]==0
        assert f.runtime.collector_guard_drained

        # A delayed native SSH exit must retain the exact batch, task, and
        # scheduler reservation until the original owner proves its close.
        block_first.clear()
        target = targets[0]
        target_scope = scope | {key: target[key] for key in ("ac_id", "address_id")}
        before = client.get(path, params=target_scope, headers=headers).json()
        close_confirmed = Event()

        @contextmanager
        def delayed_close(*args, **kwargs):
            with session(*args, **kwargs) as transport:
                yield transport
            raise HostFitApSshCloseUnconfirmed("synthetic close pending", close_confirmed.is_set)

        batch_id = "d" * 32
        batch_stop = scope | {"batch_id": batch_id}
        ground_scope = {"site_id": str(site.site_id), "launch_id": f.launch}
        with monkeypatch.context() as patch:
            patch.setattr(fixed, "open_native_ac_resource_ssh_session", delayed_close)
            start(batch_id, [target])
            pending = finished()
        assert pending["status"] == "drain_unconfirmed"
        row = pending["items"][0]
        task_id, session_id = int(row["task_id"]), int(row["session_id"])
        parked_cancel_path = f"/api/v2/integer/unattended/tasks/{task_id}/cancel"
        parked_cancel_scope = ground_scope | {"session_id": str(session_id), "operation": "AC_FIT_AP_RESOURCES"}
        parked = next(item.owner for item in owner._prepared.values() if item.owner.last_task_id == task_id)
        scheduler = owner.batch.scheduler
        device_key = f"{site.site_id}:{target['ac_id']}"
        raw_path = f"/api/v2/integer/collection-history/{task_id}/raw"
        exact_history = scope | {"operation": "AC_FIT_AP_RESOURCES", "device_id": target["ac_id"],
            "address_id": target["address_id"], "role": target["role"], "task_id": str(task_id), "collection_id": str(session_id)}
        task_history_path = "/api/v2/integer/tasks/history"
        task_raw_path = f"{task_history_path}/{task_id}/raw"
        task_history_scope = {"operation": "AC_FIT_AP_RESOURCES", "device_id": target["ac_id"],
                              "address_id": target["address_id"], "role": target["role"]}
        try:
            assert scheduler.owns_parked_device(device_key, parked)
            assert scheduler.budget_snapshot()["reserved_raw_bytes"] > 0
            exact_pending = client.post(parked_cancel_path, params=parked_cancel_scope, headers=headers)
            assert exact_pending.status_code == 202 and exact_pending.json()["drain"] == "DRAIN_PENDING"
            with pytest.raises(PermissionError):
                owner.start_batch("e" * 32, parse_targets([target]))
            with f.runtime.hold_site() as (native, _, __):
                task = collection_tasks.read_closed_collection_task(native, task_id)
            assert (task.session_id, task.state, task.outcome) == (session_id, "DRAIN_UNCONFIRMED", "DRAIN_UNCONFIRMED")
            assert task.raw_receipt_sha256
            assert row["raw_receipt_sha256"] is None
            assert client.get(raw_path, params=scope, headers=headers).status_code == 403
            task_raw_scope = {"session_id": str(session_id), "receipt_sha256": task.raw_receipt_sha256}
            pending_page = client.get(task_history_path, params=scope | task_history_scope | {
                "state": "DRAIN_UNCONFIRMED",
            }, headers=headers)
            assert pending_page.status_code == 200, pending_page.text
            pending_task, = pending_page.json()["items"]
            assert (int(pending_task["task_id"]), pending_task["raw_receipt_sha256"]) == (task_id, None)
            assert client.get(task_raw_path, params=scope | task_raw_scope, headers=headers).status_code == 409
            assert client.post(path + "/batch/stop", params=batch_stop | {"batch_id": "0" * 32}, headers=headers).status_code == 409
            assert client.post(path + "/batch/stop", params=batch_stop, headers=headers).json() == pending | {
                "site_id": scope["site_id"], "launch_id": scope["requested_launch_id"],
            }
            aggregate = client.post("/api/v2/integer/unattended/stop", params=ground_scope, headers=headers)
            assert aggregate.status_code == 202 and aggregate.json()["owners"]["ac_fit_ap_resources"]["drain"] == "UNCONFIRMED"

            commands = calls.copy()
            close_confirmed.set()
            with closing(site._open("history", writable=True)) as db, db:
                db.execute("UPDATE collection_history_index SET role='PRIMARY' WHERE task_id=?", (task_id,))
            try:
                assert client.post(path + "/batch/stop", params=batch_stop, headers=headers).json()["status"] == "drain_unconfirmed"
                assert scheduler.owns_parked_device(device_key, parked)
            finally:
                with closing(site._open("history", writable=True)) as db, db:
                    db.execute("UPDATE collection_history_index SET role='BACKUP' WHERE task_id=?", (task_id,))
            recovered = client.post(path + "/batch/stop", params=batch_stop, headers=headers)
            assert recovered.status_code == 200 and recovered.json()["status"] == "partial", recovered.text
            closed_row = recovered.json()["items"][0]
            assert (int(closed_row["task_id"]), int(closed_row["session_id"]), closed_row["state"]) == (task_id, session_id, "failed")
            assert closed_row["raw_receipt_sha256"] == task.raw_receipt_sha256 and closed_row["fact_count"] is None
            assert client.post(path + "/batch/stop", params=batch_stop, headers=headers).json() == recovered.json()
            original_raw = client.get(raw_path, params=scope, headers=headers)
            assert original_raw.status_code == 200 and json.loads(original_raw.content) == _OUTPUTS
            assert original_raw.headers["x-netconsole-raw-receipt-sha256"] == closed_row["raw_receipt_sha256"]
            assert client.get(raw_path, params=scope | {"requested_launch_id": "0" * 32}, headers=headers).status_code == 409
            history_path = "/api/v2/integer/collection-history"
            response = client.get(history_path, params=exact_history, headers=headers)
            assert response.status_code == 200, response.text
            item, = response.json()["items"]
            assert item["outcome"] == "FAILED" and item["raw_receipt_sha256"] == closed_row["raw_receipt_sha256"]
            assert client.get(history_path, params=exact_history | {"role": "PRIMARY"}, headers=headers).json()["items"] == []
            with closing(site._open("history", writable=True)) as db, db:
                db.execute("UPDATE collection_history_index SET raw_receipt_sha256=? WHERE task_id=?", ("0" * 64, task_id))
            try:
                assert client.get(raw_path, params=scope, headers=headers).status_code == 403
            finally:
                with closing(site._open("history", writable=True)) as db, db:
                    db.execute("UPDATE collection_history_index SET raw_receipt_sha256=? WHERE task_id=?", (task.raw_receipt_sha256, task_id))
            with f.runtime.hold_site() as (native, _, __):
                failed = collection_tasks.read_closed_collection_task(native, task_id)
                history = collection_tasks.read_collection_history_task(native, task_id)
            assert (failed.state, failed.outcome, failed.raw_receipt_sha256) == ("FAILED", "FAILED", task.raw_receipt_sha256)
            assert (history.session_id, history.device_id, history.address_id, history.role, history.raw_receipt_sha256) == (
                session_id, int(target["ac_id"]), int(target["address_id"]), target["role"], task.raw_receipt_sha256,
            )
            with f.runtime.hold_site() as (native, root, held):
                saved = read_exact_finite_collection(root, native, held, proof=parked._readback,
                    forbidden_ids=parked._drain_forbidden_ids())
            assert saved.item == history and json.loads(saved.payload) == _OUTPUTS
            assert client.get(path, params=target_scope, headers=headers).json() == before
            assert not scheduler.owns_parked_device(device_key, parked)
            assert scheduler.budget_snapshot()["reserved_raw_bytes"] == 0
            exact_drained = client.post(parked_cancel_path, params=parked_cancel_scope, headers=headers)
            assert exact_drained.status_code == 200 and exact_drained.json()["drain"] == "DRAINED"
            assert f.runtime.collector_guard_drained
            final = client.post("/api/v2/integer/unattended/stop", params=ground_scope, headers=headers)
            assert final.status_code == 200 and final.json()["owners"]["ac_fit_ap_resources"]["drain"] == "DRAINED"
            with pytest.raises(PermissionError):
                owner.start_batch("f" * 32, parse_targets([target]))
            assert calls == commands
        finally:
            close_confirmed.set()
            # Keep the failing pre-fix test from leaking the fixture's guard.
            if parked._parked_guard is not None and parked._parked_scheduler is None:
                parked.bind_parked_scheduler(scheduler, device_key)
                parked.recover_drain()
    assert owner.shutdown_drained

    fresh = admission_module.ProductRuntimeAdmission(f.runtime._selection, f.runtime._receipt, "9" * 32)
    with fresh.hold_site() as (native, _, __):
        reopened, payload = collection_tasks.read_closed_collection_raw(native, task_id)
    assert reopened == history and payload == original_raw.content
    fresh_owner = ProductRuntimeAcResourceCoordinator(
        fresh, "AC_FIT_AP_RESOURCES", budget=budget, sample=lambda: ResourceSample(budget.disk_soft_bytes + 1),
    )
    cold_scope = scope | {"requested_launch_id": fresh.launch_id}
    original_scope = cold_scope | {"batch_launch_id": f.launch, "batch_id": result["batch_id"]}
    with product.open_v2_persistent_catalog(
        fresh.enrollment, session_token="b" * 32, launch_id=fresh.launch_id,
        live_static_enrollment=fresh.live_static_enrollment, runtime_admission=fresh,
        runtime_finite_owners={"AC_FIT_AP_RESOURCES": fresh_owner},
    ) as app, TestClient(app) as client:
        status_path = path + "/batch/status"
        assert client.get(status_path, params=original_scope).status_code == 401
        assert client.get(status_path, params=scope, headers=headers).status_code == 409
        assert client.get(status_path, params=cold_scope, headers=headers).json()["status"] == "idle"
        assert client.get(status_path, params=original_scope | {"batch_launch_id": "0" * 32}, headers=headers).status_code == 404
        assert client.get(status_path, params=original_scope | {"batch_id": "a" * 32}, headers=headers).status_code == 404
        replay = client.get(status_path, params=original_scope, headers=headers)
        assert replay.status_code == 200 and replay.headers["cache-control"] == "no-store", replay.text
        assert replay.json() == result | {
            "launch_id": fresh.launch_id, "batch_launch_id": f.launch, "selected_count": len(targets),
            "items": [row | {"name": None} for row in result["items"]],
        }
        failed_batch = client.get(status_path, params=original_scope | {"batch_id": batch_id}, headers=headers)
        assert failed_batch.json()["items"] == [closed_row | {"name": None, "reason": None}], failed_batch.text
        assert client.post(path + "/batch/stop", params=cold_scope | {"batch_id": batch_id}, headers=headers).status_code == 409
        failed_scope = cold_scope | task_history_scope | {"state": "FAILED"}
        failed_page = client.get(task_history_path, params=failed_scope, headers=headers)
        assert failed_page.status_code == 200, failed_page.text
        failed_task, = [row for row in failed_page.json()["items"] if int(row["task_id"]) == task_id]
        assert int(failed_task["session_id"]) == session_id
        failed_raw_scope = cold_scope | task_raw_scope
        failed_raw = client.get(task_raw_path, params=failed_raw_scope, headers=headers)
        assert (failed_task["raw_receipt_sha256"], failed_raw.status_code) == (task.raw_receipt_sha256, 200), failed_raw.text
        assert failed_raw.content == original_raw.content
        assert client.get(task_raw_path, params=failed_raw_scope | {"receipt_sha256": "0" * 64}, headers=headers).status_code == 409
        assert client.get(task_raw_path, params=failed_raw_scope | {"session_id": str(session_id + 1)}, headers=headers).status_code == 409
        with closing(site._open("tasks", writable=True)) as db, db:
            proof, = db.execute("SELECT error_code FROM collection_admissions WHERE task_id=?", (task_id,)).fetchone()
            db.execute("UPDATE collection_admissions SET error_code='HOST_CLOSE_UNCONFIRMED' WHERE task_id=?", (task_id,))
        try:
            page = client.get(task_history_path, params=failed_scope, headers=headers)
            assert page.status_code == 200, page.text
            row, = [row for row in page.json()["items"] if int(row["task_id"]) == task_id]
            assert row["raw_receipt_sha256"] is None
            assert client.get(task_raw_path, params=failed_raw_scope, headers=headers).status_code == 409
        finally:
            with closing(site._open("tasks", writable=True)) as db, db:
                db.execute("UPDATE collection_admissions SET error_code=? WHERE task_id=?", (proof, task_id))
        for row in result["items"]:
            stored_task = client.get(f'/api/v2/integer/tasks/{row["task_id"]}', params=cold_scope, headers=headers)
            assert stored_task.status_code == 200, stored_task.text
            assert str(stored_task.json()["task"]["session_id"]) == row["session_id"]
            by_task = cold_scope | {"task_id": row["task_id"], "session_id": row["session_id"]}
            discovered = client.get(status_path, params=by_task, headers=headers)
            assert discovered.status_code == 200 and discovered.json() == replay.json(), discovered.text
            assert client.get(status_path, params=by_task).status_code == 401
            assert client.get(status_path, params=by_task | {"site_id": str(site.site_id + 1)}, headers=headers).status_code == 409
            assert client.get(status_path, params=by_task | {"session_id": str(int(row["session_id"]) + 1)}, headers=headers).status_code == 404
            assert client.get(status_path, params=by_task | {"task_id": "0" + row["task_id"]}, headers=headers).status_code == 400
            assert client.get(status_path, params=by_task | {"batch_id": batch_id}, headers=headers).status_code == 400
            assert client.get(status_path, params=cold_scope | {"task_id": row["task_id"]}, headers=headers).status_code == 400
            stored_raw = client.get(f'/api/v2/integer/tasks/history/{row["task_id"]}/raw', params=cold_scope | {
                "session_id": row["session_id"], "receipt_sha256": row["raw_receipt_sha256"],
            }, headers=headers)
            assert stored_raw.status_code == 200 and json.loads(stored_raw.content) == _OUTPUTS, stored_raw.text
        assert calls == commands


def test_ordinary_ac_batch_origin_rolls_back_and_preserves_unresolved_admission(ordinary, monkeypatch, tmp_path):
    from netconsole.repositories import v2_ac_resource_batch_origins as origins
    from test_v2_config_read_runtime_origin import _upgrade_diagnostic

    site, runtime = ordinary.site, ordinary.runtime
    ac = site.register_device("Ordinary AC", kind="ac")
    address = site.register_management_address(ac, "PRIMARY", "192.0.2.82")
    target = runtime.allocate_target(ac, address, "AC_FIT_AP_RESOURCES")
    exact = capture.IntegerAcResourceCapture(site.site_id, target.source_id, target.generation_id, ac, address,
                                             "PRIMARY", target.address)
    origin = origins.AcResourceBatchOrigin("d" * 32, 2, 3)
    transaction = collection_tasks._tasks_transaction

    @contextmanager
    def reject_origin(native):
        with transaction(native) as db:
            db.set_authorizer(lambda action, table, *_: sqlite3.SQLITE_DENY
                              if action == sqlite3.SQLITE_INSERT and table == "ac_resource_batch_origins"
                              else sqlite3.SQLITE_OK)
            yield db

    with runtime.hold_site() as (native, _, __):
        with monkeypatch.context() as patch:
            patch.setattr(collection_tasks, "_tasks_transaction", reject_origin)
            with pytest.raises(sqlite3.DatabaseError):
                origins.admit_ac_resource_batch_target(native, capture=exact, launch_id=runtime.launch_id, origin=origin)
        with closing(native._open("tasks")) as db:
            assert db.execute("SELECT COUNT(*) FROM collection_admissions").fetchone() == (0,)
            assert db.execute("SELECT COUNT(*) FROM sessions").fetchone() == (0,)
            assert db.execute("SELECT name FROM sqlite_schema WHERE name='ac_resource_batch_origins'").fetchone() is None
        original = origins.admit_ac_resource_batch_target(native, capture=exact, launch_id=runtime.launch_id, origin=origin)
    backup = tmp_path / "post-ac-batch-schema-backup"
    _upgrade_diagnostic(site, backup)
    with closing(sqlite3.connect(backup / "tasks.sqlite3")) as db:
        assert db.execute("SELECT task_id,session_id FROM ac_resource_batch_origins").fetchone() == (
            original.task_id, original.session_id,
        )
    from netconsole.backend.v2_persistent_ac_resources import _read_prior_batch

    with pytest.raises(LookupError, match="current launch"):
        _read_prior_batch(runtime, task_identity=(original.task_id, original.session_id))
    fresh = admission_module.ProductRuntimeAdmission(runtime._selection, runtime._receipt, "f" * 32)
    recovered = _read_prior_batch(fresh, runtime.launch_id, origin.batch_id)
    assert recovered["status"] == "drain_unconfirmed" and recovered["selected_count"] == 3
    assert _read_prior_batch(fresh, task_identity=(original.task_id, original.session_id)) == recovered
    row, = recovered["items"]
    assert (row["task_id"], row["session_id"], row["raw_receipt_sha256"]) == (
        str(original.task_id), str(original.session_id), None,
    )
    with fresh.hold_site() as (native, _, __):
        assert collection_tasks.read_collection_task(native, original.task_id).state == "ADMITTED"
        assert collection_tasks.read_collection_history_task(native, original.task_id) is None
        collection_tasks.finish_collection_task(native, original, outcome="FAILED", error_code="SYNTHETIC_TERMINAL")
    terminal = _read_prior_batch(fresh, runtime.launch_id, origin.batch_id)
    assert terminal["status"] == "partial" and terminal["selected_count"] == 3
    assert [(item["task_id"], item["state"]) for item in terminal["items"]] == [(row["task_id"], "failed")]
    with closing(site._open("tasks", writable=True)) as db, db:
        db.execute("UPDATE ac_resource_batch_origins SET address='192.0.2.83' WHERE task_id=?", (original.task_id,))
    with pytest.raises(ValueError, match="origin does not match"):
        _read_prior_batch(fresh, runtime.launch_id, origin.batch_id)
    with pytest.raises(ValueError, match="origin does not match"):
        _read_prior_batch(fresh, task_identity=(original.task_id, original.session_id))


def test_ground_ac_resource_cycle_exact_admission_observation_and_stop(ordinary, monkeypatch):
    from hashlib import sha256
    from time import monotonic, sleep

    from netconsole.application.rail_transit.v2_fit_ap_host_session import HostFitApSshCloseUnconfirmed
    from netconsole.backend import v2_product_local_source as profile
    from netconsole.backend import v2_product_runtime_resident_plan as resident
    from netconsole.backend import v2_product_ssh_credentials as local_ssh
    from netconsole.backend.v2_product_ac_resource_batch import parse_targets

    f = ordinary
    site, runtime = f.site, f.runtime
    ac_id = site.register_device("Ground AC", kind="ac")
    primary_id = site.register_management_address(ac_id, "PRIMARY", "192.0.2.90")
    address_id = site.register_management_address(ac_id, "BACKUP", "192.0.2.81")
    target = {"device_id": str(ac_id), "address_id": str(address_id), "role": "BACKUP", "address": "192.0.2.81"}
    direct_targets = parse_targets([{"ac_id": str(ac_id), **{key: value for key, value in target.items() if key != "device_id"}}])
    selection = {"quick_ping_targets": [], "heartbeat_targets": [], "ac_resource_targets": [target],
                 "syslog": False, "syslog_revision": None, "period_seconds": 2}
    ground = "/api/v2/integer/unattended"
    scope = {"site_id": str(site.site_id), "launch_id": f.launch}
    catalog_scope = {"site_id": str(site.site_id), "requested_launch_id": f.launch}
    headers = {DESKTOP_SESSION_HEADER: "b" * 32}

    vault = {}

    def protect(payload, entropy):
        cipher = sha256(payload + entropy).digest()
        vault[(cipher, entropy)] = payload
        return cipher

    monkeypatch.setattr(local_ssh, "protect_windows_data", protect)
    monkeypatch.setattr(local_ssh, "unprotect_windows_data", lambda cipher, entropy: vault[(cipher, entropy)])
    monkeypatch.setattr(local_ssh, "_protected_profile", profile._protected_profile)
    monkeypatch.setattr(resident, "_protected_profile", profile._protected_profile)
    monkeypatch.setattr(local_ssh, "_write_marker_handle", lambda path, data: path.write_bytes(data))
    for module in (raw, fixed):
        monkeypatch.setattr(module, "pin_persistent_windows_root", admission_module.pin_persistent_windows_root)
        monkeypatch.setattr(module, "_reserve_persistent_v2_collector", admission_module._reserve_persistent_v2_collector)
    for module in (raw, capture):
        monkeypatch.setattr(module, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    publish = raw._publish_approved_empty_pair
    monkeypatch.setattr(raw, "_publish_approved_empty_pair", lambda *a, **kw: publish(
        *a, **kw, write_and_flush=lambda path, data: path.write_bytes(data),
    ))

    addresses = []
    close_confirmed = Event()
    transport = SimpleNamespace(host=target["address"], send_command_timing=lambda command, **kwargs: _OUTPUTS[command])

    @contextmanager
    def session(slot, *, credential_provider, **kwargs):
        assert credential_provider(slot).slot == slot
        addresses.append(slot.capture.approved_address)
        yield transport
        if len(addresses) == 3:
            raise HostFitApSshCloseUnconfirmed("synthetic pending close", close_confirmed.is_set)

    @contextmanager
    def live_scope(enrollment, **kwargs):
        view = _ReadOnlySite(site.directory, site.site_id, Event(), domains=("static",))
        try:
            yield view
        finally:
            view.closed.set()

    monkeypatch.setattr(fixed, "open_native_ac_resource_ssh_session", session)
    monkeypatch.setattr(product, "open_pinned_live_static_catalog_scope", live_scope)
    budget = ResourceBudget()
    owner = ProductRuntimeAcResourceCoordinator(runtime, "AC_FIT_AP_RESOURCES", budget=budget,
                                                sample=lambda: ResourceSample(budget.disk_soft_bytes + 1))

    def wait_until(check):
        deadline = monotonic() + 12
        while monotonic() < deadline:
            value = check()
            if value:
                return value
            sleep(.025)
        pytest.fail(f"Ground AC cycle did not reach the expected state: {addresses!r}, {owner.batch.snapshot()!r}")

    with product.open_v2_persistent_catalog(runtime.enrollment, session_token="b" * 32, launch_id=f.launch,
            live_static_enrollment=runtime.live_static_enrollment, runtime_admission=runtime,
            runtime_finite_owners={"AC_FIT_AP_RESOURCES": owner}) as app, TestClient(app) as client:
        def get(suffix):
            response = client.get(ground + suffix, params=scope, headers=headers)
            assert response.status_code == 200, response.text
            return response.json()

        def start(body):
            return client.post(ground + "/start", params=scope, headers=headers, json=body)

        def stop(generation):
            return client.post(ground + "/cycle/stop", params=scope, headers=headers, json={"generation": generation})

        def private(command, request_id, selected_address=None):
            message = {"command": command, "operation": "ac-fit-ap-resources", "request_id": request_id, **scope}
            if selected_address is not None:
                message.update(device_id=str(ac_id), address_id=str(selected_address))
            output = StringIO()
            assert runtime_finite_private_command(message, coordinators={"AC_FIT_AP_RESOURCES": owner},
                site_id=site.site_id, launch_id=f.launch, running=lambda: True, output=output)
            assert message == {}
            return json.loads(output.getvalue())

        def evidence():
            with runtime.hold_site() as (native_site, _, __), closing(native_site._open("tasks")) as db:
                task_sessions = tuple(db.execute("SELECT task_id, session_id FROM collection_admissions ORDER BY task_id"))
            raw_files = set((site.directory / "raw").rglob("*"))
            return task_sessions, raw_files

        def assert_private_prepare_refused(request_id):
            before = evidence()
            rejected = private("prepare-runtime-collection", request_id, address_id)
            if rejected["status"] == "prepared":
                private("cancel-runtime-collection", request_id)
            assert rejected["status"] == "failed" and "scope" not in rejected
            assert not owner.has_request(request_id)
            assert evidence() == before

        saved = get("/plan")
        initial = {path: path.read_bytes() for path in site.directory.glob("*.sqlite3")}
        refused_save = client.put(ground + "/plan", params=scope, headers=headers, json={
            "plan": {key: value for key, value in selection.items() if key != "syslog_revision"},
            "expected_revision": saved["revision"], "syslog_revision": None,
        })
        assert refused_save.status_code == 409, refused_save.text
        assert get("/plan") == saved
        assert start({key: value for key, value in selection.items() if key != "period_seconds"}).status_code == 400
        assert start(selection).status_code == 403
        assert owner.batch.snapshot(summary=True) == {"batch_id": None, "status": "idle"}
        assert not addresses and all(path.read_bytes() == old for path, old in initial.items())

        store = local_ssh.ProductSshCredentialStore(runtime)
        store.save(ac_id, address_id, local_ssh.SshConfiguration(22, "fixture", "synthetic"))
        forged = selection | {"ac_resource_targets": [target | {"address": "192.0.2.90"}]}
        assert start(forged).status_code == 403
        with monkeypatch.context() as prior:
            prior.setattr(type(runtime), "read_resident_plan_intent", lambda self: SimpleNamespace(action="STOP_REQUESTED"))
            blocked = start(selection)
            assert blocked.status_code == 409 and "requires confirmed stop" in blocked.json()["detail"]
        assert owner.batch.snapshot(summary=True) == {"batch_id": None, "status": "idle"}
        assert not addresses

        first_private = "e" * 32
        prepared = private("prepare-runtime-collection", first_private, primary_id)
        assert prepared["status"] == "prepared" and prepared["scope"]["role"] == "PRIMARY"
        try:
            before = evidence()
            blocked = start(selection)
            if blocked.status_code == 202:
                stop(blocked.json()["cycle"]["generation"])
            assert blocked.status_code == 409, blocked.text
            assert evidence() == before
            assert get("/status")["aggregate_reserved_owners"] == []
        finally:
            assert private("cancel-runtime-collection", first_private)["status"] == "cancelled"

        accepted = start(selection)
        assert accepted.status_code == 202, accepted.text
        assert accepted.json()["start_results"] == [{"owner": "ac_fit_ap_resources", "status": "QUEUED"}]
        assert accepted.json()["aggregate_reserved_owners"] == ["ac_fit_ap_resources"]
        first_generation = accepted.json()["cycle"]["generation"]
        try:
            def first_round():
                cycle = get("/status")["cycle"]
                assert cycle["state"] != "FAILED", (cycle, addresses, owner.batch.snapshot())
                return cycle["rounds_completed"] == 1
            wait_until(first_round)
            assert not owner.batch.busy
            assert_private_prepare_refused("a" * 32)
            with pytest.raises(PermissionError):
                owner.start_batch("d" * 32, direct_targets)
            assert start(selection).status_code == 409
            assert stop(first_generation + 1).status_code == 409
            wait_until(lambda: owner.batch.snapshot(summary=True)["status"] == "drain_unconfirmed")
            cycle = wait_until(lambda: (row if (row := get("/status")["cycle"])["state"] == "FAILED" else None))
            assert (cycle["rounds_started"], cycle["rounds_completed"], cycle["fault"]) == (3, 2, "AC_RESOURCE_ROUND_INCOMPLETE")
            assert addresses == [target["address"]] * 3
            pending = owner.batch.snapshot()["items"][0]
            assert owner.batch.scheduler.budget_snapshot()["reserved_raw_bytes"] > 0
            assert stop(first_generation).status_code == 202
            assert get("/status")["cycle"]["local_stop_pending"]
            assert_private_prepare_refused("b" * 32)
            close_confirmed.set()
            drained = stop(first_generation)
            assert drained.status_code == 200, drained.text
            assert drained.json()["cycle"]["state"] == "STOPPED"
            assert drained.json()["aggregate_reserved_owners"] == []
            assert owner.batch.scheduler.budget_snapshot()["reserved_raw_bytes"] == 0
            assert runtime.collector_guard_drained
        finally:
            close_confirmed.set()

        tasks = next(row for row in get("/tasks")["other_runs"] if row["owner"] == "ac_fit_ap_resources")["tasks"]
        assert [row["state"] for row in tasks].count("COMPLETED") == 2
        assert next(row for row in tasks if str(row["task_id"]) == str(pending["task_id"]))["state"] == "FAILED"
        completed = [row for row in tasks if row["state"] == "COMPLETED"]
        assert len({row["task_id"] for row in completed}) == 2
        for row in completed:
            task_id = str(row["task_id"])
            history = client.get("/api/v2/integer/collection-history", params=catalog_scope | {
                "operation": "AC_FIT_AP_RESOURCES", "device_id": str(ac_id), "address_id": str(address_id),
                "task_id": task_id, "collection_id": str(row["session_id"]), "role": "BACKUP",
            }, headers=headers)
            assert history.status_code == 200, history.text
            assert [str(item["task_id"]) for item in history.json()["items"]] == [task_id]
            original = client.get(f"/api/v2/integer/collection-history/{task_id}/raw", params=catalog_scope, headers=headers)
            assert original.status_code == 200 and json.loads(original.content) == _OUTPUTS

        successor = private("prepare-runtime-collection", "a" * 32, address_id)
        assert successor["status"] == "prepared" and successor["scope"]["role"] == "BACKUP"
        assert private("cancel-runtime-collection", "a" * 32)["status"] == "cancelled"
        owner.start_batch("d" * 32, direct_targets)
        assert stop(first_generation).status_code == 409
        wait_until(lambda: owner.batch.snapshot(summary=True, group="d" * 32)["status"] == "completed")
        assert addresses == [target["address"]] * 4


def test_ac_batch_stop_does_not_return_or_cancel_a_successor(ordinary, monkeypatch):
    from time import monotonic, sleep

    from netconsole.backend.v2_product_ac_resource_batch import parse_targets

    site, runtime = ordinary.site, ordinary.runtime

    def target(name, address):
        ac_id = site.register_device(name, kind="ac")
        address_id = site.register_management_address(ac_id, "PRIMARY", address)
        return {"ac_id": str(ac_id), "address_id": str(address_id), "role": "PRIMARY", "address": address}

    original_targets = parse_targets([target("Original AC", "192.0.2.81")])
    successor_targets = parse_targets([target("Successor AC", "192.0.2.82")])
    budget = ResourceBudget()
    owner = ProductRuntimeAcResourceCoordinator(
        runtime, "AC_FIT_AP_RESOURCES", budget=budget, sample=lambda: ResourceSample(budget.disk_soft_bytes + 1),
    )

    @contextmanager
    def live_scope(enrollment, **kwargs):
        view = _ReadOnlySite(site.directory, site.site_id, Event(), domains=("static",))
        try:
            yield view
        finally:
            view.closed.set()

    monkeypatch.setattr(product, "open_pinned_live_static_catalog_scope", live_scope)
    original, successor = "a" * 32, "b" * 32
    session_token = "b" * 32
    with product.open_v2_persistent_catalog(
        runtime.enrollment, session_token=session_token, launch_id=ordinary.launch,
        live_static_enrollment=runtime.live_static_enrollment, runtime_admission=runtime,
        runtime_finite_owners={"AC_FIT_AP_RESOURCES": owner},
    ) as app, TestClient(app) as client:
        batch = owner.batch

        def wait_for_finish():
            deadline = monotonic() + 5
            while batch.busy and monotonic() < deadline:
                sleep(.01)
            assert not batch.busy

        def stop_original():
            return client.post(
                "/api/v2/integer/catalog/ac-fit-ap-resources/batch/stop",
                params={"site_id": str(site.site_id), "requested_launch_id": ordinary.launch, "batch_id": original},
                headers={DESKTOP_SESSION_HEADER: session_token},
            )

        owner.start_batch(original, original_targets)
        wait_for_finish()
        first_stop = stop_original()
        repeated_stop = stop_original()
        assert first_stop.status_code == repeated_stop.status_code == 200
        assert first_stop.json() == repeated_stop.json()
        assert repeated_stop.json()["batch_id"] == original

        entered, release = Event(), Event()
        recover = batch.recover
        credential_key = batch._credential_key

        def hold_successor_preflight(store, selected):
            if selected == successor_targets[0]:
                entered.set()
                assert release.wait(10), "successor preflight was not released"
            return credential_key(store, selected)

        def start_successor_after_recover(group=None):
            drained = recover(group)
            if group == original:
                assert drained
                owner.start_batch(successor, successor_targets)
                assert entered.wait(5), "successor preflight did not start"
            return drained

        try:
            with monkeypatch.context() as patch:
                patch.setattr(batch, "_credential_key", hold_successor_preflight)
                patch.setattr(batch, "recover", start_successor_after_recover)
                raced_stop = stop_original()
            for response in (raced_stop, stop_original()):
                assert response.status_code == 409, response.text
                assert response.headers["cache-control"] == "no-store"
            assert not batch._stop.is_set()
            assert batch.snapshot(summary=True) == {"batch_id": successor, "status": "preflight"}
        finally:
            release.set()
            wait_for_finish()


def test_native_ac_cold_current_refuses_unconfirmed_projection(ordinary,enrolled_fit_ap,monkeypatch):
    from netconsole.repositories.v2_persistent_collection_tasks import read_collection_task,read_collection_raw_evidence
    f=ordinary;site,old,*_=enrolled_fit_ap;ac=old.request.ac_id
    address=site.register_management_address(ac,"BACKUP","192.0.2.45")
    for module in (raw,fixed):
        monkeypatch.setattr(module,"pin_persistent_windows_root",admission_module.pin_persistent_windows_root)
        monkeypatch.setattr(module,"_reserve_persistent_v2_collector",admission_module._reserve_persistent_v2_collector)
    monkeypatch.setattr(raw,"runtime_mode",lambda:RuntimeMode.DESKTOP)
    monkeypatch.setattr(capture,"runtime_mode",lambda:RuntimeMode.DESKTOP)
    original=raw._publish_approved_empty_pair
    monkeypatch.setattr(raw,"_publish_approved_empty_pair",lambda *a,**kw:original(*a,**kw,write_and_flush=lambda p,b:p.write_bytes(b)))
    class Host:
        host="192.0.2.45"
        def send_command_timing(self,command,**kw):return _OUTPUTS[command]
    @contextmanager
    def session(slot,*,credential_provider,**kw):
        assert credential_provider(slot).slot==slot
        yield Host()
    monkeypatch.setattr(fixed,"open_native_ac_resource_ssh_session",session)
    @contextmanager
    def live_scope(enrollment,**kwargs):
        view=_ReadOnlySite(site.directory,site.site_id,Event(),domains=("static",))
        try:yield view
        finally:view.closed.set()
    monkeypatch.setattr(product,"open_pinned_live_static_catalog_scope",live_scope)
    budget=ResourceBudget()
    def new_owner(runtime):
        return ProductRuntimeAcResourceCoordinator(runtime,"AC_FIT_AP_RESOURCES",budget=budget,
            sample=lambda:ResourceSample(budget.disk_soft_bytes+1))
    def prepare(owner,token):
        scope=owner.prepare(ac,address,token)
        owner.provide(token,scope,22,"fixture","synthetic")
    owner=new_owner(f.runtime)
    def open_app(runtime,coord):
        return product.open_v2_persistent_catalog(runtime.enrollment,session_token="b"*32,launch_id=runtime.launch_id,
            live_static_enrollment=runtime.live_static_enrollment,runtime_admission=runtime,
            runtime_finite_owners={"AC_FIT_AP_RESOURCES":coord})
    path="/api/v2/integer/catalog/ac-fit-ap-resources"
    params={"site_id":str(site.site_id),"requested_launch_id":f.launch,"ac_id":str(ac),"address_id":str(address)}
    headers={DESKTOP_SESSION_HEADER:"b"*32}
    prepare(owner,"b"*32)
    with open_app(f.runtime,owner) as app,TestClient(app) as client:
        first=client.post(path+"/collect",params=params,headers=headers|{"x-netconsole-ac-resource-request":"b"*32})
        assert first.status_code==200 and first.json()["status"]=="observed"
        first_task=int(first.json()["task_id"])
        assert client.get(path,params=params,headers=headers).json()["items"][0]["ap_name"]=="AP-01"
        with f.runtime.hold_site() as (native_site,_,__):
            prior=read_collection_raw_evidence(native_site,first_task)
        publish=fixed.publish_approved_ac_resources
        def publish_legacy_projection_then_fail(projection, *, admission, stop):
            # Model an observation left by the former split-commit writer.
            # The cold reader must still refuse this persisted legacy shape.
            from netconsole.repositories.v2_persistent_fit_ap_resources import publish_fit_ap_resource_snapshot

            with raw._reserve_persistent_v2_collector(
                projection.reservation, approved_static_file_id=projection.static_file_id,
            ) as view:
                assert publish_fit_ap_resource_snapshot(
                    view, task_id=admission.task_id, session_id=admission.session_id,
                    ac_id=admission.device_id, address_id=admission.address_id,
                    source_id=admission.source_id, generation_id=admission.generation_id,
                    observed_at_ns=projection.observed_at_ns, evidence=projection.raw_sha256,
                    resources=list(projection.resources),
                ) == 1
            raise OSError("injected legacy post-projection shutdown")

        monkeypatch.setattr(fixed, "publish_approved_ac_resources", publish_legacy_projection_then_fail)
        prepare(owner,"c"*32)
        failed=client.post(path+"/collect",params=params,headers=headers|{"x-netconsole-ac-resource-request":"c"*32})
        assert failed.status_code==200 and failed.json()["status"]=="raw_only",failed.text
        failed_task=int(failed.json()["task_id"])
        with f.runtime.hold_site() as (native_site,_,__):
            assert read_collection_task(native_site,failed_task).state=="RAW_ONLY"
            retained=read_collection_raw_evidence(native_site,failed_task)
            assert retained[0].outcome=="RAW_ONLY" and retained[1]
        with closing(site._open("history")) as db:
            assert db.execute("SELECT count(*) FROM fit_ap_resource_facts WHERE task_id=?",(failed_task,)).fetchone()==(1,)
    reopened=admission_module.ProductRuntimeAdmission(f.runtime._selection,f.runtime._receipt,"d"*32)
    cold=new_owner(reopened)
    before={p:p.read_bytes() for p in site.directory.rglob("*") if p.is_file()}
    with open_app(reopened,cold) as app,TestClient(app) as client:
        response=client.get(path,params=params|{"requested_launch_id":reopened.launch_id},headers=headers)
        assert response.status_code==503,response.text
        with reopened.hold_site() as (native_site,_,__):
            assert read_collection_raw_evidence(native_site,first_task)==prior
            assert read_collection_raw_evidence(native_site,failed_task)==retained
    assert all(p.read_bytes()==value for p,value in before.items())
    # No auto-repair. A later explicitly invoked completed native collection
    # may establish a new Current; both earlier Raw records remain unchanged.
    monkeypatch.setattr(fixed,"publish_approved_ac_resources",publish)
    final=admission_module.ProductRuntimeAdmission(f.runtime._selection,f.runtime._receipt,"e"*32)
    recovered=new_owner(final)
    prepare(recovered,"d"*32)
    query=params|{"requested_launch_id":final.launch_id}
    with open_app(final,recovered) as app,TestClient(app) as client:
        third=client.post(path+"/collect",params=query,headers=headers|{"x-netconsole-ac-resource-request":"d"*32})
        assert third.status_code==200 and third.json()["status"]=="observed",third.text
        assert client.get(path,params=query,headers=headers).json()["items"][0]["ap_name"]=="AP-01"
        with final.hold_site() as (native_site,_,__):
            assert read_collection_raw_evidence(native_site,first_task)==prior
            assert read_collection_raw_evidence(native_site,failed_task)==retained


def test_native_fit_ap_detail_requires_current_assignment_after_cold_reopen(ordinary, enrolled_fit_ap, monkeypatch):  # noqa: F811
    from netconsole.core.v2_integer_identity import SourceDeviceKey
    from netconsole.repositories.v2_persistent_device_metadata import write_device_metadata
    from netconsole.repositories.v2_persistent_fit_ap_assignment import replace_fit_ap_controller
    from netconsole.repositories.v2_persistent_switch_lldp import _publish_verified_switch_lldp

    site, original_target, _, peer_keys, other_ac, *_ = enrolled_fit_ap
    ap = original_target.request.fit_ap_id
    ac = original_target.request.ac_id
    address = site.register_management_address(ac, "BACKUP", "192.0.2.45")
    site.register_management_address(other_ac, "PRIMARY", "192.0.2.46")
    write_device_metadata(site, ap, vendor=None, model=None, serial="SN-01", expected_updated_at_ns=None)

    station = site.register_organization("TEST station", "station")
    site.register_management_address(ap, "PRIMARY", "192.0.2.41")
    switch = site.register_device("TEST trackside switch", kind="switch", org_id=station)
    switch_address = site.register_management_address(switch, "PRIMARY", "192.0.2.47")
    peer = peer_keys[0]
    site.bind_source_device(SourceDeviceKey(peer.source_id, peer.generation_id, 50), switch)
    with ordinary.runtime.hold_site() as (view, _, __):
        _publish_verified_switch_lldp(view, (switch, switch_address, peer.source_id, peer.generation_id,
            105, "a" * 64, '[{"local_interface":"GE1/0/1","neighbor_ip":"192.0.2.41","neighbor_mac":"00:11:22:33:44:55"}]'))
    for module in (raw, fixed):
        monkeypatch.setattr(module, "pin_persistent_windows_root", admission_module.pin_persistent_windows_root)
        monkeypatch.setattr(module, "_reserve_persistent_v2_collector", admission_module._reserve_persistent_v2_collector)
    monkeypatch.setattr(raw, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    monkeypatch.setattr(capture, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    publish_pair = raw._publish_approved_empty_pair
    monkeypatch.setattr(raw, "_publish_approved_empty_pair", lambda *args, **kwargs: publish_pair(
        *args, **kwargs, write_and_flush=lambda path, body: path.write_bytes(body),
    ))

    class Host:
        host = "192.0.2.45"

        def send_command_timing(self, command, **_kwargs):
            return _OUTPUTS[command].replace("AP-01", "same name AP")

    @contextmanager
    def session(*_args, **_kwargs):
        yield Host()

    @contextmanager
    def live_scope(*_args, **_kwargs):
        view = _ReadOnlySite(site.directory, site.site_id, Event(), domains=("static",))
        try:
            yield view
        finally:
            view.closed.set()

    monkeypatch.setattr(fixed, "open_native_ac_resource_ssh_session", session)
    monkeypatch.setattr(product, "open_pinned_live_static_catalog_scope", live_scope)
    budget = ResourceBudget()
    path = "/api/v2/integer/catalog/ac-fit-ap-resources"
    headers = {DESKTOP_SESSION_HEADER: "b" * 32}

    @contextmanager
    def open_client(runtime):
        owner = ProductRuntimeAcResourceCoordinator(runtime, "AC_FIT_AP_RESOURCES", budget=budget,
            sample=lambda: ResourceSample(budget.disk_soft_bytes + 1))
        params = {"site_id": str(site.site_id), "requested_launch_id": runtime.launch_id,
                  "ac_id": str(ac), "address_id": str(address)}
        with product.open_v2_persistent_catalog(runtime.enrollment, session_token="b" * 32,
            launch_id=runtime.launch_id, live_static_enrollment=runtime.live_static_enrollment,
            runtime_admission=runtime, runtime_finite_owners={"AC_FIT_AP_RESOURCES": owner}) as app, TestClient(app) as client:
            yield owner, client, params

    def collect(owner, client, params, dispatch):
        scope = owner.prepare(ac, address, dispatch)
        owner.provide(dispatch, scope, 22, "fixture", "synthetic")
        response = client.post(path + "/collect", params=params,
            headers=headers | {"x-netconsole-ac-resource-request": dispatch})
        assert response.status_code == 200 and response.json()["status"] == "observed", response.text
        return int(response.json()["task_id"])

    def detail(client, params):
        response = client.get(path + "/detail", params=params | {"fit_ap_id": str(ap)}, headers=headers)
        assert response.status_code == 200, response.text
        return response.json()

    def trackside_counts(client, params):
        response = client.get("/api/v2/integer/catalog/trackside-ap/summary", params={
            key: params[key] for key in ("site_id", "requested_launch_id")
        }, headers=headers)
        assert response.status_code == 200, response.text
        summary = response.json()
        return summary["last_reported_online_count"], summary["last_reported_offline_count"], summary["unknown_count"]

    with open_client(ordinary.runtime) as (owner, client, params):
        prior_task = collect(owner, client, params, "b" * 32)
        assert detail(client, params)["status"] == "observed"
        assert trackside_counts(client, params) == (1, 0, 1)
        prior_raw = owner.read_collection_evidence(prior_task).payload
        fingerprint = capture.fit_ap_serial_fingerprint("SN-01")
        assert capture.read_capture_fit_ap_identity_periods(json.loads(prior_raw))[fingerprint] == (ap, 0)

    replace_fit_ap_controller(site, ap, "same name AP", None, other_ac, "same name AC", None,
                              "192.0.2.46", None, expected_ac_id=ac, expected_assignment_period=0)
    replace_fit_ap_controller(site, ap, "same name AP", None, ac, "same name AC", None,
                              "192.0.2.44", "192.0.2.45", expected_ac_id=other_ac, expected_assignment_period=1)
    runtime = ordinary.runtime
    reopened = admission_module.ProductRuntimeAdmission(runtime._selection, runtime._receipt, "d" * 32)
    with open_client(reopened) as (owner, client, params):
        prior = detail(client, params)
        assert (prior["status"], prior["reason"], prior["resource"]) == ("unknown", "ap_assignment_unconfirmed", None)
        assert client.get(path, params=params, headers=headers).json()["items"][0]["state_raw"] == "R/M"
        assert trackside_counts(client, params) == (0, 0, 2)
        task = collect(owner, client, params, "c" * 32)
        observed = detail(client, params)
        assert observed["status"] == "observed" and observed["resource"]["state_raw"] == "R/M"
        assert trackside_counts(client, params) == (1, 0, 1)
        payload = owner.read_collection_evidence(task).payload
        assert capture.read_capture_fit_ap_identity_periods(json.loads(payload))[fingerprint] == (ap, 2)
        assert capture.read_capture_fit_ap_identities(json.loads(payload))[fingerprint] == ap
        with reopened.hold_site() as (view, _, __):
            assert collection_tasks.read_collection_raw_evidence(view, prior_task)[1] == prior_raw


@pytest.mark.parametrize("exit_state", ["RUNNING", "DISPATCH_CLAIMED"])
def test_ordinary_ac_resource_hard_exit_cold_reopen_fails_closed(tmp_path, exit_state):
    """Hard-exit a real owner in a child, then cold-read Tasks and History.

    The child uses the existing synthetic native-handle adapter. It proves owner
    lifecycle and SQLite persistence across processes, while actual Windows handle
    behavior remains outside this test's claim.
    """
    state_path = tmp_path / "ac-owner-hard-exit.json"
    repo = Path(__file__).resolve().parents[1]
    env = os.environ | {
        "NETCONSOLE_AC_OWNER_HARD_EXIT_CHILD": exit_state,
        "NETCONSOLE_AC_OWNER_HARD_EXIT_STATE": str(state_path),
        "PYTHONPATH": os.pathsep.join((str(repo / "src"), str(repo / "tests"))),
    }
    process = subprocess.run(
        [sys.executable, "-m", "pytest", "-q",
         "tests/test_v2_product_runtime_ac_resources.py::test_ac_owner_hard_exit_child"],
        cwd=repo, env=env, capture_output=True, text=True, encoding="utf-8", timeout=60, check=False,
    )
    assert process.returncode == 79, process.stdout + process.stderr
    state = json.loads(state_path.read_text(encoding="utf-8"))
    view = _ReadOnlySite(Path(state["site_directory"]), int(state["site_id"]), Event())
    try:
        if exit_state == "DISPATCH_CLAIMED":
            from netconsole.backend.v2_persistent_ac_resources import _read_prior_batch

            @contextmanager
            def hold_prior_site():
                yield view, None, None

            task = collection_tasks.read_collection_task(view, int(state["task_id"]))
            assert task.state == "DISPATCH_CLAIMED"
            assert collection_tasks.read_collection_history_task(view, task.task_id) is None
            recovered = _read_prior_batch(SimpleNamespace(hold_site=hold_prior_site), state["launch_id"], state["batch_id"])
            assert recovered["status"] == "drain_unconfirmed"
            row, = recovered["items"]
            assert (row["task_id"], row["session_id"], row["raw_receipt_sha256"], row["state"]) == (
                str(task.task_id), str(task.session_id), None, "drain_unconfirmed",
            )
            assert collection_tasks.read_collection_task(view, task.task_id) == task
            assert collection_tasks.read_collection_history_task(view, task.task_id) is None
            return

        @contextmanager
        def hold_site(*, exclusive=False):
            assert exclusive
            yield view, None, None

        @contextmanager
        def hold_local_source(_site):
            yield SimpleNamespace(source_id=state["source_id"], generation_id=state["generation_id"])

        runtime = SimpleNamespace(hold_site=hold_site, hold_local_source=hold_local_source)
        recovered, unconfirmed = recover_prior_ac_resource_tasks(runtime)
        assert (recovered, unconfirmed) == (1, 0)
        pending = collection_tasks.read_collection_task(view, int(state["task_id"]))
        assert pending is not None
        assert (pending.state, pending.outcome) == ("FAILED", "FAILED")
        assert pending.completed_at_ns is not None
        history = collection_tasks.read_collection_history_task(view, pending.task_id)
        assert history is not None
        assert (history.task_id, history.session_id, history.site_id, history.operation, history.outcome) == (
            pending.task_id, pending.session_id, view.site_id, "AC_FIT_AP_RESOURCES", "FAILED",
        )
        with closing(view._open("tasks")) as db:
            assert db.execute("SELECT error_code FROM collection_admissions WHERE task_id=?",
                              (pending.task_id,)).fetchone() == ("OWNER_EXITED_BEFORE_TERMINAL",)
        assert (history.raw_locator, history.raw_receipt_sha256, history.raw_file_id, history.receipt_file_id) == (
            None, None, None, None,
        )
        with closing(view._open("history")) as db:
            assert db.execute("SELECT task_id FROM fit_ap_resource_facts WHERE task_id=?",
                              (pending.task_id,)).fetchone() is None
        raw_folder = Path(state["site_directory"]) / "raw" / "ac_fit_ap_resources" / f"session-{pending.session_id}"
        assert (raw_folder / "1.raw").is_file()
        assert (raw_folder / "1.receipt").is_file()
    finally:
        view.closed.set()


@pytest.mark.parametrize("stale_state", ["ADMITTED", "DISPATCH_CLAIMED", "RUNNING"])
def test_product_runtime_admission_startup_recovers_stale_ac_task(ordinary, enrolled_fit_ap, monkeypatch, stale_state):  # noqa: F811
    owner, _ = _prepare_recovery_test_owner(ordinary, enrolled_fit_ap, monkeypatch)
    admission = owner._runtime_binding.admission
    with ordinary.runtime.hold_site() as (site, _, __):
        if stale_state != "ADMITTED":
            collection_tasks.transition_collection_task(
                site, admission, expected="ADMITTED", state="DISPATCH_CLAIMED",
            )
        if stale_state == "RUNNING":
            collection_tasks.transition_collection_task(site, admission, expected="DISPATCH_CLAIMED", state="RUNNING")
        assert collection_tasks.read_collection_task(site, admission.task_id).state == stale_state
        assert collection_tasks.read_collection_history_task(site, admission.task_id) is None
    assert ordinary.runtime.collector_guard_drained

    fresh = admission_module.ProductRuntimeAdmission(
        ordinary.runtime._selection, ordinary.runtime._receipt, "8" * 32,
    )
    with fresh.hold_site() as (site, _, __):
        task = collection_tasks.read_collection_task(site, admission.task_id)
        history = collection_tasks.read_collection_history_task(site, admission.task_id)
        assert (task.state, task.outcome) == ("FAILED", "FAILED")
        assert (history.session_id, history.outcome, history.observed_at_ns) == (
            admission.session_id, "FAILED", task.completed_at_ns,
        )


def test_ac_recovery_cannot_finalize_task_while_owner_guard_is_held(ordinary, enrolled_fit_ap, monkeypatch):  # noqa: F811
    runtime = ordinary.runtime
    owner, dispatch = _prepare_recovery_test_owner(ordinary, enrolled_fit_ap, monkeypatch)
    original_reserve = admission_module._reserve_persistent_v2_collector
    denied = []

    @contextmanager
    def reserve(reservation, **kwargs):
        # The fixture emulates native opens. Add the native sharing conflict
        # when the running owner's broker still has the pinned guard open.
        if reservation.runtime_guard is None and not runtime.collector_guard_drained:
            denied.append(reservation.guard_file_id)
            raise PermissionError("active owner holds the collector guard")
        with original_reserve(reservation, **kwargs) as site:
            yield site

    def capture_while_guard_is_held(*_args, **_kwargs):
        assert not runtime.collector_guard_drained
        task_id = owner.last_task_id
        with runtime.hold_site() as (site, _, __):
            before = collection_tasks.read_collection_task(site, task_id)
        assert (before.state, before.outcome, before.completed_at_ns) == ("RUNNING", None, None)
        assert recover_prior_ac_resource_tasks(runtime) == (0, 1)
        assert denied == [runtime.pins.reservation.guard_file_id]
        with runtime.hold_site() as (site, _, __):
            assert collection_tasks.read_collection_task(site, task_id) == before
            assert collection_tasks.read_collection_history_task(site, task_id) is None
        raise ValueError("fixture ends capture after testing the guard")

    monkeypatch.setattr(admission_module, "_reserve_persistent_v2_collector", reserve)
    monkeypatch.setattr(fixed, "capture_approved_ac_resources", capture_while_guard_is_held)
    with pytest.raises(ValueError, match="fixture ends capture"):
        owner.run(dispatch_id=dispatch)
    assert runtime.collector_guard_drained


def test_ac_owner_terminalizes_task_when_running_transition_fails(ordinary, enrolled_fit_ap, monkeypatch):  # noqa: F811
    owner, dispatch = _prepare_recovery_test_owner(ordinary, enrolled_fit_ap, monkeypatch)
    original_transition = collection_tasks.transition_collection_task

    def fail_running_transition(site, admission, *, expected, state):
        if expected == "DISPATCH_CLAIMED" and state == "RUNNING":
            raise RuntimeError("injected RUNNING transition failure")
        return original_transition(site, admission, expected=expected, state=state)

    monkeypatch.setattr(fixed, "transition_collection_task", fail_running_transition)
    with pytest.raises(RuntimeError, match="injected RUNNING transition failure"):
        owner.run(dispatch_id=dispatch)

    with ordinary.runtime.hold_site() as (site, _, __):
        task = collection_tasks.read_collection_task(site, owner.last_task_id)
        history = collection_tasks.read_collection_history_task(site, owner.last_task_id)
    assert task is not None and (task.state, task.outcome) == ("FAILED", "FAILED")
    assert history is not None and (history.task_id, history.outcome) == (task.task_id, "FAILED")
    assert owner.unattended_state == "ATTEMPTED"
    assert owner.recover_dispatch()
    with closing(ordinary.site._open("history", writable=True)) as db, db:
        db.execute("DELETE FROM collection_history_index WHERE task_id=?", (task.task_id,))
    with pytest.raises(ValueError, match="no committed History row"):
        owner.recover_dispatch()


def _prepare_recovery_test_owner(ordinary_fixture, enrolled_fixture, monkeypatch, *, ordinary_origin=None):
    site, old, *_ = enrolled_fixture
    ac = old.request.ac_id
    address = site.register_management_address(ac, "BACKUP", "192.0.2.45")
    for module in (raw, fixed):
        monkeypatch.setattr(module, "pin_persistent_windows_root", admission_module.pin_persistent_windows_root)
        monkeypatch.setattr(module, "_reserve_persistent_v2_collector", admission_module._reserve_persistent_v2_collector)
    monkeypatch.setattr(raw, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    monkeypatch.setattr(capture, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    @contextmanager
    def synthetic_session(*_args, **_kwargs):
        yield SimpleNamespace(host="192.0.2.45")
    monkeypatch.setattr(fixed, "open_native_ac_resource_ssh_session", synthetic_session)
    coordinator = ProductRuntimeAcResourceCoordinator(
        ordinary_fixture.runtime, "AC_FIT_AP_RESOURCES", budget=ResourceBudget(),
        sample=lambda: ResourceSample(1 << 40),
    )
    request_id = "f" * 32
    if ordinary_origin is not None:
        owner = coordinator._make_owner(
            ac, address, batch_preparation=True, ordinary_origin=ordinary_origin,
            expected_batch_endpoint=("BACKUP", "192.0.2.45"),
        )
        owner.pending.supply(owner.pending.scope, 22, "fixture", "synthetic", request_id)
        return owner, request_id
    scope = coordinator.prepare(ac, address, request_id)
    coordinator.provide(request_id, scope, 22, "fixture", "synthetic")
    return coordinator._prepared[request_id].owner, request_id


@pytest.mark.parametrize(("prior_state", "evidence", "expected"), [
    ("ADMITTED", "empty", "CANCELLED"),
    ("DISPATCH_CLAIMED", "empty", "FAILED"),
    ("DISPATCH_CLAIMED", "partial_raw", None),
    ("RUNNING", "partial_raw", "FAILED"),
    ("RUNNING", "partial_receipt", "FAILED"),
    ("RUNNING", "sealed", "RAW_ONLY"),
    ("RUNNING", "wrong_receipt", None),
    ("ADMITTED", "wrong_launch", None),
    ("ADMITTED", "history_conflict", None),
])
def test_ordinary_ac_batch_cold_recovery_preserves_exact_evidence(
    ordinary, enrolled_fit_ap, monkeypatch, prior_state, evidence, expected,
):
    from dataclasses import replace
    from hashlib import sha256
    from time import time_ns

    from netconsole.repositories.v2_ac_resource_batch_origins import AcResourceBatchOrigin

    runtime = ordinary.runtime
    if evidence == "sealed":
        previous, dispatch_id = _prepare_recovery_test_owner(ordinary, enrolled_fit_ap, monkeypatch)

        @contextmanager
        def observed_session(*_args, **_kwargs):
            yield SimpleNamespace(host="192.0.2.45", send_command_timing=lambda command, **_: _OUTPUTS[command])

        publish = raw._publish_approved_empty_pair
        with monkeypatch.context() as patch:
            patch.setattr(fixed, "open_native_ac_resource_ssh_session", observed_session)
            patch.setattr(raw, "_publish_approved_empty_pair", lambda *args, **kwargs: publish(
                *args, **kwargs, write_and_flush=lambda path, data: path.write_bytes(data),
            ))
            previous.run(dispatch_id=dispatch_id)
    origin = AcResourceBatchOrigin("d" * 32, 1, 1)
    owner, _ = _prepare_recovery_test_owner(ordinary, enrolled_fit_ap, monkeypatch, ordinary_origin=origin)
    binding = owner._runtime_binding
    admission = binding.admission
    scope = {"ac_id": admission.device_id, "address_id": admission.address_id}
    folder = ordinary.site.directory / "raw" / "ac_fit_ap_resources" / f"session-{admission.session_id}"
    raw_path, receipt_path = folder / "1.raw", folder / "1.receipt"
    payload = json.dumps(_OUTPUTS, sort_keys=True, separators=(",", ":")).encode("ascii")
    with runtime.hold_site() as (site, _, __):
        if prior_state != "ADMITTED":
            collection_tasks.transition_collection_task(site, admission, expected="ADMITTED", state="DISPATCH_CLAIMED")
        if prior_state == "RUNNING":
            collection_tasks.transition_collection_task(site, admission, expected="DISPATCH_CLAIMED", state="RUNNING")
        before = collection_tasks.read_collection_task(site, admission.task_id)
        current = read_fit_ap_resource_current(site, **scope)
        if evidence == "sealed":
            assert current["status"] == "observed" and current["items"]
        if evidence == "history_conflict":
            collection_tasks.finish_collection_task(site, admission, outcome="FAILED", advance_task_state=False)
        prior_history = collection_tasks.read_collection_history_task(site, admission.task_id)
    if evidence in {"partial_raw", "partial_receipt", "sealed", "wrong_receipt"}:
        raw_path.write_bytes(payload[:12] if evidence == "partial_raw" else payload)
    if evidence in {"partial_receipt", "sealed", "wrong_receipt"}:
        exact = binding.slot.capture
        claimed = replace(exact, address_id=exact.address_id + 1) if evidence == "wrong_receipt" else exact
        receipt = raw._receipt(claimed, admission.session_id, payload, time_ns())
        receipt_path.write_bytes(receipt[:12] if evidence == "partial_receipt" else receipt)
    original_raw = raw_path.read_bytes(), receipt_path.read_bytes()
    witness = "7" * 32 if evidence == "wrong_launch" else runtime.launch_id
    # F163 establishes this predecessor in the production launcher. The fixture
    # supplies the result to exercise the real admission startup and recovery.
    fresh_launch = "8" * 32
    monkeypatch.setattr(admission_module.ProductRuntimeAdmission, "recovered_writer_launch_id", property(
        lambda self: witness if self.launch_id == fresh_launch else None,
    ), raising=False)
    fresh = admission_module.ProductRuntimeAdmission(runtime._selection, runtime._receipt, fresh_launch)
    with fresh.hold_site() as (site, _, __):
        history = collection_tasks.read_collection_history_task(site, admission.task_id)
        assert read_fit_ap_resource_current(site, **scope) == current
        with closing(site._open("history")) as db:
            assert not db.execute("SELECT 1 FROM fit_ap_resource_facts WHERE task_id=? OR session_id=?",
                                  (admission.task_id, admission.session_id)).fetchone()
        if expected is None:
            with closing(site._open("tasks")) as db:
                assert db.execute("SELECT state FROM tasks WHERE task_id=?", (admission.task_id,)).fetchone() == (before.state,)
            assert history == prior_history
        else:
            terminal = collection_tasks.read_collection_task(site, admission.task_id)
            assert (terminal.task_id, terminal.session_id, terminal.state, terminal.outcome, terminal.fact_count) == (
                admission.task_id, admission.session_id, expected, expected, None,
            )
            assert (history.task_id, history.session_id, history.outcome, history.raw_receipt_sha256) == (
                terminal.task_id, terminal.session_id, terminal.outcome, terminal.raw_receipt_sha256,
            )
            assert terminal.raw_receipt_sha256 == (sha256(original_raw[1]).hexdigest() if expected == "RAW_ONLY" else None)
            with closing(site._open("tasks")) as db:
                error = db.execute("SELECT error_code FROM collection_admissions WHERE task_id=?", (admission.task_id,)).fetchone()
            assert error == (("OWNER_EXITED_BEFORE_DISPATCH" if expected == "CANCELLED"
                              else "OWNER_EXITED_BEFORE_TERMINAL"),)
    assert recover_prior_ac_resource_tasks(fresh) == ((0, 1) if expected is None else (0, 0))
    with fresh.hold_site() as (site, _, __):
        assert collection_tasks.read_collection_history_task(site, admission.task_id) == history
    assert (raw_path.read_bytes(), receipt_path.read_bytes()) == original_raw

    if expected != "RAW_ONLY":
        return

    @contextmanager
    def live_scope(_enrollment, **_kwargs):
        view = _ReadOnlySite(ordinary.site.directory, admission.site_id, Event(), domains=("static",))
        try:
            yield view
        finally:
            view.closed.set()

    monkeypatch.setattr(product, "open_pinned_live_static_catalog_scope", live_scope)
    fresh_owner = ProductRuntimeAcResourceCoordinator(
        fresh, "AC_FIT_AP_RESOURCES", budget=ResourceBudget(), sample=lambda: ResourceSample(1 << 40),
    )
    params = {"site_id": str(admission.site_id), "requested_launch_id": fresh.launch_id}
    headers = {DESKTOP_SESSION_HEADER: "b" * 32}
    with product.open_v2_persistent_catalog(
        fresh.enrollment, session_token="b" * 32, launch_id=fresh.launch_id,
        live_static_enrollment=fresh.live_static_enrollment, runtime_admission=fresh,
        runtime_finite_owners={"AC_FIT_AP_RESOURCES": fresh_owner},
    ) as app, TestClient(app) as client:
        batch = client.get("/api/v2/integer/catalog/ac-fit-ap-resources/batch/status", params=params | {
            "batch_launch_id": runtime.launch_id, "batch_id": origin.batch_id,
        }, headers=headers)
        assert batch.status_code == 200, batch.text
        item, = batch.json()["items"]
        assert (item["task_id"], item["session_id"], item["state"], item["fact_count"]) == (
            str(admission.task_id), str(admission.session_id), "raw_only", None,
        )
        replay = client.get(f"/api/v2/integer/tasks/history/{admission.task_id}/raw", params=params | {
            "session_id": str(admission.session_id), "receipt_sha256": item["raw_receipt_sha256"],
        }, headers=headers)
        assert replay.status_code == 200, replay.text
        assert replay.content == payload


def test_ac_owner_hard_exit_child(ordinary, enrolled_fit_ap, monkeypatch):  # noqa: F811
    """Child-only helper that exits at a committed state before native capture."""
    from netconsole.repositories.v2_ac_resource_batch_origins import AcResourceBatchOrigin

    exit_state = os.environ.get("NETCONSOLE_AC_OWNER_HARD_EXIT_CHILD")
    if exit_state not in {"RUNNING", "DISPATCH_CLAIMED"}:
        pytest.skip("child-process helper")
    f = ordinary
    site = f.site
    origin = AcResourceBatchOrigin("d" * 32, 1, 1) if exit_state == "DISPATCH_CLAIMED" else None
    owner, request_id = _prepare_recovery_test_owner(f, enrolled_fit_ap, monkeypatch, ordinary_origin=origin)

    def hard_exit(*_args, **_kwargs):
        with f.runtime.hold_site() as (native_site, _, __), f.runtime.hold_local_source(native_site) as identity:
            task = collection_tasks.read_collection_task(native_site, owner.last_task_id)
            assert task.state == exit_state
            source_id, generation_id = identity.source_id, identity.generation_id
        state_path = Path(os.environ["NETCONSOLE_AC_OWNER_HARD_EXIT_STATE"])
        state_path.write_text(json.dumps({
            "site_directory": str(site.directory), "site_id": str(site.site_id),
            "task_id": str(owner.last_task_id), "launch_id": f.launch,
            "source_id": source_id, "generation_id": generation_id,
            "batch_id": origin.batch_id if origin is not None else None,
        }), encoding="utf-8")
        os._exit(79)

    if exit_state == "DISPATCH_CLAIMED":
        original_transition = fixed.transition_collection_task

        def hard_exit_before_running(site, admission, *, expected, state):
            if (expected, state) == ("DISPATCH_CLAIMED", "RUNNING"):
                hard_exit()
            return original_transition(site, admission, expected=expected, state=state)

        monkeypatch.setattr(fixed, "transition_collection_task", hard_exit_before_running)
    else:
        monkeypatch.setattr(fixed, "capture_approved_ac_resources", hard_exit)
    owner.run(dispatch_id=request_id)
    pytest.fail("hard-exit hook was not reached")
def test_ac_parent_child_cold_unstarted_cancel_remains_unresolved(ordinary, enrolled_fit_ap):  # noqa: F811
    from netconsole.backend.v2_product_runtime_ac_resources import ParentChildUnresolved
    from netconsole.repositories.v2_persistent_collection_tasks import admit_collection_task, read_collection_task

    f = ordinary
    _, old, *_ = enrolled_fit_ap
    coordinator = ProductRuntimeAcResourceCoordinator(
        f.runtime, "AC_FIT_AP_RESOURCES", budget=ResourceBudget(), sample=lambda: ResourceSample(0),
    )
    with f.runtime.hold_site() as (active_site, _, __):
        with f.runtime.hold_local_source(active_site) as source:
            admission = admit_collection_task(
                active_site, operation="AC_FIT_AP_RESOURCES", session_id=None,
                source_id=source.source_id, generation_id=source.generation_id,
                device_id=old.request.ac_id, address_id=old.request.address_id, role=old.request.role,
            )
        unresolved = coordinator.cancel_unstarted_parent_child(admission.task_id, admission.session_id)
        assert type(unresolved) is ParentChildUnresolved
        assert (unresolved.task_id, unresolved.session_id, unresolved.state) == (
            admission.task_id, admission.session_id, "ADMITTED",
        )
        assert read_collection_task(active_site, admission.task_id).state == "ADMITTED"


def test_ac_parent_child_live_unstarted_cancel_returns_terminal_evidence(ordinary, enrolled_fit_ap, monkeypatch):  # noqa: F811
    owner, _ = _prepare_recovery_test_owner(ordinary, enrolled_fit_ap, monkeypatch)
    coordinator = object.__new__(ProductRuntimeAcResourceCoordinator)
    coordinator._admission = ordinary.runtime
    coordinator.operation = "AC_FIT_AP_RESOURCES"
    coordinator.batch = None
    coordinator._lock = RLock()
    coordinator._prepared = {
        "fixture": SimpleNamespace(request_id="fixture", owner=owner,
            device_id=owner._runtime_binding.admission.device_id,
            address_id=owner._runtime_binding.admission.address_id),
    }
    admission = owner._runtime_binding.admission
    evidence = coordinator.cancel_unstarted_parent_child(admission.task_id, admission.session_id)
    assert (evidence.task_id, evidence.session_id, evidence.outcome) == (
        admission.task_id, admission.session_id, "CANCELLED",
    )


def test_ac_parent_child_cold_read_rejects_tasks_history_terminal_mismatch(ordinary, enrolled_fit_ap):  # noqa: F811
    f = ordinary
    _, old, *_ = enrolled_fit_ap
    coordinator = ProductRuntimeAcResourceCoordinator(
        f.runtime, "AC_FIT_AP_RESOURCES", budget=ResourceBudget(), sample=lambda: ResourceSample(0),
    )
    with f.runtime.hold_site() as (active_site, _, __):
        with f.runtime.hold_local_source(active_site) as source:
            admission = collection_tasks.admit_collection_task(
                active_site, operation="AC_FIT_AP_RESOURCES", session_id=None,
                source_id=source.source_id, generation_id=source.generation_id,
                device_id=old.request.ac_id, address_id=old.request.address_id, role=old.request.role,
            )
        collection_tasks.finish_collection_task(
            active_site, admission, outcome="FAILED", error_code="fixture_failure",
        )
        task = collection_tasks.read_collection_task(active_site, admission.task_id)
    with closing(sqlite3.connect(active_site.directory / "history.sqlite3")) as db, db:
        db.execute(
            "UPDATE collection_history_index SET generation_id=? WHERE task_id=?",
            (task.task_id + 1000, admission.task_id),
        )

    with pytest.raises(PermissionError, match="Tasks and History evidence differs"):
        coordinator.read_parent_child(admission.task_id, admission.session_id)


@pytest.mark.parametrize("case", ["unprovisioned", "stopped-empty", "guard", "rollback", "missing-close",
                                  "claimed", "running", "raw", "partial-raw", "history", "fact", "activation"])
def test_resident_ac_cold_start_settles_only_proven_pre_dispatch(monkeypatch, tmp_path, enrolled, case):
    from test_v2_product_native_launch import launch_record, stage
    from test_v2_product_runtime_heartbeat import runtime_site_fixture, seed_runtime_heartbeat_catalog

    from netconsole.backend import v2_product_native_launch as native
    from netconsole.backend import v2_product_runtime_resident_plan as resident
    from netconsole.core.v2_unattended_plan_contract import AC_PLAN_FIELD
    from netconsole.repositories import v2_ac_resource_resident_origins as origins
    from netconsole.storage import v2_host_operator_approval as grants

    monkeypatch.setattr("test_v2_product_runtime_heartbeat.seed_runtime_heartbeat_catalog",
                        lambda directory: seed_runtime_heartbeat_catalog(directory, first_kind="ac"))
    runtime, leaf, control, _, protected = runtime_site_fixture(monkeypatch, tmp_path, enrolled, writable_receipt=True)
    for module in (resident, grants):
        monkeypatch.setattr(module, "_protected_profile", protected)
    for module in (native, resident, admission_module):
        monkeypatch.setattr(module, "_write_marker_handle", lambda path, data: path.write_bytes(data))
    event_pin, event_create = resident._pin_raw_object, resident._create_file

    def pin_event(control, path, held, **kwargs):
        handle, _ = event_pin(control, path, held, **kwargs)
        return handle, f"{path.stat().st_ino:032x}"

    def create_event(control, path, held, forbidden):
        handle, _ = event_create(control, path, held, forbidden)
        return handle, f"{path.stat().st_ino:032x}"

    monkeypatch.setattr(resident, "_pin_raw_object", pin_event)
    monkeypatch.setattr(resident, "_create_file", create_event)

    runtime.register_local_source(11, 22)
    receipt = runtime.static_receipt
    ticket, _ = stage(control, launch_record(receipt) | {"launch_id": runtime.launch_id})
    assert native.consume_product_native_launch(runtime._selection, receipt) == runtime.launch_id
    target = {"device_id": 11, "address_id": 22, "role": "BACKUP", "address": "127.0.0.1"}
    with runtime.hold_site() as (site, _, __), runtime.hold_local_source(site) as source:
        scope = {"source_id": source.source_id, "generation_id": source.generation_id}
    plan = {"site_id": runtime.enrollment.site_id, "syslog_enabled": False, "period_seconds": 3600,
            "quick_ping": [], "heartbeat": [], "mr_mesh_link": [], AC_PLAN_FIELD: [target]}
    binding = {"plan": plan, "syslog_revision": None, **scope}
    pending = runtime.append_resident_plan_event("START_PENDING", **binding)
    active = runtime.append_resident_plan_event("ACTIVE", prior=pending, **binding)
    capture = SimpleNamespace(ac_id=11, address_id=22, role="BACKUP", approved_address="127.0.0.1", **scope)
    with runtime.hold_site() as (site, root, held):
        admitted = origins.admit_resident_ac_resource(
            site, capture=capture, launch_id=runtime.launch_id, activation=active, batch_id="d" * 32,
        )
        if case in {"claimed", "running"}:
            collection_tasks.transition_collection_task(site, admitted, expected="ADMITTED", state="DISPATCH_CLAIMED")
        if case == "running":
            collection_tasks.transition_collection_task(site, admitted, expected="DISPATCH_CLAIMED", state="RUNNING")
        if case in {"stopped-empty", "raw", "partial-raw"}:
            admission_module.provision_finite_raw(
                root, site, held, operation_directory="ac_fit_ap_resources", session_id=admitted.session_id,
            )
        before = collection_tasks.read_collection_task(site, admitted.task_id)
    raw_dir = leaf / "raw" / "ac_fit_ap_resources" / f"session-{admitted.session_id}"
    if case == "raw":
        (raw_dir / "1.raw").write_bytes(b"unconfirmed acquisition evidence")
    if case == "partial-raw":
        (raw_dir / "1.receipt").unlink()
    if case == "activation":
        with closing(sqlite3.connect(leaf / "tasks.sqlite3")) as db, db:
            db.execute("UPDATE ac_resource_resident_origins SET activation_sha256=?", ("e" * 64,))
    identity = (admitted.task_id, admitted.session_id, site.site_id, admitted.operation,
                admitted.source_id, admitted.generation_id, admitted.device_id, admitted.address_id, admitted.role)
    with closing(sqlite3.connect(leaf / "history.sqlite3")) as db, db:
        if case == "history":
            db.execute("INSERT INTO collection_history_index VALUES (?,?,?,?,?,?,?,?,?,1,'FAILED',NULL,NULL,NULL,NULL,NULL)",
                       identity)
        if case == "fact":
            db.execute("INSERT INTO fit_ap_resource_facts VALUES (1,?,?,?,?,?,?,?,1,?,'[]')",
                       (admitted.task_id, admitted.session_id, site.site_id, admitted.device_id, admitted.address_id,
                        admitted.source_id, admitted.generation_id, "f" * 64))

    prior = runtime.append_resident_plan_event("STOP_REQUESTED", prior=active, **binding) if case == "stopped-empty" else active
    assert runtime.collector_guard_drained
    if case == "guard":
        successor = admission_module.ProductRuntimeAdmission(runtime._selection, receipt, "b" * 32)
    if case != "missing-close":
        native.persist_product_native_launch_closed(runtime._selection, receipt, runtime.launch_id)
    ticket.rename(control / f"product-native-launch-{runtime.launch_id}-retired.json")

    history_path = leaf / "history.sqlite3"
    raw_path = leaf / "raw"
    history_before = history_path.read_bytes()
    raw_before = {path: path.read_bytes() for path in raw_path.rglob("*") if path.is_file()}
    if case == "guard":
        with runtime.hold_site(exclusive=True) as (site, _, __):
            assert recover_prior_ac_resource_tasks(successor) == (0, 1)
            assert collection_tasks.read_collection_task(site, admitted.task_id) == before
            assert collection_tasks.read_collection_history_task(site, admitted.task_id) is None
    if case == "rollback":
        finish = origins._commit_collection_finish

        def interrupted_finish(*args, **kwargs):
            finish(*args, **kwargs)
            raise sqlite3.OperationalError("fixture interruption before commit")

        with monkeypatch.context() as interrupted:
            interrupted.setattr(origins, "_commit_collection_finish", interrupted_finish)
            first_attempt = admission_module.ProductRuntimeAdmission(runtime._selection, receipt, "c" * 32)
            with first_attempt.hold_site() as (site, _, __):
                assert collection_tasks.read_collection_task(site, admitted.task_id) == before
                assert collection_tasks.read_collection_history_task(site, admitted.task_id) is None
    successor = admission_module.ProductRuntimeAdmission(runtime._selection, receipt, "b" * 32)
    assert successor.read_resident_plan_intent() == prior
    with successor.hold_site() as (site, _, __):
        task = collection_tasks.read_collection_task(site, admitted.task_id)
        terminal = collection_tasks.read_collection_history_task(site, admitted.task_id)
    assert {path: path.read_bytes() for path in raw_path.rglob("*") if path.is_file()} == raw_before
    if case not in {"unprovisioned", "stopped-empty", "guard", "rollback"}:
        assert task == before and history_path.read_bytes() == history_before
        with pytest.raises(PermissionError):
            successor.append_resident_plan_event("RECOVERY_CLAIM", prior=prior, **binding)
        return

    assert (task.task_id, task.session_id, task.state, task.outcome) == (*identity[:2], "CANCELLED", "CANCELLED")
    assert (terminal.task_id, terminal.session_id, terminal.site_id, terminal.operation, terminal.source_id,
            terminal.generation_id, terminal.device_id, terminal.address_id, terminal.role) == identity
    assert (terminal.observed_at_ns, terminal.outcome, terminal.fact_count, terminal.raw_locator) == (
        task.completed_at_ns, "CANCELLED", None, None,
    )
    assert recover_prior_ac_resource_tasks(successor) == (0, 0)
    with closing(sqlite3.connect(leaf / "tasks.sqlite3")) as db:
        assert db.execute("SELECT session_id FROM sessions WHERE task_id=?", (admitted.task_id,)).fetchall() == [(admitted.session_id,)]
        assert db.execute("SELECT error_code FROM collection_admissions WHERE task_id=?", (admitted.task_id,)).fetchone() == (
            "OWNER_EXITED_BEFORE_DISPATCH",)
    with closing(sqlite3.connect(history_path)) as db:
        assert db.execute("SELECT count(*) FROM collection_history_index").fetchone() == (1,)
        assert db.execute("SELECT count(*) FROM fit_ap_resource_facts").fetchone() == (0,)
    transition = "REVOKED" if case == "stopped-empty" else "RECOVERY_CLAIM"
    assert successor.append_resident_plan_event(transition, prior=prior, **binding).action == transition


@pytest.mark.parametrize("claim_failure", [None, "before-write", "after-write"])
def test_saved_ground_ac_resumes_only_after_exact_native_close_and_terminals(monkeypatch, tmp_path, enrolled, claim_failure):
    from test_v2_product_heartbeat_approval import _wait
    from test_v2_product_native_launch import launch_record, stage
    from test_v2_product_runtime_heartbeat import runtime_site_fixture

    from netconsole.backend import v2_product_native_launch as native
    from netconsole.backend import v2_product_runtime_resident_plan as resident
    from netconsole.backend import v2_product_ssh_credentials as local_ssh
    from netconsole.storage import v2_host_operator_approval as grants

    runtime, leaf, control, pin, protected = runtime_site_fixture(monkeypatch, tmp_path, enrolled, writable_receipt=True)
    for module in (raw, fixed):
        monkeypatch.setattr(module, "pin_persistent_windows_root", pin)
    for module in (raw, capture):
        monkeypatch.setattr(module, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    for module in (resident, local_ssh, grants):
        monkeypatch.setattr(module, "_protected_profile", protected)
    for module in (native, resident, local_ssh, admission_module):
        monkeypatch.setattr(module, "_write_marker_handle", lambda path, data: path.write_bytes(data))
    monkeypatch.setattr(local_ssh, "protect_windows_data", lambda data, entropy: data[::-1])
    monkeypatch.setattr(local_ssh, "unprotect_windows_data", lambda data, entropy: data[::-1])
    publish = raw._publish_approved_empty_pair
    monkeypatch.setattr(raw, "_publish_approved_empty_pair", lambda *a, **kw: publish(
        *a, **kw, write_and_flush=lambda path, data: path.write_bytes(data),
    ))
    pin_event = resident._pin_raw_object
    def fixture_pin_event(control, path, held, **kwargs):
        handle, file_id = pin_event(control, path, held, **kwargs)
        return handle, "d" * 32 if path.name.startswith("unattended-resident-plan-") else file_id
    create_event = resident._create_file
    def fixture_create_event(control, path, held, forbidden):
        handle, _file_id = create_event(control, path, held, forbidden)
        return handle, "d" * 32
    monkeypatch.setattr(resident, "_pin_raw_object", fixture_pin_event)
    monkeypatch.setattr(resident, "_create_file", fixture_create_event)

    address, calls = "192.0.2.81", []
    @contextmanager
    def session(slot, *, credential_provider, **kwargs):
        assert credential_provider(slot).slot == slot
        calls.append(slot.capture.approved_address)
        yield SimpleNamespace(host=address, send_command_timing=lambda command, **kwargs: _OUTPUTS[command])
    monkeypatch.setattr(fixed, "open_native_ac_resource_ssh_session", session)
    @contextmanager
    def live_scope(enrollment, **kwargs):
        view = _ReadOnlySite(leaf, runtime.enrollment.site_id, Event(), domains=("static",))
        try:
            yield view
        finally:
            view.closed.set()
    monkeypatch.setattr(product, "open_pinned_live_static_catalog_scope", live_scope)
    budget = ResourceBudget()
    def open_catalog(admission):
        owner = ProductRuntimeAcResourceCoordinator(admission, "AC_FIT_AP_RESOURCES", budget=budget,
            sample=lambda: ResourceSample(budget.disk_soft_bytes + 1))
        return product.open_v2_persistent_catalog(admission.enrollment, session_token="a" * 32,
            launch_id=admission.launch_id, live_static_enrollment=admission.live_static_enrollment,
            runtime_admission=admission, runtime_finite_owners={"AC_FIT_AP_RESOURCES": owner})
    def scope(launch_id):
        return {"site_id": str(runtime.enrollment.site_id), "launch_id": launch_id}
    def origins():
        with closing(sqlite3.connect(leaf / "tasks.sqlite3")) as db:
            return db.execute("SELECT * FROM ac_resource_resident_origins ORDER BY task_id").fetchall()
    base = "/api/v2/integer"
    ground = base + "/unattended"
    headers = {DESKTOP_SESSION_HEADER: "a" * 32}
    def cycle(client, launch_id):
        status = client.get(ground + "/status", params=scope(launch_id), headers=headers)
        assert status.status_code == 200, status.text
        return status.json()["cycle"]

    def first_round_finished(client, launch_id):
        current = cycle(client, launch_id)
        return current["rounds_completed"] == 1 or current["state"] == "FAILED"

    initial_receipt = runtime.static_receipt
    ticket, _ = stage(control, launch_record(initial_receipt) | {"launch_id": runtime.launch_id})
    assert native.consume_product_native_launch(runtime._selection, initial_receipt) == runtime.launch_id
    with open_catalog(runtime) as app, TestClient(app) as client:
        params = scope(runtime.launch_id)
        with closing(sqlite3.connect(leaf / "static.sqlite3")) as db:
            line, = db.execute("SELECT line_org_id FROM site_profile").fetchone()
        created = client.post(base + "/catalog/devices", params={"site_id": params["site_id"]}, headers=headers, json={
            "name": "Ground AC", "kind": "ac", "org_id": str(line), "primary_address": "192.0.2.80", "backup_address": address,
        })
        assert created.status_code == 200, created.text
        ac_id = created.json()["device_id"]
        with closing(sqlite3.connect(leaf / "static.sqlite3")) as db:
            address_id, = db.execute("SELECT address_id FROM management_addresses WHERE device_id=? AND role='BACKUP'", (ac_id,)).fetchone()
        target = {"device_id": str(ac_id), "address_id": str(address_id), "role": "BACKUP", "address": address}
        plan = {"quick_ping_targets": [], "heartbeat_targets": [], "ac_resource_targets": [target],
                "syslog": False, "period_seconds": 3600}
        saved = client.put(ground + "/plan", params=params, headers=headers, json={
            "plan": plan, "expected_revision": None, "syslog_revision": None,
        })
        assert saved.status_code == 200, saved.text
        assert runtime.read_resident_plan_intent() is None and not calls
        source = client.post(base + "/runtime/local-source", params=params, headers=headers,
                             json={"device_id": "11", "address_id": "22"})
        assert source.status_code == 200, source.text
        local_ssh.ProductSshCredentialStore(runtime).save(ac_id, address_id, local_ssh.SshConfiguration(22, "fixture", "synthetic"))
        start = client.post(ground + "/start", params=params, headers=headers, json=plan | {"syslog_revision": None})
        assert start.status_code == 202, start.text
        _wait(lambda: first_round_finished(client, runtime.launch_id))
        assert cycle(client, runtime.launch_id)["rounds_completed"] == 1, cycle(client, runtime.launch_id)
        active = runtime.read_resident_plan_intent()
        assert active.action == "ACTIVE" and calls == [address]
        original, = origins()
        assert original[2:6] == (runtime.launch_id, active.sequence, active.record_sha256, active.plan_digest)
        assert original[7:] == (ac_id, address_id, "BACKUP", address)
        _wait(lambda: app.state.probe_owned_shutdown() == "closed")
        assert app.state.capture_catalog_successor() == runtime.static_receipt

    def reopen(launch_id):
        return admission_module.ProductRuntimeAdmission(runtime._selection, runtime.static_receipt, launch_id)
    def confirm_blocked(launch_id):
        refused = reopen(launch_id)
        with open_catalog(refused) as app, TestClient(app) as client:
            assert cycle(client, launch_id)["rounds_started"] == 0
            assert refused.read_resident_plan_intent() == active
            assert calls == [address] and origins() == [original]
            _wait(lambda: app.state.probe_owned_shutdown() == "closed")

    confirm_blocked("c" * 32)
    native.persist_product_native_launch_closed(runtime._selection, initial_receipt, runtime.launch_id,
                                                catalog_successor=runtime.static_receipt, runtime_successor=True)
    ticket.rename(control / f"product-native-launch-{runtime.launch_id}-retired.json")
    # A retained close proof cannot cover incomplete or mismatched original History.
    with closing(sqlite3.connect(leaf / "history.sqlite3")) as db, db:
        db.execute("UPDATE collection_history_index SET observed_at_ns=observed_at_ns+1 WHERE task_id=?", (original[0],))
    confirm_blocked("e" * 32)
    with closing(sqlite3.connect(leaf / "history.sqlite3")) as db, db:
        db.execute("UPDATE collection_history_index SET observed_at_ns=observed_at_ns-1 WHERE task_id=?", (original[0],))

    second = reopen("f" * 32)
    if claim_failure is not None:
        append = second.append_resident_plan_event
        revoke_unconfirmed = False

        def append_with_fault(action, **kwargs):
            nonlocal revoke_unconfirmed
            if action == "RECOVERY_CLAIM":
                if claim_failure == "after-write":
                    append(action, **kwargs)
                raise OSError("fixture AC recovery claim write unconfirmed")
            if action == "REVOKED" and not revoke_unconfirmed:
                revoke_unconfirmed = True
                raise OSError("fixture AC revocation temporarily unavailable")
            return append(action, **kwargs)

        monkeypatch.setattr(second, "append_resident_plan_event", append_with_fault)
        with open_catalog(second) as app, TestClient(app) as client:
            claimed = second.read_resident_plan_intent()
            if claim_failure == "after-write":
                assert (claimed.action, claimed.launch_id, claimed.previous_sha256) == (
                    "RECOVERY_CLAIM", second.launch_id, active.record_sha256,
                )
            else:
                assert claimed == active
            current_cycle = cycle(client, second.launch_id)
            assert (current_cycle["state"], current_cycle["fault"], current_cycle["rounds_started"]) == (
                "FAILED", "RESIDENT_ADMISSION_UNCONFIRMED", 0,
            )
            assert calls == [address] and origins() == [original]

            def stop_until_revoke_fails():
                response = client.post(ground + "/stop", params=scope(second.launch_id), headers=headers)
                assert response.status_code == 202 and response.json()["state"] == "DRAIN_PENDING", response.text
                return revoke_unconfirmed

            _wait(stop_until_revoke_fails)
            fenced = second.read_resident_plan_intent()
            assert (fenced.action, fenced.launch_id, fenced.previous_sha256) == (
                "STOP_REQUESTED", second.launch_id, claimed.record_sha256,
            )
            for _ in range(2):
                stopped = client.post(ground + "/stop", params=scope(second.launch_id), headers=headers)
                assert stopped.status_code == 200 and stopped.json()["state"] == "DRAINED", stopped.text
                assert second.read_resident_plan_intent() is None

        third = reopen("9" * 32)
        with open_catalog(third) as app, TestClient(app) as client:
            assert cycle(client, third.launch_id)["rounds_started"] == 0
            assert third.read_resident_plan_intent() is None
            assert calls == [address] and origins() == [original]
        return

    with open_catalog(second) as app, TestClient(app) as client:
        _wait(lambda: first_round_finished(client, second.launch_id))
        current = cycle(client, second.launch_id)
        assert current["rounds_completed"] == 1 and calls == [address, address], current
        successor = second.read_resident_plan_intent()
        prior_origin, new_origin = origins()
        assert prior_origin == original
        assert new_origin[0] != original[0] and new_origin[1] != original[1] and new_origin[6] != original[6]
        assert new_origin[2:6] == (second.launch_id, successor.sequence, successor.record_sha256, active.plan_digest)
        assert new_origin[7:] == original[7:]
        def stop_cycle():
            response = client.post(ground + "/cycle/stop", params=scope(second.launch_id), headers=headers,
                                   json={"generation": current["generation"]})
            assert response.status_code in (200, 202), response.text
            return response.status_code == 200
        _wait(stop_cycle)
        assert second.read_resident_plan_intent() is None

    third = reopen("9" * 32)
    with open_catalog(third) as app, TestClient(app) as client:
        assert cycle(client, third.launch_id)["rounds_started"] == 0
        assert calls == [address, address] and origins() == [original, new_origin]
