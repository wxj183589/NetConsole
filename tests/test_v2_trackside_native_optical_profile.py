"""Original native optical evidence survives local profile replacement."""
from contextlib import closing
from io import BytesIO
from threading import Event

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from test_v2_persistent_fit_ap import enrolled_fit_ap  # noqa: F401
from test_v2_product_runtime_optical import ordinary  # noqa: F401

from netconsole.application.rail_transit import v2_persistent_fit_ap_optical as optical
from netconsole.backend import v2_product_runtime_admission as admission_module
from netconsole.backend.desktop_session import (
    DESKTOP_SESSION_HEADER,
    DesktopSessionMiddleware,
)
from netconsole.backend.v2_persistent_collection_admission import (
    open_catalog_collection_scheduler,
)
from netconsole.backend.v2_persistent_fit_ap_optical import (
    install_persistent_fit_ap_optical_route,
)
from netconsole.backend.v2_product_runtime_optical import (
    ProductRuntimeOpticalCoordinator,
)
from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample
from netconsole.core.v2_history_index_scope import history_epoch_millis
from netconsole.repositories import v2_persistent_rail_placement as placement
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite


@pytest.mark.parametrize("entrypoint", ["direct", "trackside", "export"])
@pytest.mark.parametrize("profile_state", ["ready", "missing", "replaced"])
@pytest.mark.parametrize("damage", ["raw_missing", "raw_changed", "projection_changed"])
def test_optical_original_proof_after_profile_replacement(ordinary, profile_state, damage, entrypoint):  # noqa: F811
    from netconsole.repositories.v2_persistent_collection_tasks import (
        read_collection_raw_evidence,
    )
    f = ordinary
    token = "b" * 32
    selected = f.coordinator.prepare(f.ap, f.backup, token)
    f.coordinator.provide(token, selected, 22, "fixture", "synthetic")
    path = "/api/v2/integer/catalog/fit-ap-optical"
    headers = {DESKTOP_SESSION_HEADER: "b" * 32}
    params = {"site_id": str(f.site.site_id), "requested_launch_id": f.launch,
              "fit_ap_id": str(f.ap), "address_id": str(f.backup)}
    def app_for(runtime, owner, scheduler):
        app = FastAPI()
        app.add_middleware(DesktopSessionMiddleware, token="b" * 32)
        view = _ReadOnlySite(f.site.directory, f.site.site_id, Event(), domains=("static",))
        install_persistent_fit_ap_optical_route(app, view, runtime.launch_id, runtime_owner=owner, scheduler=scheduler)
        from netconsole.backend.v2_persistent_trackside_ap import (
            install_persistent_trackside_ap_route,
        )
        install_persistent_trackside_ap_route(app, view, runtime.launch_id, runtime=runtime)
        return app
    with open_catalog_collection_scheduler() as scheduler, TestClient(app_for(f.runtime, f.coordinator, scheduler)) as client:
        result = client.post(path + "/collect", params=params, headers=headers | {"x-netconsole-optical-request": token})
        assert result.status_code == 200 and result.json()["status"] == "observed", result.text
        task_id = int(result.json()["task_id"])
        proof = f.coordinator.read_collection_evidence(task_id)
        assert proof.payload == f.payload
        with f.runtime.hold_site() as (site, _, __):
            original_item = read_collection_raw_evidence(site, task_id)[0]
    f.coordinator.request_shutdown()
    assert f.coordinator.shutdown_drained
    # Only fixture CONTROL is removed. Re-register through the real product
    # writer when requested, without adopting the old or independent source.
    if profile_state != "ready":
        f.profile_path.unlink()
    restart = admission_module.ProductRuntimeAdmission(f.runtime._selection, f.runtime._receipt, "c" * 32)
    assert restart.local_source_state() == ("READY" if profile_state == "ready" else "SETUP_REQUIRED")
    if profile_state == "replaced":
        restart.register_local_source(f.ap, f.backup)
        assert restart.resolve_target(f.ap, f.backup).source_id != original_item.source_id
    budget = ResourceBudget()
    owner = ProductRuntimeOpticalCoordinator(restart, "FIT_AP_OPTICAL", budget=budget,
        sample=lambda: ResourceSample(budget.disk_soft_bytes + 1))
    query = params | {"requested_launch_id": restart.launch_id}
    with open_catalog_collection_scheduler() as scheduler, TestClient(app_for(restart, owner, scheduler)) as client:
        assert client.get(path, params=query, headers=headers).json()["items"][0]["rx_dbm"] == -7.55
        raw = f.site.directory / "raw" / original_item.raw_locator
        original = raw.read_bytes()
        if damage == "raw_missing":
            raw.unlink()
        elif damage == "raw_changed":
            raw.write_bytes(original.replace(b"-7.55", b"-1.11"))
        else:
            with closing(f.site._open("dynamic", writable=True)) as db, db:
                db.execute("UPDATE fit_ap_optical_current SET rx_dbm=? WHERE fit_ap_id=? AND address_id=?",
                           (-1.11, f.ap, f.backup))
        try:
            if entrypoint == "direct":
                response = client.get(path, params=query, headers=headers)
                assert response.status_code == 503, response.text
            elif entrypoint == "export":
                _assert_export_power(client, query, headers, f.ap, None)
            else:
                business = client.get('/api/v2/integer/catalog/trackside-ap', params={k:v for k,v in query.items() if k in {'site_id','requested_launch_id'}}, headers=headers)
                assert business.status_code == 200, business.text
                row = next(row for row in business.json()['items'] if str(row['fit_ap_id']) == str(f.ap))
                assert row['ap_rx_power'] is None, (profile_state, damage, row)
        finally:
            if damage.startswith("raw_"):
                raw.write_bytes(original)
            else:
                with closing(f.site._open("dynamic", writable=True)) as db, db:
                    db.execute("UPDATE fit_ap_optical_current SET rx_dbm=? WHERE fit_ap_id=? AND address_id=?",
                               (-7.55, f.ap, f.backup))
        assert client.get(path, params=query, headers=headers).status_code == 200
        business = client.get('/api/v2/integer/catalog/trackside-ap', params={k:v for k,v in query.items() if k in {'site_id','requested_launch_id'}}, headers=headers)
        assert business.status_code == 200, business.text
        row = next(row for row in business.json()['items'] if str(row['fit_ap_id']) == str(f.ap))
        assert row['ap_rx_power'] == -7.55
        # Original Raw/History remains readable without today's local Profile.
        history = client.get(path + "/local-history", params=query | {
            "from_ns": str(original_item.observed_at_ns - 1),
            "before_ns": str(original_item.observed_at_ns + 1),
        }, headers=headers)
        assert history.status_code == 200, history.text
        assert history.json()["items"][0]["observations"][0]["rx_dbm"] == -7.55
        with restart.hold_site() as (site, _, __):
            assert read_collection_raw_evidence(site, task_id)[1] == f.payload


def test_optical_history_locates_original_ap_at_receipt_time_after_restart(ordinary, monkeypatch):  # noqa: F811
    f = ordinary
    line = f.site.register_organization("Optical line", "line")
    start, middle, end = (f.site.register_organization(name, "station", line) for name in ("A", "B", "C"))
    first = f.site.register_rail_segment(start, middle, "UP")
    second = f.site.register_rail_segment(middle, end, "UP")
    f.site.assign_fit_ap_segment(f.ap, second)  # An older placement with no effective time.
    open_at = "2026-12-29T10:00:00.001Z"
    move_at = "2026-12-29T10:00:00.003Z"
    overlap_at = "2026-12-29T10:00:00.005Z"
    opened, moved, overlap = (history_epoch_millis(stamp) * 1_000_000 for stamp in (open_at, move_at, overlap_at))
    placement_time = open_at
    monkeypatch.setattr(placement, "_assignment_timestamp", lambda: placement_time)
    path = "/api/v2/integer/catalog/fit-ap-optical"
    headers = {DESKTOP_SESSION_HEADER: "b" * 32}
    target = {"site_id": str(f.site.site_id), "fit_ap_id": str(f.ap), "address_id": str(f.backup)}

    def app_for(launch_id, owner, scheduler):
        app = FastAPI()
        app.add_middleware(DesktopSessionMiddleware, token="b" * 32)
        view = _ReadOnlySite(f.site.directory, f.site.site_id, Event(), domains=("static",))
        install_persistent_fit_ap_optical_route(app, view, launch_id, runtime_owner=owner, scheduler=scheduler)
        return app

    with open_catalog_collection_scheduler() as scheduler, TestClient(app_for(f.launch, f.coordinator, scheduler)) as client:
        def collect(index, captured, completed):
            ticks = iter((captured, completed))
            token = str(index) * 32
            selected = f.coordinator.prepare(f.ap, f.backup, token)
            f.coordinator.provide(token, selected, 22, "fixture", "synthetic")
            with monkeypatch.context() as patch:
                patch.setattr(optical, "time_ns", lambda: next(ticks))
                result = client.post(path + "/collect", params=target | {"requested_launch_id": f.launch},
                                     headers=headers | {"x-netconsole-optical-request": token})
            assert result.status_code == 200 and result.json()["status"] == "observed", result.text

        collect(1, opened - 1, opened - 1)
        assert placement.replace_rail_placement(f.site, f.ap, second, f.ap, first, allow_period_schema=True)
        collect(2, opened, opened + 1)
        collect(3, moved - 1, moved + 1)
        placement_time = move_at
        assert placement.replace_rail_placement(f.site, f.ap, first, f.ap, second)
        collect(4, moved, moved + 2)
        placement_time = overlap_at
        assert placement.add_rail_placement(f.site, f.ap, first)
        collect(5, overlap, overlap + 1)

    f.coordinator.request_shutdown()
    assert f.coordinator.shutdown_drained
    reboot = admission_module.ProductRuntimeAdmission(f.runtime._selection, f.runtime._receipt, "c" * 32)
    budget = ResourceBudget()
    coordinator = ProductRuntimeOpticalCoordinator(reboot, "FIT_AP_OPTICAL", budget=budget,
        sample=lambda: ResourceSample(budget.disk_soft_bytes + 1))
    scope = target | {"requested_launch_id": reboot.launch_id, "from_ns": str(opened - 2), "before_ns": str(overlap + 2)}
    with open_catalog_collection_scheduler() as scheduler, TestClient(app_for(reboot.launch_id, coordinator, scheduler)) as client:
        static = f.site.directory / "static.sqlite3"
        before = static.read_bytes()
        page = client.get(path + "/local-history", params=scope, headers=headers)
        assert page.status_code == 200, page.text
        body = page.json()
        assert body["site_id"] == f.site.site_id and body["fit_ap_id"] == f.ap
        first_location = {"status": "LOCATED", "segment_id": first, "from_station_id": start, "to_station_id": middle}
        second_location = {"status": "LOCATED", "segment_id": second, "from_station_id": middle, "to_station_id": end}
        assert [(int(item["captured_at_ns"]), item["observation_location"]) for item in body["items"]] == [
            (opened - 1, {"status": "UNKNOWN"}), (opened, first_location),
            (moved - 1, first_location), (moved, second_location), (overlap, {"status": "AMBIGUOUS"}),
        ]
        assert int(body["items"][2]["completed_at_ns"]) > moved
        assert all(item["observations"][0]["rx_dbm"] == -7.55 for item in body["items"])
        assert static.read_bytes() == before

        # Keep the original Raw and receipt intact. Change only the test site's source-device binding.
        other = f.site.register_device("Unrelated FIT-AP", kind="fit_ap")
        row = body["items"][0]
        binding_scope = (int(row["source_id"]), int(row["generation_id"]))
        with closing(f.site._open("static", writable=True)) as db, db:
            assert db.execute("UPDATE source_device_bindings SET device_id=? WHERE source_id=? AND generation_id=? AND device_id=?",
                              (other, *binding_scope, f.ap)).rowcount == 1
        assert client.get(path + "/local-history", params=scope, headers=headers).status_code == 503


@pytest.mark.parametrize("profile_state", ["ready", "missing", "replaced"])
@pytest.mark.parametrize("damage", ["none", "raw_changed", "projection_changed"])
def test_imported_optical_proves_original_receipt_with_any_local_profile(ordinary, tmp_path, profile_state, damage):  # noqa: F811
    from test_v2_machine_transfer_optical_current_recovery import _native_optical_result

    from netconsole.application.rail_transit import v2_machine_transfer as transfer
    from netconsole.backend.v2_persistent_trackside_ap import (
        install_persistent_trackside_ap_route,
    )
    from netconsole.core.v2_integer_identity import SourceDeviceKey
    from netconsole.repositories import v2_integer_foundation as foundation

    f = ordinary
    sender_root = tmp_path / "_runs" / "peer-optical" / "sender"
    sender_root.mkdir(parents=True)
    sender = foundation.initialize_integer_site(sender_root, f.site.site_id)
    source = f.site.register_source("verified-optical-peer")
    generation = f.site.enroll_source_generation(source)
    for number in range(1, source):
        sender.register_source(f"sender-unused-{number}")
    assert sender.register_source("verified-optical-peer") == source
    assert sender.enroll_source_generation(source) == generation
    ac = sender.save_device("Peer AC", kind="ac", primary_address="192.0.2.133")
    ap = sender.save_device("Peer AP", kind="fit_ap", primary_address="192.0.2.134", backup_address="192.0.2.135")
    sender.enroll_fit_ap(ap, ac)
    sender.bind_source_device(SourceDeviceKey(source, generation, ac), ac)
    sender.bind_source_device(SourceDeviceKey(source, generation, ap), ap)
    _native_optical_result(sender, source, generation, ac, ap, ac, ap, 100)

    def read_pair(item):
        raw = sender.directory / "raw" / item.raw_locator
        return raw.read_bytes(), raw.with_suffix(".receipt").read_bytes()

    facts, raw, selected = transfer.capture_machine_return_facts(sender, source_id=source, generation_id=generation,
        exported_task_ids=[], read_raw_pair=read_pair, operations=frozenset({"FIT_AP_OPTICAL"}))
    assert len(selected) == 1
    package = tmp_path / "peer.zip"
    transfer.export_machine_return(package, site_id=f.site.site_id, source_id=source, generation_id=generation,
        base_revision=0, revision=1, resources=[
            {"op":"upsert","local_id":ac,"expected_revision":0,"name":"Peer AC","kind":"ac","org_id":None,
             "primary_address":"192.0.2.133","backup_address":None,"controller_local_id":None,"ports":[]},
            {"op":"upsert","local_id":ap,"expected_revision":0,"name":"Peer AP","kind":"fit_ap","org_id":None,
             "primary_address":"192.0.2.134","backup_address":"192.0.2.135","controller_local_id":ac,"ports":[]},
        ], facts=facts, raw=raw)
    result = transfer.import_machine_return(f.site, package, source_id=source, generation_id=generation,
        allowed_operations=frozenset({"FIT_AP_OPTICAL"}))
    device = dict(result.device_bindings)[ap]
    with closing(f.site._open("static")) as db:
        address = db.execute("SELECT address_id FROM management_addresses WHERE device_id=? AND role='BACKUP'", (device,)).fetchone()[0]
    if profile_state != "ready":
        f.profile_path.unlink()
    runtime = admission_module.ProductRuntimeAdmission(f.runtime._selection, f.runtime._receipt, "c" * 32)
    if profile_state == "replaced":
        runtime.register_local_source(f.ap, f.backup)
    budget = ResourceBudget()
    owner = ProductRuntimeOpticalCoordinator(runtime, "FIT_AP_OPTICAL", budget=budget,
        sample=lambda: ResourceSample(budget.disk_soft_bytes + 1))
    app = FastAPI()
    app.add_middleware(DesktopSessionMiddleware, token="b" * 32)
    view = _ReadOnlySite(f.site.directory, f.site.site_id, Event(), domains=("static",))
    with open_catalog_collection_scheduler() as scheduler:
        install_persistent_fit_ap_optical_route(app, view, runtime.launch_id, runtime_owner=owner, scheduler=scheduler)
        install_persistent_trackside_ap_route(app, view, runtime.launch_id, runtime=runtime)
        query = {"site_id":str(f.site.site_id),"requested_launch_id":runtime.launch_id}
        headers = {DESKTOP_SESSION_HEADER:"b" * 32}
        with TestClient(app) as client:
            response = client.get('/api/v2/integer/catalog/fit-ap-optical', params=query | {
                "fit_ap_id":str(device),"address_id":str(address)}, headers=headers)
            assert response.status_code == 200, response.text
            assert response.json()["items"][0]["rx_dbm"] == -7.55
            business = client.get('/api/v2/integer/catalog/trackside-ap', params=query, headers=headers)
            assert business.status_code == 200, business.text
            row = next(row for row in business.json()["items"] if row["fit_ap_id"] == device)
            assert row["ap_rx_power"] == -7.55, row
            _assert_export_power(client, query, headers, device, -7.55)
            if damage == "none":
                return
            if damage == "raw_changed":
                from netconsole.repositories.v2_persistent_collection_tasks import (
                    read_collection_history,
                )
                with runtime.hold_site() as (site, _, __):
                    item = read_collection_history(site, operation="FIT_AP_OPTICAL", device_id=device, address_id=address, after_observed_at_ns=0, limit=1)[0]
                peer_raw = f.site.directory / "raw" / item.raw_locator
                peer_raw.write_bytes(peer_raw.read_bytes().replace(b"-7.55", b"-1.11"))
            else:
                with closing(f.site._open("dynamic", writable=True)) as db, db:
                    db.execute("UPDATE fit_ap_optical_current SET rx_dbm=-1.11 WHERE fit_ap_id=?", (device,))
            rejected = client.get('/api/v2/integer/catalog/fit-ap-optical', params=query | {
                "fit_ap_id":str(device),"address_id":str(address)}, headers=headers)
            assert rejected.status_code == 503, rejected.text
            business = client.get('/api/v2/integer/catalog/trackside-ap', params=query, headers=headers)
            assert business.status_code == 200, business.text
            row = next(row for row in business.json()["items"] if row["fit_ap_id"] == device)
            assert row["ap_rx_power"] is None, row
            _assert_export_power(client, query, headers, device, None)


def _assert_export_power(client, query, headers, ap, expected):
    response = client.get("/api/v2/integer/catalog/trackside-ap/export", params={
        k: v for k, v in query.items() if k in {"site_id", "requested_launch_id"}
    } | {"mode": "selected", "selected_ids": str(ap)}, headers=headers)
    assert response.status_code == 200, response.text
    workbook = load_workbook(BytesIO(response.content))
    try:
        business = workbook.worksheets[0]
        assert business.max_row == 2
        columns = [cell.column for cell in business[1] if cell.value == "AP侧收光光衰"]
        assert len(columns) == 1
        assert business.cell(2, columns[0]).value == expected
    finally:
        workbook.close()


@pytest.mark.parametrize("entrypoint", ["direct", "trackside", "export"])
def test_optical_current_receipt_amid_failed_attempts(ordinary, entrypoint):  # noqa: F811
    from netconsole.backend.v2_persistent_trackside_ap import install_persistent_trackside_ap_route
    from netconsole.repositories.v2_persistent_collection_tasks import (
        admit_collection_task, finish_collection_task, read_collection_history_task,
    )

    f = ordinary
    token = "b" * 32
    selected = f.coordinator.prepare(f.ap, f.backup, token)
    f.coordinator.provide(token, selected, 22, "fixture", "synthetic")
    app = FastAPI()
    app.add_middleware(DesktopSessionMiddleware, token=token)
    view = _ReadOnlySite(f.site.directory, f.site.site_id, Event(), domains=("static",))
    path = "/api/v2/integer/catalog/fit-ap-optical"
    query = {"site_id": str(f.site.site_id), "requested_launch_id": f.launch}
    target = query | {"fit_ap_id": str(f.ap), "address_id": str(f.backup)}
    headers = {DESKTOP_SESSION_HEADER: token}
    with open_catalog_collection_scheduler() as scheduler:
        install_persistent_fit_ap_optical_route(app, view, f.launch, runtime_owner=f.coordinator, scheduler=scheduler)
        install_persistent_trackside_ap_route(app, view, f.launch, runtime=f.runtime)
        with TestClient(app) as client:
            observed = client.post(path + "/collect", params=target, headers=headers | {"x-netconsole-optical-request": token})
            assert observed.status_code == 200 and observed.json()["status"] == "observed", observed.text
            before = client.get(path, params=target, headers=headers)
            assert before.status_code == 200, before.text
            current = before.json()
            observation, = current["items"]
            assert observation["rx_dbm"] == -7.55
            with f.runtime.hold_site() as (site, _, __):
                proof = read_collection_history_task(site, int(observed.json()["task_id"]))
                since = proof.observed_at_ns
                if entrypoint != "direct":
                    # Trackside displays only results from a latest successful
                    # terminal outcome. Intervening attempts must not hide its proof.
                    since = int(observation["observed_at_ns"])
                    assert since + 33 < proof.observed_at_ns
                for elapsed in range(1, 34):
                    attempted_at = since + elapsed
                    attempt = admit_collection_task(site, operation="FIT_AP_OPTICAL", session_id=None,
                        source_id=proof.source_id, generation_id=proof.generation_id, device_id=f.ap,
                        address_id=f.backup, role=proof.role, admitted_at_ns=attempted_at)
                    finish_collection_task(site, attempt, outcome="FAILED", error_code="READ_TIMEOUT",
                        observed_at_ns=attempted_at)
            if entrypoint == "direct":
                response = client.get(path, params=target, headers=headers)
                assert response.status_code == 200, response.text
                assert response.json() == current
                # A second index row claiming the same receipt is ambiguous,
                # even after an otherwise verified terminal observation.
                with closing(f.site._open("history", writable=True)) as db, db:
                    db.execute("UPDATE collection_history_index SET raw_receipt_sha256=? WHERE task_id=?",
                               (proof.raw_receipt_sha256, attempt.task_id))
                assert client.get(path, params=target, headers=headers).status_code == 503
            elif entrypoint == "trackside":
                response = client.get("/api/v2/integer/catalog/trackside-ap", params=query, headers=headers)
                assert response.status_code == 200, response.text
                row = next(row for row in response.json()["items"] if row["fit_ap_id"] == f.ap)
                assert (row["ap_optical_state"], row["ap_rx_power"]) == ("observed", -7.55)
                assert row["ap_optical_observed_at_ns"] == observation["observed_at_ns"]
            else:
                _assert_export_power(client, query, headers, f.ap, -7.55)
