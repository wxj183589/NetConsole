import csv
import json
from contextlib import closing
from hashlib import sha256
from io import BytesIO, StringIO
from threading import Event

import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook, load_workbook
from openpyxl.styles import PatternFill

from netconsole.backend import v2_persistent_catalog as catalog
from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission
from netconsole.repositories import v2_integer_foundation as foundation
from netconsole.repositories import v2_persistent_device_import as device_import

pytest_plugins = ("test_v2_runtime_metadata_write",)


@pytest.mark.parametrize("reference", ["quick_ping", "mr_mesh_link", "vehicle"])
def test_static_address_references_block_import_correction_but_allow_unused_role_clear(admitted, reference):
    from netconsole.repositories.v2_persistent_unattended_plan import save_unattended_plan

    site = admitted.site
    device = site.save_device("target", kind="mr", org_id=admitted.line,
                              primary_address="192.0.2.51", backup_address="192.0.2.52")
    with closing(site._open("static")) as db:
        primary_id, = db.execute(
            "SELECT address_id FROM management_addresses WHERE device_id=? AND role='PRIMARY'", (device,),
        ).fetchone()

    if reference == "vehicle":
        depot = site.register_organization("fixture-depot", "depot", parent_id=admitted.line)
        vehicle = site.register_vehicle("fixture-train", home_org_id=depot)
        with closing(site._open("static", writable=True)) as db, db:
            foundation._create_vehicle_assignment_schema(db)
            db.execute("INSERT INTO vehicle_device_address_assignments VALUES (NULL,?,?,?,'PRIMARY',?,NULL)",
                       (vehicle, device, primary_id, "2026-01-01T00:00:00.000Z"))
    else:
        plan = {"site_id": site.site_id, "syslog_enabled": False, "period_seconds": 5,
                "quick_ping": [], "heartbeat": [], "mr_mesh_link": []}
        plan[reference] = [{"device_id": device, "address_id": primary_id}]
        save_unattended_plan(site, plan, None)

    destination = (admitted.line, "line", "line", None)
    args = (destination, "DEVICE_NAME", "UPDATE_ONLY")
    header = "名称\t类型\t主地址\t备用地址\n"
    changed = header + "target\tmr\t192.0.2.53\t__CLEAR__\n"
    prepared = device_import.preview_device_import(site, changed, *args)
    assert prepared["preview_digest"] is None
    assert "no collection evidence" in prepared["errors"][0]["message"]
    with pytest.raises(ValueError, match="no collection evidence"):
        site.save_device("target", kind="mr", org_id=admitted.line, device_id=device,
                         primary_address="192.0.2.53", backup_address="192.0.2.52")

    safe = header + "target\tmr\t192.0.2.51\t__CLEAR__\n"
    prepared = device_import.preview_device_import(site, safe, *args)
    assert not prepared["errors"]
    (result,) = device_import.create_device_import(site, safe, destination, prepared["preview_digest"], *args[1:])
    assert result["primary_address"] == "192.0.2.51" and result["backup_address"] is None
    with closing(site._open("static")) as db:
        assert db.execute("SELECT address_id,address FROM management_addresses WHERE device_id=?", (device,)).fetchall() == [
            (primary_id, "192.0.2.51"),
        ]


def test_import_rechecks_exact_address_proof_at_commit_without_rebinding_history(admitted):
    from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
    from netconsole.repositories.v2_persistent_collection_tasks import (
        admit_collection_task, finish_collection_task, read_exact_persisted_task_raw, read_persisted_task_page,
        transition_collection_task,
    )

    site = admitted.site
    device = site.save_device("observed", kind="switch", org_id=admitted.line,
                              primary_address="192.0.2.61", backup_address="192.0.2.62")
    with closing(site._open("static")) as db:
        address_id, = db.execute(
            "SELECT address_id FROM management_addresses WHERE device_id=? AND role='PRIMARY'", (device,),
        ).fetchone()
    header = "名称\t类型\t主地址\t备用地址\n"
    text = header + "new switch\tswitch\t192.0.2.64\t\nobserved\tswitch\t192.0.2.63\t192.0.2.62\n"
    destination = (admitted.line, "line", "line", None)
    prepared = device_import.preview_device_import(site, text, destination, "DEVICE_NAME", "UPSERT")
    assert prepared["preview_digest"] is not None
    view = _ReadOnlySite(site.directory, site.site_id, Event())
    task = admit_collection_task(view, operation="SWITCH_LLDP", session_id=9001, source_id=2, generation_id=3,
                                 device_id=device, address_id=address_id, role="PRIMARY", admitted_at_ns=20)
    transition_collection_task(view, task, expected="ADMITTED", state="RUNNING")
    raw_dir = site.directory / "raw" / "switch_lldp" / "session-9001"
    raw_dir.mkdir(parents=True)
    payload = b"synthetic LLDP observation"
    (raw_dir / "1.raw").write_bytes(payload)
    receipt = json.dumps({"kind": "switch-lldp", "raw_sha256": sha256(payload).hexdigest()}).encode()
    (raw_dir / "1.receipt").write_bytes(receipt)
    receipt_sha = sha256(receipt).hexdigest()
    finish_collection_task(view, task, outcome="OBSERVED", fact_count=1, raw_receipt_sha256=receipt_sha,
                           raw_file_id="b" * 32, receipt_file_id="c" * 32,
                           raw_locator="switch_lldp/session-9001/1.raw", observed_at_ns=21)

    before = {file: file.read_bytes() for file in site.directory.glob("*.sqlite3")}
    with pytest.raises(device_import.DeviceImportRejected) as failure:
        device_import.create_device_import(site, text, destination, prepared["preview_digest"],
                                           "DEVICE_NAME", "UPSERT")
    assert "no collection evidence" in failure.value.errors[0]["message"]
    assert {file: file.read_bytes() for file in before} == before

    unchanged = header + "observed\tswitch\t192.0.2.61\t192.0.2.62\n"
    prepared = device_import.preview_device_import(site, unchanged, destination, "DEVICE_NAME", "UPDATE_ONLY")
    assert not prepared["errors"] and prepared["rows"][0]["action"] == "UNCHANGED"
    (result,) = device_import.create_device_import(site, unchanged, destination, prepared["preview_digest"],
                                                   "DEVICE_NAME", "UPDATE_ONLY")
    assert result["device_id"] == device
    with closing(site._open("static")) as db:
        assert db.execute("SELECT address FROM management_addresses WHERE address_id=?", (address_id,)).fetchone() == (
            "192.0.2.61",
        )
    items, *_ = read_persisted_task_page(view, device_id=device, address_id=address_id, target_role="PRIMARY")
    assert [(item["task_id"], item["current_address"]) for item in items] == [(task.task_id, "192.0.2.61")]
    history, replay = read_exact_persisted_task_raw(view, task.task_id, task.session_id, receipt_sha)
    assert (history.device_id, history.address_id, history.role, replay) == (device, address_id, "PRIMARY", payload)


@pytest.mark.parametrize("history_change", ["empty", "completion", "malformed", "unknown"])
def test_import_address_correction_checks_formal_quick_ping_evidence(admitted, history_change):
    site = admitted.site
    owner = admitted.owner
    with closing(site._open("history", writable=True)) as db, db:
        db.execute(foundation._QUICK_PING_COMPLETION_EVIDENCE_DDL)
    with closing(site._open("static")) as db:
        address_id, = db.execute(
            "SELECT address_id FROM management_addresses WHERE device_id=? AND role='PRIMARY'", (admitted.device,),
        ).fetchone()

    payload = {
        "text": "名称\t类型\t主地址\t备用地址\nbefore\tswitch\t192.0.2.2\t\n",
        "destination": {"org_id": str(admitted.line), "name": "line", "kind": "line", "parent_org_id": None},
        "match_strategy": "DEVICE_NAME",
        "write_mode": "UPDATE_ONLY",
    }
    prefix = "/api/v2/integer/catalog/devices/batch-create"
    scope = {"site_id": "8", "requested_launch_id": owner.launch_id}
    headers = {"x-netconsole-session": "a" * 32}
    with catalog.open_v2_persistent_catalog(
        owner.enrollment, session_token="a" * 32, launch_id=owner.launch_id,
        runtime_admission=owner, live_static_enrollment=owner.live_static_enrollment,
    ) as app, TestClient(app) as client:
        preview = client.post(prefix + "/preview", params=scope, headers=headers, json=payload)
        assert preview.status_code == 200 and not preview.json()["errors"], preview.text
        preview_digest = preview.json()["preview_digest"]
        assert preview_digest is not None

        with closing(site._open("history", writable=True)) as db, db:
            if history_change == "completion":
                db.execute(
                    "INSERT INTO quick_ping_completion_evidence VALUES (1, 1, ?, ?, ?, ?)",
                    ("a" * 32, "b" * 64, "c" * 64, b"fixture proof"),
                )
            elif history_change == "malformed":
                db.execute("DROP TABLE quick_ping_completion_evidence")
                db.execute("CREATE TABLE quick_ping_completion_evidence (unexpected TEXT)")
            elif history_change == "unknown":
                db.execute("CREATE TABLE unknown_evidence (id INTEGER)")

        stores_before = {file: file.read_bytes() for file in site.directory.glob("*.sqlite3")}
        result = client.post(prefix, params=scope, headers=headers, json=payload | {"preview_digest": preview_digest})
        if history_change == "empty":
            assert result.status_code == 200, result.text
            assert result.json()["rows"][0]["device_id"] == admitted.device
            assert result.json()["rows"][0]["primary_address"] == "192.0.2.2"
            del stores_before[site.directory / "static.sqlite3"]
            expected_address = "192.0.2.2"
        else:
            assert result.status_code == 409, result.text
            assert "no collection evidence" in result.json()["detail"]["details"]["errors"][0]["message"]
            expected_address = "192.0.2.1"

    assert {file: file.read_bytes() for file in stores_before} == stores_before
    with closing(site._open("static")) as db:
        assert db.execute(
            "SELECT address_id, address FROM management_addresses WHERE device_id=? AND role='PRIMARY'", (admitted.device,),
        ).fetchall() == [(address_id, expected_address)]


def test_name_matched_import_rejects_preview_after_prior_address_changes(admitted):
    site = admitted.site
    destination = (admitted.line, "line", "line", None)
    text = "名称\t类型\t主地址\t备用地址\nbefore\tswitch\t192.0.2.3\t\n"
    args = ("DEVICE_NAME", "UPDATE_ONLY")
    before = device_import.preview_device_import(site, text, destination, *args)
    assert before["preview_digest"] is not None
    site.save_device("before", device_id=admitted.device, kind="switch", org_id=admitted.line,
                     primary_address="192.0.2.2", backup_address=None)
    after = device_import.preview_device_import(site, text, destination, *args)
    assert before["rows"] == after["rows"] and before["preview_digest"] != after["preview_digest"]
    with pytest.raises(device_import.DeviceImportRejected) as failure:
        device_import.create_device_import(site, text, destination, before["preview_digest"], *args)
    assert failure.value.errors == [{"line": 0, "message": "预览范围变化，请重新预览"}]


@pytest.mark.parametrize("role", ["PRIMARY", "BACKUP"])
def test_formal_import_rejects_preview_after_same_ip_gets_a_new_address_id(admitted, role):
    owner = admitted.owner
    path = "/api/v2/integer/catalog/devices/batch-create"
    headers = {"x-netconsole-session": "a" * 32}
    scope = {"site_id": "8", "requested_launch_id": owner.launch_id}
    destination = {"org_id": str(admitted.line), "name": "line", "kind": "line", "parent_org_id": None}
    header = "名称\t类型\t主地址\t备用地址\n"
    primary, backup = "192.0.2.1", "192.0.2.2"
    original = {
        "text": f"{header}renamed\tswitch\t{primary}\t{backup}\n",
        "destination": destination, "match_strategy": "SITE_PRIMARY_IP", "write_mode": "UPDATE_ONLY",
    }
    edit = {**original, "match_strategy": "DEVICE_NAME"}

    with catalog.open_v2_persistent_catalog(
        owner.enrollment, session_token="a" * 32, launch_id=owner.launch_id,
        runtime_admission=owner, live_static_enrollment=owner.live_static_enrollment,
    ) as app, TestClient(app) as client:
        def preview(payload):
            response = client.post(path + "/preview", params=scope, headers=headers, json=payload)
            assert response.status_code == 200, response.text
            result = response.json()
            assert result["preview_digest"] and result["errors"] == [], result
            return result

        def commit(payload, digest):
            return client.post(path, params=scope, headers=headers, json={**payload, "preview_digest": digest})

        def edit_addresses(primary_ip, backup_ip):
            payload = {**edit, "text": f"{header}before\tswitch\t{primary_ip}\t{backup_ip}\n"}
            response = commit(payload, preview(payload)["preview_digest"])
            assert response.status_code == 200, response.text

        def address_rows():
            with closing(admitted.site._open("static")) as db:
                return db.execute(
                    "SELECT role, address_id, address FROM management_addresses WHERE device_id=? ORDER BY role",
                    (admitted.device,),
                ).fetchall()

        edit_addresses(primary, backup)
        initial = preview(original)
        before = address_rows()
        edit_addresses("__CLEAR__" if role == "PRIMARY" else primary,
                       "__CLEAR__" if role == "BACKUP" else backup)
        edit_addresses(primary, backup)
        restored = address_rows()
        for (old_role, old_id, old_ip), (new_role, new_id, new_ip) in zip(before, restored, strict=True):
            assert (new_role, new_ip) == (old_role, old_ip)
            assert (new_id != old_id) == (new_role == role)

        rejected = commit(original, initial["preview_digest"])
        assert rejected.status_code == 409, rejected.text
        assert rejected.json()["detail"]["code"] == "DEVICE_IMPORT_REJECTED"
        assert address_rows() == restored
        with closing(admitted.site._open("static")) as db:
            assert db.execute("SELECT name FROM devices WHERE device_id=?", (admitted.device,)).fetchone() == ("before",)
        refreshed = preview(original)
        assert refreshed["rows"] == initial["rows"] and refreshed["preview_digest"] != initial["preview_digest"]
        retried = commit(original, refreshed["preview_digest"])
        assert retried.status_code == 200, retried.text
        row, = retried.json()["rows"]
        assert (row["device_id"], row["name"], row["primary_address"], row["backup_address"]) == (
            admitted.device, "renamed", primary, backup,
        )
        assert address_rows() == restored


def test_import_updates_metadata_without_discarding_multiple_addresses_per_role(admitted):
    from netconsole.repositories.v2_persistent_device_engineering import read_device_engineering

    site = admitted.site
    device = admitted.device
    site.register_management_address(device, "PRIMARY", "192.0.2.2")
    site.register_management_address(device, "BACKUP", "192.0.2.3")
    site.register_management_address(device, "BACKUP", "192.0.2.4")
    with closing(site._open("static", writable=True)) as db, db:
        db.execute(foundation._DEVICE_ENGINEERING_DDL)
        before = db.execute("SELECT * FROM management_addresses ORDER BY address_id").fetchall()

    destination = (admitted.line, "line", "line", None)
    text = ("名称\t类型\t主地址\t备用地址\t设备ID\t原主用地址\t建设阶段\t当前工作状态\t投运状态\n"
            "renamed\tswitch\t\t\t\t192.0.2.2\t二期\t\t\n")
    args = ("SITE_PRIMARY_IP", "UPDATE_ONLY")
    prepared = device_import.preview_device_import(site, text, destination, *args)
    assert not prepared["errors"] and prepared["rows"][0]["action"] == "UPDATE"
    results = device_import.create_device_import(site, text, destination, prepared["preview_digest"], *args)
    (readback,) = device_import.readback_device_import(site, destination, results)
    assert readback["device_id"] == device and readback["name"] == "renamed"
    assert readback["primary_address"] is readback["backup_address"] is None
    assert read_device_engineering(site, device).project_phase == "phase_2"
    with closing(site._open("static")) as db:
        assert db.execute("SELECT * FROM management_addresses ORDER BY address_id").fetchall() == before

    repeated = "名称\t类型\t主地址\t备用地址\nrenamed\tswitch\t192.0.2.2\t192.0.2.3\n"
    prepared = device_import.preview_device_import(site, repeated, destination, "DEVICE_NAME", "UPDATE_ONLY")
    assert not prepared["errors"] and prepared["rows"][0]["action"] == "UNCHANGED"
    with closing(site._open("static", writable=True)) as db, db:
        db.execute("UPDATE management_addresses SET address='192.0.2.5' WHERE address='192.0.2.4'")
    with pytest.raises(device_import.BatchScopeChanged, match="address readback mismatch"):
        device_import.readback_device_import(site, destination, results)


def test_import_route_updates_one_address_role_without_changing_the_other(admitted):
    owner = admitted.owner
    site = admitted.site
    with owner.metadata_writer().open(runtime=owner) as session:
        backups = [
            (session.mutate(lambda current: current.register_management_address(admitted.device, "BACKUP", value)), value)
            for value in ("192.0.2.3", "192.0.2.4")
        ]
    with closing(site._open("static")) as db:
        primary_id, = db.execute("SELECT address_id FROM management_addresses WHERE role='PRIMARY'").fetchone()

    destination = {"org_id": str(admitted.line), "name": "line", "kind": "line", "parent_org_id": None}
    payload = {
        "text": "名称\t类型\t主地址\t备用地址\nbefore\tswitch\t192.0.2.2\t\n",
        "destination": destination, "match_strategy": "DEVICE_NAME", "write_mode": "UPDATE_ONLY",
    }
    prefix = "/api/v2/integer/catalog/devices/batch-create"
    scope = {"site_id": "8", "requested_launch_id": owner.launch_id}
    headers = {"x-netconsole-session": "a" * 32}
    with catalog.open_v2_persistent_catalog(
        owner.enrollment, session_token="a" * 32, launch_id=owner.launch_id,
        runtime_admission=owner, live_static_enrollment=owner.live_static_enrollment,
    ) as app, TestClient(app) as client:
        prepared = client.post(prefix + "/preview", params=scope, headers=headers, json=payload)
        assert prepared.status_code == 200 and not prepared.json()["errors"], prepared.text
        committed = client.post(prefix, params=scope, headers=headers,
                                json=payload | {"preview_digest": prepared.json()["preview_digest"]})
        assert committed.status_code == 200, committed.text
        row, = committed.json()["rows"]
        assert (row["device_id"], row["primary_address"], row["backup_address"]) == (admitted.device, "192.0.2.2", None)
        assert "_preserved_addresses" not in row
    with closing(site._open("static")) as db:
        assert db.execute("SELECT address_id,address FROM management_addresses ORDER BY address_id").fetchall() == [
            (primary_id, "192.0.2.2"), *backups,
        ]


@pytest.mark.parametrize(("primary", "backup", "reason"), [
    ("192.0.2.19", "", "多条主地址"), ("", "__CLEAR__", "多条备用地址"),
])
def test_import_refuses_to_change_an_ambiguous_address_role(admitted, primary, backup, reason):
    site = admitted.site
    site.register_management_address(admitted.device, "PRIMARY", "192.0.2.2")
    site.register_management_address(admitted.device, "BACKUP", "192.0.2.3")
    site.register_management_address(admitted.device, "BACKUP", "192.0.2.4")
    destination = (admitted.line, "line", "line", None)
    text = f"名称\t类型\t主地址\t备用地址\nbefore\tswitch\t{primary}\t{backup}\n"
    args = ("DEVICE_NAME", "UPDATE_ONLY")
    prepared = device_import.preview_device_import(site, text, destination, *args)
    assert prepared["preview_digest"] is None
    assert reason in prepared["errors"][0]["message"]
    static = site.directory / "static.sqlite3"
    before = static.read_bytes()
    with pytest.raises(device_import.DeviceImportRejected) as failure:
        device_import.create_device_import(site, text, destination, "0" * 64, *args)
    assert reason in failure.value.errors[0]["message"] and static.read_bytes() == before


@pytest.mark.parametrize(("name", "mode"), [("new switch", "CREATE_ONLY"), ("before", "UPDATE_ONLY")])
def test_import_detects_other_devices_secondary_primary_address(admitted, name, mode):
    site = admitted.site
    peer = site.save_device("peer", kind="switch", org_id=admitted.line, primary_address="192.0.2.31")
    site.register_management_address(peer, "PRIMARY", "192.0.2.32")
    site.register_management_address(peer, "PRIMARY", "192.0.2.33")
    destination = (admitted.line, "line", "line", None)
    text = f"名称\t类型\t主地址\t备用地址\n{name}\tswitch\t192.0.2.32\t\n"
    prepared = device_import.preview_device_import(site, text, destination, "DEVICE_NAME", mode)
    assert prepared["preview_digest"] is None
    assert prepared["errors"] == [{"line": 0, "message": "变更后的主地址 192.0.2.32 与当前设备冲突"}]


@pytest.mark.parametrize("source_format", ["csv", "xlsx"])
def test_uploaded_address_edit_cannot_bypass_formal_preview_and_commit(admitted, source_format):
    from netconsole.services import v2_device_csv_import as csv_import

    owner = admitted.owner
    site = admitted.site
    destination = {"org_id": str(admitted.line), "name": "line", "kind": "line", "parent_org_id": None}
    if source_format == "csv":
        buffer = StringIO(newline="")
        writer = csv.writer(buffer)
        writer.writerow((csv_import._NAME, csv_import._KIND, csv_import._PRIMARY, csv_import._BACKUP, "原主用地址"))
        writer.writerow(("before", "SW", "192.0.2.2", "", "192.0.2.1"))
        content, content_type = buffer.getvalue().encode(), "text/csv"
        strategy = "SITE_PRIMARY_IP"
    else:
        workbook = Workbook()
        workbook.active.append(("名称", "类型", "主地址", "备用地址"))
        workbook.active.append(("before", "switch", "192.0.2.2", None))
        stream = BytesIO()
        workbook.save(stream)
        workbook.close()
        content = stream.getvalue()
        content_type = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        strategy = "DEVICE_NAME"

    prefix = "/api/v2/integer/catalog/devices/batch-create"
    scope = {"site_id": "8", "requested_launch_id": owner.launch_id}
    headers = {"x-netconsole-session": "a" * 32}
    with catalog.open_v2_persistent_catalog(
        owner.enrollment, session_token="a" * 32, launch_id=owner.launch_id,
        runtime_admission=owner, live_static_enrollment=owner.live_static_enrollment,
    ) as app, TestClient(app) as client:
        upload = client.post(prefix + "/workbook", params=scope | {"filename": f"devices.{source_format}"},
                             headers=headers | {"content-type": content_type}, content=content)
        assert upload.status_code == 200, upload.text
        payload = {"text": upload.json()["text"], "destination": destination,
                   "match_strategy": strategy, "write_mode": "UPDATE_ONLY"}
        prepared = client.post(prefix + "/preview", params=scope, headers=headers, json=payload)
        assert prepared.status_code == 200 and prepared.json()["preview_digest"] is not None
        (site.directory / "raw" / "fixture.log").write_bytes(b"synthetic collection evidence")
        rejected = client.post(prefix, params=scope, headers=headers,
                               json=payload | {"preview_digest": prepared.json()["preview_digest"]})
        assert rejected.status_code == 409, rejected.text
        assert "no collection evidence" in rejected.json()["detail"]["details"]["errors"][0]["message"]
        blocked = client.post(prefix + "/preview", params=scope, headers=headers, json=payload)
        assert blocked.status_code == 200 and blocked.json()["preview_digest"] is None


@pytest.mark.parametrize("source_format", ["csv", "xlsx"])
def test_uploaded_rename_reserves_a_retired_installation_identity(admitted, source_format):
    from netconsole.services import v2_device_csv_import as csv_import

    owner = admitted.owner
    with owner.metadata_writer().open(runtime=owner) as session:
        other_org = session.mutate(lambda site: site.register_organization("other station", "station", admitted.line))

        def reserve_identity(site, org):
            device = site.create_managed_device(
                "former switch", kind="switch", org_id=org, primary_address="192.0.2.1",
            )
            site.retire_managed_device(device)
            return device

        other_device = session.mutate(lambda site: reserve_identity(site, other_org))

    if source_format == "csv":
        buffer = StringIO(newline="")
        writer = csv.writer(buffer)
        writer.writerow((csv_import._NAME, csv_import._KIND, csv_import._PRIMARY, csv_import._BACKUP))
        writer.writerow(("former switch", "SW", "192.0.2.1", ""))
        content, content_type = buffer.getvalue().encode(), "text/csv"
    else:
        workbook = Workbook()
        workbook.active.append(("名称", "类型", "主地址", "备用地址"))
        workbook.active.append(("former switch", "switch", "192.0.2.1", None))
        stream = BytesIO()
        workbook.save(stream)
        workbook.close()
        content = stream.getvalue()
        content_type = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

    prefix = "/api/v2/integer/catalog/devices/batch-create"
    scope = {"site_id": "8", "requested_launch_id": owner.launch_id}
    headers = {"x-netconsole-session": "a" * 32}
    destination = {"org_id": str(admitted.line), "name": "line", "kind": "line", "parent_org_id": None}
    message = "相同名称、类型、组织及主地址已存在（包括退役）"
    with catalog.open_v2_persistent_catalog(
        owner.enrollment, session_token="a" * 32, launch_id=owner.launch_id,
        runtime_admission=owner, live_static_enrollment=owner.live_static_enrollment,
    ) as app, TestClient(app) as client:
        upload = client.post(prefix + "/workbook", params=scope | {"filename": f"devices.{source_format}"},
                             headers=headers | {"content-type": content_type}, content=content)
        assert upload.status_code == 200, upload.text
        payload = {"text": upload.json()["text"], "destination": destination,
                   "match_strategy": "SITE_PRIMARY_IP", "write_mode": "UPDATE_ONLY"}
        prepared = client.post(prefix + "/preview", params=scope, headers=headers, json=payload)
        assert prepared.status_code == 200 and prepared.json()["preview_digest"], prepared.text

        with owner.metadata_writer().open(runtime=owner) as session:
            retired_peer = session.mutate(lambda site: reserve_identity(site, admitted.line))
        receipt = owner.static_receipt
        before = {path: path.read_bytes() for path in admitted.site.directory.glob("*.sqlite3")}
        blocked = client.post(prefix + "/preview", params=scope, headers=headers, json=payload)
        assert blocked.status_code == 200 and blocked.json()["preview_digest"] is None, blocked.text
        assert blocked.json()["errors"] == [{"line": 2, "message": message}]
        rejected = client.post(prefix, params=scope, headers=headers,
                               json=payload | {"preview_digest": prepared.json()["preview_digest"]})
        assert rejected.status_code == 409, rejected.text
        assert rejected.json()["detail"]["details"]["errors"] == [{"line": 2, "message": message}]
        assert owner.static_receipt == receipt
        assert all(path.read_bytes() == data for path, data in before.items())

    restarted = admitted.admission()
    with restarted.hold_site() as (site, _, __), closing(site._open("static")) as db:
        assert db.execute("SELECT device_id,name,org_id,retired FROM devices ORDER BY device_id").fetchall() == [
            (admitted.device, "before", admitted.line, 0),
            (other_device, "former switch", other_org, 1),
            (retired_peer, "former switch", admitted.line, 1),
        ]


def test_import_allows_an_unchanged_legacy_installation_identity(admitted):
    site = admitted.site
    former = site.register_device("before", kind="switch", org_id=admitted.line)
    site.register_management_address(former, "PRIMARY", "192.0.2.1")
    site.register_management_address(former, "PRIMARY", "192.0.2.2")
    site.retire_managed_device(former)
    destination = (admitted.line, "line", "line", None)
    header = "名称\t类型\t主地址\t备用地址\n"
    backup_update = header + "before\tswitch\t\t192.0.2.3\n"
    prepared = device_import.preview_device_import(site, backup_update, destination, "DEVICE_NAME", "UPDATE_ONLY")
    assert not prepared["errors"] and prepared["preview_digest"]
    applied = device_import.create_device_import(
        site, backup_update, destination, prepared["preview_digest"], "DEVICE_NAME", "UPDATE_ONLY",
    )
    assert [(row["device_id"], row["primary_address"], row["backup_address"]) for row in applied] == [
        (admitted.device, "192.0.2.1", "192.0.2.3"),
    ]
    primary_update = header + "before\tswitch\t192.0.2.2\t\n"
    rejected = device_import.preview_device_import(site, primary_update, destination, "DEVICE_NAME", "UPDATE_ONLY")
    assert rejected["preview_digest"] is None
    assert rejected["errors"] == [{"line": 2, "message": "相同名称、类型、组织及主地址已存在（包括退役）"}]


@pytest.mark.parametrize("peer_mode", ["same-batch", "existing", "retired", "other-org", "still-primary"])
def test_import_preserves_backup_only_installation_identity(admitted, peer_mode):
    owner = admitted.owner
    backup = "192.0.2.30"
    name = "Shared switch"
    with owner.metadata_writer().open(runtime=owner) as session:
        other_org = session.mutate(lambda site: site.register_organization("Other station", "station", admitted.line))
        target = session.mutate(lambda site: site.create_managed_device(
            name, kind="switch", org_id=admitted.line, primary_address="192.0.2.21", backup_address=backup,
        ))
        if peer_mode in {"same-batch", "still-primary"}:
            peer = session.mutate(lambda site: site.create_managed_device(
                name, kind="switch", org_id=admitted.line, primary_address="192.0.2.22", backup_address=backup,
            ))

    prefix = "/api/v2/integer/catalog/devices/batch-create"
    scope = {"site_id": "8", "requested_launch_id": owner.launch_id}
    headers = {"x-netconsole-session": "a" * 32}
    header = "\t".join(device_import._V1_HEADER) + "\n"
    text = header + "Renamed first\tswitch\t\t\t\t192.0.2.1\t\t\t\n"
    text += f"{name}\tswitch\t__CLEAR__\t\t\t192.0.2.21\t\t\t\n"
    payload = {
        "text": text,
        "destination": {"org_id": str(admitted.line), "name": "line", "kind": "line", "parent_org_id": None},
        "match_strategy": "SITE_PRIMARY_IP",
        "write_mode": "UPDATE_ONLY",
    }
    with catalog.open_v2_persistent_catalog(
        owner.enrollment, session_token="a" * 32, launch_id=owner.launch_id,
        runtime_admission=owner, live_static_enrollment=owner.live_static_enrollment,
    ) as app, TestClient(app) as client:
        ready = client.post(prefix + "/preview", params=scope, headers=headers, json=payload)
        assert ready.status_code == 200 and ready.json()["preview_digest"], ready.text
        if peer_mode in {"existing", "retired", "other-org"}:
            with owner.metadata_writer().open(runtime=owner) as session:
                peer = session.mutate(lambda site: site.save_device(
                    name, kind="switch", org_id=other_org if peer_mode == "other-org" else admitted.line,
                    backup_address=backup,
                ))
                if peer_mode == "retired":
                    session.mutate(lambda site: site.retire_managed_device(peer))
        if peer_mode == "same-batch":
            payload = payload | {"text": text + f"{name}\tswitch\t__CLEAR__\t\t\t192.0.2.22\t\t\t\n"}

        before = {path: path.read_bytes() for path in admitted.site.directory.glob("*.sqlite3")}
        receipt = owner.static_receipt
        preview = client.post(prefix + "/preview", params=scope, headers=headers, json=payload)
        assert preview.status_code == 200, preview.text
        prepared = preview.json()
        result = client.post(prefix, params=scope, headers=headers,
                             json=payload | {"preview_digest": prepared["preview_digest"] or ready.json()["preview_digest"]})
        blocked = peer_mode in {"same-batch", "existing", "retired"}
        if blocked:
            assert result.status_code == 409, result.text
            assert prepared["preview_digest"] is None
            assert prepared["errors"] and all(error["line"] in {3, 4} for error in prepared["errors"])
            assert result.json()["detail"]["details"]["errors"] == prepared["errors"]
            assert owner.static_receipt == receipt
            assert all(path.read_bytes() == data for path, data in before.items())
        else:
            assert result.status_code == 200, result.text
            assert prepared["errors"] == [] and prepared["preview_digest"]
            assert all(path.read_bytes() == data for path, data in before.items() if path.name != "static.sqlite3")

    restarted = admitted.admission()
    with restarted.hold_site() as (site, _, __), closing(site._open("static")) as db:
        assert db.execute("SELECT name FROM devices WHERE device_id=?", (admitted.device,)).fetchone() == (
            "before" if blocked else "Renamed first",
        )
        assert db.execute("SELECT role,address FROM management_addresses WHERE device_id=? ORDER BY role", (target,)).fetchall() == (
            [("BACKUP", backup), ("PRIMARY", "192.0.2.21")] if blocked else [("BACKUP", backup)]
        )
        assert db.execute("SELECT org_id,retired FROM devices WHERE device_id=?", (peer,)).fetchone() == (
            other_org if peer_mode == "other-org" else admitted.line, int(peer_mode == "retired"),
        )


def test_native_blank_template_is_readonly_scoped_and_empty_import_creates_nothing(admitted):
    from netconsole.services.v2_device_import_workbook import read_device_workbook

    owner = admitted.owner
    headers = {"x-netconsole-session": "a" * 32}
    scope = {"site_id": "8", "requested_launch_id": owner.launch_id}
    prefix = "/api/v2/integer/catalog/devices/batch-create"
    before = {p: p.read_bytes() for p in admitted.site.directory.glob("*.sqlite3")}
    with catalog.open_v2_persistent_catalog(
        owner.enrollment, session_token="a" * 32, launch_id=owner.launch_id,
        runtime_admission=owner, live_static_enrollment=owner.live_static_enrollment,
    ) as app, TestClient(app) as client:
        assert client.get(prefix + "/template", params=scope).status_code == 401
        for params in (scope | {"site_id": "9"}, scope | {"requested_launch_id": "b" * 32},
                       scope | {"path": "arbitrary.xlsx"}, [*scope.items(), ("site_id", "8")]):
            assert client.get(prefix + "/template", params=params, headers=headers).status_code >= 400
        response = client.get(prefix + "/template", params=scope, headers=headers)
        assert response.status_code == 200, response.text
        assert response.headers["cache-control"] == "no-store"
        assert response.headers["content-type"] == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        assert int(response.headers["content-length"]) == len(response.content) < 65536
        _, text, _ = read_device_workbook("template.xlsx", response.content)
        payload = {"text": text, "destination": None}
        preview = client.post(prefix + "/preview", params=scope, headers=headers, json=payload).json()
        assert preview["rows"] == [] and preview["preview_digest"] is None
        assert preview["errors"] == [{"line": 2, "message": "没有设备记录"}]
        rejected = client.post(prefix, params=scope, headers=headers,
                               json=payload | {"preview_digest": "0" * 64})
        assert rejected.status_code == 409
        assert all(path.read_bytes() == raw for path, raw in before.items())

        workbook = load_workbook(BytesIO(response.content))
        try:
            for column, value in enumerate(("0007", "switch", "192.0.2.7", None), 1):
                workbook.active.cell(2, column).value = value
            stream = BytesIO()
            workbook.save(stream)
        finally:
            workbook.close()
        upload = client.post(prefix + "/workbook", params=scope | {"filename": "template.xlsx"},
                             headers=headers | {"content-type": response.headers["content-type"]}, content=stream.getvalue())
        assert upload.status_code == 200, upload.text
        payload["text"] = upload.json()["text"]
        preview = client.post(prefix + "/preview", params=scope, headers=headers, json=payload).json()
        assert not preview["errors"]
        created = client.post(prefix, params=scope, headers=headers,
                              json=payload | {"preview_digest": preview["preview_digest"]})
        assert created.status_code == 200, created.text
        assert [row["name"] for row in created.json()["rows"]] == ["0007"]


def workbook_bytes_for_device_import(*, multiple=False, invalid_row=False, formatted_tail=False, kind="switch"):
    workbook = Workbook()
    workbook.active.append(("名称", "类型", "主地址", "备用地址"))
    workbook.active.append(("Excel Switch", kind, "192.0.2.44", None))
    if formatted_tail:
        workbook.active["A200"].fill = PatternFill(fill_type="solid", fgColor="FFFF00")
    if multiple:
        second = workbook.create_sheet("设备二组 + B")
        second.append(("备用地址", "名称", "主地址", "类型"))
        second.append(("192.0.2.46", "Second Switch", "192.0.2.45", "switch"))
        if invalid_row:
            second.append(())
            second.append((None, "Invalid Switch", "not an address", "switch"))
            second.append(("bad backup", "Invalid Backup", "192.0.2.47", "switch"))
            second.append(("224.0.0.1", "Multicast Backup", "192.0.2.48", "switch"))
            second.append((None, "Unspecified Primary", "::", "switch"))
        workbook.create_sheet("Hidden").sheet_state = "hidden"
    stream = BytesIO()
    workbook.save(stream)
    workbook.close()
    return stream.getvalue()


def test_native_workbook_upload_is_preview_input_only_and_checks_runtime_scope(admitted):
    owner=admitted.owner;headers={"x-netconsole-session":"a"*32};scope={"site_id":"8","requested_launch_id":owner.launch_id}
    d={"org_id":str(admitted.line),"name":"line","kind":"line","parent_org_id":None}
    content=workbook_bytes_for_device_import(formatted_tail=True)
    before={p:p.read_bytes() for p in admitted.site.directory.glob("*.sqlite3")}
    with catalog.open_v2_persistent_catalog(owner.enrollment,session_token="a"*32,launch_id=owner.launch_id,runtime_admission=owner,live_static_enrollment=owner.live_static_enrollment) as app,TestClient(app) as c:
        path="/api/v2/integer/catalog/devices/batch-create/workbook"
        assert c.post(path,params=scope|{"filename":"devices.xlsx"},content=content,headers={"content-type":"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}).status_code==401
        loaded=c.post(path,params=scope|{"filename":"devices.xlsx"},content=content,headers={**headers,"content-type":"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"})
        assert loaded.status_code==200,loaded.text
        text=loaded.json()["text"]
        preview=c.post("/api/v2/integer/catalog/devices/batch-create/preview",params=scope,headers=headers,json={"text":text,"destination":d}).json()
        assert not preview["errors"] and preview["rows"][0]["name"]=="Excel Switch"
        assert all(p.read_bytes()==raw for p,raw in before.items())
        created=c.post("/api/v2/integer/catalog/devices/batch-create",params=scope,headers=headers,json={"text":text,"destination":d,"preview_digest":preview["preview_digest"]})
        assert created.status_code==200,created.text
        assert created.json()["rows"][0]["name"]=="Excel Switch"
        assert c.post(path,params=scope|{"filename":"devices.xlsx"},content=content[:100],headers={**headers,"content-type":"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}).status_code==400
        assert c.post(path,params=scope|{"filename":"devices.csv"},content=content,headers={**headers,"content-type":"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}).status_code==415
        assert c.post(path,params=scope|{"filename":"devices.xlsx"},content=content,headers={**headers,"content-type":"application/json"}).status_code==415
    assert all(p.read_bytes()==raw for p,raw in before.items() if p.name!="static.sqlite3")


def test_native_import_selects_one_visible_sheet_and_commits_only_its_rows(admitted):
    owner = admitted.owner
    session = "a" * 32
    headers = {"x-netconsole-session": session}
    scope = {"site_id": "8", "requested_launch_id": owner.launch_id}
    upload_headers = headers | {"content-type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}
    content = workbook_bytes_for_device_import(multiple=True)
    before = {p: p.read_bytes() for p in admitted.site.directory.glob("*.sqlite3")}
    prefix = "/api/v2/integer/catalog/devices/batch-create"
    path = prefix + "/workbook"
    params = scope | {"filename": "devices.xlsx"}
    with catalog.open_v2_persistent_catalog(
        owner.enrollment, session_token=session, launch_id=owner.launch_id,
        runtime_admission=owner, live_static_enrollment=owner.live_static_enrollment,
    ) as app, TestClient(app) as client:
        listed = client.post(path, params=params, content=content, headers=upload_headers)
        assert listed.status_code == 200, listed.text
        assert listed.json()["sheets"] == ["Sheet", "设备二组 + B"]
        assert listed.json()["text"] is None and listed.json()["sheet_name"] is None
        hidden = client.post(path, params=params | {"sheet_name": "Hidden"}, content=content, headers=upload_headers)
        assert hidden.status_code == 400
        duplicate = [*params.items(), ("sheet_name", "Sheet"), ("sheet_name", "设备二组 + B")]
        assert client.post(path, params=duplicate, content=content, headers=upload_headers).status_code == 409
        loaded = client.post(path, params=params | {"sheet_name": "设备二组 + B"}, content=content, headers=upload_headers)
        assert loaded.status_code == 200, loaded.text
        assert loaded.json()["sheet_name"] == "设备二组 + B"
        assert loaded.json()["source_columns"] == ["B", "D", "C", "A"]
        assert listed.json()["source_columns"] is None
        bad = client.post(path, params=params | {"sheet_name": "设备二组 + B"},
                          content=workbook_bytes_for_device_import(multiple=True, invalid_row=True), headers=upload_headers)
        assert bad.status_code == 200, bad.text
        bad_payload = {"text": bad.json()["text"], "destination": None}
        invalid = client.post(prefix + "/preview", params=scope, headers=headers, json=bad_payload).json()
        assert invalid["errors"] == [
            {"line": 4, "field": "primary_address", "message": "管理地址必须为合法单个IP"},
            {"line": 5, "field": "backup_address", "message": "管理地址必须为合法单个IP"},
            {"line": 6, "field": "backup_address", "message": "禁止未指定/组播/广播地址"},
            {"line": 7, "field": "primary_address", "message": "禁止未指定/组播/广播地址"},
        ]
        assert invalid["preview_digest"] is None
        rejected = client.post(prefix, params=scope, headers=headers, json=bad_payload | {"preview_digest": "0" * 64})
        assert rejected.status_code == 409
        assert rejected.json()["detail"]["details"]["errors"] == invalid["errors"]
        assert all(p.read_bytes() == raw for p, raw in before.items())
        payload = {"text": loaded.json()["text"], "destination": None}
        preview = client.post(prefix + "/preview", params=scope, headers=headers, json=payload).json()
        assert len(preview["rows"]) == 1
        assert {key: preview["rows"][0][key] for key in ("line", "name", "kind", "primary_address", "backup_address")} == {
            "line": 2, "name": "Second Switch", "kind": "switch",
            "primary_address": "192.0.2.45", "backup_address": "192.0.2.46",
        }
        assert all(p.read_bytes() == raw for p, raw in before.items())
        created = client.post(prefix, params=scope, headers=headers,
                              json=payload | {"preview_digest": preview["preview_digest"]})
        assert created.status_code == 200, created.text
        assert created.json()["rows"][0] | {"device_id": None} == preview["rows"][0] | {"device_id": None}
        assert created.json()["rows"][0]["device_id"]
    restarted = admitted.admission()
    with restarted.hold_site() as (site, _, __), closing(site._open("static")) as db:
        assert db.execute("SELECT name FROM devices ORDER BY device_id").fetchall() == [("before",), ("Second Switch",)]
    assert all(p.read_bytes() == raw for p, raw in before.items() if p.name != "static.sqlite3")


def test_native_csv_upload_reuses_preview_atomic_create_and_readback(admitted):
    import csv
    from io import StringIO

    owner = admitted.owner
    headers = {"x-netconsole-session": "a" * 32}
    scope = {"site_id": "8", "requested_launch_id": owner.launch_id}
    path = "/api/v2/integer/catalog/devices/batch-create"
    destination = {"org_id": str(admitted.line), "name": "line", "kind": "line", "parent_org_id": None}
    columns = ["设备名称", "主用地址", "备用地址", "协议", "端口", "用户名", "密码", "厂商", "设备类型",
               "分组", "归属站点", "是否启用SSH隧道", "隧道主机1地址", "隧道主机1端口", "隧道主机1用户名",
               "隧道主机1密码", "隧道主机2地址", "隧道主机2端口", "隧道主机2用户名", "隧道主机2密码",
               "SNMP启用", "SNMPv1", "SNMPv2c", "SNMP端口", "SNMP只读团体字", "SNMP超时毫秒", "SNMP重试", "备注"]
    row = [""] * len(columns)
    row[0], row[1], row[2], row[8] = "V1 switch", "192.0.2.71", "192.0.2.72", "SW"
    output = StringIO(newline="")
    output.write("#NETCONSOLE_META,type=device_template_csv,app_version=v1.4.3\r\n")
    writer = csv.writer(output, lineterminator="\r\n")
    writer.writerow(columns)
    writer.writerow([])
    writer.writerow([" "] * len(columns))
    writer.writerow(row)
    v1_csv = output.getvalue().encode("gb18030")
    before = {p: p.read_bytes() for p in admitted.site.directory.glob("*.sqlite3")}
    with catalog.open_v2_persistent_catalog(
        owner.enrollment, session_token="a" * 32, launch_id=owner.launch_id,
        runtime_admission=owner, live_static_enrollment=owner.live_static_enrollment,
    ) as app, TestClient(app) as client:
        uploaded = client.post(
            path + "/workbook", params=scope | {"filename": "v1-devices.csv"}, content=v1_csv,
            headers=headers | {"content-type": "text/csv"},
        )
        assert uploaded.status_code == 200, uploaded.text
        converted = uploaded.json()["text"]
        assert converted.splitlines()[-1].startswith("V1 switch\tswitch\t192.0.2.71")
        assert all(p.read_bytes() == raw for p, raw in before.items())
        payload = {"text": converted, "destination": destination}
        preview = client.post(path + "/preview", params=scope, headers=headers, json=payload).json()
        assert preview["errors"] == [] and preview["rows"][0]["name"] == "V1 switch"
        assert preview["rows"][0]["line"] == 5
        invalid = client.post(
            path + "/preview", params=scope, headers=headers,
            json=payload | {"text": converted.replace("192.0.2.71", "invalid IP")},
        ).json()
        assert invalid["errors"][0]["line"] == 5
        created = client.post(path, params=scope, headers=headers, json=payload | {"preview_digest": preview["preview_digest"]})
        assert created.status_code == 200, created.text
        assert created.json()["rows"][0]["line"] == 5
        assert created.json()["rows"][0]["primary_address"] == "192.0.2.71"
        assert created.json()["rows"][0]["backup_address"] == "192.0.2.72"
    assert all(p.read_bytes() == raw for p, raw in before.items() if p.name != "static.sqlite3")


def test_native_workbook_import_preserves_address_roles_and_rejects_reimport_without_overwrite(admitted, monkeypatch):
    import csv
    from io import StringIO

    owner = admitted.owner
    headers = {'x-netconsole-session': 'a' * 32}
    scope = {'site_id': '8', 'requested_launch_id': owner.launch_id}
    destination = {'org_id': str(admitted.line), 'name': 'line', 'kind': 'line', 'parent_org_id': None}
    workbook = Workbook()
    workbook.active.append(('名称', '类型', '主地址', '备用地址'))
    workbook.active.append(('Shared role AC', 'AC', '192.0.2.60', '192.0.2.60'))
    workbook.active.append(('IPv6 MR', 'MR', '2001:0db8:0000::a', '2001:db8::b'))
    output = BytesIO()
    workbook.save(output)
    workbook.close()
    stores = {p: p.read_bytes() for p in admitted.site.directory.glob('*.sqlite3')}
    before = stores | {p: p.read_bytes() for p in (admitted.marker, admitted.receipt_path)}
    assert len(stores) == 4
    baseline = admitted.site._export_complete_static_snapshot()
    static_receipt = owner.static_receipt
    path = '/api/v2/integer/catalog/devices/batch-create'
    with catalog.open_v2_persistent_catalog(
        owner.enrollment, session_token='a' * 32, launch_id=owner.launch_id,
        runtime_admission=owner, live_static_enrollment=owner.live_static_enrollment,
    ) as app, TestClient(app) as client:
        loaded = client.post(path + '/workbook', params=scope | {'filename': 'roles.xlsx'}, content=output.getvalue(),
                             headers=headers | {'content-type': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'})
        assert loaded.status_code == 200, loaded.text
        payload = {'text': loaded.json()['text'], 'destination': destination}
        preview = client.post(path + '/preview', params=scope, headers=headers, json=payload).json()
        assert preview['errors'] == []
        commit = payload | {'preview_digest': preview['preview_digest']}
        for setting, limit in (
            ('_STATIC_EXPORT_BYTES', len(baseline)),
            ('_STATIC_EXPORT_LIMIT', sum(map(len, json.loads(baseline)['records'].values()))),
        ):
            with monkeypatch.context() as limits:
                limits.setattr(foundation, setting, limit)
                refused = client.post(path, params=scope, headers=headers, json=commit)
                assert refused.status_code == 409, refused.text
                assert [p.name for p, raw in before.items() if p.read_bytes() != raw] == [], refused.text
                assert refused.json()['detail']['code'] == 'STATIC_SNAPSHOT_CAPACITY_EXCEEDED', refused.text
                assert refused.headers['cache-control'] == 'no-store'
                assert admitted.admission().static_receipt == owner.static_receipt == static_receipt
        created = client.post(path, params=scope, headers=headers, json=commit)
        assert created.status_code == 200, created.text
        receipts = created.json()['rows']
        assert [(row['primary_address'], row['backup_address']) for row in receipts] == [
            ('192.0.2.60', '192.0.2.60'), ('2001:db8::a', '2001:db8::b')]
        exported = client.get('/api/v2/integer/catalog/device-archive/export', params=scope, headers=headers)
        assert exported.status_code == 200, exported.text
        rows = {row['设备名称']: row for row in csv.DictReader(StringIO(exported.content.decode('utf-8-sig')))}
        for receipt in receipts:
            assert (rows[receipt['name']]['管理 IP'], rows[receipt['name']]['备用地址']) == (
                receipt['primary_address'], receipt['backup_address'])
        with owner.hold_site() as (site, _, __):
            static_before_conflict = (site.directory / 'static.sqlite3').read_bytes()
        # Changing the backup does not turn an existing identity into a new device.
        changed = payload | {'text': payload['text'].replace('2001:db8::b', '2001:db8::c')}
        conflict = client.post(path + '/preview', params=scope, headers=headers, json=changed).json()
        assert conflict['preview_digest'] is None
        assert [error['line'] for error in conflict['errors']] == [2, 3]
        assert all('相同名称、类型、组织及主地址已存在' in error['message'] for error in conflict['errors'])
        rejected = client.post(path, params=scope, headers=headers, json=changed | {'preview_digest': preview['preview_digest']})
        assert rejected.status_code == 409 and rejected.json()['detail']['code'] == 'DEVICE_IMPORT_REJECTED'
        with owner.hold_site() as (site, _, __):
            assert (site.directory / 'static.sqlite3').read_bytes() == static_before_conflict
    restarted = ProductRuntimeAdmission(admitted.selection, admitted.admission().static_receipt, 'b' * 32)
    with restarted.hold_site() as (site, _, __), closing(site._open('static')) as db:
        targets = []
        for receipt in receipts:
            addresses = db.execute('SELECT address_id,role,address FROM management_addresses '
                                   'WHERE device_id=? ORDER BY address_id', (receipt['device_id'],)).fetchall()
            assert [(role, address) for _, role, address in addresses] == [
                ('PRIMARY', receipt['primary_address']), ('BACKUP', receipt['backup_address']),
            ]
            targets.extend((receipt['device_id'], *row) for row in addresses)
        assert len({address_id for _, address_id, _, _ in targets}) == 4
    assert all(p.read_bytes() == raw for p, raw in stores.items() if p.name != 'static.sqlite3')
    with catalog.open_v2_persistent_catalog(
        restarted.enrollment, session_token='a' * 32, launch_id=restarted.launch_id,
        runtime_admission=restarted, live_static_enrollment=restarted.live_static_enrollment,
    ) as app, TestClient(app) as client:
        target_path = '/api/v2/integer/quick-ping/target'
        target_scope = {'site_id': '8', 'launch_id': restarted.launch_id}
        for device_id, address_id, role, ip in [*targets, (admitted.device, 1, 'PRIMARY', '192.0.2.1')]:
            selection = target_scope | {'device_id': str(device_id), 'address_id': str(address_id)}
            result = client.get(target_path, params=selection, headers=headers)
            assert result.status_code == 200, result.text
            assert (result.json()['role'], result.json()['address']) == (role, ip)
        crossed = target_scope | {'device_id': str(receipts[0]['device_id']), 'address_id': str(targets[-1][1])}
        assert client.get(target_path, params=crossed, headers=headers).status_code == 403


def test_native_import_preview_atomic_create_and_duplicate_rejection(admitted):
    owner=admitted.owner;headers={"x-netconsole-session":"a"*32};scope={"site_id":"8","requested_launch_id":owner.launch_id}
    path="/api/v2/integer/catalog/devices/batch-create";head="名称\t类型\t主地址\t备用地址\n"
    d={"org_id":str(admitted.line),"name":"line","kind":"line","parent_org_id":None}
    values={"text":head+"AC A\tAC\t192.0.2.10\t\nB\t交换机\t192.0.2.11\t192.0.2.12","destination":d}
    before={p:p.read_bytes() for p in admitted.site.directory.glob("*.sqlite3")}
    with catalog.open_v2_persistent_catalog(owner.enrollment,session_token="a"*32,launch_id=owner.launch_id,runtime_admission=owner,live_static_enrollment=owner.live_static_enrollment) as app,TestClient(app) as c:
        assert c.post(path+"/preview",params=scope,json=values).status_code==401
        invalid=c.post(path+"/preview",params=scope,headers=headers,json=values|{"text":head+"before\tswitch\t192.0.2.1\t\nBad\tAC\t\t\nX\tMR\t192.0.2.5\t\nX\tMR\t192.0.2.5\t"}).json()
        assert [r["line"] for r in invalid["errors"]]==[2,3,5] and invalid["preview_digest"] is None
        preview=c.post(path+"/preview",params=scope,headers=headers,json=values).json()
        assert not preview["errors"] and preview["preview_digest"]
        assert all(p.read_bytes()==raw for p,raw in before.items())
        assert c.post(path,params=scope,headers=headers,json=values|{"preview_digest":"0"*64}).status_code==409
        assert all(p.read_bytes()==raw for p,raw in before.items())
        result=c.post(path,params=scope,headers=headers,json=values|{"preview_digest":preview["preview_digest"]})
        assert result.status_code==200,result.text
        created=result.json()["rows"]
        assert len(created)==2 and created[0]["device_id"]!=created[1]["device_id"]
        assert c.post(path,params=scope,headers=headers,json=values|{"preview_digest":preview["preview_digest"]}).status_code==409
    restarted=admitted.admission()
    with restarted.hold_site() as (s,_,__), closing(s._open("static")) as db:
        assert db.execute("SELECT name FROM devices ORDER BY device_id").fetchall()==[("before",),("AC A",),("B",)]
        assert db.execute("SELECT role,address FROM management_addresses WHERE device_id=?",(created[0]["device_id"],)).fetchall()==[("PRIMARY","192.0.2.10")]
    assert all(p.read_bytes()==raw for p,raw in before.items() if p.name!="static.sqlite3")


def test_import_rejects_preview_after_concurrent_device_rename(admitted):
    concurrent_rename = "Concurrent confirmed rename"
    owner = admitted.owner
    headers = {"x-netconsole-session": "a" * 32}
    scope = {"site_id": "8", "requested_launch_id": owner.launch_id}
    path = "/api/v2/integer/catalog/devices"
    device_path = f"{path}/{admitted.device}"
    import_path = f"{path}/batch-create"
    payload = {
        "text": ("名称\t类型\t主地址\t备用地址\n"
                 "Batch rename\tswitch\t192.0.2.1\t\n"
                 "Second switch\tswitch\t192.0.2.51\t\n"),
        "destination": {"org_id": str(admitted.line), "name": "line", "kind": "line", "parent_org_id": None},
        "match_strategy": "SITE_PRIMARY_IP", "write_mode": "UPSERT",
    }
    with catalog.open_v2_persistent_catalog(
        owner.enrollment, session_token="a" * 32, launch_id=owner.launch_id,
        runtime_admission=owner, live_static_enrollment=owner.live_static_enrollment,
    ) as app, TestClient(app) as client:
        initial = client.post(import_path + "/preview", params=scope, headers=headers, json=payload).json()
        assert initial["errors"] == []
        assert [row["action"] for row in initial["rows"]] == ["UPDATE", "CREATE"]
        assert initial["rows"][0]["device_id"] == admitted.device
        assert "_expected_name" not in initial["rows"][0]

        rename = client.put(device_path, params={"site_id": "8"}, headers=headers, json={
            "name": concurrent_rename, "kind": "switch", "org_id": str(admitted.line),
            "expected_name": "before", "expected_kind": "switch", "expected_org_id": str(admitted.line),
        })
        assert rename.status_code == 200, rename.text
        before = owner.static_receipt
        before_databases = {file: file.read_bytes() for file in admitted.site.directory.glob("*.sqlite3")}
        stale = client.post(import_path, params=scope, headers=headers, json={
            **payload, "preview_digest": initial["preview_digest"],
        })
        assert stale.status_code == 409, stale.text
        assert stale.json()["detail"]["code"] == "DEVICE_IMPORT_REJECTED"
        assert owner.static_receipt == before
        assert all(file.read_bytes() == contents for file, contents in before_databases.items())
        with owner.hold_site() as (site, _, __), closing(site._open("static")) as db:
            assert db.execute("SELECT device_id,name FROM devices").fetchall() == [(admitted.device, concurrent_rename)]

        refreshed = client.post(import_path + "/preview", params=scope, headers=headers, json=payload).json()
        assert refreshed["errors"] == [] and refreshed["preview_digest"] != initial["preview_digest"]
        applied = client.post(import_path, params=scope, headers=headers, json={
            **payload, "preview_digest": refreshed["preview_digest"],
        })
        assert applied.status_code == 200, applied.text
        updated, created = applied.json()["rows"]
        assert (updated["device_id"], updated["name"]) == (admitted.device, "Batch rename")
        assert created["device_id"] != admitted.device and created["name"] == "Second switch"
        assert all("_expected_name" not in row for row in (updated, created))

    restarted = admitted.admission()
    with restarted.hold_site() as (site, _, __), closing(site._open("static")) as db:
        assert db.execute("SELECT device_id,name FROM devices ORDER BY device_id").fetchall() == [
            (admitted.device, "Batch rename"), (created["device_id"], "Second switch"),
        ]
        assert db.execute("SELECT address_id,device_id,address FROM management_addresses WHERE device_id=?", (admitted.device,)).fetchall() == [
            (1, admitted.device, "192.0.2.1"),
        ]


@pytest.mark.parametrize("changed_node", ["parent", "grandparent", "unrelated"])
def test_import_preview_tracks_destination_ancestors_without_global_invalidation(admitted, changed_node):
    owner = admitted.owner
    with owner.metadata_writer().open(runtime=owner) as writer:
        area = writer.mutate(lambda site: site.register_organization("Area", "other", admitted.line))
        station = writer.mutate(lambda site: site.register_organization("Station", "station", area))
        unrelated = writer.mutate(lambda site: site.register_organization("Unrelated", "other", admitted.line))
    headers = {"x-netconsole-session": "a" * 32}
    scope = {"site_id": "8", "requested_launch_id": owner.launch_id}
    path = "/api/v2/integer/catalog/devices/batch-create"
    destination = {"org_id": str(station), "name": "Station", "kind": "station",
                   "parent_org_id": str(area)}
    payload = {"text": "名称\t类型\t主地址\t备用地址\nNew switch\tswitch\t192.0.2.88\t",
               "destination": destination}
    with catalog.open_v2_persistent_catalog(
        owner.enrollment, session_token="a" * 32, launch_id=owner.launch_id,
        runtime_admission=owner, live_static_enrollment=owner.live_static_enrollment,
    ) as app, TestClient(app) as client:
        preview = client.post(path + "/preview", params=scope, headers=headers, json=payload)
        assert preview.status_code == 200 and not preview.json()["errors"]
        changed_id, old_name, kind, parent = {
            "parent": (area, "Area", "other", admitted.line),
            "grandparent": (admitted.line, "line", "line", None),
            "unrelated": (unrelated, "Unrelated", "other", admitted.line),
        }[changed_node]
        renamed = client.put(f"/api/v2/integer/catalog/organizations/{changed_id}/rename",
                             params={"site_id": "8"}, headers=headers, json={"name": "Renamed organization",
                             "expected_name": old_name, "expected_kind": kind, "expected_parent_id": parent})
        assert renamed.status_code == 200, renamed.text
        refreshed = client.post(path + "/preview", params=scope, headers=headers, json=payload).json()
        assert not refreshed["errors"]
        before = {p: p.read_bytes() for p in admitted.site.directory.glob("*.sqlite3")}
        stale = client.post(path, params=scope, headers=headers,
                            json=payload | {"preview_digest": preview.json()["preview_digest"]})
        if changed_node == "unrelated":
            assert refreshed["preview_digest"] == preview.json()["preview_digest"]
            assert stale.status_code == 200 and len(stale.json()["rows"]) == 1
            return
        assert stale.status_code == 409, stale.text
        assert stale.json()["detail"]["code"] == "DEVICE_IMPORT_REJECTED"
        assert all(p.read_bytes() == raw for p, raw in before.items())
        assert refreshed["preview_digest"] != preview.json()["preview_digest"]
        created = client.post(path, params=scope, headers=headers,
                              json=payload | {"preview_digest": refreshed["preview_digest"]})
        assert created.status_code == 200, created.text
        assert len(created.json()["rows"]) == 1


def test_excel_conflict_correction_repreviews_entire_batch_and_preserves_existing_device(admitted):
    owner = admitted.owner
    headers = {"x-netconsole-session": "a" * 32}
    scope = {"site_id": "8", "requested_launch_id": owner.launch_id}
    destination = {"org_id": str(admitted.line), "name": "line", "kind": "line", "parent_org_id": None}
    path = "/api/v2/integer/catalog/devices/batch-create"
    workbook = Workbook()
    workbook.active.append(("备用地址", "名称", "主地址", "类型"))
    workbook.active.append(("192.0.2.93", "Fresh switch", "192.0.2.91", "switch"))
    workbook.active.append((None, None, None, None))
    workbook.active.append(("192.0.2.94", "before", "192.0.2.1", "switch"))
    output = BytesIO()
    workbook.save(output)
    workbook.close()
    before = {p: p.read_bytes() for p in admitted.site.directory.glob("*.sqlite3")}
    with closing(admitted.site._open("static")) as db:
        existing_devices = db.execute("SELECT * FROM devices").fetchall()
        existing_addresses = db.execute("SELECT * FROM management_addresses").fetchall()
    with catalog.open_v2_persistent_catalog(
        owner.enrollment, session_token="a" * 32, launch_id=owner.launch_id,
        runtime_admission=owner, live_static_enrollment=owner.live_static_enrollment,
    ) as app, TestClient(app) as client:
        loaded = client.post(path + "/workbook", params=scope | {"filename": "devices.xlsx"},
                             headers=headers | {"content-type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"},
                             content=output.getvalue())
        assert loaded.status_code == 200, loaded.text
        assert loaded.json()["source_columns"] == ["B", "D", "C", "A"]
        payload = {"text": loaded.json()["text"], "destination": destination}
        preview = client.post(path + "/preview", params=scope, headers=headers, json=payload).json()
        assert [row["line"] for row in preview["rows"]] == [2]
        assert [error["line"] for error in preview["errors"]] == [4]
        assert "已存在" in preview["errors"][0]["message"]
        assert preview["preview_digest"] is None
        rejected = client.post(path, params=scope, headers=headers, json=payload | {"preview_digest": "0" * 64})
        assert rejected.status_code == 409, rejected.text
        assert all(p.read_bytes() == data for p, data in before.items())
        corrected = payload | {"text": payload["text"].replace("before\tswitch\t192.0.2.1", "Corrected switch\tswitch\t192.0.2.92")}
        refreshed = client.post(path + "/preview", params=scope, headers=headers, json=corrected).json()
        assert refreshed["errors"] == []
        assert [row["line"] for row in refreshed["rows"]] == [2, 4]
        assert all(p.read_bytes() == data for p, data in before.items())
        created = client.post(path, params=scope, headers=headers,
                              json=corrected | {"preview_digest": refreshed["preview_digest"]})
        assert created.status_code == 200, created.text
        receipts = created.json()["rows"]
        assert [row["name"] for row in receipts] == ["Fresh switch", "Corrected switch"]
    restarted = admitted.admission()
    with restarted.hold_site() as (site, _, __), closing(site._open("static")) as db:
        assert db.execute("SELECT * FROM devices WHERE device_id=?", (existing_devices[0][0],)).fetchall() == existing_devices
        assert db.execute("SELECT * FROM management_addresses WHERE device_id=?", (existing_devices[0][0],)).fetchall() == existing_addresses
        for row in receipts:
            assert db.execute("SELECT name,kind,org_id,retired FROM devices WHERE device_id=?", (row["device_id"],)).fetchone() == (
                row["name"], row["kind"], admitted.line, 0)
            assert db.execute("SELECT role,address FROM management_addresses WHERE device_id=? ORDER BY address_id",
                              (row["device_id"],)).fetchall() == [("PRIMARY", row["primary_address"]), ("BACKUP", row["backup_address"])]
    assert all(p.read_bytes() == data for p, data in before.items() if p.name != "static.sqlite3")


def test_v1_continuation_import_previews_and_atomically_updates_by_site_primary_ip(admitted):
    owner = admitted.owner
    headers = {"x-netconsole-session": "a" * 32}
    scope = {"site_id": "8", "requested_launch_id": owner.launch_id}
    destination = {"org_id": str(admitted.line), "name": "line", "kind": "line", "parent_org_id": None}
    path = "/api/v2/integer/catalog/devices/batch-create"
    base = "名称\t类型\t主地址\t备用地址\nExisting switch\tswitch\t192.0.2.51\t192.0.2.52\n"
    v1 = ("名称\t类型\t主地址\t备用地址\t设备ID\t原主用地址\t建设阶段\t当前工作状态\t投运状态\n"
          "Renamed switch\tswitch\t192.0.2.53\t192.0.2.54\t\t192.0.2.51\t\t\t\n")
    with catalog.open_v2_persistent_catalog(
        owner.enrollment, session_token="a" * 32, launch_id=owner.launch_id,
        runtime_admission=owner, live_static_enrollment=owner.live_static_enrollment,
    ) as app, TestClient(app) as client:
        create_preview = client.post(path + "/preview", params=scope, headers=headers,
                                     json={"text": base, "destination": destination}).json()
        created = client.post(path, params=scope, headers=headers,
                              json={"text": base, "destination": destination,
                                    "preview_digest": create_preview["preview_digest"]})
        assert created.status_code == 200, created.text
        identity = created.json()["rows"][0]["device_id"]
        payload = {"text": v1, "destination": destination,
                   "match_strategy": "SITE_PRIMARY_IP", "write_mode": "UPDATE_ONLY"}
        preview = client.post(path + "/preview", params=scope, headers=headers, json=payload).json()
        assert preview["errors"] == []
        assert preview["rows"][0]["action"] == "UPDATE"
        assert preview["rows"][0]["match_basis"] == "原主用地址 192.0.2.51"
        changed = client.post(path, params=scope, headers=headers,
                              json=payload | {"preview_digest": preview["preview_digest"]})
        assert changed.status_code == 200, changed.text
        receipt = changed.json()["rows"][0]
        assert receipt["device_id"] == identity
        assert receipt["name"] == "Renamed switch"
        assert receipt["primary_address"] == "192.0.2.53"
        assert receipt["backup_address"] == "192.0.2.54"
        assert receipt["action"] == "UPDATE"
        upsert_text = v1.replace("Renamed switch\tswitch\t192.0.2.53\t192.0.2.54",
                                 "New switch\tswitch\t192.0.2.80\t")
        upsert_payload = {"text": upsert_text, "destination": destination,
                          "match_strategy": "SITE_PRIMARY_IP", "write_mode": "UPSERT"}
        upsert_preview = client.post(path + "/preview", params=scope, headers=headers, json=upsert_payload).json()
        assert upsert_preview["errors"] == []
        assert upsert_preview["rows"][0]["action"] == "CREATE"
        upserted = client.post(path, params=scope, headers=headers,
                               json=upsert_payload | {"preview_digest": upsert_preview["preview_digest"]})
        assert upserted.status_code == 200, upserted.text
        assert upserted.json()["rows"][0]["device_id"] != identity
        assert upserted.json()["rows"][0]["name"] == "New switch"
        no_match_payload = {"text": v1.replace("192.0.2.51", "192.0.2.99"),
                            "destination": destination, "match_strategy": "SITE_PRIMARY_IP",
                            "write_mode": "UPDATE_ONLY"}
        no_match = client.post(path + "/preview", params=scope, headers=headers, json=no_match_payload).json()
        assert no_match["preview_digest"] is None
        assert "未匹配到设备" in no_match["errors"][0]["message"]
        clear_payload = {"text": v1.replace("192.0.2.51", "192.0.2.53").replace("192.0.2.54", "__CLEAR__"),
                         "destination": destination, "match_strategy": "SITE_PRIMARY_IP",
                         "write_mode": "UPDATE_ONLY"}
        clear_preview = client.post(path + "/preview", params=scope, headers=headers, json=clear_payload).json()
        create_mode_preview = client.post(path + "/preview", params=scope, headers=headers,
                                          json=clear_payload | {"write_mode": "UPSERT"}).json()
        assert clear_preview["errors"] == [] and create_mode_preview["errors"] == []
        assert clear_preview["preview_digest"] != create_mode_preview["preview_digest"]
        cleared = client.post(path, params=scope, headers=headers,
                              json=clear_payload | {"preview_digest": clear_preview["preview_digest"]})
        assert cleared.status_code == 200, cleared.text
        assert cleared.json()["rows"][0]["device_id"] == identity
        assert cleared.json()["rows"][0]["backup_address"] is None
        unsafe_id = v1.replace("\t\t192.0.2.51", "\t42\t192.0.2.51")
        rejected_id = client.post(path + "/preview", params=scope, headers=headers,
                                  json={"text": unsafe_id, "destination": destination,
                                        "match_strategy": "SITE_PRIMARY_IP", "write_mode": "UPDATE_ONLY"}).json()
        assert rejected_id["preview_digest"] is None
        assert "V1 CSV 设备ID不属于V2整数身份域" in rejected_id["errors"][0]["message"]
        rejected_id_create = client.post(path + "/preview", params=scope, headers=headers,
                                         json={"text": unsafe_id, "destination": destination,
                                               "match_strategy": "SITE_PRIMARY_IP",
                                               "write_mode": "CREATE_ONLY"}).json()
        assert rejected_id_create["preview_digest"] is None
        assert "V1 CSV 设备ID不属于V2整数身份域" in rejected_id_create["errors"][0]["message"]


def test_native_update_preview_and_static_readback_keep_large_device_id_exact(admitted):
    owner = admitted.owner
    device_id = 9007199254740993
    headers = {"x-netconsole-session": "a" * 32}
    scope = {"site_id": "8", "requested_launch_id": owner.launch_id}
    path = "/api/v2/integer/catalog/devices/batch-create"
    payload = {
        "text": "名称\t类型\t主地址\t备用地址\nLarge switch\tswitch\t__CLEAR__\t192.0.2.12\n",
        "destination": {"org_id": str(admitted.line), "name": "line", "kind": "line", "parent_org_id": None},
        "match_strategy": "DEVICE_NAME",
        "write_mode": "UPDATE_ONLY",
    }
    with catalog.open_v2_persistent_catalog(
        owner.enrollment, session_token="a" * 32, launch_id=owner.launch_id,
        runtime_admission=owner, live_static_enrollment=owner.live_static_enrollment,
    ) as app, TestClient(app) as client:
        def seed(site):
            with closing(site._open("static", writable=True)) as db, db:
                db.execute("INSERT INTO devices(device_id,name,kind,org_id) VALUES (?,?,?,?)",
                           (device_id, "Large switch", "switch", admitted.line))
                db.execute("INSERT INTO management_addresses(device_id,role,address) VALUES (?, 'PRIMARY', ?)",
                           (device_id, "192.0.2.11"))

        with owner.metadata_writer().open(runtime=owner) as writer:
            writer.mutate(seed)
        response = client.post(path + "/preview", params=scope, headers=headers, json=payload)
        assert response.status_code == 200, response.text
        preview = response.json()
        assert not preview["errors"]
        assert preview["rows"][0]["device_id"] == str(device_id)

        response = client.post(path, params=scope, headers=headers,
                               json=payload | {"preview_digest": preview["preview_digest"]})
        assert response.status_code == 200, response.text
        row, = response.json()["rows"]
        assert (row["device_id"], row["action"], row["primary_address"], row["backup_address"]) == (
            str(device_id), "UPDATE", None, "192.0.2.12",
        )

    with closing(admitted.site._open("static")) as db:
        assert db.execute("SELECT role,address FROM management_addresses WHERE device_id=?", (device_id,)).fetchall() == [
            ("BACKUP", "192.0.2.12"),
        ]


@pytest.mark.parametrize("initial_fields", [
    {"project_phase": "phase_1"},
    {"project_phase": "phase_1", "work_scope_reason": "Unchanged commissioning scope"},
])
def test_import_rejects_stale_engineering_preview_without_partial_write(admitted, initial_fields):
    owner = admitted.owner
    headers = {"x-netconsole-session": "a" * 32}
    scope = {"site_id": "8", "requested_launch_id": owner.launch_id}
    catalog_path = "/api/v2/integer/catalog"
    engineering_path = catalog_path + "/device-engineering-attributes/batch"
    import_path = catalog_path + "/devices/batch-create"
    payload = {
        "text": ("名称\t类型\t主地址\t备用地址\t设备ID\t原主用地址\t建设阶段\t当前工作状态\t投运状态\n"
                 "before\tswitch\t192.0.2.1\t\t\t\t三期\t\t\n"
                 "New switch\tswitch\t192.0.2.53\t192.0.2.54\t\t\t\t\t\n"),
        "destination": {"org_id": str(admitted.line), "name": "line", "kind": "line", "parent_org_id": None},
        "write_mode": "UPSERT",
    }
    with catalog.open_v2_persistent_catalog(
        owner.enrollment, session_token="a" * 32, launch_id=owner.launch_id,
        runtime_admission=owner, live_static_enrollment=owner.live_static_enrollment,
    ) as app, TestClient(app) as client:
        def save_engineering(fields, revision):
            reply = client.post(engineering_path, params=scope, headers=headers, json={
                "items": [{"device_id": str(admitted.device), "expected_updated_at_ns": revision, "fields": fields}],
            })
            assert reply.status_code == 200, reply.text
            item, = reply.json()["items"]
            assert item["status"] == "SAVED"
            return item["engineering_attributes"]

        initial = save_engineering(initial_fields, None)
        preview = client.post(import_path + "/preview", params=scope, headers=headers, json=payload).json()
        assert preview["errors"] == [] and preview["preview_digest"]
        assert [row["action"] for row in preview["rows"]] == ["UPDATE", "CREATE"]
        latest = save_engineering({"project_phase": "phase_2"}, initial["updated_at_ns"])
        before = {file: file.read_bytes() for file in admitted.site.directory.glob("*.sqlite3")}
        receipt = owner.static_receipt

        rejected = client.post(import_path, params=scope, headers=headers,
                               json=payload | {"preview_digest": preview["preview_digest"]})
        assert rejected.status_code == 409, rejected.text
        assert rejected.json()["detail"]["code"] == "DEVICE_IMPORT_REJECTED"
        assert owner.static_receipt == receipt
        assert all(file.read_bytes() == data for file, data in before.items())
        inventory = client.get(catalog_path + "/devices", params={"site_id": 8, "inventory": "true"}, headers=headers)
        device, = inventory.json()["items"]
        assert device["device_id"] == admitted.device and device["engineering_attributes"] == latest

        refreshed = client.post(import_path + "/preview", params=scope, headers=headers, json=payload).json()
        assert refreshed["errors"] == [] and refreshed["preview_digest"] != preview["preview_digest"]
        assert refreshed["rows"] == preview["rows"]
        applied = client.post(import_path, params=scope, headers=headers,
                              json=payload | {"preview_digest": refreshed["preview_digest"]})
        assert applied.status_code == 200, applied.text
        updated, created = applied.json()["rows"]
        assert updated["device_id"] == admitted.device
        assert updated["engineering_attributes"]["project_phase"] == "phase_3"

    restarted = admitted.admission()
    with restarted.hold_site() as (site, _, __), closing(site._open("static")) as db:
        assert db.execute("SELECT project_phase FROM device_engineering_attributes WHERE device_id=?",
                          (admitted.device,)).fetchone() == ("phase_3",)
        assert db.execute("SELECT device_id,address_id,role,address FROM management_addresses ORDER BY address_id").fetchall() == [
            (admitted.device, 1, "PRIMARY", "192.0.2.1"),
            (created["device_id"], 2, "PRIMARY", "192.0.2.53"),
            (created["device_id"], 3, "BACKUP", "192.0.2.54"),
        ]


def test_device_import_readback_rejects_organization_mismatch(admitted):
    from netconsole.repositories.v2_persistent_device_batch import BatchScopeChanged
    from netconsole.repositories.v2_persistent_device_import import (
        create_device_import,
        parse_import_scope,
        preview_device_import,
        readback_device_import,
    )

    text = "名称\t类型\t主地址\t备用地址\nReadback switch\tswitch\t192.0.2.101\t\n"
    destination_payload = {"org_id": str(admitted.line), "name": "line", "kind": "line", "parent_org_id": None}
    destination = parse_import_scope({"text": text, "destination": destination_payload})[1]
    preview = preview_device_import(admitted.site, text, destination)
    rows = create_device_import(admitted.site, text, destination, preview["preview_digest"])

    wrong_scope_rows = [{**rows[0], "org_id": admitted.line + 1}]
    with pytest.raises(BatchScopeChanged, match="device import readback mismatch"):
        readback_device_import(admitted.site, destination, wrong_scope_rows)


def test_v1_work_scope_reason_prefers_current_column_and_supports_keep_and_clear():
    from netconsole.repositories.v2_persistent_device_import import _engineering_values

    existing = {"project_phase": "phase_1", "debugging_status": "unspecified",
                "work_scope_status": "included", "work_scope_reason": "原有说明"}
    kept = _engineering_values({"当前工作状态说明": "", "投运状态说明": ""}, existing)
    preferred = _engineering_values({"当前工作状态说明": "当前说明", "投运状态说明": "旧说明"}, existing)
    fallback = _engineering_values({"当前工作状态说明": "", "投运状态说明": "旧说明"}, existing)
    cleared = _engineering_values({"当前工作状态说明": "__CLEAR__", "投运状态说明": "旧说明"}, existing)

    assert kept["work_scope_reason"] == "原有说明"
    assert preferred["work_scope_reason"] == "当前说明"
    assert fallback["work_scope_reason"] == "旧说明"
    assert cleared["work_scope_reason"] is None


def test_native_device_import_persists_and_reads_back_work_scope_reason(admitted):
    from netconsole.repositories.v2_integer_foundation import _DEVICE_ENGINEERING_DDL
    from netconsole.repositories.v2_persistent_device_engineering import read_device_engineering
    from netconsole.repositories.v2_persistent_device_import import (
        create_device_import, parse_import_scope, preview_device_import, readback_device_import,
    )

    with closing(admitted.site._open("static", writable=True)) as db, db:
        db.execute(_DEVICE_ENGINEERING_DDL)
    header = ["名称", "类型", "主地址", "备用地址", "设备ID", "原主用地址", "建设阶段",
              "当前工作状态", "投运状态", "当前工作状态说明", "投运状态说明"]
    row = ["reason switch", "switch", "192.0.2.111", "", "", "", "", "", "", "当前工作说明", "旧说明"]
    text = "\t".join(header) + chr(10) + "\t".join(row) + chr(10)
    destination_payload = {"org_id": str(admitted.line), "name": "line", "kind": "line", "parent_org_id": None}
    destination = parse_import_scope({"text": text, "destination": destination_payload})[1]
    preview = preview_device_import(admitted.site, text, destination)
    assert preview["errors"] == []
    rows = create_device_import(admitted.site, text, destination, preview["preview_digest"])

    assert rows[0]["engineering_attributes"]["work_scope_reason"] == "当前工作说明"
    assert readback_device_import(admitted.site, destination, rows)[0]["engineering_attributes"]["work_scope_reason"] == "当前工作说明"
    device_id = rows[0]["device_id"]

    with closing(admitted.site._open("static")) as db:
        assert db.execute("SELECT * FROM device_engineering_attributes WHERE device_id=?", (device_id,)).fetchone() is None
    initial = read_device_engineering(admitted.site, device_id)

    def update(**values):
        cells = row.copy()
        cells[9:11] = ["", ""]
        for field, value in values.items():
            cells[header.index(field)] = value
        source = "\t".join(header) + "\n" + "\t".join(cells) + "\n"
        result = preview_device_import(admitted.site, source, destination, write_mode="UPDATE_ONLY")
        assert result["errors"] == []
        written = create_device_import(
            admitted.site, source, destination, result["preview_digest"], write_mode="UPDATE_ONLY",
        )
        return readback_device_import(admitted.site, destination, written)[0]

    changed = update(建设阶段="二期")
    phase_revision = read_device_engineering(admitted.site, device_id)
    assert phase_revision.project_phase == "phase_2"
    assert phase_revision.updated_at_ns > initial.updated_at_ns
    assert changed["device_id"] == device_id
    assert changed["engineering_attributes"] == {
        "project_phase": "phase_2", "debugging_status": "unspecified",
        "work_scope_status": "included", "work_scope_reason": "当前工作说明",
    }
    update(建设阶段="二期")
    assert read_device_engineering(admitted.site, device_id) == phase_revision

    reason_only = update(当前工作状态说明="仅更新说明")
    assert reason_only["engineering_attributes"] == {**changed["engineering_attributes"], "work_scope_reason": "仅更新说明"}
    reason_revision = read_device_engineering(admitted.site, device_id)
    assert reason_revision.work_scope_reason == "仅更新说明"
    assert reason_revision.updated_at_ns > phase_revision.updated_at_ns

    # The previous import writer could leave a different stamp on each table.
    with closing(admitted.site._open("static", writable=True)) as db, db:
        db.execute("UPDATE device_engineering_attributes SET updated_at_ns=? WHERE device_id=?",
                   (phase_revision.updated_at_ns, device_id))
    update(当前工作状态说明="仅更新说明")
    assert read_device_engineering(admitted.site, device_id) == reason_revision

    cleared = update(当前工作状态说明="__CLEAR__")
    assert cleared["engineering_attributes"] == {**changed["engineering_attributes"], "work_scope_reason": None}
    cleared_revision = read_device_engineering(admitted.site, device_id)
    assert cleared_revision.work_scope_reason is None
    assert cleared_revision.updated_at_ns > reason_revision.updated_at_ns
    update(当前工作状态说明="__CLEAR__")
    assert read_device_engineering(admitted.site, device_id) == cleared_revision
    owner = admitted.owner
    headers = {"x-netconsole-session": "a" * 32}
    with catalog.open_v2_persistent_catalog(
        owner.enrollment, session_token="a" * 32, launch_id=owner.launch_id,
        runtime_admission=owner, live_static_enrollment=owner.live_static_enrollment,
    ) as app, TestClient(app) as client:
        inventory = client.get("/api/v2/integer/catalog/devices", params={"site_id": "8", "inventory": "true"}, headers=headers)
        assert inventory.status_code == 200, inventory.text
        fields = next(row["engineering_attributes"] for row in inventory.json()["items"] if row["device_id"] == device_id)
        assert fields["work_scope_reason"] is None
        assert fields["updated_at_ns"] == str(cleared_revision.updated_at_ns)


@pytest.mark.parametrize("source_format", ["xlsx", "csv"])
def test_ordinary_import_rejects_fit_ap_for_workbook_and_csv(admitted, source_format):
    import csv
    from io import StringIO

    from netconsole.services import v2_device_csv_import as csv_import

    owner = admitted.owner
    headers = {"x-netconsole-session": "a" * 32}
    scope = {"site_id": "8", "requested_launch_id": owner.launch_id}
    prefix = "/api/v2/integer/catalog/devices/batch-create"
    destination = {"org_id": str(admitted.line), "name": "line", "kind": "line", "parent_org_id": None}
    if source_format == "xlsx":
        filename = "fit-ap.xlsx"
        content = workbook_bytes_for_device_import(kind="fit_ap")
        upload_headers = headers | {"content-type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}
    else:
        filename = "fit-ap.csv"
        output = StringIO(newline="")
        writer = csv.writer(output)
        writer.writerow((csv_import._NAME, csv_import._PRIMARY, csv_import._BACKUP, csv_import._KIND))
        writer.writerow(("Imported FIT-AP", "192.0.2.81", "", "FIT-AP"))
        content = output.getvalue().encode("utf-8")
        upload_headers = headers | {"content-type": "text/csv"}

    with catalog.open_v2_persistent_catalog(
        owner.enrollment, session_token="a" * 32, launch_id=owner.launch_id,
        runtime_admission=owner, live_static_enrollment=owner.live_static_enrollment,
    ) as app, TestClient(app) as client:
        uploaded = client.post(prefix + "/workbook", params=scope | {"filename": filename},
                               headers=upload_headers, content=content)
        assert uploaded.status_code == 200, uploaded.text
        preview = client.post(prefix + "/preview", params=scope, headers=headers,
                              json={"text": uploaded.json()["text"], "destination": destination})
        assert preview.status_code == 200, preview.text
        result = preview.json()
        assert result["preview_digest"] is None
        assert result["errors"] and "FIT-AP" in result["errors"][0]["message"]
        rejected = client.post(prefix, params=scope, headers=headers, json={
            "text": uploaded.json()["text"], "destination": destination, "preview_digest": "0" * 64,
        })
        assert rejected.status_code == 409
        assert rejected.json()["detail"]["details"]["errors"] == result["errors"]
        inventory = client.get("/api/v2/integer/catalog/devices", params={"site_id": "8", "inventory": "true"}, headers=headers)
        assert inventory.status_code == 200
        assert all(row["kind"] != "fit_ap" for row in inventory.json()["items"])
