"""Original configuration and diagnostic Task recovery at product owner construction."""

from contextlib import ExitStack, closing, contextmanager
from hashlib import sha256
from sqlite3 import OperationalError
from time import time

import pytest

from netconsole.backend import v2_product_local_source as local_source
from netconsole.backend import v2_product_native_launch as native_launch
from netconsole.backend import v2_product_runtime_config_snapshot as reads
from netconsole.backend import v2_product_runtime_config_snapshot_recovery as recovery
from netconsole.backend.v2_product_launch_rotation import require_retired_launch_closed
from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission
from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample
from netconsole.repositories import v2_persistent_collection_tasks as tasks
from netconsole.storage import v2_persistent_bootstrap as native_bootstrap
from test_v2_config_read_runtime_origin import _upgrade_diagnostic
from test_v2_persistent_fit_ap import enrolled_fit_ap  # noqa: F401
from test_v2_product_runtime_config_save_force import product_save  # noqa: F401
from test_v2_product_runtime_optical import ordinary  # noqa: F401


def _owner(runtime, operation):
    budget = ResourceBudget()
    return reads.ProductRuntimeConfigSnapshotCoordinator(
        runtime, operation, budget=budget, sample=lambda: ResourceSample(budget.disk_soft_bytes + 1),
    )


def _write_closed_launch_fixture(runtime, launch_id, *, successor=None, previous_receipt=None):
    receipt = runtime._receipt
    if previous_receipt is not None:
        assert successor is None
        receipt, successor = previous_receipt, receipt
    issued = int(time()) - 10
    record = {
        "kind": native_launch._KIND, "schema": 1, "site_id": str(receipt.site_id), "launch_id": launch_id,
        "root_volume_id": receipt.root_volume_id, "root_file_id": receipt.root_file_id,
        "ready_marker_sha256": receipt.ready_marker_sha256, "static_snapshot_sha256": receipt.static_snapshot_sha256,
        "issued_at_unix": issued, "expires_at_unix": issued + 60,
    }
    control = runtime._selection.location.directory
    prefix = f"product-native-launch-{launch_id}"
    consumed = native_launch._consumed_bytes(receipt, launch_id, record)
    (control / f"{prefix}-retired.json").write_bytes(native_launch._canonical(record))
    (control / f"{prefix}-consumed.proof").write_bytes(consumed)
    closed = control / f"{prefix}-closed.proof"
    proof = (
        native_launch._closed_bytes(receipt, launch_id, record, consumed)
        if successor is None else native_launch._catalog_successor_closed_bytes(
            receipt, launch_id, record, consumed, successor, runtime_successor=True,
        )
    )
    closed.write_bytes(proof)
    return closed


def test_config_recovery_without_source_preserves_prior_admission(ordinary, monkeypatch, caplog):  # noqa: F811
    monkeypatch.setattr(recovery, "_protected_profile", local_source._protected_profile)
    prior = ordinary.runtime
    site = ordinary.site
    operation = "CONFIG_SNAPSHOT"
    device = site.register_device("Config recovery switch", kind="switch")
    address = site.register_management_address(device, "PRIMARY", "192.0.2.81")
    owner = _owner(prior, operation)
    request = "b" * 32
    owner.prepare(device, address, request)
    admission = owner.exact_dispatch_owner(device, address, request)._drain_admission()
    _write_closed_launch_fixture(prior, prior.launch_id)
    profile = prior._selection.location.directory / local_source.profile_filename(site.site_id)
    profile.unlink()
    databases = tuple(site.directory.glob("*.sqlite3"))
    assert {path.name for path in databases} == {"static.sqlite3", "dynamic.sqlite3", "tasks.sqlite3", "history.sqlite3"}
    folder = site.directory / "raw" / "config_snapshot" / f"session-{admission.session_id}"
    evidence_before = {path: path.read_bytes() for path in (*databases, *folder.iterdir())}

    cold = ProductRuntimeAdmission(prior._selection, prior._receipt, "c" * 32)
    assert cold.local_source_state() == "SETUP_REQUIRED"
    caplog.clear()
    monkeypatch.setattr(reads, "_open_direct", lambda *_a, **_kw: pytest.fail("cold startup dispatched SSH"))
    _owner(cold, operation)

    assert "CONFIG_SNAPSHOT recovery unavailable: PermissionError" in caplog.text
    with cold.hold_site() as (view, _, __):
        task = tasks.read_collection_task(view, admission.task_id)
        assert (task.task_id, task.session_id, task.state) == (admission.task_id, admission.session_id, "ADMITTED")
        assert tasks.read_collection_history_task(view, admission.task_id) is None
    assert {path: path.read_bytes() for path in evidence_before} == evidence_before


@pytest.mark.parametrize("operation", ["CONFIG_SNAPSHOT", "DEVICE_DIAGNOSTIC"])
@pytest.mark.parametrize(("evidence", "expected"), [
    ("verified", "CANCELLED"),
    ("not-provisioned", "CANCELLED"),
    ("closed-other-launch", "ADMITTED"),
    ("late-other-close", "ADMITTED"),
    ("damaged-close", "ADMITTED"),
    ("damaged-origin", "ADMITTED"),
    ("crossed-session", "ADMITTED"),
    ("dispatch-claimed", "DISPATCH_CLAIMED"),
    ("existing-facts", "ADMITTED"),
    ("terminal-rollback", "ADMITTED"),
    ("nonempty-raw", "ADMITTED"),
    ("partial-raw", "ADMITTED"),
    ("exclusive-unavailable", "ADMITTED"),
    ("same-launch", "ADMITTED"),
])
def test_product_config_owner_recovers_only_original_proven_unstarted_task(
    ordinary, monkeypatch, tmp_path, operation, evidence, expected,
):
    prior = ordinary.runtime
    monkeypatch.setattr(recovery, "_protected_profile", local_source._protected_profile)
    monkeypatch.setattr(native_bootstrap, "pin_operator_private_windows_profile", local_source._protected_profile)
    site = ordinary.site
    diagnostic = operation == "DEVICE_DIAGNOSTIC"
    if diagnostic:
        _upgrade_diagnostic(site, tmp_path / "diagnostic-schema-backup")
    kind = "mr" if diagnostic and evidence != "dispatch-claimed" else "switch"
    device = site.register_device("Configuration read recovery target", kind=kind)
    address = site.register_management_address(device, "PRIMARY", "192.0.2.81")
    owner = _owner(prior, operation)
    request = "b" * 32
    owner.prepare(device, address, request)
    binding = owner.exact_dispatch_owner(device, address, request)._runtime_binding
    admitted = binding.admission
    scope = reads.config_read_runtime_scope_digest(prior, admitted.operation, binding.target, kind)
    proof = sha256(f"{admitted.task_id}:{admitted.session_id}:{prior.launch_id}:{scope}".encode("ascii")).hexdigest()
    with closing(site._open("tasks", writable=True)) as db, db:
        assert db.execute("SELECT * FROM config_read_runtime_origins").fetchall() == [
            (admitted.task_id, admitted.session_id, prior.launch_id, proof),
        ]
        if evidence == "damaged-origin":
            db.execute("UPDATE config_read_runtime_origins SET proof_sha256=?", ("0" * 64,))

    with prior.hold_site() as (view, _, __):
        legacy = tasks.admit_collection_task(
            view, operation=admitted.operation, session_id=None, source_id=admitted.source_id,
            generation_id=admitted.generation_id, device_id=device, address_id=address, role=admitted.role,
        )
        if evidence == "dispatch-claimed":
            tasks.transition_collection_task(view, admitted, expected="ADMITTED", state="DISPATCH_CLAIMED")
    with closing(site._open("tasks", writable=True)) as db, db:
        if evidence == "crossed-session":
            db.execute("UPDATE config_read_runtime_origins SET session_id=?", (legacy.session_id,))
            assert db.execute("PRAGMA foreign_key_check").fetchall() == []
        original_origin = db.execute("SELECT * FROM config_read_runtime_origins").fetchall()

    operation_directory = "device_diagnostic" if diagnostic else "config_snapshot"
    folder = site.directory / "raw" / operation_directory / f"session-{admitted.session_id}"
    if evidence == "nonempty-raw":
        (folder / "1.raw").write_bytes(b"retain this fixture")
    if evidence == "partial-raw":
        (folder / "1.receipt").unlink()
    if evidence == "not-provisioned":
        (folder / "1.raw").unlink()
        (folder / "1.receipt").unlink()
        folder.rmdir()
    raw_before = {path.name: path.read_bytes() for path in folder.iterdir()} if folder.exists() else None
    if evidence == "existing-facts":
        with closing(site._open("history", writable=True)) as db, db:
            if diagnostic:
                db.execute("INSERT INTO device_software_version_facts VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", (
                    admitted.task_id, admitted.session_id, admitted.site_id, device, address,
                    admitted.source_id, admitted.generation_id, admitted.role, 1, "a" * 64, "Version 7", "7", None,
                ))
            else:
                db.execute("INSERT INTO config_snapshot_facts VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (
                    admitted.task_id, admitted.session_id, admitted.site_id, admitted.source_id, admitted.generation_id,
                    device, address, admitted.role, 1, "running", "a" * 64, "b" * 64, 16, 2,
                ))
    if evidence == "terminal-rollback":
        original_finish = tasks._commit_collection_finish

        def fail_original_finish(db, view, admission, **finish):
            original_finish(db, view, admission, **finish)
            if admission.task_id == admitted.task_id:
                raise OperationalError("isolated failure before the Tasks/History commit")

        monkeypatch.setattr(tasks, "_commit_collection_finish", fail_original_finish)

    closed_launch = "9" * 32 if evidence == "closed-other-launch" else prior.launch_id
    closed = _write_closed_launch_fixture(prior, closed_launch)
    selection = prior._selection
    receipt = prior._receipt
    with local_source._protected_profile(selection.location.directory) as control, ExitStack() as held:
        require_retired_launch_closed(selection, receipt, control, held,
                                      launch_id=closed_launch, static_file_id=prior.pins.static_file_id)
    if evidence == "damaged-close":
        closed.write_bytes(b"invalid closure")
    if evidence == "late-other-close":
        closed.unlink()
        other_close = _write_closed_launch_fixture(prior, "9" * 32)
    monkeypatch.setattr(reads, "_open_direct", lambda *_a, **_kw: pytest.fail("cold startup dispatched SSH"))

    new_launch = prior.launch_id if evidence == "same-launch" else "c" * 32
    terminal_stamp = None
    for restart in range(2):
        if restart and evidence == "late-other-close":
            closed.write_bytes(other_close.read_bytes())
        runtime = ProductRuntimeAdmission(selection, receipt, new_launch)
        original_hold_site = runtime.hold_site
        exclusive = []

        @contextmanager
        def hold_site(**options):
            if options.get("exclusive"):
                exclusive.append(True)
                if evidence == "exclusive-unavailable":
                    raise PermissionError("another owner retains the native site guard")
            with original_hold_site(**options) as held:
                yield held

        with monkeypatch.context() as patch:
            patch.setattr(runtime, "hold_site", hold_site)
            cold_owner = _owner(runtime, operation)
        with runtime.hold_site() as (view, _, __):
            original = tasks.read_collection_task(view, admitted.task_id)
            history = tasks.read_collection_history_task(view, admitted.task_id)
            assert original.session_id == admitted.session_id and original.state == expected
            if expected == "CANCELLED":
                if restart == 0:
                    assert exclusive
                assert (history.task_id, history.session_id, history.outcome, history.raw_locator) == (
                    admitted.task_id, admitted.session_id, "CANCELLED", None,
                )
                assert history.observed_at_ns == original.completed_at_ns
                if terminal_stamp is not None:
                    assert history.observed_at_ns == terminal_stamp
                terminal_stamp = history.observed_at_ns
            else:
                assert history is None
            assert tasks.read_collection_task(view, legacy.task_id).state == "ADMITTED"
            assert tasks.read_collection_history_task(view, legacy.task_id) is None
        with closing(site._open("tasks")) as db:
            assert db.execute("SELECT * FROM config_read_runtime_origins").fetchall() == original_origin
            assert db.execute("SELECT task_id FROM tasks ORDER BY task_id").fetchall() == [
                (admitted.task_id,), (legacy.task_id,),
            ]
        raw_after = {path.name: path.read_bytes() for path in folder.iterdir()} if folder.exists() else None
        assert raw_after == raw_before

    if evidence == "same-launch":
        return
    if expected == "CANCELLED":
        cold_owner.prepare(device, address, "d" * 32)
        assert cold_owner.cancel("d" * 32)
        return
    backup = site.register_management_address(device, "BACKUP", "192.0.2.82")
    label = "device diagnostic" if diagnostic else "configuration snapshot"
    with pytest.raises(PermissionError, match=f"previous {label} for this device remains unresolved"):
        cold_owner.prepare(device, backup, "d" * 32)
    with closing(site._open("tasks")) as db:
        assert db.execute("SELECT COUNT(*) FROM tasks").fetchone() == (2,)
    other = site.register_device("Independent config switch", kind="switch")
    other_address = site.register_management_address(other, "PRIMARY", "192.0.2.83")
    cold_owner.prepare(other, other_address, "e" * 32)
    assert cold_owner.cancel("e" * 32)
    if evidence == "dispatch-claimed":
        if not diagnostic:
            _upgrade_diagnostic(site, tmp_path / "diagnostic-schema-backup")
        other_operation = "CONFIG_SNAPSHOT" if diagnostic else "DEVICE_DIAGNOSTIC"
        other_owner = _owner(runtime, other_operation)
        other_owner.prepare(device, address, "f" * 32)
        assert other_owner.cancel("f" * 32)


def test_diagnostic_cold_cancel_preserves_previous_software_version(product_save, monkeypatch):
    prior = product_save.runtime
    site = product_save.site
    monkeypatch.setattr(recovery, "_protected_profile", local_source._protected_profile)
    monkeypatch.setattr(native_bootstrap, "pin_operator_private_windows_profile", local_source._protected_profile)
    device, address = product_save.diagnose(kind="switch")
    current = site.directory / "dynamic.sqlite3"
    before = current.read_bytes()
    with closing(site._open("history")) as db:
        facts = db.execute("SELECT * FROM device_software_version_facts").fetchall()
    assert len(facts) == 1

    operation = "DEVICE_DIAGNOSTIC"
    prior_owner = _owner(prior, operation)
    request = "b" * 32
    prior_owner.prepare(device, address, request)
    admitted = prior_owner.exact_dispatch_owner(device, address, request)._drain_admission()
    config = _owner(prior, "CONFIG_SNAPSHOT")
    config.prepare(device, address, request)
    config_admitted = config.exact_dispatch_owner(device, address, request)._drain_admission()
    _write_closed_launch_fixture(prior, prior.launch_id)
    monkeypatch.setattr(reads, "_open_direct", lambda *_a, **_kw: pytest.fail("cold startup dispatched SSH"))

    runtime = ProductRuntimeAdmission(prior._selection, prior._receipt, "c" * 32)
    _owner(runtime, operation)
    with runtime.hold_site() as (view, _, __):
        status = tasks.read_collection_task(view, admitted.task_id)
        assert (status.task_id, status.session_id, status.state) == (admitted.task_id, admitted.session_id, "CANCELLED")
        assert tasks.read_collection_task(view, config_admitted.task_id).state == "ADMITTED"
        assert tasks.read_collection_history_task(view, config_admitted.task_id) is None
    assert current.read_bytes() == before
    with closing(site._open("history")) as db:
        assert db.execute("SELECT * FROM device_software_version_facts").fetchall() == facts
