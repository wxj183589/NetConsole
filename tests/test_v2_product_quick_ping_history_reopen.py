"""Product History authorization and paging over persisted synthetic Tasks/Facts after restart."""

from contextlib import ExitStack, closing, contextmanager
import json
import os
from pathlib import Path
import sqlite3
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from netconsole.backend import v2_persistent_catalog as catalog
from netconsole.backend import v2_persistent_quick_ping_history as quick_history
from netconsole.backend import v2_product_host_approval as owner
from netconsole.backend import v2_product_quick_ping_completion as witness_owner
from netconsole.backend import v2_product_quick_ping_history_approve as issuer
from netconsole.core.v2_integer_identity import encode_id
from netconsole.repositories.v2_persistent_quick_ping_facts import PublishedQuickPingFact
from netconsole.storage import v2_host_operator_approval as storage
from netconsole.storage.v2_catalog_operator_receipt import (
    ApprovedCatalogReceipt, ApprovedCatalogSelection, TrustedCatalogReceiptLocation, read_fixed_catalog_selection,
)
from netconsole.storage.v2_persistent_bootstrap import pin_operator_private_windows_profile
from test_v2_persistent_collector_lease import (
    _completed_history_approval, _snapshot,
    enrolled as enrolled, facts_trial as facts_trial, quick_ping as quick_ping,
)
from test_v2_product_quick_ping_native_control import _acl, _record, control_temp as control_temp


def _payload(record):
    return json.dumps(record, sort_keys=True, separators=(",", ":")).encode()


def _exercise_history_reopen(facts_trial, tmp_path, monkeypatch, *, native_control=None):
    facts, execution, _tasks, history, _paths, proof = facts_trial
    prior = execution.launch_id
    completion = facts.publish_verified_quick_ping_completion(
        execution, proof(losses=(1,)), current_launch_id=prior,
    )
    exact = _completed_history_approval(facts, execution, completion)
    enrollment, req, admitted = exact.reservation.enrollment, exact.request, exact.admitted
    volume = enrollment.approved_root_volume_id
    receipt = ApprovedCatalogReceipt(
        enrollment.root, volume, enrollment.approved_root_file_id, enrollment.site_id, 3,
        enrollment.approved_snapshot_sha256, enrollment.approved_ready_marker_sha256,
    )
    if native_control is None:
        # The emulated ACL driver maps logical authority to backing bytes.
        control = Path.cwd() / "NetConsole-V2-Operator" / "catalog-control"
        backing = tmp_path / "synthetic-control-bytes"
        backing.mkdir()
        location = TrustedCatalogReceiptLocation(control, volume, "8" * 32)
        selection = ApprovedCatalogSelection(location, enrollment.site_id)
    else:
        operator = native_control / "NetConsole-V2-Operator"
        operator.mkdir()
        _acl(operator)
        control = backing = operator / "catalog-control"
        control.mkdir()
        _acl(control)
        with pin_operator_private_windows_profile(control) as pinned_profile:
            location = TrustedCatalogReceiptLocation(control, pinned_profile.volume_id, pinned_profile.file_id)
        _record(
            operator / "catalog-selection.json", kind="netconsole-v2-catalog-selection", schema=1,
            site_id=encode_id(enrollment.site_id), volume_id=location.volume_id, file_id=location.file_id,
        )
        selection = read_fixed_catalog_selection(operator)
        assert selection.location == location and selection.site_id == enrollment.site_id

    witness_path = backing / issuer._WITNESS
    grant_path = backing / issuer._HISTORY_FILENAME
    witness_path.touch(exist_ok=False)
    grant_path.touch(exist_ok=False)
    if native_control is None:
        witness_id, destination_id = "9" * 32, "7" * 32
    else:
        with pin_operator_private_windows_profile(control) as pinned_profile, ExitStack() as held:
            witness_id, destination_id = (
                bytes(pinned_profile.api.open_checked(
                    path, held, directory=False, read_control=True, snapshot_reader=True,
                )[1].file_id).hex()
                for path in (witness_path, grant_path)
            )
    witness = dict(
        kind=issuer._WITNESS_KIND, schema=1, site_id=str(enrollment.site_id),
        root_volume_id=volume, root_file_id=receipt.root_file_id, ready_marker_sha256=receipt.ready_marker_sha256,
        static_snapshot_sha256=receipt.static_snapshot_sha256, guard_file_id=exact.reservation.guard_file_id,
        static_file_id=exact.static_file_id, tasks_file_id=exact.tasks_file_id, history_file_id=exact.history_file_id,
        admission_id=req.admission_id, source_id=req.source_id, generation_id=req.generation_id,
        device_id=req.device_id, address_id=req.address_id, role=req.role, task_id=admitted.task_id,
        session_id=admitted.session_id, prior_launch_id=completion.launch_id, expected_facts_sha256=completion.facts_sha256,
    )
    assert issuer._decode_completed_quick_ping_approval(receipt, witness) == exact
    clock = 1_234_567
    intent = {**witness, "kind": issuer._INTENT_KIND, "destination_file_id": destination_id,
              "issued_at_unix": clock - 10, "expires_at_unix": clock + 100}
    # The fixture supplies only independent intent records and empty slots.
    # The real Host witness writer takes the committed completion, and the
    # separate actual issuer validates it before producing the read grant.
    (backing / issuer._INTENT).write_bytes(_payload(intent))
    capture = {key: value for key, value in witness.items() if key != "expected_facts_sha256"}
    capture.update(kind=witness_owner._INTENT_KIND, destination_file_id=witness_id)
    (backing / witness_owner._INTENT_FILENAME).write_bytes(_payload(capture))
    positions = {}

    def read_snapshot(handle, length):
        start = positions[handle]
        data = handle.read_bytes()[start:start + length]
        assert len(data) == length
        positions[handle] += length
        return data

    @contextmanager
    def protected(path):
        assert path == control

        def opened(candidate, _held, **flags):
            assert candidate.parent == path
            handle = backing / candidate.name
            if flags.get("raw_writer"):
                assert handle in {witness_path, grant_path}
            if not handle.exists():
                raise FileNotFoundError(candidate)
            positions[handle] = 0
            ident = witness_id if handle == witness_path else destination_id
            return handle, SimpleNamespace(volume=int(volume, 16), file_id=bytes.fromhex(ident))

        yield SimpleNamespace(
            volume_id=volume, file_id=location.file_id,
            api=SimpleNamespace(open_checked=opened, snapshot_length=lambda handle, _limit: handle.stat().st_size,
                                read_snapshot=read_snapshot, rewind=lambda handle: positions.__setitem__(handle, 0)),
            acl=SimpleNamespace(check=lambda *_args, **_kwargs: None),
        )

    @contextmanager
    def pinned(exact_enrollment):
        assert exact_enrollment == enrollment
        yield SimpleNamespace(site_id=enrollment.site_id, active=lambda: True)

    def flush(handle, payload):
        with handle.open("r+b") as output:
            assert not output.read()
            output.write(payload)
            output.flush()
            os.fsync(output.fileno())
            positions[handle] = output.tell()

    if native_control is None:
        monkeypatch.setattr(storage, "_protected_profile", protected)
        monkeypatch.setattr(issuer, "read_fixed_catalog_selection", lambda _profile: selection)
        monkeypatch.setattr(issuer, "_write_marker_handle", flush)
        monkeypatch.setattr(witness_owner, "_write_marker_handle", flush)

    # Test DATA remains under pytest, never admitted as product operational
    # DATA. Only that enrollment receipt/lease and DATA handles are adapted.
    # CONTROL ACLs, writer, rewind, readback, and grant reads stay native.
    monkeypatch.setattr(catalog, "open_pinned_catalog_scope", pinned)
    monkeypatch.setattr(issuer, "read_approved_catalog_receipt", lambda *_args, **_kwargs: receipt)
    assert witness_owner.persist_product_quick_ping_completion(
        selection, receipt, execution, completion, static_file_id=exact.static_file_id,
    )
    assert json.loads(witness_path.read_bytes()) == witness
    assert grant_path.read_bytes() == b""
    monkeypatch.setattr(issuer, "time", lambda: clock)
    monkeypatch.setattr(facts, "_cold_verified_slot", lambda *_args, **_kwargs: pytest.fail("History reopened Raw"))
    monkeypatch.setattr(owner, "IntegerQuickPingDesktopApplication",
                        lambda *_args: pytest.fail("History started collection"))
    token = "v" * 32
    headers = {"x-netconsole-session": token}
    url = "/api/v2/integer/quick-ping/history"

    def params(launch):
        return dict(site_id=str(enrollment.site_id), launch_id=launch, prior_launch_id=prior,
                    task_id=str(admitted.task_id), session_id=str(admitted.session_id), limit=1)

    before = _snapshot(enrollment.root)
    launch_before_grant = "b" * 32
    bound, live = owner.ProductCollectorApprovalProvider().bind(selection, receipt, launch_before_grant)
    assert bound is None and live is None
    with catalog.open_v2_persistent_catalog(enrollment, session_token=token, launch_id=launch_before_grant) as app:
        with TestClient(app) as client:
            assert client.get(url, headers=headers, params=params(launch_before_grant)).status_code == 403

    if native_control is not None:
        _acl(witness_path, shared=True)
        with pytest.raises(ValueError, match="unrelated identity"):
            issuer.approve_fixed_product_quick_ping_history(control.parent, confirm=lambda _selected: pytest.fail(
                "untrusted CONTROL witness reached operator confirmation",
            ))
        assert grant_path.read_bytes() == b""
        _acl(witness_path)
    assert issuer.approve_fixed_product_quick_ping_history(
        control.parent, confirm=lambda selected: selected == exact,
    ) == exact
    assert _snapshot(enrollment.root) == before
    # Deliberately change only the disposable synthetic current Static IP.
    # Prior History still exposes the original address ID/role, never the new IP.
    with closing(sqlite3.connect(history.parent / "static.sqlite3")) as db, db:
        db.execute("UPDATE management_addresses SET address='192.0.2.99' WHERE address_id=?", (req.address_id,))
    before = _snapshot(enrollment.root)
    # Simulated restart: new provider, session-bound Catalog, and storage pins.
    restarted = "c" * 32
    bound, live = owner.ProductCollectorApprovalProvider().bind(selection, receipt, restarted)
    assert bound.quick_ping_application_factory is None and live is None
    with catalog.open_v2_persistent_catalog(
        enrollment, session_token=token, launch_id=restarted, quick_ping_prior_history=bound.quick_ping_prior_history,
    ) as app, TestClient(app) as client:
        assert client.get(url, headers=headers, params=params(launch_before_grant)).status_code == 409
        assert client.get(url, params=params(restarted)).status_code == 401
        assert client.get(url, headers=headers, params={**params(restarted), "after_probe_sequence": -1}).status_code == 422
        assert client.get(url, headers=headers, params={**params(restarted), "session_id": "2"}).status_code == 403

        for seq, after in [(0, {}), (1, {"after_probe_sequence": 0}), (2, {"after_probe_sequence": 1})]:
            page = client.get(url, headers=headers, params=params(restarted) | after)
            assert page.status_code == 200
            assert page.headers["cache-control"] == "no-store"
            result = page.json()
            assert result["prior_launch_id"] == prior and result["launch_id"] == restarted
            assert result["target"] == {
                "device_id": encode_id(req.device_id), "address_id": encode_id(req.address_id),
                "role": "BACKUP", "approved_address": None,
            }
            assert "192.0.2.99" not in page.text
            assert result["has_more"] is (seq < 2)
            assert result["next_cursor"] == (seq if seq < 2 else None)
            [item] = result["facts"]
            assert item["probe_sequence"] == seq
            assert item["outcome"] == ("NO_REPLY" if seq == 1 else "REPLY")
            assert (item["rtt_ms"] is None) == (seq == 1)
        terminal = client.get(url, headers=headers, params={**params(restarted), "after_probe_sequence": 2})
        assert terminal.json()["facts"] == [] and terminal.json()["next_cursor"] is None

        # The fixture's received timestamp is 00:01:00.123 +08:00.
        # The same absolute instant on the previous UTC day is inclusive.
        window = {
            "received_from": "2026-12-20T16:01:00.123Z",
            "received_before": "2026-12-21T00:01:00.124+08:00",
        }
        for seq, after in [(0, {}), (1, {"after_probe_sequence": 0}), (2, {"after_probe_sequence": 1})]:
            selected = client.get(url, headers=headers, params=params(restarted) | window | after)
            assert selected.status_code == 200
            assert [fact["probe_sequence"] for fact in selected.json()["facts"]] == [seq]
            assert selected.json()["next_cursor"] == (seq if seq < 2 else None)
        empty_window = {
            "received_from": "2026-12-20T16:00:59Z",
            "received_before": "2026-12-20T16:01:00.123Z",
        }
        empty = client.get(url, headers=headers, params=params(restarted) | empty_window)
        assert empty.status_code == 200
        assert empty.json()["facts"] == []
        assert empty.json()["target"]["role"] == "BACKUP" and empty.json()["target"]["approved_address"] is None
        assert empty.json()["has_more"] is False and empty.json()["next_cursor"] is None
        unpaged = params(restarted)
        del unpaged["limit"]
        all_selected = client.get(url, headers=headers, params=unpaged | window)
        assert [fact["probe_sequence"] for fact in all_selected.json()["facts"]] == [0, 1, 2]
        assert all_selected.json()["has_more"] is False
        for invalid in (
            {"received_from": window["received_from"]},
            {"received_before": window["received_before"]},
            window | {"received_before": "2026-12-20T16:01:00.123Z"},
            window | {"received_from": "2026-12-20T16:01:00.125Z"},
            window | {"received_from": "2026-12-20T16:01:00.123"},
            window | {"received_from": "2026-12-20T16:01:00+24:00"},
            window | {"received_from": "2026-02-30T00:00:00Z"},
        ):
            rejected = client.get(url, headers=headers, params=params(restarted) | invalid)
            assert rejected.status_code == 400
            assert rejected.headers["cache-control"] == "no-store"
        assert client.get(url, headers=headers, params=params(restarted) | window | {
            "session_id": "2",
        }).status_code == 403
        assert _snapshot(enrollment.root) == before

        # Page one and an empty time window must still verify all committed facts.
        with closing(sqlite3.connect(history)) as db, db:
            db.execute("UPDATE quick_ping_facts SET rtt_ms=55 WHERE probe_sequence=2")
        assert client.get(url, headers=headers, params=params(restarted)).status_code == 503
        assert client.get(url, headers=headers, params=params(restarted) | empty_window).status_code == 503
        grant_path.unlink()
        assert client.get(url, headers=headers, params=params(restarted)).status_code == 403


def test_product_reopen_pages_only_approved_unchanged_committed_history(facts_trial, tmp_path, monkeypatch):
    _exercise_history_reopen(facts_trial, tmp_path, monkeypatch)


@pytest.mark.skipif(os.name != "nt", reason="requires native Windows NTFS CONTROL")
def test_native_control_witness_grant_and_product_history_reopen(facts_trial, tmp_path, monkeypatch, control_temp):
    _exercise_history_reopen(facts_trial, tmp_path, monkeypatch, native_control=control_temp)


def test_verified_history_range_keeps_probe_cursor_during_wall_clock_rollback():
    probes = tuple(
        PublishedQuickPingFact(seq, stamp, "REPLY", 0.1, str(seq) * 64)
        for seq, stamp in enumerate((
            "2026-12-21T12:00:00.123+00:00",
            "2026-12-21T12:00:01.123+00:00",
            "2026-12-21T12:00:00.122+00:00",
        ))
    )
    window = quick_history.parse_quick_ping_history_range(
        "2026-12-21T20:00:00.122+08:00", "2026-12-21T12:00:01.123Z",
    )
    first, cursor = quick_history.page_verified_quick_ping_history(
        probes, after=None, limit=1, received_range=window,
    )
    assert first == (probes[0],) and cursor == 0
    second, end = quick_history.page_verified_quick_ping_history(
        probes, after=cursor, limit=1, received_range=window,
    )
    assert second == (probes[2],) and end is None


def test_enrolled_catalog_raw_replay_uses_verified_receipt_after_out_of_order_capture(facts_trial):
    from hashlib import sha256
    from netconsole.backend.v2_persistent_catalog import _select_enrolled_quick_ping_raw

    facts, execution, _tasks, _history, paths, proof = facts_trial
    run = proof(sequences=(2, 0, 1))
    facts.publish_verified_quick_ping_completion(execution, run, current_launch_id=execution.launch_id)
    probes = facts.read_published_quick_ping_facts(execution)
    raw_by_receipt = {
        receipt.receipt_sha256: paths[1 + slot * 2].read_bytes()
        for slot, receipt in enumerate(run.receipts)
    }
    raw_pairs = tuple(
        (slot + 1, "", paths[1 + slot * 2].read_bytes(), paths[2 + slot * 2].read_bytes())
        for slot in range(len(run.receipts))
    )

    selected = [
        _select_enrolled_quick_ping_raw(
            probes, raw_pairs, origin="NATIVE_CAPTURE", probe_sequence=probe.probe_sequence,
            receipt_sha256=probe.receipt_sha256,
        )
        for probe in probes
    ]
    assert selected == [raw_by_receipt[probe.receipt_sha256] for probe in probes]
    with pytest.raises(PermissionError):
        _select_enrolled_quick_ping_raw(
            probes, raw_pairs, origin="MACHINE_RETURN", probe_sequence=probes[0].probe_sequence,
            receipt_sha256=probes[0].receipt_sha256,
        )
    with pytest.raises(PermissionError):
        _select_enrolled_quick_ping_raw(
            probes, raw_pairs, origin="NATIVE_CAPTURE", probe_sequence=probes[0].probe_sequence,
            receipt_sha256="f" * 64,
        )
    missing_probe = probes[-1]
    missing_receipt = tuple(
        pair for pair in raw_pairs if sha256(pair[3]).hexdigest() != missing_probe.receipt_sha256
    )
    with pytest.raises(ValueError, match="not uniquely cold-verified"):
        _select_enrolled_quick_ping_raw(
            probes, missing_receipt, origin="NATIVE_CAPTURE", probe_sequence=missing_probe.probe_sequence,
            receipt_sha256=missing_probe.receipt_sha256,
        )
    selected_pair = next(pair for pair in raw_pairs if sha256(pair[3]).hexdigest() == probes[0].receipt_sha256)
    duplicate_receipt = (*raw_pairs, selected_pair)
    with pytest.raises(ValueError, match="not uniquely cold-verified"):
        _select_enrolled_quick_ping_raw(
            probes, duplicate_receipt, origin="NATIVE_CAPTURE", probe_sequence=probes[0].probe_sequence,
            receipt_sha256=probes[0].receipt_sha256,
        )


def test_quick_ping_raw_selection_uses_exact_receipt_when_capture_slots_are_out_of_order():
    from hashlib import sha256
    from netconsole.application.rail_transit.v2_persistent_quick_ping_facts import (
        _select_verified_quick_ping_raw,
    )

    probe_zero_receipt = b"receipt for probe zero"
    probe_one_receipt = b"receipt for probe one"
    raw_pairs = (
        (1, "2026-12-21T12:00:00.000+00:00", b"probe one raw", probe_one_receipt),
        (2, "2026-12-21T12:00:01.000+00:00", b"probe zero raw", probe_zero_receipt),
    )

    assert _select_verified_quick_ping_raw(raw_pairs, sha256(probe_zero_receipt).hexdigest()) == b"probe zero raw"
    assert _select_verified_quick_ping_raw(raw_pairs, sha256(probe_one_receipt).hexdigest()) == b"probe one raw"
    with pytest.raises(ValueError, match="not uniquely cold-verified"):
        _select_verified_quick_ping_raw(raw_pairs, "f" * 64)


def test_approved_quick_ping_raw_replays_probe_receipts_after_out_of_order_capture(facts_trial):
    facts, execution, _tasks, _history, paths, proof = facts_trial
    run = proof(sequences=(2, 0, 1))
    completion = facts.publish_verified_quick_ping_completion(
        execution, run, current_launch_id=execution.launch_id,
    )
    scope = execution.start.scope
    approval = facts.TrustedQuickPingCompletedReadApproval(
        scope.reservation, (b"s" * 16).hex(), scope.tasks_file_id, execution.history_file_id,
        scope.approved_request, run.claim.admitted, completion.launch_id, completion.facts_sha256,
    )
    raw_by_receipt = {
        receipt.receipt_sha256: paths[1 + slot * 2].read_bytes()
        for slot, receipt in enumerate(run.receipts)
    }

    probes = facts.read_completed_quick_ping_history(approval)
    assert [facts.read_approved_quick_ping_raw(approval, probe.probe_sequence, probe.receipt_sha256)
            for probe in probes] == [raw_by_receipt[probe.receipt_sha256] for probe in probes]
