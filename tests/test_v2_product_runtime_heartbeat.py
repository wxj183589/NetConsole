"""Ordinary product Heartbeat: actual HTTP, native owner and SQLite; Linux pin/child emulation."""
from contextlib import contextmanager
from dataclasses import replace
import json
import pytest
import hashlib
from threading import Event
from types import SimpleNamespace

from fastapi.testclient import TestClient
from netconsole.application.rail_transit import (
    v2_integer_persistent_collector_lease as collector,
    v2_persistent_heartbeat as heartbeat,
    v2_persistent_heartbeat_desktop as adapter,
    v2_persistent_raw_pair as pair,
)
from netconsole.backend import v2_product_runtime_admission as runtime, v2_product_runtime_heartbeat as runtime_hb
from netconsole.backend import v2_persistent_catalog as catalog
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.repositories.v2_integer_foundation import _build_integer_site
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.storage.v2_catalog_operator_receipt import ApprovedCatalogReceipt, ApprovedCatalogSelection, TrustedCatalogReceiptLocation
from test_v2_persistent_collector_lease import enrolled
from test_v2_product_heartbeat_approval import _Child
from test_v2_persistent_heartbeat import _STAMP, seed_runtime_heartbeat_catalog, assert_runtime_heartbeat_counts


def runtime_site_fixture(monkeypatch, tmp_path, enrolled, *, additive=False):
    reservation, leaf, guard, _, exclusive = enrolled
    enrollment = reservation.enrollment
    if additive:
        primary_marker = enrollment.root / collector._ROOT_MARKER
        marker = json.loads(primary_marker.read_bytes())
        primary_raw = json.dumps(marker, sort_keys=True, separators=(",", ":")).encode()
        primary_marker.write_bytes(primary_raw)
        primary_digest = hashlib.sha256(primary_raw).hexdigest()
        leaf = enrollment.root / "9"
        leaf.mkdir()
        _build_integer_site(leaf, 9, include_formal_quick_ping=True,
                            include_formal_syslog=True, include_formal_heartbeat=True,
                            include_formal_ac_mesh=True, include_formal_mr_mesh=True)
        guard = leaf / collector._GUARD
        guard.touch()
        selected = dict(marker, kind="netconsole-v2-site-ready", site_id=9,
                        primary_ready_marker_sha256=primary_digest)
        raw_marker = json.dumps(selected, sort_keys=True, separators=(",", ":")).encode()
        (leaf / ".netconsole-v2-site-ready").write_bytes(raw_marker)
        enrollment = replace(enrollment, site_id=9, approved_ready_marker_sha256=hashlib.sha256(raw_marker).hexdigest(),
                             primary_site_id=8, approved_primary_marker_sha256=primary_digest)
        reservation = collector.ApprovedV2CollectorReservation(enrollment, (b"q"*16).hex())
    tasks = leaf / "tasks.sqlite3"
    # Use the complete official fresh-site schema, not the older QP-only test fixture.
    full = tmp_path / "full-synthetic-site"
    full.mkdir()
    _build_integer_site(full, enrollment.site_id, include_formal_quick_ping=True,
                        include_formal_syslog=True, include_formal_heartbeat=True,
                        include_formal_ac_mesh=True, include_formal_mr_mesh=True)
    for domain in ("static", "dynamic", "tasks", "history"):
        (leaf / f"{domain}.sqlite3").write_bytes((full / f"{domain}.sqlite3").read_bytes())
    seed_runtime_heartbeat_catalog(tasks.parent)
    task_file_id = (b"t"*16).hex()
    identities = {guard: reservation.guard_file_id, tasks: task_file_id}
    volume = int(enrollment.approved_root_volume_id, 16)

    class Driver:
        def open_checked(self, path, stack, *, directory, read_control, raw_writer=False,
                         snapshot_reader=False, pinned_index=False):
            if not path.exists():
                raise FileNotFoundError(path)
            assert directory == path.is_dir() and not path.is_symlink()
            if raw_writer and path == guard:
                if guard in exclusive:
                    raise PermissionError("native guard busy")
                exclusive.add(guard)
                stack.callback(exclusive.remove, guard)
            identity = identities.setdefault(path, hashlib.sha256(str(path).encode()).hexdigest()[:32])
            return path, SimpleNamespace(volume=volume, file_id=bytes.fromhex(identity))

        def create_empty_raw_slot(self, path, stack):
            path.touch(exist_ok=False)
            return self.open_checked(path, stack, directory=False, read_control=True)

        def snapshot_length(self, path, limit):
            size = path.stat().st_size
            if size > limit:
                raise ValueError("native length bound")
            return size

        def read_snapshot(self, path, length):
            return path.read_bytes()[:length]

        def snapshot_chunks(self, path, length):
            yield self.read_snapshot(path, length)

    @contextmanager
    def pin(path):
        assert path == enrollment.root
        yield SimpleNamespace(api=Driver(), acl=SimpleNamespace(check=lambda *_a, **_k: None),
                              volume_id=enrollment.approved_root_volume_id,
                              file_id=enrollment.approved_root_file_id)

    for module in (runtime, collector, heartbeat):
        monkeypatch.setattr(module, "pin_persistent_windows_root", pin)
    monkeypatch.setattr(runtime_hb, "_write_marker_handle", lambda path, data: path.write_bytes(data))
    monkeypatch.setattr(heartbeat, "_publish_approved_empty_pair", lambda *a, **kw: pair._publish_approved_empty_pair(*a, **kw, write_and_flush=lambda path, data: path.write_bytes(data)))
    monkeypatch.setattr(adapter, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    monkeypatch.setattr("netconsole.application.rail_transit.v2_integer_heartbeat_desktop.runtime_mode", lambda: RuntimeMode.DESKTOP)
    monkeypatch.setattr(adapter, "_pin_tools", lambda held: tmp_path / "synthetic-fping.exe")

    from netconsole.backend import v2_product_local_source as source_profile
    from netconsole.storage import v2_catalog_operator_receipt as controls
    monkeypatch.setattr(controls, "_BOUNDARY_NAMES", frozenset())
    control = tmp_path / "synthetic-operator-control"
    control.mkdir()
    @contextmanager
    def protected(path):
        assert path == control
        yield SimpleNamespace(api=Driver(), acl=SimpleNamespace(check=lambda *_a, **_k: None),
                              volume_id=enrollment.approved_root_volume_id, file_id="c"*32, canonical_root=control)
    monkeypatch.setattr(source_profile, "_protected_profile", protected)
    monkeypatch.setattr(source_profile, "_write_marker_handle", lambda path, data: path.write_bytes(data))
    selection = ApprovedCatalogSelection(
        TrustedCatalogReceiptLocation(control, enrollment.approved_root_volume_id, "c"*32), enrollment.site_id,
        additive=additive,
    )
    receipt = ApprovedCatalogReceipt(
        enrollment.root, enrollment.approved_root_volume_id, enrollment.approved_root_file_id, enrollment.site_id,
        3, enrollment.approved_snapshot_sha256, enrollment.approved_ready_marker_sha256,
        enrollment.primary_site_id, enrollment.approved_primary_marker_sha256,
    )
    monkeypatch.setattr(runtime, "read_approved_catalog_receipt", lambda *_a, **_k: receipt)
    launch = "a"*32
    owned = runtime.ProductRuntimeAdmission(selection, receipt, launch)

    @contextmanager
    def live(candidate, *, hold_files=True):
        assert candidate == owned.live_static_enrollment and not hold_files
        closed = Event()
        try:
            yield _ReadOnlySite(leaf, enrollment.site_id, closed, ("static",))
        finally:
            closed.set()
    monkeypatch.setattr(catalog, "open_pinned_live_static_catalog_scope", live)
    return owned, leaf, control, pin, protected


@pytest.mark.parametrize("additive", [False, True])
def test_runtime_heartbeat_actual_native_owner_and_two_runs(monkeypatch, tmp_path, enrolled, additive):
    owned, leaf, control, _, _ = runtime_site_fixture(monkeypatch, tmp_path, enrolled, additive=additive)
    enrollment, launch = owned.enrollment, owned.launch_id
    primary = enrollment.root / "8"
    primary_before = {path.name: path.read_bytes() for path in primary.glob("*.sqlite3")} if additive else {}
    token = "a"*32
    headers = {"x-netconsole-session": token}
    params = {"site_id": str(enrollment.site_id), "launch_id": launch}
    chosen = {"device_id": "11", "address_id": "22"}
    base = "/api/v2/integer/heartbeat"
    # The ordinary trusted runtime profile is established once, not a task grant.
    entered = Event()
    def fping(**kwargs):
        assert kwargs["target"] == "127.0.0.1"
        kwargs["process_observer"](_Child())
        kwargs["persist_timed_output"](b'{"resp":{"host":"127.0.0.1","seq":1,"rtt":12.25}}', _STAMP, kwargs["timeout_ms"])
        entered.set()
        assert kwargs["stop_event"].wait(3)
        return iter(())
    monkeypatch.setattr(adapter, "run_fping_v5_json", fping)
    with catalog.open_v2_persistent_catalog(enrollment, session_token=token, launch_id=launch,
            runtime_admission=owned, live_static_enrollment=owned.live_static_enrollment) as app, TestClient(app) as client:
        assert client.get("/api/v2/integer/ready",headers=headers).json()["heartbeat_runtime_admission"] is False
        initial = client.get("/api/v2/integer/unattended/tasks",params=params,headers=headers).json()
        assert initial["owners"]["heartbeat"]["configured"] and initial["other_runs"] == []
        assert client.post("/api/v2/integer/runtime/local-source",params=params,headers=headers,json=chosen).status_code==200
        assert client.get("/api/v2/integer/ready",headers=headers).json()["heartbeat_runtime_admission"] is True
        assert client.get(base+"/status",params=params).status_code == 401
        ready = client.get(base+"/status", params=params, headers=headers).json()
        assert ready["state"]=="READY" and ready["run_id"] is None and ready["runtime_admission"] is True
        assert client.post(base+"/start",params=params, headers=headers,json={"device_id":"11","address_id":"23"}).status_code == 403
        ids=[]
        for _ in range(2):
            started=client.post(base+"/start",params=params,headers=headers,json=chosen)
            assert started.status_code == 202, started.text
            body=started.json()
            ids.append(body["run_id"])
            assert body["target"]["role"]=="BACKUP"
            assert entered.wait(3)
            entered.clear()
            assert client.post(base+"/start",params=params,headers=headers,json=chosen).status_code==409
            stopped=client.post(base+"/stop",params=params,headers=headers)
            assert stopped.status_code==200, stopped.text
            assert stopped.json()["drained"]
            facts=client.get(base+"/facts",params=params,headers=headers).json()
            assert facts["count"]==1 and facts["facts"][0]["address_id"]==22
            tasks = client.get("/api/v2/integer/unattended/tasks",params=params,headers=headers).json()
            row = next(row for row in tasks["other_runs"] if row["owner"]=="heartbeat")
            assert row["run_id"]==ids[-1] and row["tasks_binding"]=="READ"
            assert any(task["outcome"]=="OBSERVED" and task["fact_count"]==1 for task in row["tasks"])
        assert ids[1]>ids[0]
        export = "/api/v2/integer/unattended/history/export"
        selection = {"site_id":params["site_id"],"requested_launch_id":launch,"operation":"HEARTBEAT",
                     "from_at":"2026-01-01T04:00:00.000Z","before_at":"2026-01-01T04:00:01.000Z",**chosen}
        assert client.get(export,params=selection).status_code == 401
        assert client.get(export,params=selection|{"site_id":"999"},headers=headers).status_code==409
        assert client.get(export,params=selection|{"address_id":"23"},headers=headers).status_code==403
        result=client.get(export,params=selection,headers=headers)
        assert result.status_code==200, result.text
        assert int(result.headers["content-length"])==len(result.content)
        assert result.headers["content-disposition"]=='attachment; filename="netconsole-v2-unattended-heartbeat.json"'
        document=result.json()
        assert document["coverage"]=="COMMITTED_FACTS_ONLY_RAW_ONLY_OR_MISSING_NOT_ENUMERATED"
        assert document["summary"]=={"items":2,"facts":2,"complete_committed_range":True}
        assert all(item["facts"][0]["role"]=="BACKUP" and item["facts"][0]["outcome"]=="REPLY" for item in document["items"])
        assert client.get(export,params=selection|{"from_at":"2026-01-02T04:00:00.000Z","before_at":"2026-01-02T04:00:01.000Z"},headers=headers).status_code==404
        assert client.post("/api/v2/integer/unattended/stop",params=params,headers=headers).status_code==200
    assert_runtime_heartbeat_counts(leaf)
    assert len(list(control.glob("heartbeat-runtime-site-*-run-*-slot-*.proof")))==2
    assert len(list((leaf/"raw"/"heartbeat").glob("run-*/1.raw")))==2
    if additive:
        assert {path.name: path.read_bytes() for path in primary.glob("*.sqlite3")} == primary_before
