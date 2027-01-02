"""The mature engineering operation uses the ordinary native Static writer."""
from contextlib import closing
from hashlib import sha256
import json

import pytest
from fastapi.testclient import TestClient

from netconsole.application.rail_transit.v2_static_catalog_import import _snapshot_preview
from netconsole.application.rail_transit.v2_static_catalog_upgrade import apply_static_upgrade, create_static_upgrade
from netconsole.backend import v2_persistent_catalog as catalog
from netconsole.core.v2_static_snapshot_validation import preflight_static_snapshot
from netconsole.repositories import v2_history_location_devices, v2_integer_foundation, v2_persistent_rail_placement
from netconsole.repositories.v2_integer_foundation import initialize_integer_site_from_snapshot
from netconsole.repositories.v2_persistent_collector_source import _validate
from netconsole.repositories.v2_static_catalog_export import export_static_catalog
from netconsole.repositories.v2_static_resource_pack import UnsupportedStaticMetadataTransfer, _resource_rows
from test_v2_runtime_metadata_write import admitted  # noqa: F401,F811


@pytest.mark.parametrize("operation", ("manual", "tsv"))
@pytest.mark.parametrize("budget", ("rows", "bytes"))
def test_rail_placement_capacity_rejects_before_static_commit(admitted, monkeypatch, operation, budget):
    owner = admitted.owner
    with owner.metadata_writer().open(runtime=owner) as session:
        start = session.mutate(lambda site: site.register_organization("A", "station", admitted.line))
        end = session.mutate(lambda site: site.register_organization("B", "station", admitted.line))
        ap = session.mutate(lambda site: site.save_device("AP1", kind="fit_ap", org_id=start))
        session.mutate(lambda site: site.save_device("AP2", kind="fit_ap", org_id=start))
        segment = session.mutate(lambda site: site.register_rail_segment(start, end, "UP"))
    timestamp = "2026-12-29T05:00:00.123Z"
    monkeypatch.setattr(v2_persistent_rail_placement, "_assignment_timestamp", lambda: timestamp)
    before_receipt = owner.static_receipt
    before_snapshot = admitted.site._export_complete_static_snapshot()
    before = {file: file.read_bytes() for file in (
        admitted.site.directory / "static.sqlite3", admitted.marker, admitted.receipt_path,
    )}
    one_placement = json.loads(before_snapshot)
    one_placement["schema"] = 16
    one_placement["records"]["fit_ap_segments"] = [{"fit_ap_id": ap, "segment_id": segment}]
    one_placement["records"]["fit_ap_segment_assignment_periods"] = [{
        "period_id": 1, "fit_ap_id": ap, "segment_id": segment,
        "effective_from": timestamp, "effective_until": None,
    }]
    if budget == "rows":
        limit_name = "_STATIC_EXPORT_LIMIT"
        one_placement_size = sum(map(len, one_placement["records"].values()))
    else:
        limit_name = "_STATIC_EXPORT_BYTES"
        one_placement_size = len(json.dumps(
            one_placement, sort_keys=True, ensure_ascii=False, separators=(",", ":"),
        ).encode())

    headers = {"x-netconsole-session": "a" * 32}
    scope = {"site_id": "8", "requested_launch_id": owner.launch_id}
    path = "/api/v2/integer/catalog/rail-placement"
    pair = {"device_id": str(ap), "segment_id": str(segment)}
    tsv = "AP名称\tAP组织\tAC名称\t起点站\t终点站\t方向\nAP1\tA\t\tA\tB\tUP"

    with catalog.open_v2_persistent_catalog(
        owner.enrollment, session_token="a" * 32, launch_id=owner.launch_id,
        runtime_admission=owner, live_static_enrollment=owner.live_static_enrollment,
    ) as app, TestClient(app) as client:
        def import_placements(text):
            preview = client.post(f"{path}/import/preview", params=scope, headers=headers, json={"text": text})
            assert preview.status_code == 200, preview.text
            digest = preview.json()["preview_digest"]
            assert digest is not None, preview.text
            return client.post(f"{path}/import", params=scope, headers=headers,
                               json={"text": text, "preview_digest": digest})

        with monkeypatch.context() as limits:
            limits.setattr(v2_integer_foundation, limit_name, one_placement_size - (operation == "manual"))
            failure = (client.put(path, params=scope, headers=headers, json=pair) if operation == "manual"
                       else import_placements(tsv + "\nAP2\tA\t\tA\tB\tUP"))
            assert failure.status_code == 409, failure.text
            assert failure.json()["detail"]["code"] == "STATIC_SNAPSHOT_CAPACITY_EXCEEDED"
            assert failure.headers["cache-control"] == "no-store"
            assert all(file.read_bytes() == raw for file, raw in before.items())
            assert owner.static_receipt == before_receipt
            with owner.hold_site() as (site, _, _), closing(site._open("static")) as db:
                assert db.execute("SELECT * FROM fit_ap_segments").fetchall() == []
                assert not v2_integer_foundation.fit_ap_segment_period_schema_present(db)
            assert client.get(path, params=scope, headers=headers).json()["placements"] == []
            assert admitted.admission().static_receipt == before_receipt
            limits.setattr(v2_integer_foundation, limit_name, one_placement_size)
            saved = (client.put(path, params=scope, headers=headers, json=pair) if operation == "manual"
                     else import_placements(tsv))
            assert saved.status_code == 200, saved.text

    restarted = admitted.admission()
    assert restarted.static_receipt.static_snapshot_sha256 != before_receipt.static_snapshot_sha256
    with restarted.hold_site() as (site, _, _), closing(site._open("static")) as db:
        assert db.execute("SELECT * FROM fit_ap_segments").fetchall() == [(ap, segment)]
        assert db.execute("""SELECT fit_ap_id, segment_id, effective_from, effective_until
                             FROM fit_ap_segment_assignment_periods""").fetchall() == [(ap, segment, timestamp, None)]


@pytest.mark.parametrize("operation", ("register", "change_direction"))
def test_rail_segment_snapshot_capacity_rejects_before_commit(admitted, monkeypatch, operation):
    owner = admitted.owner
    with owner.metadata_writer().open(runtime=owner) as session:
        start = session.mutate(lambda site: site.register_organization("A", "station", admitted.line))
        end = session.mutate(lambda site: site.register_organization("B", "station", admitted.line))
        segment = (session.mutate(lambda site: site.register_rail_segment(start, end, "UP"))
                   if operation == "change_direction" else None)
    before_snapshot = admitted.site._export_complete_static_snapshot()
    before_receipt = owner.static_receipt
    before = {path: path.read_bytes() for path in (
        admitted.site.directory / "static.sqlite3", admitted.marker, admitted.receipt_path,
    )}
    headers = {"x-netconsole-session": "a" * 32}
    scope = {"site_id": "8", "requested_launch_id": owner.launch_id}
    placement_path = "/api/v2/integer/catalog/rail-placement"
    with catalog.open_v2_persistent_catalog(
        owner.enrollment, session_token="a" * 32, launch_id=owner.launch_id,
        runtime_admission=owner, live_static_enrollment=owner.live_static_enrollment,
    ) as app, TestClient(app) as client:
        def save_segment():
            if segment is None:
                return client.post(f"{placement_path}/segments", params=scope, headers=headers, json={
                    "from_org_id": str(start), "to_org_id": str(end), "direction": "DOWN",
                })
            return client.put(f"{placement_path}/segments/{segment}", params=scope, headers=headers,
                              json={"expected_direction": "UP", "direction": "DOWN"})

        with monkeypatch.context() as limits:
            limits.setattr(v2_integer_foundation, "_STATIC_EXPORT_BYTES", len(before_snapshot))
            rejected = save_segment()
            assert rejected.status_code == 409, rejected.text
            assert json.loads(admitted.marker.read_bytes())["state"] == "READY", rejected.text
            assert rejected.json()["detail"]["code"] == "STATIC_SNAPSHOT_CAPACITY_EXCEEDED"
            assert rejected.headers["cache-control"] == "no-store"
            assert all(path.read_bytes() == raw for path, raw in before.items())
            assert owner.static_receipt == before_receipt
            assert admitted.admission().static_receipt == before_receipt

        saved = save_segment()
        assert saved.status_code == 200, saved.text
        saved_id = saved.json()["segment_id"]
        if segment is not None:
            assert saved_id == segment

    reopened = admitted.admission()
    assert reopened.static_receipt.static_snapshot_sha256 != before_receipt.static_snapshot_sha256
    with reopened.hold_site() as (site, _, __):
        snapshot = json.loads(export_static_catalog(site, site_id=site.site_id))
    assert snapshot["records"]["rail_segments"] == [
        {"segment_id": saved_id, "from_org_id": start, "to_org_id": end, "direction": "DOWN"},
    ]


def test_rail_placement_explicit_registered_segment_and_cold_read(admitted):
    owner=admitted.owner
    with owner.metadata_writer().open(runtime=owner) as session:
        start=session.mutate(lambda s:s.register_organization("A","station",admitted.line))
        end=session.mutate(lambda s:s.register_organization("B","station",admitted.line))
        ap=session.mutate(lambda s:s.save_device("AP1",kind="fit_ap",org_id=start,primary_address="192.0.2.31",backup_address="192.0.2.32"))
        child=session.mutate(lambda s:s.register_organization("机房","other",start))
        switch=session.mutate(lambda s:s.save_device("SW-A",kind="switch",org_id=child,primary_address="192.0.2.33"))
        unplaced=session.mutate(lambda s:s.save_device("AP2",kind="fit_ap",org_id=end,primary_address="192.0.2.34"))
        other=session.mutate(lambda s:s.save_device("SW-B",kind="switch",org_id=end,primary_address="192.0.2.35"))
    headers={"x-netconsole-session":"a"*32}
    path="/api/v2/integer/catalog/rail-placement"
    scope={"site_id":"8","requested_launch_id":owner.launch_id}
    untouched={p:p.read_bytes() for p in admitted.site.directory.glob("*.sqlite3") if p.name!="static.sqlite3"}
    with catalog.open_v2_persistent_catalog(owner.enrollment,session_token="a"*32,launch_id=owner.launch_id,
        runtime_admission=owner,live_static_enrollment=owner.live_static_enrollment) as app,TestClient(app) as client:
        assert client.get(path,params=scope).status_code==401
        data=client.get(path,params=scope,headers=headers).json()
        assert data["placements"]==[]
        assert data["segments"]==[]
        segment_values={"from_org_id":str(start),"to_org_id":str(end),"direction":"UP"}
        assert client.post(path+"/segments",params=scope,headers=headers,json=segment_values|{"to_org_id":str(start)}).status_code==400
        assert client.post(path+"/segments",params=scope,headers=headers,json=segment_values|{"to_org_id":str(admitted.line)}).status_code==400
        assert client.post(path+"/segments",params=scope,headers=headers,json=segment_values|{"direction":"\n"}).status_code==400
        registration=client.post(path+"/segments",params=scope,headers=headers,json=segment_values)
        assert registration.status_code==200,registration.text
        segment=registration.json()["segment_id"]
        assert registration.json()["segments"]==[{"segment_id":segment,"from_org_id":start,"to_org_id":end,"direction":"UP"}]
        assert client.post(path+"/segments",params=scope,headers=headers,json=segment_values|{"direction":"上行"}).status_code==400
        values={"device_id":str(ap),"segment_id":str(segment)}
        assert client.put(path,params=scope|{"requested_launch_id":"b"*32},headers=headers,json=values).status_code==409
        assert client.put(path,params=scope,headers=headers,json=values|{"device_id":str(admitted.device)}).status_code==400
        assert client.put(path,params=scope,headers=headers,json=values|{"segment_id":"999"}).status_code==400
        result=client.put(path,params=scope,headers=headers,json=values)
        assert result.status_code==200,result.text
        assert result.json()["created"] is True
        assert result.json()["placements"]==[{"device_id":ap,"segment_id":segment}]
    restarted=admitted.admission()
    with catalog.open_v2_persistent_catalog(restarted.enrollment,session_token="a"*32,launch_id=restarted.launch_id,
        runtime_admission=restarted,live_static_enrollment=restarted.live_static_enrollment) as app,TestClient(app) as client:
        assert client.get(path,params=scope,headers=headers).json()["placements"]==[{"device_id":ap,"segment_id":segment}]
        choices="/api/v2/integer/history-index/locations"
        devices="/api/v2/integer/history-index/location-devices"
        assert client.get(choices,params=scope).status_code==401
        assert client.get(choices,params=scope|{"site_id":"999"},headers=headers).status_code==409
        selected=client.get(choices,params=scope,headers=headers)
        assert selected.status_code==200,selected.text
        assert selected.json()["evidence"]=="CURRENT_REGISTERED_ENGINEERING_ONLY"
        assert selected.json()["segments"]==[{"segment_id":segment,"from_org_id":start,"to_org_id":end,"direction":"UP"}]
        station=scope|{"kind":"STATION","location_id":str(start),"limit":1}
        page=client.get(devices,params=station,headers=headers)
        assert page.status_code==200,page.text
        assert [row["device_id"] for row in page.json()["items"]]==[ap]
        assert page.json()["has_more"] is True and page.json()["next_cursor"]==ap
        next_page=client.get(devices,params=station|{"after_id":str(ap)},headers=headers)
        assert next_page.status_code==200 and [row["device_id"] for row in next_page.json()["items"]]==[switch]
        assert not next_page.json()["has_more"]
        assert client.get(devices,params=station|{"after_id":str(unplaced)},headers=headers).status_code==400
        assert client.get(devices,params=station|{"name":"SW"},headers=headers).json()["items"][0]["device_id"]==switch
        interval=client.get(devices,params=scope|{"kind":"SEGMENT","location_id":str(segment)},headers=headers)
        assert interval.status_code==200,interval.text
        assert [row["device_id"] for row in interval.json()["items"]]==[ap]
        assert all(row["device_id"] not in {unplaced,other,switch} for row in interval.json()["items"])
        assert client.get(devices,params=scope|{"kind":"STATION","location_id":str(admitted.line)},headers=headers).status_code==403
        addresses="/api/v2/integer/history-index/location-addresses"
        assert client.get(addresses,params=station).status_code==401
        first=client.get(addresses,params=station,headers=headers)
        assert first.status_code==200,first.text
        row=first.json()["items"][0]
        assert (row["device_id"],row["role"],row["address"])==(ap,"PRIMARY","192.0.2.31")
        assert first.json()["has_more"] and first.json()["next_cursor"]==row["address_id"]
        next=client.get(addresses,params=station|{"after_id":str(row["address_id"])},headers=headers).json()
        assert [(r["device_id"],r["role"],r["address"]) for r in next["items"]]==[(ap,"BACKUP","192.0.2.32")]
        station_all=client.get(addresses,params=station|{"limit":32},headers=headers).json()
        assert [r["device_id"] for r in station_all["items"]]==[ap,ap,switch]
        backup=client.get(addresses,params=station|{"role":"BACKUP"},headers=headers).json()
        assert backup["role"]=="BACKUP" and len(backup["items"])==1 and backup["items"][0]["address"]=="192.0.2.32"
        assert client.get(addresses,params=station|{"role":"BACKUP","after_id":str(row["address_id"])},headers=headers).status_code==400
        interval_params=scope|{"kind":"SEGMENT","location_id":str(segment)}
        interval_addresses=client.get(addresses,params=interval_params,headers=headers).json()
        assert [(r["device_id"],r["address"]) for r in interval_addresses["items"]]==[(ap,"192.0.2.31"),(ap,"192.0.2.32")]
        assert client.get(addresses,params=interval_params|{"after_id":str(station_all["items"][-1]["address_id"])},headers=headers).status_code==400
        assert client.get(addresses,params=station|{"site_id":"999"},headers=headers).status_code==409
        assert client.get(addresses,params=station|{"role":"BOTH"},headers=headers).status_code==400


    assert all(p.read_bytes()==old for p,old in untouched.items())


def test_history_location_preserves_and_marks_closed_addresses_after_device_move(admitted):
    owner = admitted.owner
    with owner.metadata_writer().open(runtime=owner) as session:
        original_station = session.mutate(lambda site: site.register_organization(
            "Original", "station", admitted.line))
        destination = session.mutate(lambda site: site.register_organization(
            "Destination", "station", admitted.line))
        session.mutate(lambda site: site.save_device(
            "before", kind="switch", org_id=original_station, device_id=admitted.device))

    device_id = admitted.device
    token = "a" * 32
    headers = {"x-netconsole-session": token}
    scope = {"site_id": "8", "requested_launch_id": owner.launch_id}
    address_path = "/api/v2/integer/history-index/location-addresses"
    station_scope = scope | {"kind": "STATION", "location_id": str(original_station)}
    device_path = f"/api/v2/integer/catalog/devices/{device_id}"
    nonstatic = {path: path.read_bytes() for path in admitted.site.directory.glob("*.sqlite3")
                 if path.name != "static.sqlite3"}
    with catalog.open_v2_persistent_catalog(
        owner.enrollment, session_token=token, launch_id=owner.launch_id,
        runtime_admission=owner, live_static_enrollment=owner.live_static_enrollment,
    ) as app, TestClient(app) as client:
        before = client.get(address_path, params=station_scope, headers=headers)
        assert before.status_code == 200, before.text
        old_address, = before.json()["items"]
        assert old_address["device_id"] == device_id
        changed = client.post(device_path + "/change-primary-address", params=scope, headers=headers, json={
            "expected_primary_address_id": str(old_address["address_id"]),
            "expected_primary_address": "192.0.2.1",
            "replacement_primary_address": "192.0.2.22",
        })
        assert changed.status_code == 200, changed.text
        new_id = changed.json()["address_id"]
        moved = client.post("/api/v2/integer/catalog/devices/batch-organization", params=scope, headers=headers, json={
            "targets": [{"device_id": str(device_id), "name": "before", "kind": "switch",
                         "org_id": str(original_station), "primary_address": "192.0.2.22", "backup_address": None}],
            "destination": {"org_id": str(destination), "name": "Destination", "kind": "station",
                            "parent_org_id": str(admitted.line)},
        })
        assert moved.status_code == 200, moved.text
        assert moved.json()["changed_ids"] == [device_id]

    restarted = admitted.admission()
    with catalog.open_v2_persistent_catalog(
        restarted.enrollment, session_token=token, launch_id=restarted.launch_id,
        runtime_admission=restarted, live_static_enrollment=restarted.live_static_enrollment,
    ) as app, TestClient(app) as client:
        station_scope["requested_launch_id"] = restarted.launch_id
        original = client.get(address_path, params=station_scope, headers=headers)
        assert original.status_code == 200 and original.json()["items"] == []
        current_scope = station_scope | {"location_id": str(destination), "role": "PRIMARY", "limit": 1}
        first = client.get(address_path, params=current_scope, headers=headers)
        assert first.status_code == 200, first.text
        assert first.json()["items"] == [old_address | {"address_closed": True}]
        assert first.json()["next_cursor"] == old_address["address_id"]
        second = client.get(address_path, params=current_scope | {"after_id": str(old_address["address_id"])},
                            headers=headers)
        assert second.status_code == 200, second.text
        assert second.json()["items"] == [old_address | {
            "address_id": new_id, "address": "192.0.2.22", "address_closed": False,
        }]
        assert second.json()["next_cursor"] is None
        history_scope = scope | {"requested_launch_id": restarted.launch_id}
        history = client.get(device_path + "/management-address-history", params=history_scope, headers=headers)
        assert history.status_code == 200, history.text
        closed, = history.json()["items"]
        assert (closed["address_id"], closed["role"], closed["address"]) == (
            old_address["address_id"], "PRIMARY", "192.0.2.1",
        )
        assert int(closed["closed_at_ns"]) > 0
    assert old_address["address_closed"] is False
    assert all(path.read_bytes() == data for path, data in nonstatic.items())


def test_retired_stations_do_not_consume_active_location_capacity(admitted, monkeypatch):
    monkeypatch.setattr(v2_history_location_devices, "_MAX_CHOICES", 2)
    monkeypatch.setattr(v2_persistent_rail_placement, "_MAX", 2)
    owner = admitted.owner
    with owner.metadata_writer().open(runtime=owner) as session:
        retired = session.mutate(lambda site: site.register_organization("Retired", "station", admitted.line))
        session.mutate(lambda site: site.retire_unused_organization(
            retired, expected_name="Retired", expected_kind="station", expected_parent_id=admitted.line,
        ), organization_retirement=True)
        start = session.mutate(lambda site: site.register_organization("A", "station", admitted.line))
        end = session.mutate(lambda site: site.register_organization("B", "station", admitted.line))
        ap = session.mutate(lambda site: site.save_device(
            "AP1", kind="fit_ap", org_id=start, primary_address="192.0.2.31",
        ))

    headers = {"x-netconsole-session": "a" * 32}
    scope = {"site_id": "8", "requested_launch_id": owner.launch_id}
    placement = "/api/v2/integer/catalog/rail-placement"
    locations = "/api/v2/integer/history-index/locations"
    devices = "/api/v2/integer/history-index/location-devices"
    nonstatic = {file: file.read_bytes() for file in admitted.site.directory.glob("*.sqlite3")
                 if file.name != "static.sqlite3"}
    pair = {"from_org_id": str(start), "to_org_id": str(end), "direction": "UP"}
    with catalog.open_v2_persistent_catalog(
        owner.enrollment, session_token="a" * 32, launch_id=owner.launch_id,
        runtime_admission=owner, live_static_enrollment=owner.live_static_enrollment,
    ) as app, TestClient(app) as client:
        engineering = client.get(placement, params=scope, headers=headers)
        history = client.get(locations, params=scope, headers=headers)
        retired_pair = client.post(f"{placement}/segments", params=scope, headers=headers,
                                   json=pair | {"from_org_id": str(retired)})
        registered = client.post(f"{placement}/segments", params=scope, headers=headers, json=pair)
        assert (engineering.status_code, history.status_code, retired_pair.status_code, registered.status_code) == (
            200, 200, 400, 200,
        )
        active = [{"org_id": start, "name": "A"}, {"org_id": end, "name": "B"}]
        assert engineering.json()["stations"] == history.json()["stations"] == active

        segment = registered.json()["segment_id"]
        linked = client.put(placement, params=scope, headers=headers,
                            json={"device_id": str(ap), "segment_id": str(segment)})
        assert linked.status_code == 200, linked.text
        interval = client.get(devices, params=scope | {"kind": "SEGMENT", "location_id": str(segment)}, headers=headers)
        assert interval.status_code == 200, interval.text
        assert [item["device_id"] for item in interval.json()["items"]] == [ap]

        with owner.metadata_writer().open(runtime=owner) as session:
            extra = session.mutate(lambda site: site.register_organization("C", "station", admitted.line))
        assert client.get(placement, params=scope, headers=headers).status_code == 503
        assert client.get(locations, params=scope, headers=headers).status_code == 503
        too_many = client.post(f"{placement}/segments", params=scope, headers=headers,
                               json=pair | {"to_org_id": str(extra)})
        assert too_many.status_code == 400

    restarted = admitted.admission()
    with restarted.hold_site() as (site, _, __), closing(site._open("static")) as db:
        assert db.execute("SELECT name FROM organizations WHERE org_id=?", (retired,)).fetchone() == ("Retired",)
        assert db.execute("SELECT org_id FROM organization_retirements").fetchall() == [(retired,)]
        assert db.execute("SELECT fit_ap_id,segment_id FROM fit_ap_segments").fetchall() == [(ap, segment)]
        assert db.execute("SELECT from_org_id,to_org_id FROM rail_segments").fetchall() == [(start, end)]
    assert all(file.read_bytes() == before for file, before in nonstatic.items())


def test_rail_placement_replace_and_remove_exact_references(admitted):
    owner=admitted.owner
    with owner.metadata_writer().open(runtime=owner) as session:
        start=session.mutate(lambda s:s.register_organization("A","station",admitted.line))
        end=session.mutate(lambda s:s.register_organization("B","station",admitted.line))
        ap=session.mutate(lambda s:s.save_device("AP1",kind="fit_ap",org_id=start,primary_address="192.0.2.31"))
        other_ap=session.mutate(lambda s:s.save_device("AP2",kind="fit_ap",org_id=end,primary_address="192.0.2.32"))
        segment=session.mutate(lambda s:s.register_rail_segment(start,end,"UP"))
        other_segment=session.mutate(lambda s:s.register_rail_segment(end,start,"DOWN"))
    headers={"x-netconsole-session":"a"*32}
    path="/api/v2/integer/catalog/rail-placement"
    scope={"site_id":"8","requested_launch_id":owner.launch_id}
    with catalog.open_v2_persistent_catalog(owner.enrollment,session_token="a"*32,launch_id=owner.launch_id,
        runtime_admission=owner,live_static_enrollment=owner.live_static_enrollment) as app,TestClient(app) as client:
        first={"device_id":str(ap),"segment_id":str(segment)}
        assert client.put(path,params=scope,headers=headers,json=first).status_code==200
        replacement={"device_id":str(ap),"expected_segment_id":str(segment),
                     "replacement_device_id":str(other_ap),"replacement_segment_id":str(other_segment)}
        moved=client.patch(path,params=scope,headers=headers,json=replacement)
        assert moved.status_code==200,moved.text
        assert moved.json()["placements"]==[{"device_id":other_ap,"segment_id":other_segment}]
        assert client.patch(path,params=scope,headers=headers,json=replacement).status_code==409
        assert client.delete(path,params=scope|{"device_id":str(other_ap),"segment_id":str(other_segment)},headers=headers).status_code==200
        assert client.delete(path,params=scope|{"device_id":str(other_ap),"segment_id":str(other_segment)},headers=headers).json()["removed"] is False
        current=client.get(path,params=scope,headers=headers).json()
        assert current["placements"]==[]
        assert [row["device_id"] for row in current["aps"]]==[ap,other_ap]
        assert [row["segment_id"] for row in current["segments"]]==[segment,other_segment]


def test_rail_placement_effective_periods_follow_confirmed_changes_only(admitted, monkeypatch):
    owner = admitted.owner
    with owner.metadata_writer().open(runtime=owner) as session:
        start = session.mutate(lambda site: site.register_organization("A", "station", admitted.line))
        end = session.mutate(lambda site: site.register_organization("B", "station", admitted.line))
        ap = session.mutate(lambda site: site.save_device(
            "AP1", kind="fit_ap", org_id=start, primary_address="192.0.2.31"))
        segment_up = session.mutate(lambda site: site.register_rail_segment(start, end, "UP"))
        segment_down = session.mutate(lambda site: site.register_rail_segment(end, start, "DOWN"))
        session.mutate(lambda site: site.assign_fit_ap_segment(ap, segment_up))

    first = "2026-12-29T05:00:00.000Z"
    changed = "2026-12-29T05:00:00.001Z"
    rolled_back = "2026-12-29T05:00:00.002Z"
    down_removed = "2026-12-29T05:00:00.003Z"
    removed = "2026-12-29T05:00:00.004Z"
    timestamp = first
    monkeypatch.setattr(v2_persistent_rail_placement, "_assignment_timestamp", lambda: timestamp)
    assignments_at = v2_persistent_rail_placement.read_fit_ap_segment_assignments_at
    headers = {"x-netconsole-session": "a" * 32}
    path = "/api/v2/integer/catalog/rail-placement"
    scope = {"site_id": "8", "requested_launch_id": owner.launch_id}
    up = {"device_id": str(ap), "segment_id": str(segment_up)}
    down = {"device_id": str(ap), "segment_id": str(segment_down)}
    move = {"device_id": str(ap), "expected_segment_id": str(segment_up),
            "replacement_device_id": str(ap), "replacement_segment_id": str(segment_down)}
    original_static = (admitted.site.directory / "static.sqlite3").read_bytes()
    with owner.hold_site() as (site, _, _):
        assert assignments_at(site, fit_ap_id=ap, at=first) == ()
    with catalog.open_v2_persistent_catalog(
        owner.enrollment, session_token="a" * 32, launch_id=owner.launch_id,
        runtime_admission=owner, live_static_enrollment=owner.live_static_enrollment,
    ) as app, TestClient(app) as client:
        assert client.put(path, params=scope, headers=headers, json=up).json()["created"] is False
        assert not list(admitted.control.glob("fit-ap-segment-periods-before-*"))
        assert client.patch(path, params=scope, headers=headers, json=move).status_code == 200
        assert client.delete(path, params=scope | down, headers=headers).status_code == 409
        assert client.get(path, params=scope, headers=headers).json()["placements"] == [
            {"device_id": ap, "segment_id": segment_down},
        ]
        assert client.put(path, params=scope, headers=headers, json=down).json()["created"] is False
        timestamp = changed
        reversed_move = move | {"expected_segment_id": str(segment_down), "replacement_segment_id": str(segment_up)}
        assert client.patch(path, params=scope, headers=headers, json=reversed_move).status_code == 200
        with owner.hold_site() as (site, _, _):
            assert assignments_at(site, fit_ap_id=ap, at=changed) == ((segment_up, start, end),)
        assert client.put(path, params=scope, headers=headers, json=down).json()["created"] is True
        timestamp = down_removed
        assert client.delete(path, params=scope | down, headers=headers).json()["removed"] is True
        timestamp = rolled_back
        assert client.patch(path, params=scope, headers=headers, json=move).status_code == 409
        assert client.get(path, params=scope, headers=headers).json()["placements"] == [
            {"device_id": ap, "segment_id": segment_up},
        ]
        timestamp = removed
        assert client.delete(path, params=scope | up, headers=headers).json()["removed"] is True
        assert client.delete(path, params=scope | up, headers=headers).json()["removed"] is False

    restarted = admitted.admission()
    with restarted.hold_site() as (site, _, _), closing(site._open("static")) as db:
        assert db.execute("SELECT fit_ap_id,segment_id FROM fit_ap_segments").fetchall() == []
        assert db.execute("""SELECT fit_ap_id,segment_id,effective_from,effective_until
                          FROM fit_ap_segment_assignment_periods ORDER BY period_id""").fetchall() == [
            (ap, segment_down, first, changed),
            (ap, segment_up, changed, removed),
            (ap, segment_down, changed, down_removed),
        ]
        assert assignments_at(site, fit_ap_id=ap, at="2026-12-29T04:59:59.999Z") == ()
        assert assignments_at(site, fit_ap_id=ap, at="2026-12-29T13:00:00+08:00") == ((segment_down, end, start),)
        assert assignments_at(site, fit_ap_id=ap, at=changed) == ((segment_up, start, end), (segment_down, end, start))
        assert assignments_at(site, fit_ap_id=ap, at=down_removed) == ((segment_up, start, end),)
        assert assignments_at(site, fit_ap_id=ap, at=removed) == ()
        snapshot = export_static_catalog(site, site_id=8)
    assert sha256(snapshot).hexdigest() == restarted.static_receipt.static_snapshot_sha256
    parsed = preflight_static_snapshot(snapshot, expected_site_id=8)
    preview = _snapshot_preview(snapshot, parsed, "placement.json")
    assert preview.snapshot_schema == 16 and preview.fit_ap_segment_assignment_periods == 3
    with pytest.raises(UnsupportedStaticMetadataTransfer, match="FIT-AP segment periods"):
        _resource_rows(snapshot, site_id=8)

    def canonical(value):
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()

    for invalid, message in (
        ({"effective_from": first}, "overlap"),
        ({"effective_from": "2026-12-29T05:00:00.001+00:00"}, "canonical UTC"),
        ({"effective_from": down_removed}, "non-empty"),
        ({"effective_until": None}, "current placement"),
        ({"segment_id": 999}, "known segment"),
    ):
        malformed = json.loads(snapshot)
        malformed["records"]["fit_ap_segment_assignment_periods"][-1].update(invalid)
        with pytest.raises(ValueError, match=message):
            preflight_static_snapshot(canonical(malformed), expected_site_id=8)
    modified = json.loads(snapshot)
    modified["records"]["fit_ap_segment_assignment_periods"].pop()
    with pytest.raises(ValueError, match="cannot change FIT-AP segment periods"):
        create_static_upgrade(snapshot, canonical(modified), site_id=8)

    restore_root = admitted.root.parent / "placement-period-restore"
    restore_root.mkdir()
    restored = initialize_integer_site_from_snapshot(restore_root, 8, snapshot)
    with closing(restored._open("static")) as db:
        _validate(db, 8, "static")
        assert db.execute("SELECT count(*) FROM fit_ap_segment_assignment_periods").fetchone() == (3,)
    renamed = json.loads(snapshot)
    renamed["records"]["devices"][-1]["name"] = "AP1-checked"
    upgrade = create_static_upgrade(snapshot, canonical(renamed), site_id=8)
    assert apply_static_upgrade(restored, upgrade, expected_base=sha256(snapshot).hexdigest()) == {"device_renames": 1}
    backup, = admitted.control.glob("fit-ap-segment-periods-before-*.sqlite3")
    assert backup.read_bytes() == original_static


@pytest.mark.parametrize("operation", ["replace", "remove"])
def test_stale_rail_placement_edit_preserves_retired_ap_history_scope(admitted, operation):
    owner = admitted.owner
    with owner.metadata_writer().open(runtime=owner) as session:
        start = session.mutate(lambda site: site.register_organization("A", "station", admitted.line))
        end = session.mutate(lambda site: site.register_organization("B", "station", admitted.line))
        ap = session.mutate(lambda site: site.save_device(
            "AP1", kind="fit_ap", org_id=start, primary_address="192.0.2.31", backup_address="192.0.2.32"))
        other_ap = session.mutate(lambda site: site.save_device(
            "AP2", kind="fit_ap", org_id=end, primary_address="192.0.2.33"))
        segment = session.mutate(lambda site: site.register_rail_segment(start, end, "UP"))

    with closing(admitted.site._open("history", writable=True)) as db, db:
        db.execute("INSERT INTO device_events(device_id,session_id,observed_at_ns,event_kind) VALUES (?,1,123,?)",
                   (ap, "kept"))
    raw = admitted.site.directory / "raw" / "retired-ap.bin"
    raw.write_bytes(b"isolated retired AP evidence")
    nonstatic = {file: file.read_bytes() for file in admitted.site.directory.glob("*.sqlite3")
                 if file.name != "static.sqlite3"}

    headers = {"x-netconsole-session": "a" * 32}
    scope = {"site_id": "8", "requested_launch_id": owner.launch_id}
    placement = "/api/v2/integer/catalog/rail-placement"
    devices = "/api/v2/integer/history-index/location-devices"
    addresses = "/api/v2/integer/history-index/location-addresses"
    location = scope | {"kind": "SEGMENT", "location_id": str(segment)}
    with catalog.open_v2_persistent_catalog(
        owner.enrollment, session_token="a" * 32, launch_id=owner.launch_id,
        runtime_admission=owner, live_static_enrollment=owner.live_static_enrollment,
    ) as app, TestClient(app) as client:
        request_pair = {"device_id": str(ap), "segment_id": str(segment)}
        created = client.put(placement, params=scope, headers=headers, json=request_pair)
        assert created.status_code == 200, created.text
        assert created.json()["placements"] == [{"device_id": ap, "segment_id": segment}]
        retired = client.delete(f"/api/v2/integer/catalog/devices/{ap}", params={"site_id": "8"}, headers=headers)
        assert retired.status_code == 200 and retired.json()["retired"], retired.text
        assert client.get(placement, params=scope, headers=headers).json()["placements"] == []
        previous_devices = client.get(devices, params=location, headers=headers).json()["items"]
        previous_addresses = client.get(addresses, params=location, headers=headers).json()["items"]
        assert [(row["device_id"], row["retired"]) for row in previous_devices] == [(ap, True)]
        assert [(row["device_id"], row["role"], row["address"], row["retired"], row["address_closed"])
                for row in previous_addresses] == [
            (ap, "PRIMARY", "192.0.2.31", True, False), (ap, "BACKUP", "192.0.2.32", True, False),
        ]
        if operation == "replace":
            changed = client.patch(placement, params=scope, headers=headers, json={
                "device_id": str(ap), "expected_segment_id": str(segment),
                "replacement_device_id": str(other_ap), "replacement_segment_id": str(segment),
            })
        else:
            changed = client.delete(placement, params=scope | request_pair, headers=headers)

    restarted = admitted.admission()
    with catalog.open_v2_persistent_catalog(
        restarted.enrollment, session_token="a" * 32, launch_id=restarted.launch_id,
        runtime_admission=restarted, live_static_enrollment=restarted.live_static_enrollment,
    ) as app, TestClient(app) as client:
        current_devices = client.get(devices, params=location, headers=headers).json()["items"]
        current_addresses = client.get(addresses, params=location, headers=headers).json()["items"]
        assert (changed.status_code, current_devices, current_addresses) == (409, previous_devices, previous_addresses)
        assert client.get(placement, params=scope, headers=headers).json()["placements"] == []
    assert all(file.read_bytes() == before for file, before in nonstatic.items())
    assert raw.read_bytes() == b"isolated retired AP evidence"


def test_rail_segment_direction_update_preserves_identity_and_rejects_stale_or_duplicate(admitted):
    owner=admitted.owner
    with owner.metadata_writer().open(runtime=owner) as session:
        start=session.mutate(lambda s:s.register_organization("A","station",admitted.line))
        end=session.mutate(lambda s:s.register_organization("B","station",admitted.line))
        segment=session.mutate(lambda s:s.register_rail_segment(start,end,"UP"))
    headers={"x-netconsole-session":"a"*32}
    path="/api/v2/integer/catalog/rail-placement"
    endpoint=path+f"/segments/{segment}"
    scope={"site_id":"8","requested_launch_id":owner.launch_id}
    with catalog.open_v2_persistent_catalog(owner.enrollment,session_token="a"*32,launch_id=owner.launch_id,
        runtime_admission=owner,live_static_enrollment=owner.live_static_enrollment) as app,TestClient(app) as client:
        assert client.put(endpoint,params=scope,headers=headers,json={"expected_direction":"UP","direction":"DOWN"}).status_code==200
        current=client.get(path,params=scope,headers=headers).json()
        assert current["segments"]==[{"segment_id":segment,"from_org_id":start,"to_org_id":end,"direction":"DOWN"}]
        assert client.put(endpoint,params=scope,headers=headers,json={"expected_direction":"UP","direction":"DOWN"}).status_code==409
        duplicate=client.post(path+"/segments",params=scope,headers=headers,json={"from_org_id":str(start),"to_org_id":str(end),"direction":"UP"})
        assert duplicate.status_code==200
        assert client.put(endpoint,params=scope,headers=headers,json={"expected_direction":"DOWN","direction":"UP"}).status_code==400
        assert client.put(endpoint,params=scope,headers=headers,json={"expected_direction":"DOWN","direction":"UP","segment_id":str(segment)}).status_code==422
