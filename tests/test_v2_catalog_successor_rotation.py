"""Existing writer generation -> verified native close -> protected launch rotation."""

from contextlib import ExitStack, contextmanager
from dataclasses import replace
from hashlib import sha256
import json
import os
import shutil
from types import SimpleNamespace

import pytest

from netconsole.backend import v2_persistent_catalog_writer as writer
from netconsole.backend import v2_product_native_launch as native
from netconsole.backend import v2_product_launch_rotation as rotation
from netconsole.backend import v2_product_catalog_write_prepare as prepare
from netconsole.backend import v2_product_heartbeat_prepare as primary
from netconsole.backend import v2_product_host_approval as host
from netconsole.repositories import v2_persistent_catalog as catalog
from netconsole.repositories.v2_integer_foundation import PersistentIntegerSite, initialize_integer_site
from netconsole.core.v2_integer_identity import JSON_MAX_SAFE_ID, encode_id
from netconsole.storage import v2_catalog_operator_receipt as controls, v2_host_operator_approval as grants
from netconsole.storage import v2_persistent_bootstrap as storage
from test_v2_persistent_syslog_raw_run import RunDriver, _VOLUME
from test_v2_product_quick_ping_native_control import control_temp  # noqa: F401
from test_v2_product_native_launch import launch_record


class Driver(RunDriver):
    """Synthetic native handle identities but real file mutation and SQLite."""
    def _handle(self, path, stack, write):
        if path in self.handles:
            assert not write and not self.handles[path]
            return path, SimpleNamespace(volume=_VOLUME, file_id=self.ids[path])
        return super()._handle(path, stack, write)

    def rewind(self, handle):
        assert handle in self.handles

    def read_snapshot(self, handle, size):
        assert handle in self.handles
        return handle.read_bytes()[:size]

    def flush(self, handle, payload):
        assert self.handles[handle] is True
        with handle.open("r+b") as output:
            output.seek(0)
            output.write(payload)
            output.truncate()
            output.flush()
            os.fsync(output.fileno())


@pytest.fixture
def scenario(monkeypatch, tmp_path, control_temp, request):  # noqa: F811
    site_id = getattr(request, "param", 12)
    wire_id = encode_id(site_id)
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "test")
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    seed = tmp_path / "seed"
    seed.mkdir()
    site = initialize_integer_site(seed, site_id)
    org = site.register_organization("synthetic line", "line")
    site.register_site_profile("synthetic site", org)
    site.set_syslog_settings()
    site.register_device("synthetic seed", kind="switch")
    root = control_temp / "synthetic-data"
    root.mkdir()
    shutil.copytree(site.directory, root / str(site_id))
    (root / str(site_id) / prepare._GUARD).touch()
    operator = control_temp / "NetConsole-V2-Operator"
    operator.mkdir()
    profile = operator / "catalog-control"
    profile.mkdir()
    driver = Driver(root)
    volume = f"{_VOLUME:016x}"
    for path, ident in ((root, "e"), (operator, "c"), (profile, "d")):
        driver.ids[path] = bytes.fromhex(ident*32)
    selection = controls.ApprovedCatalogSelection(
        controls.TrustedCatalogReceiptLocation(profile, volume, "d"*32), site_id,
    )
    snapshot = sha256(writer._static_snapshot(site)).hexdigest()
    marker = native._canonical({
        "kind": "netconsole-v2-persistent", "schema": 1, "profile": "integer-v2",
        "state": "READY", "root_volume_id": volume, "root_file_id": "e"*32,
        "site_id": wire_id, "site_schema": 3, "static_snapshot_sha256": snapshot,
    })
    (root / writer._MARKER).write_bytes(marker)
    original = controls.ApprovedCatalogReceipt(root, volume, "e"*32, site_id, 3, snapshot, sha256(marker).hexdigest())
    receipt_path = profile / writer._RECEIPT
    receipt_path.write_bytes(native._canonical({
        "kind": "netconsole-v2-catalog-enrollment", "schema": 1, "state": "READY",
        "site_id": wire_id, "root": str(root), "site_schema": 3,
        "root_volume_id": volume, "root_file_id": "e"*32,
        "static_snapshot_sha256": snapshot, "ready_marker_sha256": original.ready_marker_sha256,
    }))
    (operator / "catalog-selection.json").write_bytes(native._canonical({
        "kind": "netconsole-v2-catalog-selection", "schema": 1, "site_id": wire_id,
        "volume_id": volume, "file_id": selection.location.file_id,
    }))
    acl = SimpleNamespace(check=lambda *_a, **_k: None)

    @contextmanager
    def pin(path):
        with ExitStack() as held:
            _, identity = driver.open_checked(path, held, directory=True, read_control=True)
            yield SimpleNamespace(
                api=driver, acl=acl, canonical_root=path, volume_id=volume,
                file_id=bytes(identity.file_id).hex(),
            )

    for module in (primary, controls, grants, writer, rotation):
        monkeypatch.setattr(module, "_protected_profile", pin)
    for module in (prepare, writer, rotation, storage):
        monkeypatch.setattr(module, "pin_persistent_windows_root", pin)
    for module in (writer, catalog, controls):
        monkeypatch.setattr(module, "_Win32", lambda: driver)
        monkeypatch.setattr(module, "_PrivateCaptureAcl", lambda: acl)
    for module in (prepare, writer, native, rotation):
        monkeypatch.setattr(module, "_write_marker_handle", driver.flush)

    @contextmanager
    def rename_pin(control, path):
        with ExitStack() as held:
            yield native._pin_raw_object(control, path, held)

    def move(handle, archive):
        assert not archive.exists()
        handle.rename(archive)
        driver.ids[archive] = driver.ids.pop(handle)

    monkeypatch.setattr(rotation, "_rename_ticket", rename_pin)
    monkeypatch.setattr(rotation, "_move_ticket", move)
    prepare.prepare_fixed_product_catalog_write(operator, review=lambda _: None, confirm=lambda: True)
    record = launch_record(original)
    ticket = profile / native._FILENAME
    ticket.write_bytes(native._canonical(record))
    launch = record["launch_id"]
    assert native.consume_product_native_launch(selection, original) == launch
    owner = host._bind_product_catalog_write_owner(selection, original, launch)
    assert owner is not None
    with owner.open() as session:
        new_id = session.mutate(lambda db: db.register_device("actual published successor", kind="switch"))
        assert session.is_available()
        successor = session.receipt
    assert successor != original
    return SimpleNamespace(
        root=root, profile=profile, selection=selection, original=original, successor=successor,
        record=record, launch=launch, ticket=ticket, grant=profile / writer._GRANT, receipt_path=receipt_path,
        new_id=new_id,
    )


@pytest.mark.parametrize("scenario", [12, JSON_MAX_SAFE_ID + 1], indirect=True)
def test_actual_writer_successor_close_and_rotation(scenario, monkeypatch):
    f = scenario
    prior = f.ticket.read_bytes()
    native.persist_product_native_launch_closed(
        f.selection, f.original, f.launch, catalog_successor=f.successor,
    )
    fresh = rotation.rotate_stopped_product_native_launch(f.selection, f.successor)
    assert fresh != f.launch and (f.profile / f"product-native-launch-{f.launch}-retired.json").read_bytes() == prior
    assert native.consume_product_native_launch(f.selection, f.successor) == fresh
    monkeypatch.setattr(host, "read_product_quick_ping_approval", lambda *_: pytest.fail("renewed identity read prior collector grant"))
    provider = host.ProductCollectorApprovalProvider(catalog_write_owner_factory=host._bind_product_catalog_write_owner)
    bound, live = provider.bind(f.selection, f.successor, fresh, allow_launch_bound=False, allow_catalog_write=True)
    assert bound is not None and bound.catalog_write_owner is not None and live is None
    assert bound.quick_ping_application_factory is None and bound.heartbeat_application_factory is None
    assert bound.syslog_application_factory is None and bound.fit_ap_optical_owner is None and bound.switch_lldp_owner is None
    with bound.catalog_write_owner.open() as reopened:
        assert reopened.is_available()
        assert reopened.mutate(lambda db: db.register_device("after restart", kind="switch")) > f.new_id


@pytest.mark.parametrize("fault", ["old-close", "revoked", "wrong-root", "wrong-digest", "changed-consumed", "changed-static", "mismatched-grant"])
def test_successor_rotation_never_accepts_unproven_generation(scenario, fault):
    f = scenario
    prior_ticket = f.ticket.read_bytes()
    native.persist_product_native_launch_closed(
        f.selection, f.original, f.launch,
        catalog_successor=None if fault == "old-close" else f.successor,
    )
    if fault == "revoked":
        f.grant.unlink()
    if fault == "changed-consumed":
        (f.profile / f"product-native-launch-{f.launch}-consumed.proof").write_bytes(b"wrong")
    if fault == "changed-static":
        PersistentIntegerSite(f.root, f.successor.site_id).register_device("outside approved writer", kind="switch")
    if fault == "mismatched-grant":
        grant = json.loads(f.grant.read_bytes())
        grant["ready_marker_sha256"] = f.original.ready_marker_sha256
        f.grant.write_bytes(native._canonical(grant))
    target = f.successor
    if fault == "wrong-root":
        target = replace(target, root_file_id="f"*32)
    if fault == "wrong-digest":
        target = replace(target, ready_marker_sha256="f"*64)
    with pytest.raises((OSError, RuntimeError, ValueError)):
        rotation.rotate_stopped_product_native_launch(f.selection, target)
    assert f.ticket.read_bytes() == prior_ticket
    assert not (f.profile / f"product-native-launch-{f.launch}-retired.json").exists()


@pytest.mark.parametrize("bad", ["12", 13, True, -1, 0, "09007199254740992", 9007199254740992, "9223372036854775808"])
def test_current_native_receipt_rejects_noncanonical_or_mismatched_identity(scenario, bad):
    f = scenario
    payload = json.loads(f.receipt_path.read_bytes())
    payload["site_id"] = bad
    f.receipt_path.write_bytes(native._canonical(payload))
    before = f.ticket.read_bytes()
    with pytest.raises((OSError, ValueError, RuntimeError)):
        native.persist_product_native_launch_closed(f.selection, f.original, f.launch, catalog_successor=f.successor)
    assert f.ticket.read_bytes() == before
    assert not (f.profile / f"product-native-launch-{f.launch}-closed.proof").exists()
