"""Synthetic V2 AC resource Current/History projection tests."""

from contextlib import closing, contextmanager, nullcontext
from hashlib import sha256
import json
import sqlite3
from threading import Event
from types import SimpleNamespace

import pytest

from netconsole.application.rail_transit import v2_persistent_ac_resources as ac_resources
from netconsole.application.rail_transit import v2_persistent_fit_ap_resources as capture
from netconsole.application.rail_transit.v2_integer_persistent_collector_lease import ApprovedV2CollectorReservation
from netconsole.application.rail_transit.v2_persistent_ac_resources import ApprovedAcResourceSlot
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.repositories.v2_persistent_collection_tasks import (
    admit_collection_task, finish_collection_task, transition_collection_task,
)
from netconsole.repositories.v2_persistent_fit_ap_assignment import replace_fit_ap_controller
from netconsole.repositories.v2_persistent_fit_ap_resources import (
    publish_fit_ap_resource_snapshot, read_fit_ap_resource_current,
)
from netconsole.repositories import v2_persistent_fit_ap_resources as resource_repository
from test_v2_persistent_fit_ap import enrolled_fit_ap  # noqa: F401


@pytest.mark.parametrize(("new_role", "new_address", "unproven_mac"), [
    pytest.param("PRIMARY", "192.0.2.29", "0000-0000-0000", id="capture-address-changed-zero-mac"),
    pytest.param("BACKUP", "192.0.2.13", "0100-5e00-0001", id="capture-role-changed-group-mac"),
])
def test_ac_connection_history_requires_original_endpoint_and_same_snapshot_identity(  # noqa: F811
    enrolled_fit_ap, new_role, new_address, unproven_mac,
):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from netconsole.backend.desktop_session import DESKTOP_SESSION_HEADER, DesktopSessionMiddleware
    from netconsole.backend.v2_persistent_fit_ap_resources import install_persistent_fit_ap_resources_route
    from netconsole.backend.v2_product_tasks_history import install_closed_task_summaries

    site, approval, _, _, other_ac, *_ = enrolled_fit_ap
    target = approval.request.target
    ac = approval.request.ac_id
    addresses = {"PRIMARY": "192.0.2.13", "BACKUP": "192.0.2.14"}
    address_ids = {role: site.register_management_address(ac, role, ip) for role, ip in addresses.items()}
    view = _ReadOnlySite(site.directory, site.site_id, Event())

    def publish(index, *, role="PRIMARY", mac="0011-2233-4455", duplicate=False,
                reused_address_id=None, capture_address=None, offline=False, endpoint_proven=True,
                record_override=None, capture_connection_record=True, name="AP-01", serial="SN-01",
                duplicate_ap_mac=False, extra_address_rows="", extra_inventory_rows=""):
        session = index + 100
        observed = index * 1_000
        endpoint = reused_address_id or address_ids[role]
        admission = admit_collection_task(
            view, operation="AC_FIT_AP_RESOURCES", session_id=session, source_id=target.source_id,
            generation_id=target.generation_id, device_id=ac, address_id=endpoint,
            role=role, admitted_at_ns=observed - 1,
        )
        transition_collection_task(view, admission, expected="ADMITTED", state="DISPATCH_CLAIMED")
        transition_collection_task(view, admission, expected="DISPATCH_CLAIMED", state="RUNNING")
        inventory_state = "Idle" if index == 1 or offline else "R/M"
        record_state = "Offline" if inventory_state == "Idle" else "Run"
        records = f"AP name IP address State Time\n{name} 192.0.2.41 {record_state} 12-28 15:00:{index:02d}\n"
        if duplicate:
            records += f"{name} 192.0.2.99 Offline 12-28 15:00:00\n"
        outputs = {
            "display wlan ap all": "AP name APID State Model Serial ID Group name Online time\n"
                                  f"{name} 7 {inventory_state} WA6624X {serial} default 1:00:00\n"
                                  f"{extra_inventory_rows}",
            "display wlan ap all address": f"AP name IP address MAC address\n{extra_address_rows}{name} 192.0.2.41 {mac}\n",
            "display wlan ap all radio": "AP name RID State Channel BW Usage TxPower Clients\n"
                                        f"{name} 1 Up 149 40 27 17 0\n",
        }
        if duplicate_ap_mac:
            outputs["display wlan ap all"] += "Other physical AP 8 R/M WA6624X SN-08 default 1:00:00\n"
            outputs["display wlan ap all address"] += f"Other physical AP 192.0.2.42 {mac}\n"
        if capture_connection_record:
            outputs[capture.CONNECTION_RECORD_COMMAND] = records if record_override is None else record_override
        payload = capture._raw_payload(outputs)
        resources = list(capture._resource_rows(outputs, ac, observed))
        receipt = ac_resources._receipt(capture.IntegerAcResourceCapture(
            site.site_id, target.source_id, target.generation_id, ac, endpoint, role, capture_address or addresses[role],
        ), session, payload, observed)
        if not endpoint_proven:
            metadata = json.loads(receipt)
            metadata["capture"].pop("approved_address")
            receipt = json.dumps(metadata, sort_keys=True, separators=(",", ":")).encode("ascii")
        folder = site.directory / "raw" / "ac_fit_ap_resources" / f"session-{session}"
        folder.mkdir(parents=True)
        raw = folder / "1.raw"
        raw.write_bytes(payload)
        (folder / "1.receipt").write_bytes(receipt)
        publish_fit_ap_resource_snapshot(
            view, task_id=admission.task_id, session_id=session, ac_id=ac, address_id=endpoint,
            source_id=target.source_id, generation_id=target.generation_id, observed_at_ns=observed,
            evidence=sha256(payload).hexdigest(), resources=resources,
        )
        finish_collection_task(
            view, admission, outcome="OBSERVED", fact_count=len(resources),
            raw_receipt_sha256=sha256(receipt).hexdigest(), raw_file_id=f"{index * 2:032x}",
            receipt_file_id=f"{index * 2 + 1:032x}",
            raw_locator=f"ac_fit_ap_resources/session-{session}/1.raw", observed_at_ns=observed,
        )
        return raw

    first = publish(1)
    second = publish(2)
    backup_raw = publish(3, role="BACKUP")
    publish(4, mac="0011-2233-4466")  # Same name and APID, different physical AP.
    publish(5, duplicate=True)

    app = FastAPI()
    token, launch = "e" * 32, "f" * 32
    app.add_middleware(DesktopSessionMiddleware, token=token)
    install_persistent_fit_ap_resources_route(app, view, launch)
    install_closed_task_summaries(app, view, launch)
    path = "/api/v2/integer/catalog/ac-fit-ap-resources/connection-history"
    primary = {"site_id": str(site.site_id), "requested_launch_id": launch, "ac_id": str(ac),
               "address_id": str(address_ids["PRIMARY"]), "address": addresses["PRIMARY"], "role": "PRIMARY",
               "ap_mac": "001122334455", "from_ns": "0", "before_ns": "10000"}
    headers = {DESKTOP_SESSION_HEADER: token}
    with TestClient(app) as client:
        def read(params):
            response = client.get(path, params=params, headers=headers)
            assert response.status_code == 200, response.text
            return response.json()

        def verify_download(row, raw, *, attributed=True):
            receipt = sha256(raw.with_suffix(".receipt").read_bytes()).hexdigest()
            assert row["raw_receipt_sha256"] == (receipt if attributed else None)
            assert row["fact_count"] == (1 if attributed else None)
            response = client.get(f"/api/v2/integer/tasks/history/{row['task_id']}/raw", params={
                "site_id": str(site.site_id), "requested_launch_id": launch,
                "session_id": row["session_id"], "receipt_sha256": receipt,
            }, headers=headers)
            assert response.status_code == 200, response.text
            assert response.content == raw.read_bytes()

        page = read(primary | {"limit": "1"})
        first_observation = page["observations"][0]
        assert first_observation["record"]["device_time"] == "12-28 15:00:01"
        verify_download(first_observation, first)
        cursor = page["next_cursor"]
        observations = read(primary | {"after_ns": cursor["observed_at_ns"],
                                       "after_task_id": str(cursor["task_id"])})["observations"]
        assert [row["reason"] for row in observations] == [None, "AP_IDENTITY_UNPROVEN", "CONNECTION_RECORD_IDENTITY_UNPROVEN"]
        assert observations[0]["record"] == {"ap_name": "AP-01", "apid": "7", "state": "Run",
                                              "ip": "192.0.2.41", "device_time": "12-28 15:00:02"}
        verify_download(observations[0], second)
        assert all(row["raw_receipt_sha256"] is None and row["fact_count"] is None for row in observations[1:])

        backup = read(primary | {"role": "BACKUP", "address_id": str(address_ids["BACKUP"]), "address": addresses["BACKUP"]})
        assert backup["role"] == "BACKUP"
        assert [row["observed_at_ns"] for row in backup["observations"]] == ["3000"]
        verify_download(backup["observations"][0], backup_raw)
        wrong_role = read(primary | {"role": "BACKUP"})["observations"]
        assert all(row["reason"] == "AC_ENDPOINT_UNPROVEN" and row["raw_receipt_sha256"] is None for row in wrong_role)
        reused_address = read(primary | {"address": "192.0.2.29"})["observations"]
        assert all(row["record"] is None and row["reason"] == "AC_ENDPOINT_UNPROVEN"
                   and row["raw_receipt_sha256"] is None for row in reused_address)

        # Reproduce already recorded evidence from an address ID whose Static
        # value was reused. The current management-edit path guards such changes.
        with closing(site._open("static", writable=True)) as db, db:
            db.execute("UPDATE management_addresses SET role=?,address=? WHERE address_id=?",
                       (new_role, new_address, address_ids["PRIMARY"]))
        event_window = {"from_ns": "2000", "before_ns": "2001"}
        event_scope = {key: primary[key] for key in ("site_id", "requested_launch_id", "ac_id", "address_id")}
        event_page = client.get(path.replace("connection-history", "history-events"),
                                params=event_scope | event_window, headers=headers)
        assert event_page.status_code == 200, event_page.text
        event, = event_page.json()["events"]
        assert event["event_kind"] == "AP_ONLINE"
        assert (event["role"], event["address"]) == ("PRIMARY", addresses["PRIMARY"])
        original = read(primary | event_window | {"role": event["role"], "address": event["address"]})["observations"][0]
        assert (str(event["task_id"]), str(event["session_id"]), event["raw_receipt_sha256"]) == (
            original["task_id"], original["session_id"], original["raw_receipt_sha256"],
        )
        assert original["record"]["device_time"] == "12-28 15:00:02"
        new_scope = {"role": new_role, "address": new_address}
        current = read(primary | event_window | new_scope)["observations"][0]
        assert (current["record"], current["reason"]) == (None, "AC_ENDPOINT_UNPROVEN")

        new_capture = {"role": new_role, "capture_address": new_address, "reused_address_id": address_ids["PRIMARY"]}
        changed = publish(6, **new_capture, offline=True)
        resumed = publish(7, **new_capture)
        unproven = publish(8, **new_capture, offline=True, endpoint_proven=False)
        new_window = {"from_ns": "6000", "before_ns": "9000"}
        changed_row, resumed_row, unproven_row = read(primary | new_scope | new_window)["observations"]
        verify_download(changed_row, changed)
        verify_download(resumed_row, resumed)
        assert (unproven_row["record"], unproven_row["reason"]) == (None, "AC_ENDPOINT_UNPROVEN")
        unproven_raw = client.get(f"/api/v2/integer/tasks/history/{unproven_row['task_id']}/raw", params={
            **{key: primary[key] for key in ("site_id", "requested_launch_id")},
            "session_id": unproven_row["session_id"],
            "receipt_sha256": sha256(unproven.with_suffix(".receipt").read_bytes()).hexdigest(),
        }, headers=headers)
        assert unproven_raw.status_code == 200 and unproven_raw.content == unproven.read_bytes()

        events_path = path.replace("connection-history", "history-events")
        expected = [(None, "AC_ENDPOINT_CHANGED"), ("AP_ONLINE", None), (None, "AC_ENDPOINT_UNPROVEN")]
        events_query = event_scope | new_window | {"limit": "1"}
        for kind, reason in expected:
            result = client.get(events_path, params=events_query, headers=headers)
            assert result.status_code == 200, result.text
            result = result.json()
            assert [event["event_kind"] for event in result["events"]] == ([kind] if kind else [])
            assert [item["reason"] for item in result["unresolved"]] == ([reason] if reason else [])
            if kind is not None:
                state_event, = result["events"]
                assert (state_event["role"], state_event["address"]) == (new_role, new_address)
                assert str(state_event["previous_task_id"]) == changed_row["task_id"]
                assert str(state_event["task_id"]) == resumed_row["task_id"]
            cursor = result["next_cursor"]
            if cursor:
                events_query |= {"after_ns": cursor["observed_at_ns"], "after_task_id": str(cursor["task_id"])}

        other_endpoint = site.register_management_address(other_ac, "PRIMARY", addresses["PRIMARY"])
        replace_fit_ap_controller(site, approval.request.fit_ap_id, "same name AP", None, other_ac,
                                  "same name AC", None, addresses["PRIMARY"], None, expected_ac_id=ac, expected_assignment_period=0)
        new_controller = read(primary | {"ac_id": str(other_ac), "address_id": str(other_endpoint)})
        assert new_controller["observations"] == []
        old_controller = read(primary | {"limit": "1"})["observations"][0]
        assert old_controller == first_observation
        verify_download(old_controller, first)

        first.unlink()
        second.write_bytes(second.read_bytes() + b"tampered")
        broken = read(primary)["observations"]
        assert [(row["record"], row["reason"]) for row in broken[:2]] == [(None, "RAW_EVIDENCE_UNAVAILABLE")] * 2
        assert all(row["raw_receipt_sha256"] is None and row["fact_count"] is None for row in broken)

        unattributed_raw = publish(9, **new_capture, mac=unproven_mac)
        restored_raw = publish(10, **new_capture)
        scope = primary | new_scope | {"from_ns": "9000", "before_ns": "11000", "limit": "1"}
        unproven_page = read(scope | {"ap_mac": unproven_mac})
        observation, = unproven_page["observations"]
        assert (observation["observed_at_ns"], observation["session_id"]) == ("9000", "109")
        assert (observation["record"], observation["reason"]) == (None, "AP_IDENTITY_UNPROVEN")
        verify_download(observation, unattributed_raw, attributed=False)

        first_page = read(scope)
        first_row, = first_page["observations"]
        assert first_row == observation
        cursor = first_page["next_cursor"]
        assert (cursor["observed_at_ns"], str(cursor["task_id"])) == ("9000", observation["task_id"])
        response = read(scope | {"after_ns": cursor["observed_at_ns"], "after_task_id": str(cursor["task_id"])})
        restored, = response["observations"]
        assert response["next_cursor"] is None
        assert restored["session_id"] == "110" and restored["record"]["device_time"] == "12-28 15:00:10"
        verify_download(restored, restored_raw)

        publish(11, **new_capture, mac=unproven_mac, offline=True)
        invalid_event_raw = publish(12, **new_capture, mac=unproven_mac)
        invalid_window = {"from_ns": "12000", "before_ns": "12001"}
        response = client.get(events_path, params=event_scope | invalid_window, headers=headers)
        assert response.status_code == 200, response.text
        invalid_events = response.json()
        invalid_observation, = read(primary | new_scope | invalid_window | {"ap_mac": unproven_mac})["observations"]
        assert invalid_events["events"] == []
        assert invalid_events["unresolved"] == [{
            "task_id": int(invalid_observation["task_id"]), "apid": 7, "reason": "AP_MAC_CONFLICT",
        }]
        assert invalid_observation["reason"] == "AP_IDENTITY_UNPROVEN"
        verify_download(invalid_observation, invalid_event_raw, attributed=False)

        publish(13, **new_capture, mac="-", offline=True)
        publish(14, **new_capture, mac="-")
        missing_window = {"from_ns": "14000", "before_ns": "14001"}
        response = client.get(events_path, params=event_scope | missing_window, headers=headers)
        assert response.status_code == 200, response.text
        event, = response.json()["events"]
        assert (event["event_kind"], event["apid"], event["ap_mac"]) == ("AP_ONLINE", 7, None)

        no_command = publish(15, **new_capture, capture_connection_record=False)
        empty_output = publish(16, **new_capture, record_override="AP name IP address State Time\n")
        rejected_output = publish(17, **new_capture, record_override="% Unrecognized command found at '^' position.")
        assert capture.CONNECTION_RECORD_COMMAND not in json.loads(no_command.read_bytes())
        rows = read(primary | new_scope | {"from_ns": "15000", "before_ns": "18000"})["observations"]
        assert [(row["record"], row["reason"]) for row in rows] == [
            (None, "CONNECTION_RECORD_NOT_CAPTURED"),
            (None, "CONNECTION_RECORD_ABSENT"),
            (None, "CONNECTION_RECORD_UNAVAILABLE"),
        ]
        for row, raw in zip(rows, (no_command, empty_output, rejected_output), strict=True):
            verify_download(row, raw)

        # APID 7 can be reused by a different AP. Neither an unchanged AC
        # endpoint nor an Offline connection record attributes the other AP's MAC.
        reused_apid_raw = publish(18, **new_capture, name="Other AP", offline=True, mac="-", serial="-")
        window = {"from_ns": "18000", "before_ns": "18001"}
        response = client.get(events_path, params=event_scope | window, headers=headers)
        assert response.status_code == 200, response.text
        reused_apid, = read(primary | new_scope | window)["observations"]
        assert response.json()["events"] == []
        assert response.json()["unresolved"] == [{
            "task_id": int(reused_apid["task_id"]), "apid": 7, "reason": "AP_IDENTITY_UNPROVEN",
        }]
        assert (reused_apid["record"], reused_apid["reason"]) == (None, "AP_IDENTITY_UNPROVEN")
        verify_download(reused_apid, reused_apid_raw, attributed=False)

        for index, mac, serial in ((19, "0011-2233-4455", "-"), (21, "-", "SN-02")):
            publish(index, **new_capture, name="Old AP name", mac=mac, serial=serial)
            renamed_raw = publish(index + 1, **new_capture, name="New AP name", mac=mac, serial=serial, offline=True)
            stamp = (index + 1) * 1000
            response = client.get(events_path, params=event_scope | {
                "from_ns": str(stamp), "before_ns": str(stamp + 1),
            }, headers=headers)
            assert response.status_code == 200, response.text
            event, = response.json()["events"]
            assert response.json()["unresolved"] == []
            assert (event["event_kind"], event["ap_name"]) == ("AP_OFFLINE", "New AP name")
            assert event["raw_sha256"] == sha256(renamed_raw.read_bytes()).hexdigest()

        for index, conflict_in_previous in ((23, True), (25, False)):
            previous = publish(index, **new_capture, name="Old AP name", serial="-",
                               duplicate_ap_mac=conflict_in_previous)
            current = publish(index + 1, **new_capture, name="New AP name", serial="-", offline=True,
                              duplicate_ap_mac=not conflict_in_previous)
            stamp = (index + 1) * 1000
            window = {"from_ns": str(stamp), "before_ns": str(stamp + 1)}
            response = client.get(events_path, params=event_scope | window, headers=headers)
            assert response.status_code == 200, response.text
            previous_row, current_row = read(primary | new_scope | window | {
                "from_ns": str(index * 1000),
            })["observations"]
            ambiguous_row, ambiguous_raw = ((previous_row, previous) if conflict_in_previous
                                            else (current_row, current))
            assert (ambiguous_row["record"], ambiguous_row["reason"]) == (None, "AP_IDENTITY_UNPROVEN")
            verify_download(ambiguous_row, ambiguous_raw, attributed=False)
            assert response.json()["events"] == []
            assert response.json()["unresolved"] == [{
                "task_id": int(current_row["task_id"]), "apid": 7, "reason": "AP_MAC_CONFLICT",
            }]

        conflicting_row = "AP-01 192.0.2.41 0011-2233-4466\n"
        repeated_row = "AP-01 192.0.2.41 00:11:22:33:44:55\n"
        hidden_shared_mac = ("Other AP 192.0.2.42 0011-2233-4455\n"
                             "Other AP 192.0.2.42 0011-2233-4466\n")
        for index, previous_extra, current_extra, expect_event in (
            (27, conflicting_row, "", False),
            (29, "", conflicting_row, False),
            (31, repeated_row, repeated_row, True),
            (33, hidden_shared_mac, "", False),
        ):
            publish(index, **new_capture, serial="-", extra_address_rows=previous_extra)
            current_raw = publish(index + 1, **new_capture, serial="-", offline=True,
                                  extra_address_rows=current_extra)
            stamp = (index + 1) * 1000
            response = client.get(events_path, params=event_scope | {
                "from_ns": str(stamp), "before_ns": str(stamp + 1),
            }, headers=headers)
            assert response.status_code == 200, response.text
            if expect_event:
                event, = response.json()["events"]
                assert (event["event_kind"], event["ap_mac"]) == ("AP_OFFLINE", "001122334455")
                assert event["raw_sha256"] == sha256(current_raw.read_bytes()).hexdigest()
                assert response.json()["unresolved"] == []
            else:
                assert response.json()["events"] == []
                issue, = [item for item in response.json()["unresolved"] if item.get("apid") == 7]
                assert issue["reason"] == "AP_MAC_CONFLICT"

        # Reused APID and name cannot supply continuity. A serial shared with
        # another AP in either capture cannot supply it either. A connection
        # record selector alone does not prove a physical MAC.
        duplicate_serial = "Other physical AP 8 R/M WA6624X SN-08 default 1:00:00\n"
        for index, name, serial, previous_rows, current_rows in (
            (35, "AP-01", "-", "", ""),
            (37, "AP-01", "SN-08", duplicate_serial, ""),
            (39, "AP-01", "SN-08", "", duplicate_serial),
            (41, "0011-2233-4455", "-", "", ""),
        ):
            previous = publish(index, **new_capture, name=name, mac="-", serial=serial,
                               extra_inventory_rows=previous_rows)
            current = publish(index + 1, **new_capture, name=name, mac="-", serial=serial,
                              offline=True, extra_inventory_rows=current_rows)
            observed = (index + 1) * 1000
            window = {"from_ns": str(observed), "before_ns": str(observed + 1)}
            response = client.get(events_path, params=event_scope | window, headers=headers)
            assert response.status_code == 200, response.text
            page = response.json()
            assert page["scanned_snapshots"] == 1
            assert page["events"] == []
            prior_row, current_row = read(primary | new_scope | window | {
                "from_ns": str(index * 1000),
            })["observations"]
            assert page["unresolved"] == [{
                "task_id": int(current_row["task_id"]), "apid": 7, "reason": "AP_IDENTITY_UNPROVEN",
            }]
            for row, original in ((prior_row, previous), (current_row, current)):
                assert (row["record"], row["reason"]) == (None, "AP_IDENTITY_UNPROVEN")
                verify_download(row, original, attributed=False)


def test_resource_snapshot_publishes_current_history_and_restarts(enrolled_fit_ap):  # noqa: F811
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


def test_snapshot_events_need_inventory_state_to_infer_a_transition():
    from netconsole.application.rail_transit.v2_fit_ap_snapshot_events import project_fit_ap_snapshot_events

    resources = [
        {"apid": "7", "state_raw": "R/M", "state": "Run"},
        {"apid": "7", "state": "Offline", "connection_state": "Offline"},
        {"apid": "7", "state_raw": "IDLE", "state": "Idle"},
        {"apid": "7", "state_raw": " ", "state": "Run", "connection_state": "Run"},
        {"apid": "7", "state_raw": "R/M", "state": "Run"},
    ]
    snapshots = [
        {"task_id": index, "session_id": index, "ac_id": 1, "address_id": 2, "source_id": 3,
         "generation_id": 4, "observed_at_ns": index, "evidence": "a" * 64, "raw_receipt_sha256": "b" * 64,
         "resources": [{**resource, "ap_mac": "001122334455"}]}
        for index, resource in enumerate(resources, start=1)
    ]
    endpoint = capture.IntegerAcResourceCapture(1, 3, 4, 1, 2, "PRIMARY", "192.0.2.13")
    captures = dict.fromkeys((row["task_id"] for row in snapshots), endpoint)
    identities = dict.fromkeys(captures, {7: ("001122334455", "")})
    assert project_fit_ap_snapshot_events(
        snapshots, captures=captures, address_conflicts={}, identities=identities,
    )["events"] == []


@pytest.mark.parametrize("role", ["PRIMARY", "BACKUP"])
@pytest.mark.parametrize("record_on_idle", [False, True])
@pytest.mark.parametrize("serials,serial_conflict", [
    pytest.param(("SN-01", "sn-01"), False, id="same-serial"),
    pytest.param((None, "SN-02"), False, id="missing-previous-serial"),
    pytest.param(("SN-01", None), False, id="missing-current-serial"),
    pytest.param(("SN-01", "SN-02"), True, id="serial-conflict"),
])
def test_ac_fit_ap_history_events_route_uses_complete_raw_bound_snapshots(  # noqa: F811
    enrolled_fit_ap, role, record_on_idle, serials, serial_conflict, monkeypatch,
):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from netconsole.backend.desktop_session import DESKTOP_SESSION_HEADER, DesktopSessionMiddleware
    from netconsole.backend import v2_persistent_catalog as product
    from netconsole.backend.v2_persistent_fit_ap_resources import install_persistent_fit_ap_resources_route
    from netconsole.application.rail_transit.v2_persistent_ac_resources import _raw_payload, _receipt
    from netconsole.application.rail_transit.v2_persistent_fit_ap_resources import (
        IntegerAcResourceCapture, _resource_rows,
    )
    from netconsole.repositories.v2_persistent_device_metadata import write_device_metadata

    site, approval, _, keys, other_ac, *_ = enrolled_fit_ap
    ac_primary, ac_backup = "192.0.2.13", "192.0.2.14"
    address_scopes = {
        address_role: (site.register_management_address(approval.request.ac_id, address_role, ip), ip)
        for address_role, ip in (("PRIMARY", ac_primary), ("BACKUP", ac_backup))
    }
    address, ac_ip = address_scopes[role]
    view = _ReadOnlySite(site.directory, site.site_id, Event())
    source, generation, ac_id = (approval.request.target.source_id, approval.request.target.generation_id,
                                 approval.request.ac_id)
    ap = approval.request.fit_ap_id
    with closing(site._open("static")) as db:
        other_ap, = db.execute(
            "SELECT device_id FROM source_device_bindings WHERE source_id=? AND generation_id=? AND local_device_id=?",
            (source, generation, keys[3].local_device_id),
        ).fetchone()
    for (task_id, state), serial in zip(((91, "R/M"), (92, "Idle")), serials, strict=True):
        admission = admit_collection_task(
            view, operation="AC_FIT_AP_RESOURCES", session_id=task_id + 100, source_id=source,
            generation_id=generation, device_id=ac_id, address_id=address, role=role,
            admitted_at_ns=task_id * 100,
        )
        transition_collection_task(view, admission, expected="ADMITTED", state="DISPATCH_CLAIMED")
        transition_collection_task(view, admission, expected="DISPATCH_CLAIMED", state="RUNNING")
        observed_at_ns = task_id * 1_000
        outputs = {
            "display wlan ap all": (
                "AP name APID State Model Serial ID Group name Online time\n"
                f"same name AP 7 {state} WA6624X {serial or '-'} default 1:00:00\n"
            ),
            "display wlan ap all address":
                "AP name IP address MAC address\nsame name AP 192.0.2.41 0011-2233-4455\n",
            "display wlan ap all radio":
                "AP name RID State Channel BW Usage TxPower Clients\nsame name AP 1 Up 149 40 27 17 0\n",
            "display wlan ap unauthenticated": "% Unrecognized command",
        }
        if state == "R/M" or record_on_idle:
            outputs["display wlan ap all connection-record"] = (
                "AP name IP address State Time\nsame name AP 192.0.2.41 Run 12-28 15:00:00\n"
            )
        payload_bytes = _raw_payload(outputs)
        evidence = sha256(payload_bytes).hexdigest()
        resources = list(_resource_rows(outputs, ac_id, observed_at_ns))
        assert resources[0].get("serial_number") == serial
        capture_identity = IntegerAcResourceCapture(
            site.site_id, source, generation, ac_id, address, role, ac_ip,
        )
        receipt_bytes = _receipt(capture_identity, admission.session_id, payload_bytes, observed_at_ns)
        receipt = sha256(receipt_bytes).hexdigest()
        raw_folder = site.directory / "raw" / "ac_fit_ap_resources" / f"session-{admission.session_id}"
        raw_folder.mkdir(parents=True)
        raw_path = raw_folder / "1.raw"
        receipt_path = raw_folder / "1.receipt"
        raw_path.write_bytes(payload_bytes)
        receipt_path.write_bytes(receipt_bytes)
        publish_fit_ap_resource_snapshot(
            view, task_id=admission.task_id, session_id=admission.session_id, ac_id=ac_id, address_id=address,
            source_id=source, generation_id=generation, observed_at_ns=observed_at_ns, evidence=evidence,
            resources=resources,
        )
        finish_collection_task(
            view, admission, outcome="OBSERVED", fact_count=1, raw_receipt_sha256=receipt,
            raw_file_id=f"{task_id:032x}", receipt_file_id=f"{task_id + 1:032x}",
            raw_locator=f"ac_fit_ap_resources/session-{admission.session_id}/1.raw", observed_at_ns=observed_at_ns,
        )

    app = FastAPI()
    token, launch_id = "e" * 32, "f" * 32
    app.add_middleware(DesktopSessionMiddleware, token=token)
    install_persistent_fit_ap_resources_route(app, view, launch_id)
    direct_page = resource_repository.read_fit_ap_resource_snapshot_event_page(
        view, ac_id=ac_id, address_id=address,
        from_ns=0, before_ns=100_000,
    )
    assert len(direct_page[1]) == 2
    params = {
        "site_id": str(site.site_id), "requested_launch_id": launch_id, "ac_id": str(ac_id),
        "address_id": str(address),
        "from_ns": "0", "before_ns": "100000", "limit": "1",
    }
    with TestClient(app) as client:
        response = client.get("/api/v2/integer/catalog/ac-fit-ap-resources/history-events", params=params,
                             headers={DESKTOP_SESSION_HEADER: token})
        first_page = response.json()
        assert response.status_code == 200
        assert first_page["events"] == [] and first_page["has_more"] is True
        cursor = first_page["next_cursor"]
        response = client.get("/api/v2/integer/catalog/ac-fit-ap-resources/history-events",
                             params=params | {"after_ns": cursor["observed_at_ns"],
                                              "after_task_id": str(cursor["task_id"])},
                             headers={DESKTOP_SESSION_HEADER: token})
    assert response.status_code == 200
    payload = response.json()
    assert payload["projection"] == "EXPLICIT_APID_STATE_CHANGES_ONLY_ABSENCE_IS_NOT_OFFLINE"
    if serial_conflict:
        assert payload["events"] == []
        assert payload["unresolved"] == [{
            "task_id": direct_page[1][-1]["task_id"], "apid": 7, "reason": "AP_SERIAL_CONFLICT",
        }]
    else:
        event, = payload["events"]
        assert payload["unresolved"] == []
        assert event["event_kind"] == "AP_OFFLINE"
        assert (event["previous_state"], event["state"]) == ("online", "offline")
        assert event["raw_sha256"] == sha256(raw_path.read_bytes()).hexdigest()
        assert event["raw_receipt_sha256"] == sha256(receipt_path.read_bytes()).hexdigest()
        assert (event["role"], event["address"], event["ap_mac"]) == (role, ac_ip, "001122334455")
    detail_params = {key: params[key] for key in ("site_id", "requested_launch_id", "ac_id", "address_id")}
    headers = {DESKTOP_SESSION_HEADER: token}
    enrollment = approval.reservation.enrollment
    monkeypatch.setattr(product, "open_pinned_catalog_scope", lambda *_args, **_kwargs: nullcontext(view))
    with (
        product.open_v2_persistent_catalog(enrollment, session_token=token, launch_id=launch_id,
                                           prior_launch_close_proof_missing=True) as catalog_app,
        TestClient(catalog_app) as client,
    ):
        detail_path = "/api/v2/integer/catalog/ac-fit-ap-resources/detail"
        exact_detail = detail_params | {
            "fit_ap_id": str(ap), "source_id": str(source), "generation_id": str(generation),
            "observed_at_ns": str(observed_at_ns), "evidence": evidence,
        }
        before = client.get(detail_path, params=exact_detail, headers=headers)
        assert before.status_code == 200 and before.json()["status"] == "observed"
        assert before.json()["resource"]["state_raw"] == "IDLE"
        write_device_metadata(site, ap, vendor=None, model=None, serial="ＳＮ-０１", expected_updated_at_ns=None)
        after = client.get(detail_path, params=exact_detail, headers=headers)
        assert after.status_code == 200, after.text
        bound = after.json()
        assert (bound["fit_ap_id"], bound["observed_at_ns"], bound["evidence"]) == (ap, str(observed_at_ns), evidence)
        if serials[1] == "SN-02":
            assert (bound["status"], bound["reason"], bound["resource"]) == ("unknown", "ap_serial_conflict", None)
        else:
            assert bound == before.json()
        replace_fit_ap_controller(site, other_ap, "same name AP", None, ac_id, "same name AC", None,
                                  ac_primary, ac_backup, expected_ac_id=other_ac, expected_assignment_period=0)
        for fit_ap_id in (ap, other_ap):
            response = client.get(detail_path, params=detail_params | {"fit_ap_id": str(fit_ap_id)}, headers=headers)
            assert response.status_code == 200
            detail = response.json()
            assert detail["fit_ap_id"] == fit_ap_id
            assert (detail["status"], detail["reason"], detail["resource"]) == ("ambiguous", "ap_name_not_unique", None)
        response = client.get("/api/v2/integer/catalog/ac-fit-ap-resources/history-events",
                              params=params | {"limit": "100"}, headers=headers)
        assert response.status_code == 200
        assert response.json()["events"] == payload["events"]
        assert response.json()["unresolved"] == payload["unresolved"]
        scope = {"site_id": str(site.site_id), "requested_launch_id": launch_id}
        for prefix, item in zip(("previous_", ""), direct_page[1], strict=True):
            if not serial_conflict:
                assert event[prefix + "task_id"] == item["task_id"]
                assert event[prefix + "session_id"] == item["session_id"]
                assert event[prefix + "raw_sha256"] == item["evidence"]
                assert event[prefix + "raw_receipt_sha256"] == item["raw_receipt_sha256"]
            query = scope | {"session_id": str(item["session_id"]), "receipt_sha256": item["raw_receipt_sha256"]}
            path = f"/api/v2/integer/tasks/history/{item['task_id']}/raw"
            raw = client.get(path, params=query, headers=headers)
            assert raw.status_code == 200
            assert raw.headers["x-netconsole-raw-payload-sha256"] == item["evidence"]
            assert raw.headers["x-netconsole-raw-receipt-sha256"] == query["receipt_sha256"]
            assert (b"display wlan ap all connection-record" in raw.content) == (prefix == "previous_" or record_on_idle)
            wrong_session = client.get(path, params=query | {"session_id": "999"}, headers=headers)
            assert wrong_session.status_code == 409
        if record_on_idle:
            connection = client.get(
                "/api/v2/integer/catalog/ac-fit-ap-resources/connection-history",
                params=detail_params | {"role": role, "address": ac_ip, "ap_mac": "001122334455",
                                        "from_ns": "92000", "before_ns": "92001"},
                headers=headers,
            )
            assert connection.status_code == 200, connection.text
            observation, = connection.json()["observations"]
            assert observation["raw_receipt_sha256"] == direct_page[1][-1]["raw_receipt_sha256"]
            assert (observation["record"]["state"], observation["record"]["device_time"]) == ("Run", "12-28 15:00:00")
        site.retire_device(other_ap)
        restored = client.get(detail_path, params=detail_params | {"fit_ap_id": str(ap)}, headers=headers)
        assert restored.status_code == 200
        if serials[1] is None:
            assert restored.json() == bound | {"status": "unknown", "reason": "ap_serial_unconfirmed", "resource": None}
        else:
            assert restored.json() == bound
    site.retire_device(ac_id)
    with TestClient(app) as client:
        response = client.get("/api/v2/integer/catalog/ac-fit-ap-resources/history-events", params=params | {"limit": "100"},
                             headers={DESKTOP_SESSION_HEADER: token})
    assert response.status_code == 200
    assert response.json()["events"] == payload["events"]
    assert response.json()["unresolved"] == payload["unresolved"]
    with pytest.raises(LookupError, match="not enrolled"):
        read_fit_ap_resource_current(view, ac_id=ac_id, address_id=address)
    with pytest.raises(LookupError, match="not enrolled"):
        publish_fit_ap_resource_snapshot(
            view, task_id=999, session_id=999, ac_id=ac_id, address_id=address,
            source_id=source, generation_id=generation, observed_at_ns=99_999,
            evidence=sha256(b"retired-write").hexdigest(), resources=[],
        )
    with TestClient(app) as client:
        evidence_params = params | {"limit": "100"}
        raw_bytes = raw_path.read_bytes()
        raw_path.unlink()
        response = client.get("/api/v2/integer/catalog/ac-fit-ap-resources/history-events", params=evidence_params,
                             headers={DESKTOP_SESSION_HEADER: token})
        assert response.status_code == 503
        raw_path.write_bytes(raw_bytes)
        receipt_bytes = receipt_path.read_bytes()
        receipt_path.write_bytes(receipt_bytes + b"tampered")
        response = client.get("/api/v2/integer/catalog/ac-fit-ap-resources/history-events", params=evidence_params,
                             headers={DESKTOP_SESSION_HEADER: token})
        assert response.status_code == 503
        receipt_path.write_bytes(receipt_bytes)
        raw_path.write_bytes(raw_bytes + b"tampered")
        response = client.get("/api/v2/integer/catalog/ac-fit-ap-resources/history-events", params=evidence_params,
                             headers={DESKTOP_SESSION_HEADER: token})
        assert response.status_code == 503
        raw_path.write_bytes(raw_bytes)
        with closing(site._open("history", writable=True)) as db, db:
            db.execute(
                "UPDATE fit_ap_resource_facts SET resources_json='[]' WHERE task_id=?",
                (direct_page[1][-1]["task_id"],),
            )
        response = client.get("/api/v2/integer/catalog/ac-fit-ap-resources/history-events", params=evidence_params,
                             headers={DESKTOP_SESSION_HEADER: token})
        assert response.status_code == 503


def test_ac_fit_ap_detail_requires_distinct_serial_after_retired_name_reuse(enrolled_fit_ap, monkeypatch):  # noqa: F811
    from fastapi.testclient import TestClient
    from netconsole.backend import v2_persistent_catalog as product
    from netconsole.backend.desktop_session import DESKTOP_SESSION_HEADER
    from netconsole.repositories.v2_persistent_device_metadata import write_device_metadata

    site, approval, *_ = enrolled_fit_ap
    request = approval.request
    ac = request.ac_id
    address = site.register_management_address(ac, "PRIMARY", "192.0.2.13")
    scope = capture.IntegerAcResourceCapture(
        site.site_id, request.target.source_id, request.target.generation_id, ac, address, "PRIMARY", "192.0.2.13",
    )
    view = _ReadOnlySite(site.directory, site.site_id, Event())
    serial_metadata = {"vendor": None, "model": None}

    def publish(session, serial, mac):
        observed = session * 1000
        admission = admit_collection_task(
            view, operation="AC_FIT_AP_RESOURCES", session_id=session, source_id=scope.source_id,
            generation_id=scope.generation_id, device_id=ac, address_id=address, role=scope.role,
            admitted_at_ns=observed - 1,
        )
        transition_collection_task(view, admission, expected="ADMITTED", state="DISPATCH_CLAIMED")
        transition_collection_task(view, admission, expected="DISPATCH_CLAIMED", state="RUNNING")
        outputs = {
            "display wlan ap all": "AP name APID State Model Serial ID Group name Online time\n"
                                   f"same name AP 7 R/M WA6624X {serial} default 1:00:00\n",
            "display wlan ap all address": f"AP name IP address MAC address\nsame name AP 192.0.2.12 {mac}\n",
            "display wlan ap all radio":
                "AP name RID State Channel BW Usage TxPower Clients\nsame name AP 1 Up 149 40 27 17 0\n",
        }
        payload = capture._raw_payload(outputs)
        evidence = sha256(payload).hexdigest()
        receipt = ac_resources._receipt(scope, session, payload, observed)
        receipt_sha = sha256(receipt).hexdigest()
        folder = site.directory / "raw" / "ac_fit_ap_resources" / f"session-{session}"
        folder.mkdir(parents=True)
        (folder / "1.raw").write_bytes(payload)
        (folder / "1.receipt").write_bytes(receipt)
        resources = list(capture._resource_rows(outputs, ac, observed))
        publish_fit_ap_resource_snapshot(
            view, task_id=admission.task_id, session_id=session, ac_id=ac, address_id=address,
            source_id=scope.source_id, generation_id=scope.generation_id, observed_at_ns=observed,
            evidence=evidence, resources=resources,
        )
        finish_collection_task(
            view, admission, outcome="OBSERVED", fact_count=len(resources), raw_receipt_sha256=receipt_sha,
            raw_file_id=f"{session * 2:032x}", receipt_file_id=f"{session * 2 + 1:032x}",
            raw_locator=f"ac_fit_ap_resources/session-{session}/1.raw", observed_at_ns=observed,
        )
        return admission.task_id, receipt_sha, payload, {
            "source_id": str(scope.source_id), "generation_id": str(scope.generation_id),
            "observed_at_ns": str(observed), "evidence": evidence,
        }

    original = request.fit_ap_id
    write_device_metadata(site, original, **serial_metadata, serial="SN-OLD", expected_updated_at_ns=None)
    old_task, old_receipt, old_payload, old_proof = publish(91, "SN-OLD", "0011-2233-4455")
    token, launch_id = "e" * 32, "f" * 32
    headers = {DESKTOP_SESSION_HEADER: token}
    launch_scope = {"site_id": str(site.site_id), "requested_launch_id": launch_id}
    detail_params = launch_scope | {"ac_id": str(ac), "address_id": str(address)}
    detail_path = "/api/v2/integer/catalog/ac-fit-ap-resources/detail"
    monkeypatch.setattr(product, "open_pinned_catalog_scope", lambda *_args, **_kwargs: nullcontext(view))
    with (
        product.open_v2_persistent_catalog(approval.reservation.enrollment, session_token=token, launch_id=launch_id,
                                           prior_launch_close_proof_missing=True) as app,
        TestClient(app) as client,
    ):
        def detail(ap, proof=None):
            return client.get(detail_path, headers=headers,
                              params=detail_params | {"fit_ap_id": str(ap)} | (proof or {}))

        initial = detail(original, old_proof)
        assert initial.status_code == 200
        assert initial.json()["resource"]["serial_number"] == "SN-OLD"
        assert site.retire_device(original)
        successor = site.register_device("same name AP", kind="fit_ap")
        site.enroll_fit_ap(successor, ac)
        site.register_management_address(successor, "PRIMARY", "192.0.2.12")
        assert detail(original, old_proof).status_code == 404

        missing = detail(successor, old_proof)
        assert missing.status_code == 200
        assert (missing.json()["status"], missing.json()["reason"], missing.json()["resource"]) == (
            "unknown", "ap_serial_unconfirmed", None,
        )
        shared_serial = write_device_metadata(
            site, successor, **serial_metadata, serial="ｓｎ-ｏｌｄ", expected_updated_at_ns=None,
        )
        shared = detail(successor, old_proof).json()
        assert (shared["status"], shared["reason"], shared["resource"]) == ("unknown", "ap_serial_conflict", None)
        write_device_metadata(site, successor, **serial_metadata, serial="ＳＮ-ＮＥＷ",
                              expected_updated_at_ns=shared_serial.updated_at_ns)
        stale = detail(successor).json()
        assert (stale["status"], stale["reason"], stale["resource"]) == ("unknown", "ap_serial_conflict", None)
        _, _, _, incomplete_proof = publish(92, "-", "0011-2233-4466")
        incomplete = detail(successor, incomplete_proof).json()
        assert (incomplete["status"], incomplete["reason"], incomplete["resource"]) == (
            "unknown", "ap_serial_unconfirmed", None,
        )

        _, _, _, new_proof = publish(93, "sn-new", "0011-2233-4466")
        assert detail(successor, old_proof).status_code == 409
        recovered = detail(successor, new_proof)
        assert recovered.status_code == 200
        payload = recovered.json()
        assert (payload["fit_ap_id"], payload["status"], payload["evidence"]) == (
            successor, "observed", new_proof["evidence"],
        )
        assert payload["resource"]["serial_number"] == "sn-new"
        assert payload["resource"]["ap_mac"] == "0011-2233-4466"

        snapshots = resource_repository.read_fit_ap_resource_snapshot_event_page(
            view, ac_id=ac, address_id=address, from_ns=0, before_ns=100_000,
        )[1]
        assert [item["resources"][0].get("serial_number") for item in snapshots] == ["SN-OLD", None, "sn-new"]
        original_raw = client.get(f"/api/v2/integer/tasks/history/{old_task}/raw", headers=headers,
                                  params=launch_scope | {"session_id": "91", "receipt_sha256": old_receipt})
        assert original_raw.status_code == 200 and original_raw.content == old_payload


def test_resource_snapshot_rejects_stale_and_conflicting_task(enrolled_fit_ap):  # noqa: F811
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


def test_resource_snapshot_rolls_back_dynamic_when_history_fact_write_fails(enrolled_fit_ap, monkeypatch):  # noqa: F811
    site, approval, *_ = enrolled_fit_ap
    ac_address = site.register_management_address(approval.request.ac_id, "PRIMARY", "192.0.2.13")
    view = _ReadOnlySite(site.directory, site.site_id, Event())
    evidence = sha256(b"atomic-failure").hexdigest()
    original_connect = resource_repository.sqlite3.connect

    class FailingHistoryWrite:
        def __init__(self, connection):
            self._connection = connection

        def execute(self, sql, *args):
            if "INSERT INTO fit_ap_resource_facts" in sql:
                raise sqlite3.OperationalError("synthetic History write failure")
            return self._connection.execute(sql, *args)

        @property
        def in_transaction(self):
            return self._connection.in_transaction

        def __getattr__(self, name):
            return getattr(self._connection, name)

    monkeypatch.setattr(
        resource_repository.sqlite3,
        "connect",
        lambda *args, **kwargs: FailingHistoryWrite(original_connect(*args, **kwargs)),
    )
    with pytest.raises(sqlite3.OperationalError, match="synthetic History write failure"):
        publish_fit_ap_resource_snapshot(
            view, task_id=901, session_id=902, ac_id=approval.request.ac_id, address_id=ac_address,
            source_id=approval.request.target.source_id, generation_id=approval.request.target.generation_id,
            observed_at_ns=201, evidence=evidence, resources=[{"ap_name": "AP-atomic"}],
        )

    with closing(site._open("dynamic")) as db:
        assert db.execute(
            "SELECT 1 FROM fit_ap_resource_current WHERE ac_id=? AND address_id=?",
            (approval.request.ac_id, ac_address),
        ).fetchone() is None
    with closing(site._open("history")) as db:
        assert db.execute("SELECT 1 FROM fit_ap_resource_facts WHERE task_id=?", (901,)).fetchone() is None


def test_ac_resource_current_requires_authenticated_desktop_session(enrolled_fit_ap):  # noqa: F811
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from netconsole.backend.desktop_session import DESKTOP_SESSION_HEADER, DesktopSessionMiddleware
    from netconsole.backend.v2_persistent_fit_ap_resources import install_persistent_fit_ap_resources_route

    site, approval, *_ = enrolled_fit_ap
    address = site.register_management_address(approval.request.ac_id, "PRIMARY", "192.0.2.13")
    view = _ReadOnlySite(site.directory, site.site_id, Event())
    publish_fit_ap_resource_snapshot(
        view, task_id=91, session_id=92, ac_id=approval.request.ac_id, address_id=address,
        source_id=approval.request.target.source_id, generation_id=approval.request.target.generation_id,
        observed_at_ns=101, evidence="a" * 64, resources=[{"ap_name": "AP-01"}],
    )
    app = FastAPI()
    token, launch_id = "e" * 32, "f" * 32
    app.add_middleware(DesktopSessionMiddleware, token=token)
    install_persistent_fit_ap_resources_route(app, view, launch_id)
    params = {
        "site_id": str(site.site_id), "requested_launch_id": launch_id,
        "ac_id": str(approval.request.ac_id), "address_id": str(address),
    }
    with TestClient(app) as client:
        assert client.get("/api/v2/integer/catalog/ac-fit-ap-resources", params=params).status_code == 401
        response = client.get(
            "/api/v2/integer/catalog/ac-fit-ap-resources", params=params,
            headers={DESKTOP_SESSION_HEADER: token},
        )
        assert response.status_code == 200
        assert response.headers["Cache-Control"] == "no-store"
        assert response.json()["items"] == [{"ap_name": "AP-01"}]


@pytest.mark.parametrize("role", ["PRIMARY", "BACKUP"])
def test_native_fit_ap_detail_binds_integer_relation_and_exact_current_observation(enrolled_fit_ap, role, monkeypatch):  # noqa: F811
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from netconsole.backend.desktop_session import DESKTOP_SESSION_HEADER, DesktopSessionMiddleware
    from netconsole.backend import v2_persistent_fit_ap_resources as routes
    from netconsole.backend.v2_persistent_fit_ap_resources import install_persistent_fit_ap_resources_route

    site, approval, _, _, other_ac, *_ = enrolled_fit_ap
    ac_address = site.register_management_address(approval.request.ac_id, role, "192.0.2.13")
    view = _ReadOnlySite(site.directory, site.site_id, Event())
    evidence = "a" * 64
    publish_fit_ap_resource_snapshot(
        view, task_id=91, session_id=92, ac_id=approval.request.ac_id, address_id=ac_address,
        source_id=approval.request.target.source_id, generation_id=approval.request.target.generation_id,
        observed_at_ns=101, evidence=evidence, resources=[{"ap_name": "same name AP", "state_raw": "R/M"}],
    )
    app = FastAPI()
    token, launch_id = "e" * 32, "f" * 32
    app.add_middleware(DesktopSessionMiddleware, token=token)
    install_persistent_fit_ap_resources_route(app, view, launch_id)
    params = {
        "site_id": str(site.site_id), "requested_launch_id": launch_id,
        "ac_id": str(approval.request.ac_id), "address_id": str(ac_address),
        "fit_ap_id": str(approval.request.fit_ap_id),
        "source_id": str(approval.request.target.source_id),
        "generation_id": str(approval.request.target.generation_id),
        "observed_at_ns": "101", "evidence": evidence,
    }
    headers = {DESKTOP_SESSION_HEADER: token}
    with TestClient(app) as client:
        response = client.get("/api/v2/integer/catalog/ac-fit-ap-resources/detail", params=params, headers=headers)
        assert response.status_code == 200
        assert response.json()["status"] == "observed"
        assert response.json()["resource"]["state_raw"] == "R/M"
        stale = client.get("/api/v2/integer/catalog/ac-fit-ap-resources/detail",
                           params=params | {"observed_at_ns": "102"}, headers=headers)
        assert stale.status_code == 409
        wrong_parent = client.get("/api/v2/integer/catalog/ac-fit-ap-resources/detail",
                                  params=params | {"ac_id": str(other_ac)}, headers=headers)
        assert wrong_parent.status_code == 404

        site.register_management_address(other_ac, "PRIMARY", "192.0.2.14")
        def round_trip_during_read(*args, **kwargs):
            replace_fit_ap_controller(site, approval.request.fit_ap_id, "same name AP", None,
                                      other_ac, "same name AC", None, "192.0.2.14", None,
                                      expected_ac_id=approval.request.ac_id, expected_assignment_period=0)
            replace_fit_ap_controller(site, approval.request.fit_ap_id, "same name AP", None,
                                      approval.request.ac_id, "same name AC", None,
                                      "192.0.2.13" if role == "PRIMARY" else None,
                                      "192.0.2.13" if role == "BACKUP" else None,
                                      expected_ac_id=other_ac, expected_assignment_period=1)
            return read_fit_ap_resource_current(*args, **kwargs)

        with monkeypatch.context() as patch:
            patch.setattr(routes, "read_fit_ap_resource_current", round_trip_during_read)
            concurrent = client.get("/api/v2/integer/catalog/ac-fit-ap-resources/detail", params=params, headers=headers)
        assert concurrent.status_code == 409
        reattached = client.get("/api/v2/integer/catalog/ac-fit-ap-resources/detail", params=params, headers=headers)
        assert reattached.status_code == 200
        detail = reattached.json()
        assert (detail["status"], detail["reason"], detail["resource"]) == ("unknown", "ap_assignment_unconfirmed", None)


def test_native_fit_ap_detail_reports_ambiguous_observation_without_guessing(enrolled_fit_ap):  # noqa: F811
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from netconsole.backend.desktop_session import DESKTOP_SESSION_HEADER, DesktopSessionMiddleware
    from netconsole.backend.v2_persistent_fit_ap_resources import install_persistent_fit_ap_resources_route

    site, approval, *_ = enrolled_fit_ap
    address = site.register_management_address(approval.request.ac_id, "PRIMARY", "192.0.2.13")
    view = _ReadOnlySite(site.directory, site.site_id, Event())
    publish_fit_ap_resource_snapshot(
        view, task_id=92, session_id=93, ac_id=approval.request.ac_id, address_id=address,
        source_id=approval.request.target.source_id, generation_id=approval.request.target.generation_id,
        observed_at_ns=101, evidence="b" * 64,
        resources=[{"ap_name": "same name AP", "state_raw": "R/M"},
                   {"ap_name": "same name AP", "state_raw": "Idle"}],
    )
    app = FastAPI()
    token, launch_id = "e" * 32, "f" * 32
    app.add_middleware(DesktopSessionMiddleware, token=token)
    install_persistent_fit_ap_resources_route(app, view, launch_id)
    params = {
        "site_id": str(site.site_id), "requested_launch_id": launch_id,
        "ac_id": str(approval.request.ac_id), "address_id": str(address),
        "fit_ap_id": str(approval.request.fit_ap_id),
    }
    with TestClient(app) as client:
        response = client.get("/api/v2/integer/catalog/ac-fit-ap-resources/detail", params=params,
                             headers={DESKTOP_SESSION_HEADER: token})
    assert response.status_code == 200
    assert response.json()["status"] == "ambiguous"
    assert response.json()["resource"] is None


def test_native_fit_ap_detail_reports_absent_current_as_unknown(enrolled_fit_ap):  # noqa: F811
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from netconsole.backend.desktop_session import DESKTOP_SESSION_HEADER, DesktopSessionMiddleware
    from netconsole.backend.v2_persistent_fit_ap_resources import install_persistent_fit_ap_resources_route

    site, approval, *_ = enrolled_fit_ap
    address = site.register_management_address(approval.request.ac_id, "PRIMARY", "192.0.2.13")
    app = FastAPI()
    token, launch_id = "e" * 32, "f" * 32
    app.add_middleware(DesktopSessionMiddleware, token=token)
    install_persistent_fit_ap_resources_route(app, _ReadOnlySite(site.directory, site.site_id, Event()), launch_id)
    params = {
        "site_id": str(site.site_id), "requested_launch_id": launch_id,
        "ac_id": str(approval.request.ac_id), "address_id": str(address),
        "fit_ap_id": str(approval.request.fit_ap_id),
    }
    with TestClient(app) as client:
        response = client.get("/api/v2/integer/catalog/ac-fit-ap-resources/detail", params=params,
                             headers={DESKTOP_SESSION_HEADER: token})
    assert response.status_code == 200
    assert response.json()["status"] == "unknown"
    assert response.json()["reason"] == "current_absent"
    assert response.json()["resource"] is None


@pytest.mark.parametrize("archive_state", [
    "legacy", "unique", "cross_ac_duplicate", "updated_during_capture", "controller_round_trip",
])
def test_ac_resource_capture_persists_raw_before_facts_and_reopens(enrolled_fit_ap, monkeypatch, archive_state):  # noqa: F811
    from dataclasses import replace
    from netconsole.application.rail_transit.v2_machine_transfer import _verify_native_base_return_projection
    from netconsole.repositories.v2_persistent_device_metadata import write_device_metadata

    site, approval, _, _, other_ac, *_ = enrolled_fit_ap
    fit_ap_id = approval.request.fit_ap_id
    metadata = None
    if archive_state != "legacy":
        metadata = write_device_metadata(site, fit_ap_id, vendor=None, model=None, serial="sn-01",
                                         expected_updated_at_ns=None)
    if archive_state == "cross_ac_duplicate":
        with closing(site._open("static")) as static:
            other_ap = static.execute("SELECT fit_ap_id FROM fit_ap_ac WHERE ac_id<>?", (approval.request.ac_id,)).fetchone()[0]
        write_device_metadata(site, other_ap, vendor=None, model=None, serial="SN-01", expected_updated_at_ns=None)
    ac_address = site.register_management_address(approval.request.ac_id, "PRIMARY", "192.0.2.13")
    if archive_state in {"unique", "controller_round_trip"}:
        site.register_management_address(other_ac, "PRIMARY", "192.0.2.14")
    enrollment = approval.reservation.enrollment
    request = capture.IntegerAcResourceCapture(
        site.site_id, approval.request.target.source_id, approval.request.target.generation_id,
        approval.request.ac_id, ac_address, "PRIMARY", "192.0.2.13",
    )
    raw_folder = site.directory / "raw" / "ac_fit_ap_resources" / "session-12"
    raw_folder.mkdir(parents=True)
    raw_path, receipt_path = raw_folder / "1.raw", raw_folder / "1.receipt"
    raw_path.write_bytes(b"")
    receipt_path.write_bytes(b"")
    dynamic_path = site.directory / "dynamic.sqlite3"
    identities = {
        raw_folder: bytes.fromhex("2" * 32), raw_path: bytes.fromhex("3" * 32),
        receipt_path: bytes.fromhex("4" * 32), dynamic_path: bytes.fromhex("1" * 32),
    }

    class Driver:
        def open_checked(self, path, _stack, **_options):
            return path, SimpleNamespace(
                volume=int(enrollment.approved_root_volume_id, 16),
                file_id=identities.get(path, bytes.fromhex("5" * 32)),
            )

        def snapshot_length(self, path, limit):
            length = path.stat().st_size
            if length > limit:
                raise ValueError("synthetic snapshot exceeds bound")
            return length

        def read_snapshot(self, path, size):
            return path.read_bytes()[:size]

    @contextmanager
    def pin(root):
        assert root == enrollment.root
        yield SimpleNamespace(
            api=Driver(), acl=SimpleNamespace(check=lambda *_args, **_kwargs: None),
            file_id=enrollment.approved_root_file_id, volume_id=enrollment.approved_root_volume_id,
        )

    @contextmanager
    def reserve(_reservation, *, approved_static_file_id=None):
        assert approved_static_file_id in (None, "5" * 32)
        view = _ReadOnlySite(site.directory, site.site_id, Event())
        try:
            yield view
        finally:
            view.closed.set()

    monkeypatch.setattr(ac_resources, "pin_persistent_windows_root", pin)
    monkeypatch.setattr(ac_resources, "_reserve_persistent_v2_collector", reserve)
    monkeypatch.setattr(ac_resources, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    monkeypatch.setattr(capture, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    monkeypatch.setattr(capture, "time_ns", lambda: 101)
    original_publish_pair = ac_resources._publish_approved_empty_pair
    monkeypatch.setattr(
        ac_resources, "_publish_approved_empty_pair",
        lambda *args, **kwargs: original_publish_pair(
            *args, **kwargs, write_and_flush=lambda path, data: path.write_bytes(data),
        ),
    )
    reservation = ApprovedV2CollectorReservation(enrollment, "d" * 32)
    slot = ApprovedAcResourceSlot(
        reservation, request, 12, "1" * 32, "2" * 32, "3" * 32, "4" * 32, "5" * 32,
    )
    outputs = {
        "display wlan ap all": "AP name APID State Model Serial ID Group name Online time\nAP-01 1 R/M WA6624X SN-01 default 1:00:00\n",
        "display wlan ap all address": "AP name IP address MAC address\nAP-01 192.0.2.41 0011-2233-4455\n",
        "display wlan ap all radio": "AP name RID State Channel BW Usage TxPower Clients\nAP-01 1 Up 149 40 27 17 0\n",
        "display wlan ap all connection-record": "AP name IP address State Time\nAP-01 192.0.2.41 Run 12-24 10:00:00\n",
        "display wlan ap unauthenticated":"% Unrecognized command",
    }

    class Session:
        host = "192.0.2.13"

        def send_command_timing(self, command, **_kwargs):
            if archive_state == "updated_during_capture" and command == capture.CONNECTION_RECORD_COMMAND:
                write_device_metadata(site, fit_ap_id, vendor=None, model=None, serial="SN-02",
                                      expected_updated_at_ns=metadata.updated_at_ns)
            if archive_state == "controller_round_trip" and command == capture.CONNECTION_RECORD_COMMAND:
                replace_fit_ap_controller(site, fit_ap_id, "same name AP", None, other_ac,
                                          "same name AC", None, "192.0.2.14", None,
                                          expected_ac_id=request.ac_id, expected_assignment_period=0)
                replace_fit_ap_controller(site, fit_ap_id, "same name AP", None, request.ac_id,
                                          "same name AC", None, "192.0.2.13", None,
                                          expected_ac_id=other_ac, expected_assignment_period=1)
            return outputs[command]

    projection = ac_resources.capture_approved_ac_resources(
        slot, session=Session(), budget=ResourceBudget(),
        sample=lambda: ResourceSample(ResourceBudget().disk_soft_bytes + 1), stop=Event(),
    )
    view = _ReadOnlySite(site.directory, site.site_id, Event())
    admission = admit_collection_task(
        view, operation="AC_FIT_AP_RESOURCES", session_id=12,
        source_id=request.source_id, generation_id=request.generation_id,
        device_id=request.ac_id, address_id=request.address_id, role=request.role,
        admitted_at_ns=100,
    )
    transition_collection_task(view, admission, expected="ADMITTED", state="DISPATCH_CLAIMED")
    transition_collection_task(view, admission, expected="DISPATCH_CLAIMED", state="RUNNING")
    with pytest.raises(PermissionError, match="exact collection admission"):
        ac_resources.publish_approved_ac_resources(projection, admission=replace(admission, role="BACKUP"))
    stop = Event()
    stop.set()
    with pytest.raises(InterruptedError, match="before terminal commit"):
        ac_resources.publish_approved_ac_resources(projection, admission=admission, stop=stop)
    assert read_fit_ap_resource_current(view, ac_id=request.ac_id, address_id=request.address_id)["status"] == "absent"
    with closing(site._open("history")) as db:
        assert db.execute("SELECT count(*) FROM fit_ap_resource_facts").fetchone() == (0,)
        assert db.execute("SELECT count(*) FROM collection_history_index").fetchone() == (0,)
    assert ac_resources.publish_approved_ac_resources(projection, admission=admission) == 1
    assert raw_path.read_bytes() == projection.raw_payload
    assert receipt_path.stat().st_size > 0
    current = read_fit_ap_resource_current(view, ac_id=request.ac_id, address_id=request.address_id)
    assert current["status"] == "observed" and current["items"][0]["ap_name"] == "AP-01"
    with closing(site._open("history")) as db:
        assert db.execute("SELECT task_id,raw_receipt_sha256 FROM collection_history_index").fetchone() == (
            admission.task_id, projection.receipt_sha256,
        )
    restarted = _ReadOnlySite(site.directory, site.site_id, Event())
    assert read_fit_ap_resource_current(restarted, ac_id=request.ac_id, address_id=request.address_id)["status"] == "observed"
    if archive_state == "unique":
        write_device_metadata(site, fit_ap_id, vendor=None, model=None, serial="SN-02",
                              expected_updated_at_ns=metadata.updated_at_ns)
        replace_fit_ap_controller(site, fit_ap_id, "same name AP", None, other_ac,
                                  "same name AC", None, "192.0.2.14", None,
                                  expected_ac_id=request.ac_id, expected_assignment_period=0)

    _, snapshots, _ = resource_repository.read_fit_ap_resource_snapshot_event_page(
        restarted, ac_id=request.ac_id, address_id=request.address_id, from_ns=0, before_ns=200, limit=1,
    )
    snapshot, = snapshots
    observation = ac_resources.read_ac_connection_observation(
        restarted, snapshot, mac="001122334455", role="PRIMARY", address="192.0.2.13",
    )
    assert observation["record"]["device_time"] == "12-24 10:00:00"
    assert observation.get("fit_ap_id") == (fit_ap_id if archive_state == "unique" else None)
    retained = json.loads(projection.raw_payload)
    assert {command: retained[command] for command in outputs} == outputs
    assert (capture.FIT_AP_CAPTURE_IDENTITY in retained) == (archive_state == "unique")
    assert _verify_native_base_return_projection({
        "operation": "AC_FIT_AP_RESOURCES", "device_local_id": request.ac_id,
        "observed_at_ns": projection.observed_at_ns, "items": list(projection.resources),
    }, projection.raw_payload, site_id=site.site_id, source_id=request.source_id,
        generation_id=request.generation_id, required=True)


def test_live_ac_current_requires_exact_idle_owner_and_pins_current_source_generation(enrolled_fit_ap, monkeypatch):  # noqa: F811
    from dataclasses import replace
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from netconsole.backend import v2_product_ac_resources_approval as owner_module
    from netconsole.backend.desktop_session import DESKTOP_SESSION_HEADER, DesktopSessionMiddleware
    from netconsole.backend.v2_persistent_fit_ap_resources import install_persistent_fit_ap_resources_route
    from netconsole.core.v2_integer_identity import SourceDeviceKey

    site, approval, *_ = enrolled_fit_ap
    ac_id = approval.request.ac_id
    address = site.register_management_address(ac_id, "PRIMARY", "192.0.2.13")
    source, generation = approval.request.target.source_id, approval.request.target.generation_id
    enrollment = approval.reservation.enrollment
    request = capture.IntegerAcResourceCapture(site.site_id, source, generation, ac_id, address, "PRIMARY", "192.0.2.13")
    slot = ApprovedAcResourceSlot(approval.reservation, request, 12, "1"*32, "2"*32, "3"*32, "4"*32, "5"*32)
    launch, token = "a"*32, "b"*32
    grant = SimpleNamespace(slot=slot, launch=launch)
    identity = slot.dynamic_file_id
    pin_calls = []

    @contextmanager
    def hold(_selection, _receipt, requested_launch):
        assert requested_launch == launch
        yield grant

    @contextmanager
    def reserve(reservation, *, approved_static_file_id):
        assert (reservation, approved_static_file_id) == (slot.reservation, slot.static_file_id)
        scoped = _ReadOnlySite(site.directory, site.site_id, Event())
        try:
            yield scoped
        finally:
            scoped.closed.set()

    class Driver:
        def open_checked(self, path, _stack, **options):
            assert path == site.directory / "dynamic.sqlite3"
            assert options["snapshot_reader"] is True and options["raw_writer"] is False
            pin_calls.append(path)
            return path, SimpleNamespace(volume=int(enrollment.approved_root_volume_id, 16), file_id=bytes.fromhex(identity))

    @contextmanager
    def pin(root):
        assert root == enrollment.root
        yield SimpleNamespace(api=Driver(), acl=SimpleNamespace(check=lambda *_a, **_k: None),
                              volume_id=enrollment.approved_root_volume_id, file_id=enrollment.approved_root_file_id)

    monkeypatch.setattr(owner_module, "_hold_native_grant", hold)
    monkeypatch.setattr(owner_module, "_reserve_persistent_v2_collector", reserve)
    monkeypatch.setattr(owner_module, "pin_persistent_windows_root", pin)
    owner = owner_module.ProductAcResourceOwner(
        None, None, launch, credential_provider=lambda *_: None, budget=ResourceBudget(),
        sample=lambda: ResourceSample(ResourceBudget().disk_soft_bytes + 1),
    )
    full = _ReadOnlySite(site.directory, site.site_id, Event())
    static_only = replace(full, domains=("static",))
    publish_fit_ap_resource_snapshot(
        full, task_id=21, session_id=22, ac_id=ac_id, address_id=address, source_id=source,
        generation_id=generation, observed_at_ns=101, evidence="a"*64, resources=[{"ap_name": "AP-01"}],
    )
    app = FastAPI()
    app.add_middleware(DesktopSessionMiddleware, token=token)
    install_persistent_fit_ap_resources_route(app, static_only, launch, owner=owner)
    params = {"site_id": str(site.site_id), "requested_launch_id": launch,
              "ac_id": str(ac_id), "address_id": str(address)}
    headers = {DESKTOP_SESSION_HEADER: token}
    uri = "/api/v2/integer/catalog/ac-fit-ap-resources"
    with TestClient(app) as client:
        assert client.get(uri, params=params).status_code == 401
        assert client.get(uri, params=params | {"address_id": str(address + 1)}, headers=headers).status_code == 403
        assert pin_calls == []
        owner._lock.acquire()
        try:
            assert client.get(uri, params=params, headers=headers).status_code == 503
        finally:
            owner._lock.release()
        assert not pin_calls
        before = {path.name: path.read_bytes() for path in site.directory.glob("*.sqlite3")}
        response = client.get(uri, params=params, headers=headers)
        assert response.status_code == 200 and response.json()["items"] == [{"ap_name": "AP-01"}]
        assert len(pin_calls) == 1
        assert before == {path.name: path.read_bytes() for path in site.directory.glob("*.sqlite3")}
        identity = "9"*32
        assert client.get(uri, params=params, headers=headers).status_code == 403
        identity = slot.dynamic_file_id
        next_generation = site.enroll_source_generation(source)
        site.bind_source_device(SourceDeviceKey(source, next_generation, 10), ac_id)
        assert client.get(uri, params=params, headers=headers).json()["status"] == "absent"
        stale_before = {path.name: path.read_bytes() for path in site.directory.glob("*.sqlite3")}
        with pytest.raises(PermissionError, match="generation"):
            publish_fit_ap_resource_snapshot(
                full, task_id=23, session_id=24, ac_id=ac_id, address_id=address, source_id=source,
                generation_id=generation, observed_at_ns=102, evidence="b"*64, resources=[{"ap_name": "stale"}],
            )
        assert stale_before == {path.name: path.read_bytes() for path in site.directory.glob("*.sqlite3")}
        with closing(site._open("history")) as db:
            assert db.execute("SELECT resources_json FROM fit_ap_resource_facts WHERE task_id=21").fetchone() == ('[{"ap_name":"AP-01"}]',)
        owner.request_shutdown()
        assert client.get(uri, params=params, headers=headers).status_code == 503

    no_owner = FastAPI()
    no_owner.add_middleware(DesktopSessionMiddleware, token=token)
    install_persistent_fit_ap_resources_route(no_owner, static_only, launch)
    with TestClient(no_owner) as client:
        assert client.get(uri, params=params, headers=headers).status_code == 503


def test_ac_resource_pagination_reports_total_and_never_mixes_replaced_snapshot(enrolled_fit_ap):  # noqa: F811
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from netconsole.backend.desktop_session import DESKTOP_SESSION_HEADER, DesktopSessionMiddleware
    from netconsole.backend.v2_persistent_fit_ap_resources import install_persistent_fit_ap_resources_route

    site, approval, *_ = enrolled_fit_ap
    ac_id = approval.request.ac_id
    address = site.register_management_address(ac_id, "PRIMARY", "192.0.2.13")
    view = _ReadOnlySite(site.directory, site.site_id, Event())
    items = [{"ap_name": f"AP-{i}"} for i in range(1001)]
    items[0].update(state_raw="R/M",state="R/M")
    items[1].update(state_raw="OFFLINE")
    items[2].update(state_raw="J")
    items[3].update(state_raw="R",state="OFFLINE")
    items[4].update(rid1_status="Up")
    items[5].update(state="unexpected firmware state")
    items[-1].update(state_raw="R/B")
    reported={"running":2,"offline":1,"other_known":1,"unknown":997}
    first = dict(task_id=91, session_id=92, ac_id=ac_id, address_id=address,
                 source_id=approval.request.target.source_id, generation_id=approval.request.target.generation_id,
                 observed_at_ns=101, evidence="a"*64, resources=items)
    publish_fit_ap_resource_snapshot(view, **first)
    app = FastAPI()
    token, launch = "e"*32, "f"*32
    app.add_middleware(DesktopSessionMiddleware, token=token)
    install_persistent_fit_ap_resources_route(app, view, launch)
    params = {"site_id": str(site.site_id), "requested_launch_id": launch, "ac_id": str(ac_id), "address_id": str(address), "limit": "1000"}
    headers = {DESKTOP_SESSION_HEADER: token}
    uri = "/api/v2/integer/catalog/ac-fit-ap-resources"
    with TestClient(app) as client:
        first_page = client.get(uri, params=params, headers=headers).json()
        assert first_page["total_count"] == 1001 and len(first_page["items"]) == 1000
        assert first_page["reported_states"]==reported
        assert first_page["next_cursor"].endswith(":1000")
        continuation = params | {"cursor": first_page["next_cursor"]}
        last_page = client.get(uri, params=continuation, headers=headers).json()
        assert last_page["total_count"] == 1001 and last_page["items"] == items[-1:] and last_page["next_cursor"] is None
        assert last_page["reported_states"]==reported
        assert first_page["items"] + last_page["items"] == items
        from openpyxl import load_workbook
        from io import BytesIO
        export={key:value for key,value in params.items() if key!="limit"}|{"role":"PRIMARY","address":"192.0.2.13",
            **{key:str(first_page[key]) for key in ("source_id","generation_id","observed_at_ns","evidence")}}
        response=client.get(uri+"/export",params=export,headers=headers)
        assert response.status_code==200,response.text[:100]
        workbook=load_workbook(BytesIO(response.content),read_only=True)
        rows=list(workbook["AC采集资源快照"].values)
        assert len(rows)==1002 and rows[-1][0]=="AP-1000"
        last_export=dict(zip(rows[0],rows[-1],strict=True))
        assert last_export["报告 AP 型号"] is None and last_export["Radio 3 客户端数"] is None
        assert last_export["报告 AP 状态"]=="R/B"
        workbook.close()

        assert client.get(uri, params=params | {"cursor": "invalid"}, headers=headers).status_code == 400
        assert client.get(uri, params=params | {"other_scope": "1"}, headers=headers).status_code == 400
        publish_fit_ap_resource_snapshot(view, **(first | {
            "task_id": 93, "session_id": 94, "observed_at_ns": 102, "evidence": "b"*64, "resources": [{"ap_name": "new"}],
        }))
        assert client.get(uri, params=continuation, headers=headers).status_code == 409
        assert client.get(uri+"/export",params=export,headers=headers).status_code==409
        latest = client.get(uri, params=params, headers=headers).json()
        assert latest["total_count"] == 1 and latest["next_cursor"] is None and latest["items"] == [{"ap_name": "new"}]
        assert latest["reported_states"]=={"running":0,"offline":0,"other_known":0,"unknown":1}


def test_ac_resource_search_filters_snapshot_before_pagination_and_binds_cursor(enrolled_fit_ap):  # noqa: F811
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from netconsole.backend.desktop_session import DESKTOP_SESSION_HEADER, DesktopSessionMiddleware
    from netconsole.backend.v2_persistent_fit_ap_resources import install_persistent_fit_ap_resources_route

    site, approval, *_ = enrolled_fit_ap
    ac_id = approval.request.ac_id
    address = site.register_management_address(ac_id, "PRIMARY", "192.0.2.13")
    view = _ReadOnlySite(site.directory, site.site_id, Event())
    resources = [
        {"ap_name": "Observed North", "ap_ip": "192.0.2.41", "ap_mac": "0011-2233-4455", "group_name": "north"},
        {"ap_name": "Observed South", "ap_ip": "192.0.2.42", "ap_mac": "0011-2233-4466", "group_name": "south"},
        {"ap_name": "Observed West", "ap_ip": "192.0.2.43", "ap_mac": "0011-2233-4477", "group_name": "north"},
    ]
    publish_fit_ap_resource_snapshot(
        view, task_id=91, session_id=92, ac_id=ac_id, address_id=address,
        source_id=approval.request.target.source_id, generation_id=approval.request.target.generation_id,
        observed_at_ns=101, evidence="a" * 64, resources=resources,
    )
    app = FastAPI()
    token, launch = "e" * 32, "f" * 32
    app.add_middleware(DesktopSessionMiddleware, token=token)
    install_persistent_fit_ap_resources_route(app, view, launch)
    params = {"site_id": str(site.site_id), "requested_launch_id": launch,
              "ac_id": str(ac_id), "address_id": str(address)}
    headers = {DESKTOP_SESSION_HEADER: token}
    uri = "/api/v2/integer/catalog/ac-fit-ap-resources"
    with TestClient(app) as client:
        for search, expected in (("south", resources[1]), ("192.0.2.43", resources[2]), ("00:11:22:33:44:55", resources[0])):
            response = client.get(uri, params=params | {"search": search}, headers=headers)
            assert response.status_code == 200
            assert response.json()["items"] == [expected]
            assert response.json()["filtered_total_count"] == 1
            assert "fit_ap_id" not in response.json()["items"][0]
        filters = {"search": "  OBSERVED  ", "group_name": "north", "limit": "1"}
        combined = client.get(uri, params=params | filters, headers=headers).json()
        assert combined["items"] == [resources[0]]
        assert combined["total_count"] == 3 and combined["filtered_total_count"] == 2
        continuation = {"cursor": combined["next_cursor"]}
        second = client.get(uri, params=params | filters | continuation, headers=headers).json()
        assert second["items"] == [resources[2]] and second["next_cursor"] is None
        assert client.get(uri, params=params | continuation | {"search": "Observed"}, headers=headers).status_code == 409
        assert client.get(uri, params=params | filters | continuation | {"search": "observ"}, headers=headers).status_code == 409
        assert client.get(uri, params=params | filters | {"cursor": "invalid"}, headers=headers).status_code == 400
        no_match = client.get(uri, params=params | filters | {"search": "South"}, headers=headers).json()
        assert no_match["status"] == "observed" and no_match["items"] == [] and no_match["filtered_total_count"] == 0
        publish_fit_ap_resource_snapshot(
            view, task_id=93, session_id=94, ac_id=ac_id, address_id=address,
            source_id=approval.request.target.source_id, generation_id=approval.request.target.generation_id,
            observed_at_ns=102, evidence="b" * 64, resources=resources,
        )
        assert client.get(uri, params=params | filters | continuation, headers=headers).status_code == 409


def test_ac_resource_wrong_private_dispatch_never_consumes_credential_admits_or_calls_host(enrolled_fit_ap, monkeypatch, finite_catalog_scheduler):  # noqa: F811
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from netconsole.backend import v2_product_ac_resources_approval as owner_module
    from netconsole.backend.desktop_session import DESKTOP_SESSION_HEADER, DesktopSessionMiddleware
    from netconsole.backend.v2_persistent_ac_resources import install_persistent_ac_resource_route
    from netconsole.backend.v2_product_fit_ap_credentials import PendingAcResourceCredential

    site, approval, *_ = enrolled_fit_ap
    ac_id = approval.request.ac_id
    address = site.register_management_address(ac_id, "PRIMARY", "192.0.2.13")
    request = capture.IntegerAcResourceCapture(
        site.site_id, approval.request.target.source_id, approval.request.target.generation_id,
        ac_id, address, "PRIMARY", "192.0.2.13",
    )
    slot = ApprovedAcResourceSlot(approval.reservation, request, 12, "1"*32, "2"*32, "3"*32, "4"*32, "5"*32)
    launch, token, dispatch = "a"*32, "b"*32, "c"*32
    grant = SimpleNamespace(slot=slot, launch=launch, location=SimpleNamespace(directory=site.directory))
    calls = []

    @contextmanager
    def hold(*args):
        calls.append("grant")
        yield grant

    @contextmanager
    def profile(*_args):
        calls.append("profile")
        # The right dispatch reaches independent approval; the test deliberately
        # stops before any real profile access, native admission or command.
        raise PermissionError("synthetic protected-profile boundary")
        yield

    monkeypatch.setattr(owner_module, "_hold_native_grant", hold)
    monkeypatch.setattr(owner_module, "_protected_profile", profile)
    monkeypatch.setattr(owner_module, "_reserve_persistent_v2_collector", lambda *_a, **_k: pytest.fail("must not reserve in this test"))
    monkeypatch.setattr(owner_module, "open_native_ac_resource_ssh_session", lambda *_a, **_k: pytest.fail("must not open a Host command session"))
    pending = PendingAcResourceCredential(launch, slot)
    pending.supply(pending.scope, 22, "synthetic-user", "synthetic-password", dispatch)
    owner = owner_module.ProductAcResourceOwner(
        None, None, launch, credential_provider=pending, budget=ResourceBudget(),
        sample=lambda: ResourceSample(ResourceBudget().disk_soft_bytes + 1),
    )
    live = _ReadOnlySite(site.directory, site.site_id, Event(), domains=("static",))
    app = FastAPI()
    app.add_middleware(DesktopSessionMiddleware, token=token)
    install_persistent_ac_resource_route(app, live, launch, owner=owner, scheduler=finite_catalog_scheduler)
    params = {"site_id": str(site.site_id), "requested_launch_id": launch,
              "ac_id": str(ac_id), "address_id": str(address)}
    headers = {DESKTOP_SESSION_HEADER: token}
    uri = "/api/v2/integer/catalog/ac-fit-ap-resources/collect"
    before = {path.name: path.read_bytes() for path in site.directory.glob("*.sqlite3")}
    with TestClient(app) as client:
        for wrong in (None, "d"*32, "x", ""):
            request_headers = headers if wrong is None else headers | {"x-netconsole-ac-resource-request": wrong}
            response = client.post(uri, params=params, headers=request_headers)
            assert response.status_code == 403
            assert calls == ["grant"]  # constructor only
            assert pending.ready and pending.authorized(dispatch)
            assert owner.last_task_id is None and owner._used is False
        response = client.post(uri, params=params, headers=headers | {"x-netconsole-ac-resource-request": dispatch})
        assert response.status_code == 403  # synthetic protected-profile failure, not dispatch rejection
        assert calls == ["grant", "grant", "profile"]
        assert pending.ready and owner.last_task_id is None
    assert before == {path.name: path.read_bytes() for path in site.directory.glob("*.sqlite3")}
