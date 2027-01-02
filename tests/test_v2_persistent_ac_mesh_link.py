"""Real SQLite and Raw pair transactions with emulated Windows handle identity.

No network, Windows platform behaviour or formal user data is asserted by this fixture.
"""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
import os
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
import subprocess
import sqlite3
import sys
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


def test_native_ac_mesh_import_avoids_legacy_runtime():
    src = Path(__file__).resolve().parents[1] / "src"
    check = """
import sys

sys.path.insert(0, sys.argv[1])
from netconsole.application.rail_transit import v2_persistent_ac_mesh_link

legacy = {
    'netconsole.services.ac.mesh_link_v2',
    'netconsole.services.vehicle_mr_online',
    'netconsole.repositories.device_repository',
}
loaded = sorted(legacy.intersection(sys.modules))
assert not loaded, loaded
"""
    child = subprocess.run(
        [sys.executable, "-I", "-B", "-c", check, str(src)],
        capture_output=True, text=True, timeout=15,
    )
    assert child.returncode == 0, child.stdout + child.stderr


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
    identities = {folder: b"s"*16, raw: b"r"*16, receipt: b"i"*16, history: b"h"*16, site.directory / "tasks.sqlite3": bytes.fromhex("7"*32),
                  site.directory / "static.sqlite3": bytes.fromhex("e"*32)}

    class Api:
        def open_checked(self, path, _stack, **options):
            assert options["read_control"]
            if path.name.startswith("session-") or path.parent.name == "ac-runtime-control-profile":
                path.stat()
            return path, SimpleNamespace(volume=int(enrollment.approved_root_volume_id, 16), file_id=identities.setdefault(path, sha256(str(path).encode()).digest()[:16]))

        def create_empty_raw_slot(self, path, _stack):
            with path.open("xb"):
                pass
            return self.open_checked(path, _stack, read_control=True)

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
        assert approved == reservation and approved_static_file_id == "e"*32 and approved_tasks_file_id == "7"*32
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


def test_approved_ac_mesh_history_serves_formal_100_row_window_and_raw(formal_ac_owner, monkeypatch):
    from fastapi.testclient import TestClient
    from netconsole.backend import v2_persistent_catalog as catalog

    site, slot, _, _, _, _, bind = formal_ac_owner
    owner = bind()
    assert owner.run()["status"] == "observed"
    assert owner.task_snapshot()["tasks"][0]["state"] == "COMPLETED"
    with closing(site._open("history")) as db:
        (observed_at_ns,) = db.execute(
            "SELECT observed_at_ns FROM collection_history_index WHERE task_id=?", (slot.task_id,),
        ).fetchone()

    @contextmanager
    def approved_history(enrollment):
        assert enrollment == slot.reservation.enrollment
        view = _ReadOnlySite(site.directory, site.site_id, Event())
        try:
            yield view
        finally:
            view.closed.set()

    monkeypatch.setattr(catalog, "open_pinned_catalog_scope", approved_history)
    launch = "c" * 32
    token = "synthetic-ac-history-session-token"
    headers = {"x-netconsole-session": token}
    scope = {"site_id": str(site.site_id), "requested_launch_id": launch}
    after_ns = (observed_at_ns // 1_000_000) * 1_000_000
    query = scope | {
        "operation": "AC_MESH_LINK",
        "device_id": str(slot.target.ac_id),
        "address_id": str(slot.target.address_id),
        "after_observed_at_ns": str(after_ns),
        "before_observed_at_ns": str(after_ns + 1_000_000),
        "limit": 100,
    }
    path = "/api/v2/integer/collection-history"
    with catalog.open_v2_persistent_catalog(slot.reservation.enrollment, session_token=token, launch_id=launch) as app:
        client = TestClient(app)
        response = client.get(path, params=query, headers=headers)
        assert response.status_code == 200, response.text
        page = response.json()
        assert page["operation"] == "AC_MESH_LINK" and page["evidence"] == "COMMITTED_RAW_AND_CURRENT_INDEX"
        assert page.get("next_cursor") is None
        (item,) = page["items"]
        assert (str(item["task_id"]), str(item["session_id"])) == (str(slot.task_id), str(slot.session_id))
        assert (item["role"], item["outcome"], int(item["observed_at_ns"])) == ("BACKUP", "OBSERVED", observed_at_ns)
        assert client.get(path, params=query | {"limit": 101}, headers=headers).status_code == 422

        replay = client.get(f"{path}/{item['task_id']}/raw", params=scope, headers=headers)
        assert replay.status_code == 200, replay.text
        assert replay.content == _RESPONSE.encode()
        assert replay.headers["x-netconsole-raw-receipt-sha256"] == item["raw_receipt_sha256"]
        assert replay.headers["x-netconsole-raw-payload-sha256"] == sha256(_RESPONSE.encode()).hexdigest()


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


@pytest.fixture
def formal_ac_owner(native_ac, monkeypatch, tmp_path):
    from netconsole.backend import v2_product_ac_mesh_approval as owner_module
    site, slot, raw, receipt_file, events, host = native_ac
    with closing(site._open("tasks",writable=True)) as db,db:
        db.execute("UPDATE tasks SET state='ADMITTED' WHERE task_id=11")
    enrollment=slot.reservation.enrollment
    control=tmp_path/"protected-ac-operator"
    control.mkdir()
    selection=SimpleNamespace(location=SimpleNamespace(directory=control,volume_id="a"*16,file_id="9"*32))
    receipt=SimpleNamespace(root=enrollment.root,site_id=enrollment.site_id,
        ready_marker_sha256=enrollment.approved_ready_marker_sha256,root_volume_id=enrollment.approved_root_volume_id,
        root_file_id=enrollment.approved_root_file_id,static_snapshot_sha256=enrollment.approved_snapshot_sha256)
    record={
        "kind":owner_module._KIND,"schema":1,"site_id":str(receipt.site_id),"root_volume_id":receipt.root_volume_id,
        "root_file_id":receipt.root_file_id,"ready_marker_sha256":receipt.ready_marker_sha256,
        "static_snapshot_sha256":receipt.static_snapshot_sha256,"launch_id":"b"*32,
        "source_id":slot.target.source.source_id,"generation_id":slot.target.source.generation_id,
        "local_device_id":slot.target.source.local_device_id,"device_id":slot.target.ac_id,
        "address_id":slot.target.address_id,"role":slot.target.role,"address":slot.address,
        "task_id":slot.task_id,"session_id":slot.session_id,"sequence":slot.sequence,
        "guard_file_id":slot.reservation.guard_file_id,"static_file_id":slot.static_file_id,
        "tasks_file_id":slot.tasks_file_id,"history_file_id":slot.history_file_id,
        "raw_directory_id":slot.directory_id,"raw_file_id":slot.raw_file_id,"receipt_file_id":slot.receipt_file_id,
    }
    @contextmanager
    def hold(selection_arg,receipt_arg,*,filename,kind,fields):
        assert selection_arg is selection and receipt_arg is receipt
        assert filename=="product-ac-mesh-link-approval.json" and kind==owner_module._KIND and set(record)==fields
        yield dict(record),None
    old_reserve=mesh._reserve_persistent_v2_collector
    @contextmanager
    def reserve(approved,**pins):
        assert approved==slot.reservation
        with old_reserve(slot.reservation,**pins) as view:
            yield view
    monkeypatch.setattr(owner_module,"_hold_product_grant",hold)
    monkeypatch.setattr(owner_module,"_reserve_persistent_v2_collector",reserve)
    monkeypatch.setattr(owner_module,"pin_persistent_windows_root",mesh.pin_persistent_windows_root)
    monkeypatch.setattr(mesh,"_reserve_persistent_v2_collector",reserve)
    budget=ResourceBudget()
    def bind():
        return owner_module.bind_product_ac_mesh_owner(selection,receipt,"b"*32,session=host,budget=budget,
            sample=lambda:ResourceSample(budget.disk_soft_bytes+1))
    return site,slot,raw,receipt_file,events,host,bind


def test_separate_ac_owner_claims_and_completes_exact_task_once(formal_ac_owner):
    site,slot,raw,receipt,events,host,bind=formal_ac_owner
    owner=bind()
    assert owner is not None and owner.task_snapshot()["tasks"][0]["state"]=="ADMITTED"
    result=owner.run()
    assert result["status"]=="observed" and result["count"]==1
    assert owner.task_snapshot()["tasks"][0]["state"]=="COMPLETED"
    assert raw.read_bytes()==_RESPONSE.encode() and events==["1.raw","1.receipt"] and len(host.calls)==1
    with pytest.raises(PermissionError,match="attempted"):
        owner.run()
    with pytest.raises(PermissionError,match="task/session"):
        bind().run()
    owner.request_shutdown()
    assert owner.shutdown_drained


@pytest.mark.parametrize(("transaction_scope", "locked_store"), [("Tasks", "tasks"), ("Tasks/History", "history")])
@pytest.mark.parametrize("release_reader", [True, False])
def test_closed_ac_mesh_commit_with_real_sqlite_reader(native_ac, monkeypatch, transaction_scope, locked_store, release_reader):
    from netconsole.repositories import v2_persistent_collection_tasks as collection

    site, slot, raw, receipt, _, host = native_ac
    with closing(site._open("tasks", writable=True)) as db, db:
        db.execute("UPDATE tasks SET state='RUNNING' WHERE task_id=?", (slot.task_id,))
    projection = _capture(slot, host)
    original_pair = raw.read_bytes(), receipt.read_bytes()
    busy = Event()
    commit = collection._commit_collection_transaction

    class CommitObserver:
        def __init__(self, connection):
            self.connection = connection

        @property
        def in_transaction(self):
            return self.connection.in_transaction

        def execute(self, sql):
            try:
                return self.connection.execute(sql)
            except sqlite3.OperationalError as error:
                if error.sqlite_errorcode == sqlite3.SQLITE_BUSY:
                    busy.set()
                raise

    def trace_commit(db, view, scope, *, wait_for_readers):
        if scope == transaction_scope:
            db = CommitObserver(db)
        return commit(db, view, scope, wait_for_readers=wait_for_readers)

    monkeypatch.setattr(collection, "_commit_collection_transaction", trace_commit)
    locked_path = site.directory / f"{locked_store}.sqlite3"
    with ThreadPoolExecutor(max_workers=1) as executor:
        with closing(sqlite3.connect(locked_path.as_uri() + "?mode=ro", uri=True)) as reader:
            reader.execute("BEGIN")
            assert reader.execute("SELECT domain FROM site_meta").fetchone() == (locked_store,)
            publication = executor.submit(mesh.publish_ac_mesh, projection, stop=Event(), finalize_closed_task=True)
            assert busy.wait(3), publication.exception(timeout=1)
            if not release_reader:
                with pytest.raises(sqlite3.OperationalError) as blocked:
                    publication.result(timeout=2)
                assert blocked.value.sqlite_errorcode == sqlite3.SQLITE_BUSY
        if release_reader:
            assert publication.result(timeout=2) == 1

    view = _ReadOnlySite(site.directory, site.site_id, Event())
    task = collection.read_collection_task(view, slot.task_id)
    if release_reader:
        assert (task.state, task.outcome, task.fact_count) == ("COMPLETED", "OBSERVED", 1)
        assert mesh.verify_ac_mesh_completion(projection) == 1
    else:
        assert (task.state, task.outcome) == ("RUNNING", None)
        assert collection.read_collection_history_task(view, slot.task_id) is None
        with closing(site._open("history")) as reader:
            assert reader.execute("SELECT COUNT(*) FROM ac_mesh_link_observations").fetchone() == (0,)
        mesh.retry_closed_ac_mesh_index(projection, error_code="AcMeshDispatchUnconfirmed")

    item = collection.read_collection_history_task(view, slot.task_id)
    expected = ("OBSERVED", 1) if release_reader else ("RAW_ONLY", None)
    assert (item.task_id, item.session_id, item.raw_receipt_sha256, item.outcome, item.fact_count) == (
        slot.task_id, slot.session_id, projection.receipt_sha256, *expected,
    )
    assert (raw.read_bytes(), receipt.read_bytes()) == original_pair and len(host.calls) == 1


def test_closed_ac_mesh_rolls_back_facts_index_and_task_together(native_ac, monkeypatch):
    from netconsole.backend.v2_product_ac_mesh_dispatch import AcMeshDispatchBinding, AcMeshDispatchUnconfirmed
    from netconsole.repositories import v2_persistent_ac_mesh_link as repository

    site, slot, raw, receipt, events, host = native_ac
    with closing(site._open("tasks", writable=True)) as db, db:
        db.execute("UPDATE tasks SET state='RUNNING' WHERE task_id=11")
    dispatch = _dispatch(host, [AcMeshDispatchBinding(slot, "a" * 32)])
    projection = dispatch.run(capture_only=True)
    retained = raw.read_bytes(), receipt.read_bytes()
    commit = repository._commit_collection_finish

    def interrupt_before_commit(db, *args, **kwargs):
        commit(db, *args, **kwargs)
        assert db.execute("SELECT state FROM tasks WHERE task_id=11").fetchone() == ("COMPLETED",)
        assert db.execute("SELECT COUNT(*) FROM history_db.ac_mesh_link_observations").fetchone() == (1,)
        assert db.execute("SELECT COUNT(*) FROM history_db.collection_history_index").fetchone() == (1,)
        raise OSError("synthetic failure before SQLite commit")

    with monkeypatch.context() as patch:
        patch.setattr(repository, "_commit_collection_finish", interrupt_before_commit)
        with pytest.raises(AcMeshDispatchUnconfirmed):
            dispatch.complete_captured(projection)
    with closing(site._open("tasks")) as reopened:
        assert reopened.execute("SELECT state FROM tasks WHERE task_id=11").fetchone() == ("RUNNING",)
        assert reopened.execute("SELECT outcome FROM collection_admissions WHERE task_id=11").fetchone() == (None,)
    with closing(site._open("history")) as reopened:
        assert reopened.execute("SELECT COUNT(*) FROM ac_mesh_link_observations").fetchone() == (0,)
        assert reopened.execute("SELECT COUNT(*) FROM collection_history_index").fetchone() == (0,)
    assert (raw.read_bytes(), receipt.read_bytes()) == retained and len(host.calls) == 1


def test_closed_ac_mesh_remains_terminal_if_owner_cannot_read_back(formal_ac_owner, monkeypatch):
    site, slot, raw, receipt, events, host, bind = formal_ac_owner
    owner = bind()

    def interrupted(*_args):
        raise OSError("synthetic interruption before owner readback")

    monkeypatch.setattr(owner, "_verify_before_finish", interrupted)
    with pytest.raises(OSError, match="before owner readback"):
        owner.run()
    digest = sha256(receipt.read_bytes()).hexdigest()
    with closing(site._open("tasks")) as reopened:
        assert reopened.execute("SELECT state FROM tasks WHERE task_id=11").fetchone() == ("COMPLETED",)
        assert reopened.execute(
            "SELECT outcome,fact_count,raw_receipt_sha256 FROM collection_admissions WHERE task_id=11",
        ).fetchone() == ("OBSERVED", 1, digest)
    with closing(site._open("history")) as reopened:
        assert reopened.execute("SELECT evidence FROM ac_mesh_link_observations").fetchall() == [(digest,)]
        assert reopened.execute(
            "SELECT outcome,fact_count,raw_receipt_sha256 FROM collection_history_index WHERE task_id=11",
        ).fetchone() == ("OBSERVED", 1, digest)
    assert raw.read_bytes() == _RESPONSE.encode() and len(host.calls) == 1


def test_separate_ac_owner_retains_raw_only_on_stop_and_persists_cancel(formal_ac_owner):
    site,slot,raw,receipt,events,host,bind=formal_ac_owner
    owner=bind()
    send=host.send_command_timing
    def stop_after_response(*args,**kwargs):
        text=send(*args,**kwargs)
        owner.request_shutdown()
        return text
    host.send_command_timing=stop_after_response
    result=owner.run()
    assert result["status"]=="raw_only" and owner.shutdown_drained
    assert owner.task_snapshot()["tasks"][0]["state"]=="RAW_ONLY"
    assert raw.read_bytes()==_RESPONSE.encode() and events==["1.raw","1.receipt"] and len(host.calls)==1
    with closing(site._open("history")) as db:
        assert db.execute("SELECT outcome,fact_count FROM collection_history_index WHERE task_id=11").fetchone()==("RAW_ONLY",None)


@pytest.fixture
def fixed_ac_prepare(native_ac, monkeypatch, tmp_path):
    from netconsole.backend import v2_product_ac_mesh_prepare as prep
    from netconsole.backend import v2_product_mr_mesh_prepare as shared
    site,slot,*_=native_ac
    control_dir=tmp_path/"operator-ac-control"
    control_dir.mkdir()
    root=SimpleNamespace(api=SimpleNamespace(snapshot_length=lambda p,limit:p.stat().st_size,
        read_snapshot=lambda p,n:p.read_bytes()[:n]))
    control=SimpleNamespace(canonical_root=control_dir,api=root.api)
    record={
        "kind":prep.approval._KIND,"schema":1,"site_id":str(slot.target.site_id),
        "root_volume_id":"a"*16,"root_file_id":"b"*32,"ready_marker_sha256":"a"*64,
        "static_snapshot_sha256":"c"*64,"launch_id":"b"*32,
        "source_id":str(slot.target.source.source_id),"generation_id":str(slot.target.source.generation_id),
        "local_device_id":str(slot.target.source.local_device_id),"device_id":str(slot.target.ac_id),
        "address_id":str(slot.target.address_id),"role":slot.target.role,"address":slot.address,
        "sequence":1,"guard_file_id":"d"*32,"static_file_id":"e"*32,"tasks_file_id":"7"*32,
        "history_file_id":"8"*32,
    }
    @contextmanager
    def scope(operator,target):
        view=_ReadOnlySite(site.directory,site.site_id,Event())
        try:
            exact = dict(record, source_id=str(target.source.source_id),
                         generation_id=str(target.source.generation_id), local_device_id=str(target.source.local_device_id))
            yield control,root,view,site.directory/"raw",exact,set(),lambda:None
        finally:
            view.closed.set()
    def pin(_root,path,_stack,**kwargs):
        assert path.exists()
        return path,sha256(str(path).encode()).hexdigest()[:32]
    def create(_root,path,_stack,forbidden):
        with path.open("xb"):
            pass
        return pin(_root,path,_stack)
    monkeypatch.setattr(prep,"_scope",scope)
    monkeypatch.setattr(shared,"_pin_raw_object",pin)
    monkeypatch.setattr(shared,"_create_file",create)
    monkeypatch.setattr(shared,"_write_marker_handle",lambda handle,payload:handle.write_bytes(payload))
    return control_dir


def test_ac_local_prepare_uses_separate_grant_and_new_scope(native_ac, fixed_ac_prepare):
    import json
    from netconsole.backend import v2_product_ac_mesh_prepare as prep
    from netconsole.backend import v2_product_mr_mesh_prepare as shared

    site,slot,*_=native_ac
    control_dir=fixed_ac_prepare
    reviews=[]
    with pytest.raises(PermissionError,match="explicit operator"):
        prep.confirm_fixed_product_ac_mesh(control_dir,slot.target,review=reviews.append,confirm=lambda:False)
    assert not (control_dir/prep.approval._FILENAME).exists()
    assert prep.confirm_fixed_product_ac_mesh(control_dir,slot.target,review=reviews.append,confirm=lambda:True)=="b"*32
    grant=json.loads((control_dir/prep.approval._FILENAME).read_bytes())
    assert grant["kind"] != shared.approval._KIND and not (control_dir/shared.approval._FILENAME).exists()
    assert grant["task_id"]!=str(slot.task_id) and grant["session_id"]!=str(slot.session_id)
    folder=site.directory/"raw"/"ac_mesh_link"/f"session-{grant['session_id']}"
    assert (folder/"1.raw").read_bytes()==(folder/"1.receipt").read_bytes()==b""
    with closing(site._open("tasks")) as db:
        assert db.execute("SELECT operation FROM collection_admissions WHERE task_id=?",(grant["task_id"],)).fetchone()==("AC_MESH_LINK",)


def test_ac_collect_route_only_exact_separate_owner_and_shared_scheduler(formal_ac_owner):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from netconsole.backend.v2_persistent_ac_mesh_link import install_persistent_ac_mesh_collect_route
    from netconsole.core.v2_collection_scheduler import CollectionScheduler
    site,slot,raw,receipt,events,host,bind=formal_ac_owner
    owner=bind()
    app=FastAPI()
    @app.middleware("http")
    async def desktop(request,call_next):
        request.state.desktop_session_authenticated=request.headers.get("x-test-session")=="approved"
        return await call_next(request)
    view=_ReadOnlySite(site.directory,site.site_id,Event())
    scheduler=CollectionScheduler()
    install_persistent_ac_mesh_collect_route(app,view,"b"*32,owner=owner,scheduler=scheduler)
    client=TestClient(app)
    path="/api/v2/integer/catalog/ac-mesh-link/collect"
    params={"site_id":str(slot.target.site_id),"requested_launch_id":"b"*32,"device_id":str(slot.target.ac_id),
            "address_id":str(slot.target.address_id)}
    headers={"x-test-session":"approved"}
    assert client.post(path,params=params).status_code==401
    assert client.post(path,params={**params,"address_id":"999"},headers=headers).status_code==403
    assert client.post(path,params={**params,"task_id":"11"},headers=headers).status_code==400
    assert not events and not host.calls
    dispatched=client.post(path,params=params,headers=headers)
    assert dispatched.status_code==200 and dispatched.json()["status"]=="observed"
    assert client.post(path,params=params,headers=headers).status_code==403
    assert len(host.calls)==1 and raw.read_bytes()==_RESPONSE.encode()
    view.closed.set()
    scheduler.shutdown()


def test_product_ac_mesh_host_child_catalog_and_aggregate_owners(formal_ac_owner, monkeypatch):
    from io import StringIO
    from fastapi.testclient import TestClient
    from netconsole.backend import v2_product_ac_mesh_approval as approvals
    from netconsole.backend import v2_persistent_catalog as product
    from netconsole.backend.v2_product_host_approval import ProductCollectorApprovalProvider
    from netconsole.backend.v2_persistent_catalog_child import _fit_ap_credential_command
    site,slot,raw,receipt_file,events,host,bind=formal_ac_owner
    # Extract protected selection through the test's existing exact binding.
    existing=bind()
    selection, receipt=existing._selection,existing._receipt
    with approvals._hold_ac_grant(selection,receipt,"b"*32) as binding:
        pending=approvals.PendingAcMeshCredential(binding)
    budget=ResourceBudget()
    provider=ProductCollectorApprovalProvider(ac_mesh_credential_provider=pending,ac_mesh_budget=budget,
        ac_mesh_sample=lambda:ResourceSample(budget.disk_soft_bytes+1))
    host_approval, live_catalog=provider.bind(selection,receipt,"b"*32)
    owner=host_approval.ac_mesh_owner
    assert owner is not None and host_approval.mr_mesh_owner is None and host_approval.ac_resource_owner is None
    request_id="d"*32
    output=StringIO()
    command={"command":"provide-ac-mesh-link-credential","request_id":request_id,
             "scope":{**pending.scope,"device_id":"999"},"port":22,"username":"fixture","password":"synthetic-secret"}
    assert _fit_ap_credential_command(command,pending=pending,owner=owner,selection=selection,receipt=receipt,
        launch_id="b"*32,running=lambda:True,output=output,operation="ac-mesh-link")
    assert command=={} and not pending.ready
    command={"command":"provide-ac-mesh-link-credential","request_id":request_id,
             "scope":pending.scope,"port":22,"username":"fixture","password":"synthetic-secret"}
    assert _fit_ap_credential_command(command,pending=pending,owner=owner,selection=selection,receipt=receipt,
        launch_id="b"*32,running=lambda:True,output=output,operation="ac-mesh-link")
    assert command=={} and pending.ready and "synthetic-secret" not in output.getvalue()
    @contextmanager
    def native_open(actual,*,credential_provider,budget,sample,stop):
        assert actual==slot and credential_provider(actual).slot==slot
        yield host
        events.append("session-closed")
    monkeypatch.setattr(approvals,"open_native_ac_mesh_ssh_session",native_open)
    @contextmanager
    def live_scope(enrollment,**kwargs):
        view=_ReadOnlySite(site.directory,site.site_id,Event())
        try: yield view
        finally: view.closed.set()
    monkeypatch.setattr(product,"open_pinned_live_static_catalog_scope",live_scope)
    token="synthetic-ac-mesh-desktop-session"
    with product.open_v2_persistent_catalog(slot.reservation.enrollment,session_token=token,launch_id="b"*32,
        live_static_enrollment=live_catalog,ac_mesh_owner=owner) as app:
        client=TestClient(app)
        scope={"site_id":"8","launch_id":"b"*32}
        headers={"x-netconsole-session":token}
        q={"site_id":"8","requested_launch_id":"b"*32,"device_id":str(slot.target.ac_id),"address_id":str(slot.target.address_id)}
        path="/api/v2/integer/catalog/ac-mesh-link"
        status=client.get("/api/v2/integer/unattended/status",params=scope,headers=headers).json()
        assert set(status["owners"]) == {"quick_ping","syslog","heartbeat","fit_ap_optical","switch_lldp",
            "switch_port_inventory","ac_fit_ap_resources","mr_mesh_link","ac_mesh_link","config_snapshot",
            "device_diagnostic"}
        assert not status["owners"]["config_snapshot"]["configured"]
        assert status["owners"]["ac_mesh_link"]["configured"]
        assert not status["owners"]["mr_mesh_link"]["configured"]
        assert client.get(path+"/observations",params=q,headers=headers).json()["task_state"]=="ADMITTED"
        result=client.post(path+"/collect",params=q,headers={**headers,"x-netconsole-ac-mesh-request":request_id})
        assert result.status_code==200 and result.json()["status"]=="observed"
        facts=client.get(path+"/observations",params=q,headers=headers)
        assert facts.status_code==200 and facts.json()["task_state"]=="COMPLETED"
        assert facts.json()["items"][0]["peer_name"]=="MR-02" and facts.json()["items"][0]["rx_packets"]=="123"
        tasks=client.get("/api/v2/integer/unattended/tasks",params=scope,headers=headers).json()["other_runs"]
        assert tasks[0]["owner"]=="ac_mesh_link" and tasks[0]["tasks"][0]["state"]=="COMPLETED"
        stopped=client.post("/api/v2/integer/unattended/stop",params=scope,headers=headers)
        assert stopped.status_code==200 and stopped.json()["owners"]["ac_mesh_link"]["drain"]=="DRAINED"
    assert events==["1.raw","1.receipt","session-closed"]


@pytest.fixture
def native_ac_runtime(native_ac, monkeypatch, tmp_path):
    from netconsole.backend import v2_persistent_catalog as product
    from netconsole.backend import v2_product_runtime_admission as runtime
    from netconsole.backend import v2_product_runtime_resident_plan as resident
    from netconsole.backend import v2_product_ac_mesh_approval as approvals
    from netconsole.repositories.v2_integer_foundation import _SCHEMA_VERSION
    from netconsole.storage import v2_catalog_operator_receipt as controls

    site,old_slot,old_raw,old_receipt,events,host=native_ac
    old_enrollment=old_slot.reservation.enrollment
    rootpath=old_enrollment.root
    # Emulate the native CONTROL pin while reading the real journal in TEST.
    control_dir = tmp_path / "control" / "ac-runtime-control-profile"
    control_dir.mkdir(parents=True)
    with monkeypatch.context() as test_control:
        test_control.setattr(controls, "_BOUNDARY_NAMES", frozenset())
        location = controls.TrustedCatalogReceiptLocation(control_dir, "a" * 16, "9" * 32)

    @contextmanager
    def protected_profile(directory):
        assert directory == control_dir
        with mesh.pin_persistent_windows_root(rootpath) as root:
            yield SimpleNamespace(api=root.api, acl=root.acl, canonical_root=control_dir,
                                  volume_id=location.volume_id, file_id=location.file_id)

    monkeypatch.setattr(resident, "_protected_profile", protected_profile)
    receipt=controls.ApprovedCatalogReceipt(rootpath,old_enrollment.approved_root_volume_id,old_enrollment.approved_root_file_id,
        site.site_id,_SCHEMA_VERSION,old_enrollment.approved_snapshot_sha256,old_enrollment.approved_ready_marker_sha256)
    selection=controls.ApprovedCatalogSelection(location,site.site_id)
    # Match native pins without relying on the preexisting fixture's old reservation object.
    @contextmanager
    def runtime_reserve(approved,*,approved_static_file_id,approved_tasks_file_id,native_static_write=False):
        assert approved.enrollment==old_enrollment and approved_static_file_id==old_slot.static_file_id
        assert approved_tasks_file_id==old_slot.tasks_file_id
        view=_ReadOnlySite(site.directory,site.site_id,Event(),_transaction_gate=approved.runtime_guard.transaction_gate if approved.runtime_guard else None)
        try: yield view
        finally: view.closed.set()
    guard=site.directory/runtime._GUARD
    if not guard.exists(): guard.touch()
    monkeypatch.setattr(runtime,"read_approved_catalog_receipt",lambda *args,**kwargs:receipt)
    monkeypatch.setattr(runtime,"pin_persistent_windows_root",mesh.pin_persistent_windows_root)
    monkeypatch.setattr(runtime,"_reserve_persistent_v2_collector",runtime_reserve)
    monkeypatch.setattr(runtime,"_write_marker_handle",lambda handle,payload:handle.write_bytes(payload))
    # A distinct local source with a protected profile, not the peer source
    # already used by the fixture's old fixed task. The target binding is
    # deliberately absent until the normal runtime admission creates it.
    local_name="local-collector:fixture"
    local_source=site.register_source(local_name)
    local_generation=site.enroll_source_generation(local_source)
    @contextmanager
    def local_profile(_runtime):
        yield None,None,runtime.LocalSourceIdentity(local_source,local_generation,local_name,
            old_slot.target.ac_id if hasattr(old_slot.target,"ac_id") else old_slot.target.device_id,
            old_slot.target.address_id,1,"COMMITTED"),"c"*32
    monkeypatch.setattr(runtime,"hold_profile",local_profile)

    monkeypatch.setattr(mesh,"_reserve_persistent_v2_collector",runtime_reserve)
    monkeypatch.setattr(approvals,"_reserve_persistent_v2_collector",runtime_reserve)
    monkeypatch.setattr(approvals,"pin_persistent_windows_root",mesh.pin_persistent_windows_root)
    # No old external grant may be read. Runtime requires only enrolled root.
    @contextmanager
    def denied(*args,**kwargs):
        pytest.fail("ordinary runtime must not open AC operator grant")
        yield
    monkeypatch.setattr(approvals,"_hold_ac_grant",denied)

    @contextmanager
    def live_scope(enrollment, **kwargs):
        view = _ReadOnlySite(site.directory, site.site_id, Event())
        try:
            yield view
        finally:
            view.closed.set()

    monkeypatch.setattr(product, "open_pinned_live_static_catalog_scope", live_scope)
    return selection, receipt, local_source


@pytest.mark.parametrize("resident_journal_unreadable", [False, True], ids=["empty-journal", "staged-journal"])
def test_runtime_ac_mesh_ordinary_parent_admits_new_tasks_without_external_grant(
    native_ac, native_ac_runtime, monkeypatch, resident_journal_unreadable, request,
):
    """Actual shared runtime admission, native pair allocation and finite AC lifecycle; Windows handles emulated."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from io import StringIO
    import json
    from netconsole.backend import v2_persistent_catalog as product
    from netconsole.backend import v2_product_runtime_admission as runtime
    from netconsole.backend import v2_product_ac_mesh_approval as approvals
    from netconsole.backend.v2_product_runtime_mesh import ProductRuntimeMeshCoordinator, runtime_mesh_private_command

    site,old_slot,old_raw,old_receipt,events,host=native_ac
    old_enrollment=old_slot.reservation.enrollment
    selection, receipt, local_source = native_ac_runtime
    from threading import Barrier
    from concurrent.futures import ThreadPoolExecutor
    from copy import copy
    both=Barrier(3)
    release=Barrier(3)
    secondary_host=copy(host)
    secondary_host.host="192.0.2.15"
    secondary_host.calls=[]
    @contextmanager
    def open_session(slot,*,credential_provider,budget,sample,stop):
        assert credential_provider(slot).slot==slot
        both.wait(timeout=8);release.wait(timeout=8)
        yield host if slot.address==old_slot.address else secondary_host
        events.append("session-closed")
    monkeypatch.setattr(approvals,"open_native_ac_mesh_ssh_session",open_session)
    launch="c"*32
    admission=runtime.ProductRuntimeAdmission(selection,receipt,launch)
    budget=ResourceBudget()
    owner=ProductRuntimeMeshCoordinator(admission,"AC_MESH_LINK",budget=budget,sample=lambda:ResourceSample(budget.disk_soft_bytes+1))
    dispatch="d"*32
    wrong=site.register_device("non-ac",kind="switch")
    wrong_address=site.register_management_address(wrong,"PRIMARY","192.0.2.14")
    with pytest.raises(PermissionError):
        owner.prepare(wrong,wrong_address,"e"*32)
    output=StringIO()
    def private(message):
        assert runtime_mesh_private_command(message,coordinators={"AC_MESH_LINK":owner},site_id=site.site_id,
            launch_id=launch,running=lambda:True,output=output)
        assert message=={}
        return json.loads(output.getvalue().splitlines()[-1])
    prepared=private({"command":"prepare-runtime-collection","operation":"ac-mesh-link","request_id":dispatch,
        "site_id":"8","launch_id":launch,"device_id":str(old_slot.target.ac_id),"address_id":str(old_slot.target.address_id)})
    assert prepared["status"]=="prepared"
    scope=prepared["scope"]
    assert scope["device_id"]==str(old_slot.target.ac_id) and scope["role"]=="BACKUP"
    assert not host.calls and old_raw.read_bytes()==old_receipt.read_bytes()==b""
    with pytest.raises((RuntimeError,PermissionError)):
        owner.prepare(old_slot.target.ac_id,old_slot.target.address_id,"f"*32)
    alternative=site.register_management_address(old_slot.target.ac_id,"PRIMARY","192.0.2.16")
    with pytest.raises(RuntimeError):
        owner.prepare(old_slot.target.ac_id,alternative,"5"*32)
    # A mature two-target batch starts distinct selected devices in one wave.
    second_ac=site.register_device("second-ac",kind="ac")
    second_address=site.register_management_address(second_ac,"PRIMARY","192.0.2.15")
    second_dispatch="3"*32
    second_scope=owner.prepare(second_ac,second_address,second_dispatch)
    assert second_scope["role"]=="PRIMARY"
    with pytest.raises(RuntimeError):
        owner.prepare(second_ac,second_address,"4"*32)
    third_ac=site.register_device("third-ac",kind="ac")
    third_address=site.register_management_address(third_ac,"PRIMARY","192.0.2.17")
    with pytest.raises(RuntimeError):
        owner.prepare(third_ac,third_address,"6"*32)
    with pytest.raises(PermissionError):
        owner.provide(dispatch,{**scope,"address_id":"999"},22,"fixture","secret")
    credential=private({"command":"provide-ac-mesh-link-credential","request_id":dispatch,
        "scope":scope,"port":22,"username":"fixture","password":"sensitive-fixture"})
    assert credential["status"]=="accepted" and "sensitive-fixture" not in output.getvalue()
    owner.provide(second_dispatch,second_scope,22,"fixture","second-secret")
    token="synthetic-runtime-ac-mesh-session"
    params={"site_id":"8","requested_launch_id":launch,"device_id":scope["device_id"],"address_id":scope["address_id"]}
    path="/api/v2/integer/catalog/ac-mesh-link"
    headers={"x-netconsole-session":token}
    stop_scope = {"site_id": "8", "launch_id": launch}
    stop_path = "/api/v2/integer/unattended/stop"
    staged_event = selection.location.directory / "unattended-resident-plan-8-.stage-fixture"
    assert admission.read_resident_plan_intent() is None
    if resident_journal_unreadable:
        staged_event.touch()
    with product.open_v2_persistent_catalog(old_enrollment,session_token=token,launch_id=launch,
        live_static_enrollment=admission.live_static_enrollment,runtime_admission=admission,
        runtime_finite_owners={"AC_MESH_LINK":owner}) as app:
        client=TestClient(app)
        empty_latest=client.get("/api/v2/integer/history-index/ac-mesh/latest",params=params|{"role":"BACKUP"},headers=headers)
        assert empty_latest.status_code==200 and empty_latest.json()["command"] is None
        assert empty_latest.json()["evidence"]=="NATIVE_LOCAL_SOURCE_NO_VERIFIED_COMMAND"
        assert client.post(path+"/collect",params=params,headers={**headers,"x-netconsole-ac-mesh-request":"1"*32}).status_code==403
        second_params={**params,"device_id":str(second_ac),"address_id":str(second_address)}
        with ThreadPoolExecutor(2) as pool:
            first_result=pool.submit(client.post,path+"/collect",params=params,headers={**headers,"x-netconsole-ac-mesh-request":dispatch})
            second_result=pool.submit(client.post,path+"/collect",params=second_params,headers={**headers,"x-netconsole-ac-mesh-request":second_dispatch})
            both.wait(timeout=8)
            try:
                live=client.get("/api/v2/integer/unattended/tasks",params={"site_id":"8","launch_id":launch},headers=headers).json()["mesh_tasks"]
                assert len(live)==2 and all(t["state"]=="RUNNING" and t["individual_cancel_available"] for t in live)
                assert {str(t["target"]["device_id"]) for t in live}=={str(old_slot.target.ac_id),str(second_ac)}
            finally:
                release.wait(timeout=8)
            result=first_result.result(timeout=10)
            second=second_result.result(timeout=10)
        assert second.status_code==200 and second.json()["status"]=="observed",second.text
        assert result.status_code==200 and result.json()["status"]=="observed",result.text
        assert result.json()["task_id"]!=second.json()["task_id"]
        second_original=client.get(f"/api/v2/integer/collection-history/{second.json()['task_id']}/raw",params={"site_id":"8","requested_launch_id":launch},headers=headers)
        assert second_original.status_code==200 and second_original.content==_RESPONSE.encode()
        second_selection=second_params|{"role":"PRIMARY","session_id":str(second.json()["session_id"]),
                                       "receipt_sha256":second.json()["raw_receipt_sha256"]}
        second_exact=f"/api/v2/integer/history-index/ac-mesh/{second.json()['task_id']}/result"
        exact_result=client.get(second_exact,params=second_selection,headers=headers)
        assert exact_result.status_code==200,exact_result.text
        result_body=exact_result.json()
        assert result_body["outcome"]=="OBSERVED" and result_body["fact_count"]==len(result_body["command"]["observations"])
        assert result_body["command"]["task_id"]==second.json()["task_id"]
        assert result_body["command"]["raw_sha256"]==sha256(_RESPONSE.encode()).hexdigest()
        latest=client.get("/api/v2/integer/history-index/ac-mesh/latest",params=second_params|{"role":"PRIMARY"},headers=headers)
        assert latest.status_code==200,latest.text
        assert latest.json()["outcome"]=="OBSERVED" and latest.json()["command"]["task_id"]==second.json()["task_id"]
        assert client.get(second_exact+"/raw",params=second_selection,headers=headers).content==_RESPONSE.encode()
        assert client.get(second_exact,params=second_selection|{"device_id":str(old_slot.target.ac_id)},headers=headers).status_code==403
        assert str(result.json()["task_id"])!=str(old_slot.task_id)
        with closing(site._open("tasks")) as db:
            assert db.execute("SELECT source_id FROM collection_admissions WHERE task_id=?",(result.json()["task_id"],)).fetchone()==(local_source,)
        assert client.get(path+"/observations",params=params,headers=headers).json()["items"][0]["peer_name"]=="MR-02"
        task_id=str(result.json()["task_id"])
        exact=client.get(f"/api/v2/integer/collection-tasks/{task_id}",params={"site_id":"8","requested_launch_id":launch},headers=headers)
        assert exact.status_code==200 and exact.json()["state"]=="COMPLETED"
        index=client.get("/api/v2/integer/collection-history",params={**params,"operation":"AC_MESH_LINK"},headers=headers)
        assert index.status_code==200 and str(index.json()["items"][0]["task_id"])==task_id
        replay=client.get(f"/api/v2/integer/collection-history/{task_id}/raw",params={"site_id":"8","requested_launch_id":launch},headers=headers)
        assert replay.status_code==200 and replay.content==_RESPONSE.encode()
        observed=int(index.json()["items"][0]["observed_at_ns"])
        selected={**params,"role":scope["role"],"from_ns":str(observed-1),"before_ns":str(observed+1)}
        history=client.get("/api/v2/integer/history-index/ac-mesh",params=selected,headers=headers)
        assert history.status_code==200,history.text
        command,=history.json()["items"]
        assert command["received_ns"]==str(observed) and command["source_id"]==local_source
        assert command["observation_semantics"]=="OBSERVATION_ONLY" and command["origin"]=="NATIVE_CAPTURE"
        assert command["historical_role"]==scope["role"] and command["terminal_at_ns"]==str(observed)
        assert (str(command["site_id"]),str(command["device_id"]),str(command["address_id"]))==(params["site_id"],params["device_id"],params["address_id"])
        assert command["raw_sha256"]==sha256(_RESPONSE.encode()).hexdigest()
        assert command["raw_receipt_sha256"]==command["original_receipt_sha256"]
        assert "event_kind" not in command and "event_at_ns" not in command

        assert command["observations"][0]["peer_name"]=="MR-02"
        assert command["observations"][0]["reported_link_state"]
        assert history.json()["operation"]=="AC_MESH_LINK"
        from datetime import datetime,UTC
        import base64
        def boundary(value):return datetime.fromtimestamp(value/1000,UTC).isoformat(timespec="milliseconds").replace("+00:00","Z")
        export_params=params|{"role":scope["role"],"operation":"AC_MESH_LINK","origin":"NATIVE_CAPTURE","from_at":boundary(observed//1_000_000),
                              "before_at":boundary(observed//1_000_000+1),"format":"json"}
        export_path="/api/v2/integer/history-index/mesh-observation-export"
        exported=client.get(export_path,params=export_params,headers=headers)
        assert exported.status_code==200,exported.text
        saved,=exported.json()["items"]
        assert base64.b64decode(saved["raw_payload_base64"])==_RESPONSE.encode() and saved["observations"]==command["observations"]
        assert saved["operation"]=="AC_MESH_LINK" and saved["fact_count"]==len(command["observations"])
        assert saved["task_id"]==command["task_id"] and saved["session_id"]==command["session_id"]
        assert base64.b64decode(saved["raw_receipt_base64"])==base64.b64decode(saved["original_receipt_base64"])
        assert saved["raw_payload_sha256"]==sha256(_RESPONSE.encode()).hexdigest()
        assert saved["raw_receipt_sha256"]==sha256(base64.b64decode(saved["raw_receipt_base64"])).hexdigest()
        assert exported.json()["summary"]["complete_selected_committed_range"] is True
        from netconsole.backend import v2_mesh_observation_export as export
        with monkeypatch.context() as patch:
            patch.setattr(export,"_MAX_BYTES",10)
            assert client.get(export_path,params=export_params,headers=headers).status_code==409
        assert not client.get("/api/v2/integer/history-index/mr-mesh",params=selected,headers=headers).json()["items"]

        assert len(host.calls)==len(secondary_host.calls)==1 and sorted(events)==sorted(["1.raw","1.receipt","session-closed"]*2)
        next_scope=owner.prepare(old_slot.target.ac_id,old_slot.target.address_id,"2"*32)
        assert next_scope==scope
        cancelled=private({"command":"cancel-runtime-collection","operation":"ac-mesh-link","request_id":"2"*32,
            "site_id":"8","launch_id":launch})
        assert cancelled["status"]=="cancelled"
        assert owner.task_snapshot()["tasks"][0]["state"]=="CANCELLED"
        # Original prepared ticket may be explicitly recovered even before
        # HTTP dispatch, e.g. a lost private credential cancellation receipt.
        third_ticket="9"*32
        third_scope=owner.prepare(third_ac,third_address,third_ticket)
        third_params={**params,"device_id":str(third_ac),"address_id":str(third_address)}
        recovery=path+"/collect/recover"
        assert client.post(recovery,params=third_params,headers={**headers,"x-netconsole-ac-mesh-request":"a"*32}).status_code==403
        assert client.post(recovery,params=params,headers={**headers,"x-netconsole-ac-mesh-request":third_ticket}).status_code==403
        assert client.post(recovery,params=third_params,headers={**headers,"x-netconsole-ac-mesh-request":third_ticket}).json()["status"]=="drained"
        assert owner.task_snapshot()["tasks"][0]["state"]=="CANCELLED"
        assert len(host.calls)==len(secondary_host.calls)==1
        assert client.post(recovery,params=third_params,headers={**headers,"x-netconsole-ac-mesh-request":third_ticket}).json()["status"]=="drained"
        # Persist a second actual command on the same address and exact
        # receipt clock; pagination must preserve both task identities.
        from netconsole.application.rail_transit import v2_persistent_ac_mesh_link as ac_capture
        @contextmanager
        def repeat_session(slot,*,credential_provider,budget,sample,stop):
            assert credential_provider(slot).slot==slot
            yield host
        monkeypatch.setattr(approvals,"open_native_ac_mesh_ssh_session",repeat_session)
        monkeypatch.setattr(ac_capture,"time_ns",lambda:observed)
        repeat_ticket="7"*32
        repeat_scope=owner.prepare(old_slot.target.ac_id,old_slot.target.address_id,repeat_ticket)
        owner.provide(repeat_ticket,repeat_scope,22,"fixture","secret")
        repeated=client.post(path+"/collect",params=params,headers={**headers,"x-netconsole-ac-mesh-request":repeat_ticket})
        assert repeated.status_code==200 and repeated.json()["status"]=="observed",repeated.text
        first_page=client.get("/api/v2/integer/history-index/ac-mesh",params=selected|{"limit":"1"},headers=headers)
        assert first_page.status_code==200,first_page.text
        first_body=first_page.json()
        assert first_body["has_more"] and first_body["items"][0]["task_id"]==command["task_id"]
        cursor=first_body["next_cursor"]
        assert cursor=={"received_ns":str(observed),"task_id":command["task_id"]}
        next_page=client.get("/api/v2/integer/history-index/ac-mesh",params=selected|{"limit":"1","after_ns":cursor["received_ns"],"after_task_id":str(cursor["task_id"])},headers=headers)
        assert next_page.status_code==200,next_page.text
        second_body=next_page.json()
        assert not second_body["has_more"] and second_body["next_cursor"] is None
        repeated_command,=second_body["items"]
        assert repeated_command["task_id"]==repeated.json()["task_id"] and repeated_command["received_ns"]==str(observed)
        assert repeated_command["raw_sha256"]==command["raw_sha256"]
        assert repeated_command["raw_receipt_sha256"]!=command["raw_receipt_sha256"]
        with pytest.raises(PermissionError):
            owner.prepare(old_slot.target.ac_id,old_slot.target.address_id,dispatch)
        from netconsole.backend import v2_product_mesh_cycle as cycles
        from types import SimpleNamespace
        from time import monotonic,sleep
        class Store:
            def __init__(self,runtime):assert runtime is admission
            def status(self,device,address):
                assert (device,address)==(old_slot.target.ac_id,old_slot.target.address_id)
                return {"configured":True,"unreadable":False,"role":"BACKUP","address":old_slot.address,"scope_key":"private"}
            def resolve(self,*args,expected_scope):
                assert expected_scope=="private"
                return SimpleNamespace(port=22,username="fixture",password="secret")
        monkeypatch.setattr(cycles,"ProductSshCredentialStore",Store)
        @contextmanager
        def cycle_session(slot,*,credential_provider,budget,sample,stop):
            assert credential_provider(slot).slot==slot
            yield host
        monkeypatch.setattr(approvals,"open_native_ac_mesh_ssh_session",cycle_session)
        assert cycles.runtime_mesh_cycle_private_command({"command":"start-mesh-cycle","operation":"ac-mesh-link",
            "request_id":"3"*32,"site_id":"8","launch_id":launch,"period_seconds":5,
            "target":{"device_id":params["device_id"],"address_id":params["address_id"],"role":"BACKUP","address":old_slot.address}},
            coordinators={"AC_MESH_LINK":owner},site_id=8,launch_id=launch,running=lambda:True,output=output)
        assert json.loads(output.getvalue().splitlines()[-1])["status"]=="accepted"
        cycle_path="/api/v2/integer/catalog/mesh-cycle/ac-mesh-link"
        cycle_params={"site_id":"8","requested_launch_id":launch}
        deadline=monotonic()+4
        while monotonic()<deadline:
            state=client.get(cycle_path,params=cycle_params,headers=headers).json()
            if state["state"]=="waiting":break
            if state["state"] in {"failed","partial","drain_unconfirmed"}:pytest.fail(str(state))
            sleep(.02)
        assert state["rounds_completed"]==1 and state["state"]=="waiting"
        observed_cycle=owner.read_collection_evidence(int(state["last"]["task_id"]))
        assert observed_cycle.payload==_RESPONSE.encode() and observed_cycle.item.outcome=="OBSERVED" and state["last"]["raw_receipt_sha256"]==observed_cycle.item.raw_receipt_sha256
        stopped = client.post(stop_path, params=stop_scope, headers=headers)
        if resident_journal_unreadable:
            assert stopped.status_code == 202 and stopped.json()["state"] == "DRAIN_PENDING", stopped.text
            assert stopped.json()["cycle"]["fault"] == "RESIDENT_JOURNAL_READ_UNCONFIRMED"
            deadline = monotonic() + 4
            while not owner.shutdown_drained and monotonic() < deadline:
                sleep(.02)
            assert owner.shutdown_drained
            still_pending = client.post(stop_path, params=stop_scope, headers=headers)
            assert still_pending.status_code == 202 and still_pending.json()["state"] == "DRAIN_PENDING", still_pending.text
            staged_event.unlink()
        deadline=monotonic()+4
        while stopped.status_code==202 and monotonic()<deadline:
            sleep(.02)
            stopped = client.post(stop_path, params=stop_scope, headers=headers)
        assert stopped.status_code==200 and stopped.json()["owners"]["ac_mesh_link"]["drain"]=="DRAINED", stopped.text
        assert stopped.json()["state"] == "DRAINED"
        assert not owner.cycle.active and owner.cycle.shutdown_drained
        assert admission.read_resident_plan_intent() is None
    assert owner.shutdown_drained
    # Fresh trusted launch, no installed cycle/finite owner; same exact
    # cycle task is independently queryable through persistent Tasks.
    from netconsole.backend.v2_product_tasks_history import install_persisted_task_history
    new_launch="7"*32
    cold_runtime=runtime.ProductRuntimeAdmission(selection,receipt,new_launch)
    cold_site=_ReadOnlySite(site.directory,site.site_id,Event(),domains=("static",))
    cold_app=FastAPI()
    from netconsole.backend.v2_persistent_ac_mesh_link import install_persistent_ac_mesh_collect_route
    from netconsole.core.v2_collection_scheduler import CollectionScheduler
    cold_scheduler=CollectionScheduler()
    request.addfinalizer(cold_scheduler.shutdown)
    cold_owner=ProductRuntimeMeshCoordinator(cold_runtime, "AC_MESH_LINK", budget=budget, sample=lambda: ResourceSample(budget.disk_soft_bytes + 1))
    install_persistent_ac_mesh_collect_route(cold_app,cold_site,new_launch,runtime_owner=cold_owner,scheduler=cold_scheduler)
    @cold_app.middleware("http")
    async def trusted_cold(request,call_next):
        request.state.desktop_session_authenticated=True
        return await call_next(request)
    install_persisted_task_history(cold_app,cold_site,new_launch,cold_runtime)
    with TestClient(cold_app) as cold:
        query={"site_id":"8","requested_launch_id":new_launch}
        history="/api/v2/integer/tasks/history"
        page=cold.get(history,params=query|{"operation":"AC_MESH_LINK"})
        assert page.status_code==200,page.text
        item=observed_cycle.item
        row=next(row for row in page.json()["items"] if str(row["task_id"])==str(item.task_id))
        assert row["raw_receipt_sha256"]==item.raw_receipt_sha256 and row["state"]=="COMPLETED"
        response=cold.get(f"{history}/{item.task_id}/raw",params=query|{"session_id":str(item.session_id),"receipt_sha256":item.raw_receipt_sha256})
        assert response.status_code==200 and response.content==observed_cycle.payload
        current=cold.get(path+"/observations",params=query|{"device_id":str(item.device_id),"address_id":str(item.address_id)})
        assert current.status_code==200,current.text
        body=current.json()
        assert body["task_state"]=="NOT_STARTED" and body["items"]==[]
        retained=body["last_verified_observation"]
        assert (str(retained["task_id"]),str(retained["session_id"]),retained["received_ns"])==(
            str(item.task_id),str(item.session_id),str(item.observed_at_ns),
        )
        assert retained["items"][0]["peer_name"]=="MR-02"
    cold_site.closed.set()


@pytest.mark.parametrize("evidence, expected_state", [
    ("exact", "CANCELLED"), ("not-provisioned", "CANCELLED"), ("missing-close", "ADMITTED"),
    ("invalid-close", "ADMITTED"), ("invalid-origin", "ADMITTED"), ("partial-raw", "ADMITTED"),
    ("nonempty-raw", "ADMITTED"), ("claimed", "DISPATCH_CLAIMED"), ("same-launch", "ADMITTED"),
    ("changed-generation", "ADMITTED"), ("unknown-schema", "ADMITTED"), ("terminal-rollback", "ADMITTED"),
    ("dispatched-raw", "RAW_ONLY"), ("dispatched-empty", "FAILED"),
    ("dispatched-no-origin", "RUNNING"), ("dispatched-unsealed", "RUNNING"),
    ("dispatched-replaced", "RUNNING"), ("dispatched-missing-close", "RUNNING"),
    ("dispatched-retired-ac", "RAW_ONLY"), ("dispatched-retired-ac-empty", "RUNNING"),
    ("dispatched-retired-ac-altered-receipt", "RUNNING"),
    ("abrupt-pre-dispatch", "CANCELLED"), ("dispatched-abrupt-raw", "RAW_ONLY"),
    ("dispatched-abrupt-empty", "FAILED"), ("dispatched-abrupt-unsealed", "RUNNING"),
    ("dispatched-abrupt-other-launch", "RUNNING"), ("dispatched-abrupt-control-changed", "RUNNING"),
])
def test_runtime_ac_mesh_restart_settles_only_proven_ordinary_tasks(
    native_ac, native_ac_runtime, fixed_ac_prepare, monkeypatch, tmp_path, evidence, expected_state,
):
    import json
    from io import StringIO
    from time import time

    from netconsole.backend import v2_product_native_launch as native
    from netconsole.backend import v2_product_runtime_ac_mesh_recovery as recovery
    from netconsole.backend import v2_product_runtime_admission as runtime
    from netconsole.repositories import v2_ac_mesh_runtime_origins as origins
    from netconsole.backend.v2_product_ac_mesh_prepare import confirm_fixed_product_ac_mesh, approval
    from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission
    from netconsole.backend.v2_product_runtime_mesh import ProductRuntimeMeshCoordinator, runtime_finite_private_command
    from netconsole.repositories.v2_persistent_collection_tasks import (
        admit_collection_task, read_collection_history_task, read_collection_task,
        read_unfinished_collection_admissions_page, transition_collection_task,
    )

    site, slot, _, _, _, host = native_ac
    selection, receipt, _ = native_ac_runtime
    prior_launch = "b" * 32
    prior = ProductRuntimeAdmission(selection, receipt, prior_launch)
    budget = ResourceBudget()
    owner = ProductRuntimeMeshCoordinator(
        prior, "AC_MESH_LINK", budget=budget, sample=lambda: ResourceSample(budget.disk_soft_bytes + 1),
    )
    target = slot.target
    output = StringIO()
    assert runtime_finite_private_command(
        {"command": "prepare-runtime-collection", "operation": "ac-mesh-link", "request_id": "d" * 32,
         "site_id": str(site.site_id), "launch_id": prior_launch, "device_id": str(target.ac_id),
         "address_id": str(target.address_id)},
        coordinators={"AC_MESH_LINK": owner}, site_id=site.site_id, launch_id=prior_launch,
        running=lambda: True, output=output,
    )
    assert json.loads(output.getvalue())["status"] == "prepared"
    ordinary_owner = owner.exact_dispatch_owner(target.ac_id, target.address_id, "d" * 32)
    ordinary = ordinary_owner._runtime_binding.slot
    assert ordinary.task_id != slot.task_id
    assert confirm_fixed_product_ac_mesh(
        fixed_ac_prepare, ordinary.target, review=lambda _: None, confirm=lambda: True,
    ) == prior_launch
    fixed = json.loads((fixed_ac_prepare / approval._FILENAME).read_bytes())
    fixed_task = int(fixed["task_id"])
    with prior.hold_site() as (view, _, __):
        legacy = admit_collection_task(
            view, operation="AC_MESH_LINK", session_id=None, source_id=ordinary.target.source.source_id,
            generation_id=ordinary.target.source.generation_id, device_id=target.ac_id,
            address_id=target.address_id, role=target.role,
        )
        for task_id in (ordinary.task_id, fixed_task, legacy.task_id):
            assert read_collection_task(view, task_id).state == "ADMITTED"
            assert read_collection_history_task(view, task_id) is None
        admission = next(row for row in read_unfinished_collection_admissions_page(
            view, operation="AC_MESH_LINK", after_task_id=0, limit=64,
        ) if row.task_id == ordinary.task_id)
        if evidence in {"claimed", "dispatched-no-origin"}:
            transition_collection_task(view, admission, expected="ADMITTED", state="DISPATCH_CLAIMED")
            if evidence == "dispatched-no-origin":
                transition_collection_task(view, admission, expected="DISPATCH_CLAIMED", state="RUNNING")
        elif evidence.startswith("dispatched-"):
            ordinary_owner._start_dispatch(view, admission)
    folder = site.directory / "raw" / "ac_mesh_link" / f"session-{ordinary.session_id}"
    assert (folder / "1.raw").read_bytes() == (folder / "1.receipt").read_bytes() == b""
    if evidence == "not-provisioned":
        (folder / "1.raw").unlink()
        (folder / "1.receipt").unlink()
        folder.rmdir()
    elif evidence == "partial-raw":
        (folder / "1.receipt").unlink()
    elif evidence == "nonempty-raw":
        (folder / "1.raw").write_bytes(b"preserved")
    projection = None
    if evidence.startswith("dispatched-") and not evidence.endswith("-empty"):
        projection = _capture(ordinary, host)
    if evidence.endswith("-unsealed"):
        (folder / "1.receipt").write_bytes(b"")
    if evidence == "dispatched-replaced":
        pin = recovery._pin_raw_object

        def replaced_raw(root, path, held, **kwargs):
            handle, file_id = pin(root, path, held, **kwargs)
            return handle, "f" * 32 if path == folder / "1.raw" else file_id

        monkeypatch.setattr(recovery, "_pin_raw_object", replaced_raw)
    if evidence.startswith("dispatched-retired-ac"):
        assert site.retire_managed_device(target.ac_id)
        successor = site.register_device("AC replacement", kind="ac")
        successor_address = site.register_management_address(successor, target.role, ordinary.address)
        assert (successor, successor_address) != (target.ac_id, target.address_id)
        source = ordinary.target.source
        site.bind_source_device(replace(source, local_device_id=source.local_device_id + 1), successor)
        if evidence == "dispatched-retired-ac-altered-receipt":
            receipt_file = folder / "1.receipt"
            altered = json.loads(receipt_file.read_bytes())
            altered["target"]["source"]["local_device_id"] += 1
            receipt_file.write_bytes(json.dumps(altered, sort_keys=True, separators=(",", ":")).encode("ascii"))
    raw_before = {path.name: path.read_bytes() for path in folder.iterdir()} if folder.exists() else None
    with closing(site._open("tasks", writable=True)) as db, db:
        assert db.execute("SELECT task_id, session_id, request_sha256 FROM ac_mesh_runtime_origins").fetchall() == [
            (ordinary.task_id, ordinary.session_id, sha256(b"d" * 32).hexdigest()),
        ]
        if evidence == "invalid-origin":
            db.execute("UPDATE ac_mesh_runtime_origins SET proof_sha256=?", ("0" * 64,))
        elif evidence == "unknown-schema":
            db.execute("CREATE TRIGGER unknown_origin_trigger AFTER INSERT ON ac_mesh_runtime_origins BEGIN SELECT 1; END")

    location = selection.location
    issued = int(time()) - 10
    record = dict(
        kind=native._KIND, schema=1, site_id=str(site.site_id), launch_id=prior_launch,
        root_volume_id=receipt.root_volume_id, root_file_id=receipt.root_file_id,
        ready_marker_sha256=receipt.ready_marker_sha256, static_snapshot_sha256=receipt.static_snapshot_sha256,
        issued_at_unix=issued, expires_at_unix=issued + 60,
    )
    control_fixture = tmp_path / location.directory.name
    control_fixture.mkdir()
    prefix = control_fixture / f"product-native-launch-{prior_launch}"
    consumed = native._consumed_bytes(receipt, prior_launch, record)
    prefix.with_name(prefix.name + "-retired.json").write_bytes(native._canonical(record))
    prefix.with_name(prefix.name + "-consumed.proof").write_bytes(consumed)
    abrupt = "abrupt" in evidence
    if not abrupt and evidence not in {"missing-close", "dispatched-missing-close"}:
        closed = native._closed_bytes(receipt, prior_launch, record, consumed)
        prefix.with_name(prefix.name + "-closed.proof").write_bytes(closed if evidence != "invalid-close" else b"invalid")

    @contextmanager
    def protected_profile(path):
        assert path == location.directory
        with mesh.pin_persistent_windows_root(receipt.root) as root:
            class ControlApi:
                def open_checked(self, path, stack, **options):
                    assert path.parent == location.directory
                    return root.api.open_checked(control_fixture / path.name, stack, **options)

                snapshot_length = root.api.snapshot_length
                read_snapshot = root.api.read_snapshot

            file_id = "f" * 32 if evidence == "dispatched-abrupt-control-changed" else location.file_id
            yield SimpleNamespace(api=ControlApi(), acl=root.acl, volume_id=location.volume_id, file_id=file_id)

    monkeypatch.setattr(recovery, "_protected_profile", protected_profile)
    if evidence == "terminal-rollback":
        from sqlite3 import OperationalError

        commit_finish = origins._commit_collection_finish

        def fail_before_commit(*args, **kwargs):
            commit_finish(*args, **kwargs)
            raise OperationalError("isolated Tasks/History commit gap")

        monkeypatch.setattr(origins, "_commit_collection_finish", fail_before_commit)
    if evidence == "changed-generation":
        generation = site.enroll_source_generation(admission.source_id)
        original_profile = runtime.hold_profile

        @contextmanager
        def current_profile(runtime_admission):
            with original_profile(runtime_admission) as (control, path, identity, file_id):
                yield control, path, replace(identity, generation_id=generation), file_id

        monkeypatch.setattr(runtime, "hold_profile", current_profile)

    new_launch = prior_launch if evidence == "same-launch" else "c" * 32
    if abrupt:
        recovered_launch = "e" * 32 if evidence == "dispatched-abrupt-other-launch" else prior_launch
        # Exercise the production consumer of the startup's exact process-exit witness.
        monkeypatch.setattr(ProductRuntimeAdmission, "recovered_writer_launch_id", recovered_launch, raising=False)
    observed_at = None
    for _ in range(2):
        cold = ProductRuntimeAdmission(selection, receipt, new_launch)
        with cold.hold_site() as (view, _, __):
            recovered = read_collection_task(view, ordinary.task_id)
            assert recovered.state == expected_state
            history = read_collection_history_task(view, ordinary.task_id)
            if expected_state in {"CANCELLED", "FAILED", "RAW_ONLY"}:
                expected_locator = f"ac_mesh_link/session-{ordinary.session_id}/1.raw" if projection else None
                assert (history.session_id, history.outcome, history.observed_at_ns, history.raw_locator) == (
                    ordinary.session_id, expected_state, recovered.completed_at_ns, expected_locator,
                )
                if projection is not None:
                    assert (history.source_id, history.generation_id, history.device_id, history.address_id, history.role) == (
                        ordinary.target.source.source_id, ordinary.target.source.generation_id,
                        target.ac_id, target.address_id, target.role,
                    )
                    assert (history.observed_at_ns, history.raw_receipt_sha256) == (
                        projection.received_ns, projection.receipt_sha256,
                    )
                if observed_at is not None:
                    assert history.observed_at_ns == observed_at
                observed_at = history.observed_at_ns
                if abrupt:
                    reason = {
                        "CANCELLED": "OWNER_EXITED_BEFORE_DISPATCH",
                        "FAILED": "RETIRED_WRITER_EXITED_WITHOUT_RAW",
                        "RAW_ONLY": "RETIRED_WRITER_EXITED_WITH_RAW",
                    }
                    with closing(view._open("tasks")) as db:
                        assert db.execute(
                            "SELECT error_code FROM collection_admissions WHERE task_id=?", (ordinary.task_id,),
                        ).fetchone() == (reason[expected_state],)
            else:
                assert history is None
            for task_id in (fixed_task, legacy.task_id):
                assert read_collection_task(view, task_id).state == "ADMITTED"
                assert read_collection_history_task(view, task_id) is None
            assert read_collection_task(view, slot.task_id).state == "DISPATCH_CLAIMED"
    raw_after = {path.name: path.read_bytes() for path in folder.iterdir()} if folder.exists() else None
    assert raw_after == raw_before
    if abrupt:
        assert not prefix.with_name(prefix.name + "-closed.proof").exists()
    assert len(host.calls) == int(projection is not None)
    if expected_state == "RAW_ONLY":
        from fastapi.testclient import TestClient
        from netconsole.backend.v2_persistent_catalog import open_v2_persistent_catalog

        token = "synthetic-ac-cold-readback-session"
        with open_v2_persistent_catalog(
            ordinary.reservation.enrollment, session_token=token, launch_id=new_launch,
            live_static_enrollment=cold.live_static_enrollment, runtime_admission=cold,
        ) as app, TestClient(app) as client:
            result = client.get(
                f"/api/v2/integer/collection-history/{ordinary.task_id}/raw",
                params={"site_id": str(site.site_id), "requested_launch_id": new_launch},
                headers={"x-netconsole-session": token},
            )
            assert result.status_code == 200, result.text
            assert result.content == _RESPONSE.encode()
            assert result.headers["x-netconsole-raw-receipt-sha256"] == projection.receipt_sha256
            exact = client.get(
                f"/api/v2/integer/tasks/history/{ordinary.task_id}/raw",
                params={"site_id": str(site.site_id), "requested_launch_id": new_launch,
                        "session_id": str(ordinary.session_id), "receipt_sha256": projection.receipt_sha256},
                headers={"x-netconsole-session": token},
            )
            assert exact.status_code == 200, exact.text
            assert exact.content == _RESPONSE.encode()
        with closing(site._open("history")) as db:
            assert db.execute("SELECT count(*) FROM ac_mesh_link_observations").fetchone() == (0,)


def test_resident_ac_mesh_round_binds_exact_cycle_and_terminal(native_ac, native_ac_runtime):
    from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission
    from netconsole.backend.v2_product_runtime_mesh import ProductRuntimeMeshCoordinator
    from netconsole.repositories.v2_ac_mesh_runtime_origins import require_resident_ac_mesh_terminal

    _, slot, _, _, _, _ = native_ac
    selection, receipt, _ = native_ac_runtime
    launch, cycle = "c" * 32, "a" * 32
    runtime = ProductRuntimeAdmission(selection, receipt, launch)
    budget = ResourceBudget()
    owner = ProductRuntimeMeshCoordinator(
        runtime, "AC_MESH_LINK", budget=budget, sample=lambda: ResourceSample(budget.disk_soft_bytes + 1),
    )
    target = slot.target
    endpoint = (target.ac_id, target.address_id, target.role, slot.address)
    owner.reserve_cycle(token := object(), target.ac_id)
    with pytest.raises(PermissionError, match="endpoint changed before allocation"):
        owner.prepare_cycle(token, target.ac_id, target.address_id, "1" * 32,
                            resident_ac_round=(cycle, target.role, "192.0.2.249"))
    _, prepared = owner.prepare_cycle(token, target.ac_id, target.address_id, "2" * 32,
                                      resident_ac_round=(cycle, target.role, slot.address))
    round_slot = prepared._runtime_binding.slot
    scope = dict(origin_launch_id=launch, cycle_id=cycle, endpoints=(endpoint,),
                 source_id=round_slot.target.source.source_id, generation_id=round_slot.target.source.generation_id)
    with runtime.hold_site() as (view, _, __):
        with pytest.raises(PermissionError, match="terminal is unconfirmed"):
            require_resident_ac_mesh_terminal(view, **scope)
        with pytest.raises(PermissionError, match="terminal is unconfirmed"):
            require_resident_ac_mesh_terminal(view, **(scope | {"cycle_id": "b" * 32}))
    assert owner.cancel("2" * 32)
    owner.release_cycle(token)
    with runtime.hold_site() as (view, _, __):
        assert require_resident_ac_mesh_terminal(view, **(scope | {"cycle_id": "b" * 32})) == ()
        (_, evidence, started, proof), = require_resident_ac_mesh_terminal(view, **scope)
        assert (evidence.task_id, evidence.session_id, evidence.outcome, started, proof) == (
            round_slot.task_id, round_slot.session_id, "CANCELLED", None, None,
        )
        with pytest.raises(PermissionError, match="differs from the original selection"):
            require_resident_ac_mesh_terminal(view, **(scope | {"generation_id": scope["generation_id"] + 1}))
        with pytest.raises(PermissionError, match="differs from the original selection"):
            require_resident_ac_mesh_terminal(view, **(scope | {"origin_launch_id": "e" * 32}))


def test_runtime_ac_mesh_origin_conflict_rolls_back_task_and_session(native_ac, native_ac_runtime):
    from sqlite3 import IntegrityError

    from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission
    from netconsole.backend.v2_product_runtime_mesh import ProductRuntimeMeshCoordinator

    site, slot, _, _, _, host = native_ac
    selection, receipt, _ = native_ac_runtime
    runtime = ProductRuntimeAdmission(selection, receipt, "c" * 32)
    budget = ResourceBudget()
    owners = [ProductRuntimeMeshCoordinator(
        runtime, "AC_MESH_LINK", budget=budget, sample=lambda: ResourceSample(budget.disk_soft_bytes + 1),
    ) for _ in range(2)]
    target = (slot.target.ac_id, slot.target.address_id, "d" * 32)
    owners[0].prepare(*target)
    tables = ("tasks", "sessions", "collection_admissions", "ac_mesh_runtime_origins")
    with closing(site._open("tasks")) as db:
        before = [db.execute(f"SELECT * FROM {table} ORDER BY 1").fetchall() for table in tables]
    folders = set((site.directory / "raw" / "ac_mesh_link").iterdir())
    with pytest.raises(IntegrityError, match="UNIQUE constraint failed"):
        owners[1].prepare(*target)
    with closing(site._open("tasks")) as db:
        assert [db.execute(f"SELECT * FROM {table} ORDER BY 1").fetchall() for table in tables] == before
    assert set((site.directory / "raw" / "ac_mesh_link").iterdir()) == folders
    assert host.calls == []


def test_runtime_ac_mesh_recovers_exact_closed_raw_after_sqlite_contention(native_ac, native_ac_runtime, monkeypatch):
    from sqlite3 import OperationalError, SQLITE_BUSY, SQLITE_LOCKED

    from fastapi.testclient import TestClient

    from netconsole.backend import v2_persistent_catalog as product
    from netconsole.backend import v2_product_ac_mesh_approval as approvals
    from netconsole.backend import v2_product_mr_mesh_approval as shared_approval
    from netconsole.backend import v2_product_runtime_mesh as runtime_mesh
    from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission
    from netconsole.repositories.v2_persistent_collection_tasks import read_collection_history_task, read_collection_task

    site, old_slot, _, _, events, host = native_ac
    selection, receipt, _ = native_ac_runtime
    launch, ticket = "c" * 32, "d" * 32
    runtime = ProductRuntimeAdmission(selection, receipt, launch)
    budget = ResourceBudget()
    owner = runtime_mesh.ProductRuntimeMeshCoordinator(
        runtime, "AC_MESH_LINK", budget=budget, sample=lambda: ResourceSample(budget.disk_soft_bytes + 1),
    )
    device_id, address_id = old_slot.target.ac_id, old_slot.target.address_id
    scope = owner.prepare(device_id, address_id, ticket)
    owner.provide(ticket, scope, 22, "fixture", "secret")
    slot = owner.exact_dispatch_owner(device_id, address_id, ticket)._runtime_binding.slot

    @contextmanager
    def open_session(slot, *, credential_provider, **kwargs):
        assert credential_provider(slot).slot == slot
        yield host
        events.append("session-closed")

    def fail_publication(*args, **kwargs):
        assert events[-1] == "session-closed"
        error = OperationalError("publication write busy")
        error.sqlite_errorcode = SQLITE_BUSY
        raise error

    def fail_index(site, admission, *, outcome, **kwargs):
        assert outcome == "RAW_ONLY" and admission.task_id == slot.task_id
        error = OperationalError("terminal index locked")
        error.sqlite_errorcode = SQLITE_LOCKED
        raise error

    monkeypatch.setattr(approvals, "open_native_ac_mesh_ssh_session", open_session)
    params = {"site_id": str(site.site_id), "requested_launch_id": launch,
              "device_id": str(device_id), "address_id": str(address_id)}
    token = "synthetic-runtime-ac-mesh-session"
    headers = {"x-netconsole-session": token, "x-netconsole-ac-mesh-request": ticket}
    collect = "/api/v2/integer/catalog/ac-mesh-link/collect"
    with product.open_v2_persistent_catalog(
        old_slot.reservation.enrollment, session_token=token, launch_id=launch,
        live_static_enrollment=runtime.live_static_enrollment, runtime_admission=runtime,
        runtime_finite_owners={"AC_MESH_LINK": owner},
    ) as app, TestClient(app) as client:
        with monkeypatch.context() as patch:
            patch.setattr(mesh, "commit_closed_ac_mesh_observations", fail_publication)
            patch.setattr(shared_approval, "finish_collection_task", fail_index)
            failed = client.post(collect, params=params, headers=headers)
        assert failed.status_code == 503, failed.text
        assert owner.unattended_state == "DRAIN_UNCONFIRMED"
        raw = site.directory / "raw" / "ac_mesh_link" / f"session-{slot.session_id}" / "1.raw"
        assert raw.read_bytes() == _RESPONSE.encode()
        with runtime.hold_site() as (held_site, _, _):
            assert read_collection_task(held_site, slot.task_id).state == "RUNNING"
            assert read_collection_history_task(held_site, slot.task_id) is None

        recover = collect + "/recover"
        assert client.post(recover, params=params, headers={**headers, "x-netconsole-ac-mesh-request": "e" * 32}).status_code == 403
        raw.write_bytes(b"changed fixture bytes")
        try:
            assert client.post(recover, params=params, headers=headers).json()["status"] == "unconfirmed"
            with runtime.hold_site() as (held_site, _, _):
                assert read_collection_history_task(held_site, slot.task_id) is None
        finally:
            raw.write_bytes(_RESPONSE.encode())

        def fail_readback(*args, **kwargs):
            raise OSError("terminal readback temporarily unavailable")

        with monkeypatch.context() as patch:
            patch.setattr(runtime_mesh, "read_exact_finite_collection", fail_readback)
            assert client.post(recover, params=params, headers=headers).json()["status"] == "unconfirmed"
        assert owner.unattended_state == "DRAIN_UNCONFIRMED"
        with runtime.hold_site() as (held_site, _, _):
            assert read_collection_task(held_site, slot.task_id).state == "RAW_ONLY"

        recovered = client.post(recover, params=params, headers=headers)
        assert recovered.status_code == 200 and recovered.json()["status"] == "drained", recovered.text
        assert client.post(recover, params=params, headers=headers).json()["status"] == "drained"
        evidence = owner.read_collection_evidence(slot.task_id)
        assert (evidence.item.task_id, evidence.item.session_id, evidence.item.outcome, evidence.item.fact_count) == (
            slot.task_id, slot.session_id, "RAW_ONLY", None,
        )
        assert evidence.payload == _RESPONSE.encode()
        original = client.get(f"/api/v2/integer/collection-history/{slot.task_id}/raw",
                              params={"site_id": str(site.site_id), "requested_launch_id": launch}, headers=headers)
        assert original.status_code == 200 and original.content == evidence.payload
        assert len(host.calls) == 1
        with closing(site._open("history")) as db:
            assert db.execute("SELECT count(*) FROM ac_mesh_link_observations").fetchone() == (0,)
