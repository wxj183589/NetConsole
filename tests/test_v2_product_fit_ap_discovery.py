"""AC collection, explicit Product registration and Static recovery on isolated SQLite."""

from contextlib import closing, contextmanager
from hashlib import sha256
import json
import sqlite3
from types import SimpleNamespace

from fastapi.testclient import TestClient
import pytest

from netconsole.application.rail_transit import v2_persistent_ac_resources as raw
from netconsole.application.rail_transit import v2_persistent_fit_ap_resources as capture
from netconsole.application.rail_transit.v2_static_catalog_upgrade import create_static_upgrade
from netconsole.backend import v2_persistent_catalog as catalog
from netconsole.backend import v2_product_ac_resources_approval as fixed
from netconsole.backend import v2_product_first_run as first_run
from netconsole.backend import v2_product_runtime_admission as admission_module
from netconsole.backend import v2_product_static_publication as publication
from netconsole.backend.v2_persistent_catalog_writer import PersistentCatalogWriteSession, _static_snapshot
from netconsole.backend.v2_product_runtime_ac_resources import ProductRuntimeAcResourceCoordinator
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample
from netconsole.core.v2_static_snapshot_validation import preflight_static_snapshot
from netconsole.repositories import v2_integer_foundation as foundation
from netconsole.repositories import v2_persistent_fit_ap_discovery as repository
from netconsole.repositories.v2_persistent_collection_tasks import read_collection_raw_evidence
from netconsole.repositories.v2_persistent_device_metadata import write_device_metadata
from netconsole.repositories.v2_persistent_fit_ap_point_metadata import write_fit_ap_point_metadata
from netconsole.repositories.v2_persistent_rail_placement import add_rail_placement
from netconsole.storage import v2_catalog_operator_receipt as controls
from test_v2_product_runtime_ac_resources import _OUTPUTS
from test_v2_runtime_metadata_write import _configure_native_fit_ap_fixture, admitted  # noqa: F401


_CATALOG = "/api/v2/integer/catalog"
_AC_RESOURCES = _CATALOG + "/ac-fit-ap-resources"
_HEADERS = {"x-netconsole-session": "a" * 32}
_AC_IP = "192.0.2.20"
_AP_IP = "192.0.2.41"
_AP_MAC = "001122334455"


def _stores(site):
    result = {}
    for domain in ("static", "dynamic", "tasks", "history"):
        with closing(site._open(domain)) as db:
            result[domain] = tuple(db.iterdump())
    return result


def _canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


@contextmanager
def _open_discovery(owner, ac_id, address_id):
    budget = ResourceBudget()
    ac = ProductRuntimeAcResourceCoordinator(owner, "AC_FIT_AP_RESOURCES", budget=budget,
        sample=lambda: ResourceSample(budget.disk_soft_bytes + 1))
    query = {"site_id": "8", "requested_launch_id": owner.launch_id}
    address_scope = {"ac_id": str(ac_id), "address_id": str(address_id)}
    with catalog.open_v2_persistent_catalog(
        owner.enrollment, session_token="a" * 32, launch_id=owner.launch_id,
        runtime_admission=owner, live_static_enrollment=owner.live_static_enrollment,
        runtime_finite_owners={"AC_FIT_AP_RESOURCES": ac},
    ) as app, TestClient(app) as client:
        def collect(request_id):
            prepared = ac.prepare(ac_id, address_id, request_id)
            ac.provide(request_id, prepared, 22, "fixture", "synthetic")
            response = client.post(_AC_RESOURCES + "/collect", params=query | address_scope,
                                   headers=_HEADERS | {"x-netconsole-ac-resource-request": request_id})
            assert response.status_code == 200 and response.json()["status"] == "observed", response.text
            current = client.get(_AC_RESOURCES, params=query | address_scope, headers=_HEADERS).json()
            ap, = current["items"]
            proof = {key: str(current[key]) for key in ("source_id", "generation_id", "observed_at_ns", "evidence")}
            selection = {key: ap[key] for key in ("ap_name", "ap_mac", "ap_ip", "serial_number")}
            return int(response.json()["task_id"]), address_scope | {"role": "PRIMARY", "address": _AC_IP} | proof | selection

        def register(body):
            return client.post(_AC_RESOURCES + "/register", params=query, headers=_HEADERS, json=body)

        yield client, query, collect, register


@pytest.fixture
def discovered(admitted, monkeypatch):  # noqa: F811
    owner = admitted.owner
    with owner.metadata_writer().open(runtime=owner) as writer:
        ac_id = writer.mutate(lambda site: site.save_device("AC fixture", kind="ac", primary_address=_AC_IP))
        other_ac = writer.mutate(lambda site: site.save_device("Other AC", kind="ac", primary_address="192.0.2.21"))
    with closing(admitted.site._open("static")) as db:
        address_id, = db.execute("SELECT address_id FROM management_addresses WHERE device_id=?", (ac_id,)).fetchone()
    _configure_native_fit_ap_fixture(monkeypatch)
    owner.register_local_source(ac_id, address_id)
    for module in (raw, fixed):
        monkeypatch.setattr(module, "pin_persistent_windows_root", admission_module.pin_persistent_windows_root)
    monkeypatch.setattr(raw, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    monkeypatch.setattr(capture, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    publish = raw._publish_approved_empty_pair
    monkeypatch.setattr(raw, "_publish_approved_empty_pair", lambda *args, **kwargs: publish(
        *args, **kwargs, write_and_flush=lambda path, payload: path.write_bytes(payload),
    ))
    outputs = dict(_OUTPUTS)

    @contextmanager
    def ssh(*_args, **_kwargs):
        yield SimpleNamespace(host=_AC_IP, send_command_timing=lambda command, **_opts: outputs[command])

    monkeypatch.setattr(fixed, "open_native_ac_resource_ssh_session", ssh)
    with _open_discovery(owner, ac_id, address_id) as (client, query, collect, register):
        yield SimpleNamespace(site=admitted.site, owner=owner, admission=admitted.admission, control=admitted.control,
            marker=admitted.marker, receipt_path=admitted.receipt_path,
            selection=admitted.selection, ac_id=ac_id, address_id=address_id, other_ac=other_ac,
            client=client, query=query, collect=collect, register=register, outputs=outputs)


def test_discovered_ap_registration_is_exact_and_idempotent(discovered):
    f = discovered
    _, stale = f.collect("b" * 32)
    task_id, picked = f.collect("c" * 32)
    before = _stores(f.site)
    receipt_before = f.owner.static_receipt
    with f.owner.hold_site() as (site, _, __):
        original_evidence = read_collection_raw_evidence(site, task_id)
    for invalid in (stale, picked | {"ac_id": str(f.other_ac)}, picked | {"address": "192.0.2.21"},
                    picked | {"role": "BACKUP"}, picked | {"ap_mac": "0011-2233-4400"},
                    picked | {"serial_number": "SN-99"}, picked | {"generation_id": "999"}):
        rejected = f.register(invalid)
        assert rejected.status_code == 409, rejected.text
    missing_auth = f.client.post(_AC_RESOURCES + "/register", params=f.query, json=picked)
    assert missing_auth.status_code == 401
    _, _, receipt = original_evidence
    raw_path = f.site.directory / "raw" / original_evidence[0].raw_locator
    original_payload = raw_path.read_bytes()
    raw_path.write_bytes(original_payload + b"x")
    try:
        assert f.register(picked).status_code == 409
    finally:
        raw_path.write_bytes(original_payload)
    assert _stores(f.site) == before and f.owner.static_receipt == receipt_before

    created = f.register(picked)
    assert created.status_code == 200, created.text
    body = created.json()
    assert body["status"] == "registered"
    ap, address = int(body["device_id"]), int(body["address_id"])
    assert ap > 0 and address > 0
    inventory = f.client.get(f"{_CATALOG}/devices/{f.ac_id}", params={"site_id": "8", "inventory": "true"}, headers=_HEADERS)
    assert inventory.status_code == 200, inventory.text
    row, = inventory.json()["fit_aps"]["items"]
    assert (int(row["device_id"]), row["primary_address"]) == (ap, _AP_IP)
    current = _stores(f.site)
    assert all(current[domain] == before[domain] for domain in ("dynamic", "tasks", "history"))
    receipt_after = f.owner.static_receipt
    assert receipt_after != receipt_before

    repeated = f.register(picked)
    assert repeated.status_code == 200 and repeated.json() == body | {"status": "already_registered"}, repeated.text
    assert _stores(f.site) == current and f.owner.static_receipt == receipt_after
    cold = f.admission()
    with cold.hold_site() as (site, _, __), closing(site._open("static")) as db:
        assert read_collection_raw_evidence(site, task_id) == original_evidence
        assert db.execute("SELECT name,kind FROM devices WHERE device_id=?", (ap,)).fetchone() == ("AP-01", "fit_ap")
        assert db.execute("SELECT role,address FROM management_addresses WHERE address_id=? AND device_id=?",
                          (address, ap)).fetchone() == ("PRIMARY", _AP_IP)
        assert db.execute("SELECT ac_id FROM fit_ap_ac WHERE fit_ap_id=?", (ap,)).fetchone() == (f.ac_id,)
        start, = db.execute("SELECT effective_from_ns FROM fit_ap_controller_transitions WHERE fit_ap_id=? AND ac_id=?",
                            (ap, f.ac_id)).fetchone()
        mac, proof, effective = db.execute(
            "SELECT mac,evidence_reference,effective_from_ns FROM fit_ap_mac_periods WHERE fit_ap_id=?", (ap,),
        ).fetchone()
        assert mac == _AP_MAC and sha256(receipt).hexdigest() in proof and effective >= start
        archived = db.execute("SELECT vendor,model,serial,source,updated_at_ns FROM device_metadata WHERE device_id=?",
                              (ap,)).fetchone()
        assert archived[:4] == ("H3C", None, picked["serial_number"], "USER_CONFIRMED")
        assert raw._read_fit_ap_archive_scope(site, f.ac_id) == {
            raw.fit_ap_serial_fingerprint(picked["serial_number"]): (ap, archived[4], 0),
        }
    assert sha256(_static_snapshot(f.site)).hexdigest() == cold.static_receipt.static_snapshot_sha256

    f.outputs.update({key: value.replace(_AP_IP, "192.0.2.42") for key, value in f.outputs.items()})
    _, moved_mac = f.collect("d" * 32)
    at_conflict = _stores(f.site)
    assert f.register(moved_mac).status_code == 409
    assert _stores(f.site) == at_conflict


def test_first_registered_fit_ap_detail_requires_its_verified_mac(discovered, monkeypatch):
    f = discovered
    _, initial = f.collect("b" * 32)
    registered = f.register(initial)
    assert registered.status_code == 200, registered.text
    ap = int(registered.json()["device_id"])
    scope = f.query | {"ac_id": str(f.ac_id), "address_id": str(f.address_id), "fit_ap_id": str(ap)}
    path = _AC_RESOURCES + "/detail"
    _, confirmed = f.collect("c" * 32)
    normal = f.client.get(path, params=scope, headers=_HEADERS)
    assert normal.status_code == 200 and normal.json()["status"] == "observed", normal.text
    assert normal.json()["resource"]["ap_mac"].replace("-", "") == _AP_MAC
    from netconsole.backend import v2_product_runtime_ac_resources as runtime_resources
    before = _stores(f.site)
    with monkeypatch.context() as fault:
        # Missing read-side identity must not be repaired from a name or IP.
        fault.setattr(runtime_resources, "read_capture_fit_ap_identity_periods", lambda *_: {})
        missing = f.client.get(path, params=scope, headers=_HEADERS)
    assert missing.status_code == 200 and missing.json()["status"] == "unknown", missing.text
    assert missing.json()["resource"] is None and _stores(f.site) == before
    f.outputs.update({key: value.replace("0011-2233-4455", "0011-2233-4466")
                      for key, value in f.outputs.items()})
    task, changed = f.collect("d" * 32)
    assert changed["ap_name"] == confirmed["ap_name"] and changed["serial_number"] == confirmed["serial_number"]
    with f.owner.hold_site() as (site, _, __):
        original = read_collection_raw_evidence(site, task)
    stored = _stores(f.site)
    response = f.client.get(path, params=scope, headers=_HEADERS)
    assert response.status_code == 200 and response.json()["status"] == "unknown", response.text
    assert response.json()["resource"] is None
    assert _stores(f.site) == stored
    with f.owner.hold_site() as (site, _, __):
        assert read_collection_raw_evidence(site, task) == original


def test_discovered_ap_registration_rejects_address_collision(discovered):
    f = discovered
    with f.owner.metadata_writer().open(runtime=f.owner) as writer:
        writer.mutate(lambda site: site.save_device("Already reserved", kind="switch", primary_address=_AP_IP))
    _, picked = f.collect("c" * 32)
    before = _stores(f.site)
    receipt = f.owner.static_receipt
    result = f.register(picked)
    assert result.status_code == 409 and "同一地址" in result.json()["detail"], result.text
    assert _stores(f.site) == before and f.owner.static_receipt == receipt


def test_registered_fit_ap_dhcp_change_requires_current_ac_evidence_and_reads_back(discovered):
    f = discovered
    _, initial = f.collect("b" * 32)
    registered = f.register(initial)
    assert registered.status_code == 200, registered.text
    fit_ap_id, old_address_id = (int(registered.json()[key]) for key in ("device_id", "address_id"))

    f.outputs.update({key: value.replace(_AP_IP, "192.0.2.42") for key, value in f.outputs.items()})
    _, current = f.collect("c" * 32)
    scope = current | {
        "fit_ap_id": str(fit_ap_id), "expected_address_id": str(old_address_id),
        "expected_address": _AP_IP, "replacement_address": "192.0.2.42",
    }
    path = _AC_RESOURCES + "/change-address"
    before_mismatch = _stores(f.site)
    mismatch = f.client.post(path, params=f.query, headers=_HEADERS,
                             json=scope | {"replacement_address": "192.0.2.43"})
    assert mismatch.status_code == 400, mismatch.text
    assert _stores(f.site) == before_mismatch
    changed = f.client.post(path, params=f.query, headers=_HEADERS, json=scope)
    assert changed.status_code == 200, changed.text
    successor_id = int(changed.json()["address_id"])
    assert successor_id > old_address_id
    after_change = _stores(f.site)
    receipt_after_change = f.owner.static_receipt
    repeated = f.client.post(path, params=f.query, headers=_HEADERS, json=scope)
    assert repeated.status_code == 200 and repeated.json() == changed.json(), repeated.text
    assert _stores(f.site) == after_change and f.owner.static_receipt == receipt_after_change

    for invalid in (
        scope | {"expected_address_id": str(f.address_id)},
        scope | {"generation_id": "999"},
        scope | {"ap_mac": "001122334400"},
    ):
        before = _stores(f.site)
        receipt = f.owner.static_receipt
        rejected = f.client.post(path, params=f.query, headers=_HEADERS, json=invalid)
        assert rejected.status_code == 409, rejected.text
        assert _stores(f.site) == before and f.owner.static_receipt == receipt

    with f.admission().hold_site() as (site, _, __), closing(site._open("static")) as db:
        rows = db.execute(
            "SELECT address_id,address FROM management_addresses WHERE device_id=? ORDER BY address_id",
            (fit_ap_id,),
        ).fetchall()
        assert rows == [(old_address_id, _AP_IP), (successor_id, "192.0.2.42")]
        periods = db.execute(
            "SELECT address_id,opened_at_ns,closed_at_ns,successor_address_id "
            "FROM management_address_periods WHERE address_id IN (?,?) ORDER BY address_id",
            (old_address_id, successor_id),
        ).fetchall()
        assert len(periods) == 2
        assert periods[0][0] == old_address_id and periods[0][2] == periods[1][1]
        assert periods[0][3] == successor_id and periods[1][2:] == (None, None)

    f.outputs.update({key: value.replace("192.0.2.42", _AP_IP) for key, value in f.outputs.items()})
    _, returned = f.collect("d" * 32)
    second_scope = returned | {
        "fit_ap_id": str(fit_ap_id), "expected_address_id": str(successor_id),
        "expected_address": "192.0.2.42", "replacement_address": _AP_IP,
    }
    returned_change = f.client.post(path, params=f.query, headers=_HEADERS, json=second_scope)
    assert returned_change.status_code == 200, returned_change.text
    final_address_id = int(returned_change.json()["address_id"])
    assert final_address_id > successor_id
    with f.admission().hold_site() as (site, _, __), closing(site._open("static")) as db:
        rows = db.execute(
            "SELECT address_id,address FROM management_addresses WHERE device_id=? ORDER BY address_id",
            (fit_ap_id,),
        ).fetchall()
        assert rows == [
            (old_address_id, _AP_IP),
            (successor_id, "192.0.2.42"),
            (final_address_id, _AP_IP),
        ]
        periods = db.execute(
            "SELECT address_id,opened_at_ns,closed_at_ns,successor_address_id FROM management_address_periods "
            "WHERE address_id IN (?,?,?) ORDER BY address_id",
            (old_address_id, successor_id, final_address_id),
        ).fetchall()
        assert len(periods) == 3
        assert periods[0][0] == old_address_id and periods[0][2] == periods[1][1]
        assert periods[0][3] == successor_id
        assert periods[1][0] == successor_id and periods[1][2] == periods[2][1]
        assert periods[1][3] == final_address_id
        assert periods[2] == (final_address_id, periods[2][1], None, None)


def test_discovered_ap_registration_rejects_serial_claimed_by_retired_device(discovered):
    f = discovered
    _, picked = f.collect("c" * 32)
    with f.owner.metadata_writer().open(runtime=f.owner) as writer:
        previous = writer.mutate(lambda site: site.save_device(
            "Retired FIT-AP", kind="fit_ap", primary_address="192.0.2.43",
        ))
        writer.mutate(lambda site: write_device_metadata(
            site, previous, vendor=None, model=None, serial=picked["serial_number"].swapcase(),
            expected_updated_at_ns=None,
        ), device_metadata=True)
        writer.mutate(lambda site: site.retire_device(previous))
    before = _stores(f.site)
    receipt = f.owner.static_receipt
    result = f.register(picked)
    assert result.status_code == 409 and "序列号已有登记" in result.json()["detail"], result.text
    assert _stores(f.site) == before and f.owner.static_receipt == receipt


def _place_registered_fit_ap(f, device_id):
    with f.owner.metadata_writer().open(runtime=f.owner) as writer:
        station = writer.mutate(lambda site: site.register_organization("Station A", "station"))
        other = writer.mutate(lambda site: site.register_organization("Station B", "station"))
        segment = writer.mutate(lambda site: site.register_rail_segment(station, other, "UP"))
        writer.mutate(lambda site: site.save_device("Registered AP Name", kind="fit_ap", org_id=station, device_id=device_id))
        writer.mutate(lambda site, **opts: add_rail_placement(site, device_id, segment, **opts), fit_ap_segment_periods=True)
        writer.mutate(lambda site, **opts: write_fit_ap_point_metadata(
            site, device_id, f.ac_id, expected_assignment_period=0, expected_updated_at_ns=None,
            fields={"mileage": "12+345", "location_note": "North portal", "station_org_id": station, "direction": "UP"},
            **opts,
        ), fit_ap_point_metadata=True)
    return station, segment


@pytest.mark.parametrize("structured", [True, False], ids=["structured-chain", "legacy-no-edge"])
def test_discovered_ap_requires_confirmation_to_replace_a_retired_physical_identity(discovered, tmp_path, structured):
    f = discovered
    old_task, initial = f.collect("b" * 32)
    first = f.register(initial)
    assert first.status_code == 200, first.text
    old_device, old_address = (first.json()[key] for key in ("device_id", "address_id"))
    with f.owner.hold_site() as (site, _, __):
        old_item, old_raw, old_receipt = read_collection_raw_evidence(site, old_task)
    original_outputs = dict(f.outputs)
    replacement_serial = "SN-REPLACEMENT"
    new_mac = "0011-2233-4466"
    new_ip = "192.0.2.42" if structured else _AP_IP
    f.outputs.update({key: value.replace(initial["serial_number"], replacement_serial).replace(
        "0011-2233-4455", new_mac,
    ) for key, value in original_outputs.items()})
    _, active_conflict = f.collect("c" * 32)
    before = _stores(f.site)
    receipt = f.owner.static_receipt
    blocked = f.register(active_conflict)
    assert blocked.status_code == 409, blocked.text
    assert f.register(active_conflict | {"retired_device_id": str(old_device)}).status_code == 409
    assert _stores(f.site) == before and f.owner.static_receipt == receipt

    if structured:
        station, segment = _place_registered_fit_ap(f, int(old_device))
    with f.owner.metadata_writer().open(runtime=f.owner) as writer:
        assert writer.mutate(lambda site: site.retire_device(int(old_device)))
    retired_stores = _stores(f.site)
    retired_receipt = f.owner.static_receipt
    before_retirement = f.register(active_conflict | {"retired_device_id": str(old_device)})
    assert before_retirement.status_code == 409, before_retirement.text
    assert _stores(f.site) == retired_stores and f.owner.static_receipt == retired_receipt

    both_different = dict(f.outputs)
    for old_value, new_value, request in ((initial["serial_number"], replacement_serial, "d"),
                                           ("0011-2233-4455", new_mac, "e")):
        f.outputs.update({key: value.replace(new_value, old_value) for key, value in both_different.items()})
        _, partial = f.collect(request * 32)
        before = _stores(f.site)
        receipt = f.owner.static_receipt
        rejected = f.register(partial | {"retired_device_id": str(old_device)})
        assert rejected.status_code == 409, rejected.text
        assert _stores(f.site) == before and f.owner.static_receipt == receipt
    f.outputs.update(both_different)
    if structured:
        f.outputs.update({key: value.replace(_AP_IP, new_ip) for key, value in both_different.items()})

    new_task, picked = f.collect("f" * 32)
    before = _stores(f.site)
    static_before = _static_snapshot(f.site)
    receipt = f.owner.static_receipt
    if not structured:
        assert f.register(picked).status_code == 409
    preview = f.register(picked | {"retired_device_id": str(old_device)})
    assert preview.status_code == 200, preview.text
    predecessor = {"retired_device_id": str(old_device), "retired_address_id": str(old_address),
                   "retired_mac": _AP_MAC, "retired_serial_number": initial["serial_number"]}
    assert preview.json() == predecessor | {
        "status": "replacement_confirmation_required", "site_id": "8", "launch_id": f.owner.launch_id,
        "retired_device_id": old_device, "retired_address_id": old_address,
    }
    for changed in ({"retired_device_id": str(f.other_ac)}, {"retired_address_id": str(f.address_id)},
                    {"retired_mac": "001122334400"}, {"retired_serial_number": "SN-WRONG"},
                    {"generation_id": "999"}):
        wrong = f.register(picked | predecessor | changed)
        assert wrong.status_code == 409, wrong.text
    outdated = f.register(active_conflict | predecessor)
    assert outdated.status_code == 409, outdated.text
    assert _stores(f.site) == before and f.owner.static_receipt == receipt

    confirmed = f.register(picked | predecessor)
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["status"] == "registered"
    new_device, new_address = (confirmed.json()[key] for key in ("device_id", "address_id"))
    assert int(new_device) > int(old_device) and int(new_address) > int(old_address)
    after = _stores(f.site)
    after_receipt = f.owner.static_receipt
    assert after["static"] != before["static"] and after_receipt != receipt
    assert all(after[domain] == before[domain] for domain in ("dynamic", "tasks", "history"))
    replay = f.register(picked | predecessor)
    assert replay.status_code == 200 and replay.json() == confirmed.json() | {"status": "already_registered"}, replay.text
    wrong_replay = f.register(picked | predecessor | {"retired_serial_number": "SN-WRONG"})
    assert wrong_replay.status_code == 409, wrong_replay.text
    assert _stores(f.site) == after and f.owner.static_receipt == after_receipt
    upgrade = json.loads(create_static_upgrade(static_before, _static_snapshot(f.site), site_id=8))
    assert upgrade["schema"] == 12
    assert upgrade["base_snapshot_sha256"] == sha256(static_before).hexdigest()
    assert upgrade["target_snapshot_sha256"] == after_receipt.static_snapshot_sha256

    if not structured:
        def remove_fixture_edge(site):
            with closing(site._open("static", writable=True)) as db, db:
                assert db.execute("DELETE FROM device_replacements").rowcount == 1

        # A B206 catalog could have the optional table for generic replacements
        # while preserving only the MAC evidence reference for FIT-AP replacements.
        with f.owner.metadata_writer().open(runtime=f.owner) as writer:
            writer.mutate(remove_fixture_edge)
        legacy = _stores(f.site)
        legacy_receipt = f.owner.static_receipt
        replay = f.register(picked | predecessor)
        assert replay.status_code == 200, replay.text
        assert replay.json() == confirmed.json() | {"status": "already_registered"}
        assert f.register(picked | predecessor | {"retired_serial_number": "SN-WRONG"}).status_code == 409
        assert _stores(f.site) == legacy and f.owner.static_receipt == legacy_receipt

    cold = f.admission()
    with cold.hold_site() as (site, _, __), closing(site._open("static")) as db:
        assert read_collection_raw_evidence(site, old_task) == (old_item, old_raw, old_receipt)
        new_item, _, _ = read_collection_raw_evidence(site, new_task)
        assert db.execute(
            """SELECT d.device_id, a.address_id, d.retired, a.address FROM devices d
               JOIN management_addresses a USING(device_id) WHERE d.device_id IN (?, ?) ORDER BY d.device_id""",
            (old_device, new_device),
        ).fetchall() == [(int(old_device), int(old_address), 1, _AP_IP), (int(new_device), int(new_address), 0, new_ip)]
        assert db.execute("SELECT mac, close_evidence_reference FROM fit_ap_mac_periods WHERE fit_ap_id=?",
                          (old_device,)).fetchone() == (_AP_MAC, repository.FIT_AP_MAC_RETIREMENT_EVIDENCE)
        if structured:
            assert db.execute("SELECT name,org_id FROM devices WHERE device_id IN (?,?) ORDER BY device_id",
                              (old_device, new_device)).fetchall() == [("Registered AP Name", station)] * 2
            assert db.execute("SELECT fit_ap_id,segment_id FROM fit_ap_segments ORDER BY fit_ap_id").fetchall() == [
                (int(old_device), segment), (int(new_device), segment),
            ]
            assert db.execute("SELECT fit_ap_id,segment_id,effective_until FROM fit_ap_segment_assignment_periods "
                              "ORDER BY period_id").fetchall() == [(int(old_device), segment, None), (int(new_device), segment, None)]
            assert db.execute("SELECT mileage,location_note,station_org_id,direction FROM fit_ap_point_metadata "
                              "ORDER BY fit_ap_id").fetchall() == [("K12+345", "North portal", station, "UP")] * 2

    with _open_discovery(cold, f.ac_id, f.address_id) as (client, query, collect, register):
        proof = query | {"ac_id": str(f.ac_id), "assignment_period": "0"}
        period = client.get(f"{_CATALOG}/devices/{new_device}/fit-ap-mac-period", params=proof, headers=_HEADERS)
        assert period.status_code == 200, period.text
        reference = period.json()["period"]["evidence_reference"]
        assert period.json()["period"]["mac"] == "001122334466"
        assert reference.startswith(f"AC_FIT_AP_RESOURCES task={new_task} session={new_item.session_id} "
                                    f"receipt={new_item.raw_receipt_sha256} replaces={old_device}/{old_address}/")
        if structured:
            detail_path = _AC_RESOURCES + "/detail"
            detail_scope = query | {"ac_id": str(f.ac_id), "address_id": str(f.address_id), "fit_ap_id": new_device}
            before_registration = client.get(detail_path, params=detail_scope, headers=_HEADERS)
            assert before_registration.status_code == 200 and before_registration.json()["status"] == "unknown"
            fresh_outputs = dict(f.outputs)
            f.outputs.update({key: value.replace(new_mac, "0011-2233-4481") for key, value in fresh_outputs.items()})
            collect("8" * 32)
            wrong_chassis = client.get(detail_path, params=detail_scope, headers=_HEADERS)
            assert wrong_chassis.status_code == 200 and wrong_chassis.json()["status"] == "unknown"
            f.outputs.update(fresh_outputs)
        _, refreshed = collect("1" * 32)
        detail = query | {key: refreshed[key] for key in ("ac_id", "address_id", "source_id", "generation_id",
                                                          "observed_at_ns", "evidence")}
        selected = client.get(_AC_RESOURCES + "/detail", params=detail | {"fit_ap_id": new_device}, headers=_HEADERS)
        assert selected.status_code == 200 and selected.json()["status"] == "observed", selected.text
        assert selected.json()["resource"]["serial_number"] == replacement_serial
        if structured:
            assert selected.json()["ap_name"] == "Registered AP Name"
            assert selected.json()["resource"]["ap_name"] == picked["ap_name"]
        retired = client.get(_AC_RESOURCES + "/detail", params=detail | {"fit_ap_id": old_device}, headers=_HEADERS)
        assert retired.status_code == 404, retired.text
        download = client.get(f"/api/v2/integer/tasks/history/{old_task}/raw", headers=_HEADERS,
                              params=query | {"session_id": old_item.session_id,
                                              "receipt_sha256": old_item.raw_receipt_sha256})
        assert download.status_code == 200 and download.content == old_raw, download.text

        with cold.metadata_writer().open(runtime=cold) as writer:
            assert writer.mutate(lambda site: site.retire_device(int(new_device)))
        f.outputs.update({key: value.replace(replacement_serial, "SN-THIRD").replace(new_mac, "0011-2233-4477")
                          for key, value in both_different.items()})
        _, next_observation = collect("2" * 32)
        two_retired = _stores(f.site)
        two_retired_receipt = cold.static_receipt
        preview = register(next_observation | {"retired_device_id": str(new_device)})
        if not structured:
            assert preview.status_code == 409, preview.text
            assert _stores(f.site) == two_retired and cold.static_receipt == two_retired_receipt
            return

        tail = {"retired_device_id": str(new_device), "retired_address_id": str(new_address),
                "retired_mac": "001122334466", "retired_serial_number": replacement_serial}
        assert preview.status_code == 200, preview.text
        assert preview.json() == tail | {
            "status": "replacement_confirmation_required", "site_id": "8", "launch_id": cold.launch_id,
            "retired_device_id": new_device, "retired_address_id": new_address,
        }
        assert register(next_observation | predecessor).status_code == 409
        assert _stores(f.site) == two_retired and cold.static_receipt == two_retired_receipt
        successor = register(next_observation | tail)
        assert successor.status_code == 200, successor.text
        result = successor.json()
        assert result["status"] == "registered"
        final_device, final_address = int(result["device_id"]), int(result["address_id"])
        assert final_device > int(new_device) and final_address > int(new_address)
        completed = _stores(f.site)
        final_receipt = cold.static_receipt
        assert final_receipt != two_retired_receipt
        assert all(completed[domain] == two_retired[domain] for domain in ("dynamic", "tasks", "history"))
        retry = register(next_observation | tail)
        assert retry.status_code == 200 and retry.json() == result | {"status": "already_registered"}, retry.text
        assert _stores(f.site) == completed and cold.static_receipt == final_receipt

    reopened = f.admission()
    snapshot = _static_snapshot(f.site)
    assert reopened.static_receipt == final_receipt
    assert reopened.static_receipt.static_snapshot_sha256 == sha256(snapshot).hexdigest()
    links = [(int(old_device), int(new_device)), (int(new_device), final_device)]
    with reopened.hold_site() as (site, _, __), closing(site._open("static")) as db:
        assert db.execute("SELECT * FROM device_replacements ORDER BY old_device_id").fetchall() == links
        assert read_collection_raw_evidence(site, old_task) == (old_item, old_raw, old_receipt)
        assert read_collection_raw_evidence(site, new_task)[0] == new_item

    restore = tmp_path / "chain-restore"
    restore.mkdir()
    restored = foundation.initialize_integer_site_from_snapshot(restore, 8, snapshot)
    assert _static_snapshot(restored) == snapshot
    with closing(restored._open("static")) as db:
        assert db.execute("SELECT * FROM device_replacements ORDER BY old_device_id").fetchall() == links

    _verify_later_edits_preserve_replacement_edges(f, reopened, final_device, links, station)
    _assert_invalid_replacement_snapshots(f, snapshot, old_device, final_device, final_address)


def _verify_later_edits_preserve_replacement_edges(f, owner, device_id, links, station):
    path = f"{_CATALOG}/devices/{device_id}"
    with _open_discovery(owner, f.ac_id, f.address_id) as (client, query, _, __):
        archive_path = path + "/archive-metadata"
        archive = client.get(archive_path, params=query, headers=_HEADERS)
        assert archive.status_code == 200, archive.text
        updated = client.put(archive_path, params=query, headers=_HEADERS, json={
            "vendor": "H3C", "model": "fixture", "serial": "SN-THIRD-CORRECTED",
            "expected_updated_at_ns": archive.json()["metadata"]["updated_at_ns"],
        })
        assert updated.status_code == 200, updated.text
        assigned = client.put(path + "/fit-ap-controller", params=query, headers=_HEADERS, json={
            "ap_name": "Registered AP Name", "ap_org_id": str(station), "ac_id": str(f.other_ac), "ac_name": "Other AC",
            "ac_org_id": None, "ac_primary_address": "192.0.2.21", "ac_backup_address": None,
            "expected_ac_id": str(f.ac_id), "expected_assignment_period": "0",
        })
        assert assigned.status_code == 200, assigned.text
        added = client.post(path + "/fit-ap-mac-period", headers=_HEADERS,
                            params=query | {"ac_id": str(f.other_ac), "assignment_period": "1"}, json={
                                "vendor": "H3C", "mac": "0011-2233-4480", "evidence_reference": "New field evidence",
                            })
        assert added.status_code == 200, added.text
        inventory = client.get(path, params={"site_id": "8", "inventory": "true", "include_replacements": "true"},
                               headers=_HEADERS)
        assert inventory.status_code == 200, inventory.text
        assert inventory.json()["replacements"] == {"predecessor_id": links[-1][0], "successor_id": None}

    cold = f.admission()
    snapshot = _static_snapshot(f.site)
    assert cold.static_receipt.static_snapshot_sha256 == sha256(snapshot).hexdigest()
    records = preflight_static_snapshot(snapshot, expected_site_id=8).records
    assert [(row["old_device_id"], row["new_device_id"]) for row in records["device_replacements"]] == links
    assert [(row["ac_id"], row["assignment_period"], row["mac"]) for row in records["fit_ap_mac_periods"]
            if row["fit_ap_id"] == device_id] == [(f.ac_id, 0, "001122334477"), (f.other_ac, 1, "001122334480")]


def _assert_invalid_replacement_snapshots(f, snapshot, old_device, final_device, final_address):
    for index, field, value, message in (
        (0, "old_device_id", f.ac_id, "retired and new"),
        (0, "new_device_id", final_device, "unique exact"),
        (1, "old_device_id", old_device, "unique and ascending"),
    ):
        malformed = json.loads(snapshot)
        malformed["records"]["device_replacements"][index][field] = value
        with pytest.raises(ValueError, match=message):
            preflight_static_snapshot(_canonical(malformed), expected_site_id=8)

    malformed = json.loads(snapshot)
    row = next(row for row in malformed["records"]["management_addresses"] if row["address_id"] == final_address)
    row["role"] = "BACKUP"
    with pytest.raises(ValueError, match="one terminal primary address"):
        preflight_static_snapshot(_canonical(malformed), expected_site_id=8)

    malformed = json.loads(snapshot)
    records = malformed["records"]
    address = next(row for row in records["management_addresses"] if row["address_id"] == final_address)
    records["management_addresses"].append(address | {"address_id": final_address + 1, "address": "192.0.2.99"})
    with pytest.raises(ValueError, match="one terminal primary address"):
        preflight_static_snapshot(_canonical(malformed), expected_site_id=8)

    malformed = json.loads(snapshot)
    records = malformed["records"]
    unrelated = next(row for row in records["devices"] if row["device_id"] == 1)
    unrelated["retired"] = True
    records["device_replacements"][0]["old_device_id"] = unrelated["device_id"]
    with pytest.raises(ValueError, match="two FIT-AP device identities"):
        preflight_static_snapshot(_canonical(malformed), expected_site_id=8)

    malformed = json.loads(snapshot)
    records = malformed["records"]
    unrelated = next(row for row in records["devices"] if row["device_id"] == 1)
    other_id = final_device + 1
    records["devices"].append(unrelated | {"device_id": other_id})
    records["device_replacements"][-1]["new_device_id"] = other_id
    with pytest.raises(ValueError, match="two FIT-AP device identities"):
        preflight_static_snapshot(_canonical(malformed), expected_site_id=8)


@pytest.mark.parametrize("extra_claimant", [False, True], ids=["missing-retirement-evidence", "ambiguous-address"])
def test_discovered_ap_requires_one_retired_identity_with_mac_evidence(discovered, extra_claimant):
    f = discovered
    _, original = f.collect("b" * 32)
    if extra_claimant:
        registered = f.register(original)
        assert registered.status_code == 200, registered.text
        old = int(registered.json()["device_id"])
    with f.owner.metadata_writer().open(runtime=f.owner) as writer:
        if extra_claimant:
            writer.mutate(lambda site: site.save_device("Other claimant", kind="switch", primary_address=_AP_IP))
        else:
            old = writer.mutate(lambda site: site.save_device(original["ap_name"], kind="fit_ap", primary_address=_AP_IP))
            writer.mutate(lambda site: site.enroll_fit_ap(old, f.ac_id))
            writer.mutate(lambda site: write_device_metadata(
                site, old, vendor="H3C", model=None, serial=original["serial_number"], expected_updated_at_ns=None,
            ), device_metadata=True)
        assert writer.mutate(lambda site: site.retire_device(old))
    f.outputs.update({key: value.replace(original["serial_number"], "SN-REPLACEMENT").replace(
        "0011-2233-4455", "0011-2233-4466",
    ) for key, value in f.outputs.items()})
    _, observation = f.collect("c" * 32)
    before = _stores(f.site)
    receipt = f.owner.static_receipt
    denied = f.register(observation | {"retired_device_id": str(old)})
    assert denied.status_code == 409, denied.text
    assert _stores(f.site) == before and f.owner.static_receipt == receipt


def _prepare_replacement(f):
    _, original = f.collect("b" * 32)
    first = f.register(original)
    assert first.status_code == 200, first.text
    old_id = int(first.json()["device_id"])
    with f.owner.metadata_writer().open(runtime=f.owner) as writer:
        assert writer.mutate(lambda site: site.retire_device(old_id))
    f.outputs.update({key: value.replace(original["serial_number"], "SN-REPLACEMENT").replace(
        "0011-2233-4455", "0011-2233-4466",
    ).replace(_AP_IP, "192.0.2.42") for key, value in f.outputs.items()})
    task_id, picked = f.collect("d" * 32)
    return task_id, picked | {
        "retired_device_id": str(old_id), "retired_address_id": str(first.json()["address_id"]),
        "retired_mac": _AP_MAC, "retired_serial_number": original["serial_number"],
    }


@pytest.mark.parametrize("replace_ap", [False, True], ids=["first-registration", "replacement"])
def test_discovered_ap_rolls_back_if_mac_write_fails(discovered, monkeypatch, replace_ap):
    f = discovered
    _, picked = _prepare_replacement(f) if replace_ap else f.collect("c" * 32)
    before = _stores(f.site)
    receipt = f.owner.static_receipt
    old_marker, old_receipt = f.marker.read_bytes(), f.receipt_path.read_bytes()
    insert = repository.insert_fit_ap_mac_period

    def fail(*args, **kwargs):
        insert(*args, **kwargs)
        raise sqlite3.OperationalError("synthetic failure before Static commit")

    with monkeypatch.context() as fault:
        fault.setattr(repository, "insert_fit_ap_mac_period", fail)
        assert f.register(picked).status_code == 409
    assert _stores(f.site) == before and f.owner.static_receipt == receipt
    assert (f.marker.read_bytes(), f.receipt_path.read_bytes()) == (old_marker, old_receipt)
    pending = publication.pending_publication_path(f.control, publication.FIT_AP_MAC_PERIOD)
    assert not pending.exists()
    retry = f.register(picked)
    assert retry.status_code == 200 and retry.json()["status"] == "registered", retry.text
    if replace_ap:
        with closing(f.site._open("static")) as db:
            assert db.execute("SELECT * FROM device_replacements").fetchall() == [
                (int(picked["retired_device_id"]), int(retry.json()["device_id"])),
            ]


@pytest.mark.parametrize("replace_ap", [False, True], ids=["first-registration", "replacement"])
def test_discovered_ap_cold_recovery_finishes_exact_static_publication(discovered, monkeypatch, replace_ap):
    f = discovered
    task_id, picked = _prepare_replacement(f) if replace_ap else f.collect("c" * 32)
    before = _stores(f.site)
    old_marker, old_receipt = f.marker.read_bytes(), f.receipt_path.read_bytes()
    with f.owner.hold_site() as (site, _, __):
        evidence = read_collection_raw_evidence(site, task_id)

    def fail(*_):
        raise OSError("synthetic publication interruption after Static commit")

    with monkeypatch.context() as fault:
        fault.setattr(PersistentCatalogWriteSession, "_publish_generation", fail)
        assert f.register(picked).status_code == 409
    committed = _static_snapshot(f.site)
    after = _stores(f.site)
    assert after["static"] != before["static"]
    assert all(after[domain] == before[domain] for domain in ("dynamic", "tasks", "history"))
    pending = publication.pending_publication_path(f.control, publication.FIT_AP_MAC_PERIOD)
    proof_bytes = pending.read_bytes()
    proof = json.loads(proof_bytes)
    assert proof["previous_marker"].encode() == old_marker
    assert proof["previous_receipt"].encode() == old_receipt
    assert json.loads(proof["next_receipt"])["static_snapshot_sha256"] == sha256(committed).hexdigest()

    monkeypatch.setattr(publication, "pin_persistent_windows_root", admission_module.pin_persistent_windows_root)
    monkeypatch.setattr(publication, "_protected_profile", controls._protected_profile)
    monkeypatch.setattr(controls, "read_fixed_catalog_selection", lambda _: f.selection)
    monkeypatch.setattr(first_run, "verify_first_run_completion", lambda *_: None)
    monkeypatch.setattr(publication, "_require_writer_exited", lambda *_: None)
    monkeypatch.setattr(publication, "_require_no_writer_children", lambda *_: None)
    publication.recover_pending_publication(f.control.parent, f.selection)
    publication.recover_pending_publication(f.control.parent, f.selection)
    assert _stores(f.site) == after and not pending.exists()
    archived = f.control / f"fit-ap-mac-period-publication-{proof['publication_id']}.json"
    assert archived.read_bytes() == proof_bytes
    cold = f.admission()
    with cold.hold_site() as (site, _, __), closing(site._open("static")) as db:
        device_id, = db.execute("SELECT device_id FROM devices WHERE kind='fit_ap' AND retired=0").fetchone()
        assert db.execute("SELECT serial FROM device_metadata WHERE device_id=?", (device_id,)).fetchall() == [
            (picked["serial_number"],),
        ]
        assert db.execute("SELECT count(*) FROM fit_ap_mac_periods").fetchone() == (2 if replace_ap else 1,)
        if replace_ap:
            assert db.execute("SELECT * FROM device_replacements").fetchall() == [(int(picked["retired_device_id"]), device_id)]
        assert read_collection_raw_evidence(site, task_id) == evidence
    assert cold.static_receipt.static_snapshot_sha256 == sha256(committed).hexdigest()
    with _open_discovery(cold, f.ac_id, f.address_id) as (_, __, ___, register):
        result = register(picked)
        assert result.status_code == 200, result.text
        assert result.json()["status"] == "already_registered" and int(result.json()["device_id"]) == device_id
        assert _stores(f.site) == after


@pytest.mark.parametrize("return_trip", [False, True], ids=["first-address-schema", "return-to-original-ip"])
def test_fit_ap_dhcp_cold_recovery_publishes_without_replaying_change(discovered, monkeypatch, return_trip):
    f = discovered
    _, initial = f.collect("b" * 32)
    registered = f.register(initial).json()
    device, original_id = int(registered["device_id"]), int(registered["address_id"])
    old_id, old_ip, new_ip = original_id, _AP_IP, "192.0.2.42"
    path = _AC_RESOURCES + "/change-address"

    def select(request_id, before_ip, after_ip, address_id):
        f.outputs.update({key: value.replace(before_ip, after_ip) for key, value in f.outputs.items()})
        task, observed = f.collect(request_id)
        return task, observed | {"fit_ap_id": str(device), "expected_address_id": str(address_id),
                                 "expected_address": before_ip, "replacement_address": after_ip}

    if return_trip:
        _, selected = select("c" * 32, old_ip, new_ip, old_id)
        response = f.client.post(path, params=f.query, headers=_HEADERS, json=selected)
        assert response.status_code == 200, response.text
        old_id, old_ip, new_ip = int(response.json()["address_id"]), new_ip, old_ip
    task, selected = select("d" * 32, old_ip, new_ip, old_id)
    with f.owner.hold_site() as (site, _, __):
        evidence = read_collection_raw_evidence(site, task)
    before = _stores(f.site)

    def interrupted(*_):
        raise OSError("synthetic interruption after DHCP Static commit")

    with monkeypatch.context() as fault:
        fault.setattr(PersistentCatalogWriteSession, "_publish_generation", interrupted)
        response = f.client.post(path, params=f.query, headers=_HEADERS, json=selected)
        assert response.status_code == 409, response.text
    after = _stores(f.site)
    assert after["static"] != before["static"]
    assert all(after[key] == before[key] for key in ("dynamic", "tasks", "history"))
    pending = f.control / "fit-ap-address-change-publication-pending.json"
    proof_bytes = pending.read_bytes()
    proof = json.loads(proof_bytes)
    assert proof["kind"] == "netconsole-v2-fit-ap-address-change-publication"
    assert json.loads(proof["next_receipt"])["static_snapshot_sha256"] == sha256(_static_snapshot(f.site)).hexdigest()

    monkeypatch.setattr(publication, "pin_persistent_windows_root", admission_module.pin_persistent_windows_root)
    monkeypatch.setattr(publication, "_protected_profile", controls._protected_profile)
    monkeypatch.setattr(controls, "read_fixed_catalog_selection", lambda _: f.selection)
    monkeypatch.setattr(first_run, "verify_first_run_completion", lambda *_: None)

    def live_writer(*_):
        raise PermissionError("writer is still alive")

    monkeypatch.setattr(publication, "_require_writer_exited", live_writer)
    with pytest.raises(PermissionError, match="still alive"):
        publication.recover_pending_publication(f.control.parent, f.selection)
    assert pending.read_bytes() == proof_bytes and _stores(f.site) == after
    monkeypatch.setattr(publication, "_require_writer_exited", lambda *_: None)
    monkeypatch.setattr(publication, "_require_no_writer_children", lambda *_: None)
    for wrong_generation in (False, True):
        changed = json.loads(proof_bytes)
        if wrong_generation:
            marker = json.loads(changed["next_marker"])
            marker["catalog_generation"] += 1
            changed["next_marker"] = _canonical(marker).decode()
        else:
            changed["kind"] = "netconsole-v2-unknown-publication"
        damaged = _canonical(changed)
        pending.write_bytes(damaged)
        with pytest.raises((PermissionError, ValueError)):
            publication.recover_pending_publication(f.control.parent, f.selection)
        assert pending.read_bytes() == damaged and _stores(f.site) == after
        pending.write_bytes(proof_bytes)
    publication.recover_pending_publication(f.control.parent, f.selection)
    publication.recover_pending_publication(f.control.parent, f.selection)
    assert _stores(f.site) == after and not pending.exists()
    archive = f.control / f"fit-ap-address-change-publication-{proof['publication_id']}.json"
    assert archive.read_bytes() == proof_bytes
    cold = f.admission()
    with cold.hold_site() as (site, _, __), closing(site._open("static")) as db:
        assert read_collection_raw_evidence(site, task) == evidence
        rows = db.execute("SELECT address_id,address FROM management_addresses WHERE device_id=? ORDER BY address_id",
                          (device,)).fetchall()
        assert len(rows) == (3 if return_trip else 2)
        successor = rows[-1][0]
        assert successor > old_id and rows[-1][1] == new_ip
        assert db.execute("SELECT successor_address_id FROM management_address_periods WHERE address_id=?",
                          (old_id,)).fetchone() == (successor,)
    with _open_discovery(cold, f.ac_id, f.address_id) as (client, query, collect, __):
        repeated = client.post(path, params=query, headers=_HEADERS, json=selected)
        assert repeated.status_code == 200 and int(repeated.json()["address_id"]) == successor, repeated.text
        assert _stores(f.site) == after
        next_task, _ = collect("e" * 32)
        assert next_task > task


def test_fit_ap_dhcp_before_commit_failure_rolls_back_and_can_retry(discovered, monkeypatch):
    f = discovered
    _, initial = f.collect("b" * 32)
    registered = f.register(initial).json()
    f.outputs.update({key: value.replace(_AP_IP, "192.0.2.42") for key, value in f.outputs.items()})
    _, current = f.collect("c" * 32)
    selected = current | {"fit_ap_id": str(registered["device_id"]), "expected_address_id": str(registered["address_id"]),
                          "expected_address": _AP_IP, "replacement_address": "192.0.2.42"}
    before = _stores(f.site)
    marker, receipt = f.marker.read_bytes(), f.receipt_path.read_bytes()

    def fail(*_):
        raise OSError("synthetic DHCP witness failure before commit")

    with monkeypatch.context() as fault:
        fault.setattr(publication, "stage_pending_publication", fail)
        response = f.client.post(_AC_RESOURCES + "/change-address", params=f.query, headers=_HEADERS, json=selected)
        assert response.status_code == 409, response.text
    assert _stores(f.site) == before
    assert (f.marker.read_bytes(), f.receipt_path.read_bytes()) == (marker, receipt)
    assert not (f.control / "fit-ap-address-change-publication-pending.json").exists()
    retry = f.client.post(_AC_RESOURCES + "/change-address", params=f.query, headers=_HEADERS, json=selected)
    assert retry.status_code == 200, retry.text
