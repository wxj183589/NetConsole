from contextlib import closing

import pytest
from fastapi.testclient import TestClient

from netconsole.backend import v2_persistent_catalog as catalog

pytest_plugins = ("test_v2_runtime_metadata_write",)


def test_batch_move_requires_the_confirmed_destination_path(admitted):
    owner = admitted.owner
    with owner.metadata_writer().open(runtime=owner) as writer:
        region = writer.mutate(lambda site: site.register_organization("Old region", "other", admitted.line))
        station = writer.mutate(lambda site: site.register_organization("Destination", "station", region))
        unrelated = writer.mutate(lambda site: site.register_organization("Other region", "other", admitted.line))
    target = {"device_id": str(admitted.device), "name": "before", "kind": "switch",
              "org_id": str(admitted.line), "primary_address": "192.0.2.1", "backup_address": None}
    destination = {"org_id": str(station), "name": "Destination", "kind": "station",
                   "parent_org_id": str(region),
                   "ancestors": [[str(region), "Old region"], [str(admitted.line), "line"]]}
    scope = {"site_id": "8", "requested_launch_id": owner.launch_id}
    headers = {"x-netconsole-session": "a" * 32}
    base = "/api/v2/integer/catalog"
    with catalog.open_v2_persistent_catalog(
        owner.enrollment, session_token="a" * 32, launch_id=owner.launch_id,
        runtime_admission=owner, live_static_enrollment=owner.live_static_enrollment,
    ) as app, TestClient(app) as client:
        renamed = client.put(f"{base}/organizations/{region}/rename", params=scope, headers=headers, json={
            "name": "New region", "expected_name": "Old region", "expected_kind": "other",
            "expected_parent_id": admitted.line,
        })
        assert renamed.status_code == 200, renamed.text
        before = {path: path.read_bytes() for path in admitted.site.directory.glob("*.sqlite3")}
        response = client.post(f"{base}/devices/batch-organization", params=scope, headers=headers,
                               json={"targets": [target], "destination": destination})
        assert response.status_code == 409, response.text
        assert response.json()["detail"] == "destination organization path changed"
        assert all(path.read_bytes() == raw for path, raw in before.items())

        destination["ancestors"][0][1] = "New region"
        renamed_unrelated = client.put(f"{base}/organizations/{unrelated}/rename", params=scope, headers=headers, json={
            "name": "Unrelated renamed", "expected_name": "Other region", "expected_kind": "other",
            "expected_parent_id": admitted.line,
        })
        assert renamed_unrelated.status_code == 200, renamed_unrelated.text
        accepted = client.post(f"{base}/devices/batch-organization", params=scope, headers=headers,
                               json={"targets": [target], "destination": destination})
        assert accepted.status_code == 200, accepted.text
        assert accepted.json()["changed_ids"] == [admitted.device]
        listing = client.get(f"{base}/devices", params={
            "site_id": "8", "inventory": True, "org_id": str(station),
        }, headers=headers)
        detail = client.get(f"{base}/devices/{admitted.device}", params={
            "site_id": "8", "inventory": True,
        }, headers=headers)
        assert listing.status_code == detail.status_code == 200
        assert [(row["device_id"], row["org_id"]) for row in listing.json()["items"]] == [(admitted.device, station)]
        assert (detail.json()["device"]["device_id"], detail.json()["device"]["org_id"]) == (admitted.device, station)
        assert all(path.read_bytes() == raw for path, raw in before.items() if path.name != "static.sqlite3")


@pytest.mark.parametrize("change", ["changed", "retired", "readback"])
def test_target_rejection_is_distinct_from_post_write_readback_failure(admitted, monkeypatch, change):
    from netconsole.repositories import v2_persistent_device_batch as batch

    owner = admitted.owner
    with owner.metadata_writer().open(runtime=owner) as writer:
        station = writer.mutate(lambda site: site.register_organization("Destination", "station", admitted.line))
        if change == "retired":
            writer.mutate(lambda site: site.retire_unused_organization(
                station, expected_name="Destination", expected_kind="station", expected_parent_id=admitted.line,
            ), organization_retirement=True)
    target = {"device_id": str(admitted.device), "name": "before", "kind": "switch",
              "org_id": str(admitted.line), "primary_address": "192.0.2.1", "backup_address": None}
    destination = {"org_id": str(station), "name": "Destination", "kind": "station",
                   "parent_org_id": str(admitted.line)}
    if change == "changed":
        destination["name"] = "Old destination name"
    if change == "readback":
        actual_readback = batch.readback_device_organizations

        def mismatched_target(site, targets, destination, changed):
            stale = (destination[0], "Old destination name", *destination[2:])
            return actual_readback(site, targets, stale, changed)

        monkeypatch.setattr(batch, "readback_device_organizations", mismatched_target)
    before = {path: path.read_bytes() for path in admitted.site.directory.glob("*.sqlite3")}
    with catalog.open_v2_persistent_catalog(
        owner.enrollment, session_token="a" * 32, launch_id=owner.launch_id,
        runtime_admission=owner, live_static_enrollment=owner.live_static_enrollment,
    ) as app, TestClient(app) as client:
        response = client.post("/api/v2/integer/catalog/devices/batch-organization",
                               params={"site_id": "8", "requested_launch_id": owner.launch_id},
                               headers={"x-netconsole-session": "a" * 32},
                               json={"targets": [target], "destination": destination})
    assert response.status_code == 409, response.text
    expected = "batch organization readback mismatch" if change == "readback" else f"destination organization {change}"
    assert response.json()["detail"] == expected
    if change == "readback":
        with owner.hold_site() as (site, _, __), closing(site._open("static")) as db:
            assert db.execute("SELECT org_id FROM devices WHERE device_id=?", (admitted.device,)).fetchone() == (station,)
    else:
        assert all(path.read_bytes() == raw for path, raw in before.items())


def test_atomic_move_retire_preserves_resources_and_rejects_scope(admitted):
    owner=admitted.owner
    with owner.metadata_writer().open(runtime=owner) as session:
        station=session.mutate(lambda s:s.register_organization("Station","station",admitted.line))
        ac=session.mutate(lambda s:s.create_managed_device("AC",kind="ac",org_id=admitted.line,primary_address="192.0.2.10",backup_address=None))
        ap=session.mutate(lambda s:s.save_device("AP",kind="fit_ap",org_id=admitted.line))
        session.mutate(lambda s:s.enroll_fit_ap(ap,ac))
        session.mutate(lambda s:s.register_port(ac,"GE1"))
    def row(i,n,k,a):return {"device_id":str(i),"name":n,"kind":k,"org_id":str(admitted.line),"primary_address":a,"backup_address":None}
    targets=[row(admitted.device,"before","switch","192.0.2.1"),row(ac,"AC","ac","192.0.2.10"),row(ap,"AP","fit_ap",None)]
    dest={"org_id":str(station),"name":"Station","kind":"station","parent_org_id":str(admitted.line)}
    headers={"x-netconsole-session":"a"*32};scope={"site_id":"8","requested_launch_id":owner.launch_id};base="/api/v2/integer/catalog/devices/"
    with owner.hold_site() as (s,_,__), closing(s._open("static")) as db:
        preserved={t:db.execute(f"SELECT * FROM {t}").fetchall() for t in ("management_addresses","ports","fit_ap_ac","fit_ap_segments")}
    before={p:p.read_bytes() for p in admitted.site.directory.glob("*.sqlite3") if p.name!="static.sqlite3"}
    with catalog.open_v2_persistent_catalog(owner.enrollment,session_token="a"*32,launch_id=owner.launch_id,runtime_admission=owner,live_static_enrollment=owner.live_static_enrollment) as app,TestClient(app) as c:
        assert c.post(base+"batch-organization",params=scope,json={"targets":targets,"destination":dest}).status_code==401
        assert c.post(base+"batch-organization",params=scope,headers=headers,json={"targets":[targets[0],targets[1]|{"name":"stale"}],"destination":dest}).status_code==409
        assert c.post(base+"batch-retire",params=scope,headers=headers,json={"targets":targets[:2]}).status_code==409
        with owner.hold_site() as (s,_,__), closing(s._open("static")) as db:
            assert db.execute("SELECT org_id,retired FROM devices ORDER BY device_id").fetchall()==[(admitted.line,0)]*3
        result=c.post(base+"batch-organization",params=scope,headers=headers,json={"targets":targets,"destination":dest})
        assert result.status_code==200,result.text
        assert result.json()["changed_ids"]==[admitted.device,ac,ap]
        targets=[r|{"org_id":str(station)} for r in targets]
        unchanged = c.post(base+"batch-organization", params=scope, headers=headers,
                           json={"targets": targets, "destination": dest})
        assert unchanged.status_code == 200 and unchanged.json()["changed_ids"] == []
        assert c.post(base+"batch-retire",params=scope|{"requested_launch_id":"b"*32},headers=headers,json={"targets":targets}).status_code==409
        rejected=c.post(base+"batch-retire",params=scope,headers=headers,json={"targets":targets})
        assert rejected.status_code==409
        assert rejected.json()["detail"]=="FIT-AP is an AC child resource; use AC FIT-AP resources"
        with owner.hold_site() as (s,_,__), closing(s._open("static")) as db:
            assert db.execute("SELECT org_id,retired FROM devices ORDER BY device_id").fetchall()==[(station,0)]*3
        result=c.post(base+"batch-retire",params=scope,headers=headers,json={"targets":targets[:1]})
        assert result.status_code==200,result.text
        assert result.json()["device_ids"] == [admitted.device] and result.json()["retired"] is True
    restarted=admitted.admission()
    with restarted.hold_site() as (s,_,__), closing(s._open("static")) as db:
        assert db.execute("SELECT org_id,retired FROM devices ORDER BY device_id").fetchall()==[(station,1),(station,0),(station,0)]
        for t,rows in preserved.items():assert db.execute(f"SELECT * FROM {t}").fetchall()==rows
    assert all(p.read_bytes()==raw for p,raw in before.items())


def test_single_exact_retirement_rechecks_addresses_and_fit_ap_and_preserves_replacement(admitted):
    from netconsole.repositories.v2_persistent_device_replacement import register_device_replacement
    from netconsole.repositories.v2_persistent_fit_ap_assignment import replace_fit_ap_controller

    owner = admitted.owner
    name, primary, backup = "AC", "192.0.2.10", "198.51.100.10"
    with owner.metadata_writer().open(runtime=owner) as session:
        original = session.mutate(lambda site: site.create_managed_device(
            name, kind="ac", org_id=admitted.line, primary_address=primary, backup_address=None))
        primary_id = session.mutate(lambda site: site.register_management_address(original, "PRIMARY", primary))
        session.mutate(lambda site: site.retire_managed_device(original))
        ac = session.mutate(lambda site: register_device_replacement(
            site, original, expected_primary_address_id=primary_id, name=name,
            kind="ac", org_id=admitted.line, primary_address=primary, backup_address=None), device_replacement=True)
        spare = session.mutate(lambda site: site.create_managed_device(
            "Spare", kind="ac", org_id=admitted.line, primary_address="192.0.2.11", backup_address=None))
        ap = session.mutate(lambda site: site.save_device("AP", kind="fit_ap", org_id=admitted.line))
        session.mutate(lambda site: site.register_port(ac, "GE1"))

    scope = {"site_id": "8", "requested_launch_id": owner.launch_id}
    token = "a" * 32
    headers = {"x-netconsole-session": token}
    retire_path = "/api/v2/integer/catalog/devices/batch-retire"
    target = {"device_id": str(ac), "name": name, "kind": "ac", "org_id": str(admitted.line),
              "primary_address": primary, "backup_address": None}
    with catalog.open_v2_persistent_catalog(
        owner.enrollment, session_token=token, launch_id=owner.launch_id,
        runtime_admission=owner, live_static_enrollment=owner.live_static_enrollment,
    ) as app, TestClient(app) as client:
        assert client.get(f"/api/v2/integer/catalog/devices/{ac}", params={"site_id": "8"}, headers=headers).status_code == 200
        rejected_ap = client.delete(f"/api/v2/integer/catalog/devices/{ap}", params=scope, headers=headers)
        assert rejected_ap.status_code == 400
        assert rejected_ap.json()["detail"] == "FIT-AP is an AC child resource; use AC FIT-AP resources"
        with owner.metadata_writer().open(runtime=owner) as session:
            session.mutate(lambda site: site.add_managed_device_backup(
                ac, name, kind="ac", org_id=admitted.line, primary_address=primary, backup_address=backup))
        stale = client.post(retire_path, params=scope, headers=headers, json={"targets": [target]})
        assert stale.status_code == 409 and stale.json()["detail"] == "selected device metadata changed or retired"

        target["backup_address"] = backup
        with owner.metadata_writer().open(runtime=owner) as session:
            session.mutate(lambda site: site.enroll_fit_ap(ap, ac))
        dependent = client.post(retire_path, params=scope, headers=headers, json={"targets": [target]})
        assert dependent.status_code == 409 and dependent.json()["detail"] == "current FIT-AP dependents must be explicitly selected"
        wrong_launch = client.post(retire_path, params=scope | {"requested_launch_id": "b" * 32},
                                   headers=headers, json={"targets": [target]})
        assert wrong_launch.status_code == 409 and wrong_launch.json()["detail"] == "device batch scope changed"
        with owner.hold_site() as (site, _, __), closing(site._open("static")) as db:
            assert db.execute("SELECT name,retired FROM devices WHERE device_id=?", (ac,)).fetchone() == (name, 0)

        with owner.metadata_writer().open(runtime=owner) as session:
            session.mutate(lambda site: replace_fit_ap_controller(
                site, ap, "AP", admitted.line, spare, "Spare", admitted.line, "192.0.2.11", None, expected_ac_id=ac, expected_assignment_period=0))
        with owner.hold_site() as (site, _, __), closing(site._open("static")) as db:
            preserved = {table: db.execute(f"SELECT * FROM {table}").fetchall()
                         for table in ("management_addresses", "ports", "fit_ap_ac", "device_replacements")}
        other_databases = {path: path.read_bytes() for path in admitted.site.directory.glob("*.sqlite3")
                           if path.name != "static.sqlite3"}

        result = client.post(retire_path, params=scope, headers=headers, json={"targets": [target]})
        assert result.status_code == 200, result.text
        assert result.json()["device_ids"] == [ac] and result.json()["retired"] is True

    restarted = admitted.admission()
    with restarted.hold_site() as (site, _, __), closing(site._open("static")) as db:
        assert db.execute("SELECT device_id,retired FROM devices ORDER BY device_id").fetchall() == [
            (admitted.device, 0), (original, 1), (ac, 1), (spare, 0), (ap, 0),
        ]
        for table, rows in preserved.items():
            assert db.execute(f"SELECT * FROM {table}").fetchall() == rows
    assert all(path.read_bytes() == data for path, data in other_databases.items())


@pytest.mark.parametrize("collision", ["existing", "retired", "same_batch"])
@pytest.mark.parametrize("role", ["PRIMARY", "BACKUP"])
def test_atomic_move_rejects_identity_collisions_without_moving_other_targets(admitted, collision, role):
    owner = admitted.owner
    name, kind, address = "Shared switch", "switch", "192.0.2.10"
    addresses = {"primary_address": address if role == "PRIMARY" else None,
                 "backup_address": address if role == "BACKUP" else None}
    with owner.metadata_writer().open(runtime=owner) as session:
        station = session.mutate(lambda s: s.register_organization("Station", "station", admitted.line))
        spare = session.mutate(lambda s: s.register_organization("Spare station", "station", admitted.line))
        source = session.mutate(lambda s: s.save_device(name, kind=kind, org_id=admitted.line, **addresses))
        peer_org = None if collision == "same_batch" else station
        peer = session.mutate(lambda s: s.save_device(name, kind=kind, org_id=peer_org, **addresses))
        if collision == "retired":
            session.mutate(lambda s: s.retire_managed_device(peer))

    def row(i, n, org, management):
        return {"device_id": str(i), "name": n, "kind": kind, "org_id": str(org) if org else None,
                **management}

    selected = row(source, name, admitted.line, addresses)
    targets = [row(admitted.device, "before", admitted.line, {"primary_address": "192.0.2.1", "backup_address": None}),
               selected]
    if collision == "same_batch":
        targets.append(row(peer, name, None, addresses))
    dest = {"org_id": str(station), "name": "Station", "kind": "station", "parent_org_id": str(admitted.line)}
    before = {p: p.read_bytes() for p in admitted.site.directory.glob("*.sqlite3")}
    session_token = "a" * 32
    with catalog.open_v2_persistent_catalog(
        owner.enrollment, session_token=session_token, launch_id=owner.launch_id,
        runtime_admission=owner, live_static_enrollment=owner.live_static_enrollment,
    ) as app, TestClient(app) as client:
        base = "/api/v2/integer/catalog/devices"
        headers = {"x-netconsole-session": session_token}
        site_scope = {"site_id": "8"}
        scope = site_scope | {"requested_launch_id": owner.launch_id}
        before_device = client.get(f"{base}/{source}", params=site_scope, headers=headers).json()
        response = client.post(f"{base}/batch-organization", headers=headers, params=scope,
                               json={"targets": targets, "destination": dest})
        assert response.status_code == 409, response.text
        assert response.json()["detail"] == "batch destination device identity conflict"
        if collision != "same_batch":
            response = client.put(f"{base}/{source}", headers=headers, params=site_scope,
                                  json={"name": name, "kind": kind, "org_id": str(station)})
            assert response.status_code == 409, response.text
            assert response.json()["detail"] == "device identity already exists; reconcile before editing"
        assert all(p.read_bytes() == raw for p, raw in before.items())

        different_station = dest | {"org_id": str(spare), "name": "Spare station"}
        accepted = client.post(f"{base}/batch-organization", headers=headers, params=scope,
                               json={"targets": [selected], "destination": different_station})
        assert accepted.status_code == 200, accepted.text
        assert accepted.json()["changed_ids"] == [source]

    cold = admitted.admission()
    with catalog.open_v2_persistent_catalog(
        cold.enrollment, session_token=session_token, launch_id=cold.launch_id,
        runtime_admission=cold, live_static_enrollment=cold.live_static_enrollment,
    ) as app, TestClient(app) as client:
        reloaded = client.get(f"{base}/{source}", params=site_scope, headers=headers).json()
        assert (reloaded["device"]["device_id"], reloaded["device"]["org_id"]) == (source, spare)
        assert reloaded["addresses"] == before_device["addresses"]
        peer_detail = client.get(f"{base}/{peer}", params=site_scope, headers=headers).json()["device"]
        assert (peer_detail["org_id"], peer_detail["retired"]) == (peer_org, collision == "retired")
    assert all(p.read_bytes() == raw for p, raw in before.items() if p.name != "static.sqlite3")


def test_organization_move_keeps_primary_and_backup_only_installations_distinct(admitted):
    owner = admitted.owner
    address = "192.0.2.10"
    with owner.metadata_writer().open(runtime=owner) as session:
        station = session.mutate(lambda s: s.register_organization("Destination", "station", admitted.line))
        source = session.mutate(lambda s: s.save_device(
            "Switch", kind="switch", org_id=admitted.line, primary_address=None, backup_address=address))
        session.mutate(lambda s: s.create_managed_device(
            "Switch", kind="switch", org_id=station, primary_address="192.0.2.11", backup_address=address))
    target = {"device_id": str(source), "name": "Switch", "kind": "switch", "org_id": str(admitted.line),
              "primary_address": None, "backup_address": address}
    destination = {"org_id": str(station), "name": "Destination", "kind": "station", "parent_org_id": str(admitted.line)}
    token = "a" * 32
    with catalog.open_v2_persistent_catalog(
        owner.enrollment, session_token=token, launch_id=owner.launch_id,
        runtime_admission=owner, live_static_enrollment=owner.live_static_enrollment,
    ) as app, TestClient(app) as client:
        response = client.post("/api/v2/integer/catalog/devices/batch-organization",
                               headers={"x-netconsole-session": token},
                               params={"site_id": "8", "requested_launch_id": owner.launch_id},
                               json={"targets": [target], "destination": destination})
        assert response.status_code == 200, response.text
        assert response.json()["changed_ids"] == [source]
