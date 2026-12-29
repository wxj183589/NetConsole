from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from hashlib import sha256
import json
from threading import Event
from time import time_ns

import pytest
from fastapi.testclient import TestClient
from netconsole.backend import v2_persistent_catalog as catalog
from netconsole.application.rail_transit import v2_persistent_fit_ap_optical as optical
from netconsole.application.rail_transit.v2_static_catalog_upgrade import compare_static_upgrade, create_static_upgrade
from netconsole.backend import v2_product_fit_ap_optical_approval as native_optical
from netconsole.backend import v2_product_local_source as local_source
from netconsole.backend import v2_product_runtime_admission as runtime_admission
from netconsole.backend.v2_product_runtime_optical import ProductRuntimeOpticalCoordinator
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample
from netconsole.core.v2_integer_identity import JSON_MAX_SAFE_ID, SourceDeviceKey
from netconsole.repositories import v2_persistent_fit_ap_assignment as fit_ap_assignment
from netconsole.repositories.v2_integer_foundation import initialize_integer_site, initialize_integer_site_from_snapshot
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.repositories.v2_persistent_collection_tasks import read_collection_history_task
from netconsole.repositories.v2_persistent_fit_ap_assignment import replace_fit_ap_controller
from netconsole.repositories.v2_persistent_fit_ap_optical import _publish_verified_fit_ap_optical, _READ
from netconsole.repositories.v2_persistent_management_address import (
    MANAGEMENT_ADDRESS_PERIODS_DDL, ManagementAddressPeriodSchemaRequired,
)
from netconsole.repositories.v2_persistent_trackside_ap import read_trackside_ap_business
from netconsole.repositories.v2_static_catalog_export import export_static_catalog
from test_v2_integer_foundation import isolated  # noqa:F401
from test_v2_runtime_metadata_write import admitted  # noqa:F401

def test_native_fit_ap_assignment_and_explicit_replacement(admitted):
    owner=admitted.owner
    with owner.metadata_writer().open(runtime=owner) as w:
        ac=w.mutate(lambda s:s.create_managed_device("AC A",kind="ac",org_id=admitted.line,primary_address="192.0.2.10",backup_address="192.0.2.11"))
        second=w.mutate(lambda s:s.create_managed_device("AC B",kind="ac",org_id=admitted.line,primary_address="192.0.2.20",backup_address=None))
        retired=w.mutate(lambda s:s.create_managed_device("AC retired",kind="ac",org_id=admitted.line,primary_address="192.0.2.30"))
        w.mutate(lambda s:s.retire_managed_device(retired))
        ap=w.mutate(lambda s:s.save_device("AP",kind="fit_ap",org_id=admitted.line))
    path=f"/api/v2/integer/catalog/devices/{ap}/fit-ap-controller";scope={"site_id":"8","requested_launch_id":owner.launch_id};headers={"x-netconsole-session":"a"*32}
    values={"ap_name":"AP","ap_org_id":str(admitted.line),"ac_id":str(ac),"ac_name":"AC A","ac_org_id":str(admitted.line),"ac_primary_address":"192.0.2.10","ac_backup_address":"192.0.2.11"}
    other={f:f.read_bytes() for f in admitted.site.directory.glob("*.sqlite3") if f.name!="static.sqlite3"}
    with catalog.open_v2_persistent_catalog(owner.enrollment,session_token="a"*32,launch_id=owner.launch_id,runtime_admission=owner,live_static_enrollment=owner.live_static_enrollment) as app,TestClient(app) as c:
        ready=c.get("/api/v2/integer/ready",headers=headers).json()
        assert ready["fit_ap_controller_create_enabled"] and ready["fit_ap_controller_replace_enabled"]
        assert c.post(path,params=scope,json=values).status_code==401
        assert c.post(path,params=scope,headers=headers,json=values|{"ac_primary_address":"192.0.2.99"}).status_code==409
        assert c.post(path,params=scope,headers=headers,json=values|{"ac_id":str(admitted.device),"ac_name":"before","ac_primary_address":"192.0.2.1","ac_backup_address":None}).status_code==409
        result=c.post(path,params=scope,headers=headers,json=values);assert result.status_code==200,result.text
        assert result.json()["ac_id"]==ac
        replacement={**values,"ac_id":str(second),"ac_name":"AC B","ac_primary_address":"192.0.2.20","ac_backup_address":None,"expected_ac_id":str(ac),"expected_assignment_period":"0"}
        assert c.post(path,params=scope,headers=headers,json={k:v for k,v in replacement.items() if not k.startswith("expected_")}).status_code==409
        assert c.put(path,params=scope,headers=headers,json={k:v for k,v in replacement.items() if k!="expected_assignment_period"}).status_code==422
        for malformed, status in ((0,422),(None,422),("00",400),("-1",400),("9223372036854775808",400)):
            assert c.put(path,params=scope,headers=headers,json=replacement|{"expected_assignment_period":malformed}).status_code==status
        assert c.put(path,params=scope,json=replacement).status_code==401
        assert c.put(path,params=scope|{"site_id":"9"},headers=headers,json=replacement).status_code==409
        assert c.put(path,params=scope|{"requested_launch_id":"b"*32},headers=headers,json=replacement).status_code==409
        assert c.put(path,params=scope,headers=headers,json=replacement|{"expected_ac_id":str(admitted.device)}).status_code==409
        assert c.put(path,params=scope,headers=headers,json=replacement|{"ac_primary_address":"192.0.2.99"}).status_code==409
        assert c.put(path,params=scope,headers=headers,json=replacement|{
            "ac_id":str(retired),"ac_name":"AC retired","ac_primary_address":"192.0.2.30",
        }).status_code==409
        with owner.hold_site():
            assert c.put(path,params=scope,headers=headers,json=replacement).status_code==409
        changed=c.put(path,params=scope,headers=headers,json=replacement)
        assert changed.status_code==200,changed.text
        assert changed.json()["device_id"]==ap and changed.json()["ac_id"]==second
        assert c.put(path,params=scope,headers=headers,json=replacement).status_code==409
    restarted=admitted.admission()
    with restarted.hold_site() as (s,_,__):
        with closing(s._open("static")) as db:
            assert db.execute("SELECT * FROM fit_ap_ac").fetchall()==[(ap,second)]
    assert all(f.read_bytes()==raw for f,raw in other.items())



@pytest.mark.parametrize("replace", [False, True], ids=["register", "replace"])
def test_fit_ap_assignment_requires_current_controller_addresses(admitted, replace):
    owner = admitted.owner
    old = {"PRIMARY": "192.0.2.20", "BACKUP": "192.0.2.21"}
    current = {"PRIMARY": "192.0.2.22", "BACKUP": "192.0.2.23"}
    with owner.metadata_writer().open(runtime=owner) as writer:
        previous = writer.mutate(lambda site: site.save_device("Previous AC", kind="ac"))
        target = writer.mutate(lambda site: site.save_device(
            "Target AC", kind="ac", primary_address=old["PRIMARY"], backup_address=old["BACKUP"],
        ))
        ap = writer.mutate(lambda site: site.save_device("AP", kind="fit_ap"))
        if replace:
            writer.mutate(lambda site: site.enroll_fit_ap(ap, previous))

        def seed_imported_address_periods(site, *, allow_period_schema=False):
            if not allow_period_schema:
                raise ManagementAddressPeriodSchemaRequired()
            with closing(site._open("static", writable=True)) as db, db:
                db.execute("BEGIN IMMEDIATE")
                db.execute(MANAGEMENT_ADDRESS_PERIODS_DDL)
                changed_at = time_ns()
                for role, address in current.items():
                    old_id, = db.execute(
                        "SELECT address_id FROM management_addresses WHERE device_id=? AND role=?", (target, role),
                    ).fetchone()
                    new_id = db.execute(
                        "INSERT INTO management_addresses(device_id,role,address) VALUES (?,?,?)", (target, role, address),
                    ).lastrowid
                    db.execute(
                        "INSERT INTO management_address_periods(address_id,closed_at_ns,successor_address_id) VALUES (?,?,?)",
                        (old_id, changed_at, new_id),
                    )
                    db.execute(
                        "INSERT INTO management_address_periods(address_id,opened_at_ns) VALUES (?,?)", (new_id, changed_at),
                    )

        writer.mutate(seed_imported_address_periods, management_address_periods=True)

    base = "/api/v2/integer/catalog/devices"
    detail_path = f"{base}/{ap}"
    scope = {"site_id": "8", "requested_launch_id": owner.launch_id}
    headers = {"x-netconsole-session": "a" * 32}
    method = "PUT" if replace else "POST"
    with catalog.open_v2_persistent_catalog(
        owner.enrollment, session_token="a" * 32, launch_id=owner.launch_id, runtime_admission=owner,
        live_static_enrollment=owner.live_static_enrollment,
    ) as app, TestClient(app) as client:
        choices = client.get(base, params={"site_id": "8", "inventory": "true", "kind": "ac"}, headers=headers)
        assert choices.status_code == 200, choices.text
        chosen = next(row for row in choices.json()["items"] if row["device_id"] == target)
        assert (chosen["primary_address"], chosen["backup_address"]) == (current["PRIMARY"], current["BACKUP"])
        payload = {
            "ap_name": "AP", "ap_org_id": None, "ac_id": str(target), "ac_name": chosen["name"], "ac_org_id": None,
            "ac_primary_address": chosen["primary_address"], "ac_backup_address": chosen["backup_address"],
        }
        if replace:
            payload.update(expected_ac_id=str(previous), expected_assignment_period="0")
        for stale in [
            {"ac_primary_address": old["PRIMARY"]},
            {"ac_backup_address": old["BACKUP"]},
            {"ac_primary_address": old["PRIMARY"], "ac_backup_address": old["BACKUP"]},
        ]:
            result = client.request(method, f"{detail_path}/fit-ap-controller", params=scope, headers=headers, json=payload | stale)
            assert result.status_code == 409, result.text
        result = client.request(method, f"{detail_path}/fit-ap-controller", params=scope, headers=headers, json=payload)
        assert result.status_code == 200, result.text
        assert (result.json()["device_id"], result.json()["ac_id"]) == (ap, target)

    restarted = admitted.admission()
    with restarted.hold_site() as (site, _, __), closing(site._open("static")) as db:
        assert db.execute("SELECT ac_id FROM fit_ap_ac WHERE fit_ap_id=?", (ap,)).fetchone() == (target,)
        assert db.execute(
            "SELECT a.role,a.address FROM management_address_periods p JOIN management_addresses a USING(address_id) "
            "WHERE a.device_id=? AND p.closed_at_ns IS NOT NULL ORDER BY a.role", (target,),
        ).fetchall() == sorted(old.items())


def test_reattaching_the_original_ac_refuses_an_old_confirmation(admitted):
    owner = admitted.owner
    with owner.metadata_writer().open(runtime=owner) as writer:
        ac_a = writer.mutate(lambda site: site.save_device("AC A", kind="ac", primary_address="192.0.2.10"))
        ac_b = writer.mutate(lambda site: site.save_device("AC B", kind="ac", primary_address="192.0.2.20"))
        ac_c = writer.mutate(lambda site: site.save_device("AC C", kind="ac", primary_address="192.0.2.30"))
        ap = writer.mutate(lambda site: site.save_device("AP", kind="fit_ap"))
        writer.mutate(lambda site: site.enroll_fit_ap(ap, ac_a))
    detail_path = f"/api/v2/integer/catalog/devices/{ap}"
    path = f"{detail_path}/fit-ap-controller"
    scope = {"site_id": "8", "requested_launch_id": owner.launch_id}
    headers = {"x-netconsole-session": "a" * 32}

    def selection(ac, name, address, displayed_assignment):
        previous, period = displayed_assignment
        return {
            "ap_name": "AP", "ap_org_id": None, "ac_id": str(ac), "ac_name": name, "ac_org_id": None,
            "ac_primary_address": address, "ac_backup_address": None,
            "expected_ac_id": str(previous), "expected_assignment_period": period,
        }

    with catalog.open_v2_persistent_catalog(
        owner.enrollment, session_token="a" * 32, launch_id=owner.launch_id, runtime_admission=owner,
        live_static_enrollment=owner.live_static_enrollment,
    ) as app, TestClient(app) as client:
        def assignment():
            result = client.get(detail_path, params={"site_id": "8", "inventory": "true"}, headers=headers)
            assert result.status_code == 200, result.text
            return result.json()["controller_id"], result.json()["controller_assignment_period"]

        def replace(payload):
            return client.put(path, params=scope, headers=headers, json=payload)

        original = assignment()
        assert original == (ac_a, "0")
        stale = selection(ac_c, "AC C", "192.0.2.30", original)
        changed = replace(selection(ac_b, "AC B", "192.0.2.20", original))
        assert changed.status_code == 200, changed.text
        next_assignment = assignment()
        assert next_assignment == (ac_b, "1")
        changed = replace(selection(ac_a, "AC A", "192.0.2.10", next_assignment))
        assert changed.status_code == 200, changed.text
        rejected = replace(stale)
        assert rejected.status_code == 409, rejected.text
        latest = assignment()
        assert latest == (ac_a, "2")
        no_change = replace(selection(ac_a, "AC A", "192.0.2.10", latest))
        assert no_change.status_code == 400, no_change.text
        assert assignment() == latest

        replacement = selection(ac_c, "AC C", "192.0.2.30", latest)
        with ThreadPoolExecutor(max_workers=2) as pool:
            competing = list(pool.map(replace, (replacement, replacement)))
        assert sorted(result.status_code for result in competing) == [200, 409], [result.text for result in competing]
        assert assignment() == (ac_c, "3")

        large_period = JSON_MAX_SAFE_ID + 2
        with owner.metadata_writer().open(runtime=owner) as writer:
            def seed_large_period(site):
                with closing(site._open("static", writable=True)) as db, db:
                    db.execute("UPDATE fit_ap_assignment_periods SET assignment_period=? WHERE fit_ap_id=?", (large_period, ap))

            writer.mutate(seed_large_period)
        latest = assignment()
        assert latest == (ac_c, str(large_period))
        changed = replace(selection(ac_a, "AC A", "192.0.2.10", latest))
        assert changed.status_code == 200, changed.text
        assert assignment() == (ac_a, str(large_period + 1))


@pytest.mark.parametrize("is_replacement", [False, True], ids=["register", "replace"])
def test_fit_ap_controller_write_cannot_acknowledge_a_later_assignment(admitted, monkeypatch, is_replacement):  # noqa: F811
    owner = admitted.owner
    with owner.metadata_writer().open(runtime=owner) as writer:
        ac_a = writer.mutate(lambda site: site.save_device("AC A", kind="ac", primary_address="192.0.2.10"))
        ac_b = writer.mutate(lambda site: site.save_device("AC B", kind="ac", primary_address="192.0.2.20"))
        ap = writer.mutate(lambda site: site.save_device("AP", kind="fit_ap"))
        if is_replacement:
            writer.mutate(lambda site: site.enroll_fit_ap(ap, ac_a))

    original_hold_site = owner.hold_site
    mutation_period = int(is_replacement)

    @contextmanager
    def resume_after_other_controller_writes(**kwargs):
        # Inject two approved writes in the gap between the handler's mutation and readback.
        owner.hold_site = original_hold_site
        with owner.metadata_writer().open(runtime=owner) as writer:
            writer.mutate(lambda site: replace_fit_ap_controller(
                site, ap, "AP", None, ac_a, "AC A", None, "192.0.2.10", None,
                expected_ac_id=ac_b, expected_assignment_period=mutation_period,
            ))
            writer.mutate(lambda site: replace_fit_ap_controller(
                site, ap, "AP", None, ac_b, "AC B", None, "192.0.2.20", None,
                expected_ac_id=ac_a, expected_assignment_period=mutation_period + 1,
            ))
        with original_hold_site(**kwargs) as held:
            yield held

    mutation = (fit_ap_assignment.replace_fit_ap_controller if is_replacement
                else fit_ap_assignment.register_fit_ap_controller)

    def arm_readback_race(*args, **kwargs):
        result = mutation(*args, **kwargs)
        monkeypatch.setattr(owner, "hold_site", resume_after_other_controller_writes)
        return result

    monkeypatch.setattr(fit_ap_assignment, mutation.__name__, arm_readback_race)
    payload = {
        "ap_name": "AP", "ap_org_id": None, "ac_id": str(ac_b), "ac_name": "AC B", "ac_org_id": None,
        "ac_primary_address": "192.0.2.20", "ac_backup_address": None,
    }
    if is_replacement:
        payload.update(expected_ac_id=str(ac_a), expected_assignment_period="0")
    with catalog.open_v2_persistent_catalog(
        owner.enrollment, session_token="a" * 32, launch_id=owner.launch_id, runtime_admission=owner,
        live_static_enrollment=owner.live_static_enrollment,
    ) as app, TestClient(app) as client:
        detail_path = f"/api/v2/integer/catalog/devices/{ap}"
        result = client.request(
            "PUT" if is_replacement else "POST", f"{detail_path}/fit-ap-controller",
            params={"site_id": "8", "requested_launch_id": owner.launch_id},
            headers={"x-netconsole-session": "a" * 32}, json=payload,
        )
        assert result.status_code == 409, result.text
        assert result.json()["detail"] == "FIT-AP controller readback mismatch"

    restarted = admitted.admission()
    with restarted.hold_site() as (site, _, __), closing(site._open("static")) as db:
        assert db.execute("SELECT ac_id FROM fit_ap_ac WHERE fit_ap_id=?", (ap,)).fetchone() == (ac_b,)
        assert db.execute("SELECT assignment_period FROM fit_ap_assignment_periods WHERE fit_ap_id=?", (ap,)).fetchone() == (
            mutation_period + 2,
        )


@pytest.mark.parametrize(
    ("return_to_original", "check_late_publish", "retire"),
    [(False, False, False), (True, False, False), (True, True, False), (False, False, True)],
    ids=["new-controller", "return-to-original-controller", "late-publish-after-new-capture", "retired-ap"],
)
def test_reassignment_preserves_prior_optical_raw_and_history(admitted, monkeypatch, return_to_original, check_late_publish, retire):
    owner = admitted.owner
    with owner.metadata_writer().open(runtime=owner) as writer:
        old_ac = writer.mutate(lambda site: site.save_device("Old AC", kind="ac", primary_address="192.0.2.10"))
        new_ac = writer.mutate(lambda site: site.save_device("New AC", kind="ac", primary_address="192.0.2.20"))
        ap = writer.mutate(lambda site: site.save_device("AP", kind="fit_ap"))
        address = writer.mutate(lambda site: site.register_management_address(ap, "PRIMARY", "192.0.2.30"))
        backup = writer.mutate(lambda site: site.register_management_address(ap, "BACKUP", "192.0.2.31"))
        writer.mutate(lambda site: site.enroll_fit_ap(ap, old_ac))
        other_ap = writer.mutate(lambda site: site.save_device("Other AP", kind="fit_ap"))
        other_address = writer.mutate(lambda site: site.register_management_address(other_ap, "PRIMARY", "192.0.2.32"))
        writer.mutate(lambda site: site.enroll_fit_ap(other_ap, old_ac))
    update_file = lambda path, data: path.write_bytes(data)
    monkeypatch.setattr(local_source, "_write_marker_handle", update_file)
    monkeypatch.setattr(runtime_admission, "_write_marker_handle", update_file)
    for module in (native_optical, optical):
        monkeypatch.setattr(module, "pin_persistent_windows_root", runtime_admission.pin_persistent_windows_root)
    monkeypatch.setattr(optical, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    from netconsole.application.rail_transit import v2_persistent_fit_ap as fit_ap
    monkeypatch.setattr(fit_ap, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    publish = optical._publish_approved_empty_pair
    monkeypatch.setattr(optical, "_publish_approved_empty_pair", lambda *args, **kwargs: publish(
        *args, **kwargs, write_and_flush=update_file,
    ))
    calls = []

    class Host:
        def __init__(self, address):
            self.host = address

        def send_command_timing(self, command, **_kwargs):
            assert command == "display transceiver diagnosis interface"
            calls.append(self.host)
            rx_dbm = -8.75 if calls.count(self.host) > 1 else -7.55
            return (
                "GigabitEthernet1/0/2 transceiver diagnostic information:\r\n"
                "Current diagnostic parameters:\r\n"
                "Temp.(C) Voltage(V) Bias(mA) RX power(dBm) TX power(dBm)\r\n"
                f"43       3.31       6.10     {rx_dbm}         -6.09\r\n"
            )

    @contextmanager
    def open_session(slot, *, credential_provider, **_kwargs):
        assert credential_provider(slot.target).target == slot.target
        yield Host(slot.target.approved_address)

    monkeypatch.setattr(native_optical, "open_native_fit_ap_ssh_session", open_session)
    owner.register_local_source(ap, address)
    budget = ResourceBudget()
    coordinator = ProductRuntimeOpticalCoordinator(
        owner, "FIT_AP_OPTICAL", budget=budget, sample=lambda: ResourceSample(budget.disk_soft_bytes + 1),
    )
    token = "b" * 32
    dispatch = "c" * 32
    start = time_ns()
    scope = {"site_id": "8", "requested_launch_id": owner.launch_id}
    headers = {"x-netconsole-session": token}
    optical_query = {**scope, "fit_ap_id": str(ap), "address_id": str(address)}
    other_query = {**scope, "fit_ap_id": str(other_ap), "address_id": str(other_address)}
    optical_path = "/api/v2/integer/catalog/fit-ap-optical"
    relation_path = f"/api/v2/integer/catalog/devices/{ap}/fit-ap-controller"
    replacement = {
        "ap_name": "AP", "ap_org_id": None, "ac_id": str(new_ac), "ac_name": "New AC", "ac_org_id": None,
        "ac_primary_address": "192.0.2.20", "ac_backup_address": None,
        "expected_ac_id": str(old_ac), "expected_assignment_period": "0",
    }
    with catalog.open_v2_persistent_catalog(
        owner.enrollment, session_token=token, launch_id=owner.launch_id, runtime_admission=owner,
        live_static_enrollment=owner.live_static_enrollment, runtime_finite_owners={"FIT_AP_OPTICAL": coordinator},
    ) as app, TestClient(app) as client:
        prepared = coordinator.prepare(ap, address, dispatch)
        blocked = client.put(relation_path, params=scope, headers=headers, json=replacement)
        assert blocked.status_code == 409 and not calls
        coordinator.provide(dispatch, prepared, 22, "fixture", "fixture")
        capture = client.post(optical_path + "/collect", params=optical_query,
                              headers={**headers, "x-netconsole-optical-request": dispatch})
        assert capture.status_code == 200 and capture.json()["status"] == "observed", capture.text
        task_id = capture.json()["task_id"]
        initial = client.get(optical_path, params=optical_query, headers=headers)
        assert initial.status_code == 200, initial.text
        first, = initial.json()["items"]
        with owner.hold_site() as (site, _, __), closing(site._open("dynamic")) as db:
            old_current = db.execute(_READ, (ap, address, first["interface"])).fetchone()
        assert old_current is not None
        raw_path = f"/api/v2/integer/collection-history/{task_id}/raw"
        before_raw = client.get(raw_path, params=scope, headers=headers)
        assert before_raw.status_code == 200
        other_dispatch = "a" * 32
        prepared = coordinator.prepare(other_ap, other_address, other_dispatch)
        coordinator.provide(other_dispatch, prepared, 22, "fixture", "fixture")
        capture = client.post(optical_path + "/collect", params=other_query,
                              headers={**headers, "x-netconsole-optical-request": other_dispatch})
        assert capture.status_code == 200 and capture.json()["status"] == "observed", capture.text
        unaffected = client.get(optical_path, params=other_query, headers=headers)
        assert unaffected.status_code == 200 and len(unaffected.json()["items"]) == 1, unaffected.text
        other_domains = {p: p.read_bytes() for p in admitted.site.directory.glob("*.sqlite3") if p.name != "static.sqlite3"}
        changed = client.put(relation_path, params=scope, headers=headers, json=replacement)
        assert changed.status_code == 200 and changed.json()["ac_id"] == new_ac, changed.text
        assert all(p.read_bytes() == content for p, content in other_domains.items())
        assert client.get(optical_path, params=optical_query, headers=headers).json()["items"] == []
        after_raw = client.get(raw_path, params=scope, headers=headers)
        assert after_raw.status_code == 200 and after_raw.content == before_raw.content
        assert after_raw.headers["X-NetConsole-Raw-Receipt-SHA256"] == before_raw.headers["X-NetConsole-Raw-Receipt-SHA256"]
        if return_to_original:
            restored = client.put(relation_path, params=scope, headers=headers, json=replacement | {
                "ac_id": str(old_ac), "ac_name": "Old AC", "ac_primary_address": "192.0.2.10",
                "expected_ac_id": str(new_ac), "expected_assignment_period": "1",
            })
            assert restored.status_code == 200 and restored.json()["ac_id"] == old_ac, restored.text
        if retire:
            retired = client.post(
                "/api/v2/integer/catalog/devices/batch-retire", params=scope, headers=headers,
                json={"targets": [{"device_id": str(ap), "name": "AP", "kind": "fit_ap", "org_id": None,
                                   "primary_address": "192.0.2.30", "backup_address": "192.0.2.31"}]},
            )
            assert retired.status_code == 200 and retired.json()["device_ids"] == [ap], retired.text
            assert all(p.read_bytes() == content for p, content in other_domains.items())

    expected_controller = old_ac if return_to_original else new_ac
    reopened = admitted.admission()
    restarted = runtime_admission.ProductRuntimeAdmission(admitted.selection, reopened._receipt, "e" * 32)
    cold_scope = scope | {"requested_launch_id": restarted.launch_id}
    cold_optical_query = optical_query | cold_scope
    cold_coordinator = ProductRuntimeOpticalCoordinator(
        restarted, "FIT_AP_OPTICAL", budget=budget, sample=lambda: ResourceSample(budget.disk_soft_bytes + 1),
    )
    with catalog.open_v2_persistent_catalog(
        restarted.enrollment, session_token=token, launch_id=restarted.launch_id, runtime_admission=restarted,
        live_static_enrollment=restarted.live_static_enrollment, runtime_finite_owners={"FIT_AP_OPTICAL": cold_coordinator},
    ) as app, TestClient(app) as client:
        detail = client.get(relation_path.removesuffix("/fit-ap-controller"),
                            params={"site_id": "8", "inventory": "true"}, headers=headers)
        assert detail.status_code == 200 and detail.json()["controller_id"] == expected_controller, detail.text
        assert detail.json()["device"]["retired"] is retire
        assert detail.json()["controller_assignment_period"] == ("2" if return_to_original else "1")
        history = client.get(optical_path + "/local-history", params={
            **cold_optical_query, "from_ns": str(start), "before_ns": str(time_ns()),
        }, headers=headers)
        assert history.status_code == 200, history.text
        row, = history.json()["items"]
        assert row["task_id"] == task_id and row["ac_id"] == old_ac and row["observations"][0]["rx_dbm"] == -7.55
        raw = optical_path + f"/local-history/{task_id}/raw"
        raw_query = cold_optical_query | {
            "session_id": str(row["session_id"]), "ac_id": str(row["ac_id"]),
            "receipt_sha256": row["raw_receipt_sha256"],
        }
        assert client.get(raw_path, params=cold_scope, headers=headers).status_code == 403
        assert client.get(raw, params=raw_query).status_code == 401
        assert client.get(raw, params=raw_query | {"requested_launch_id": "f" * 32}, headers=headers).status_code == 409
        assert client.get(raw, params=[*raw_query.items(), ("ac_id", str(old_ac))], headers=headers).status_code == 400
        for wrong_scope in (
            {"ac_id": str(new_ac)}, {"address_id": str(backup)},
            {"session_id": str(int(row["session_id"]) + 1)}, {"receipt_sha256": "0" * 64},
        ):
            assert client.get(raw, params=raw_query | wrong_scope, headers=headers).status_code == 404
        raw_replay = client.get(raw, params=raw_query, headers=headers)
        assert raw_replay.status_code == 200 and raw_replay.content == before_raw.content
        assert raw_replay.headers["Cache-Control"] == "no-store"
        assert raw_replay.headers["X-NetConsole-Raw-Receipt-SHA256"] == row["raw_receipt_sha256"]
        assert raw_replay.headers["X-NetConsole-Raw-Payload-SHA256"] == sha256(before_raw.content).hexdigest()
        if retire:
            assert client.get(optical_path, params=cold_optical_query, headers=headers).status_code == 403
            assert calls == ["192.0.2.30", "192.0.2.32"]
            return
        with restarted.hold_site() as (site, _, __):
            item = read_collection_history_task(site, int(task_id))
        stored_raw = admitted.site.directory / "raw" / item.raw_locator
        stored_receipt = stored_raw.with_suffix(".receipt").read_bytes()
        legacy_receipt = json.loads(stored_receipt)
        assert legacy_receipt["schema"] == 1 and sha256(stored_receipt).hexdigest() == row["raw_receipt_sha256"]
        try:
            stored_raw.write_bytes(raw_replay.content + b"tampered")
            assert client.get(raw, params=raw_query, headers=headers).status_code == 503
        finally:
            stored_raw.write_bytes(raw_replay.content)
        if not check_late_publish:
            before_fresh_capture = client.get(optical_path, params=cold_optical_query, headers=headers)
            assert before_fresh_capture.status_code == 200, before_fresh_capture.text
            assert before_fresh_capture.json()["items"] == []
        other_current = client.get(optical_path, params=other_query | cold_scope, headers=headers)
        assert other_current.status_code == 200, other_current.text
        assert other_current.json()["items"] == unaffected.json()["items"]
        next_dispatch = "d" * 32
        prepared = cold_coordinator.prepare(ap, address, next_dispatch)
        cold_coordinator.provide(next_dispatch, prepared, 22, "fixture", "fixture")
        capture = client.post(optical_path + "/collect", params=cold_optical_query,
                              headers={**headers, "x-netconsole-optical-request": next_dispatch})
        assert capture.status_code == 200 and capture.json()["status"] == "observed", capture.text
        current = client.get(optical_path, params=cold_optical_query, headers=headers)
        assert current.status_code == 200 and current.json()["items"][0]["ac_id"] == expected_controller
        assert current.json()["items"][0]["rx_dbm"] == -8.75
        with restarted.hold_site() as (site, _, __):
            fresh_task_id = capture.json()["task_id"]
            fresh_item = read_collection_history_task(site, int(fresh_task_id))
        fresh_receipt = (admitted.site.directory / "raw" / fresh_item.raw_locator).with_suffix(".receipt").read_bytes()
        assert json.loads(fresh_receipt)["assignment_period"] == (2 if return_to_original else 1)
        assert sha256(fresh_receipt).hexdigest() == fresh_item.raw_receipt_sha256
        fresh_replay = client.get(optical_path + f"/local-history/{fresh_task_id}/raw", headers=headers, params={
            **cold_optical_query, "session_id": str(fresh_item.session_id), "ac_id": str(expected_controller),
            "receipt_sha256": fresh_item.raw_receipt_sha256,
        })
        assert fresh_replay.status_code == 200 and b"-8.75" in fresh_replay.content, fresh_replay.text
        if check_late_publish:
            # Exercise the publication boundary with a prior-period witness
            # whose time would otherwise let it replace the fresh interface.
            late = old_current[:6] + (time_ns(),) + old_current[7:]
            with restarted.hold_site() as (site, _, __):
                try:
                    _publish_verified_fit_ap_optical(site, (late,))
                except PermissionError:
                    pass
            after_late = client.get(optical_path, params=cold_optical_query, headers=headers)
            assert after_late.status_code == 200 and after_late.json() == current.json(), after_late.text
    assert calls == ["192.0.2.30", "192.0.2.32", "192.0.2.30"]


def test_trackside_hides_prior_fit_ap_optical_after_assignment_cycle(isolated):
    site = initialize_integer_site(isolated, 8)
    line = site.register_organization("Example line", "line")
    site.register_site_profile("Example site", line)
    ac_a = site.save_device("AC A", kind="ac", primary_address="192.0.2.10")
    ac_b = site.save_device("AC B", kind="ac", primary_address="192.0.2.20")
    ap = site.save_device("AP", kind="fit_ap")
    address = site.register_management_address(ap, "PRIMARY", "192.0.2.30")
    site.enroll_fit_ap(ap, ac_a)
    source = site.register_source("Collector")
    generation = site.enroll_source_generation(source)
    site.bind_source_device(SourceDeviceKey(source, generation, 1), ap)
    site.bind_source_device(SourceDeviceKey(source, generation, 2), ac_a)
    original = _ReadOnlySite(site.directory, site.site_id, Event())
    legacy = export_static_catalog(original, site_id=site.site_id)
    assert legacy == site.export_static_snapshot(include_site_profile=True)
    assert _publish_verified_fit_ap_optical(original, ((
        ap, address, "ge1/0/2", ac_a, source, generation, 100, -7.55, -6.09, "unknown", "unknown", "c" * 64,
    ),))
    observed, = read_trackside_ap_business(original)["items"]
    assert observed["ap_optical_state"] == "observed" and observed["ap_rx_power"] == -7.55

    replace_fit_ap_controller(site, ap, "AP", None, ac_b, "AC B", None, "192.0.2.20", None, expected_ac_id=ac_a, expected_assignment_period=0)
    replace_fit_ap_controller(site, ap, "AP", None, ac_a, "AC A", None, "192.0.2.10", None, expected_ac_id=ac_b, expected_assignment_period=1)
    reopened = _ReadOnlySite(site.directory, site.site_id, Event())
    row, = read_trackside_ap_business(reopened)["items"]
    assert row["ap_optical_state"] == "not_observed" and row["ap_rx_power"] is None
    versioned = export_static_catalog(reopened, site_id=site.site_id)
    assert versioned == site.export_static_snapshot(include_site_profile=True)
    legacy_records = json.loads(legacy)["records"]
    versioned_records = json.loads(versioned)["records"]
    assert versioned_records.pop("fit_ap_assignment_periods") == [{"fit_ap_id": ap, "assignment_period": 2}]
    assert versioned_records == legacy_records

    with pytest.raises(ValueError, match="cannot change an existing FIT-AP assignment period"):
        compare_static_upgrade(versioned, legacy, site_id=site.site_id, allow_existing=True)
    reconstruction = isolated / "reconstruction"
    reconstruction.mkdir()
    rebuilt = initialize_integer_site_from_snapshot(reconstruction, site.site_id, versioned)
    assert rebuilt.export_static_snapshot(include_site_profile=True) == versioned
    new_device = rebuilt.save_device("Independent switch", kind="switch")
    expanded = rebuilt.export_static_snapshot(include_site_profile=True)
    _, following, delta = compare_static_upgrade(versioned, expanded, site_id=site.site_id, allow_existing=False)
    assert following.records["fit_ap_assignment_periods"] == ({"fit_ap_id": ap, "assignment_period": 2},)
    assert {table for table, records in delta.items() if records} == {"devices"}
    assert delta["devices"][0]["device_id"] == new_device
    assert create_static_upgrade(versioned, expanded, site_id=site.site_id)
