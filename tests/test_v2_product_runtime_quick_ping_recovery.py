"""Original Quick Ping task and Raw evidence survive an interrupted writer."""

from contextlib import closing
import hashlib
import json
import sqlite3
from time import time_ns

import pytest

from netconsole.application.rail_transit import v2_persistent_quick_ping_raw as raw
from netconsole.application.rail_transit import v2_persistent_quick_ping_raw_provision as provision
from netconsole.backend import v2_product_runtime_admission as runtime
from netconsole.backend.v2_product_local_source import hold_profile
from netconsole.backend.v2_product_runtime_quick_ping_recovery import (
    add_interrupted_quick_ping_receipts, read_interrupted_quick_ping_raw, recover_verified_writer_quick_ping,
    require_retired_resident_quick_ping_terminal,
)
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.repositories.v2_persistent_collection_tasks import read_persisted_task_page
from netconsole.repositories.v2_persistent_quick_ping_admission import _claim_dispatch_under_held_pins
from netconsole.repositories.v2_product_runtime_targets import admit_runtime_quick_ping, resolve_runtime_target
from test_v2_persistent_collector_lease import enrolled  # noqa: F401
from test_v2_product_runtime_heartbeat import _STAMP, runtime_site_fixture


@pytest.mark.parametrize(
    "case", ("never-admitted", "known-orphan", "orphan-control", "changed-admission", "changed-control-admission"),
)
def test_retired_quick_ping_empty_selection_requires_absence_of_admission_evidence(monkeypatch, tmp_path, enrolled, case):  # noqa: F811
    owned, leaf, _, _, _ = runtime_site_fixture(monkeypatch, tmp_path, enrolled)
    owned.register_local_source(11, 22)
    admitted_from_ns = time_ns()
    missing_runtime_origin = case in {"orphan-control", "changed-control-admission"}
    if case != "never-admitted":
        monkeypatch.setattr("netconsole.backend.electron_integer_quick_ping.runtime_mode", lambda: RuntimeMode.DESKTOP)
        monkeypatch.setattr("netconsole.application.rail_transit.v2_persistent_quick_ping_native.runtime_mode",
                            lambda: RuntimeMode.DESKTOP)
        for module in (provision, raw):
            monkeypatch.setattr(module, "pin_persistent_windows_root", runtime.pin_persistent_windows_root)
            monkeypatch.setattr(module, "_write_marker_handle", lambda path, data: path.write_bytes(data))
        owned.prepare_quick_ping(11, 22)
        with closing(sqlite3.connect(leaf / "tasks.sqlite3")) as db, db:
            if case in {"changed-admission", "changed-control-admission"}:
                db.execute("UPDATE collection_admissions SET address_id=address_id+1")
            else:
                db.execute("DELETE FROM collection_admissions")
            if missing_runtime_origin:
                db.execute("DELETE FROM quick_ping_runtime_origins")
    successor = runtime.ProductRuntimeAdmission(owned._selection, owned._receipt, "b" * 32)
    successor._recovered_writer_launch_id = owned.launch_id
    with (successor.hold_site() as (site, root, _),
          hold_profile(successor) as (control, _, identity, _)):
        owner = {"launch_id": owned.launch_id, "source_id": identity.source_id,
                 "generation_id": identity.generation_id,
                 "plan": {"quick_ping": [{"device_id": 11, "address_id": 22}]}}
        def verify(**options):
            require_retired_resident_quick_ping_terminal(
                successor, site, root, control, owner, admitted_from_ns=admitted_from_ns, **options,
            )

        if case == "never-admitted":
            with pytest.raises(PermissionError, match="lacks its original Tasks bindings"):
                verify()
            verify(allow_unadmitted=True)
        else:
            expected = "CONTROL origin" if missing_runtime_origin else "Quick Ping origin"
            with pytest.raises(PermissionError, match=f"{expected} lacks its original collection admission"):
                verify(allow_unadmitted=True)


@pytest.mark.parametrize("case", ["unclaimed", "captured", "raw-without-receipt", "legacy-origin", "unbound-intermediate"])
def test_quick_ping_writer_exit_preserves_original_claim_and_probe_raw(monkeypatch, tmp_path, enrolled, case):  # noqa: F811
    owned, leaf, control, _, _ = runtime_site_fixture(monkeypatch, tmp_path, enrolled)
    owned.register_local_source(11, 22)
    monkeypatch.setattr("netconsole.backend.electron_integer_quick_ping.runtime_mode", lambda: RuntimeMode.DESKTOP)
    monkeypatch.setattr("netconsole.application.rail_transit.v2_persistent_quick_ping_native.runtime_mode",
                        lambda: RuntimeMode.DESKTOP)
    for module in (provision, raw):
        monkeypatch.setattr(module, "pin_persistent_windows_root", runtime.pin_persistent_windows_root)
        monkeypatch.setattr(module, "_write_marker_handle", lambda path, data: path.write_bytes(data))
    admitted_from_ns = time_ns()
    approval = owned.prepare_quick_ping(11, 22).approval
    start = approval.start
    admitted = start.approved_admission
    folder = leaf / "raw" / "quick_ping" / f"task-{admitted.task_id}-session-{admitted.session_id}"
    payload = b"original timed probe output"
    if case != "unclaimed":
        with owned.hold_site() as (site, _, __):
            claim = _claim_dispatch_under_held_pins(site, start.scope.approved_request, admitted, start.approved_address)
        raw.persist_quick_ping_raw(approval.slots[0], claim, payload, _STAMP, 1000)
        if case == "raw-without-receipt":
            (folder / "2.raw").write_bytes(b"interrupted write before the paired receipt")

    if case in {"legacy-origin", "unbound-intermediate"}:
        with closing(sqlite3.connect(leaf / "tasks.sqlite3")) as db, db:
            db.execute("DELETE FROM quick_ping_runtime_origins WHERE task_id=?", (admitted.task_id,))
    expected = {path: path.read_bytes() for path in folder.iterdir()}
    successor = runtime.ProductRuntimeAdmission(owned._selection, owned._receipt, "b" * 32)
    assert recover_verified_writer_quick_ping(successor) == (0, 0)
    successor._recovered_writer_launch_id = owned.launch_id
    if case == "unbound-intermediate":
        successor._recovered_writer_launch_id = "f" * 32
        successor._intermediate_writer_launch_ids = frozenset({owned.launch_id})
        assert recover_verified_writer_quick_ping(successor) == (0, 1)
        assert {path: path.read_bytes() for path in folder.iterdir()} == expected
        assert not list(control.glob("quick-ping-runtime-*-interrupted.proof"))
        with closing(sqlite3.connect(leaf / "tasks.sqlite3")) as db:
            assert db.execute("SELECT task_id,session_id,state FROM tasks JOIN sessions USING (task_id)").fetchall() == [
                (admitted.task_id, admitted.session_id, "DISPATCH_CLAIMED"),
            ]
        with closing(sqlite3.connect(leaf / "history.sqlite3")) as db:
            assert db.execute("SELECT task_id FROM collection_history_index").fetchall() == []
        return
    pending = int(case == "raw-without-receipt")
    assert recover_verified_writer_quick_ping(successor) == (1 - pending, pending)
    assert recover_verified_writer_quick_ping(successor) == (0, pending)
    assert {path: path.read_bytes() for path in folder.iterdir()} == expected
    with (successor.hold_site() as (site, root, _),
          hold_profile(successor) as (protected_control, _, identity, _)):
        owner = {"launch_id": owned.launch_id, "source_id": identity.source_id,
                 "generation_id": identity.generation_id,
                 "plan": {"quick_ping": [{"device_id": 11, "address_id": 22}, {"device_id": 33, "address_id": 23}]}}
        def verify(**options):
            require_retired_resident_quick_ping_terminal(
                successor, site, root, protected_control, owner, admitted_from_ns=admitted_from_ns, **options,
            )

        if pending:
            with pytest.raises(PermissionError, match="lacks its terminal History record"):
                verify(allow_unadmitted=True)
        elif case != "legacy-origin":
            with pytest.raises(PermissionError, match="complete target selection"):
                verify()
            verify(allow_unadmitted=True)
    with closing(sqlite3.connect(leaf / "tasks.sqlite3")) as db:
        assert db.execute("SELECT task_id,session_id,state FROM tasks JOIN sessions USING (task_id)").fetchall() == [
            (admitted.task_id, admitted.session_id, "DISPATCH_CLAIMED" if pending else "CANCELLED"),
        ]
    with closing(sqlite3.connect(leaf / "history.sqlite3")) as db:
        assert db.execute("SELECT task_id,session_id,outcome FROM collection_history_index").fetchall() == (
            [] if pending else [(admitted.task_id, admitted.session_id, "CANCELLED")]
        )
        assert db.execute("SELECT count(*) FROM quick_ping_facts").fetchone() == (0,)
    if pending:
        assert not list(control.glob("quick-ping-runtime-*-interrupted.proof"))
    else:
        proof_path, = control.glob("quick-ping-runtime-*-interrupted.proof")
        proof = json.loads(proof_path.read_bytes())
        assert (proof["task_id"], proof["session_id"]) == (admitted.task_id, admitted.session_id)
        assert [receipt["raw_sha256"] for receipt in proof["receipts"]] == (
            [hashlib.sha256(payload).hexdigest()] if case in {"captured", "legacy-origin"} else []
        )
        admitted_next = successor.prepare_quick_ping(11, 22).approval.start.approved_admission
        assert admitted_next.task_id > admitted.task_id and admitted_next.session_id > admitted.session_id

    restarted = runtime.ProductRuntimeAdmission(owned._selection, owned._receipt, "c" * 32)
    with restarted.hold_site() as (site, root, _):
        rows, _, _ = read_persisted_task_page(site, operation="QUICK_PING")
        add_interrupted_quick_ping_receipts(restarted, site, rows)
        original, = (row for row in rows if row["task_id"] == admitted.task_id)
        assert original["quick_ping_fact_evidence"] is None
        if case in {"captured", "legacy-origin"}:
            receipt = hashlib.sha256((folder / "1.receipt").read_bytes()).hexdigest()
            assert original["quick_ping_interrupted_raw"] == {
                "capture_launch_id": owned.launch_id, "probes": [{"sequence": 0, "receipt_sha256": receipt}],
            }
            query = dict(task=admitted.task_id, session=admitted.session_id, launch=owned.launch_id,
                         probe_sequence=0, receipt_sha256=receipt)
            assert read_interrupted_quick_ping_raw(restarted, site, root, **query) == payload
            assert read_interrupted_quick_ping_raw(restarted, site, root, **(query | {"session": admitted.session_id + 1})) is None
            for forged in ({"receipt_sha256": "d" * 64}, {"probe_sequence": 1}):
                with pytest.raises(PermissionError, match="no matching verified probe"):
                    read_interrupted_quick_ping_raw(restarted, site, root, **(query | forged))
            original_proof = proof_path.read_bytes()
            proof_path.write_bytes(original_proof.replace(b'"generation_id":', b'"wrong_generation_id":'))
            with pytest.raises(PermissionError, match="retirement evidence differs"):
                read_interrupted_quick_ping_raw(restarted, site, root, **query)
            proof_path.write_bytes(original_proof)
            (folder / "1.raw").write_bytes(b"changed timed probe output!")
            with pytest.raises(PermissionError, match="receipt differs"):
                read_interrupted_quick_ping_raw(restarted, site, root, **query)
        else:
            assert "quick_ping_interrupted_raw" not in original
            query = dict(task=admitted.task_id, session=admitted.session_id, launch=owned.launch_id,
                         probe_sequence=0, receipt_sha256="d" * 64)
            if pending:
                assert read_interrupted_quick_ping_raw(restarted, site, root, **query) is None
            else:
                with pytest.raises(PermissionError, match="no matching verified probe"):
                    read_interrupted_quick_ping_raw(restarted, site, root, **query)


@pytest.mark.parametrize("case", ("exact", "exact-intermediate", "legacy", "missing", "foreign_launch", "shared_conflict",
                                   "history_conflict", "raw_allocation", "claimed"))
def test_retired_quick_ping_preparation_requires_exact_unused_origin(monkeypatch, tmp_path, enrolled, case):  # noqa: F811
    owned, leaf, control, _, _ = runtime_site_fixture(monkeypatch, tmp_path, enrolled)
    owned.register_local_source(11, 22)
    exact = case in {"exact", "exact-intermediate"}
    successor = runtime.ProductRuntimeAdmission(owned._selection, owned._receipt, "b" * 32)
    with owned.hold_site() as (site, _, __), owned.hold_local_source(site) as source:
        target = resolve_runtime_target(site, 11, 22, source_id=source.source_id, generation_id=source.generation_id)
        request, admitted = admit_runtime_quick_ping(
            site, target, runtime_launch_id=None if case == "legacy" else owned.launch_id,
        )
        if case == "claimed":
            _claim_dispatch_under_held_pins(site, request, admitted, target.address)
        if exact:
            _, active = admit_runtime_quick_ping(site, target, runtime_launch_id=successor.launch_id)

    folder = leaf / "raw" / "quick_ping" / f"task-{admitted.task_id}-session-{admitted.session_id}"
    if case == "raw_allocation":
        folder.mkdir(parents=True)
        (folder / "1.raw").write_bytes(b"retained partial allocation")
    with closing(sqlite3.connect(leaf / "tasks.sqlite3")) as db, db:
        if case == "legacy":
            assert db.execute("SELECT 1 FROM sqlite_schema WHERE name='quick_ping_runtime_origins'").fetchone() is None
        else:
            assert db.execute(
                "SELECT launch_id FROM quick_ping_runtime_origins WHERE task_id=? AND session_id=?",
                (admitted.task_id, admitted.session_id),
            ).fetchone() == (owned.launch_id,)
        if case == "missing":
            db.execute("DELETE FROM quick_ping_runtime_origins")
        if case == "foreign_launch":
            db.execute("UPDATE quick_ping_runtime_origins SET launch_id=?", ("e" * 32,))
        if case == "shared_conflict":
            db.execute("UPDATE collection_admissions SET address_id=address_id+1")
    if case == "history_conflict":
        with closing(sqlite3.connect(leaf / "history.sqlite3")) as db, db:
            db.execute(
                """INSERT INTO collection_history_index(task_id,session_id,site_id,operation,source_id,generation_id,
                       device_id,address_id,role,observed_at_ns,outcome) VALUES (?, ?, ?, 'QUICK_PING', ?, ?, ?, ?, ?, 1, 'CANCELLED')""",
                (admitted.task_id, admitted.session_id, admitted.site_id, request.source_id, request.generation_id,
                 request.device_id, request.address_id, request.role),
            )
    if exact:
        peer = leaf.parent / str(admitted.site_id + 1)
        peer.mkdir()
        peer_tasks = peer / "tasks.sqlite3"
        with closing(sqlite3.connect(leaf / "tasks.sqlite3")) as db, closing(sqlite3.connect(peer_tasks)) as other:
            db.backup(other)
            with other:
                other.execute("UPDATE site_meta SET site_id=?", (admitted.site_id + 1,))
        peer_before = peer_tasks.read_bytes()
    assert recover_verified_writer_quick_ping(successor) == (0, 0)
    successor._recovered_writer_launch_id = owned.launch_id
    if case == "exact-intermediate":
        successor._recovered_writer_launch_id = "f" * 32
        successor._intermediate_writer_launch_ids = frozenset({owned.launch_id})
    pending = int(case in {"shared_conflict", "history_conflict", "raw_allocation", "claimed"})
    assert recover_verified_writer_quick_ping(successor) == (int(exact), pending)
    assert recover_verified_writer_quick_ping(successor) == (0, pending)

    expected_state = "PREPARATION_ABANDONED" if exact else "DISPATCH_CLAIMED" if case == "claimed" else "ADMITTED"
    expected_rows = [(admitted.task_id, admitted.session_id, expected_state)]
    if exact:
        expected_rows.append((active.task_id, active.session_id, "ADMITTED"))
        assert peer_tasks.read_bytes() == peer_before
    with closing(sqlite3.connect(leaf / "tasks.sqlite3")) as db:
        assert db.execute("SELECT task_id,session_id,state FROM tasks JOIN sessions USING(task_id) ORDER BY task_id").fetchall() == expected_rows
    with closing(sqlite3.connect(leaf / "history.sqlite3")) as db:
        assert db.execute("SELECT count(*) FROM collection_history_index").fetchone() == (int(case == "history_conflict"),)
        assert db.execute("SELECT count(*) FROM quick_ping_facts").fetchone() == (0,)
        assert db.execute("SELECT count(*) FROM quick_ping_completion_evidence").fetchone() == (0,)
    assert not list(control.glob("quick-ping-runtime-*.proof"))
    if case == "raw_allocation":
        assert (folder / "1.raw").read_bytes() == b"retained partial allocation"
    else:
        assert not folder.parent.exists()
