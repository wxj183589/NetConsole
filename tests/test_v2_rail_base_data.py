import csv
from contextlib import closing
from io import StringIO

import pytest
from fastapi.testclient import TestClient
from test_v2_runtime_metadata_write import admitted  # noqa: F401

from netconsole.backend import v2_persistent_catalog as catalog
from netconsole.repositories import v2_persistent_rail_base_data as rail_base
from netconsole.repositories.v2_integer_foundation import _create_vehicle_assignment_schema


def test_vehicle_base_data_explicit_home_and_cold_read(admitted):  # noqa: F811
    owner=admitted.owner
    with owner.metadata_writer().open(runtime=owner) as w:
        first=w.mutate(lambda s:s.register_organization("A","station",admitted.line))
        last=w.mutate(lambda s:s.register_organization("B","station",admitted.line))
        depot=w.mutate(lambda s:s.register_organization("Depot","depot",admitted.line))
        w.mutate(lambda s:s.register_rail_segment(first,last,"UP"))
    path="/api/v2/integer/catalog/rail-base-data";scope={"site_id":"8","requested_launch_id":owner.launch_id};headers={"x-netconsole-session":"a"*32}
    home={"org_id":str(depot),"name":"Depot","kind":"depot","parent_org_id":str(admitted.line)}
    values={"fleet_code":"Train-A","home":home}
    other={p:p.read_bytes() for p in admitted.site.directory.glob("*.sqlite3") if p.name!="static.sqlite3"}
    with catalog.open_v2_persistent_catalog(owner.enrollment,session_token="a"*32,launch_id=owner.launch_id,runtime_admission=owner,live_static_enrollment=owner.live_static_enrollment) as app,TestClient(app) as c:
        assert c.get(path,params=scope).status_code==401
        old=c.get(path,params=scope,headers=headers).json()
        assert old["vehicles"]==[] and old["segments"][0]["direction"]=="UP"
        assert [(row["org_id"], row["parent_org_id"]) for row in old["stations"]] == [
            (first, admitted.line), (last, admitted.line),
        ]
        segment = old["segments"][0]
        assert (segment["from_org_id"], segment["to_org_id"]) == (first, last)
        assert c.post(path+"/vehicles",params=scope,headers=headers,json=values|{"home":home|{"name":"wrong"}}).status_code==409
        assert c.post(path+"/vehicles",params=scope|{"requested_launch_id":"b"*32},headers=headers,json=values).status_code==409
        result=c.post(path+"/vehicles",params=scope,headers=headers,json=values)
        assert result.status_code==200,result.text
        identity=result.json()["vehicle_id"]
        assert c.post(path+"/vehicles",params=scope,headers=headers,json=values).status_code==409
        unknown=c.post(path+"/vehicles",params=scope,headers=headers,json={"fleet_code":"Train-B","home":None})
        assert unknown.status_code==200,unknown.text
        assert unknown.json()["vehicles"][1]["home_org_id"] is None
        edit={"fleet_code":"Train-A-corrected","home":None,"expected_fleet_code":"Train-A","expected_home_org_id":str(depot)}
        edit_path=path+f"/vehicles/{identity}"
        assert c.put(edit_path,params=scope,headers=headers,json=edit|{"expected_fleet_code":"stale"}).status_code==409
        assert c.put(edit_path,params=scope,headers=headers,json=edit|{"fleet_code":"Train-B"}).status_code==409
        changed=c.put(edit_path,params=scope,headers=headers,json=edit)
        assert changed.status_code==200,changed.text
        assert changed.json()["vehicle_id"]==identity and changed.json()["vehicles"][0]["fleet_code"]=="Train-A-corrected"
        assert changed.json()["vehicles"][0]["home_org_id"] is None
        assert c.put(edit_path,params=scope,headers=headers,json=edit).status_code==409
        for category in ("stations","segments","vehicles"):
            export=c.get(path+"/export",params=scope|{"category":category},headers=headers)
            assert export.status_code==200,export.text
            assert export.headers["content-type"].startswith("text/csv") and int(export.headers["content-length"])==len(export.content)
            rows=list(csv.reader(StringIO(export.content.decode("utf-8-sig"))))
            assert rows[0][0]=="局点" and rows[1][0]=="test primary"
            if category=="stations":assert "非站序" in rows[0][1]
            if category=="segments":assert rows[1][1:6]==["A","line","B","line","UP"]
            if category=="vehicles":assert rows[1][1:3]==["Train-A-corrected",""]
        assert c.get(path+"/export",params=scope|{"category":"history"},headers=headers).status_code==400
        assert c.get(path+"/export",params=scope|{"category":"vehicles","path":"anything"},headers=headers).status_code==409
        station = old["stations"][0]
        rename = f"/api/v2/integer/catalog/organizations/{station['org_id']}/rename"
        payload = {"name": "A renamed", "expected_name": station["name"], "expected_kind": "station",
                   "expected_parent_id": station["parent_org_id"]}
        result = c.put(rename, params={"site_id": "8"}, headers=headers, json=payload)
        assert result.status_code == 200, result.text
        refreshed = c.get(path, params=scope, headers=headers).json()
        assert refreshed["stations"][0] == station | {"name": "A renamed"}
        assert refreshed["segments"][0] == segment | {"from_station": "A renamed"}
    restarted=admitted.admission()
    with restarted.hold_site() as (s,_,__), closing(s._open("static")) as db:
        assert db.execute("SELECT vehicle_id,fleet_code,home_org_id FROM vehicles ORDER BY vehicle_id").fetchall()[0]==(identity,"Train-A-corrected",None)
    assert all(p.read_bytes()==raw for p,raw in other.items())

def test_native_rail_csv_keeps_exact_static_identity(admitted):  # noqa: F811
    owner = admitted.owner
    station, endpoint, depot, segment, vehicle = range(2**53 + 1, 2**53 + 6)

    def prepare(site):
        with closing(site._open("static", writable=True)) as db, db:
            db.executemany("INSERT INTO organizations(org_id, parent_org_id, kind, name) VALUES (?,?,?,?)", [
                (station, admitted.line, "station", "同名站"),
                (endpoint, admitted.line, "station", "同名站"),
                (depot, admitted.line, "depot", "同名站"),
            ])
            db.execute("INSERT INTO rail_segments VALUES (?,?,?,?)", (segment, station, endpoint, "UP"))
            db.execute("INSERT INTO vehicles VALUES (?,?,?)", (vehicle, "=Train", depot))

    with owner.metadata_writer().open(runtime=owner) as writer:
        writer.mutate(prepare)
    scope = {"site_id": "8", "requested_launch_id": owner.launch_id}
    headers = {"x-netconsole-session": "a" * 32}
    expected = {
        "stations": (["站点 ID", "上级组织 ID"], [(station, admitted.line), (endpoint, admitted.line)]),
        "segments": (["区间 ID", "起点站 ID", "终点站 ID"], [(segment, station, endpoint)]),
        "vehicles": (["车辆 ID", "归属组织 ID"], [(vehicle, depot)]),
    }
    static_path = admitted.site.directory / "static.sqlite3"
    static_before_export = static_path.read_bytes()
    with catalog.open_v2_persistent_catalog(
        owner.enrollment, session_token="a" * 32, launch_id=owner.launch_id,
        runtime_admission=owner, live_static_enrollment=owner.live_static_enrollment,
    ) as app, TestClient(app) as client:
        for category, (columns, identities) in expected.items():
            response = client.get("/api/v2/integer/catalog/rail-base-data/export",
                                  params=scope | {"category": category}, headers=headers)
            assert response.status_code == 200, response.text
            rows = list(csv.reader(StringIO(response.content.decode("utf-8-sig"))))
            width = len(columns) + 1
            assert rows[0][-width:] == ["局点 ID", *columns]
            assert [row[-width:] for row in rows[1:]] == [["8", *map(str, ids)] for ids in identities]
            if category == "vehicles":
                assert rows[1][1:3] == ["'=Train", "同名站"]
    assert static_path.read_bytes() == static_before_export


@pytest.mark.parametrize("batch", [False, True], ids=["single", "batch"])
def test_vehicle_mr_assignment_has_native_authorized_write_and_readback(admitted, batch):  # noqa: F811
    owner=admitted.owner
    def prepare(site):
        vehicle=site.register_vehicle("Train-MR")
        device=site.register_device("MR-Train",kind="mr")
        with closing(site._open("static",writable=True)) as db,db:
            db.execute("BEGIN IMMEDIATE")
            _create_vehicle_assignment_schema(db)
            address=db.execute("INSERT INTO management_addresses(device_id,role,address) VALUES (?,?,?)",(device,"PRIMARY","192.0.2.77")).lastrowid
        return vehicle,device,address
    with owner.metadata_writer().open(runtime=owner) as writer:
        vehicle,device,address=writer.mutate(prepare)
    with closing(admitted.site._open("history", writable=True)) as db, db:
        db.execute("INSERT INTO device_events(device_id,session_id,observed_at_ns,event_kind) VALUES (?,1,123,?)",
                   (device, "retained MR event"))
    raw = admitted.site.directory / "raw" / "retained-mr.bin"
    raw.write_bytes(b"isolated MR evidence")
    path="/api/v2/integer/catalog/rail-base-data/vehicle-assignments"
    scope={"site_id":"8","requested_launch_id":owner.launch_id};headers={"x-netconsole-session":"a"*32}
    payload={"vehicle_id":str(vehicle),"device_id":str(device),"address_id":str(address),"role":"PRIMARY","expected_address":"192.0.2.77","effective_from":"2026-12-21T00:00:00.000Z"}
    with catalog.open_v2_persistent_catalog(owner.enrollment,session_token="a"*32,launch_id=owner.launch_id,runtime_admission=owner,live_static_enrollment=owner.live_static_enrollment) as app,TestClient(app) as client:
        initial=client.get("/api/v2/integer/catalog/rail-base-data",params=scope,headers=headers)
        assert initial.status_code==200,initial.text
        assert initial.json()["mr_addresses"]==[{"device_id":device,"device_name":"MR-Train","address_id":address,"address":"192.0.2.77","role":"PRIMARY"}]
        saved=client.post(path,params=scope,headers=headers,json=payload)
        assert saved.status_code==200,saved.text
        assignment=saved.json()["vehicle_assignments"][0]
        assert assignment=={"assignment_id":saved.json()["assignment_id"],"vehicle_id":vehicle,"fleet_code":"Train-MR",
            "device_id":device,"device_name":"MR-Train","address_id":address,"address":"192.0.2.77","role":"PRIMARY",
            "effective_from":payload["effective_from"],"effective_until":None}
        overlapping=client.post(path,params=scope,headers=headers,json=payload|{"effective_from":"2026-12-22T00:00:00.000Z"})
        assert overlapping.status_code==409
        closed=client.put(path+"/"+str(saved.json()["assignment_id"]),params=scope,headers=headers,
                          json={"expected_effective_until":None,"effective_until":"2026-12-21T12:00:00.000Z"})
        assert closed.status_code==200,closed.text
        assert closed.json()["vehicle_assignments"][0]["effective_until"]=="2026-12-21T12:00:00.000Z"
        revised=client.put(path+"/"+str(saved.json()["assignment_id"]),params=scope,headers=headers,
                           json={"expected_effective_until":"2026-12-21T12:00:00.000Z","effective_until":"2026-12-21T10:00:00.000Z"})
        assert revised.status_code==200,revised.text
        assert revised.json()["vehicle_assignments"][0]["effective_until"]=="2026-12-21T10:00:00.000Z"
        next_period=client.post(path,params=scope,headers=headers,json=payload|{"effective_from":"2026-12-21T12:00:00.000Z"})
        assert next_period.status_code==200,next_period.text
        next_assignment = next_period.json()["assignment_id"]
        devices = "/api/v2/integer/catalog/devices"

        def retire():
            if not batch:
                return client.delete(f"{devices}/{device}", params={"site_id": "8"}, headers=headers)
            return client.post(f"{devices}/batch-retire", params=scope, headers=headers, json={"targets": [
                {"device_id": str(admitted.device), "name": "before", "kind": "switch", "org_id": str(admitted.line),
                 "primary_address": "192.0.2.1", "backup_address": None},
                {"device_id": str(device), "name": "MR-Train", "kind": "mr", "org_id": None,
                 "primary_address": "192.0.2.77", "backup_address": None},
            ]})

        def verify_conflict(assignments, expected_end):
            previous_receipt = owner.static_receipt
            conflict = retire()
            assert conflict.status_code == 409, conflict.text
            detail = conflict.json()["detail"]
            assert detail["code"] == "VEHICLE_MR_ASSIGNMENT_BLOCKS_RETIREMENT"
            assert all(text in detail["message"] for text in ("车辆 MR 地址关联", "Train-MR", "MR-Train", "192.0.2.77"))
            assert detail["details"] == {
                "assignment_id": str(next_assignment), "vehicle_id": str(vehicle), "fleet_code": "Train-MR",
                "device_id": str(device), "device_name": "MR-Train", "address_id": str(address),
                "address": "192.0.2.77", "role": "PRIMARY",
                "effective_from": "2026-12-21T12:00:00.000Z", "effective_until": expected_end,
            }
            readback = client.get("/api/v2/integer/catalog/rail-base-data", params=scope, headers=headers)
            assert readback.status_code == 200, readback.text
            assert readback.json()["vehicle_assignments"] == assignments
            assert readback.json()["mr_addresses"] == initial.json()["mr_addresses"]
            assert admitted.site.device(admitted.device)[2] is False
            assert admitted.site.device(device)[2] is False
            assert owner.static_receipt == previous_receipt

        verify_conflict(next_period.json()["vehicle_assignments"], None)
        future_end = "2099-12-22T00:00:00.000Z"
        scheduled = client.put(f"{path}/{next_assignment}", params=scope, headers=headers,
                               json={"expected_effective_until": None, "effective_until": future_end})
        assert scheduled.status_code == 200, scheduled.text
        verify_conflict(scheduled.json()["vehicle_assignments"], future_end)

        ended_at = "2026-12-22T00:00:00.000Z"
        closed = client.put(f"{path}/{next_assignment}", params=scope, headers=headers,
                            json={"expected_effective_until": future_end, "effective_until": ended_at})
        assert closed.status_code == 200, closed.text
        retired = retire()
        assert retired.status_code == 200, retired.text
        assert admitted.site.device(admitted.device)[2] is batch
        assert [row["effective_until"] for row in closed.json()["vehicle_assignments"]] == [
            "2026-12-21T10:00:00.000Z", ended_at,
        ]

        stale = client.post(path, params=scope, headers=headers, json=payload | {"effective_from": ended_at})
        assert stale.status_code == 409, stale.text
        assert "retired" in stale.json()["detail"]
        readback = client.get("/api/v2/integer/catalog/rail-base-data", params=scope, headers=headers)
        assert readback.status_code == 200, readback.text
        assert readback.json()["mr_addresses"] == []
        assert readback.json()["vehicle_assignments"] == closed.json()["vehicle_assignments"]
        archived = client.get(f"{devices}/{device}", params={"site_id": "8"}, headers=headers)
        assert archived.status_code == 200, archived.text
        assert archived.json()["device"]["retired"] is True
        assert [row["address_id"] for row in archived.json()["addresses"]["items"]] == [address]

        replacement = client.post("/api/v2/integer/catalog/devices", params={"site_id": "8"}, headers=headers,
                                  json={"name": "Replacement MR", "kind": "mr", "org_id": None,
                                        "primary_address": "192.0.2.77", "backup_address": None})
        assert replacement.status_code == 200, replacement.text
        refreshed = client.get("/api/v2/integer/catalog/rail-base-data", params=scope, headers=headers)
        assert refreshed.status_code == 200, refreshed.text
        target, = refreshed.json()["mr_addresses"]
        assert target["device_id"] != device and target["address_id"] != address
        assert target["address"] == "192.0.2.77"
        reassigned = client.post(path, params=scope, headers=headers, json=payload | {
            "device_id": str(target["device_id"]), "address_id": str(target["address_id"]), "effective_from": ended_at,
        })
        assert reassigned.status_code == 200, reassigned.text
        *old_assignments, new_assignment = reassigned.json()["vehicle_assignments"]
        assert old_assignments == closed.json()["vehicle_assignments"]
        assert (new_assignment["device_id"], new_assignment["address_id"]) == (target["device_id"], target["address_id"])
    with closing(admitted.site._open("history")) as db:
        assert db.execute("SELECT device_id,session_id,observed_at_ns,event_kind FROM device_events").fetchall() == [
            (device, 1, 123, "retained MR event"),
        ]
    assert raw.read_bytes() == b"isolated MR evidence"


def test_vehicle_assignment_rejects_address_corrected_after_selection(admitted):
    owner = admitted.owner

    def prepare(site):
        vehicle = site.register_vehicle("Train-MR")
        device = site.save_device("Assigned MR", kind="mr", org_id=admitted.line, primary_address="192.0.2.77")
        with closing(site._open("static", writable=True)) as db, db:
            _create_vehicle_assignment_schema(db)
        return vehicle, device

    with owner.metadata_writer().open(runtime=owner) as writer:
        vehicle, device = writer.mutate(prepare)

    base = "/api/v2/integer/catalog/rail-base-data"
    csv_import = "/api/v2/integer/catalog/devices/batch-create"
    scope = {"site_id": "8", "requested_launch_id": owner.launch_id}
    headers = {"x-netconsole-session": "a" * 32}
    before = {path: path.read_bytes() for path in admitted.site.directory.glob("*.sqlite3") if path.name != "static.sqlite3"}
    with catalog.open_v2_persistent_catalog(
        owner.enrollment, session_token="a" * 32, launch_id=owner.launch_id,
        runtime_admission=owner, live_static_enrollment=owner.live_static_enrollment,
    ) as app, TestClient(app) as client:
        response = client.get(base, params=scope, headers=headers)
        assert response.status_code == 200, response.text
        original, = response.json()["mr_addresses"]
        assert (original["device_id"], original["role"], original["address"]) == (device, "PRIMARY", "192.0.2.77")

        correction = {
            "text": "名称\t类型\t主地址\t备用地址\nAssigned MR\tmr\t192.0.2.78\t\n",
            "destination": {"org_id": str(admitted.line), "name": "line", "kind": "line", "parent_org_id": None},
            "match_strategy": "DEVICE_NAME", "write_mode": "UPDATE_ONLY",
        }
        preview = client.post(csv_import + "/preview", params=scope, headers=headers, json=correction)
        assert preview.status_code == 200 and not preview.json()["errors"], preview.text
        saved = client.post(csv_import, params=scope, headers=headers,
                            json=correction | {"preview_digest": preview.json()["preview_digest"]})
        assert saved.status_code == 200, saved.text
        new_target, = client.get(base, params=scope, headers=headers).json()["mr_addresses"]
        assert new_target == original | {"address": "192.0.2.78"}
        receipt = owner.static_receipt

        payload = {"vehicle_id": str(vehicle), "device_id": str(device), "address_id": str(original["address_id"]),
                   "role": original["role"], "effective_from": "2026-12-21T00:00:00.000Z"}
        assignments = base + "/vehicle-assignments"
        missing = client.post(assignments, params=scope, headers=headers, json=payload)
        assert missing.status_code == 422, missing.text
        for literal in ("", "192.0.2.78 ", "192.0.2.999", "2001:0db8::1"):
            invalid = client.post(assignments, params=scope, headers=headers, json=payload | {"expected_address": literal})
            assert invalid.status_code == 400, invalid.text
        invalid_type = client.post(assignments, params=scope, headers=headers, json=payload | {"expected_address": None})
        assert invalid_type.status_code == 422, invalid_type.text
        stale = client.post(assignments, params=scope, headers=headers, json=payload | {"expected_address": original["address"]})
        assert stale.status_code == 409, stale.text
        assert "address changed" in stale.json()["detail"]
        assert client.get(base, params=scope, headers=headers).json()["vehicle_assignments"] == []
        assert owner.static_receipt == receipt

        fresh = client.get(base, params=scope, headers=headers)
        assert fresh.status_code == 200, fresh.text
        selected, = fresh.json()["mr_addresses"]
        current = client.post(assignments, params=scope, headers=headers, json=payload | {"expected_address": selected["address"]})
        assert current.status_code == 200, current.text
        assignment, = current.json()["vehicle_assignments"]
        assert assignment == selected | {
            "assignment_id": current.json()["assignment_id"], "vehicle_id": vehicle, "fleet_code": "Train-MR",
            "effective_from": payload["effective_from"], "effective_until": None,
        }
        receipt = owner.static_receipt
        blocked = client.post(csv_import + "/preview", params=scope, headers=headers, json=correction | {
            "text": correction["text"].replace("192.0.2.78", "192.0.2.79"),
        })
        assert blocked.status_code == 200, blocked.text
        assert "no collection evidence" in blocked.json()["errors"][0]["message"]
        assert client.get(base, params=scope, headers=headers).json()["vehicle_assignments"] == [assignment]
        assert owner.static_receipt == receipt
    assert all(path.read_bytes() == raw for path, raw in before.items())


def test_vehicle_assignment_capacity_rejects_before_committing(admitted, monkeypatch):  # noqa: F811
    from netconsole.repositories import v2_persistent_rail_base_data as rail_base

    monkeypatch.setattr(rail_base, "_MAX", 2)
    owner = admitted.owner
    def prepare(site):
        vehicle = site.register_vehicle("Capacity Train")
        device = site.register_device("Capacity MR", kind="mr")
        with closing(site._open("static", writable=True)) as db, db:
            _create_vehicle_assignment_schema(db)
            address = db.execute("INSERT INTO management_addresses(device_id,role,address) VALUES (?,?,?)",
                                 (device, "PRIMARY", "192.0.2.77")).lastrowid
        return vehicle, device, address
    with owner.metadata_writer().open(runtime=owner) as writer:
        vehicle, device, address = writer.mutate(prepare)
    path = "/api/v2/integer/catalog/rail-base-data"
    assignments = path + "/vehicle-assignments"
    params = {"site_id": "8", "requested_launch_id": owner.launch_id}
    headers = {"x-netconsole-session": "a" * 32}
    payload = {"vehicle_id": str(vehicle), "device_id": str(device), "address_id": str(address), "role": "PRIMARY", "expected_address": "192.0.2.77"}
    with catalog.open_v2_persistent_catalog(
        owner.enrollment, session_token="a" * 32, launch_id=owner.launch_id,
        runtime_admission=owner, live_static_enrollment=owner.live_static_enrollment,
    ) as app, TestClient(app) as client:
        for day in (21, 22):
            saved = client.post(assignments, params=params, headers=headers, json=payload | {
                "effective_from": f"2026-12-{day}T00:00:00.000Z",
            })
            assert saved.status_code == 200, saved.text
            closed = client.put(f"{assignments}/{saved.json()['assignment_id']}", params=params, headers=headers, json={
                "expected_effective_until": None, "effective_until": f"2026-12-{day}T12:00:00.000Z",
            })
            assert closed.status_code == 200, closed.text
        before = closed.json()["vehicle_assignments"]
        assert len(before) == 2
        overflow = client.post(assignments, params=params, headers=headers, json=payload | {
            "effective_from": "2026-12-23T00:00:00.000Z",
        })
        current = client.get(path, params=params, headers=headers)
    restarted = admitted.admission()
    with restarted.hold_site() as (site, _, __), closing(site._open("static")) as db:
        persisted = [row[0] for row in db.execute("SELECT assignment_id FROM vehicle_device_address_assignments ORDER BY assignment_id")]
    assert (overflow.status_code, current.status_code, persisted) == (400, 200, [row["assignment_id"] for row in before])
    assert "workspace limit exceeded" in overflow.json()["detail"]
    assert current.json()["vehicle_assignments"] == before


@pytest.mark.parametrize("retired_kind", ["station", "depot", "parking_yard"])
def test_rail_base_capacity_uses_active_organizations(admitted, monkeypatch, retired_kind):  # noqa: F811
    monkeypatch.setattr(rail_base, "_MAX", 2)
    owner = admitted.owner

    def prepare_mr(site):
        mr = site.save_device("Capacity MR", kind="mr", primary_address="192.0.2.77")
        with closing(site._open("static", writable=True)) as db, db:
            _create_vehicle_assignment_schema(db)
            address, = db.execute("SELECT address_id FROM management_addresses WHERE device_id=?", (mr,)).fetchone()
        return mr, address

    with owner.metadata_writer().open(runtime=owner) as writer:
        retired = writer.mutate(lambda site: site.register_organization("Retired", retired_kind, admitted.line))
        writer.mutate(lambda site: site.retire_unused_organization(
            retired, expected_name="Retired", expected_kind=retired_kind, expected_parent_id=admitted.line,
        ), organization_retirement=True)
        north = writer.mutate(lambda site: site.register_organization("North", "station", admitted.line))
        south = writer.mutate(lambda site: site.register_organization("South", "station", admitted.line))
        depot = writer.mutate(lambda site: site.register_organization("Depot", "depot", admitted.line))
        yard = writer.mutate(lambda site: site.register_organization("Yard", "parking_yard", admitted.line))
        segment = writer.mutate(lambda site: site.register_rail_segment(north, south, "UP"))
        mr, address = writer.mutate(prepare_mr)

    path = "/api/v2/integer/catalog/rail-base-data"
    scope = {"site_id": "8", "requested_launch_id": owner.launch_id}
    headers = {"x-netconsole-session": "a" * 32}
    homes = {"depot": depot, "parking_yard": yard}
    categories = ("stations", "segments", "vehicles")
    nonstatic = {file: file.read_bytes() for file in admitted.site.directory.glob("*.sqlite3")
                 if file.name != "static.sqlite3"}
    with catalog.open_v2_persistent_catalog(
        owner.enrollment, session_token="a" * 32, launch_id=owner.launch_id,
        runtime_admission=owner, live_static_enrollment=owner.live_static_enrollment,
    ) as app, TestClient(app) as client:
        initial = client.get(path, params=scope, headers=headers)
        assert initial.status_code == 200, initial.text
        data = initial.json()
        assert [(row["org_id"], row["parent_org_id"]) for row in data["stations"]] == [
            (north, admitted.line), (south, admitted.line),
        ]
        assert {row["kind"]: row["org_id"] for row in data["homes"]} == homes
        assert [row["segment_id"] for row in data["segments"]] == [segment]

        create = {"fleet_code": "Capacity Train", "home": {
            "org_id": str(depot), "name": "Depot", "kind": "depot", "parent_org_id": str(admitted.line),
        }}
        if retired_kind != "station":
            rejected = client.post(f"{path}/vehicles", params=scope, headers=headers, json=create | {"home": {
                "org_id": str(retired), "name": "Retired", "kind": retired_kind, "parent_org_id": str(admitted.line),
            }})
            assert rejected.status_code == 409, rejected.text
        created = client.post(f"{path}/vehicles", params=scope, headers=headers, json=create)
        assert created.status_code == 200, created.text
        vehicle = created.json()["vehicle_id"]
        updated = client.put(f"{path}/vehicles/{vehicle}", params=scope, headers=headers, json={
            "fleet_code": "Capacity Train", "expected_fleet_code": "Capacity Train", "expected_home_org_id": str(depot),
            "home": {"org_id": str(yard), "name": "Yard", "kind": "parking_yard", "parent_org_id": str(admitted.line)},
        })
        assert updated.status_code == 200, updated.text
        assert [(row["vehicle_id"], row["home_org_id"]) for row in updated.json()["vehicles"]] == [(vehicle, yard)]

        saved = client.post(f"{path}/vehicle-assignments", params=scope, headers=headers, json={
            "vehicle_id": str(vehicle), "device_id": str(mr), "address_id": str(address), "role": "PRIMARY",
            "expected_address": "192.0.2.77", "effective_from": "2026-12-21T00:00:00.000Z",
        })
        assert saved.status_code == 200, saved.text
        assignment = saved.json()["assignment_id"]
        end = "2026-12-21T12:00:00.000Z"
        closed = client.put(f"{path}/vehicle-assignments/{assignment}", params=scope, headers=headers,
                            json={"expected_effective_until": None, "effective_until": end})
        assert closed.status_code == 200, closed.text
        assert [(row["assignment_id"], row["effective_until"]) for row in closed.json()["vehicle_assignments"]] == [
            (assignment, end),
        ]

        for category, expected in zip(categories, (["North", "South"], ["North"], ["Capacity Train"])):
            exported = client.get(f"{path}/export", params=scope | {"category": category}, headers=headers)
            assert exported.status_code == 200, exported.text
            _, *rows = csv.reader(StringIO(exported.content.decode("utf-8-sig")))
            assert [row[1] for row in rows] == expected

        with owner.metadata_writer().open(runtime=owner) as writer:
            writer.mutate(lambda site: site.register_organization("Over capacity", retired_kind, admitted.line))
        assert client.get(path, params=scope, headers=headers).status_code == 503
        assert client.post(f"{path}/vehicles", params=scope, headers=headers,
                           json=create | {"fleet_code": "Rejected Train"}).status_code == 400

    restarted = admitted.admission()
    with restarted.hold_site() as (site, _, __), closing(site._open("static")) as db:
        assert db.execute("SELECT org_id FROM organization_retirements").fetchall() == [(retired,)]
        assert db.execute("SELECT name FROM organizations WHERE org_id=?", (retired,)).fetchone() == ("Retired",)
        assert db.execute("SELECT vehicle_id,home_org_id FROM vehicles").fetchall() == [(vehicle, yard)]
        assert db.execute("SELECT assignment_id,effective_until FROM vehicle_device_address_assignments").fetchall() == [
            (assignment, end),
        ]
    assert all(file.read_bytes() == before for file, before in nonstatic.items())


def test_vehicle_can_switch_between_same_named_homes_by_integer_identity(admitted):  # noqa: F811
    owner = admitted.owner
    with owner.metadata_writer().open(runtime=owner) as writer:
        second_line = writer.mutate(lambda site: site.register_organization("second line", "line"))
        first_home = writer.mutate(lambda site: site.register_organization("Shared", "depot", admitted.line))
        second_home = writer.mutate(lambda site: site.register_organization("Shared", "depot", second_line))
    path = "/api/v2/integer/catalog/rail-base-data"
    scope = {"site_id": "8", "requested_launch_id": owner.launch_id}
    headers = {"x-netconsole-session": "a" * 32}
    with catalog.open_v2_persistent_catalog(
        owner.enrollment, session_token="a" * 32, launch_id=owner.launch_id,
        runtime_admission=owner, live_static_enrollment=owner.live_static_enrollment,
    ) as app, TestClient(app) as client:
        snapshot = client.get(path, params=scope, headers=headers)
        assert snapshot.status_code == 200, snapshot.text
        first, second = snapshot.json()["homes"]
        assert (first["org_id"], first["parent_name"]) == (first_home, "line")
        assert (second["org_id"], second["parent_name"]) == (second_home, "second line")
        def destination(row):
            return {"org_id": str(row["org_id"]), "name": row["name"], "kind": row["kind"],
                    "parent_org_id": str(row["parent_org_id"])}

        first_payload, second_payload = destination(first), destination(second)
        created = client.post(path + "/vehicles", params=scope, headers=headers,
                              json={"fleet_code": "Train", "home": first_payload})
        assert created.status_code == 200, created.text
        vehicle_id = created.json()["vehicle_id"]
        edit = {"fleet_code": "Train", "expected_fleet_code": "Train", "expected_home_org_id": str(first_home)}
        edit_path = f"{path}/vehicles/{vehicle_id}"
        stale = client.put(edit_path, params=scope, headers=headers,
                           json=edit | {"home": second_payload | {"parent_org_id": str(admitted.line)}})
        assert stale.status_code == 409, stale.text
        updated = client.put(edit_path, params=scope, headers=headers, json=edit | {"home": second_payload})
        assert updated.status_code == 200, updated.text
        assert updated.json()["vehicle_id"] == vehicle_id
        readback = client.get(path, params=scope, headers=headers)
        assert readback.status_code == 200, readback.text
        assert readback.json()["vehicles"] == [
            {
                "vehicle_id": vehicle_id, "fleet_code": "Train",
                "home_org_id": second_home, "home_name": "Shared",
                "operating_scope": {"station_ids": [], "segment_ids": []},
            },
        ]
    restarted = admitted.admission()
    with restarted.hold_site() as (site, _, __), closing(site._open("static")) as db:
        assert db.execute("SELECT home_org_id FROM vehicles WHERE vehicle_id=?", (vehicle_id,)).fetchone() == (second_home,)
