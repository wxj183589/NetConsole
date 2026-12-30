"""Original Quick Ping task and Raw evidence survive an interrupted writer."""

from contextlib import closing
import hashlib
import json
import sqlite3

import pytest

from netconsole.application.rail_transit import v2_persistent_quick_ping_raw as raw
from netconsole.application.rail_transit import v2_persistent_quick_ping_raw_provision as provision
from netconsole.backend import v2_product_runtime_admission as runtime
from netconsole.backend.v2_product_runtime_quick_ping_recovery import (
    add_interrupted_quick_ping_receipts, read_interrupted_quick_ping_raw, recover_verified_writer_quick_ping,
)
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.repositories.v2_persistent_collection_tasks import read_persisted_task_page
from netconsole.repositories.v2_persistent_quick_ping_admission import _claim_dispatch_under_held_pins
from test_v2_persistent_collector_lease import enrolled  # noqa: F401
from test_v2_product_runtime_heartbeat import _STAMP, runtime_site_fixture


@pytest.mark.parametrize("case", ["unclaimed", "captured", "raw-without-receipt"])
def test_quick_ping_writer_exit_preserves_original_claim_and_probe_raw(monkeypatch, tmp_path, enrolled, case):  # noqa: F811
    owned, leaf, control, _, _ = runtime_site_fixture(monkeypatch, tmp_path, enrolled)
    owned.register_local_source(11, 22)
    monkeypatch.setattr("netconsole.backend.electron_integer_quick_ping.runtime_mode", lambda: RuntimeMode.DESKTOP)
    monkeypatch.setattr("netconsole.application.rail_transit.v2_persistent_quick_ping_native.runtime_mode",
                        lambda: RuntimeMode.DESKTOP)
    for module in (provision, raw):
        monkeypatch.setattr(module, "pin_persistent_windows_root", runtime.pin_persistent_windows_root)
        monkeypatch.setattr(module, "_write_marker_handle", lambda path, data: path.write_bytes(data))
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

    expected = {path: path.read_bytes() for path in folder.iterdir()}
    successor = runtime.ProductRuntimeAdmission(owned._selection, owned._receipt, "b" * 32)
    assert recover_verified_writer_quick_ping(successor) == (0, 0)
    monkeypatch.setattr(runtime.ProductRuntimeAdmission, "recovered_writer_launch_id",
                        property(lambda instance: owned.launch_id if instance is successor else None), raising=False)
    pending = int(case == "raw-without-receipt")
    assert recover_verified_writer_quick_ping(successor) == (1 - pending, pending)
    assert recover_verified_writer_quick_ping(successor) == (0, pending)
    assert {path: path.read_bytes() for path in folder.iterdir()} == expected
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
            [hashlib.sha256(payload).hexdigest()] if case == "captured" else []
        )
        admitted_next = successor.prepare_quick_ping(11, 22).approval.start.approved_admission
        assert admitted_next.task_id > admitted.task_id and admitted_next.session_id > admitted.session_id

    restarted = runtime.ProductRuntimeAdmission(owned._selection, owned._receipt, "c" * 32)
    with restarted.hold_site() as (site, root, _):
        rows, _, _ = read_persisted_task_page(site, operation="QUICK_PING")
        add_interrupted_quick_ping_receipts(restarted, site, rows)
        original, = (row for row in rows if row["task_id"] == admitted.task_id)
        assert original["quick_ping_fact_evidence"] is None
        if case == "captured":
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
