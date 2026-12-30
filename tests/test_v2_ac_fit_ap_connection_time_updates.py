from contextlib import closing
from datetime import UTC, datetime, timedelta, timezone
from hashlib import sha256
import json
from threading import Event

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from netconsole.application.rail_transit.v2_persistent_ac_resources import _receipt
from netconsole.application.rail_transit.v2_persistent_fit_ap_resources import (
    CONNECTION_RECORD_COMMAND, FIT_AP_CAPTURE_IDENTITY, IntegerAcResourceCapture, _raw_payload, _resource_rows,
    fit_ap_serial_fingerprint,
)
from netconsole.backend.desktop_session import DESKTOP_SESSION_HEADER, DesktopSessionMiddleware
from netconsole.backend.v2_persistent_fit_ap_resources import install_persistent_fit_ap_resources_route
from netconsole.backend.v2_product_tasks_history import install_closed_task_summaries
from netconsole.parsers.h3c.ac import wlan_ap_connection_record_parser as connection_parser
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.repositories.v2_persistent_collection_tasks import (
    admit_collection_task, finish_collection_task, transition_collection_task,
)
from netconsole.repositories.v2_persistent_fit_ap_resources import (
    _same_resource_projection_except_host_clock, publish_fit_ap_resource_snapshot,
)
from test_v2_persistent_fit_ap import enrolled_fit_ap  # noqa: F401


@pytest.mark.parametrize("second_token, stored_years, compatible", [
    pytest.param("01-01 00:00:02", (2026, 2027), False, id="same-token-conflict"),
    pytest.param("01-01 08:00:02", (2026, 2027), False, id="disjoint-reference-windows"),
    pytest.param("01-01 08:00:02", (2027, 2026), True, id="overlapping-reference-windows"),
    pytest.param("01-01 08:00:02", (2026, 2026), True, id="both-use-capture-year"),
])
def test_connection_replay_requires_one_capture_host_clock(second_token, stored_years, compatible):
    observed = datetime(2026, 7, 2, 8, tzinfo=UTC)
    stored, replayed = [], []
    for apid, (token, year) in enumerate(zip(("01-01 00:00:02", second_token), stored_years, strict=True), 1):
        row = {"apid": apid, "connection_time": token, "raw_time": token, "updated_at": observed.isoformat()}
        stored.append(dict(row, resolved_time=f"{year}-{token}"))
        replayed.append(dict(row, resolved_time=f"2027-{token}"))
    assert _same_resource_projection_except_host_clock(
        json.dumps(stored, sort_keys=True, separators=(",", ":")),
        json.dumps(replayed, sort_keys=True, separators=(",", ":")),
        int(observed.timestamp()) * 1_000_000_000,
    ) is compatible


@pytest.mark.parametrize("later, expected_update", [
    pytest.param({}, True, id="new-device-time-while-still-running"),
    pytest.param({"previous_id": 9_007_199_254_740_993, "capture_id": 9_007_199_254_740_993,
                  "expected_id": "9007199254740993"}, True, id="same-captured-fit-ap"),
    pytest.param({"previous_id": 40}, True, id="identity-only-in-previous-capture"),
    pytest.param({"capture_id": 40}, True, id="identity-only-in-current-capture"),
    pytest.param({"previous_id": 40, "capture_id": 40, "duplicate_serial": True}, True, id="ambiguous-capture-serial"),
    pytest.param({"previous_id": 40, "capture_id": 41}, False, id="captured-fit-ap-replaced"),
    pytest.param({"role": "BACKUP"}, False, id="original-role-changed"),
    pytest.param({"endpoint": "192.0.2.14"}, False, id="original-endpoint-changed"),
    pytest.param({"serial": "SN-02"}, False, id="serial-conflict"),
    pytest.param({"mac": "0011-2233-4466"}, False, id="mac-conflict"),
    pytest.param({"shared_mac": "0100-5e00-0001"}, False, id="multicast-ap-mac"),
    pytest.param({"shared_mac": "ffff-ffff-ffff"}, False, id="broadcast-ap-mac"),
    pytest.param({"shared_mac": "0000-0000-0000"}, False, id="zero-ap-mac"),
    pytest.param({"shared_mac": "0200-0000-0001"}, True, id="locally-administered-unicast-ap-mac"),
    pytest.param({"device_time": "12-28 14:59:59"}, False, id="clock-regression"),
    pytest.param({"device_time": "12-29 00:00:00"}, False, id="clock-day-changed"),
    pytest.param({"device_time": "12-28 25:00:02"}, False, id="invalid-device-time"),
    pytest.param({"device_time": "12-28 15:00:01"}, False, id="same-device-time"),
    pytest.param({"device_time": None}, False, id="record-command-not-captured"),
    pytest.param({"duplicate": True}, False, id="ambiguous-record-rows"),
    pytest.param({"record_state": "Join"}, False, id="run-not-confirmed"),
    pytest.param({"replay": (datetime(2026, 7, 2, 8, tzinfo=UTC), 0, 8, "01-01 00:00",
                              "2026-01-01 00:00:02", "2027-01-01 00:00:02")}, True, id="host-zone-changes-year"),
    pytest.param({"replay": (datetime(2026, 1, 1, 0, 30, tzinfo=UTC), -8, 0, "02-29 00:00",
                              "2024-02-29 00:00:02", None)}, True, id="host-zone-changes-leap-day-resolution"),
])
def test_capwap_establishment_time_updates_keep_exact_snapshot_proof(
    enrolled_fit_ap, later, expected_update, monkeypatch,  # noqa: F811
):
    site, approval, *_ = enrolled_fit_ap
    ac_id = approval.request.ac_id
    source_id = approval.request.target.source_id
    generation_id = approval.request.target.generation_id
    address_id = site.register_management_address(ac_id, "PRIMARY", "192.0.2.13")
    view = _ReadOnlySite(site.directory, site.site_id, Event())
    current = dict(later)
    replay = current.pop("replay", None)
    previous_id = current.pop("previous_id", None)
    expected_id = current.pop("expected_id", None)
    captured_at = datetime(2026, 12, 28, 7, tzinfo=UTC)
    clock_prefix = "12-28 15:00"

    def simulate_host_zone(offset):
        def local_reference(value):
            parsed = datetime.fromisoformat(value) if isinstance(value, str) else value
            if parsed.tzinfo is None:
                return parsed
            return parsed.astimezone(timezone(timedelta(hours=offset))).replace(tzinfo=None)

        monkeypatch.setattr(connection_parser, "_coerce_datetime", local_reference)

    if replay is not None:
        captured_at, capture_offset, replay_offset, clock_prefix, captured_guess, replayed_guess = replay
        simulate_host_zone(capture_offset)
    base_ns = int(captured_at.timestamp()) * 1_000_000_000
    previous_device_time = f"{clock_prefix}:01"
    current_device_time = f"{clock_prefix}:02"

    def publish(index, *, device_time="12-28 15:00:02", mac="0011-2233-4455", serial="SN-01",
                role="PRIMARY", endpoint="192.0.2.13", duplicate=False, record_state="Run",
                capture_id=None, duplicate_serial=False):
        if role != "PRIMARY" or endpoint != "192.0.2.13":
            with closing(site._open("static", writable=True)) as db, db:
                db.execute("UPDATE management_addresses SET role=?,address=? WHERE address_id=?",
                           (role, endpoint, address_id))
        session = index + 100
        observed = base_ns + index * 2_000_000_000
        admission = admit_collection_task(
            view, operation="AC_FIT_AP_RESOURCES", session_id=session, source_id=source_id,
            generation_id=generation_id, device_id=ac_id, address_id=address_id,
            role=role, admitted_at_ns=observed - 1,
        )
        transition_collection_task(view, admission, expected="ADMITTED", state="DISPATCH_CLAIMED")
        transition_collection_task(view, admission, expected="DISPATCH_CLAIMED", state="RUNNING")
        outputs = {
            "display wlan ap all": "AP name APID State Model Serial ID Group name Online time\n"
                                   f"AP-01 7 R/M WA6624X {serial} default 1:00:00\n",
            "display wlan ap all address": f"AP name IP address MAC address\nAP-01 192.0.2.41 {mac}\n",
            "display wlan ap all radio": "AP name RID State Channel BW Usage TxPower Clients\n"
                                         "AP-01 1 Up 149 40 27 17 0\n",
        }
        if device_time is not None:
            records = f"AP name IP address State Time\nAP-01 192.0.2.41 {record_state} {device_time}\n"
            if duplicate:
                records += "AP-01 192.0.2.41 Run 12-28 15:00:03\n"
            outputs[CONNECTION_RECORD_COMMAND] = records
        if capture_id is not None:
            outputs[FIT_AP_CAPTURE_IDENTITY] = json.dumps(
                {fit_ap_serial_fingerprint(serial): capture_id}, separators=(",", ":"),
            )
        if duplicate_serial:
            outputs["display wlan ap all"] += f"AP-02 8 R/M WA6624X {serial} default 1:00:00\n"
            outputs["display wlan ap all address"] += "AP-02 192.0.2.42 0011-2233-4477\n"
        raw = _raw_payload(outputs)
        capture = IntegerAcResourceCapture(site.site_id, source_id, generation_id, ac_id, address_id, role, endpoint)
        receipt = _receipt(capture, session, raw, observed)
        folder = site.directory / "raw" / "ac_fit_ap_resources" / f"session-{session}"
        folder.mkdir(parents=True)
        (folder / "1.raw").write_bytes(raw)
        (folder / "1.receipt").write_bytes(receipt)
        rows = list(_resource_rows(outputs, ac_id, observed))
        publish_fit_ap_resource_snapshot(
            view, task_id=admission.task_id, session_id=session, ac_id=ac_id, address_id=address_id,
            source_id=source_id, generation_id=generation_id, observed_at_ns=observed,
            evidence=sha256(raw).hexdigest(), resources=rows,
        )
        finish_collection_task(
            view, admission, outcome="OBSERVED", fact_count=len(rows), raw_receipt_sha256=sha256(receipt).hexdigest(),
            raw_file_id=f"{index * 2:032x}", receipt_file_id=f"{index * 2 + 1:032x}",
            raw_locator=f"ac_fit_ap_resources/session-{session}/1.raw", observed_at_ns=observed,
        )
        return raw, {
            "task_id": admission.task_id, "session_id": session, "observed_at_ns": str(observed),
            "raw_sha256": sha256(raw).hexdigest(), "raw_receipt_sha256": sha256(receipt).hexdigest(),
        }

    shared_mac = current.pop("shared_mac", "0011-2233-4455")
    current.setdefault("mac", shared_mac)
    current.setdefault("device_time", current_device_time)
    prior_raw, prior_proof = publish(1, device_time=previous_device_time, mac=shared_mac, capture_id=previous_id)
    current_raw, current_proof = publish(2, **current)
    publish(3, **current)
    if replay is not None:
        current_stamp = int(current_proof["observed_at_ns"])
        outputs = json.loads(current_raw)
        assert _resource_rows(outputs, ac_id, current_stamp)[0].get("resolved_time") == captured_guess
        simulate_host_zone(replay_offset)
        assert _resource_rows(outputs, ac_id, current_stamp)[0].get("resolved_time") == replayed_guess
    app = FastAPI()
    token, launch = "e" * 32, "f" * 32
    app.add_middleware(DesktopSessionMiddleware, token=token)
    install_persistent_fit_ap_resources_route(app, view, launch)
    install_closed_task_summaries(app, view, launch)
    path = "/api/v2/integer/catalog/ac-fit-ap-resources/history-events"
    scope = {"site_id": str(site.site_id), "requested_launch_id": launch}
    params = scope | {"ac_id": str(ac_id), "address_id": str(address_id), "from_ns": str(base_ns),
                      "before_ns": str(base_ns + 10_000_000_000), "limit": "1"}
    headers = {DESKTOP_SESSION_HEADER: token}
    with TestClient(app) as client:
        pages = []
        for index in range(3):
            response = client.get(path, params=params, headers=headers)
            assert response.status_code == 200, response.text
            page = response.json()
            assert page["scanned_snapshots"] == 1 and page["events"] == []
            assert page["has_more"] == (index < 2)
            pages.append(page)
            cursor = page["next_cursor"]
            if cursor:
                params |= {"after_ns": cursor["observed_at_ns"], "after_task_id": str(cursor["task_id"])}
        assert pages[0]["capwap_establishment_updates"] == pages[2]["capwap_establishment_updates"] == []
        if not expected_update:
            assert pages[1]["capwap_establishment_updates"] == []
            return
        update, = pages[1]["capwap_establishment_updates"]
        assert update == {
            "ac_id": ac_id, "address_id": address_id, "role": "PRIMARY", "address": "192.0.2.13",
            "source_id": source_id, "generation_id": generation_id,
            "apid": 7, "ap_name": "AP-01", "ap_mac": shared_mac.replace("-", ""),
            "device_time_source": "AC_CONNECTION_RECORD", "observed_at_source": "AC_RESOURCE_CAPTURE",
            "previous_device_time": previous_device_time, "device_time": current_device_time,
            **({"fit_ap_id": expected_id, "fit_ap_assignment_period": "0"} if expected_id is not None else {}),
            **{f"previous_{key}": value for key, value in prior_proof.items()}, **current_proof,
        }
        for prefix, original in (("previous_", prior_raw), ("", current_raw)):
            result = client.get(f"/api/v2/integer/tasks/history/{update[prefix + 'task_id']}/raw", params=scope | {
                "session_id": str(update[prefix + "session_id"]),
                "receipt_sha256": update[prefix + "raw_receipt_sha256"],
            }, headers=headers)
            assert result.status_code == 200 and result.content == original
            assert result.headers["x-netconsole-raw-payload-sha256"] == update[prefix + "raw_sha256"]

        if replay is not None:
            window = scope | {"ac_id": str(ac_id), "address_id": str(address_id),
                              "from_ns": str(current_stamp), "before_ns": str(current_stamp + 1)}
            connection_path = path.replace("history-events", "connection-history")
            connection_query = window | {"role": "PRIMARY", "address": "192.0.2.13", "ap_mac": "001122334455"}
            result = client.get(connection_path, params=connection_query, headers=headers)
            assert result.status_code == 200, result.text
            observation, = result.json()["observations"]
            assert observation["record"]["device_time"] == current_device_time
            assert observation["raw_receipt_sha256"] == current_proof["raw_receipt_sha256"]

            statement = "UPDATE fit_ap_resource_facts SET resources_json=? WHERE task_id=?"
            task = current_proof["task_id"]
            with closing(site._open("history")) as db:
                stored, = db.execute("SELECT resources_json FROM fit_ap_resource_facts WHERE task_id=?", (task,)).fetchone()
            for field, invalid in (("resolved_time", f"2000-{current_device_time}"),
                                   ("resolved_time", f"{captured_guess[:5]}{clock_prefix}:09"),
                                   ("raw_time", f"{clock_prefix}:09"),
                                   ("connection_time", f"{clock_prefix}:09"),
                                   ("ap_mac", "0011-2233-4466")):
                altered = json.loads(stored)
                altered[0][field] = invalid
                with closing(site._open("history", writable=True)) as db, db:
                    db.execute(statement, (json.dumps(altered, sort_keys=True, separators=(",", ":")), task))
                assert client.get(path, params=window, headers=headers).status_code == 503
                rejected = client.get(connection_path, params=connection_query, headers=headers)
                assert rejected.json()["observations"][0]["reason"] == "RAW_EVIDENCE_UNAVAILABLE"
            with closing(site._open("history", writable=True)) as db, db:
                db.execute(statement, (stored, task))

            assert client.get(path, params=window, headers=headers).status_code == 200
