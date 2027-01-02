"""Prior-run fixed approval reads existing native product proof, Raw and Facts only."""

from contextlib import ExitStack, closing, contextmanager
from dataclasses import replace
from hashlib import sha256
from io import StringIO
import json
import os
import sqlite3
from threading import Event

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from netconsole.application.rail_transit import v2_persistent_heartbeat as native_heartbeat
from netconsole.application.rail_transit import v2_persistent_heartbeat_desktop as adapter
from netconsole.backend import v2_persistent_catalog as catalog
from netconsole.backend import v2_persistent_catalog_child as child
from netconsole.backend import v2_persistent_heartbeat_history as history
from netconsole.backend import v2_product_heartbeat_approval as capture
from netconsole.backend import v2_product_heartbeat_history_approval as host
from netconsole.backend import v2_product_host_approval as provider
from netconsole.backend.desktop_session import DesktopSessionMiddleware
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from test_v2_persistent_heartbeat import _REPLY, _STAMP, _TIMEOUT
from test_v2_product_heartbeat_approval import _Child, _LAUNCH, _product_fixture, _wait

_CURRENT = "b" * 32
_TOKEN = "s" * 32
_HEADERS = {"x-netconsole-session": _TOKEN}
_PATH = "/api/v2/integer/heartbeat/history"


def _app(enrollment, reader, active=lambda: True):
    app = FastAPI()
    app.add_middleware(DesktopSessionMiddleware, token=_TOKEN)
    history.install_persistent_heartbeat_history_route(app, enrollment, _CURRENT, lease_active=active, reader=reader)
    return app


def _bytes(root):
    return {str(path.relative_to(root)): path.read_bytes() for path in root.rglob("*") if path.is_file()}


def _capture_fixture(monkeypatch, tmp_path, native):
    f = _product_fixture(monkeypatch, tmp_path, native=native)
    # Provision exact disposable pairs before the trusted capture (fixture
    # only), using existing native file identities in the Windows variant.
    for sequence in (2, 3):
        pair = []
        for suffix in ("raw", "receipt"):
            path = f.folder / f"{sequence}.{suffix}"
            path.touch()
            if native:
                with ExitStack() as held:
                    _, identity = f.driver.open_checked(path, held, directory=False, read_control=True, snapshot_reader=True)
                    pair.append(bytes(identity.file_id).hex())
            else:
                pair.append(f.driver.ids.setdefault(path, (len(f.driver.ids) + 123).to_bytes(16, "little")).hex())
        f.record["slots"].append(pair)

    def fping(**kwargs):
        f.invoked.append(kwargs)
        kwargs["process_observer"](_Child())
        for payload in (_REPLY, b"not a Fact", _TIMEOUT):
            kwargs["persist_timed_output"](payload, _STAMP, kwargs["timeout_ms"])
        assert kwargs["stop_event"].is_set()
        return iter(())

    monkeypatch.setattr(adapter, "run_fping_v5_json", fping)
    monkeypatch.setattr(history, "_protected_profile", capture._protected_profile)
    f.stage(f.record)
    digest = sha256(f.grant_path.read_bytes()).hexdigest()
    app = capture.bind_product_heartbeat_factory(f.selection, f.receipt, _LAUNCH)()
    app.start()
    _wait(lambda: app.state == "STOPPED" and not f.active_profiles)
    assert app.stop() and len(app.readback()) == 2
    assert len(f.invoked) == 1 and len(tuple(f.evidence.iterdir())) == 4
    # The original execution grant is gone after restart. A read grant is
    # independently staged by this synthetic operator, not minted by GET.
    f.grant_path.unlink()
    record = {
        **{key: value for key, value in f.record.items() if key in host._FIELDS},
        "kind": host._KIND, "audience_launch_id": _CURRENT, "capture_launch_id": _LAUNCH,
        "capture_grant_sha256": digest, "capture_slot_count": len(f.record["slots"]),
        "slots": [[sequence, *pair] for sequence, pair in enumerate(f.record["slots"], 1)],
    }
    assert record.keys() == host._FIELDS
    grant = f.control / host._FILENAME

    def stage(value):
        grant.write_bytes(json.dumps(value, sort_keys=True, separators=(",", ":")).encode())

    return f, record, grant, stage


@pytest.mark.parametrize("native", [False, pytest.param(True, marks=pytest.mark.skipif(
    os.name != "nt", reason="requires Windows native protected immutable proof and Raw handles"))])
def test_prior_heartbeat_history_verifies_all_approved_slots_and_pages_without_restarting(monkeypatch, tmp_path, native):
    f, record, grant, stage = _capture_fixture(monkeypatch, tmp_path, native)
    enrollment = f.slot.reservation.enrollment
    params = dict(site_id="12", launch_id=_CURRENT, prior_launch_id=_LAUNCH, run_id="21", limit=1)
    assert host.bind_product_heartbeat_history(f.selection, f.receipt, _CURRENT) is None
    with TestClient(_app(enrollment, None)) as client:
        assert client.get(_PATH, params=params, headers=_HEADERS).status_code == 403
    for invalid in (
        {"audience_launch_id": "c" * 32}, {"capture_launch_id": _CURRENT},
        {"capture_slot_count": True}, {"slots": record["slots"][::-1]},
        {"slots": record["slots"][:1] * 2}, {"slots": [[1, f.slot.raw_file_id, f.slot.raw_file_id]]},
        {"evidence_file_id": f.selection.location.file_id}, {"static_snapshot_sha256": "0" * 64},
        {"evidence_directory": str(tmp_path)}, {"run_id": "21"},
    ):
        stage({**record, **invalid})
        assert host.bind_product_heartbeat_history(f.selection, f.receipt, _CURRENT) is None
    stage(record)
    reader = host.bind_product_heartbeat_history(f.selection, f.receipt, _CURRENT)
    assert reader.approval.sequences == (1, 2, 3) and reader.approval.run_id == 21
    active = True
    before = _bytes(enrollment.root)
    proofs = _bytes(f.control)
    original = history.read_heartbeat_native_slots
    original_held = native_heartbeat._held
    original_rows = native_heartbeat.read_native_heartbeat_facts
    leases = []

    @contextmanager
    def one_lease(slot, *, writer):
        assert writer is False
        leases.append(slot.sequence)
        with original_held(slot, writer=writer) as held:
            yield held

    def verify_rows(site, selection):
        assert tuple(key[1] for key, _expected in selection) == (1, 2, 3)
        if not native:
            for sequence in (1, 2, 3):
                for suffix in ("raw", "receipt"):
                    assert f.driver.handles[f.folder / f"{sequence}.{suffix}"] is False
        return original_rows(site, selection)

    monkeypatch.setattr(native_heartbeat, "_held", one_lease)
    monkeypatch.setattr(native_heartbeat, "read_native_heartbeat_facts", verify_rows)

    def verify(approvals):
        # All approved seals remain held during the one same-run lease.
        assert tuple(approval.slot.sequence for approval in approvals) == (1, 2, 3)
        if not native:
            assert f.driver.handles[grant] is False
            for approval in approvals:
                name = f"heartbeat-{_LAUNCH}-{f.slot.run_id}-{approval.slot.sequence}.proof"
                assert f.driver.handles[f.evidence / name] is False
        return original(approvals)

    monkeypatch.setattr(history, "read_heartbeat_native_slots", verify)
    with TestClient(_app(enrollment, reader, lambda: active)) as client:
        assert client.get(_PATH, params=params).status_code == 401
        scope_response = client.get(f"{_PATH}/scope", params={"site_id": "12", "launch_id": _CURRENT}, headers=_HEADERS)
        assert scope_response.status_code == 200 and scope_response.headers["cache-control"] == "no-store"
        assert scope_response.json() == {
            "site_id": 12, "launch_id": _CURRENT, "prior_launch_id": _LAUNCH, "run_id": 21,
        }
        assert client.get(_PATH, params=params | {"site_id": "13"}, headers=_HEADERS).status_code == 409
        assert client.get(_PATH, params=params | {"launch_id": _LAUNCH}, headers=_HEADERS).status_code == 409
        assert client.get(_PATH, params=params | {"prior_launch_id": "c" * 32}, headers=_HEADERS).status_code == 403
        assert client.get(_PATH, params=params | {"run_id": "22"}, headers=_HEADERS).status_code == 403
        assert client.get(_PATH, params=params | {"after_sequence": "4"}, headers=_HEADERS).status_code == 400
        assert client.get(_PATH, params=params | {"target": "not-authority"}, headers=_HEADERS).status_code == 400
        assert client.get(_PATH, params=params | {"limit": 33}, headers=_HEADERS).status_code == 422
        all_items = []
        for sequence, after in ((1, {}), (2, {"after_sequence": "1"}), (3, {"after_sequence": "2"})):
            leases.clear()
            response = client.get(_PATH, params=params | after, headers=_HEADERS)
            assert leases == [1]
            assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
            body = response.json()
            assert body["launch_id"] == _CURRENT and body["prior_launch_id"] == _LAUNCH
            assert body["run_id"] == 21 and body["count"] == 1
            assert (body["has_more"], body["next_cursor"]) == (sequence < 3, sequence if sequence < 3 else None)
            item, = body["items"]
            assert item["sequence"] == sequence
            all_items.append(item)
        assert all_items[1] == {"sequence": 2, "projection": "RAW_ONLY", "fact": None}
        assert all_items[0]["fact"]["outcome"] == "REPLY" and all_items[0]["fact"]["rtt_ms"] == 12.25
        assert all_items[2]["fact"]["outcome"] == "NO_REPLY" and all_items[2]["fact"]["rtt_ms"] is None
        leases.clear()
        raw_only = f.folder / "2.raw"
        receipt_only = raw_only.with_suffix(".receipt")
        raw_response = client.get(_PATH, params={
            "site_id": "12", "launch_id": _CURRENT, "prior_launch_id": _LAUNCH,
            "run_id": "21", "sequence": "2",
        }, headers=_HEADERS)
        assert leases == [2]
        assert raw_response.status_code == 200 and raw_response.content == raw_only.read_bytes()
        assert raw_response.headers["content-type"] == "application/octet-stream"
        assert raw_response.headers["cache-control"] == "no-store"
        assert raw_response.headers["x-netconsole-raw-receipt-sha256"] == sha256(receipt_only.read_bytes()).hexdigest()
        assert raw_response.headers["x-netconsole-raw-payload-sha256"] == sha256(raw_only.read_bytes()).hexdigest()
        assert client.get(_PATH, params=params | {"sequence": "1"}, headers=_HEADERS).status_code == 400
        assert client.get(_PATH, params=params | {"sequence": "2", "limit": 1}, headers=_HEADERS).status_code == 400
        duplicate_sequence = [*params.items(), ("sequence", "2")]
        assert client.get(_PATH, params=duplicate_sequence, headers=_HEADERS).status_code == 400
        for item in (all_items[0], all_items[2]):
            assert not {"receipt_sha256", "target", "raw_file_id", "raw_sha256"} & item["fact"].keys()
        assert client.get(_PATH, params=params | {"after_sequence": "3"}, headers=_HEADERS).json()["items"] == []
        assert _bytes(enrollment.root) == before and _bytes(f.control) == proofs and len(f.invoked) == 1

        # Losing the Catalog lease during a bounded read must suppress its complete result.
        def ended(approvals):
            nonlocal active
            rows = verify(approvals)
            active = False
            return rows

        monkeypatch.setattr(history, "read_heartbeat_native_slots", ended)
        assert client.get(_PATH, params=params, headers=_HEADERS).status_code == 503
        active = True
        monkeypatch.setattr(history, "read_heartbeat_native_slots", verify)

        # Corrupt a Fact outside the first page. Never return a successful
        # page or disguise the missing verification as RAW_ONLY.
        # A damaged later Raw pair likewise invalidates even the first page,
        # without losing the previously committed Fact or other Raw evidence.
        tail = f.folder / "3.raw"
        raw_before = tail.read_bytes()
        tail.write_bytes(raw_before + b"broken")
        assert client.get(_PATH, params=params, headers=_HEADERS).status_code == 503
        tail.write_bytes(raw_before)
        assert _bytes(enrollment.root) == before and _bytes(f.control) == proofs
        db_path = f.directory / "history.sqlite3"
        # A fabricated Fact for an independently proven RAW_ONLY slot is not
        # interpreted as successful capture, even if it is outside page one.
        with closing(sqlite3.connect(db_path)) as db, db:
            row = db.execute("SELECT * FROM heartbeat_facts WHERE sequence=1").fetchone()
            db.execute("INSERT INTO heartbeat_facts VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (row[0], 2, *row[2:]))
        assert client.get(_PATH, params=params, headers=_HEADERS).status_code == 503
        with closing(sqlite3.connect(db_path)) as db, db:
            db.execute("DELETE FROM heartbeat_facts WHERE sequence=2")
        assert client.get(_PATH, params=params, headers=_HEADERS).status_code == 200
        with closing(sqlite3.connect(db_path)) as db, db:
            db.execute("UPDATE heartbeat_facts SET timeout_ms=101 WHERE sequence=3")
        assert client.get(_PATH, params=params, headers=_HEADERS).status_code == 503
        grant.unlink()
        assert client.get(_PATH, params=params, headers=_HEADERS).status_code == 403
        active = False
        stage(record)
        assert client.get(_PATH, params=params, headers=_HEADERS).status_code == 503


def test_exact_prior_selection_rejects_changed_grant_or_proofs_and_skips_unapproved_slots(monkeypatch, tmp_path):
    f, record, grant, stage = _capture_fixture(monkeypatch, tmp_path, False)
    enrollment = f.slot.reservation.enrollment
    params = dict(site_id="12", launch_id=_CURRENT, prior_launch_id=_LAUNCH, run_id="21", limit=1)
    selected_only = {**record, "slots": [record["slots"][1]]}
    stage(selected_only)
    reader = host.bind_product_heartbeat_history(f.selection, f.receipt, _CURRENT)
    # Never scan other raw/proof files beyond the exact issued selection.
    excluded = f.folder / "3.raw"
    excluded.write_bytes(b"tampered unselected")
    with TestClient(_app(enrollment, reader)) as client:
        response = client.get(_PATH, params=params, headers=_HEADERS)
        assert response.status_code == 200 and response.json()["items"] == [
            {"sequence": 2, "projection": "RAW_ONLY", "fact": None},
        ]
        assert client.get(_PATH, params=params | {"after_sequence": "1"}, headers=_HEADERS).status_code == 400
        stage(record)
        assert client.get(_PATH, params=params, headers=_HEADERS).status_code == 403
        stage(selected_only)
        proof = f.evidence / f"heartbeat-{_LAUNCH}-21-2.proof"
        original = proof.read_bytes()
        data = json.loads(original)
        proof.write_bytes(json.dumps({**data, "grant_sha256": "0" * 64}, sort_keys=True, separators=(",", ":")).encode())
        assert client.get(_PATH, params=params, headers=_HEADERS).status_code == 503
        proof.write_bytes(original)
        consumed = f.evidence / "heartbeat-site-12-run-21-consumed.proof"
        consumed.unlink()
        assert client.get(_PATH, params=params, headers=_HEADERS).status_code == 503
        assert len(f.invoked) == 1
    assert host.bind_product_heartbeat_history(replace(f.selection, additive=True), f.receipt, _CURRENT) is None


def _catalog_lease(monkeypatch, f):
    enrollment = f.slot.reservation.enrollment

    @contextmanager
    def pinned(value):
        assert value == enrollment
        closed = Event()
        try:
            yield _ReadOnlySite(f.directory, enrollment.site_id, closed)
        finally:
            closed.set()

    @contextmanager
    def live(value):
        assert value.catalog == enrollment and value.approved_static_file_id == f.slot.static_file_id
        with pinned(enrollment) as site:
            yield site

    monkeypatch.setattr(catalog, "open_pinned_catalog_scope", pinned)
    monkeypatch.setattr(catalog, "open_pinned_live_static_catalog_scope", live)
    return enrollment


def test_fixed_product_child_binds_prior_heartbeat_history_without_native_launch_ticket(monkeypatch, tmp_path):
    f, record, grant, stage = _capture_fixture(monkeypatch, tmp_path, False)
    enrollment = _catalog_lease(monkeypatch, f)
    host_provider = provider.ProductCollectorApprovalProvider()
    assert host_provider.bind(f.selection, f.receipt, _CURRENT, allow_launch_bound=False) == (None, None)
    stage(record)
    approval, live = host_provider.bind(f.selection, f.receipt, _CURRENT, allow_launch_bound=False)
    assert live is None and approval.heartbeat_application_factory is None
    assert approval.heartbeat_history_reader.approval.audience_launch_id == _CURRENT
    with pytest.raises(ValueError, match="Heartbeat History reader"):
        with catalog.open_v2_persistent_catalog(
            enrollment, session_token=_TOKEN, launch_id="c" * 32,
            heartbeat_history_reader=approval.heartbeat_history_reader,
        ):
            pytest.fail("mismatched historical audience entered Catalog")

    monkeypatch.setattr(child, "read_fixed_catalog_selection", lambda _: f.selection)
    monkeypatch.setattr(child, "read_approved_catalog_receipt", lambda *_a, **_k: f.receipt)
    monkeypatch.setattr(child, "read_fixed_catalog_roster", lambda *_: {})
    seen = []
    params = dict(site_id="12", launch_id=_CURRENT, prior_launch_id=_LAUNCH, run_id="21")

    @contextmanager
    def inspect_owner(value, **kwargs):
        # Actual managed Catalog routes are installed rather than only
        # inspecting the kwargs. The independent ticket file is absent.
        seen.append(kwargs)
        assert value == enrollment
        assert "heartbeat_history_reader" in kwargs and kwargs["launch_id"] == _CURRENT
        assert "heartbeat_application_factory" not in kwargs and "live_static_enrollment" not in kwargs
        with catalog.open_v2_persistent_catalog(value, **kwargs) as app, TestClient(app) as client:
            assert client.get(_PATH, headers=_HEADERS, params=params).status_code == 200
            assert client.get("/api/v2/integer/heartbeat/status", headers=_HEADERS, params={
                "site_id": "12", "launch_id": _CURRENT,
            }).status_code == 403
            assert client.get("/api/v2/integer/ready", headers=_HEADERS).status_code == 200
            grant.unlink()
            assert client.get(_PATH, headers=_HEADERS, params=params).status_code == 403
            assert client.get("/api/v2/integer/ready", headers=_HEADERS).status_code == 200
        raise RuntimeError("synthetic fixed-child inspection before any listener")
        yield

    before = _bytes(enrollment.root)
    output = StringIO()
    wire = {
        "schema": 1, "profile": "persistent-readonly", "session_token": _TOKEN,
        "operator_directory": str(f.control.parent), "launch_id": _CURRENT,
    }
    assert child.serve_from_parent(
        StringIO(json.dumps(wire) + "\n"), output, app_owner=inspect_owner, product_approval_provider=host_provider,
    ) == 1
    assert output.getvalue() == '{"event":"startup-blocked"}\n' and len(seen) == 1
    assert _bytes(enrollment.root) == before and len(f.invoked) == 1


def test_prior_heartbeat_history_revocation_does_not_revoke_independent_live_owner(monkeypatch, tmp_path):
    f, record, grant, stage = _capture_fixture(monkeypatch, tmp_path, False)
    enrollment = _catalog_lease(monkeypatch, f)
    # A separately provisioned new live run, not the consumed capture run.
    folder = f.folder.parent / "run-22"
    folder.mkdir()
    directory_id = f.driver.ids.setdefault(folder, (len(f.driver.ids) + 123).to_bytes(16, "little")).hex()
    pair = []
    for suffix in ("raw", "receipt"):
        path = folder / f"1.{suffix}"
        path.touch()
        pair.append(f.driver.ids.setdefault(path, (len(f.driver.ids) + 123).to_bytes(16, "little")).hex())
    f.stage({**f.record, "launch_id": _CURRENT, "run_id": 22, "directory_id": directory_id, "slots": [pair]})
    host_provider = provider.ProductCollectorApprovalProvider()
    current, live = host_provider.bind(f.selection, f.receipt, _CURRENT)
    assert current.heartbeat_application_factory.run_id == 22 and current.heartbeat_history_reader is None
    stage(record)
    bound, live = host_provider.bind(f.selection, f.receipt, _CURRENT)
    assert bound.heartbeat_application_factory.run_id == 22 and bound.heartbeat_history_reader.approval.run_id == 21
    params = dict(site_id="12", launch_id=_CURRENT)
    historical = {**params, "prior_launch_id": _LAUNCH, "run_id": "21"}
    with catalog.open_v2_persistent_catalog(
        enrollment, session_token=_TOKEN, launch_id=_CURRENT, live_static_enrollment=live,
        heartbeat_application_factory=bound.heartbeat_application_factory,
        heartbeat_history_reader=bound.heartbeat_history_reader,
    ) as app, TestClient(app) as client:
        assert client.get("/api/v2/integer/heartbeat/status", headers=_HEADERS, params=params).json()["state"] == "READY"
        assert client.get(_PATH, headers=_HEADERS, params=historical).status_code == 200
        grant.unlink()
        assert client.get(_PATH, headers=_HEADERS, params=historical).status_code == 403
        assert client.get("/api/v2/integer/heartbeat/status", headers=_HEADERS, params=params).json()["run_id"] == 22
    assert len(f.invoked) == 1 and (folder / "1.raw").read_bytes() == b""


@pytest.mark.parametrize("extra", [
    ("site_id", "12"), ("launch_id", _CURRENT), ("prior_launch_id", _LAUNCH),
    ("run_id", "22"), ("source_id", "999"),
])
def test_prior_heartbeat_scope_rejects_ambiguous_or_unrecognized_selection(monkeypatch, tmp_path, extra):
    f, record, _grant, stage = _capture_fixture(monkeypatch, tmp_path, False)
    stage(record)
    reader = host.bind_product_heartbeat_history(f.selection, f.receipt, _CURRENT)
    before = _bytes(f.slot.reservation.enrollment.root)
    proofs = _bytes(f.control)
    with TestClient(_app(f.slot.reservation.enrollment, reader)) as client:
        response = client.get(f"{_PATH}/scope", params=[
            ("site_id", "12"), ("launch_id", _CURRENT), extra,
        ], headers=_HEADERS)
        assert response.status_code == 400, response.text
        assert response.headers["cache-control"] == "no-store"
        assert "prior_launch_id" not in response.json()
        valid = client.get(f"{_PATH}/scope", params={
            "site_id": "12", "launch_id": _CURRENT,
        }, headers=_HEADERS)
        assert valid.status_code == 200 and valid.json()["run_id"] == 21
    assert _bytes(f.slot.reservation.enrollment.root) == before
    assert _bytes(f.control) == proofs and len(f.invoked) == 1


def test_native_history_batch_rejects_cross_run_order_duplicates_and_aliases_before_open(monkeypatch, tmp_path):
    f, record, _grant, stage = _capture_fixture(monkeypatch, tmp_path, False)
    stage(record)
    slots = host.bind_product_heartbeat_history(f.selection, f.receipt, _CURRENT).approval.slots
    seal = native_heartbeat.HeartbeatNativeSeal("a" * 64, "b" * 64)
    def read(slot):
        return native_heartbeat.TrustedHeartbeatNativeRead(slot, seal)

    @contextmanager
    def denied(*_args, **_kwargs):
        pytest.fail("invalid batch must never acquire DATA lease")
        yield

    monkeypatch.setattr(native_heartbeat, "_held", denied)
    for invalid in (
        (), (read(slots[0]),) * 33, (read(slots[1]), read(slots[0])),
        (read(slots[0]), read(slots[0])),
        (read(slots[0]), read(replace(slots[1], run_id=22))),
        (read(slots[0]), read(replace(slots[1], raw_file_id=slots[0].raw_file_id))),
    ):
        with pytest.raises(PermissionError):
            native_heartbeat.read_heartbeat_native_slots(invalid)
