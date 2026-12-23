"""Real SQLite and Raw pair transactions with emulated Windows handle identity.

No network, Windows platform behaviour or formal user data is asserted by this fixture.
"""

from contextlib import closing, contextmanager
import os
from dataclasses import replace
from threading import Event
from types import SimpleNamespace

import pytest

from netconsole.application.rail_transit import v2_persistent_ac_mesh_link as mesh
from netconsole.application.rail_transit.v2_integer_persistent_collector_lease import ApprovedV2CollectorReservation
from netconsole.application.rail_transit.v2_persistent_raw_pair import _publish_approved_empty_pair
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample
from netconsole.core.v2_integer_identity import SourceDeviceKey
from netconsole.repositories import v2_integer_foundation as foundation
from netconsole.repositories.v2_persistent_catalog import TrustedV2CatalogEnrollment, _ReadOnlySite

_RESPONSE = """<AC>display wlan mesh-link ap
09:22:01
AP name : AP-01
Peer Name             Peer Mac        Local Mac        Status   RSSI  Rx/Tx
MR-02                 0011-2233-4455  6677-8899-aabb  Forwarding -52   123/456
<AC>
"""


@pytest.fixture
def native_ac(tmp_path, monkeypatch):
    run = tmp_path / "_runs" / "ac-mesh" / "isolated"
    run.mkdir(parents=True)
    monkeypatch.setattr(foundation, "test_data_root_base", lambda: tmp_path)
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "test")
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    monkeypatch.delenv("NETCONSOLE_DEV_REAL_DATA", raising=False)
    site = foundation.IntegerSite(run, 8)
    site.directory.mkdir()
    foundation._build_integer_site(site.directory, 8, include_formal_ac_mesh=True)
    ac = site.register_device("AC", kind="ac")
    address = site.register_management_address(ac, "BACKUP", "192.0.2.12")
    source = site.register_source("collector")
    generation = site.enroll_source_generation(source)
    key = SourceDeviceKey(source, generation, 10)
    site.bind_source_device(key, ac)
    with closing(site._open("tasks", writable=True)) as db, db:
        db.execute("INSERT INTO tasks(task_id,state) VALUES (11,'DISPATCH_CLAIMED')")
        db.execute("INSERT INTO sessions(session_id,task_id,source_id,generation_id) VALUES (12,11,?,?)", (source, generation))
        db.execute(
            """INSERT INTO collection_admissions(task_id,session_id,operation,source_id,generation_id,device_id,address_id,role,admitted_at_ns)
            VALUES (11,12,'AC_MESH_LINK',?,?,?,?,'BACKUP',1)""", (source,generation,ac,address),
        )
    enrollment = TrustedV2CatalogEnrollment(run, 8, "a"*64, "a"*16, "b"*32, "c"*64)
    reservation = ApprovedV2CollectorReservation(enrollment, "d"*32)
    target = mesh.IntegerAcMeshTarget(8, key, ac, address, "BACKUP")
    folder = site.directory / "raw" / "ac_mesh_link" / "session-12"
    folder.mkdir(parents=True)
    raw, receipt = folder / "1.raw", folder / "1.receipt"
    raw.touch()
    receipt.touch()
    history = site.directory / "history.sqlite3"
    identities = {folder: b"s"*16, raw: b"r"*16, receipt: b"i"*16, history: b"h"*16}

    class Api:
        def open_checked(self, path, _stack, **options):
            assert options["read_control"]
            return path, SimpleNamespace(volume=int(enrollment.approved_root_volume_id, 16), file_id=identities.get(path, b"f"*16))

        def snapshot_length(self, path, limit):
            n = path.stat().st_size
            if n > limit:
                raise ValueError("native snapshot exceeds bound")
            return n

        def read_snapshot(self, path, size):
            return path.read_bytes()[:size]

        def snapshot_chunks(self, path, size):
            yield self.read_snapshot(path, min(size, 512))

    @contextmanager
    def pin(root):
        assert root == enrollment.root
        yield SimpleNamespace(api=Api(), acl=SimpleNamespace(check=lambda *_args, **_kwargs: None),
                              volume_id=enrollment.approved_root_volume_id, file_id=enrollment.approved_root_file_id)

    @contextmanager
    def reserve(approved, *, approved_static_file_id, approved_tasks_file_id):
        assert approved is reservation and approved_static_file_id == "e"*32 and approved_tasks_file_id == "7"*32
        view = _ReadOnlySite(site.directory, site.site_id, Event())
        try:
            yield view
        finally:
            view.closed.set()

    events = []

    def flush(path, payload):
        events.append(path.name)
        with path.open("rb+") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())

    def pair(*args, **kwargs):
        return _publish_approved_empty_pair(*args, **kwargs, write_and_flush=flush)

    monkeypatch.setattr(mesh, "pin_persistent_windows_root", pin)
    monkeypatch.setattr(mesh, "_reserve_persistent_v2_collector", reserve)
    monkeypatch.setattr(mesh, "_publish_approved_empty_pair", pair)
    monkeypatch.setattr(mesh, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    slot = mesh.AcMeshSlot(reservation, target, "192.0.2.12", 11, 12, 1, "e"*32, "7"*32, identities[history].hex(),
                          identities[folder].hex(), identities[raw].hex(), identities[receipt].hex())

    class Host:
        host = slot.address
        calls = []
        response = _RESPONSE

        def send_command_timing(self, command, **kwargs):
            self.calls.append((command, kwargs))
            return self.response

    return site, slot, raw, receipt, events, Host()


def _capture(slot, host, *, stop=None):
    # Reuse the same typed resource contract used by the native FIT-AP owner.
    budget = ResourceBudget()
    def sample():
        return ResourceSample(budget.disk_soft_bytes + 1)
    return mesh.capture_ac_mesh(slot, session=host, budget=budget, sample=sample, stop=stop or Event())


def test_capture_before_publish_and_exact_cold_read(native_ac):
    site, slot, raw, receipt, events, host = native_ac
    projection = _capture(slot, host)
    assert events == ["1.raw", "1.receipt"]
    assert raw.read_bytes() == _RESPONSE.encode()
    assert receipt.stat().st_size > 0
    assert host.calls[0][0] == mesh.C08_MESH_V9
    with pytest.raises(ValueError, match="differ"):
        mesh.read_ac_mesh(projection)
    assert mesh.publish_ac_mesh(projection, stop=Event()) == 1
    assert mesh.publish_ac_mesh(projection, stop=Event()) == 1
    with closing(site._open("tasks")) as db:
        assert db.execute(
            "SELECT operation,outcome,fact_count FROM collection_admissions WHERE task_id=11",
        ).fetchone() == ("AC_MESH_LINK", "OBSERVED", 1)
    with closing(site._open("history")) as db:
        assert db.execute(
            "SELECT operation,outcome,fact_count,raw_locator FROM collection_history_index WHERE task_id=11",
        ).fetchone() == ("AC_MESH_LINK", "OBSERVED", 1, "ac_mesh_link/session-12/1.raw")
    rows = mesh.read_ac_mesh(projection)
    assert len(rows) == 1
    assert rows[0][3:7] == (slot.target.ac_id, slot.target.address_id, slot.target.source.source_id, slot.target.source.generation_id)
    assert rows[0][8:17] == ("09:22:01", "AP-01", "MR-02", "00:11:22:33:44:55", "66:77:88:99:aa:bb", "Forwarding", -52, 123, 456)
    with pytest.raises(ValueError, match="occupied|native snapshot exceeds bound"):
        _capture(slot, host)
    assert raw.read_bytes() == _RESPONSE.encode() and len(host.calls) == 1


def test_wrong_address_and_obsolete_generation_refused_before_network(native_ac):
    site, slot, raw, _, events, host = native_ac
    with pytest.raises(PermissionError, match="endpoint"):
        host.host = "192.0.2.13"
        _capture(slot, host)
    assert not host.calls and not events and raw.stat().st_size == 0
    host.host = slot.address
    site.enroll_source_generation(slot.target.source.source_id)
    with pytest.raises(PermissionError, match="generation"):
        _capture(slot, host)
    assert not host.calls and not events


def test_tampered_or_rejected_response_preserves_raw_without_facts(native_ac):
    _, slot, raw, _, events, host = native_ac
    host.response = "% Unrecognized command"
    projection = _capture(slot, host)
    with pytest.raises(ValueError, match="preserve Raw"):
        mesh.publish_ac_mesh(projection, stop=Event())
    assert raw.read_bytes() == b"% Unrecognized command"
    assert events == ["1.raw", "1.receipt"]
    raw.write_bytes(b"changed")
    with pytest.raises(ValueError, match="changed"):
        mesh.publish_ac_mesh(projection, stop=Event())


def test_zero_is_evidence_not_fabricated_link_or_current_state(native_ac):
    site, slot, raw, _, _, host = native_ac
    host.response = "Total records: 0"
    projection = _capture(slot, host)
    with pytest.raises(ValueError, match="positive V9 observations"):
        mesh.publish_ac_mesh(projection, stop=Event())
    with closing(site._open("history")) as db:
        assert db.execute("SELECT count(*) FROM ac_mesh_link_observations").fetchone() == (0,)
    assert raw.read_bytes() == b"Total records: 0"


def test_late_generation_raw_is_protected_and_not_reassigned(native_ac):
    site, slot, raw, _, _, host = native_ac
    projection = _capture(slot, host)
    site.enroll_source_generation(slot.target.source.source_id)
    with pytest.raises(PermissionError, match="generation"):
        mesh.publish_ac_mesh(projection, stop=Event())
    with closing(site._open("history")) as db:
        assert db.execute("SELECT count(*) FROM ac_mesh_link_observations").fetchone() == (0,)
    assert raw.read_bytes() == _RESPONSE.encode()


def test_exact_authenticated_get_only_returns_independently_approved_history(native_ac):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from netconsole.backend.v2_persistent_ac_mesh_link import (
        AcMeshHistoryReader, ApprovedAcMeshHistory, install_ac_mesh_history_route,
    )

    _, slot, _, _, _, host = native_ac
    projection = _capture(slot, host)
    mesh.publish_ac_mesh(projection, stop=Event())
    launch = "a"*32
    approval = ApprovedAcMeshHistory(projection, launch)
    active = [approval]
    app = FastAPI()

    @app.middleware("http")
    async def desktop(request, call_next):
        request.state.desktop_session_authenticated = request.headers.get("x-test-session") == "approved"
        return await call_next(request)

    install_ac_mesh_history_route(app, slot.reservation.enrollment, launch,
        lease_active=lambda: True, reader=AcMeshHistoryReader(approval, lambda: active[0]))
    client = TestClient(app)
    path = "/api/v2/integer/ac/mesh-link/history"
    params = {"site_id": str(slot.target.site_id), "requested_launch_id": launch}
    assert client.get(path, params=params).status_code == 401
    headers = {"x-test-session": "approved"}
    assert client.get(path, params={**params, "site_id": "999"}, headers=headers).status_code == 409
    response = client.get(path, params=params, headers=headers)
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    body = response.json()
    assert body["management_role"] == "BACKUP" and body["management_address"] == "192.0.2.12"
    assert len(body["items"]) == 1
    row = body["items"][0]
    assert row["device_clock"] == "09:22:01" and row["received_ns"].isdigit() and row["peer_name"] == "MR-02"
    assert "evidence" not in row and "raw_sha256" not in row
    active[0] = None
    assert client.get(path, params=params, headers=headers).status_code == 403


def test_ac_mesh_schema_is_opt_in_for_fresh_site_only(tmp_path):
    existing = tmp_path / "10"
    existing.mkdir()
    foundation._build_integer_site(existing, 10)
    history = existing / "history.sqlite3"
    original = history.read_bytes()
    with pytest.raises(ValueError, match="fresh non-TEST stage"):
        foundation._build_integer_site(existing, 10, include_formal_ac_mesh=True)
    assert history.read_bytes() == original
    import sqlite3
    with closing(sqlite3.connect(history)) as db:
        assert db.execute("SELECT 1 FROM sqlite_schema WHERE name='ac_mesh_link_observations'").fetchone() is None
    fresh = tmp_path / "11"
    fresh.mkdir()
    foundation._build_integer_site(fresh, 11, include_formal_ac_mesh=True)
    with closing(sqlite3.connect(fresh / "history.sqlite3")) as db:
        assert db.execute("SELECT sql FROM sqlite_schema WHERE name='ac_mesh_link_observations'").fetchone() == (
            foundation._AC_MESH_LINK_DDL,)
        assert db.execute("PRAGMA quick_check").fetchone() == ("ok",)


def test_stop_racing_response_drains_raw_and_defers_without_reacquiring(native_ac):
    site, slot, raw, _, events, host = native_ac
    stop = Event()
    send = host.send_command_timing

    def receive(*args, **kwargs):
        response = send(*args, **kwargs)
        stop.set()
        return response

    host.send_command_timing = receive
    budget = ResourceBudget()
    with pytest.raises(mesh.AcMeshAnalysisDeferred) as caught:
        mesh.run_ac_mesh(slot, session=host, budget=budget, sample=lambda: ResourceSample(budget.disk_soft_bytes + 1), stop=stop)
    assert raw.read_bytes() == _RESPONSE.encode() and events == ["1.raw", "1.receipt"]
    with closing(site._open("history")) as db:
        assert db.execute("SELECT count(*) FROM ac_mesh_link_observations").fetchone() == (0,)
    stop.clear()
    assert mesh.publish_ac_mesh(caught.value.projection, stop=stop) == 1
    assert len(host.calls) == 1


def test_wrong_task_session_or_preclaim_state_prevents_acquisition(native_ac):
    site, slot, raw, _, events, host = native_ac
    with pytest.raises(PermissionError, match="task and session"):
        _capture(replace(slot, task_id=99), host)
    with pytest.raises(PermissionError, match="task and session"):
        _capture(replace(slot, session_id=99), host)
    with closing(site._open("tasks", writable=True)) as db, db:
        db.execute("UPDATE tasks SET state='ADMITTED' WHERE task_id=11")
    with pytest.raises(PermissionError, match="lifecycle"):
        _capture(slot, host)
    assert not host.calls and not events and raw.stat().st_size == 0


def test_completed_owner_allows_exact_read_but_never_backfills_missing_facts(native_ac):
    site, slot, _, _, _, host = native_ac
    projection = _capture(slot, host)
    with closing(site._open("tasks", writable=True)) as db, db:
        db.execute("UPDATE tasks SET state='COMPLETED' WHERE task_id=11")
    with pytest.raises(ValueError, match="committed observations differ"):
        mesh.publish_ac_mesh(projection, stop=Event())
    with closing(site._open("tasks", writable=True)) as db, db:
        db.execute("UPDATE tasks SET state='DISPATCH_CLAIMED' WHERE task_id=11")
    assert mesh.publish_ac_mesh(projection, stop=Event()) == 1
    with closing(site._open("tasks", writable=True)) as db, db:
        db.execute("UPDATE tasks SET state='COMPLETED' WHERE task_id=11")
    assert len(mesh.read_ac_mesh(projection)) == 1
    assert mesh.publish_ac_mesh(projection, stop=Event()) == 1
    with pytest.raises(PermissionError, match="lifecycle"):
        _capture(slot, host)
    assert len(host.calls) == 1


def test_session_source_generation_mismatch_rejected_without_raw(native_ac):
    site, slot, raw, _, events, host = native_ac
    with closing(site._open("tasks", writable=True)) as db, db:
        db.execute("UPDATE sessions SET generation_id=? WHERE session_id=12", (slot.target.source.generation_id + 1,))
    with pytest.raises(PermissionError, match="task and session"):
        _capture(slot, host)
    assert not host.calls and not events and raw.stat().st_size == 0


def test_task_lifecycle_changes_after_response_preserve_raw_without_new_history(native_ac):
    site, slot, raw, _, events, host = native_ac
    send = host.send_command_timing

    def receive(*args, **kwargs):
        response = send(*args, **kwargs)
        with closing(site._open("tasks", writable=True)) as db, db:
            db.execute("UPDATE tasks SET state='PREPARATION_ABANDONED' WHERE task_id=11")
        return response

    host.send_command_timing = receive
    projection = _capture(slot, host)
    assert raw.read_bytes() == _RESPONSE.encode() and events == ["1.raw", "1.receipt"]
    with pytest.raises(PermissionError, match="lifecycle"):
        mesh.publish_ac_mesh(projection, stop=Event())
    with closing(site._open("history")) as db:
        assert db.execute("SELECT count(*) FROM ac_mesh_link_observations").fetchone() == (0,)


def _dispatch(host, authority):
    from netconsole.backend.v2_product_ac_mesh_dispatch import HostAcMeshDispatch
    budget = ResourceBudget()
    return HostAcMeshDispatch(authority[0], session=host, revalidate=lambda: authority[0],
        budget=budget, sample=lambda: ResourceSample(budget.disk_soft_bytes + 1))


def test_private_dispatch_handoff_observations_do_not_claim_task_completion(native_ac):
    from netconsole.backend.v2_product_ac_mesh_dispatch import AcMeshDispatchBinding
    site, slot, raw, _, events, host = native_ac
    binding = AcMeshDispatchBinding(slot, "a"*32)
    dispatch = _dispatch(host, [binding])
    assert dispatch.matches(slot.reservation.enrollment, "a"*32)
    assert not dispatch.matches(slot.reservation.enrollment, "b"*32)
    result = dispatch.run()
    assert result.observations == 1 and events == ["1.raw", "1.receipt"] and raw.read_bytes() == _RESPONSE.encode()
    with pytest.raises(PermissionError, match="has not completed"):
        dispatch.verify_owner_completed(result)
    with closing(site._open("tasks", writable=True)) as db, db:
        assert db.execute("SELECT state FROM tasks WHERE task_id=11").fetchone() == ("DISPATCH_CLAIMED",)
        db.execute("UPDATE tasks SET state='COMPLETED' WHERE task_id=11")
    assert dispatch.verify_owner_completed(result) == 1
    with pytest.raises(PermissionError, match="attempted"):
        dispatch.run()
    assert len(host.calls) == 1
    dispatch.request_shutdown()
    assert dispatch.shutdown_drained


def test_private_dispatch_revocation_before_or_during_response_never_publishes(native_ac):
    from netconsole.backend.v2_product_ac_mesh_dispatch import AcMeshDispatchBinding
    site, slot, raw, _, events, host = native_ac
    binding = AcMeshDispatchBinding(slot, "a"*32)
    approvals = [binding]
    dispatch = _dispatch(host, approvals)
    approvals[0] = None
    with pytest.raises(PermissionError, match="approval changed"):
        dispatch.run()
    assert not host.calls and not events
    approvals[0] = binding
    send = host.send_command_timing

    def receive(*args, **kwargs):
        response = send(*args, **kwargs)
        approvals[0] = None
        return response

    host.send_command_timing = receive
    with pytest.raises(mesh.AcMeshAnalysisDeferred) as caught:
        dispatch.run()
    assert caught.value.projection.slot == slot
    assert raw.read_bytes() == _RESPONSE.encode() and events == ["1.raw", "1.receipt"]
    with closing(site._open("history")) as db:
        assert db.execute("SELECT count(*) FROM ac_mesh_link_observations").fetchone() == (0,)
    approvals[0] = binding
    with pytest.raises(PermissionError, match="attempted"):
        dispatch.run()
    assert len(host.calls) == 1


def test_private_dispatch_exposes_retained_proof_not_false_success_when_projection_rejected(native_ac):
    from netconsole.backend.v2_product_ac_mesh_dispatch import AcMeshDispatchBinding, AcMeshDispatchUnconfirmed
    site, slot, raw, _, events, host = native_ac
    binding = AcMeshDispatchBinding(slot, "a"*32)
    dispatch = _dispatch(host, [binding])
    send = host.send_command_timing

    def receive(*args, **kwargs):
        response = send(*args, **kwargs)
        with closing(site._open("tasks", writable=True)) as db, db:
            db.execute("UPDATE tasks SET state='PREPARATION_ABANDONED' WHERE task_id=11")
        return response

    host.send_command_timing = receive
    with pytest.raises(AcMeshDispatchUnconfirmed) as caught:
        dispatch.run()
    assert caught.value.projection.slot == slot
    assert raw.read_bytes() == _RESPONSE.encode() and events == ["1.raw", "1.receipt"]
    with closing(site._open("history")) as db:
        assert db.execute("SELECT count(*) FROM ac_mesh_link_observations").fetchone() == (0,)
    with pytest.raises(PermissionError, match="attempted"):
        dispatch.run()



def test_other_operation_or_address_admission_prevents_acquisition(native_ac):
    site, slot, raw, receipt, events, host = native_ac
    for field, wrong, correct in (("operation","MR_MESH_LINK","AC_MESH_LINK"), ("address_id",999,slot.target.address_id),
                                  ("role","PRIMARY",slot.target.role)):
        with closing(site._open("tasks",writable=True)) as db,db:
            db.execute(f"UPDATE collection_admissions SET {field}=? WHERE task_id=11",(wrong,))
        with pytest.raises(PermissionError,match="task and session"):
            _capture(slot,host)
        with closing(site._open("tasks",writable=True)) as db,db:
            db.execute(f"UPDATE collection_admissions SET {field}=? WHERE task_id=11",(correct,))
    assert not events and not host.calls and raw.read_bytes()==receipt.read_bytes()==b""
