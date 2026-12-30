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
from netconsole.backend import v2_persistent_catalog as catalog
from netconsole.backend import v2_product_ac_resources_approval as fixed
from netconsole.backend import v2_product_first_run as first_run
from netconsole.backend import v2_product_runtime_admission as admission_module
from netconsole.backend import v2_product_static_publication as publication
from netconsole.backend.v2_persistent_catalog_writer import PersistentCatalogWriteSession, _static_snapshot
from netconsole.backend.v2_product_runtime_ac_resources import ProductRuntimeAcResourceCoordinator
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample
from netconsole.repositories import v2_persistent_fit_ap_discovery as repository
from netconsole.repositories.v2_persistent_collection_tasks import read_collection_raw_evidence
from netconsole.repositories.v2_persistent_device_metadata import write_device_metadata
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
            body = address_scope | {"role": "PRIMARY", "address": _AC_IP} | {
                key: str(current[key]) for key in ("source_id", "generation_id", "observed_at_ns", "evidence")
            } | {key: ap[key] for key in ("ap_name", "ap_mac", "ap_ip", "serial_number")}
            return int(response.json()["task_id"]), body

        def register(body):
            return client.post(_AC_RESOURCES + "/register", params=query, headers=_HEADERS, json=body)

        yield SimpleNamespace(site=admitted.site, owner=owner, admission=admitted.admission, control=admitted.control,
            marker=admitted.marker, receipt_path=admitted.receipt_path,
            selection=admitted.selection, ac_id=ac_id, other_ac=other_ac, client=client, query=query, collect=collect,
            register=register, outputs=outputs)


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


def test_discovered_ap_rolls_back_if_mac_write_fails(discovered, monkeypatch):
    f = discovered
    _, picked = f.collect("c" * 32)
    before = _stores(f.site)
    receipt = f.owner.static_receipt
    insert = repository.insert_fit_ap_mac_period

    def fail(*args, **kwargs):
        insert(*args, **kwargs)
        raise sqlite3.OperationalError("synthetic failure before Static commit")

    with monkeypatch.context() as fault:
        fault.setattr(repository, "insert_fit_ap_mac_period", fail)
        assert f.register(picked).status_code == 409
    assert _stores(f.site) == before and f.owner.static_receipt == receipt
    pending = publication.pending_publication_path(f.control, publication.FIT_AP_MAC_PERIOD)
    assert not pending.exists()
    retry = f.register(picked)
    assert retry.status_code == 200 and retry.json()["status"] == "registered", retry.text


def test_discovered_ap_cold_recovery_finishes_exact_static_publication(discovered, monkeypatch):
    f = discovered
    task_id, picked = f.collect("c" * 32)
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
        device_id, = db.execute("SELECT device_id FROM devices WHERE kind='fit_ap'").fetchone()
        assert db.execute("SELECT serial FROM device_metadata WHERE device_id=?", (device_id,)).fetchall() == [
            (picked["serial_number"],),
        ]
        assert db.execute("SELECT count(*) FROM fit_ap_mac_periods").fetchone() == (1,)
        assert read_collection_raw_evidence(site, task_id) == evidence
    assert cold.static_receipt.static_snapshot_sha256 == sha256(committed).hexdigest()
