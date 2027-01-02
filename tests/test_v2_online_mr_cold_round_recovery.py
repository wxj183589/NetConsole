from contextlib import ExitStack, closing
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from sqlite3 import OperationalError, connect
import subprocess
import sys
from time import time_ns

import pytest
from fastapi.testclient import TestClient

from netconsole.application.rail_transit.v2_persistent_mr_mesh_link import (
    ApprovedMrMeshRawSlot, canonical_mr_mesh_receipt,
)
from netconsole.backend import v2_persistent_catalog as catalog
from netconsole.backend import v2_product_local_source as local_source
from netconsole.backend import v2_product_mr_mesh_approval as approvals
from netconsole.backend import v2_product_runtime_admission as runtime
from netconsole.backend import v2_product_runtime_mr_mesh_recovery as recovery
from netconsole.backend.v2_product_launch_rotation import require_retired_launch_closed
from netconsole.backend.v2_product_runtime_mesh import ProductRuntimeMeshCoordinator
from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample
from netconsole.core.v2_integer_identity import SourceDeviceKey
from netconsole.repositories import v2_online_mr_sessions as online
from netconsole.repositories import v2_persistent_collection_tasks as tasks
from netconsole.repositories.v2_integer_foundation import PersistentIntegerSite
from netconsole.repositories.v2_persistent_mr_mesh_link import (
    IntegerMrMeshTarget, commit_terminal_mr_mesh_observations, start_mr_mesh_dispatch,
)
from netconsole.services.online_mr.v2_native_mesh_projection import parse_native_mr_mesh_rows
from test_v2_config_snapshot_cold_recovery import _write_closed_launch_fixture
from test_v2_persistent_mr_mesh_link import _RESPONSE
from test_v2_product_runtime_heartbeat import enrolled, runtime_site_fixture  # noqa: F401


def test_native_mr_mesh_and_wireless_do_not_import_legacy_ap_identity():
    source = Path(__file__).resolve().parents[1] / "src"
    check = r"""
import sys

sys.path.insert(0, sys.argv[1])
legacy = {
    "netconsole.core.database",
    "netconsole.repositories.ap_identity_repository",
    "netconsole.services.ap_identity",
}

class RejectLegacyIdentity:
    def find_spec(self, fullname, path=None, target=None):
        if any(fullname == name or fullname.startswith(name + ".") for name in legacy):
            raise AssertionError(f"Unexpected legacy import: {fullname}")

guard = RejectLegacyIdentity()
sys.meta_path.insert(0, guard)
from netconsole.application.rail_transit.v2_mr_mesh_host_session import open_native_mr_mesh_ssh_session
from netconsole.backend.v2_local_host_diagnostic import _wireless_observations
from netconsole.core.ap_identity.normalizers import normalize_mac as core_normalize_mac
from netconsole.parsers.mesh_log_parser import normalize_mac as mesh_normalize_mac
from netconsole.services.online_mr.v2_native_mesh_projection import parse_native_mr_mesh_rows

active, standby = parse_native_mr_mesh_rows(sys.stdin.buffer.read())
assert active[1:3] == ("bc5a-3457-755f", "74ad-cb9d-3321")
assert standby[1:3] == ("4ce9-e4ef-aae0", "5cf7-9605-960f")
wireless = _wireless_observations({
    "status": "completed",
    "output_truncated": False,
    "output": ("SSID 1 : fixture\n    BSSID 1 : BC:5A:34:57:75:5F\n"
               "        Signal : 90%\n        Channel : 36"),
})
assert wireless["status"] == "observed" and len(wireless["rows"]) == 1
row, = wireless["rows"]
assert (row["ssid"], row["bssid"], row["channel"]) == ("fixture", "BC:5A:34:57:75:5F", 36)

from netconsole.services.network_tools.wireless_channel_analyzer import format_h3c_mac

for value in (
    "BC:5A:34:57:75:5F", "BC-5A-34-57-75-5F", "BC5A.3457.755F", "BC5A-3457-755F", "bc5a3457755f",
):
    assert mesh_normalize_mac(value) == "bc:5a:34:57:75:5f"
    assert format_h3c_mac(value) == "bc5a-3457-755f"
assert mesh_normalize_mac("unknown") is None
assert format_h3c_mac("unknown") == ""
assert not legacy.intersection(sys.modules), sorted(legacy.intersection(sys.modules))

sys.meta_path.remove(guard)
from netconsole.services.ap_identity import ApIdentityMapService, ApIdentityQueryService
from netconsole.services.ap_identity import query_service
from netconsole.services.ap_identity.normalizers import normalize_mac as legacy_normalize_mac

assert legacy_normalize_mac is core_normalize_mac
assert ApIdentityMapService is query_service.ApIdentityMapService
assert ApIdentityQueryService is query_service.ApIdentityQueryService
"""
    child = subprocess.run(
        [sys.executable, "-I", "-B", "-c", check, str(source)],
        input=_RESPONSE, capture_output=True, timeout=15,
    )
    assert child.returncode == 0, child.stderr.decode("utf-8", errors="replace")


@pytest.mark.parametrize(("outcome", "proof", "confirmed"), [
    ("FAILED", "exact", True),
    ("CANCELLED", "exact", True),
    ("FAILED", "same_launch", False),
    ("FAILED", "other_launch", False),
    ("FAILED", "damaged_close", False),
    ("FAILED", "nonempty_pair", False),
    ("FAILED", "partial_pair", False),
    ("FAILED", "mismatched_history", False),
    ("FAILED", "no_started_witness", False),
    ("CANCELLED", "pre_dispatch_reason", False),
])
def test_cold_start_confirms_original_resident_round_after_terminal_commit(
    monkeypatch, tmp_path, enrolled, outcome, proof, confirmed,  # noqa: F811
):
    prior, leaf, _, _, _ = runtime_site_fixture(monkeypatch, tmp_path, enrolled)
    monkeypatch.setattr(recovery, "_protected_profile", local_source._protected_profile)
    monkeypatch.setattr(runtime, "_write_marker_handle", lambda path, data: path.write_bytes(data))
    monkeypatch.setattr(approvals, "open_native_mr_mesh_ssh_session",
                        lambda *_args, **_kwargs: pytest.fail("recovery redispatched the original MR target"))
    with closing(connect(leaf / "static.sqlite3")) as db, db:
        db.execute("UPDATE devices SET kind='mr' WHERE device_id=11")
    prior.register_local_source(11, 21)
    target = prior.allocate_target(11, 21, "MR_MESH_LINK")
    source = {"source_id": target.source_id, "generation_id": target.generation_id}
    endpoint = (11, 21, target.role, target.address)
    cycle_id = "a" * 32
    scope = dict(launch_id=prior.launch_id, cycle_id=cycle_id, targets=(endpoint,), period_seconds=30)
    with prior.hold_site() as (site, root, held):
        session, = online.create_online_mr_group(site, **scope)
        admission = online.admit_online_mr_round(site, session, launch_id=prior.launch_id, **source)
        runtime.provision_finite_raw(root, site, held, operation_directory="mr_mesh_link", session_id=admission.session_id)
        if proof == "no_started_witness":
            tasks.transition_collection_task(site, admission, expected="ADMITTED", state="DISPATCH_CLAIMED")
        else:
            start_mr_mesh_dispatch(site, admission)
        error_code = "TimeoutError" if outcome == "FAILED" else "InterruptedError"
        if proof == "pre_dispatch_reason":
            error_code = "owner_stopped_before_dispatch"
        tasks.finish_collection_task(site, admission, outcome=outcome, error_code=error_code)
        original_task = tasks.read_collection_task(site, admission.task_id)
        original_history = tasks.read_collection_history_task(site, admission.task_id)

    folder = leaf / "raw" / "mr_mesh_link" / f"session-{admission.session_id}"
    if proof == "nonempty_pair":
        (folder / "1.raw").write_bytes(_RESPONSE)
        (folder / "1.receipt").write_bytes(b"conflicting Raw receipt")
    elif proof == "partial_pair":
        (folder / "1.receipt").unlink()
    elif proof == "mismatched_history":
        with closing(connect(leaf / "history.sqlite3")) as db, db:
            db.execute("UPDATE collection_history_index SET observed_at_ns=observed_at_ns+1 WHERE task_id=?",
                       (admission.task_id,))
        original_history = replace(original_history, observed_at_ns=original_history.observed_at_ns + 1)
    before_raw = {path.name: path.read_bytes() for path in folder.iterdir()}
    before_current = (leaf / "dynamic.sqlite3").read_bytes()
    closed = _write_closed_launch_fixture(prior, "8" * 32 if proof == "other_launch" else prior.launch_id)
    if proof == "damaged_close":
        closed.write_bytes(b"invalid old launch evidence")

    launch = prior.launch_id if proof == "same_launch" else "b" * 32
    for _ in range(2):
        current = runtime.ProductRuntimeAdmission(prior._selection, prior._receipt, launch)
        with current.hold_site() as (site, _, __):
            assert tasks.read_collection_task(site, admission.task_id) == original_task
            assert tasks.read_collection_history_task(site, admission.task_id) == original_history
            header, rounds, more = online.read_online_mr_session(site, session.online_session_id)
            assert header == session and not more
            round_, = rounds
            assert (round_.task_id, round_.session_id, round_.outcome, round_.confirmed) == (
                admission.task_id, admission.session_id, outcome, confirmed,
            )
            if confirmed:
                assert online.require_resident_mr_terminal(site, **scope, **source, retired_owner_closed=True) == (session,)
            else:
                with pytest.raises(PermissionError, match="unconfirmed"):
                    online.require_resident_mr_terminal(site, **scope, **source, retired_owner_closed=True)
            with closing(site._open("tasks")) as db:
                assert db.execute("SELECT COUNT(*) FROM collection_admissions").fetchone() == (1,)
        assert {path.name: path.read_bytes() for path in folder.iterdir()} == before_raw
        assert (leaf / "dynamic.sqlite3").read_bytes() == before_current


@pytest.mark.parametrize(("proof", "task_state", "settles"), [
    ("exact", "DISPATCH_CLAIMED", True),
    ("exact", "RUNNING", True),
    ("rollback_retry", "RUNNING", True),
    ("other_launch", "RUNNING", False),
    ("damaged_close", "RUNNING", False),
    ("nonempty_raw", "RUNNING", False),
    ("partial_raw", "RUNNING", False),
    ("changed_address", "RUNNING", False),
    ("same_launch", "RUNNING", False),
    ("unconfirmed_drain", "DRAIN_UNCONFIRMED", False),
    ("exact_pair", "RUNNING", True),
    ("rollback_retry_pair", "RUNNING", True),
    ("changed_address_pair", "RUNNING", True),
    ("retired_device_pair", "RUNNING", True),
    ("retired_device_wrong_task_pair", "RUNNING", False),
    ("retired_device_unbound_pair", "RUNNING", False),
    ("retired_device_no_raw", "RUNNING", False),
    ("wrong_task_pair", "RUNNING", False),
    ("damaged_payload_pair", "RUNNING", False),
    ("pair_before_start", "RUNNING", False),
    ("unstarted_pair", "DISPATCH_CLAIMED", False),
    ("other_launch_pair", "RUNNING", False),
    ("committed_pair_missing_facts", "COMPLETED", False),
    ("retired_device_committed_pair", "COMPLETED", True),
    ("retired_device_committed_pair_missing_facts", "COMPLETED", False),
    ("abrupt_exact", "DISPATCH_CLAIMED", True),
    ("abrupt_exact_pair", "RUNNING", True),
    ("abrupt_other_launch_pair", "RUNNING", False),
    ("abrupt_damaged_payload_pair", "RUNNING", False),
    ("abrupt_intermediate_pair", "RUNNING", True),
    ("abrupt_intermediate_other_launch_pair", "RUNNING", False),
    ("abrupt_intermediate_damaged_payload_pair", "RUNNING", False),
])
def test_cold_product_start_settles_only_the_exact_old_online_mr_round(
    monkeypatch, tmp_path, enrolled, proof, task_state, settles,  # noqa: F811
):
    intermediate = proof.startswith("abrupt_intermediate_")
    prior, leaf, _, _, _ = runtime_site_fixture(monkeypatch, tmp_path, enrolled, additive=intermediate)
    monkeypatch.setattr(recovery, "_protected_profile", local_source._protected_profile)
    monkeypatch.setattr(runtime, "_write_marker_handle", lambda path, data: path.write_bytes(data))
    monkeypatch.setattr(approvals, "open_native_mr_mesh_ssh_session",
                        lambda *_args, **_kwargs: pytest.fail("startup attempted a new device connection"))
    with closing(connect(leaf / "static.sqlite3")) as db, db:
        db.execute("UPDATE devices SET kind='mr' WHERE device_id=11")
    prior.register_local_source(11, 21)
    target = prior.allocate_target(11, 21, "MR_MESH_LINK")
    source = {"source_id": target.source_id, "generation_id": target.generation_id}
    with prior.hold_site() as (site, root, held):
        session = online.create_online_mr_session(
            site, launch_id=prior.launch_id, device_id=11, address_id=21, role=target.role,
            address=target.address, period_seconds=30,
        )
        admitted = online.admit_online_mr_round(site, session, launch_id=prior.launch_id, **source)
        ordinary = tasks.admit_collection_task(site, operation="MR_MESH_LINK", session_id=None,
                                               device_id=11, address_id=21, role=target.role, **source)
        raw_files = {}
        for item in (admitted, ordinary):
            raw_files[item.task_id] = runtime.provision_finite_raw(
                root, site, held, operation_directory="mr_mesh_link", session_id=item.session_id,
            )
            tasks.transition_collection_task(site, item, expected="ADMITTED", state="DISPATCH_CLAIMED")
            if task_state != "DISPATCH_CLAIMED":
                tasks.transition_collection_task(site, item, expected="DISPATCH_CLAIMED", state="RUNNING")
        if task_state == "DRAIN_UNCONFIRMED":
            tasks.finish_collection_task(site, admitted, outcome=task_state, error_code="HOST_CLOSE_UNCONFIRMED")
        before_history = tasks.read_collection_history_task(site, admitted.task_id)

    folder = leaf / "raw" / "mr_mesh_link" / f"session-{admitted.session_id}"
    has_pair = "pair" in proof
    captured_at = None
    if has_pair:
        pin = prior.pins
        slot = ApprovedMrMeshRawSlot(
            pin.reservation,
            IntegerMrMeshTarget(admitted.site_id, SourceDeviceKey(target.source_id, target.generation_id,
                                                               target.local_device_id), 11, 21, target.role),
            target.address, admitted.task_id, admitted.session_id, 1, pin.static_file_id,
            pin.tasks_file_id, pin.history_file_id, *raw_files[admitted.task_id],
        )
        if proof in {"wrong_task_pair", "retired_device_wrong_task_pair"}:
            slot = replace(slot, task_id=ordinary.task_id)
        captured_at = 1 if proof == "pair_before_start" else time_ns()
        (folder / "1.receipt").write_bytes(canonical_mr_mesh_receipt(slot, _RESPONSE, captured_at))
        (folder / "1.raw").write_bytes(_RESPONSE + (b"changed" if proof.endswith("damaged_payload_pair") else b""))
        if task_state == "COMPLETED":
            with prior.hold_site() as (site, _, __):
                receipt_hash = sha256((folder / "1.receipt").read_bytes()).hexdigest()
                if proof.endswith("missing_facts"):
                    tasks.finish_collection_task(
                        site, admitted, outcome="OBSERVED", fact_count=2, observed_at_ns=captured_at,
                        raw_receipt_sha256=receipt_hash, raw_file_id=slot.raw_file_id,
                        receipt_file_id=slot.receipt_file_id,
                        raw_locator=f"mr_mesh_link/session-{admitted.session_id}/1.raw",
                    )
                else:
                    rows = tuple(
                        (admitted.session_id, 1, ordinal, admitted.device_id, admitted.address_id,
                         admitted.source_id, admitted.generation_id, captured_at, *record, receipt_hash)
                        for ordinal, record in enumerate(parse_native_mr_mesh_rows(_RESPONSE), 1)
                    )
                    assert commit_terminal_mr_mesh_observations(
                        site, admitted, rows, raw_receipt_sha256=receipt_hash, raw_file_id=slot.raw_file_id,
                        receipt_file_id=slot.receipt_file_id, include_dynamic=True,
                    ) == 2
                before_history = tasks.read_collection_history_task(site, admitted.task_id)
                before_observed_task = tasks.read_collection_task(site, admitted.task_id)
    if proof == "nonempty_raw":
        (folder / "1.raw").write_bytes(b"preserve partial device output")
    elif proof == "partial_raw":
        (folder / "1.receipt").unlink()
    elif proof in {"changed_address", "changed_address_pair"}:
        with closing(connect(leaf / "static.sqlite3")) as db, db:
            db.execute("UPDATE management_addresses SET address='192.0.2.82' WHERE address_id=21")
    elif proof.startswith("retired_device_"):
        catalog_site = PersistentIntegerSite(leaf.parent, admitted.site_id)
        assert catalog_site.retire_managed_device(admitted.device_id)
        with closing(catalog_site._open("static", writable=True)) as db, db:
            db.execute("INSERT INTO devices(device_id,name,kind) VALUES(99,'replacement','mr')")
            db.execute("INSERT INTO management_addresses VALUES(99,99,?,?)", (target.role, target.address))
            if proof == "retired_device_unbound_pair":
                db.execute("DELETE FROM source_device_bindings WHERE device_id=?", (admitted.device_id,))
    before_raw = {path.name: path.read_bytes() for path in folder.iterdir()}
    before_current = (leaf / "dynamic.sqlite3").read_bytes()
    before_history_file = (leaf / "history.sqlite3").read_bytes()
    verified_launch = "8" * 32 if "other_launch" in proof else prior.launch_id
    if not proof.startswith("abrupt_"):
        closed = _write_closed_launch_fixture(prior, verified_launch)
        with local_source._protected_profile(prior._selection.location.directory) as control, ExitStack() as held:
            require_retired_launch_closed(prior._selection, prior._receipt, control, held,
                                          launch_id=verified_launch, static_file_id=prior.pins.static_file_id)
        if proof == "damaged_close":
            closed.write_bytes(b"damaged closure")

    launch = prior.launch_id if proof == "same_launch" else "b" * 32
    recovered_writer = verified_launch if proof.startswith("abrupt_") else None
    intermediate_writers = ()
    if intermediate:
        recovered_writer = "9" * 32
        intermediate_writers = (verified_launch,)
    if proof in {"rollback_retry", "rollback_retry_pair"}:
        commit_finish = online._commit_collection_finish

        def fail_before_round_update(*args, **kwargs):
            commit_finish(*args, **kwargs)
            raise OperationalError("isolated failure before the original round is confirmed")

        with monkeypatch.context() as patch:
            patch.setattr(online, "_commit_collection_finish", fail_before_round_update)
            current = runtime.ProductRuntimeAdmission(prior._selection, prior._receipt, launch)
        with current.hold_site() as (site, _, __):
            assert tasks.read_collection_task(site, admitted.task_id).state == task_state
            assert tasks.read_collection_history_task(site, admitted.task_id) == before_history
            _, rounds, _ = online.read_online_mr_session(site, session.online_session_id)
            assert not rounds[0].confirmed

    completed_at = None
    terminal = "COMPLETED" if task_state == "COMPLETED" else "RAW_ONLY" if has_pair else "FAILED"
    for _ in range(2):
        current = runtime.ProductRuntimeAdmission(prior._selection, prior._receipt, launch,
                                                  recovered_writer_launch_id=recovered_writer,
                                                  intermediate_writer_launch_ids=intermediate_writers)
        with current.hold_site() as (site, _, __):
            status = tasks.read_collection_task(site, admitted.task_id)
            history = tasks.read_collection_history_task(site, admitted.task_id)
            assert status.session_id == admitted.session_id
            assert status.state == (terminal if settles else task_state)
            assert tasks.read_collection_task(site, ordinary.task_id).state == (
                "DISPATCH_CLAIMED" if task_state == "DISPATCH_CLAIMED" else "RUNNING"
            )
            assert tasks.read_collection_history_task(site, ordinary.task_id) is None
            if task_state == "COMPLETED":
                assert history == before_history and status == before_observed_task
            elif settles:
                assert (history.session_id, history.outcome, history.fact_count) == (admitted.session_id, terminal, None)
                if has_pair:
                    assert (history.observed_at_ns, history.raw_locator, history.raw_receipt_sha256) == (
                        captured_at, f"mr_mesh_link/session-{admitted.session_id}/1.raw",
                        sha256(before_raw["1.receipt"]).hexdigest(),
                    )
                    assert (history.raw_file_id, history.receipt_file_id) == raw_files[admitted.task_id][1:]
                    with closing(site._open("history")) as db:
                        assert db.execute("SELECT COUNT(*) FROM mr_mesh_link_observations").fetchone() == (0,)
                else:
                    assert history.raw_locator is None
                assert status.completed_at_ns == history.observed_at_ns
                if completed_at is not None:
                    assert status.completed_at_ns == completed_at
                completed_at = status.completed_at_ns
            else:
                assert history == before_history
            header, rounds, _ = online.read_online_mr_session(site, session.online_session_id)
            assert header.launch_id == prior.launch_id
            assert rounds[0].confirmed == settles
        assert {path.name: path.read_bytes() for path in folder.iterdir()} == before_raw
        assert (leaf / "dynamic.sqlite3").read_bytes() == before_current
        if task_state == "COMPLETED":
            assert (leaf / "history.sqlite3").read_bytes() == before_history_file

    if settles:
        budget = ResourceBudget()
        owner = ProductRuntimeMeshCoordinator(current, "MR_MESH_LINK", budget=budget,
                                              sample=lambda: ResourceSample(budget.disk_soft_bytes + 1))
        with catalog.open_v2_persistent_catalog(
            current.enrollment, session_token="b" * 32, launch_id=launch, runtime_admission=current,
            live_static_enrollment=current.live_static_enrollment, runtime_finite_owners={"MR_MESH_LINK": owner},
        ) as app, TestClient(app) as client:
            response = client.get(
                f"/api/v2/integer/catalog/mesh-cycle/mr-mesh-link/sessions/{session.online_session_id}",
                params={"site_id": str(admitted.site_id), "requested_launch_id": launch},
                headers={"x-netconsole-session": "b" * 32},
            )
            assert response.status_code == 200, response.text
            page = response.json()
            assert page["state"] == "INTERRUPTED"
            assert page["items"][0]["state"] == terminal and page["items"][0]["confirmed"]
            if has_pair:
                assert (page["target"]["device_id"], page["target"]["address_id"], page["target"]["address"]) == (
                    str(admitted.device_id), str(admitted.address_id), target.address,
                )
                saved = client.get(
                    f"/api/v2/integer/tasks/history/{admitted.task_id}/raw",
                    params={"site_id": str(admitted.site_id), "requested_launch_id": launch,
                            "session_id": str(admitted.session_id), "receipt_sha256": history.raw_receipt_sha256},
                    headers={"x-netconsole-session": "b" * 32},
                )
                assert saved.status_code == 200 and saved.content == _RESPONSE, saved.text
