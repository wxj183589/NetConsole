"""Ordinary product Heartbeat: actual HTTP, native owner and SQLite; Linux pin/child emulation."""
from concurrent.futures import ThreadPoolExecutor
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
from netconsole.backend.v2_product_runtime_heartbeat_batch import ProductHeartbeatBatch
from netconsole.backend.electron_integer_heartbeat import IntegerHeartbeatDesktopApplication
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.repositories.v2_integer_foundation import _build_integer_site
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.storage.v2_catalog_operator_receipt import ApprovedCatalogReceipt, ApprovedCatalogSelection, TrustedCatalogReceiptLocation, _parse as _CANONICAL_RECEIPT_PARSE
from test_v2_persistent_collector_lease import enrolled
from test_v2_product_heartbeat_approval import _Child
from test_v2_persistent_heartbeat import _STAMP, seed_runtime_heartbeat_catalog, assert_runtime_heartbeat_counts


def test_heartbeat_parked_native_release_does_not_wait_for_task_readback():
    released = []
    runtime = SimpleNamespace(enrollment=SimpleNamespace(site_id=9))
    scheduler = SimpleNamespace(
        release_parked_device=lambda key, owner: released.append((key, owner)) or True,
    )
    batch = ProductHeartbeatBatch(runtime, scheduler, lambda: True)
    batch._record = lambda row, owner: False
    owner = object()
    row = {"run_id": "17", "reason": "NATIVE_EXIT_UNCONFIRMED"}
    batch._owners[(4, 5)] = (owner, row)
    assert batch._finish_parked((4, 5), owner, row) is False
    assert released == [("9:4", owner)]
    assert batch._owners == {(4, 5): (owner, row)}
    assert not batch._drained_runs
    assert row == {"run_id": "17", "reason": "TASK_READBACK_UNCONFIRMED", "state": "DRAIN_UNCONFIRMED"}
    assert batch.shutdown_drained() is False
    batch._record = lambda row, owner: True
    assert batch.shutdown_drained() is True
    assert released == [("9:4", owner)]
    assert not batch._owners
    assert batch._drained_runs == {17}
    assert row["reason"] is None


def test_quick_ping_stop_cannot_be_lost_before_scheduled_launch(monkeypatch, tmp_path, enrolled):  # noqa: F811
    from threading import Thread

    owned, *_ = runtime_site_fixture(monkeypatch, tmp_path, enrolled)
    scope = {"site_id": str(owned.enrollment.site_id), "launch_id": owned.launch_id}
    headers = {"x-netconsole-session": "a" * 32}
    chosen = {"device_id": "11", "address_id": "22"}
    clear_entered, release_clear = Event(), Event()
    scheduled, stop_started, stop_lock_attempted, stop_done, launched = (
        Event(), Event(), Event(), Event(), Event()
    )
    stop_saw_lock_held = []

    def gated_collection(_scheduler, *, lease_active, **_kwargs):
        scheduled.set()
        assert stop_done.wait(3)
        if lease_active():
            launched.set()
        return {"status": "cancelled"}

    with catalog.open_v2_persistent_catalog(
        owned.enrollment, session_token="a" * 32, launch_id=owned.launch_id,
        runtime_admission=owned, live_static_enrollment=owned.live_static_enrollment,
    ) as app, TestClient(app) as client:
        assert client.post(
            "/api/v2/integer/runtime/local-source", params=scope, headers=headers, json=chosen,
        ).status_code == 200
        monkeypatch.setattr(catalog, "run_catalog_collection", gated_collection)
        start_route = next(
            route.endpoint for route in app.routes
            if getattr(route, "path", None) == "/api/v2/integer/quick-ping/start"
        )
        closure = dict(zip(start_route.__code__.co_freevars, start_route.__closure__, strict=True))
        cancel = closure["runtime_quick_ping_cancel"].cell_contents
        stop_route = next(
            route.endpoint for route in app.routes
            if getattr(route, "path", None) == "/api/v2/integer/quick-ping/stop"
        )
        stop_closure = dict(zip(stop_route.__code__.co_freevars, stop_route.__closure__, strict=True))
        lock_cell = stop_closure["quick_ping_lock"]
        original_lock = lock_cell.cell_contents

        class ObservedLock:
            def acquire(self, *args, **kwargs):
                if clear_entered.is_set() and not release_clear.is_set():
                    stop_saw_lock_held.append(original_lock.locked())
                    stop_lock_attempted.set()
                return original_lock.acquire(*args, **kwargs)

            def release(self):
                return original_lock.release()

            def locked(self):
                return original_lock.locked()

            def __enter__(self):
                self.acquire()
                return self

            def __exit__(self, *_exc):
                self.release()

        lock_cell.cell_contents = ObservedLock()
        clear = cancel.clear

        def paused_clear():
            clear_entered.set()
            assert release_clear.wait(10)
            clear()

        monkeypatch.setattr(cancel, "clear", paused_clear)
        starts, stops = [], []
        starter = Thread(target=lambda: starts.append(client.post(
            "/api/v2/integer/quick-ping/start", params=scope, headers=headers, json=chosen,
        )))

        def stop_request():
            stop_started.set()
            stops.append(client.post(
                "/api/v2/integer/quick-ping/stop", params=scope, headers=headers,
            ))
            stop_done.set()

        stopper = Thread(target=stop_request, name="quick-ping-stop")
        starter.start()
        try:
            assert clear_entered.wait(3)
            stopper.start()
            assert stop_started.wait(3)
            assert stop_lock_attempted.wait(3)
            # If stop can enter before clear finishes, let it deliver its
            # cancellation first and check whether start erases the signal.
            if not stop_saw_lock_held[0]:
                assert stop_done.wait(3)
            release_clear.set()
            assert scheduled.wait(3)
            assert stop_done.wait(3)
            starter.join(3)
            stopper.join(3)
            assert not starter.is_alive() and not stopper.is_alive()
            assert stops[0].status_code == 409
            assert starts[0].status_code == 200
            assert cancel.is_set()
            assert not launched.is_set()
        finally:
            release_clear.set()
            if starter.is_alive():
                starter.join(3)
            if stopper.is_alive():
                stopper.join(3)
            lock_cell.cell_contents = original_lock


def test_unattended_periodic_heartbeat_only_preserves_verified_round(monkeypatch, tmp_path, enrolled):  # noqa: F811
    from contextlib import closing
    import sqlite3

    from test_v2_product_heartbeat_approval import _wait

    owned, leaf, _, _, _ = runtime_site_fixture(monkeypatch, tmp_path, enrolled, extra_devices=True)

    def fping(**kwargs):
        kwargs["process_observer"](_Child())
        payload = json.dumps({"resp": {"host": kwargs["target"], "seq": 1, "rtt": 2.25}}).encode()
        kwargs["persist_timed_output"](payload, _STAMP, kwargs["timeout_ms"])
        return iter(())

    monkeypatch.setattr(adapter, "run_fping_v5_json", fping)
    headers = {"x-netconsole-session": "a" * 32}
    scope = {"site_id": str(owned.enrollment.site_id), "launch_id": owned.launch_id}
    source = {"device_id": "11", "address_id": "22"}
    base = "/api/v2/integer/"
    plan = {"quick_ping_targets": [], "heartbeat_targets": [source, {"device_id": "33", "address_id": "23"}],
            "syslog": False, "syslog_revision": None, "period_seconds": 3600}
    with catalog.open_v2_persistent_catalog(
        owned.enrollment, session_token="a" * 32, launch_id=owned.launch_id,
        runtime_admission=owned, live_static_enrollment=owned.live_static_enrollment,
    ) as app, TestClient(app) as client:
        assert client.post(base + "runtime/local-source", params=scope, headers=headers, json=source).status_code == 200
        started = client.post(base + "unattended/start", params=scope, headers=headers, json=plan)
        assert started.status_code == 202, started.text

        def read_cycle():
            return client.get(base + "unattended/status", params=scope, headers=headers).json()["cycle"]

        def first_round_finished():
            cycle = read_cycle()
            return cycle["state"] == "FAILED" or (cycle["state"] == "WAITING" and cycle["rounds_completed"] > 0)

        _wait(first_round_finished)
        cycle = read_cycle()
        assert cycle["state"] == "WAITING" and cycle["fault"] is None, cycle
        assert cycle["rounds_started"] == cycle["rounds_completed"] == 1
        assert cycle["last_results"] == [{"owner": "heartbeat", "status": "PARTIAL"}]
        _wait(lambda: client.post(base + "unattended/stop", params=scope, headers=headers).status_code == 200)
        assert read_cycle()["state"] == "STOPPED"
        assert owned.collector_guard_drained

    with closing(sqlite3.connect(leaf / "history.sqlite3")) as db:
        assert db.execute("SELECT count(*) FROM heartbeat_facts").fetchone() == (2,)


def test_direct_heartbeat_failed_window_keeps_current_from_exact_prior_fact(monkeypatch, tmp_path, enrolled):  # noqa: F811
    from netconsole.backend import v2_persistent_heartbeat as heartbeat_routes
    from netconsole.core.v2_history_index_scope import history_epoch_millis
    from test_v2_product_heartbeat_approval import _wait

    owned, *_ = runtime_site_fixture(monkeypatch, tmp_path, enrolled)
    stamp_ns = history_epoch_millis(_STAMP) * 1_000_000
    monkeypatch.setattr(heartbeat_routes, "time_ns", lambda: stamp_ns)

    def observed_then_failed(**kwargs):
        kwargs["process_observer"](_Child())
        kwargs["persist_timed_output"](
            json.dumps({"resp": {"host": kwargs["target"], "seq": 0, "rtt": 2.25}}).encode(),
            _STAMP, kwargs["timeout_ms"],
        )
        raise OSError("synthetic interruption after the verified reply")

    def failed_without_observation(**kwargs):
        kwargs["process_observer"](_Child())
        raise OSError("synthetic interruption before any probe result")

    monkeypatch.setattr(adapter, "run_fping_v5_json", observed_then_failed)
    base = "/api/v2/integer/"
    scope = {"site_id": str(owned.enrollment.site_id), "launch_id": owned.launch_id}
    headers = {"x-netconsole-session": "a" * 32}
    chosen = {"device_id": "11", "address_id": "22"}
    with catalog.open_v2_persistent_catalog(
        owned.enrollment, session_token="a" * 32, launch_id=owned.launch_id,
        runtime_admission=owned, live_static_enrollment=owned.live_static_enrollment,
    ) as app, TestClient(app) as client:
        assert client.post(base + "runtime/local-source", params=scope, headers=headers, json=chosen).status_code == 200

        def failed_window():
            started = client.post(base + "heartbeat/start", params=scope, headers=headers, json=chosen)
            assert started.status_code == 202, started.text
            _wait(lambda: client.get(base + "heartbeat/status", params=scope, headers=headers).json()["drained"])
            status = client.get(base + "heartbeat/status", params=scope, headers=headers).json()
            assert status["state"] == "FAILED" and status["run_id"] == started.json()["run_id"]
            return status

        def read_current(status):
            target = status["target"]
            selector = {key: str(target[key]) for key in ("device_id", "address_id", "source_id", "generation_id", "role")}
            response = client.post(base + "heartbeat/current", params=scope, headers=headers, json={"targets": [selector]})
            assert response.status_code == 200, response.text
            return response.json()["current"][0]

        first = failed_window()
        original = read_current(first)
        assert original["status"] == "REPLY" and original["run_id"] == first["run_id"]
        monkeypatch.setattr(adapter, "run_fping_v5_json", failed_without_observation)
        second = failed_window()
        assert second["run_id"] != first["run_id"] and second["target"] == first["target"]
        readback = client.get(base + "heartbeat/readback", params=scope, headers=headers).json()
        assert readback["run_id"] == second["run_id"] and readback["readback"] == []
        assert read_current(second) == original
        monkeypatch.setattr(heartbeat_routes, "time_ns", lambda: stamp_ns + 5_000_000_000)
        assert read_current(second) == {**original, "fresh_for_ms": 0}


def test_unattended_cycle_local_stop_drains_exact_single_heartbeat(monkeypatch, tmp_path, enrolled):  # noqa: F811
    from netconsole.backend import v2_persistent_heartbeat as heartbeat_routes
    from netconsole.core.v2_history_index_scope import history_epoch_millis

    entered, exited = Event(), Event()
    owned, _, _, _, _ = runtime_site_fixture(monkeypatch, tmp_path, enrolled, extra_devices=True)

    def fping(**kwargs):
        kwargs["process_observer"](_Child())
        kwargs["persist_timed_output"](
            json.dumps({"resp": {"host": kwargs["target"], "seq": 1, "rtt": 2.25}}).encode(),
            _STAMP, kwargs["timeout_ms"],
        )
        entered.set()
        try:
            assert kwargs["stop_event"].wait(10)
        finally:
            exited.set()
        return iter(())

    monkeypatch.setattr(adapter, "run_fping_v5_json", fping)
    base = "/api/v2/integer/"
    scope = {"site_id": str(owned.enrollment.site_id), "launch_id": owned.launch_id}
    headers = {"x-netconsole-session": "a" * 32}
    source = {"device_id": "11", "address_id": "22"}
    plan = {"quick_ping_targets": [], "heartbeat_target": source, "syslog": False,
            "syslog_revision": None, "period_seconds": 3600}
    from test_v2_product_heartbeat_approval import _wait

    with catalog.open_v2_persistent_catalog(
        owned.enrollment, session_token="a" * 32, launch_id=owned.launch_id,
        runtime_admission=owned, live_static_enrollment=owned.live_static_enrollment,
    ) as app, TestClient(app) as client:
        assert client.post(base + "runtime/local-source", params=scope, headers=headers, json=source).status_code == 200
        assert client.post(base + "unattended/start", params=scope, headers=headers, json=plan).status_code == 202
        try:
            assert entered.wait(5)
            cycle = client.get(base + "unattended/status", params=scope, headers=headers).json()["cycle"]
            assert cycle["local_stop_available"]
            generation = cycle["generation"]
            assert client.post(base + "unattended/cycle/stop", params=scope, headers=headers,
                               json={"generation": generation + 1}).status_code == 409

            def stop():
                response = client.post(base + "unattended/cycle/stop", params=scope, headers=headers,
                                       json={"generation": generation})
                assert response.status_code in (200, 202), response.text
                return response.status_code == 200

            _wait(stop)
            assert exited.wait(3)
            status = client.get(base + "unattended/status", params=scope, headers=headers).json()
            assert status["cycle"]["state"] == "STOPPED" and not status["cycle"]["local_stop_pending"]
            assert status["aggregate_reserved_owners"] == []
            assert client.get(base + "heartbeat/status", params=scope, headers=headers).json()["drained"]
            facts = client.get(base + "heartbeat/facts", params=scope, headers=headers).json()
            assert facts["count"] == 1
            fact = facts["facts"][0]
            targets = {"targets": [{
                key: str(fact[key]) for key in ("device_id", "address_id", "source_id", "generation_id")
            } | {"role": fact["role"]}]}
            stamp_ms = history_epoch_millis(_STAMP)

            def read_current(age_ms):
                monkeypatch.setattr(heartbeat_routes, "time_ns", lambda: (stamp_ms + age_ms) * 1_000_000)
                response = client.post(base + "heartbeat/current", params=scope, headers=headers, json=targets)
                assert response.status_code == 200, response.text
                return response.json()["current"][0]

            fresh = read_current(4_999)
            assert (fresh["status"], fresh["fresh_for_ms"]) == ("REPLY", 1)
            assert read_current(5_000) == {**fresh, "fresh_for_ms": 0}
            assert read_current(-1) == {**fresh, "fresh_for_ms": None}
            assert client.get(base + "heartbeat/facts", params=scope, headers=headers).json() == facts
        finally:
            _wait(lambda: client.post(base + "unattended/stop", params=scope, headers=headers).status_code == 200)


def test_unattended_single_heartbeat_cycle_keeps_reservation_until_exact_drain(monkeypatch, tmp_path, enrolled):  # noqa: F811
    entered = Event()
    retry_ready, retry_entered, release_retry = Event(), Event(), Event()
    owned, _, _, _, _ = runtime_site_fixture(monkeypatch, tmp_path, enrolled, extra_devices=True)
    from netconsole.backend import v2_persistent_heartbeat as product_heartbeat

    original_stop_exact_run = product_heartbeat._HeartbeatProductOwner.stop_exact_run
    pending_owner = []

    def report_pending(owner, run_id):
        pending_owner.append((owner, run_id))
        if not retry_ready.is_set():
            return {"run_id": str(run_id), "drain": "DRAIN_PENDING", "native_state": "STOPPING"}
        retry_entered.set()
        assert release_retry.wait(10)
        return original_stop_exact_run(owner, run_id)

    monkeypatch.setattr(product_heartbeat._HeartbeatProductOwner, "stop_exact_run", report_pending)

    def fping(**kwargs):
        kwargs["process_observer"](_Child())
        kwargs["persist_timed_output"](
            json.dumps({"resp": {"host": kwargs["target"], "seq": 1, "rtt": 2.25}}).encode(),
            _STAMP, kwargs["timeout_ms"],
        )
        entered.set()
        assert kwargs["stop_event"].wait(10)
        return iter(())

    monkeypatch.setattr(adapter, "run_fping_v5_json", fping)
    base = "/api/v2/integer/"
    scope = {"site_id": str(owned.enrollment.site_id), "launch_id": owned.launch_id}
    headers = {"x-netconsole-session": "a" * 32}
    source = {"device_id": "11", "address_id": "22"}
    plan = {"quick_ping_targets": [], "heartbeat_target": source, "syslog": False,
            "syslog_revision": None, "period_seconds": 3600}
    from test_v2_product_heartbeat_approval import _wait

    with catalog.open_v2_persistent_catalog(
        owned.enrollment, session_token="a" * 32, launch_id=owned.launch_id,
        runtime_admission=owned, live_static_enrollment=owned.live_static_enrollment,
    ) as app, TestClient(app) as client:
        def stop_cycle(generation):
            return client.post(base + "unattended/cycle/stop", params=scope, headers=headers,
                               json={"generation": generation})

        assert client.post(base + "runtime/local-source", params=scope, headers=headers, json=source).status_code == 200
        assert client.post(base + "unattended/start", params=scope, headers=headers, json=plan).status_code == 202
        try:
            assert entered.wait(5)
            cycle = client.get(base + "unattended/status", params=scope, headers=headers).json()["cycle"]
            generation = cycle["generation"]
            pending = stop_cycle(generation)
            assert pending.status_code == 202, pending.text
            _wait(lambda: not client.get(base + "unattended/status", params=scope, headers=headers).json()["cycle"]["active"])
            status = client.get(base + "unattended/status", params=scope, headers=headers).json()
            assert status["cycle"]["state"] == "STOPPING" and status["cycle"]["local_stop_pending"]
            assert status["aggregate_reserved_owners"] == ["heartbeat"]
            assert pending_owner and all(pair == pending_owner[0] for pair in pending_owner)
            owner, run_id = pending_owner[0]
            before_retry = len(pending_owner)

            retry_ready.set()
            with ThreadPoolExecutor(max_workers=1) as executor:
                retry = executor.submit(stop_cycle, generation)
                try:
                    assert retry_entered.wait(5), "same generation did not retry the exact Heartbeat owner"
                    assert stop_cycle(generation).status_code == 409
                finally:
                    release_retry.set()
                complete = retry.result(timeout=5)
            assert complete.status_code == 200, complete.text
            assert pending_owner[before_retry:] == [(owner, run_id)]
            status = client.get(base + "unattended/status", params=scope, headers=headers).json()
            assert status["cycle"]["state"] == "STOPPED" and not status["cycle"]["local_stop_pending"]
            assert status["cycle"]["fault"] is None
            assert status["aggregate_reserved_owners"] == []
            assert client.get(base + "heartbeat/status", params=scope, headers=headers).json()["drained"]

            entered.clear()
            successor = client.post(base + "unattended/start", params=scope, headers=headers, json=plan)
            assert successor.status_code == 202 and successor.json()["cycle"]["generation"] != generation
            assert entered.wait(5)
            successor_run = client.get(base + "heartbeat/status", params=scope, headers=headers).json()
            assert not successor_run["drained"] and successor_run["run_id"] != str(run_id)
            assert stop_cycle(generation).status_code == 409
            assert pending_owner[before_retry:] == [(owner, run_id)]
        finally:
            _wait(lambda: client.post(base + "unattended/stop", params=scope, headers=headers).status_code == 200)


def runtime_site_fixture(monkeypatch, tmp_path, enrolled, *, additive=False, writable_receipt=False, extra_devices=False, reuse=False,
                         channel_busy=False, switch_history=False, initial_syslog_config=None):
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
    if not reuse:
        full = tmp_path / "full-synthetic-site"
        full.mkdir()
        _build_integer_site(full, enrollment.site_id, include_formal_quick_ping=True,
                            include_formal_syslog=True, include_formal_heartbeat=True,
                            include_formal_ac_mesh=True, include_formal_mr_mesh=True,
                            include_formal_mr_switch_history=switch_history,
                            include_formal_mr_channel_busy=channel_busy)
        for domain in ("static", "dynamic", "tasks", "history"):
            (leaf / f"{domain}.sqlite3").write_bytes((full / f"{domain}.sqlite3").read_bytes())
        seed_runtime_heartbeat_catalog(tasks.parent)
    if extra_devices or channel_busy:
        import sqlite3
        with sqlite3.connect(tasks.parent/"static.sqlite3") as db:
            if extra_devices:
                db.execute("INSERT INTO devices(device_id,name,kind) VALUES(44,'third','switch')")
                db.execute("INSERT INTO management_addresses VALUES(24,44,'PRIMARY','192.0.2.4')")
            if channel_busy:
                db.execute("INSERT INTO devices(device_id,name,kind) VALUES(55,'synthetic MR','mr')")
                db.execute("INSERT INTO management_addresses VALUES(25,55,'BACKUP','192.0.2.55')")
    if initial_syslog_config is not None:
        assert additive and not writable_receipt
        from netconsole.application.rail_transit.v2_static_catalog_upgrade import _static_snapshot
        from netconsole.repositories.v2_integer_foundation import PersistentIntegerSite

        site = PersistentIntegerSite(enrollment.root, enrollment.site_id)
        line = site.register_organization("synthetic line", "line")
        site.register_site_profile("synthetic receiver", line)
        site.set_syslog_settings(bind_address=initial_syslog_config.address, port=initial_syslog_config.port,
                                 tcp_enabled=initial_syslog_config.tcp_enabled, udp_enabled=initial_syslog_config.udp_enabled)
        snapshot_digest = hashlib.sha256(_static_snapshot(site)).hexdigest()
        selected["static_snapshot_sha256"] = snapshot_digest
        raw_marker = json.dumps(selected, sort_keys=True, separators=(",", ":")).encode()
        (leaf / ".netconsole-v2-site-ready").write_bytes(raw_marker)
        enrollment = replace(enrollment, approved_snapshot_sha256=snapshot_digest,
                             approved_ready_marker_sha256=hashlib.sha256(raw_marker).hexdigest())
        reservation = replace(reservation, enrollment=enrollment)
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

        def rewind(self, _path):
            pass

    @contextmanager
    def pin(path):
        assert path == enrollment.root
        yield SimpleNamespace(api=Driver(), acl=SimpleNamespace(check=lambda *_a, **_k: None),
                              volume_id=enrollment.approved_root_volume_id,
                              file_id=enrollment.approved_root_file_id, canonical_root=enrollment.root)

    for module in (runtime, collector, heartbeat):
        monkeypatch.setattr(module, "pin_persistent_windows_root", pin)
    monkeypatch.setattr(runtime_hb, "_write_marker_handle", lambda path, data: path.write_bytes(data))
    monkeypatch.setattr(heartbeat, "_publish_approved_empty_pair", lambda *a, **kw: pair._publish_approved_empty_pair(*a, **kw, write_and_flush=lambda path, data: path.write_bytes(data)))
    monkeypatch.setattr(adapter, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    monkeypatch.setattr("netconsole.application.rail_transit.v2_integer_heartbeat_desktop.runtime_mode", lambda: RuntimeMode.DESKTOP)
    monkeypatch.setattr(adapter, "_pin_tools", lambda held: tmp_path / "synthetic-fping.exe")

    from netconsole.backend import (
        v2_product_local_source as source_profile,
        v2_product_runtime_resident_plan as resident_plan,
    )
    from netconsole.storage import v2_catalog_operator_receipt as controls
    monkeypatch.setattr(controls, "_BOUNDARY_NAMES", frozenset())
    control = tmp_path / "synthetic-operator-control"
    if not reuse:
        control.mkdir()
    @contextmanager
    def protected(path):
        assert path == control
        yield SimpleNamespace(api=Driver(), acl=SimpleNamespace(check=lambda *_a, **_k: None),
                              volume_id=enrollment.approved_root_volume_id, file_id="c"*32, canonical_root=control)
    monkeypatch.setattr(source_profile, "_protected_profile", protected)
    monkeypatch.setattr(resident_plan, "_protected_profile", protected)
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
    if writable_receipt:
        assert not additive, "primary writable fixture; additive uses its independent test fixture"
        from netconsole.backend import v2_persistent_catalog_writer as writer, v2_product_primary_anchor as primary_anchor
        from netconsole.repositories import v2_integer_foundation as foundation, v2_persistent_catalog as repository
        from netconsole.storage import v2_persistent_bootstrap as storage_bootstrap
        from netconsole.application.rail_transit import v2_integer_persistent_bootstrap as bootstrap
        persistent=foundation.PersistentIntegerSite(enrollment.root,enrollment.site_id)
        line=persistent.register_organization("synthetic line","line")
        persistent.register_site_profile("synthetic receiver",line)
        persistent.set_syslog_settings()
        digest=hashlib.sha256(writer._static_snapshot(persistent)).hexdigest()
        marker=enrollment.root/collector._ROOT_MARKER
        marker.write_bytes(bootstrap._marker_bytes(bootstrap.IntegerPersistentBootstrapPin(
            enrollment.approved_root_volume_id,enrollment.approved_root_file_id,enrollment.site_id,digest),state="READY"))
        receipt_path=control/"catalog-enrollment.json"
        receipt_path.write_bytes(json.dumps({"kind":"netconsole-v2-catalog-enrollment","schema":1,"site_id":enrollment.site_id,
            "state":"READY","root":str(enrollment.root),"site_schema":foundation._SCHEMA_VERSION,
            "root_volume_id":enrollment.approved_root_volume_id,"root_file_id":enrollment.approved_root_file_id,
            "static_snapshot_sha256":digest,"ready_marker_sha256":hashlib.sha256(marker.read_bytes()).hexdigest()},
            sort_keys=True,separators=(",",":")).encode())
        class Acl:
            def check(self,*_args,**_kwargs): pass
        for module in (writer,controls,repository):
            monkeypatch.setattr(module,"_Win32",Driver)
            monkeypatch.setattr(module,"_PrivateCaptureAcl",Acl)
        for module in (writer,storage_bootstrap):
            monkeypatch.setattr(module,"pin_persistent_windows_root",pin)
        for module in (writer,controls,primary_anchor):
            monkeypatch.setattr(module,"_protected_profile",protected)
        actual_parse=_CANONICAL_RECEIPT_PARSE
        def parse(raw,location,expected_site_id,expected_site_schema,**kw):
            value=json.loads(raw)
            assert value["root"]==str(enrollment.root)
            value["root"]=str(enrollment.root.anchor)+"synthetic-data-root"
            fake=json.dumps(value,sort_keys=True,separators=(",",":"),ensure_ascii=False).encode()
            return replace(actual_parse(fake,location,expected_site_id,expected_site_schema,**kw),root=enrollment.root)
        monkeypatch.setattr(controls,"_parse",parse)
        monkeypatch.setattr(writer,"_parse",parse)
        monkeypatch.setattr(writer,"_write_marker_handle",lambda path,data:path.write_bytes(data))
        monkeypatch.setattr(primary_anchor,"_write_marker_handle",lambda path,data:path.write_bytes(data))
        monkeypatch.setattr(runtime,"read_approved_catalog_receipt",controls.read_approved_catalog_receipt)
        receipt=controls.read_approved_catalog_receipt(selection.location,expected_site_id=enrollment.site_id,expected_site_schema=foundation._SCHEMA_VERSION)
    else:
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


@pytest.mark.parametrize("case", ["batch", "scheduled_owner", "stopped_activation", "second_slot_conflict"])
def test_resident_heartbeat_links_whole_native_window_before_dispatch(monkeypatch, tmp_path, enrolled, case):  # noqa: F811
    import sqlite3
    from contextlib import closing

    from netconsole.backend import v2_product_runtime_resident_plan as resident
    from netconsole.core.v2_collection_scheduler import CollectionScheduler
    from netconsole.repositories import v2_resident_probe_execution as origin

    owned, leaf, control, _, _ = runtime_site_fixture(monkeypatch, tmp_path, enrolled, extra_devices=True)
    monkeypatch.setattr(resident, "_write_marker_handle", lambda path, data: path.write_bytes(data))
    create_event, pin_event = resident._create_file, resident._pin_raw_object

    def create(control, path, held, forbidden):
        handle, _ = create_event(control, path, held, forbidden)
        return handle, "d" * 32

    def pin(control, path, held, **kwargs):
        handle, file_id = pin_event(control, path, held, **kwargs)
        return handle, "d" * 32 if path.name.startswith("unattended-resident-plan-") else file_id

    monkeypatch.setattr(resident, "_create_file", create)
    monkeypatch.setattr(resident, "_pin_raw_object", pin)
    monkeypatch.setattr(runtime_hb, "_SLOT_COUNT", 2)
    owned.register_local_source(11, 22)
    with owned.hold_site() as (site, _, __), owned.hold_local_source(site) as source:
        identity = {"source_id": source.source_id, "generation_id": source.generation_id}
    targets = ((11, 22), (44, 24))
    plan = {
        "site_id": owned.enrollment.site_id, "syslog_enabled": False, "period_seconds": 60,
        "quick_ping": [], "heartbeat": [{"device_id": d, "address_id": a} for d, a in targets], "mr_mesh_link": [],
    }
    event_scope = {"plan": plan, "syslog_revision": None, **identity}
    pending = owned.append_resident_plan_event("START_PENDING", **event_scope)
    active = owned.append_resident_plan_event("ACTIVE", prior=pending, **event_scope)
    execution = origin.ResidentProbeExecution(active, 7)
    assert owned.read_resident_plan_intent() == active

    dispatched = []

    def fping(**kwargs):
        address = kwargs["target"]
        dispatched.append(address)
        kwargs["process_observer"](_Child())
        payload = json.dumps({"resp": {"host": address, "seq": 1, "rtt": 2.25}}).encode()
        kwargs["persist_timed_output"](payload, _STAMP, kwargs["timeout_ms"])
        return iter(())

    monkeypatch.setattr(adapter, "run_fping_v5_json", fping)
    if case == "scheduled_owner":
        from netconsole.backend.v2_persistent_heartbeat import _HeartbeatProductOwner
        from test_v2_product_heartbeat_approval import _wait

        scheduler = CollectionScheduler(max_active=1)
        owner = _HeartbeatProductOwner(None, owned, scheduler)
        try:
            resident = owner.start(targets[0], resident_execution=execution)
            _wait(lambda: owner.status()["drained"])
            assert owner.status()["state"] == "COMPLETED"
            manual = owner.start(targets[0])
            _wait(lambda: owner.status()["drained"])
            assert owner.status()["state"] == "COMPLETED"
        finally:
            owner.close()
            scheduler.shutdown()
        assert manual["run_id"] != resident["run_id"]
        assert dispatched == ["127.0.0.1", "127.0.0.1"]
        with closing(sqlite3.connect(leaf / "tasks.sqlite3")) as tasks:
            rows = tasks.execute(
                "SELECT r.run_id,r.slot_number,r.round_number,r.activation_sha256,a.outcome "
                "FROM resident_probe_executions r JOIN collection_admissions a USING(task_id,session_id) "
                "ORDER BY r.slot_number",
            ).fetchall()
        assert rows == [
            (int(resident["run_id"]), sequence, 7, active.record_sha256, outcome)
            for sequence, outcome in [(1, "OBSERVED"), (2, "CANCELLED")]
        ]
        return

    if case == "batch":
        scheduler = CollectionScheduler(max_active=2)
        batch = ProductHeartbeatBatch(owned, scheduler, lambda: True)
        try:
            selected = tuple(owned.preview_target(device_id, address_id) for device_id, address_id in targets)
            result = batch.run(selected, resident_execution=execution)
        finally:
            scheduler.shutdown()
        assert not batch.busy
        assert sorted(dispatched) == ["127.0.0.1", "192.0.2.4"]
        windows = {(int(row["device_id"]), int(row["address_id"])): int(row["run_id"]) for row in result["items"]}
        assert len(set(windows.values())) == 2
        with closing(sqlite3.connect(leaf / "tasks.sqlite3")) as tasks:
            rows = tasks.execute(
                "SELECT r.device_id,r.address_id,r.run_id,r.slot_number,r.launch_id,r.activation_sequence,"
                "r.activation_sha256,r.round_number,r.source_id,r.generation_id,a.outcome "
                "FROM resident_probe_executions r JOIN collection_admissions a "
                "ON a.task_id=r.task_id AND a.session_id=r.session_id "
                "JOIN sessions s ON s.session_id=r.session_id AND s.task_id=r.task_id "
                "JOIN tasks t ON t.task_id=r.task_id AND t.parent_task_id IS NULL "
                "WHERE a.operation='HEARTBEAT' AND a.device_id=r.device_id AND a.address_id=r.address_id "
                "AND a.role=r.role ORDER BY r.device_id,r.slot_number",
            ).fetchall()
        assert rows == [
            (device_id, address_id, windows[device_id, address_id], sequence, active.launch_id, active.sequence,
             active.record_sha256, 7, active.source_id, active.generation_id, outcome)
            for device_id, address_id in targets
            for sequence, outcome in [(1, "OBSERVED"), (2, "CANCELLED")]
        ]
        manual = runtime_hb.prepare_runtime_heartbeat(owned, 11, 21)()
        manual.start()
        assert manual.stop()
        with closing(sqlite3.connect(leaf / "tasks.sqlite3")) as tasks:
            assert tasks.execute("SELECT COUNT(*) FROM resident_probe_executions").fetchone() == (4,)
        return

    factory = runtime_hb.prepare_runtime_heartbeat(owned, *targets[0])
    application = factory(resident_execution=execution)
    if case == "stopped_activation":
        owned.append_resident_plan_event("STOP_REQUESTED", prior=active, **event_scope)
        with pytest.raises(PermissionError, match="activation changed"):
            application.start()
    else:
        record = origin.record_resident_probe_admission

        def fail_after_second_slot(db, execution, admission, *, run_id, slot_number):
            record(db, execution, admission, run_id=run_id, slot_number=slot_number)
            if slot_number == 2:
                raise sqlite3.IntegrityError("fixture second slot conflict")

        monkeypatch.setattr(origin, "record_resident_probe_admission", fail_after_second_slot)
        with pytest.raises(sqlite3.IntegrityError, match="second slot conflict"):
            application.start()
    assert not dispatched and application.drained
    assert not list(control.glob("heartbeat-runtime-*-window-*.proof"))
    assert bool(list(control.glob("heartbeat-runtime-*-consumed.proof"))) is (case == "second_slot_conflict")
    with closing(sqlite3.connect(leaf / "tasks.sqlite3")) as tasks:
        for table in ("tasks", "sessions", "collection_admissions"):
            assert tasks.execute(f"SELECT COUNT(*) FROM {table}").fetchone() == (0,)
        assert not origin.resident_probe_execution_schema(tasks)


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
    entered = Event();native_exit=Event()
    class DelayedChild(_Child):
        def poll(self):return 0 if native_exit.is_set() else None
    def fping(**kwargs):
        assert kwargs["target"] == "127.0.0.1"
        kwargs["process_observer"](DelayedChild())
        kwargs["persist_timed_output"](b'{"resp":{"host":"127.0.0.1","seq":1,"rtt":12.25}}', _STAMP, kwargs["timeout_ms"])
        entered.set()
        assert kwargs["stop_event"].wait(3)
        return iter(())
    monkeypatch.setattr(adapter, "run_fping_v5_json", fping)
    # Different native devices may overlap; the other address of this device
    # must not get a second worker while the direct Heartbeat owns its slot.
    from netconsole.application.rail_transit import (
        v2_persistent_quick_ping_facts as qp_facts,
        v2_persistent_quick_ping_raw as qp_raw,
        v2_persistent_quick_ping_runner as qp_runner,
        v2_persistent_quick_ping_raw_provision as qp_provision,
        v2_persistent_quick_ping_native as qp_native,
    )
    from netconsole.backend import electron_integer_quick_ping as qp_desktop
    from test_v2_persistent_collector_lease import _RAW_TIME
    # Runtime fixture provided the exact native handles; use them for the
    # independent QP path as well, never a mocked result or a live device.
    pin=runtime.pin_persistent_windows_root
    for module in (qp_facts,qp_raw,qp_runner,qp_provision):
        monkeypatch.setattr(module,"pin_persistent_windows_root",pin)
    for module in (qp_raw,qp_provision):
        monkeypatch.setattr(module,"_write_marker_handle",lambda path,data:path.write_bytes(data))
    monkeypatch.setattr(qp_desktop,"runtime_mode",lambda: RuntimeMode.DESKTOP)
    monkeypatch.setattr(qp_native,"runtime_mode",lambda: RuntimeMode.DESKTOP)
    from datetime import datetime, timezone, timedelta
    qp_times=tuple((datetime.fromisoformat(_RAW_TIME)+timedelta(milliseconds=200*seq)).isoformat(timespec="milliseconds")
                   for seq in range(3))
    class QuickChild:
        def records(self):
            for seq in range(3):
                yield (json.dumps({"resp":{"host":"192.0.2.3","seq":seq,"size":72,"rtt":.1}})+"\n").encode(),qp_times[seq],100
            yield (json.dumps({"summary":{"host":"192.0.2.3","xmt":3,"rcv":3,"loss":0}})+"\n").encode(), "2026-12-21T00:01:01.123+08:00",100
        def request_stop(self):pass
        def finish(self):return 0
    def spawn(target,count,elapsed):
        assert target=="192.0.2.3" and count==4
        return QuickChild()
    monkeypatch.setattr(qp_native,"_spawn_desktop",spawn)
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
            native_exit.clear() if _==0 else native_exit.set()
            started=client.post(base+"/start",params=params,headers=headers,json=chosen)
            assert started.status_code == 202, started.text
            body=started.json()
            ids.append(body["run_id"])
            assert body["target"]["role"]=="BACKUP"
            assert entered.wait(3)
            entered.clear()
            budget=client.get("/api/v2/integer/ready",headers=headers).json()["collection_finite_budget"]
            assert budget["dispatched_slots"]==1
            quick="/api/v2/integer/quick-ping/start"
            blocked=client.post(quick,params=params,headers=headers,json={"device_id":"11","address_id":"21"})
            assert blocked.status_code in (409,503) and "ALREADY_ACTIVE" in blocked.text,blocked.text
            other=client.post(quick,params=params,headers=headers,json={"device_id":"33","address_id":"23"})
            assert other.status_code==200,other.text
            assert other.json()["facts"]==3
            assert client.get(base+"/status",params=params,headers=headers).json()["state"]=="RUNNING"
            assert client.post(base+"/start",params=params,headers=headers,json=chosen).status_code==409
            # Stop the exact current address window from the mature Tasks
            # scope, not an individual sample/aggregate owner. Old run IDs
            # cannot stop a replacement window.
            snap=client.get("/api/v2/integer/unattended/tasks",params=params,headers=headers).json()
            run=next(run for run in snap["other_runs"] if run["owner"]=="heartbeat")
            assert run["individual_stop_available"] and run["target"]=={"address":"127.0.0.1","role":"BACKUP"}
            path=f"/api/v2/integer/unattended/heartbeat-runs/{body['run_id']}/stop"
            assert client.post(path.replace(str(body["run_id"])+"/stop","999999/stop"),params=params,headers=headers).status_code==403
            if len(ids)==2:
                assert client.post(f"/api/v2/integer/unattended/heartbeat-runs/{ids[0]}/stop",params=params,headers=headers).status_code==403
            assert client.get(base+"/status",params=params,headers=headers).json()["drained"] is False
            stopped=client.post(path,params=params,headers=headers)
            if len(ids)==1:
                assert stopped.status_code==202 and stopped.json()["drain"]=="DRAIN_PENDING"
                assert not owned.collector_guard_drained
                from time import monotonic,sleep
                deadline=monotonic()+3
                while monotonic()<deadline:
                    budget=client.get("/api/v2/integer/ready",headers=headers).json()["collection_finite_budget"]
                    if budget["parked_native_slots"]==1:break
                    sleep(.02)
                assert budget["parked_native_slots"]==1
                blocked=client.post(quick,params=params,headers=headers,json={"device_id":"11","address_id":"21"})
                assert blocked.status_code==503 and "DRAIN_UNCONFIRMED" in blocked.text,blocked.text
                assert client.post(base+"/start",params=params,headers=headers,json=chosen).status_code==409
                native_exit.set()
                stopped=client.post(path,params=params,headers=headers)
            assert stopped.status_code==200, stopped.text
            assert stopped.json()["drain"]=="DRAINED"
            assert client.get("/api/v2/integer/unattended/status",params=params,headers=headers).json()["state"]=="OPEN"
            facts=client.get(base+"/facts",params=params,headers=headers).json()
            assert facts["count"]==1 and facts["facts"][0]["address_id"]==22
            tasks = client.get("/api/v2/integer/unattended/tasks",params=params,headers=headers).json()
            row = next(row for row in tasks["other_runs"] if row["owner"]=="heartbeat")
            assert row["run_id"]==ids[-1] and row["tasks_binding"]=="READ"
            assert any(task["outcome"]=="OBSERVED" and task["fact_count"]==1 for task in row["tasks"])
        assert ids[1]>ids[0]
        export = "/api/v2/integer/unattended/history/export"
        selection = {"site_id":params["site_id"],"requested_launch_id":launch,"operation":"HEARTBEAT",
                     "from_at":"2026-01-01T04:00:00.000Z","before_at":"2026-01-01T04:00:01.000Z","role":"BACKUP",**chosen}
        assert client.get(export,params=selection).status_code == 401
        assert client.get(export,params=selection|{"site_id":"999"},headers=headers).status_code==409
        assert client.get(export,params=selection|{"address_id":"23"},headers=headers).status_code==403
        missing_role = {key: value for key, value in selection.items() if key != "role"}
        denied = client.get(export, params=missing_role, headers=headers)
        assert denied.status_code == 400 and "content-disposition" not in denied.headers
        denied = client.get(export, params=selection | {"role": "PRIMARY"}, headers=headers)
        assert denied.status_code == 409 and "content-disposition" not in denied.headers
        assert "所选管理地址角色已变化" in denied.text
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
    # A fresh catalog launch has no current-run memory but preserves the real
    # Tasks rows for both previously executed Heartbeat and Quick Ping owners.
    restarted = runtime.ProductRuntimeAdmission(owned._selection, owned._receipt, "b"*32)
    with catalog.open_v2_persistent_catalog(enrollment, session_token=token, launch_id=restarted.launch_id,
            runtime_admission=restarted, live_static_enrollment=restarted.live_static_enrollment) as app, TestClient(app) as client:
        query = {"site_id":str(enrollment.site_id), "requested_launch_id":restarted.launch_id}
        path = "/api/v2/integer/tasks/history"
        assert client.get(path,params=query).status_code == 401
        assert client.get(path,params=query|{"requested_launch_id":launch},headers=headers).status_code == 409
        assert client.get(path,params=query|{"limit":101},headers=headers).status_code == 409
        assert client.get("/api/v2/integer/unattended/tasks",params={"site_id":query["site_id"],"launch_id":restarted.launch_id},headers=headers).json()["other_runs"] == []
        result=client.get(path,params=query|{"limit":1},headers=headers)
        assert result.status_code==200,result.text
        rows=[]
        while True:
            page=result.json()
            rows.extend(page["items"])
            if page["next_cursor"] is None:break
            result=client.get(path,params=query|{"limit":1,"before_session_id":page["next_cursor"]},headers=headers)
            assert result.status_code==200,result.text
        assert len(rows)>=4 and len({r["session_id"] for r in rows})==len(rows),rows
        hb=[r for r in rows if r["operation"]=="HEARTBEAT"]
        qp=[r for r in rows if r["operation"]=="QUICK_PING"]
        assert len(hb)>=2 and len(qp)==2
        assert len([r for r in hb if r["outcome"]=="OBSERVED" and r["fact_count"]==1])==2
        assert all(r["current_address"]=="127.0.0.1" for r in hb)
        # Select actual persisted device identity, not the displayed IP/name.
        device_filter=query|{"device_id":str(hb[0]["device_id"])}
        result=client.get(path,params=device_filter,headers=headers)
        assert result.status_code==200,result.text
        assert {r["task_id"] for r in result.json()["items"]}=={r["task_id"] for r in rows if r["device_id"]==hb[0]["device_id"]}
        exact_filter=device_filter|{"address_id":str(hb[0]["address_id"]),"role":"BACKUP"}
        result=client.get(path,params=exact_filter,headers=headers)
        assert result.status_code==200,result.text
        assert {r["task_id"] for r in result.json()["items"]}=={r["task_id"] for r in hb}
        assert client.get(path,params=exact_filter|{"role":"PRIMARY"},headers=headers).json()["items"]==[]
        assert client.get(path,params=device_filter|{"address_id":"22"},headers=headers).status_code==409
        assert client.get(path,params=query|{"device_id":"01"},headers=headers).status_code==409
        assert client.get(path,params=query|{"address_id":"22","role":"BACKUP"},headers=headers).status_code==409
        assert client.get(path,params=exact_filter|{"requested_launch_id":launch},headers=headers).status_code==409
        # Reading Raw after true new launch must not depend on a mounted owner.
        from hashlib import sha256
        from netconsole.repositories.v2_persistent_collection_tasks import read_collection_history_task
        exact=next(r for r in hb if r["outcome"]=="OBSERVED")
        assert exact["raw_receipt_sha256"] and all(r["raw_receipt_sha256"] is None for r in qp)
        rawpath=f"{path}/{exact['task_id']}/raw"
        rawquery=query|{"session_id":str(exact["session_id"]),"receipt_sha256":exact["raw_receipt_sha256"]}
        raw=client.get(rawpath,params=rawquery,headers=headers)
        assert raw.status_code==200,raw.text
        assert raw.headers["content-type"]=="application/octet-stream"
        assert raw.headers["x-netconsole-raw-receipt-sha256"]==exact["raw_receipt_sha256"]
        assert raw.headers["x-netconsole-raw-payload-sha256"]==sha256(raw.content).hexdigest()
        with restarted.hold_site() as (site,_,__):
            indexed=read_collection_history_task(site,int(exact["task_id"]))
        raw_file=leaf/"raw"/indexed.raw_locator
        original=raw_file.read_bytes()
        assert raw.content==original
        assert client.get(rawpath,params=rawquery).status_code==401
        for changed in ({"session_id":str(int(exact["session_id"])+1)},{"receipt_sha256":"d"*64},{"requested_launch_id":launch},{"site_id":str(int(query["site_id"])+1)}):
            assert client.get(rawpath,params=rawquery|changed,headers=headers).status_code==409
        assert client.get(rawpath,params=rawquery|{"extra":"1"},headers=headers).status_code==400
        try:
            raw_file.write_bytes(original+b"tamper")
            assert client.get(rawpath,params=rawquery,headers=headers).status_code==409
        finally:
            raw_file.write_bytes(original)

        assert all(r["state"]=="COMPLETED" and r["fact_count"]==3 and
                   r["quick_ping_fact_evidence"]=="COMMITTED_HISTORY" and r["first_probe_received_at"]==_RAW_TIME
                   and r["quick_ping_capture_launch_id"]==launch and r["quick_ping_source_id"]>0
                   and r["quick_ping_generation_id"]>0
                   and r["last_probe_received_at"]==qp_times[-1] and r["admitted_at_ns"] is None
                   and r["completed_at_ns"] is None for r in qp),qp
        filtered=client.get(path,params=query|{"operation":"QUICK_PING","state":"COMPLETED"},headers=headers).json()
        assert set(r["task_id"] for r in filtered["items"])==set(r["task_id"] for r in qp)
        # The actual QP probe clock is from the native test records, unlike
        # admission/completion clocks written by the Tasks owner.
        stamp=datetime.fromisoformat(_RAW_TIME)
        start=stamp.astimezone(timezone.utc).isoformat(timespec="milliseconds")
        end=(stamp+timedelta(milliseconds=1)).astimezone(timezone.utc).isoformat(timespec="milliseconds")
        selection=query|{"operation":"QUICK_PING","time_kind":"QUICK_PING_PROBE","from_at":start,"before_at":end}
        result=client.get(path,params=selection,headers=headers)
        assert result.status_code==200,result.text
        assert len(result.json()["items"])==2 and result.json()["unknown_time_count"]==0
        excluded=client.get(path,params=selection|{"time_kind":"ADMITTED"},headers=headers).json()
        assert excluded["items"]==[] and excluded["unknown_time_count"]==2
        previous=(stamp-timedelta(milliseconds=1)).astimezone(timezone.utc).isoformat(timespec="milliseconds")
        assert client.get(path,params=selection|{"from_at":previous,"before_at":start},headers=headers).json()["items"]==[]
        gap_start=(stamp+timedelta(milliseconds=1)).astimezone(timezone.utc).isoformat(timespec="milliseconds")
        gap_end=(stamp+timedelta(milliseconds=199)).astimezone(timezone.utc).isoformat(timespec="milliseconds")
        gap=client.get(path,params=selection|{"from_at":gap_start,"before_at":gap_end},headers=headers).json()
        assert gap["items"]==[] and gap["unknown_time_count"]==0 # No probe within first/last interval gap.
        following=datetime.fromisoformat(qp_times[1]).astimezone(timezone.utc)
        middle=client.get(path,params=selection|{"from_at":following.isoformat(timespec="milliseconds"),
                                                "before_at":(following+timedelta(milliseconds=1)).isoformat(timespec="milliseconds")},
                          headers=headers).json()
        assert len(middle["items"])==2

        assert client.get(path,params=selection|{"from_at":start,"before_at":start},headers=headers).status_code==409
        assert client.get(path,params=selection|{"from_at":"2026-12-21T00:01:00"},headers=headers).status_code==409
        # Session-key pagination advances even when the bounded page contains
        # no matching operation or selected timestamp.
        first=client.get(path,params=selection|{"limit":1},headers=headers).json()
        assert first["next_cursor"] is not None
        collected=list(first["items"]);cursor=first["next_cursor"]
        while cursor is not None:
            page=client.get(path,params=selection|{"limit":1,"before_session_id":cursor},headers=headers).json()
            collected.extend(page["items"])
            cursor=page["next_cursor"]
        assert {r["session_id"] for r in collected}=={r["session_id"] for r in qp}
        # One known task admission timestamp belongs to a different clock.
        known=next(r for r in hb if r["admitted_at_ns"] is not None)
        instant=datetime(1970,1,1,tzinfo=timezone.utc)+timedelta(milliseconds=int(known["admitted_at_ns"])//1_000_000)
        lower=instant.isoformat(timespec="milliseconds")
        upper=(instant+timedelta(milliseconds=1)).isoformat(timespec="milliseconds")
        admitted=client.get(path,params=query|{"operation":"HEARTBEAT","time_kind":"ADMITTED","from_at":lower,"before_at":upper},
                            headers=headers).json()
        assert known["session_id"] in {r["session_id"] for r in admitted["items"]}
        finished=next(r for r in hb if r["completed_at_ns"] is not None)
        instant=datetime(1970,1,1,tzinfo=timezone.utc)+timedelta(milliseconds=int(finished["completed_at_ns"])//1_000_000)
        completed=client.get(path,params=query|{"operation":"HEARTBEAT","time_kind":"COMPLETED",
                        "from_at":instant.isoformat(timespec="milliseconds"),
                        "before_at":(instant+timedelta(milliseconds=1)).isoformat(timespec="milliseconds")},headers=headers).json()
        assert finished["session_id"] in {r["session_id"] for r in completed["items"]}

        # Fault injection only in this fixture: one committed session loses a
        # probe fact. The page must not report a guessed count/time and must
        # preserve the independent valid session.
        import sqlite3
        with sqlite3.connect(leaf/"history.sqlite3") as db:
            damaged = db.execute("SELECT * FROM quick_ping_facts WHERE session_id=? AND probe_sequence=0",
                                 (qp[0]["session_id"],)).fetchone()
            db.execute("DELETE FROM quick_ping_facts WHERE session_id=? AND probe_sequence=0",
                       (qp[0]["session_id"],))
        try:
            page=client.get(path,params=query|{"operation":"QUICK_PING"},headers=headers)
            assert page.status_code==200,page.text
            by_session={r["session_id"]:r for r in page.json()["items"]}
            missing=by_session[qp[0]["session_id"]]
            assert missing["quick_ping_fact_evidence"]=="UNAVAILABLE" and missing["fact_count"] is None
            assert missing["first_probe_received_at"] is None and missing["last_probe_received_at"] is None
            assert by_session[qp[1]["session_id"]]["fact_count"]==3
            timed=client.get(path,params=selection,headers=headers).json()
            assert timed["unknown_time_count"]==1 and [r["session_id"] for r in timed["items"]]==[qp[1]["session_id"]]
        finally:
            with sqlite3.connect(leaf/"history.sqlite3") as db:
                db.execute("INSERT INTO quick_ping_facts VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",damaged)
    assert_runtime_heartbeat_counts(leaf)
    assert len(list(control.glob("heartbeat-runtime-site-*-run-*-slot-*.proof")))==2
    assert len(list((leaf/"raw"/"heartbeat").glob("run-*/1.raw")))==2
    if additive:
        assert {path.name: path.read_bytes() for path in primary.glob("*.sqlite3")} == primary_before


@pytest.mark.parametrize("additive", [False, True])
def test_heartbeat_machine_return_reconciles_native_capture_and_host_ids(monkeypatch,tmp_path,enrolled,additive):
    from contextlib import ExitStack
    from netconsole.application.rail_transit import v2_machine_transfer as transfer
    from netconsole.repositories.v2_integer_foundation import PersistentIntegerSite
    from netconsole.repositories.v2_persistent_collection_tasks import read_collection_raw_evidence
    from netconsole.repositories.v2_persistent_heartbeat_facts import read_committed_heartbeat_fact
    from netconsole.backend.v2_persistent_vehicle_history import _read_fact as read_vehicle_fact
    from netconsole.core.v2_history_index_scope import history_utc_millis

    owned,leaf,control,_,_ = runtime_site_fixture(monkeypatch,tmp_path,enrolled,additive=additive)
    enrollment,launch=owned.enrollment,owned.launch_id
    token="a"*32
    headers={"x-netconsole-session":token}
    params={"site_id":str(enrollment.site_id),"launch_id":launch}
    chosen={"device_id":"11","address_id":"22"}
    entered=Event()
    payload=b'{"timeout":{"host":"127.0.0.1","seq":1}}'
    def fping(**kwargs):
        kwargs["process_observer"](_Child())
        kwargs["persist_timed_output"](payload,_STAMP,kwargs["timeout_ms"])
        entered.set()
        assert kwargs["stop_event"].wait(3)
        return iter(())
    monkeypatch.setattr(adapter,"run_fping_v5_json",fping)
    with catalog.open_v2_persistent_catalog(enrollment,session_token=token,launch_id=launch,
            runtime_admission=owned,live_static_enrollment=owned.live_static_enrollment) as app, TestClient(app) as client:
        assert client.post("/api/v2/integer/runtime/local-source",params=params,headers=headers,json=chosen).status_code==200
        assert client.post("/api/v2/integer/heartbeat/start",params=params,headers=headers,json=chosen).status_code==202
        assert entered.wait(3)
        assert client.post("/api/v2/integer/heartbeat/stop",params=params,headers=headers).status_code==200
    target=owned.resolve_target(11,22)
    operation=frozenset({"HEARTBEAT"})
    with owned.hold_site() as (sender,root,held):
        def read_native(item):
            with ExitStack() as opened:
                raw_path=leaf/"raw"/item.raw_locator
                raw,raw_id=pair._pin_raw_object(root,raw_path,opened)
                receipt,receipt_id=pair._pin_raw_object(root,raw_path.with_suffix(".receipt"),opened)
                assert (raw_id,receipt_id)==(item.raw_file_id,item.receipt_file_id)
                return root.api.read_snapshot(raw,root.api.snapshot_length(raw,4096)),root.api.read_snapshot(receipt,root.api.snapshot_length(receipt,4096))
        values=transfer.capture_machine_return_facts(sender,source_id=target.source_id,generation_id=target.generation_id,
                                    exported_task_ids=[],read_raw_pair=read_native,operations=operation)
        facts,raw,selected=values
        assert len(facts)==len(raw)==len(selected)==1
        assert facts[0]["items"][0]["outcome"]=="NO_REPLY" and facts[0]["items"][0]["rtt_ms"] is None
        local_slot = SimpleNamespace(collection_id=facts[0]["remote_session_id"], sequence=1, source_id=target.source_id,
                                     generation_id=target.generation_id, device_id=11, address_id=22,
                                     role="BACKUP", received_utc=history_utc_millis(_STAMP))
        local_fact = read_vehicle_fact(sender, root, held, local_slot, kind="HEARTBEAT")
        assert local_fact["origin"] == "NATIVE_CAPTURE" and local_fact["outcome"] == "NO_REPLY"
        assert transfer.capture_machine_return_facts(sender,source_id=target.source_id,generation_id=target.generation_id,
                                                    exported_task_ids=selected,read_raw_pair=read_native,operations=operation)==([],{},set())
    receiver_root=tmp_path/"host"
    receiver_root.mkdir()
    receiver=PersistentIntegerSite(receiver_root,enrollment.site_id)
    receiver.directory.mkdir()
    _build_integer_site(receiver.directory,enrollment.site_id,include_formal_heartbeat=True)
    host_source=receiver.register_source("sender")
    assert host_source==target.source_id
    assert receiver.enroll_source_generation(host_source)==target.generation_id
    receiver.save_device("host-owned",kind="switch")
    resources=[{"op":"upsert","local_id":11,"expected_revision":0,"name":"sender-device","kind":"switch",
                "org_id":None,"primary_address":"192.0.2.1","backup_address":"127.0.0.1","controller_local_id":None,"ports":[]}]
    pack=tmp_path/"heartbeat-return.zip"
    report=transfer.export_machine_return(pack,site_id=enrollment.site_id,source_id=target.source_id,
              generation_id=target.generation_id,base_revision=0,revision=1,resources=resources,facts=facts,raw=raw)
    with pytest.raises(PermissionError):
        transfer.import_machine_return(receiver,pack,source_id=target.source_id,generation_id=target.generation_id)
    if additive:
        finished=transfer.finish_collection_task
        def interrupt_after_terminal(*args,**kwargs):
            finished(*args,**kwargs)
            raise OSError("simulated interrupted after complete commit")
        monkeypatch.setattr(transfer,"finish_collection_task",interrupt_after_terminal)
        with pytest.raises(OSError,match="complete commit"):
            transfer.import_machine_return(receiver,pack,source_id=target.source_id,generation_id=target.generation_id,allowed_operations=operation)
        monkeypatch.setattr(transfer,"finish_collection_task",finished)
    result=transfer.import_machine_return(receiver,pack,source_id=target.source_id,generation_id=target.generation_id,allowed_operations=operation)
    assert result.imported and result.package_id==report.package_id
    mapped=dict(result.device_bindings)[11]
    assert mapped!=11
    host=_ReadOnlySite(receiver.directory,enrollment.site_id,Event())
    bound,body,receipt=read_collection_raw_evidence(host,result.task_bindings[0][1])
    assert body==payload and json.loads(receipt)["source_receipt"]==facts[0]["source_receipt"]
    row=read_committed_heartbeat_fact(host,run_id=bound.session_id,sequence=1,source_id=target.source_id,
              generation_id=target.generation_id,device_id=mapped,address_id=bound.address_id,role="BACKUP",
              received_utc=history_utc_millis(_STAMP))
    assert row[11]=="NO_REPLY" and row[12] is None and row[-1]==hashlib.sha256(receipt).hexdigest()
    # The receiving machine holds its own Raw/domain pins. The independently
    # emulated driver only supplies native file handles; content is real disk.
    from netconsole.application.rail_transit.v2_persistent_history_index import read_enrolled_heartbeat_fact
    receiver_pin=SimpleNamespace(api=root.api,acl=root.acl,volume_id=root.volume_id,file_id="e"*32)
    def replay():
        with ExitStack() as held:
            return read_enrolled_heartbeat_fact(host,receiver_pin,held,run_id=bound.session_id,sequence=1,
                source_id=target.source_id,generation_id=target.generation_id,device_id=mapped,address_id=bound.address_id,
                role="BACKUP",received_utc=history_utc_millis(_STAMP),include_origin=True)
    assert replay()==(row,"MACHINE_RETURN")
    vehicle_slot = SimpleNamespace(collection_id=bound.session_id, sequence=1, source_id=target.source_id,
                                   generation_id=target.generation_id, device_id=mapped, address_id=bound.address_id,
                                   role="BACKUP", received_utc=history_utc_millis(_STAMP))

    def vehicle_fact(**changes):
        with ExitStack() as held:
            item = SimpleNamespace(**(vars(vehicle_slot) | changes))
            return read_vehicle_fact(host, receiver_pin, held, item, kind="HEARTBEAT")

    assert vehicle_fact() == {
        "kind": "HEARTBEAT", "outcome": "NO_REPLY", "rtt_ms": None, "origin": "MACHINE_RETURN",
        "receipt_sha256": row[-1], "task_id": bound.task_id, "run_id": bound.session_id, "sequence": 1,
    }
    with pytest.raises(PermissionError, match="identity differs"):
        vehicle_fact(generation_id=target.generation_id + 1)
    imported_raw=receiver.directory/"raw"/bound.raw_locator
    imported_raw.write_bytes(payload+b"x")
    try:
        with pytest.raises(ValueError,match="wrapper differs"):
            replay()
        with pytest.raises(ValueError, match="wrapper differs"):
            vehicle_fact()
    finally:
        imported_raw.write_bytes(payload)
    assert replay()==(row,"MACHINE_RETURN")
    second=transfer.import_machine_return(receiver,pack,source_id=target.source_id,generation_id=target.generation_id,allowed_operations=operation)
    assert not second.imported and second.task_bindings==result.task_bindings
    bad=[{**facts[0],"items":[{**facts[0]["items"][0],"outcome":"REPLY","rtt_ms":0.1}]}]
    with pytest.raises(ValueError,match="Facts differ"):
        transfer.export_machine_return(tmp_path/"bad-heartbeat.zip",site_id=enrollment.site_id,source_id=target.source_id,
           generation_id=target.generation_id,base_revision=1,revision=2,resources=[],facts=bad,raw=raw)


def test_heartbeat_duplicate_import_recovers_missing_facts(monkeypatch,tmp_path,enrolled):
    from contextlib import ExitStack, closing
    import json
    import os
    import subprocess
    import sys
    from pathlib import Path
    from netconsole.application.rail_transit import v2_machine_transfer as transfer
    from netconsole.repositories.v2_integer_foundation import PersistentIntegerSite
    from netconsole.repositories.v2_persistent_collection_tasks import read_collection_raw_evidence, read_collection_task

    owned, leaf, _control, _, _ = runtime_site_fixture(monkeypatch, tmp_path, enrolled)
    enrollment, launch = owned.enrollment, owned.launch_id
    token = "a" * 32
    headers = {"x-netconsole-session": token}
    params = {"site_id": str(enrollment.site_id), "launch_id": launch}
    chosen = {"device_id": "11", "address_id": "22"}
    entered = Event()
    payload = b'{"timeout":{"host":"127.0.0.1","seq":1}}'

    def fping(**kwargs):
        kwargs["process_observer"](_Child())
        kwargs["persist_timed_output"](
            payload, _STAMP, kwargs["timeout_ms"],
        )
        entered.set()
        assert kwargs["stop_event"].wait(3)
        return iter(())

    monkeypatch.setattr(adapter, "run_fping_v5_json", fping)
    with catalog.open_v2_persistent_catalog(
        enrollment,
        session_token=token,
        launch_id=launch,
        runtime_admission=owned,
        live_static_enrollment=owned.live_static_enrollment,
    ) as app, TestClient(app) as client:
        assert client.post(
            "/api/v2/integer/runtime/local-source", params=params, headers=headers, json=chosen,
        ).status_code == 200
        assert client.post(
            "/api/v2/integer/heartbeat/start", params=params, headers=headers, json=chosen,
        ).status_code == 202
        assert entered.wait(3)
        assert client.post(
            "/api/v2/integer/heartbeat/stop", params=params, headers=headers,
        ).status_code == 200

    target = owned.resolve_target(11, 22)
    with owned.hold_site() as (sender, root, _held):
        def read_native(item):
            with ExitStack() as opened:
                raw_path = leaf / "raw" / item.raw_locator
                raw_handle, raw_id = pair._pin_raw_object(root, raw_path, opened)
                receipt_handle, receipt_id = pair._pin_raw_object(
                    root, raw_path.with_suffix(".receipt"), opened,
                )
                assert (raw_id, receipt_id) == (item.raw_file_id, item.receipt_file_id)
                return (
                    root.api.read_snapshot(raw_handle, root.api.snapshot_length(raw_handle, 4096)),
                    root.api.read_snapshot(receipt_handle, root.api.snapshot_length(receipt_handle, 4096)),
                )

        facts, raw_payloads, selected = transfer.capture_machine_return_facts(
            sender,
            source_id=target.source_id,
            generation_id=target.generation_id,
            exported_task_ids=[],
            read_raw_pair=read_native,
            operations=frozenset({"HEARTBEAT"}),
        )
    assert len(facts) == len(raw_payloads) == len(selected) == 1

    receiver_root = tmp_path / "heartbeat-host"
    receiver_root.mkdir()
    receiver = PersistentIntegerSite(receiver_root, enrollment.site_id)
    receiver.directory.mkdir()
    _build_integer_site(receiver.directory, receiver.site_id, include_formal_heartbeat=True)
    host_source = receiver.register_source("sender")
    assert host_source == target.source_id
    assert receiver.enroll_source_generation(host_source) == target.generation_id
    receiver.save_device("host-owned", kind="switch")
    resources = [{
        "op": "upsert", "local_id": 11, "expected_revision": 0, "name": "sender-device",
        "kind": "switch", "org_id": None, "primary_address": "192.0.2.1",
        "backup_address": "127.0.0.1", "controller_local_id": None, "ports": [],
    }]
    package = tmp_path / "heartbeat-return-missing-facts.zip"
    transfer.export_machine_return(
        package,
        site_id=enrollment.site_id,
        source_id=target.source_id,
        generation_id=target.generation_id,
        base_revision=0,
        revision=1,
        resources=resources,
        facts=facts,
        raw=raw_payloads,
    )
    operation = frozenset({"HEARTBEAT"})
    imported = transfer.import_machine_return(
        receiver,
        package,
        source_id=target.source_id,
        generation_id=target.generation_id,
        allowed_operations=operation,
    )
    assert imported.imported

    view = _ReadOnlySite(receiver.directory, receiver.site_id, Event())
    task_id = imported.task_bindings[0][1]
    task_before = read_collection_task(view, task_id)
    bound, body, receipt = read_collection_raw_evidence(view, task_id)
    with closing(receiver._open("history", writable=True)) as db:
        expected = db.execute(
            "SELECT * FROM heartbeat_facts WHERE run_id=? AND sequence=1", (bound.session_id,),
        ).fetchone()
        assert expected is not None
        db.execute("DELETE FROM heartbeat_facts WHERE run_id=?", (bound.session_id,))
        db.commit()

    repo_root = Path(__file__).resolve().parents[1]
    child_code = """
import json
import sys
from pathlib import Path
from netconsole.application.rail_transit.v2_machine_transfer import import_machine_return
from netconsole.repositories.v2_integer_foundation import PersistentIntegerSite
site = PersistentIntegerSite(Path(sys.argv[1]), int(sys.argv[2]))
result = import_machine_return(site, Path(sys.argv[5]), source_id=int(sys.argv[3]),
                               generation_id=int(sys.argv[4]), allowed_operations=frozenset({"HEARTBEAT"}))
print(json.dumps({"imported": result.imported, "task_bindings": result.task_bindings}))
"""
    env = os.environ.copy()
    env["PYTHONPATH"] = os.pathsep.join(
        str(path) for path in (repo_root / "src", repo_root / "tests", env.get("PYTHONPATH", "")) if path
    )
    env["NETCONSOLE_RUNTIME_MODE"] = "test"
    env["NETCONSOLE_ALLOW_PRODUCTION_WRITE"] = "0"
    env.pop("NETCONSOLE_DEV_REAL_DATA", None)
    child = subprocess.run(
        [sys.executable, "-c", child_code, str(receiver.directory.parent), str(receiver.site_id),
         str(target.source_id), str(target.generation_id), str(package)],
        cwd=repo_root, env=env, capture_output=True, text=True, encoding="utf-8", timeout=30, check=True,
    )
    duplicate = json.loads(child.stdout)
    assert not duplicate["imported"]
    assert duplicate["task_bindings"] == [list(pair) for pair in imported.task_bindings]
    with closing(receiver._open("history")) as db:
        assert db.execute(
            "SELECT * FROM heartbeat_facts WHERE run_id=? AND sequence=1", (bound.session_id,),
        ).fetchone() == expected
    assert read_collection_task(view, task_id) == task_before
    assert read_collection_raw_evidence(view, task_id)[1:] == (body, receipt)

    with closing(receiver._open("history", writable=True)) as db:
        db.execute(
            "UPDATE heartbeat_facts SET timeout_ms=timeout_ms+1 WHERE run_id=? AND sequence=1",
            (bound.session_id,),
        )
        db.commit()
    with pytest.raises(ValueError, match="Heartbeat.*differs"):
        transfer.import_machine_return(
            receiver,
            package,
            source_id=target.source_id,
            generation_id=target.generation_id,
            allowed_operations=operation,
        )


def test_private_runtime_heartbeat_transfer_selected_peer_roundtrip(monkeypatch,tmp_path,enrolled):
    from io import StringIO
    from netconsole.backend import v2_persistent_catalog_child as child
    from netconsole.storage import v2_persistent_bootstrap as storage
    from netconsole.repositories.v2_integer_foundation import PersistentIntegerSite
    from netconsole.core.v2_integer_identity import SourceDeviceKey
    from netconsole.repositories.v2_persistent_history_index import read_history_index
    from netconsole.core.v2_history_index_scope import HistoryIndexSelection,history_utc_millis
    from netconsole.application.rail_transit.v2_persistent_history_index import read_enrolled_heartbeat_fact

    sender,leaf,control,pin,_=runtime_site_fixture(monkeypatch,tmp_path,enrolled)
    monkeypatch.setattr(storage,"pin_persistent_windows_root",pin)
    source_site=sender.enrollment.site_id
    sender.register_local_source(11,22)
    entered=Event()
    def fping(**kwargs):
        kwargs["process_observer"](_Child())
        kwargs["persist_timed_output"](b'{"resp":{"host":"127.0.0.1","seq":1,"rtt":9.5}}',_STAMP,kwargs["timeout_ms"])
        entered.set()
        assert kwargs["stop_event"].wait(3)
        return iter(())
    monkeypatch.setattr(adapter,"run_fping_v5_json",fping)
    token="a"*32
    headers={"x-netconsole-session":token}
    params={"site_id":str(source_site),"launch_id":sender.launch_id}
    chosen={"device_id":"11","address_id":"22"}
    directory=tmp_path/"approved-exchange"
    directory.mkdir()
    with pin(sender.enrollment.root) as pin_root:
        destination=SimpleNamespace(canonical_root=directory,api=pin_root.api,acl=pin_root.acl,
                                    volume_id=pin_root.volume_id,file_id="e"*32)
    def action(owner,kind,name,**extra):
        msg={"command":kind,"request_id":"2"*32,"site_id":owner.enrollment.site_id,
             "launch_id":owner.launch_id,"filename":name,**extra}
        out=StringIO()
        assert child._runtime_collection_transfer_command(msg,runtime=owner,destination=destination,
                site_id=owner.enrollment.site_id,launch_id=owner.launch_id,running=lambda:True,output=out)
        return json.loads(out.getvalue())["status"]
    with catalog.open_v2_persistent_catalog(sender.enrollment,session_token=token,launch_id=sender.launch_id,
                     runtime_admission=sender,live_static_enrollment=sender.live_static_enrollment) as app,TestClient(app) as client:
        assert client.post("/api/v2/integer/heartbeat/start",params=params,headers=headers,json=chosen).status_code==202
        assert entered.wait(3)
        assert action(sender,"export-heartbeat-transfer","during.zip")=="failed"
        assert client.post("/api/v2/integer/heartbeat/stop",params=params,headers=headers).status_code==200
        assert action(sender,"export-heartbeat-transfer","bad.zip",source_id=1)=="failed"
        write_state=child._write_machine_export_state
        def fail_state(*_args,**_kwargs):
            raise OSError("simulated loss after package publish")
        monkeypatch.setattr(child,"_write_machine_export_state",fail_state)
        assert action(sender,"export-heartbeat-transfer","first.zip")=="unconfirmed"
        assert (directory/"first.zip").exists() and (directory/"machine-transfer-export-pending.json").exists()
        monkeypatch.setattr(child,"_write_machine_export_state",write_state)
        assert action(sender,"export-heartbeat-transfer","recovery.zip")=="recovered"
        assert not (directory/"recovery.zip").exists()
        assert action(sender,"export-heartbeat-transfer","repeat.zip")=="unchanged"
        assert action(sender,"import-heartbeat-transfer","first.zip")=="failed"
        entered.clear()
        assert client.post("/api/v2/integer/heartbeat/start",params=params,headers=headers,json=chosen).status_code==202
        assert entered.wait(3)
        assert client.post("/api/v2/integer/heartbeat/stop",params=params,headers=headers).status_code==200
        assert action(sender,"export-heartbeat-transfer","second.zip")=="saved"
    assert not (directory/"during.zip").exists() and not (directory/"repeat.zip").exists()
    # Independently enrolled host includes the source peer plus a different
    # local collector source. Existing Static bindings prevent duplicate IDs.
    host_tmp=tmp_path/"host"
    host_tmp.mkdir()
    from test_v2_persistent_collector_lease import enrolled as enrolled_fixture
    host_enrolled=enrolled_fixture.__wrapped__(monkeypatch,host_tmp)
    host,host_leaf,host_control,host_pin,_=runtime_site_fixture(monkeypatch,host_tmp,host_enrolled,writable_receipt=True)
    monkeypatch.setattr(storage,"pin_persistent_windows_root",host_pin)
    host_site=PersistentIntegerSite(host.enrollment.root,host.enrollment.site_id)
    peer=host_site.register_source("sender")
    generation=host_site.enroll_source_generation(peer)
    host_site.bind_source_device(SourceDeviceKey(peer,generation,11),11)
    host_site.bind_source_device(SourceDeviceKey(peer,generation,33),33)
    host.register_local_source(11,21)
    local=host.resolve_target(11,21)
    assert local.source_id!=peer
    assert action(host,"import-heartbeat-transfer","second.zip")=="failed"  # missing base
    from netconsole.application.rail_transit import v2_machine_transfer as transfer
    pending=host_site.directory/"raw"/"machine-transfer"/"import-pending.json"
    original_write=transfer._write_raw
    monkeypatch.setattr(transfer,"_write_raw",lambda *a,**kw: (_ for _ in ()).throw(OSError("before returned HB Raw")))
    assert action(host,"import-heartbeat-transfer","first.zip")=="unconfirmed"
    first_inflight=json.loads(pending.read_bytes())["inflight"]
    monkeypatch.setattr(transfer,"_write_raw",original_write)
    host=runtime.ProductRuntimeAdmission(host._selection,host._receipt,"b"*32)
    assert action(host,"import-heartbeat-transfer","first.zip")=="imported"
    assert action(host,"import-heartbeat-transfer","first.zip")=="imported"
    # The second package carries only new observations (no Static resources).
    # Interrupt immediately after the durable empty-phase marker is created,
    # before publishing even the empty bindings list.
    assert transfer._read_package(directory/"second.zip")[2]==[]
    original_update=transfer._ImportCheckpoint.update
    def fail_empty_bindings(self,**changes):
        if changes.get("bindings")==[]:
            raise OSError("before empty Static binding checkpoint")
        return original_update(self,**changes)
    ledger_before=(pending.parent/"import-ledger.json").read_bytes()
    snapshots={}
    from contextlib import closing
    for domain in ("static","dynamic","tasks","history"):
        with closing(host_site._open(domain)) as db:
            snapshots[domain]=tuple(db.iterdump())
    monkeypatch.setattr(transfer._ImportCheckpoint,"update",fail_empty_bindings)
    assert action(host,"import-heartbeat-transfer","second.zip")=="unconfirmed"
    monkeypatch.setattr(transfer._ImportCheckpoint,"update",original_update)
    empty_pending=json.loads(pending.read_bytes())
    assert empty_pending["bindings"] is None and empty_pending["tasks"]==[] and empty_pending["inflight"] is None
    assert (pending.parent/"import-ledger.json").read_bytes()==ledger_before
    for domain,original_state in snapshots.items():
        with closing(host_site._open(domain)) as db:
            assert tuple(db.iterdump())==original_state
    host=runtime.ProductRuntimeAdmission(host._selection,host._receipt,"e"*32)
    pending_bytes=pending.read_bytes()
    for malformed in ({**empty_pending,"tasks":[[999,999,999]]},
                      {**empty_pending,"inflight":[999,None,None]}):
        pending.write_bytes(transfer._canonical(malformed))
        malformed_bytes=pending.read_bytes()
        try:
            assert action(host,"import-heartbeat-transfer","second.zip")=="unconfirmed"
            assert pending.read_bytes()==malformed_bytes
            assert (pending.parent/"import-ledger.json").read_bytes()==ledger_before
            for domain,original_state in snapshots.items():
                with closing(host_site._open(domain)) as db:
                    assert tuple(db.iterdump())==original_state
        finally:
            pending.write_bytes(pending_bytes)
    original_finish=transfer.finish_collection_task
    monkeypatch.setattr(transfer,"finish_collection_task",lambda *a,**kw: (_ for _ in ()).throw(OSError("after HB Facts before terminal")))
    assert action(host,"import-heartbeat-transfer","second.zip")=="unconfirmed"
    second_inflight=json.loads(pending.read_bytes())["inflight"]
    monkeypatch.setattr(transfer,"finish_collection_task",original_finish)
    host=runtime.ProductRuntimeAdmission(host._selection,host._receipt,"c"*32)
    assert action(host,"import-heartbeat-transfer","second.zip")=="imported"
    assert not pending.exists()
    ledger=json.loads((pending.parent/"import-ledger.json").read_bytes())
    assert [entry["task_bindings"] for entry in ledger["packages"]]==[[first_inflight[:2]],[second_inflight[:2]]]
    replay=runtime.ProductRuntimeAdmission(host._selection,host._receipt,"d"*32)
    actual=history_utc_millis(_STAMP)
    selection=HistoryIndexSelection("HEARTBEAT",11,22,"BACKUP",actual[:10]+"T00:00:00.000Z",actual[:10]+"T23:59:59.999Z")
    returned_receipts = {}
    with replay.hold_site() as (site,root,held):
        rows,more=read_history_index(site,selection)
        assert len(rows)==2 and not more
        for row in rows:
            fact,origin=read_enrolled_heartbeat_fact(site,root,held,run_id=row.collection_id,sequence=row.sequence,
                     source_id=row.source_id,generation_id=row.generation_id,device_id=11,address_id=22,role="BACKUP",
                     received_utc=row.received_utc,include_origin=True)
            assert origin=="MACHINE_RETURN" and fact[12]==9.5 and fact[3]==peer
            returned_receipts[row.collection_id] = fact[-1]
    # A later returned Fact may not be reported as verified if the preceding
    # peer revision is absent, even when its original Raw and receipt match.
    ledger_path=pending.parent/"import-ledger.json"
    original_ledger=ledger_path.read_bytes()
    row=next(row for row in rows if row.collection_id==second_inflight[2])
    query={"site_id":str(replay.enrollment.site_id),"requested_launch_id":replay.launch_id,
           "device_id":"11","address_id":"22","role":"BACKUP","run_id":str(row.collection_id),
           "sequence":str(row.sequence),"source_id":str(row.source_id),"generation_id":str(row.generation_id),
           "received_utc":row.received_utc}
    endpoint="/api/v2/integer/history-index/heartbeat-fact"
    with catalog.open_v2_persistent_catalog(replay.enrollment,session_token=token,launch_id=replay.launch_id,
            runtime_admission=replay,live_static_enrollment=replay.live_static_enrollment) as app,TestClient(app) as client:
        verified=client.get(endpoint,params=query,headers=headers)
        assert verified.status_code==200,verified.text
        assert verified.json()["evidence"]=="ENROLLED_MACHINE_RETURN_RAW_FACTS_RECONCILED"
        assert "raw_receipt_sha256" not in verified.json()
        raw = client.get(endpoint+"/raw", params=query|{"receipt_sha256":returned_receipts[row.collection_id]}, headers=headers)
        assert raw.status_code == 403
        source_fact=transfer._read_package(directory/"second.zip")[3][0]
        origin_run,origin_slot=json.loads(source_fact["source_receipt"])["scope"][:2]
        assert verified.json()["fact"]["origin_run_id"]==origin_run
        assert verified.json()["fact"]["origin_slot_sequence"]==origin_slot
        assert (verified.json()["run_id"],verified.json()["sequence"])==(row.collection_id,row.sequence)
        dropped=json.loads(original_ledger)
        assert [entry["revision"] for entry in dropped["packages"]]==[1,2]
        dropped["packages"]=dropped["packages"][1:]
        ledger_path.write_bytes(transfer._canonical(dropped))
        try:
            rejected=client.get(endpoint,params=query,headers=headers)
            assert rejected.status_code==503,rejected.text
            assert "fact" not in rejected.json()
        finally:
            ledger_path.write_bytes(original_ledger)
        assert client.get(endpoint,params=query,headers=headers).json()==verified.json()
    assert host_site.enroll_source_generation(peer)>generation
    assert action(host,"import-heartbeat-transfer","first.zip")=="failed"


def test_heartbeat_batch_individual_window_preserves_sibling_and_native_fence(monkeypatch,tmp_path,enrolled):
    from threading import Thread,Lock
    from time import monotonic,sleep
    owned,leaf,control,_,_=runtime_site_fixture(monkeypatch,tmp_path,enrolled,extra_devices=True)
    scope={"site_id":str(owned.enrollment.site_id),"launch_id":owned.launch_id}
    headers={"x-netconsole-session":"a"*32}
    entered_both,release_sibling,original_exit=Event(),Event(),Event()
    lock=Lock();entered=set();stopped_sibling=[]
    class Child:
        def __init__(self,target):self.target=target
        def poll(self):return 0 if self.target!="127.0.0.1" or original_exit.is_set() else None
    def fping(**kwargs):
        target=kwargs["target"]
        kwargs["process_observer"](Child(target))
        kwargs["persist_timed_output"](json.dumps({"resp":{"host":target,"seq":1,"rtt":2.25}}).encode(),_STAMP,kwargs["timeout_ms"])
        with lock:
            entered.add(target)
            if len(entered)==2:entered_both.set()
        if target=="127.0.0.1":assert kwargs["stop_event"].wait(6)
        else:
            assert release_sibling.wait(6)
            stopped_sibling.append(kwargs["stop_event"].is_set())
        return iter(())
    monkeypatch.setattr(adapter,"run_fping_v5_json",fping)
    chosen={"device_id":"11","address_id":"22"}
    with catalog.open_v2_persistent_catalog(owned.enrollment,session_token="a"*32,launch_id=owned.launch_id,
        runtime_admission=owned,live_static_enrollment=owned.live_static_enrollment) as app, TestClient(app) as client:
        assert client.post("/api/v2/integer/runtime/local-source",params=scope,headers=headers,json=chosen).status_code==200
        replies=[]
        worker=Thread(target=lambda:replies.append(client.post("/api/v2/integer/unattended/start",params=scope,headers=headers,
            json={"quick_ping_targets":[],"heartbeat_targets":[chosen,{"device_id":"11","address_id":"21"},{"device_id":"33","address_id":"23"},{"device_id":"44","address_id":"24"}],"syslog":False,"syslog_revision":None})))
        worker.start()
        try:
            assert entered_both.wait(5)
            rows=client.get("/api/v2/integer/unattended/tasks",params=scope,headers=headers).json()["heartbeat_batch_windows"]
            assert len(rows)==2 and all(row["individual_stop_available"] for row in rows)
            selected=next(row for row in rows if row["address"]=="127.0.0.1")
            path=f"/api/v2/integer/unattended/heartbeat-runs/{selected['run_id']}/stop"
            result=client.post(path,params=scope,headers=headers)
            assert result.status_code==202 and result.json()["drain"]=="DRAIN_PENDING",result.text
            end=monotonic()+4
            while monotonic()<end:
                budget=client.get("/api/v2/integer/ready",headers=headers).json()["collection_finite_budget"]
                if budget["parked_native_slots"]==1:break
                sleep(.02)
            assert budget["parked_native_slots"]==1 and not owned.collector_guard_drained
            rejected=client.post("/api/v2/integer/quick-ping/start",params=scope,headers=headers,json=chosen)
            assert rejected.status_code==503 and "DRAIN_UNCONFIRMED" in rejected.text,rejected.text
            assert worker.is_alive()
        finally:
            release_sibling.set();worker.join(6)
        assert replies[0].status_code in (200,202),replies[0].text
        assert stopped_sibling==[False,False]
        status=client.get("/api/v2/integer/unattended/status",params=scope,headers=headers).json()["heartbeat_batch"]
        assert status["items"][1]["state"]=="NOT_STARTED" and status["items"][1]["run_id"] is None
        assert status["items"][2]["observed"]==1 and status["items"][2]["state"]=="PARTIAL"
        assert status["items"][3]["observed"]==1 and status["items"][3]["state"]=="PARTIAL"
        assert status["state"]=="DRAIN_UNCONFIRMED"
        original_exit.set()
        recovered=client.post(path,params=scope,headers=headers)
        assert recovered.status_code==200 and recovered.json()["drain"]=="DRAINED",recovered.text
        status=client.get("/api/v2/integer/unattended/status",params=scope,headers=headers).json()["heartbeat_batch"]
        assert status["items"][0]["state"]=="CANCELLED" and status["items"][0]["observed"]==1
        assert status["items"][2]["state"]=="PARTIAL" and status["items"][3]["state"]=="PARTIAL"
        assert owned.collector_guard_drained
        assert client.get("/api/v2/integer/unattended/status",params=scope,headers=headers).json()["state"]=="OPEN"
    import sqlite3
    with sqlite3.connect(leaf/"history.sqlite3") as db:
        assert db.execute("SELECT count(*) FROM heartbeat_facts").fetchone()==(3,)


def test_enrolled_export_multi_address_and_native_drain(monkeypatch,tmp_path,enrolled):
    from netconsole.backend import v2_unattended_history_export as export_impl
    owned, leaf, _, _, _ = runtime_site_fixture(monkeypatch,tmp_path,enrolled)
    enrollment,launch=owned.enrollment,owned.launch_id
    token="a"*32; headers={"x-netconsole-session":token}
    params={"site_id":str(enrollment.site_id),"launch_id":launch}
    export="/api/v2/integer/unattended/history/export"
    selection={"site_id":params["site_id"],"requested_launch_id":launch,"operation":"HEARTBEAT",
               "from_at":"2026-01-01T04:00:00.000Z","before_at":"2026-01-01T04:00:01.000Z",
               "targets":json.dumps([["11","22","BACKUP"],["11","21","PRIMARY"]])}
    entered=Event()
    def fping(**kwargs):
        address=kwargs["target"]
        kwargs["process_observer"](_Child())
        for seq in (1,2):
            data=json.dumps({"resp":{"host":address,"seq":seq,"rtt":12.25}}).encode()
            kwargs["persist_timed_output"](data,_STAMP,kwargs["timeout_ms"])
        entered.set()
        assert kwargs["stop_event"].wait(3)
        return iter(())
    monkeypatch.setattr(adapter,"run_fping_v5_json",fping)
    monkeypatch.setattr(export_impl,"_ENROLLED_PAGE",1)
    with catalog.open_v2_persistent_catalog(enrollment,session_token=token,launch_id=launch,
            runtime_admission=owned,live_static_enrollment=owned.live_static_enrollment) as app,TestClient(app) as client:
        for address_id in ("22","21"):
            chosen={"device_id":"11","address_id":address_id}
            if address_id=="22":
                assert client.post("/api/v2/integer/runtime/local-source",params=params,headers=headers,json=chosen).status_code==200
            started=client.post("/api/v2/integer/heartbeat/start",params=params,headers=headers,json=chosen)
            assert started.status_code==202,started.text
            assert entered.wait(3)
            entered.clear()
            refused=client.get(export,params=selection,headers=headers)
            assert refused.status_code==409 and "等待数据排空" in refused.text and "content-disposition" not in refused.headers
            assert not owned.collector_guard_drained
            stopped=client.post(f"/api/v2/integer/unattended/heartbeat-runs/{started.json()['run_id']}/stop",params=params,headers=headers)
            assert stopped.status_code==200,stopped.text
        result=client.get(export,params=selection,headers=headers)
        assert result.status_code==200,result.text
        assert int(result.headers["content-length"])==len(result.content)
        document=result.json()
        assert [item["facts"][0]["address_id"] for item in document["items"]]==[22,22,21,21]
        assert [item["facts"][0]["role"] for item in document["items"]]==["BACKUP","BACKUP","PRIMARY","PRIMARY"]
        assert document["summary"]=={"items":4,"facts":4,"complete_committed_range":True,
            "targets":[{"device_id":11,"address_id":21,"facts":2},{"device_id":11,"address_id":22,"facts":2}]}
        stale_targets = [["11", "22", "PRIMARY"], ["11", "21", "PRIMARY"]]
        denied = client.get(export, params=selection | {"targets": json.dumps(stale_targets)}, headers=headers)
        assert denied.status_code == 409 and "content-disposition" not in denied.headers
        assert "所选管理地址角色已变化" in denied.text
        for target_list in ([["11","22","BACKUP"],["11","22","PRIMARY"]], [["11","22"]],
                            [["11","999","BACKUP"]], [["11",str(i+1),"PRIMARY"] for i in range(17)]):
            rejected=client.get(export,params=selection|{"targets":json.dumps(target_list)},headers=headers)
            assert rejected.status_code in {400,403,409} and "content-disposition" not in rejected.headers
        rejected=client.get(export,params=selection|{"device_id":"11","address_id":"22"},headers=headers)
        assert rejected.status_code==400 and "content-disposition" not in rejected.headers
        raw=sorted((leaf/"raw"/"heartbeat").glob("run-*/2.raw"))[-1]
        original=raw.read_bytes()
        raw.write_bytes(original+b"corrupt")
        try:
            rejected=client.get(export,params=selection,headers=headers)
            assert rejected.status_code>=400 and "content-disposition" not in rejected.headers
        finally:
            raw.write_bytes(original)
        assert client.get(export,params=selection,headers=headers).content==result.content


def test_heartbeat_batch_refills_fast_device_while_slow_peer_still_running(monkeypatch,tmp_path,enrolled):
    from threading import Thread
    from time import monotonic
    import sqlite3
    owned,leaf,_,_,_=runtime_site_fixture(monkeypatch,tmp_path,enrolled)
    scope={"site_id":str(owned.enrollment.site_id),"launch_id":owned.launch_id}
    headers={"x-netconsole-session":"a"*32}
    chosen={"device_id":"11","address_id":"22"}
    slow_entered,slow_release,refill_entered=Event(),Event(),Event()
    stamps={}
    def fping(**kwargs):
        target=kwargs["target"]
        kwargs["process_observer"](_Child())
        stamps[target]=monotonic()
        kwargs["persist_timed_output"](json.dumps({"resp":{"host":target,"seq":1,"rtt":2.25}}).encode(),_STAMP,kwargs["timeout_ms"])
        if target=="192.0.2.3":
            slow_entered.set()
            assert slow_release.wait(6)
        elif target=="192.0.2.1":refill_entered.set()
        return iter(())
    monkeypatch.setattr(adapter,"run_fping_v5_json",fping)
    with catalog.open_v2_persistent_catalog(owned.enrollment,session_token="a"*32,launch_id=owned.launch_id,
        runtime_admission=owned,live_static_enrollment=owned.live_static_enrollment) as app, TestClient(app) as client:
        assert client.post("/api/v2/integer/runtime/local-source",params=scope,headers=headers,json=chosen).status_code==200
        replies=[]
        worker=Thread(target=lambda:replies.append(client.post("/api/v2/integer/unattended/start",params=scope,headers=headers,
            json={"quick_ping_targets":[],"heartbeat_targets":[chosen,{"device_id":"33","address_id":"23"},{"device_id":"11","address_id":"21"}],"syslog":False,"syslog_revision":None})))
        worker.start()
        try:
            assert slow_entered.wait(4)
            assert refill_entered.wait(2),"available finite slot stalled behind unrelated slow device"
            current=client.get("/api/v2/integer/unattended/status",params=scope,headers=headers).json()["heartbeat_batch"]["items"]
            assert current[0]["state"]=="PARTIAL" and current[1]["state"]=="RUNNING"
            assert stamps["192.0.2.1"]>=stamps["127.0.0.1"]
        finally:
            slow_release.set();worker.join(8)
        assert replies[0].status_code in (200,202),replies[0].text
        rows=client.get("/api/v2/integer/unattended/status",params=scope,headers=headers).json()["heartbeat_batch"]["items"]
        assert all(row["state"]=="PARTIAL" and row["observed"]==1 and row["pending"]==0 for row in rows),rows
        assert owned.collector_guard_drained
    with sqlite3.connect(leaf/"history.sqlite3") as db:
        assert db.execute("SELECT count(*) FROM heartbeat_facts").fetchone()==(3,)
        assert db.execute("SELECT count(*) FROM collection_history_index WHERE outcome='OBSERVED'").fetchone()==(3,)
    assert len([p for p in (leaf/"raw").rglob("*.raw") if p.stat().st_size])==3
    assert len([p for p in (leaf/"raw").rglob("*.receipt") if p.stat().st_size])==3


def test_direct_heartbeat_queued_stop_does_not_publish_false_admission(monkeypatch,tmp_path,enrolled):
    from threading import Thread
    from time import monotonic,sleep
    import sqlite3
    from netconsole.core.v2_collection_scheduler import ScheduleAdmission
    owned,leaf,_,_,_=runtime_site_fixture(monkeypatch,tmp_path,enrolled)
    scope={"site_id":str(owned.enrollment.site_id),"launch_id":owned.launch_id}
    headers={"x-netconsole-session":"a"*32}
    chosen={"device_id":"11","address_id":"22"}
    scheduler_ref=[]
    original=catalog.open_catalog_collection_scheduler
    @contextmanager
    def exposed(**kwargs):
        with original(**kwargs) as scheduler:
            scheduler_ref.append(scheduler)
            yield scheduler
    monkeypatch.setattr(catalog,"open_catalog_collection_scheduler",exposed)
    monkeypatch.setattr(adapter,"run_fping_v5_json",lambda **_:pytest.fail("queued cancelled window must not launch"))
    with catalog.open_v2_persistent_catalog(owned.enrollment,session_token="a"*32,launch_id=owned.launch_id,
        runtime_admission=owned,live_static_enrollment=owned.live_static_enrollment) as app, TestClient(app) as client:
        assert client.post("/api/v2/integer/runtime/local-source",params=scope,headers=headers,json=chosen).status_code==200
        scheduler=scheduler_ref[0]; release=Event(); independent=[]
        for i in range(scheduler.max_active):
            admission,future=scheduler.submit(f"fixture-other-{i}",f"fixture-other-device-{i}",lambda _:release.wait(10))
            assert admission==ScheduleAdmission.ACCEPTED
            independent.append(future)
        replies=[]
        worker=Thread(target=lambda:replies.append(client.post("/api/v2/integer/heartbeat/start",params=scope,headers=headers,json=chosen)))
        try:
            deadline=monotonic()+4
            while scheduler.active_count!=scheduler.max_active and monotonic()<deadline:sleep(.02)
            assert scheduler.active_count==scheduler.max_active
            worker.start()
            deadline=monotonic()+4
            while scheduler.pending_count!=1 and monotonic()<deadline:sleep(.02)
            assert scheduler.pending_count==1
            status=client.get("/api/v2/integer/heartbeat/status",params=scope,headers=headers).json()
            assert status["run_id"] is None and not status["drained"]
            stopped=client.post("/api/v2/integer/heartbeat/stop",params=scope,headers=headers)
            assert stopped.status_code==200 and stopped.json()["drained"],stopped.text
            worker.join(5)
            assert replies and replies[0].status_code==503
            assert scheduler.pending_count==0 and scheduler.active_count==scheduler.max_active
            assert not any(future.done() for future in independent)
        finally:
            release.set()
            if worker.ident is not None:worker.join(6)
            for future in independent:future.result(timeout=4)
    with sqlite3.connect(leaf/"tasks.sqlite3") as db:
        assert db.execute("SELECT count(*) FROM collection_admissions").fetchone()==(0,)
    assert owned.collector_guard_drained


@pytest.mark.parametrize("fault", ["insert", "transition"])
def test_direct_heartbeat_rolls_back_a_partially_written_window(monkeypatch, tmp_path, enrolled, fault):  # noqa: F811
    import sqlite3
    from contextlib import closing

    from netconsole.repositories import v2_persistent_collection_tasks as tasks

    owned, leaf, control, _, _ = runtime_site_fixture(monkeypatch, tmp_path, enrolled)
    inserted = []
    running = []
    capture_attempted = Event()
    insert = tasks._insert_collection_admission
    transition = tasks._transition_collection_task_in_transaction

    def insert_slot(db, values, operation, role, stamp):
        admission = insert(db, values, operation, role, stamp)
        if operation == "HEARTBEAT":
            inserted.append(admission.task_id)
            if fault == "insert" and len(inserted) == 2:
                raise sqlite3.OperationalError("injected failure after inserting the second Heartbeat slot")
        return admission

    def transition_slot(db, admission, expected, state):
        transition(db, admission, expected, state)
        if admission.operation == "HEARTBEAT" and state == "RUNNING":
            running.append(admission.task_id)
            if fault == "transition" and len(running) == 2:
                raise sqlite3.OperationalError("injected failure after starting the second Heartbeat slot")

    def unexpected_capture(**_kwargs):
        capture_attempted.set()
        pytest.fail("rolled-back window must not launch")

    monkeypatch.setattr(tasks, "_insert_collection_admission", insert_slot)
    monkeypatch.setattr(tasks, "_transition_collection_task_in_transaction", transition_slot)
    monkeypatch.setattr(adapter, "run_fping_v5_json", unexpected_capture)
    token = "a" * 32
    headers = {"x-netconsole-session": token}
    params = {"site_id": str(owned.enrollment.site_id), "launch_id": owned.launch_id}
    chosen = {"device_id": "11", "address_id": "22"}
    base = "/api/v2/integer/"
    with catalog.open_v2_persistent_catalog(
        owned.enrollment, session_token=token, launch_id=owned.launch_id,
        runtime_admission=owned, live_static_enrollment=owned.live_static_enrollment,
    ) as app, TestClient(app) as client:
        assert client.post(base + "runtime/local-source", params=params, headers=headers, json=chosen).status_code == 200
        failed = client.post(base + "heartbeat/start", params=params, headers=headers, json=chosen)
        assert failed.status_code == 503, failed.text
        stopped = client.post(base + "unattended/stop", params=params, headers=headers)
        assert stopped.status_code == 200 and stopped.json()["state"] == "DRAINED", stopped.text
        assert owned.collector_guard_drained

    assert not capture_attempted.is_set()
    assert len(inserted) >= 2
    if fault == "transition":
        assert running == inserted[:2]
    run, = (leaf / "raw" / "heartbeat").glob("run-*")
    assert {path.name: path.read_bytes() for path in run.iterdir()} == {
        f"{sequence}.{suffix}": b""
        for sequence in range(1, 17) for suffix in ("raw", "receipt")
    }
    with closing(sqlite3.connect(leaf / "history.sqlite3")) as db:
        assert db.execute("SELECT count(*) FROM heartbeat_facts").fetchone() == (0,)
        assert db.execute("SELECT count(*) FROM collection_history_index").fetchone() == (0,)
    with closing(sqlite3.connect(leaf / "tasks.sqlite3")) as db:
        assert db.execute("SELECT state FROM tasks ORDER BY task_id").fetchall() == []
        assert db.execute("SELECT count(*) FROM sessions").fetchone() == (0,)
        assert db.execute("SELECT count(*) FROM collection_admissions").fetchone() == (0,)


    proof, = control.glob("heartbeat-runtime-*-consumed.proof")
    consumed = json.loads(proof.read_bytes())
    assert consumed["slots"] == 16 and run.name == f"run-{consumed['run_id']}"


@pytest.mark.parametrize("failure, status_code", [("permission", 403), ("proof_acknowledgement", 503)])
def test_heartbeat_claim_failure_creates_no_tasks(monkeypatch, tmp_path, enrolled, failure, status_code):  # noqa: F811
    import sqlite3
    from contextlib import closing

    owned, leaf, control, _, _ = runtime_site_fixture(monkeypatch, tmp_path, enrolled)
    prepare = runtime_hb.prepare_runtime_heartbeat
    write_proof = runtime_hb._write_proof
    factories = []
    task_counts_at_claim = []
    capture_attempted = Event()

    def track_factory(*args):
        factory = prepare(*args)
        factories.append(factory)
        return factory

    def fail_claim(profile, path, record, forbidden):
        if record["kind"] == "netconsole-v2-runtime-heartbeat-consumed":
            with closing(sqlite3.connect(leaf / "tasks.sqlite3", timeout=0)) as db:
                db.execute("BEGIN IMMEDIATE")
                task_counts_at_claim.append(db.execute("SELECT count(*) FROM tasks").fetchone())
                db.rollback()
            if failure == "permission":
                raise PermissionError("injected Heartbeat claim rejection")
            write_proof(profile, path, record, forbidden)
            raise OSError("injected loss of the consumed proof acknowledgement")
        write_proof(profile, path, record, forbidden)

    def unexpected_capture(**_kwargs):
        capture_attempted.set()
        pytest.fail("fping must not launch after an unacknowledged claim")

    monkeypatch.setattr(runtime_hb, "prepare_runtime_heartbeat", track_factory)
    monkeypatch.setattr(runtime_hb, "_write_proof", fail_claim)
    monkeypatch.setattr(adapter, "run_fping_v5_json", unexpected_capture)
    token = "a" * 32
    headers = {"x-netconsole-session": token}
    params = {"site_id": str(owned.enrollment.site_id), "launch_id": owned.launch_id}
    base = "/api/v2/integer/"
    with catalog.open_v2_persistent_catalog(
        owned.enrollment, session_token=token, launch_id=owned.launch_id,
        runtime_admission=owned, live_static_enrollment=owned.live_static_enrollment,
    ) as app, TestClient(app) as client:
        chosen = {"device_id": "11", "address_id": "22"}
        assert client.post(base + "runtime/local-source", params=params, headers=headers, json=chosen).status_code == 200
        failed = client.post(base + "heartbeat/start", params=params, headers=headers, json=chosen)
        assert failed.status_code == status_code, failed.text
        stopped = client.post(base + "heartbeat/stop", params=params, headers=headers)
        assert stopped.status_code == 200 and stopped.json()["drained"], stopped.text
        assert owned.collector_guard_drained

    assert task_counts_at_claim == [(0,)]
    factory, = factories
    run, = (leaf / "raw" / "heartbeat").glob("run-*")
    assert {path.name: path.read_bytes() for path in run.iterdir()} == {
        f"{slot.sequence}.{suffix}": b"" for slot in factory.slots for suffix in ("raw", "receipt")
    }
    if failure == "proof_acknowledgement":
        proof, = control.glob("heartbeat-runtime-*-consumed.proof")
        consumed = proof.read_bytes()
        assert json.loads(consumed)["run_id"] == str(factory.run_id)
        duplicate = runtime_hb.RuntimeHeartbeatFactory(owned, slots=factory.slots, identity=factory.identity)()
        with pytest.raises(FileExistsError):
            duplicate.start()
        assert proof.read_bytes() == consumed and task_counts_at_claim == [(0,), (0,)]
    else:
        assert not list(control.glob("heartbeat-runtime-*-consumed.proof"))
    assert not capture_attempted.is_set()
    with closing(sqlite3.connect(leaf / "tasks.sqlite3")) as db:
        assert db.execute("SELECT count(*) FROM tasks").fetchone() == (0,)
        assert db.execute("SELECT count(*) FROM sessions").fetchone() == (0,)
        assert db.execute("SELECT count(*) FROM collection_admissions").fetchone() == (0,)
    with closing(sqlite3.connect(leaf / "history.sqlite3")) as db:
        assert db.execute("SELECT count(*) FROM heartbeat_facts").fetchone() == (0,)
        assert db.execute("SELECT count(*) FROM collection_history_index").fetchone() == (0,)


def _heartbeat_exit_after_consumed_proof(tmp_path, reservation, leaf, guard):
    import os

    with pytest.MonkeyPatch.context() as patch:
        owned, *_ = runtime_site_fixture(patch, tmp_path, (reservation, leaf, guard, [], set()), reuse=True)
        write_proof = runtime_hb._write_proof

        def hard_exit(profile, path, record, forbidden):
            write_proof(profile, path, record, forbidden)
            if record["kind"] == "netconsole-v2-runtime-heartbeat-consumed":
                os._exit(74)

        patch.setattr(runtime_hb, "_write_proof", hard_exit)
        patch.setattr(adapter, "run_fping_v5_json", lambda **_: os._exit(75))
        runtime_hb.prepare_runtime_heartbeat(owned, 11, 22)().start()
        raise RuntimeError("Heartbeat crash boundary was not reached")


def test_heartbeat_exit_at_claim_leaves_no_started_tasks(monkeypatch, tmp_path, enrolled):  # noqa: F811
    import multiprocessing
    import sqlite3
    from contextlib import closing

    owned, leaf, control, _, _ = runtime_site_fixture(monkeypatch, tmp_path, enrolled)
    owned.register_local_source(11, 22)
    reservation, _, guard, _, _ = enrolled
    reservation = replace(reservation, enrollment=owned.enrollment)
    child = multiprocessing.get_context("spawn").Process(
        target=_heartbeat_exit_after_consumed_proof, args=(tmp_path, reservation, leaf, guard),
    )
    child.start()
    try:
        child.join(15)
        assert child.exitcode == 74
    finally:
        if child.is_alive():
            child.kill()
            child.join(5)
        child.close()

    proof, = control.glob("heartbeat-runtime-*-consumed.proof")
    consumed = proof.read_bytes()
    assert json.loads(consumed)["slots"] == 16
    assert not (leaf / "tasks.sqlite3-journal").exists()
    with closing(sqlite3.connect(leaf / "tasks.sqlite3")) as db:
        assert db.execute("SELECT state FROM tasks ORDER BY task_id").fetchall() == []
    restarted = runtime.ProductRuntimeAdmission(owned._selection, owned._receipt, "b" * 32)
    assert restarted.local_source_state() == "READY"
    assert proof.read_bytes() == consumed
    with closing(sqlite3.connect(leaf / "tasks.sqlite3")) as db:
        assert db.execute("SELECT count(*) FROM collection_admissions").fetchone() == (0,)
    with closing(sqlite3.connect(leaf / "history.sqlite3")) as db:
        assert db.execute("SELECT count(*) FROM collection_history_index").fetchone() == (0,)


def test_runtime_heartbeat_high_water_streams_all_names_without_changing_recovery_authority(tmp_path):
    import re
    from netconsole.backend.v2_product_runtime_heartbeat import _scan_runtime_heartbeat_high_water
    from netconsole.core.v2_integer_identity import require_id
    raw=tmp_path/"raw";control=tmp_path/"control"
    raw.mkdir();control.mkdir()
    for name in ("run-1","run-9","run-304","run-000900","other-1000"):
        (raw/name).mkdir()
    for name in ("heartbeat-runtime-site-8-run-123-allocated.proof","heartbeat-runtime-site-8-run-400-allocated.proof",
                 "heartbeat-runtime-site-8-run-999-slot-1.proof","heartbeat-runtime-site-9-run-999-allocated.proof",
                 "heartbeat-runtime-site-8-run-0001000-allocated.proof"):
        (control/name).touch()
    raw_pattern=re.compile(r"run-([1-9][0-9]*)")
    control_pattern=re.compile(r"heartbeat-runtime-site-8-run-([1-9][0-9]*)-allocated\.proof")
    def previous(folder,pattern,high):
        for entry in folder.iterdir():
            match=pattern.fullmatch(entry.name)
            if match:high=max(high,require_id(int(match[1])))
        return high
    for high in (1,500):
        expected=previous(control,control_pattern,previous(raw,raw_pattern,high))
        actual=_scan_runtime_heartbeat_high_water(control,control_pattern,_scan_runtime_heartbeat_high_water(raw,raw_pattern,high))
        assert actual==expected==max(400,high)
    # A matching corrupt/overflow marker is not silently skipped.
    (control/"heartbeat-runtime-site-8-run-9223372036854775808-allocated.proof").touch()
    with pytest.raises(ValueError):
        previous(control,control_pattern,0)
    with pytest.raises(ValueError):
        _scan_runtime_heartbeat_high_water(control,control_pattern,0)


@pytest.mark.parametrize("already_committed", [False, True])
def test_unattended_stop_retries_verified_heartbeat_task_finalization(monkeypatch, tmp_path, enrolled, already_committed):
    import sqlite3

    owned, leaf, _, _, _ = runtime_site_fixture(monkeypatch, tmp_path, enrolled)
    enrollment, launch = owned.enrollment, owned.launch_id
    headers = {"x-netconsole-session": "a" * 32}
    params = {"site_id": str(enrollment.site_id), "launch_id": launch}
    chosen = {"device_id": "11", "address_id": "22"}
    fault_injected, allow_completion = Event(), Event()
    finish = adapter.finish_collection_task
    attempts = []

    def finish_task(site, admission, **kwargs):
        if kwargs["outcome"] == "OBSERVED":
            attempts.append(admission.task_id)
            if not allow_completion.is_set():
                if already_committed and not fault_injected.is_set():
                    finish(site, admission, **kwargs)
                fault_injected.set()
                raise sqlite3.OperationalError("injected Heartbeat terminal write failure")
        return finish(site, admission, **kwargs)

    def fping(**kwargs):
        kwargs["process_observer"](_Child())
        data = json.dumps({"resp": {"host": kwargs["target"], "seq": 1, "rtt": 2.25}}).encode()
        kwargs["persist_timed_output"](data, _STAMP, kwargs["timeout_ms"])
        return iter(())

    monkeypatch.setattr(adapter, "finish_collection_task", finish_task)
    monkeypatch.setattr(adapter, "run_fping_v5_json", fping)
    base = "/api/v2/integer/"
    with catalog.open_v2_persistent_catalog(
        enrollment, session_token="a" * 32, launch_id=launch, runtime_admission=owned,
        live_static_enrollment=owned.live_static_enrollment,
    ) as app, TestClient(app) as client:
        assert client.post(base + "runtime/local-source", params=params, headers=headers, json=chosen).status_code == 200
        started = client.post(base + "heartbeat/start", params=params, headers=headers, json=chosen)
        assert started.status_code == 202, started.text
        assert fault_injected.wait(3)
        stopped = client.post(base + "unattended/stop", params=params, headers=headers)
        assert stopped.status_code == 202, stopped.text
        assert not owned.collector_guard_drained
        with sqlite3.connect(leaf / "history.sqlite3") as db:
            assert db.execute("SELECT count(*) FROM heartbeat_facts").fetchone() == (1,)
        with sqlite3.connect(leaf / "tasks.sqlite3") as db:
            assert db.execute("SELECT state FROM tasks WHERE task_id=?", (attempts[0],)).fetchone() == (
                "COMPLETED" if already_committed else "RUNNING",
            )
        allow_completion.set()
        stopped = client.post(base + "unattended/stop", params=params, headers=headers)
        assert stopped.status_code == 200, stopped.text
        assert owned.collector_guard_drained
        assert client.post(base + "unattended/stop", params=params, headers=headers).status_code == 200
        assert len(attempts) >= 2 and len(set(attempts)) == 1

    with sqlite3.connect(leaf / "history.sqlite3") as db:
        assert db.execute("SELECT count(*) FROM heartbeat_facts").fetchone() == (1,)
        assert db.execute("SELECT task_id, outcome, fact_count FROM collection_history_index WHERE outcome='OBSERVED'").fetchall() == [
            (attempts[0], "OBSERVED", 1),
        ]
    with sqlite3.connect(leaf / "tasks.sqlite3") as db:
        assert db.execute("SELECT state FROM tasks WHERE task_id=?", (attempts[0],)).fetchone() == ("COMPLETED",)
        assert db.execute("SELECT count(*) FROM collection_admissions WHERE outcome IS NULL").fetchone() == (0,)


@pytest.mark.parametrize("delay_terminal_write", [False, True])
@pytest.mark.parametrize("worker_failure", ["construction", "start"])
def test_unattended_stop_after_heartbeat_worker_never_started(monkeypatch, tmp_path, enrolled, delay_terminal_write, worker_failure):
    import sqlite3
    from threading import Thread

    from netconsole.application.rail_transit import v2_integer_heartbeat_desktop as desktop

    owned, leaf, _, _, _ = runtime_site_fixture(monkeypatch, tmp_path, enrolled)
    allow_terminal_write = Event()
    if not delay_terminal_write:
        allow_terminal_write.set()
    finish = adapter.finish_collection_task

    class NeverStartedThread(Thread):
        def start(self):
            raise RuntimeError("injected thread allocation failure")

    def construct_worker(*args, **kwargs):
        if worker_failure == "construction":
            raise RuntimeError("injected thread construction failure")
        return NeverStartedThread(*args, **kwargs)

    def finish_task(site, admission, **kwargs):
        if not allow_terminal_write.is_set():
            raise sqlite3.OperationalError("injected temporary Heartbeat cancel write failure")
        return finish(site, admission, **kwargs)

    def unexpected_capture(**_kwargs):
        pytest.fail("Heartbeat must not capture when its worker never started")

    monkeypatch.setattr(desktop, "Thread", construct_worker)
    monkeypatch.setattr(adapter, "finish_collection_task", finish_task)
    monkeypatch.setattr(adapter, "run_fping_v5_json", unexpected_capture)
    token = "a" * 32
    headers = {"x-netconsole-session": token}
    params = {"site_id": str(owned.enrollment.site_id), "launch_id": owned.launch_id}
    chosen = {"device_id": "11", "address_id": "22"}
    base = "/api/v2/integer/"
    with catalog.open_v2_persistent_catalog(
        owned.enrollment, session_token=token, launch_id=owned.launch_id,
        runtime_admission=owned, live_static_enrollment=owned.live_static_enrollment,
    ) as app, TestClient(app) as client:
        assert client.post(base + "runtime/local-source", params=params, headers=headers, json=chosen).status_code == 200
        failed = client.post(base + "heartbeat/start", params=params, headers=headers, json=chosen)
        assert failed.status_code == 503, failed.text
        if delay_terminal_write:
            pending = client.post(base + "unattended/stop", params=params, headers=headers)
            assert pending.status_code == 202 and pending.json()["state"] == "DRAIN_PENDING", pending.text
            assert not owned.collector_guard_drained
            allow_terminal_write.set()
        for _ in range(2):
            stopped = client.post(base + "unattended/stop", params=params, headers=headers)
            assert stopped.status_code == 200 and stopped.json()["state"] == "DRAINED", stopped.text
        assert owned.collector_guard_drained

    with sqlite3.connect(leaf / "history.sqlite3") as db:
        assert db.execute("SELECT count(*) FROM heartbeat_facts").fetchone() == (0,)
        assert db.execute("SELECT outcome, count(*) FROM collection_history_index GROUP BY outcome").fetchall() == [("CANCELLED", 16)]
    with sqlite3.connect(leaf / "tasks.sqlite3") as db:
        assert db.execute("SELECT state, count(*) FROM tasks GROUP BY state").fetchall() == [("CANCELLED", 16)]


@pytest.mark.parametrize("timer_failure", ["construction", "start"])
def test_unattended_stop_after_heartbeat_native_timer_failure(monkeypatch, tmp_path, enrolled, timer_failure):
    import sqlite3
    from threading import Timer

    owned, leaf, _, _, _ = runtime_site_fixture(monkeypatch, tmp_path, enrolled)
    constructing, tools_released = Event(), Event()
    spawn_attempts = []

    def pin_tools(held):
        held.callback(tools_released.set)
        return tmp_path / "synthetic-fping.exe"

    class NeverStartedTimer(Timer):
        def start(self):
            raise RuntimeError("injected Heartbeat timer start failure")

    def construct_timer(*args, **kwargs):
        constructing.set()
        if timer_failure == "construction":
            raise RuntimeError("injected Heartbeat timer construction failure")
        return NeverStartedTimer(*args, **kwargs)

    def unexpected_spawn(**kwargs):
        spawn_attempts.append(kwargs["target"])
        raise RuntimeError("the timer failure must precede fping execution")

    monkeypatch.setattr(adapter, "_pin_tools", pin_tools)
    monkeypatch.setattr(adapter, "Timer", construct_timer)
    monkeypatch.setattr(adapter, "run_fping_v5_json", unexpected_spawn)
    token = "a" * 32
    headers = {"x-netconsole-session": token}
    params = {"site_id": str(owned.enrollment.site_id), "launch_id": owned.launch_id}
    chosen = {"device_id": "11", "address_id": "22"}
    base = "/api/v2/integer/"
    with catalog.open_v2_persistent_catalog(
        owned.enrollment, session_token=token, launch_id=owned.launch_id,
        runtime_admission=owned, live_static_enrollment=owned.live_static_enrollment,
    ) as app, TestClient(app) as client:
        assert client.post(base + "runtime/local-source", params=params, headers=headers, json=chosen).status_code == 200
        started = client.post(base + "heartbeat/start", params=params, headers=headers, json=chosen)
        assert started.status_code == 202, started.text
        assert constructing.wait(3)
        for _ in range(2):
            stopped = client.post(base + "unattended/stop", params=params, headers=headers)
            assert stopped.status_code == 200 and stopped.json()["state"] == "DRAINED", stopped.text
        assert tools_released.is_set() and owned.collector_guard_drained
        assert spawn_attempts == []

    with sqlite3.connect(leaf / "history.sqlite3") as db:
        assert db.execute("SELECT count(*) FROM heartbeat_facts").fetchone() == (0,)
        assert db.execute("SELECT outcome, count(*) FROM collection_history_index GROUP BY outcome").fetchall() == [("CANCELLED", 16)]
    with sqlite3.connect(leaf / "tasks.sqlite3") as db:
        assert db.execute("SELECT state, count(*) FROM tasks GROUP BY state").fetchall() == [("CANCELLED", 16)]


@pytest.mark.parametrize("worker_failure", ["construction", "start"])
def test_unattended_continuation_reports_worker_start_failure(monkeypatch, tmp_path, enrolled, worker_failure):
    import sqlite3
    from threading import Thread

    from netconsole.backend import v2_persistent_unattended as unattended

    owned, leaf, _, _, _ = runtime_site_fixture(monkeypatch, tmp_path, enrolled)

    class NeverStartedThread(Thread):
        def start(self):
            raise RuntimeError("injected continuation thread start failure")

    def construct_worker(*args, **kwargs):
        if worker_failure == "construction":
            raise RuntimeError("injected continuation thread construction failure")
        return NeverStartedThread(*args, **kwargs)

    monkeypatch.setattr(unattended, "Thread", construct_worker)
    token = "a" * 32
    headers = {"x-netconsole-session": token}
    params = {"site_id": str(owned.enrollment.site_id), "launch_id": owned.launch_id}
    chosen = {"device_id": "11", "address_id": "22"}
    base = "/api/v2/integer/"
    plan = {"quick_ping_targets": [], "heartbeat_targets": [chosen], "syslog": False,
            "syslog_revision": None, "period_seconds": 2}
    with catalog.open_v2_persistent_catalog(
        owned.enrollment, session_token=token, launch_id=owned.launch_id,
        runtime_admission=owned, live_static_enrollment=owned.live_static_enrollment,
    ) as app, TestClient(app) as client:
        assert client.post(base + "runtime/local-source", params=params, headers=headers, json=chosen).status_code == 200
        failed = client.post(base + "unattended/start", params=params, headers=headers, json=plan)
        assert failed.status_code == 202, failed.text
        assert failed.json()["start_results"] == [{"owner": "heartbeat", "status": "UNCONFIRMED"}]
        for payload in (failed.json(), client.get(base + "unattended/status", params=params, headers=headers).json()):
            cycle = payload["cycle"]
            assert not cycle["active"] and cycle["state"] == "FAILED", cycle
            assert cycle["fault"] == "WORKER_START_FAILED"
            assert cycle["rounds_started"] == cycle["rounds_completed"] == 0
        stopped = client.post(base + "unattended/stop", params=params, headers=headers)
        assert stopped.status_code == 200 and stopped.json()["state"] == "DRAINED", stopped.text
        assert owned.collector_guard_drained
    with sqlite3.connect(leaf / "tasks.sqlite3") as db:
        assert db.execute("SELECT count(*) FROM tasks").fetchone() == (0,)


def test_unattended_stop_waits_for_preflight_request_to_exit(monkeypatch, tmp_path, enrolled):  # noqa: F811
    from concurrent.futures import ThreadPoolExecutor

    owned, _, _, _, _ = runtime_site_fixture(monkeypatch, tmp_path, enrolled, extra_devices=True)
    scope = {"site_id": str(owned.enrollment.site_id), "launch_id": owned.launch_id}
    headers = {"x-netconsole-session": "a" * 32}
    chosen = {"device_id": "11", "address_id": "22"}
    entered, release = Event(), Event()
    original_preview = owned.preview_target

    def blocked_preview(device_id, address_id):
        entered.set()
        assert release.wait(8)
        return original_preview(device_id, address_id)

    monkeypatch.setattr(owned, "preview_target", blocked_preview)
    base = "/api/v2/integer/"
    plan = {"quick_ping_targets": [chosen], "heartbeat_targets": [],
            "syslog": False, "syslog_revision": None}
    with catalog.open_v2_persistent_catalog(
        owned.enrollment, session_token=headers["x-netconsole-session"], launch_id=owned.launch_id,
        runtime_admission=owned, live_static_enrollment=owned.live_static_enrollment,
    ) as app, TestClient(app) as client:
        assert client.post(base + "runtime/local-source", params=scope, headers=headers, json=chosen).status_code == 200
        with ThreadPoolExecutor(max_workers=1) as pool:
            starting = pool.submit(
                client.post, base + "unattended/start", params=scope, headers=headers, json=plan,
            )
            try:
                assert entered.wait(5)
                before_stop = client.get(base + "unattended/status", params=scope, headers=headers).json()
                assert before_stop["state"] == "OPEN"
                assert not before_stop["aggregate_start_available"]
                pending = client.post(base + "unattended/stop", params=scope, headers=headers)
                assert pending.status_code == 202, pending.text
                assert pending.json()["state"] == "DRAIN_PENDING"
                assert not starting.done()
            finally:
                release.set()
            rejected = starting.result(timeout=8)
            assert rejected.status_code == 409, rejected.text
            drained = client.post(base + "unattended/stop", params=scope, headers=headers)
            assert drained.status_code == 200 and drained.json()["state"] == "DRAINED", drained.text
            assert not drained.json()["live_targets"]
            tasks = client.get(base + "unattended/tasks", params=scope, headers=headers).json()
            assert tasks["quick_ping_task"] == {"status": "NOT_BOUND", "task": None}
            assert not tasks["quick_ping_batch_tasks"] and not tasks["other_runs"]
        assert owned.collector_guard_drained


def _heartbeat_exit_after_capture_boundary(
    tmp_path, reservation, leaf, guard, raw_only=False, target=(11, 22), one_slot=False, before_fact_commit=False,
):
    import os

    with pytest.MonkeyPatch.context() as patch:
        owned, *_ = runtime_site_fixture(patch, tmp_path, (reservation, leaf, guard, [], set()), reuse=True)

        def fping(**kwargs):
            kwargs["process_observer"](_Child())
            data = (b"not a Heartbeat Fact" if raw_only else
                    json.dumps({"resp": {"host": kwargs["target"], "seq": 1, "rtt": 2.25}}).encode())
            kwargs["persist_timed_output"](data, _STAMP, kwargs["timeout_ms"])
            if one_slot:
                os._exit(73)
            return iter(())

        def hard_exit(_site, _admission, **kwargs):
            if kwargs["outcome"] == ("RAW_ONLY" if raw_only else "OBSERVED"):
                os._exit(73)
            raise RuntimeError("test capture did not reach the verified Fact boundary")

        patch.setattr(adapter, "run_fping_v5_json", fping)
        if before_fact_commit:
            patch.setattr(adapter.native, "publish_native_heartbeat_fact", lambda *_: os._exit(73))
        elif one_slot:
            patch.setattr(runtime_hb, "_SLOT_COUNT", 1)
        else:
            patch.setattr(adapter, "finish_collection_task", hard_exit)
        application = runtime_hb.prepare_runtime_heartbeat(owned, *target)()
        application.start()
        Event().wait(10)
        raise RuntimeError("Heartbeat hard-exit injection was not reached")


@pytest.mark.parametrize("case", ["verified", "raw_only", "retired_raw_only", "retired_raw_only_tampered_receipt",
                                  "missing_task_binding", "damaged_raw", "wrong_source", "missing_fact",
                                  "fact_commit_interrupted", "beyond_first_page",
                                  "busy_released", "busy_held", "busy_released_after_retry", "busy_fact_changed"])
def test_new_runtime_recovers_only_original_verified_heartbeat_task(monkeypatch, tmp_path, enrolled, case, caplog):
    import multiprocessing
    import sqlite3
    from contextlib import closing

    from netconsole.backend import v2_product_runtime_heartbeat_recovery as recovery

    retired_target = case.startswith("retired_raw_only")
    raw_only = case == "raw_only" or retired_target
    before_fact_commit = case == "fact_commit_interrupted"
    owned, leaf, control, _, _ = runtime_site_fixture(monkeypatch, tmp_path, enrolled, writable_receipt=retired_target)
    owned.register_local_source(11, 22)
    reservation, _, guard, _, _ = enrolled
    reservation = replace(reservation, enrollment=owned.enrollment)
    target = (33, 23) if retired_target else (11, 22)
    child = multiprocessing.get_context("spawn").Process(
        target=_heartbeat_exit_after_capture_boundary, args=(tmp_path, reservation, leaf, guard, raw_only, target),
        kwargs={"before_fact_commit": before_fact_commit},
    )
    child.start()
    try:
        child.join(15)
        assert child.exitcode == 73
    finally:
        if child.is_alive():
            child.kill()
            child.join(5)
        child.close()

    binding, = control.glob("heartbeat-runtime-*-task-*.proof")
    witness = json.loads(binding.read_bytes())
    task_id = int(witness["task_id"])
    with sqlite3.connect(leaf / "tasks.sqlite3") as db:
        assert db.execute("SELECT state FROM tasks WHERE task_id=?", (task_id,)).fetchone() == ("RUNNING",)
    history = leaf / "history.sqlite3"
    with sqlite3.connect(history) as db:
        original_facts = db.execute("SELECT * FROM heartbeat_facts").fetchall()
        if raw_only or before_fact_commit:
            assert original_facts == []
            original_fact = None
        else:
            original_fact, = original_facts
        assert db.execute("SELECT count(*) FROM collection_history_index").fetchone() == (0,)
    runtime.ProductRuntimeAdmission(owned._selection, owned._receipt, owned.launch_id)
    with sqlite3.connect(history) as db:
        assert db.execute("SELECT count(*) FROM collection_history_index WHERE outcome='DRAIN_UNCONFIRMED'").fetchone() == (15,)
    with sqlite3.connect(leaf / "tasks.sqlite3") as db:
        assert db.execute("SELECT count(*) FROM tasks WHERE state='DRAIN_UNCONFIRMED'").fetchone() == (15,)
        assert db.execute("SELECT state FROM tasks WHERE task_id=?", (task_id,)).fetchone() == ("RUNNING",)

    if retired_target:
        with owned.metadata_writer().open(runtime=owned) as writer:
            assert writer.mutate(lambda site: site.retire_managed_device(target[0])) is True
        with closing(sqlite3.connect(leaf / "static.sqlite3")) as db:
            assert db.execute("SELECT retired FROM devices WHERE device_id = ?", (target[0],)).fetchone() == (1,)

    run, = (leaf / "raw" / "heartbeat").glob("run-*")
    if retired_target:
        receipt_path = run / "1.receipt"
        receipt = json.loads(receipt_path.read_bytes())
        assert tuple(receipt["scope"][5:]) == (*target, "PRIMARY", "192.0.2.3")
        if case == "retired_raw_only_tampered_receipt":
            receipt["scope"][-1] = "192.0.2.9"
            receipt_path.write_bytes(json.dumps(receipt, sort_keys=True, separators=(",", ":")).encode())
    expected_facts = [] if original_fact is None else [original_fact]
    skipped_tasks = 0
    if case == "missing_task_binding":
        binding.unlink()
    elif case == "damaged_raw":
        raw = run / "1.raw"
        raw.write_bytes(raw.read_bytes() + b"corrupt")
    elif case == "wrong_source":
        value = json.loads(binding.read_bytes())
        value["source_id"] = str(int(value["source_id"]) + 1)
        binding.write_bytes(json.dumps(value, sort_keys=True, separators=(",", ":")).encode())
    elif case == "missing_fact":
        with sqlite3.connect(history) as db:
            db.execute("DELETE FROM heartbeat_facts")
        expected_facts = []
    elif case == "beyond_first_page":
        # Populate a synthetic backlog above both the old Facts cap and the
        # new Tasks page size. The newest pending task has malformed proof.
        skipped_tasks = 280
        expected_facts.extend((run_id, *original_fact[1:]) for run_id in range(10, 10 + skipped_tasks))
        with sqlite3.connect(history) as db:
            db.executemany("INSERT INTO heartbeat_facts VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", expected_facts[1:])
        with sqlite3.connect(leaf / "tasks.sqlite3") as db:
            source, generation, device, address, role, admitted = db.execute(
                "SELECT source_id,generation_id,device_id,address_id,role,admitted_at_ns FROM collection_admissions WHERE task_id=?",
                (task_id,),
            ).fetchone()
            for _ in range(skipped_tasks):
                newer = db.execute("INSERT INTO tasks(state) VALUES ('RUNNING')").lastrowid
                session = db.execute("INSERT INTO sessions(task_id, source_id, generation_id) VALUES (?,?,?)",
                                     (newer, source, generation)).lastrowid
                db.execute("""INSERT INTO collection_admissions(task_id, session_id, operation, source_id, generation_id,
                              device_id, address_id, role, admitted_at_ns) VALUES (?,?,'HEARTBEAT',?,?,?,?,?,?)""",
                           (newer, session, source, generation, device, address, role, admitted))
        (control / f"heartbeat-runtime-site-{owned.enrollment.site_id}-task-{newer}-session-{session}.proof").write_bytes(b"{")
    preserved = {path.name: path.read_bytes() for path in run.iterdir()}
    proofs = {path.name: path.read_bytes() for path in control.iterdir()}
    if case.startswith("busy_"):
        attempts = []
        pauses = []
        finish = recovery.finish_collection_task
        with closing(sqlite3.connect(leaf / "tasks.sqlite3")) as reader:
            def record_attempt(*args, **kwargs):
                try:
                    finish(*args, **kwargs)
                except sqlite3.OperationalError as error:
                    assert error.sqlite_errorcode == sqlite3.SQLITE_BUSY
                    attempts.append("busy")
                    if case == "busy_released_after_retry" and len(attempts) == 2:
                        reader.rollback()
                    raise
                attempts.append("committed")

            def pause_for_reader(seconds):
                pauses.append(seconds)
                assert attempts == ["busy"]
                if case in {"busy_released", "busy_fact_changed"}:
                    reader.rollback()
                if case == "busy_fact_changed":
                    with sqlite3.connect(history) as db:
                        db.execute("DELETE FROM heartbeat_facts")
                    expected_facts.clear()

            reader.execute("BEGIN")
            assert reader.execute("SELECT state FROM tasks WHERE task_id=?", (task_id,)).fetchone() == ("RUNNING",)
            with monkeypatch.context() as patch:
                patch.setattr(recovery, "finish_collection_task", record_attempt)
                patch.setattr(recovery, "sleep", pause_for_reader)
                restarted = runtime.ProductRuntimeAdmission(owned._selection, owned._receipt, "b" * 32)
        assert pauses == [0.05]
        if case == "busy_released_after_retry":
            with closing(sqlite3.connect(leaf / "tasks.sqlite3")) as db:
                assert db.execute("SELECT state FROM tasks WHERE task_id=?", (task_id,)).fetchone() == ("RUNNING",)
            with closing(sqlite3.connect(history)) as db:
                assert db.execute("SELECT outcome FROM collection_history_index WHERE task_id=?", (task_id,)).fetchall() == []
            assert attempts == ["busy", "busy"]
            for launch in ("c" * 32, "d" * 32):
                restarted = runtime.ProductRuntimeAdmission(owned._selection, owned._receipt, launch)
                with closing(sqlite3.connect(history)) as db:
                    assert db.execute(
                        "SELECT outcome FROM collection_history_index WHERE task_id=?", (task_id,),
                    ).fetchall() == [("OBSERVED",)]
        else:
            assert attempts == {"busy_released": ["busy", "committed"], "busy_held": ["busy", "busy"],
                                "busy_fact_changed": ["busy", "committed"]}[case]
    else:
        for launch in ("b" * 32, "c" * 32):
            restarted = runtime.ProductRuntimeAdmission(owned._selection, owned._receipt, launch)
    assert restarted.local_source_state() == "READY"
    assert restarted.collector_guard_drained

    should_recover = case in {"verified", "raw_only", "retired_raw_only", "beyond_first_page",
                              "busy_released", "busy_released_after_retry"}
    should_preserve_unconfirmed_raw = case in {"missing_fact", "fact_commit_interrupted"}
    should_mark_unconfirmed = should_preserve_unconfirmed_raw or case in {
        "missing_task_binding", "damaged_raw", "wrong_source", "beyond_first_page",
        "busy_fact_changed", "retired_raw_only_tampered_receipt",
    }
    expected_history_count = 15 + skipped_tasks + int(should_recover or should_mark_unconfirmed)
    with sqlite3.connect(history) as db:
        assert db.execute("SELECT * FROM heartbeat_facts ORDER BY run_id, sequence").fetchall() == expected_facts
        recovered = db.execute("SELECT task_id,outcome,fact_count,raw_receipt_sha256 FROM collection_history_index").fetchall()
        if should_recover:
            outcome = ("RAW_ONLY", 0, witness["receipt_sha256"]) if raw_only else ("OBSERVED", 1, original_fact[-1])
            assert (task_id, *outcome) in recovered
            assert len(recovered) == expected_history_count
            if retired_target or case == "busy_released_after_retry":
                assert db.execute(
                    "SELECT session_id,source_id,generation_id,device_id,address_id,role,raw_locator "
                    "FROM collection_history_index WHERE task_id=?", (task_id,),
                ).fetchone() == (int(witness["session_id"]), int(witness["source_id"]), int(witness["generation_id"]),
                                 *target, witness["role"], f"heartbeat/{run.name}/1.raw")
        elif should_mark_unconfirmed:
            digest = witness["receipt_sha256"] if should_preserve_unconfirmed_raw else None
            assert (task_id, "DRAIN_UNCONFIRMED", None, digest) in recovered
            assert len(recovered) == expected_history_count
            with sqlite3.connect(leaf / "tasks.sqlite3") as tasks:
                assert tasks.execute("SELECT error_code FROM collection_admissions WHERE task_id=?", (task_id,)).fetchone() == ("RESTART_RECOVERY_UNCONFIRMED",)
        else:
            assert len(recovered) == expected_history_count
    with sqlite3.connect(leaf / "tasks.sqlite3") as db:
        assert db.execute("SELECT state FROM tasks WHERE task_id=?", (task_id,)).fetchone() == (
            ("RAW_ONLY" if raw_only else "COMPLETED") if should_recover else
            "DRAIN_UNCONFIRMED" if should_mark_unconfirmed else "RUNNING",
        )
        assert db.execute("SELECT count(*) FROM tasks WHERE state='RUNNING' AND task_id<>?", (task_id,)).fetchone() == (0,)
    if case == "beyond_first_page":
        assert "Heartbeat terminal recovery incomplete: recovered=1 unconfirmed=280" in caplog.text
    if before_fact_commit:
        with catalog.open_v2_persistent_catalog(
            restarted.enrollment, session_token="a" * 32, launch_id=restarted.launch_id,
            runtime_admission=restarted, live_static_enrollment=restarted.live_static_enrollment,
        ) as app, TestClient(app) as client:
            headers = {"x-netconsole-session": "a" * 32}
            params = {"site_id": str(restarted.enrollment.site_id), "requested_launch_id": restarted.launch_id}
            route = "/api/v2/integer/tasks/history"
            page = client.get(route, params={**params, "operation": "HEARTBEAT"}, headers=headers)
            assert page.status_code == 200, page.text
            selected, = (item for item in page.json()["items"] if int(item["task_id"]) == task_id)
            assert (selected["state"], selected["fact_count"], selected["raw_receipt_sha256"]) == (
                "DRAIN_UNCONFIRMED", None, witness["receipt_sha256"],
            )
            raw_query = {**params, "session_id": selected["session_id"], "receipt_sha256": selected["raw_receipt_sha256"]}
            raw_route = f"{route}/{task_id}/raw"
            result = client.get(raw_route, params=raw_query, headers=headers)
            assert result.status_code == 200, result.text
            assert result.content == preserved["1.raw"]
            for wrong in ({"session_id": str(int(selected["session_id"]) + 1)}, {"receipt_sha256": "f" * 64}):
                assert client.get(raw_route, params=raw_query | wrong, headers=headers).status_code == 409
            raw_path = run / "1.raw"
            try:
                raw_path.write_bytes(preserved["1.raw"] + b"corrupt")
                assert client.get(raw_route, params=raw_query, headers=headers).status_code == 409
            finally:
                raw_path.write_bytes(preserved["1.raw"])
    if case == "verified":
        with catalog.open_v2_persistent_catalog(
            restarted.enrollment, session_token="a" * 32, launch_id=restarted.launch_id,
            runtime_admission=restarted, live_static_enrollment=restarted.live_static_enrollment,
        ) as app, TestClient(app) as client:
            result = client.get("/api/v2/integer/unattended/history/export", headers={"x-netconsole-session": "a" * 32}, params={
                "site_id": str(restarted.enrollment.site_id), "requested_launch_id": restarted.launch_id,
                "operation": "HEARTBEAT", "device_id": "11", "address_id": "22", "role": "BACKUP",
                "from_at": "2026-01-01T04:00:00.000Z", "before_at": "2026-01-01T04:00:01.000Z",
            })
            assert result.status_code == 200, result.text
            assert result.json()["summary"]["facts"] == 1
    assert tuple(run.parent.glob("run-*")) == (run,)
    assert {path.name: path.read_bytes() for path in run.iterdir()} == preserved
    assert {path.name: path.read_bytes() for path in control.iterdir()} == proofs


@pytest.mark.parametrize("one_slot", [False, True], ids=["unfilled-window", "exhausted-window"])
def test_heartbeat_successor_blocks_duplicate_fping_for_the_unconfirmed_device(monkeypatch, tmp_path, enrolled, one_slot):  # noqa: F811
    import multiprocessing
    import sqlite3
    from contextlib import closing
    from time import monotonic, sleep

    owned, leaf, control, _, _ = runtime_site_fixture(monkeypatch, tmp_path, enrolled)
    owned.register_local_source(11, 22)
    reservation, _, guard, _, _ = enrolled
    child = multiprocessing.get_context("spawn").Process(
        target=_heartbeat_exit_after_capture_boundary,
        args=(tmp_path, replace(reservation, enrollment=owned.enrollment), leaf, guard, False, (11, 22), one_slot),
    )
    child.start()
    try:
        child.join(15)
        assert child.exitcode == 73
    finally:
        if child.is_alive():
            child.kill()
            child.join(5)
        child.close()

    restarted = runtime.ProductRuntimeAdmission(owned._selection, owned._receipt, "b" * 32)
    run, = (leaf / "raw" / "heartbeat").glob("run-*")
    with closing(sqlite3.connect(leaf / "tasks.sqlite3")) as db:
        assert db.execute("SELECT state,count(*) FROM tasks GROUP BY state ORDER BY state").fetchall() == (
            [("RUNNING", 1)] if one_slot else [("COMPLETED", 1), ("DRAIN_UNCONFIRMED", 15)]
        )
    assert (run / "1.raw").read_bytes()
    if not one_slot:
        assert (run / "2.raw").read_bytes() == b""
    assert len(list(control.glob("heartbeat-runtime-*-consumed.proof"))) == 1
    unchanged = {path: path.read_bytes() for path in (*leaf.glob("*.sqlite3"), *run.iterdir(), *control.glob("*.proof"))}
    launched = []
    invoked = Event()

    def fping(**kwargs):
        launched.append(kwargs["target"])
        invoked.set()
        kwargs["process_observer"](_Child())
        return iter(())

    monkeypatch.setattr(adapter, "run_fping_v5_json", fping)
    token = "a" * 32
    headers = {"x-netconsole-session": token}
    params = {"site_id": str(restarted.enrollment.site_id), "launch_id": restarted.launch_id}
    base = "/api/v2/integer/"
    with catalog.open_v2_persistent_catalog(
        restarted.enrollment, session_token=token, launch_id=restarted.launch_id,
        runtime_admission=restarted, live_static_enrollment=restarted.live_static_enrollment,
    ) as app, TestClient(app) as client:
        for address_id in ("22", "21"):
            rejected = client.post(base + "heartbeat/start", params=params, headers=headers,
                                   json={"device_id": "11", "address_id": address_id})
            if rejected.status_code == 202:
                invoked.wait(2)
            assert rejected.status_code == 503, (rejected.json(), launched)
        assert not invoked.is_set()
        assert tuple(run.parent.glob("run-*")) == (run,)
        assert {path: path.read_bytes() for path in unchanged} == unchanged

        batch = client.post(base + "unattended/start", params=params, headers=headers, json={
            "quick_ping_targets": [], "syslog": False, "syslog_revision": None,
            "heartbeat_targets": [{"device_id": "11", "address_id": "22"}, {"device_id": "33", "address_id": "23"}],
        })
        assert batch.status_code in (200, 202), batch.text
        assert invoked.wait(2)
        deadline = monotonic() + 3
        while True:
            rows = client.get(base + "unattended/status", params=params, headers=headers).json()["heartbeat_batch"]["items"]
            blocked, sibling = rows
            if (blocked["state"] == "UNCONFIRMED" and sibling["run_id"] is not None) or monotonic() >= deadline:
                break
            sleep(0.02)
        assert blocked["state"] == "UNCONFIRMED" and blocked["run_id"] is None, rows
        assert sibling["run_id"] is not None and launched == ["192.0.2.3"], rows
        assert {path: path.read_bytes() for path in unchanged if path.suffix != ".sqlite3"} == {
            path: data for path, data in unchanged.items() if path.suffix != ".sqlite3"
        }


@pytest.mark.parametrize("case", [
    "before-fact", "last-fact", "raw-only", "unconfirmed-tail", "damaged-terminal-raw",
    "missing-terminal-history", "nonempty-cancelled", "missing-cancelled-task", "no-window-evidence",
    "intermediate-before-fact", "intermediate-partial-tail", "intermediate-orphan-seal",
    "intermediate-unverified", "intermediate-duplicate-window",
])
def test_proven_writer_exit_recovers_exact_heartbeat_window(monkeypatch, tmp_path, enrolled, case):
    import multiprocessing
    import sqlite3
    from contextlib import closing
    from time import time_ns

    from netconsole.backend.v2_product_local_source import hold_profile
    from netconsole.backend.v2_product_runtime_heartbeat_recovery import (
        recover_prior_heartbeat_completions,
        require_retired_resident_heartbeat_terminal,
    )

    owned, leaf, control, _, _ = runtime_site_fixture(monkeypatch, tmp_path, enrolled)
    owned.register_local_source(11, 22)
    reservation, _, guard, _, _ = enrolled
    admitted_from_ns = time_ns()
    raw_only = case == "raw-only"
    intermediate = case.startswith("intermediate-")
    child = multiprocessing.get_context("spawn").Process(
        target=_heartbeat_exit_after_capture_boundary,
        args=(tmp_path, replace(reservation, enrollment=owned.enrollment), leaf, guard),
        kwargs={"one_slot": case == "last-fact", "before_fact_commit": case in {"before-fact", "intermediate-before-fact"}, "raw_only": raw_only},
    )
    child.start()
    try:
        child.join(15)
        assert child.exitcode == 73
    finally:
        if child.is_alive():
            child.kill()
            child.join(5)
        child.close()

    run, = (leaf / "raw" / "heartbeat").glob("run-*")
    window, = control.glob("heartbeat-runtime-*-window-*.proof")
    original = json.loads(window.read_bytes())
    task_pairs = [(int(task), int(session)) for task, session, _, _ in original["slots"]]
    if case in {"unconfirmed-tail", "intermediate-partial-tail"}:
        # A surviving payload without its receipt remains visible on disk and pending.
        (run / "2.raw").write_bytes(b"original output interrupted before its receipt")
    if case == "intermediate-orphan-seal":
        # The expected original empty objects survive alongside an independent indication
        # that a writer started this slot. Missing a task proof cannot make it unstarted.
        (control / f"heartbeat-runtime-site-{owned.enrollment.site_id}-{run.name}-slot-2.proof").write_bytes(b"{}")
    original_raw = {path: path.read_bytes() for path in run.iterdir()}
    receipt_sha = hashlib.sha256(original_raw[run / "1.receipt"]).hexdigest()
    with monkeypatch.context() as patch:
        # This test provides the trusted result of writer inspection. The Windows
        # managed-launch tests exercise that inspection independently.
        patch.setattr(runtime.ProductRuntimeAdmission, "_recover_heartbeat_completions", lambda _self: None)
        successor = runtime.ProductRuntimeAdmission(owned._selection, owned._receipt, "b" * 32)
    if intermediate:
        successor._recovered_writer_launch_id = "c" * 32
        if case != "intermediate-unverified":
            successor._intermediate_writer_launch_ids = frozenset({owned.launch_id})
    else:
        successor._recovered_writer_launch_id = owned.launch_id
    if case == "intermediate-duplicate-window":
        # Two verified launch IDs do not grant authority over the same Tasks.
        old_consumed = control / f"heartbeat-runtime-site-{owned.enrollment.site_id}-{run.name}-consumed.proof"
        duplicate_run = str(int(original["run_id"]) + 1)
        origin = successor.recovered_writer_launch_id
        duplicate = {**original, "run_id": duplicate_run, "launch_id": origin}
        duplicate_window = window.with_name(window.name.replace(f"launch-{owned.launch_id}", f"launch-{origin}"))
        duplicate_window.write_bytes(json.dumps(duplicate, sort_keys=True, separators=(",", ":")).encode())
        duplicate_consumed = old_consumed.with_name(old_consumed.name.replace(run.name, f"run-{duplicate_run}"))
        duplicate_consumed.write_bytes(json.dumps({**json.loads(old_consumed.read_bytes()),
                                                   "run_id": duplicate_run, "launch_id": origin},
                                                  sort_keys=True, separators=(",", ":")).encode())
    if case in {"intermediate-unverified", "intermediate-duplicate-window"}:
        files = [*leaf.glob("*.sqlite3"), *run.iterdir(), *control.glob("heartbeat-runtime-*.proof")]
        untouched = {path: path.read_bytes() for path in files}
        if case == "intermediate-unverified":
            assert recover_prior_heartbeat_completions(successor) == (0, len(task_pairs))
            with (successor.hold_site() as (site, root, _),
                  hold_profile(successor) as (protected_control, _, identity, _),
                  pytest.raises(PermissionError, match="requires the exact retired writer")):
                owner = {"launch_id": owned.launch_id, "source_id": identity.source_id,
                         "generation_id": identity.generation_id,
                         "plan": {"heartbeat": [{"device_id": 11, "address_id": 22}]}}
                require_retired_resident_heartbeat_terminal(
                    successor, site, root, protected_control, owner, admitted_from_ns=admitted_from_ns,
                    allow_unadmitted=True,
                )
        else:
            with pytest.raises(PermissionError, match="differs from its original Task scope"):
                recover_prior_heartbeat_completions(successor)
        assert {path: path.read_bytes() for path in files} == untouched
        return
    expected_pending = int(case in {"unconfirmed-tail", "intermediate-partial-tail", "intermediate-orphan-seal"})
    assert recover_prior_heartbeat_completions(successor) == (len(task_pairs) - expected_pending, expected_pending)
    assert recover_prior_heartbeat_completions(successor) == (0, expected_pending)
    with closing(sqlite3.connect(leaf / "tasks.sqlite3")) as db:
        rows = db.execute("SELECT task_id,session_id,state FROM tasks JOIN sessions USING (task_id) ORDER BY task_id").fetchall()
        assert [(task, session) for task, session, _ in rows] == task_pairs
        assert [state for _, _, state in rows] == ["RAW_ONLY" if raw_only else "COMPLETED"] + (
            ["RUNNING"] if expected_pending else []
        ) + ["CANCELLED"] * (len(task_pairs) - expected_pending - 1)
    with closing(sqlite3.connect(leaf / "history.sqlite3")) as db:
        assert db.execute("SELECT receipt_sha256 FROM heartbeat_facts").fetchall() == ([] if raw_only else [(receipt_sha,)])
        assert db.execute("SELECT raw_receipt_sha256 FROM collection_history_index ORDER BY task_id").fetchall() == (
            [(receipt_sha,)] + [(None,)] * (len(task_pairs) - expected_pending - 1)
        )
    assert {path: path.read_bytes() for path in run.iterdir()} == original_raw
    terminal_error = {
        "unconfirmed-tail": "lacks a terminal History record",
        "intermediate-partial-tail": "lacks a terminal History record",
        "intermediate-orphan-seal": "lacks a terminal History record",
        "damaged-terminal-raw": "differs from independently retained seal",
        "missing-terminal-history": "lacks a terminal History record",
        "nonempty-cancelled": "contains unconfirmed capture evidence",
        "missing-cancelled-task": "differs from its original atomic Tasks admission",
        "no-window-evidence": "lacks complete exact window evidence",
    }.get(case)
    if case == "damaged-terminal-raw":
        (run / "1.raw").write_bytes(b"changed after the successful terminal commit")
    elif case == "nonempty-cancelled":
        (run / "2.raw").write_bytes(b"capture survived despite a cancelled Task")
    elif case == "missing-terminal-history":
        with closing(sqlite3.connect(leaf / "history.sqlite3")) as db, db:
            db.execute("DELETE FROM collection_history_index WHERE task_id=?", (task_pairs[0][0],))
    elif case == "missing-cancelled-task":
        with closing(sqlite3.connect(leaf / "tasks.sqlite3")) as db, db:
            db.execute("DELETE FROM collection_admissions WHERE task_id=?", (task_pairs[1][0],))
    elif case == "no-window-evidence":
        window.rename(window.with_suffix(".unavailable"))
    files = [*leaf.glob("*.sqlite3"), *run.iterdir(), *control.glob("heartbeat-runtime-*.proof")]
    before_gate = {path: path.read_bytes() for path in files}
    with (successor.hold_site() as (site, root, _),
          hold_profile(successor) as (protected_control, _, identity, _)):
        owner = {"launch_id": owned.launch_id, "source_id": identity.source_id,
                 "generation_id": identity.generation_id,
                 "plan": {"heartbeat": [{"device_id": 11, "address_id": 22}]}}
        if terminal_error is None:
            require_retired_resident_heartbeat_terminal(
                successor, site, root, protected_control, owner, admitted_from_ns=admitted_from_ns,
            )
            additional = {"device_id": 33, "address_id": 23}
            for selected in ([additional], [*owner["plan"]["heartbeat"], additional]):
                selection = owner | {"plan": {"heartbeat": selected}}
                with pytest.raises(PermissionError, match="lacks complete exact window evidence"):
                    require_retired_resident_heartbeat_terminal(
                        successor, site, root, protected_control, selection, admitted_from_ns=admitted_from_ns,
                    )
                require_retired_resident_heartbeat_terminal(
                    successor, site, root, protected_control, selection, admitted_from_ns=admitted_from_ns,
                    allow_unadmitted=True,
                )
        else:
            with pytest.raises((PermissionError, ValueError), match=terminal_error):
                require_retired_resident_heartbeat_terminal(
                    successor, site, root, protected_control, owner, admitted_from_ns=admitted_from_ns,
                    allow_unadmitted=True,
                )
    assert {path: path.read_bytes() for path in files} == before_gate
    if expected_pending:
        with pytest.raises(RuntimeError, match="previous device window drain unconfirmed"):
            runtime_hb.prepare_runtime_heartbeat(successor, 11, 22)
    elif terminal_error is None:
        assert runtime_hb.prepare_runtime_heartbeat(successor, 11, 22).run_id > int(original["run_id"])


@pytest.mark.parametrize("failed_capture", [False, True])
def test_heartbeat_native_admission_rechecks_prepared_window_until_confirmed_exit(monkeypatch, tmp_path, enrolled, failed_capture):  # noqa: F811
    owned, _, control, _, _ = runtime_site_fixture(monkeypatch, tmp_path, enrolled)
    owned.register_local_source(11, 22)
    monkeypatch.setattr(runtime_hb, "_SLOT_COUNT", 2 if failed_capture else 1)
    original = runtime_hb.prepare_runtime_heartbeat(owned, 11, 22)
    prepared = runtime_hb.prepare_runtime_heartbeat(owned, 11, 21)

    def durable(factory):
        return adapter.NativeHeartbeatDurable(adapter.TrustedHeartbeatNativeRun(
            factory.slots, 1000, 1000, 1000, factory._retain, factory._hold, factory._claim,
            retain_task_binding=factory._retain_task_binding,
        ))

    active = durable(original)
    active.admit(owned.enrollment.site_id, original.run_id, "127.0.0.1")
    try:
        payload = b'{"resp":{"host":"127.0.0.1","seq":1,"rtt":2.25}}'
        if failed_capture:
            def fail_capture(*_args):
                raise ValueError("injected capture failure")

            monkeypatch.setattr(heartbeat, "publish_native_heartbeat_fact", fail_capture)
            with pytest.raises(ValueError, match="injected capture failure"):
                active.persist_raw_fact(payload, _STAMP, 1000)
        else:
            active.persist_raw_fact(payload, _STAMP, 1000)
        assert [task["state"] for task in active.collection_tasks()] == (
            ["FAILED", "RUNNING"] if failed_capture else ["RUNNING"]
        )
        with pytest.raises(RuntimeError, match="drain unconfirmed"):
            durable(prepared).admit(owned.enrollment.site_id, prepared.run_id, prepared.slots[0].target)
        assert len(list(control.glob("heartbeat-runtime-*-consumed.proof"))) == 1
    finally:
        active.close_after_confirmed_exit()
    assert [task["state"] for task in active.collection_tasks()] == (
        ["FAILED", "CANCELLED"] if failed_capture else ["COMPLETED"]
    )
    restarted = runtime_hb.prepare_runtime_heartbeat(owned, 11, 21)
    next_window = durable(restarted)
    next_window.admit(owned.enrollment.site_id, restarted.run_id, restarted.slots[0].target)
    next_window.close_after_confirmed_exit()


@pytest.mark.parametrize("locked_domain", ["tasks", "history"])
def test_heartbeat_drain_retains_failed_slot_across_busy_terminal_write(monkeypatch, tmp_path, enrolled, locked_domain):
    import sqlite3
    from contextlib import closing

    owned, leaf, control, _, _ = runtime_site_fixture(monkeypatch, tmp_path, enrolled)
    owned.register_local_source(11, 22)
    monkeypatch.setattr(runtime_hb, "_SLOT_COUNT", 2)
    factory = runtime_hb.prepare_runtime_heartbeat(owned, 11, 22)
    durable = adapter.NativeHeartbeatDurable(adapter.TrustedHeartbeatNativeRun(
        factory.slots, 1000, 1000, 2000, factory._retain, factory._hold, factory._claim,
        retain_task_binding=factory._retain_task_binding,
    ))
    durable.admit(owned.enrollment.site_id, factory.run_id, "127.0.0.1")
    first, second = (task["task_id"] for task in durable.collection_tasks())
    payload = b'{"resp":{"host":"127.0.0.1","seq":1,"rtt":12.25}}'
    untouched = {leaf / f"{domain}.sqlite3": (leaf / f"{domain}.sqlite3").read_bytes()
                 for domain in ("static", "dynamic")}

    def reject_history(*_args):
        raise ValueError("fixture fault after retaining Heartbeat Raw")

    monkeypatch.setattr(heartbeat, "publish_native_heartbeat_fact", reject_history)
    run = leaf / "raw" / "heartbeat" / f"run-{factory.run_id}"
    try:
        with closing(sqlite3.connect(leaf / f"{locked_domain}.sqlite3")) as reader:
            reader.execute("BEGIN")
            reader.execute("SELECT domain FROM site_meta").fetchone()
            with pytest.raises(sqlite3.OperationalError) as failure:
                durable.persist_raw_fact(payload, _STAMP, 1000)
            assert failure.value.sqlite_errorcode == sqlite3.SQLITE_BUSY
            assert isinstance(failure.value.__context__, ValueError)
            assert durable.read_facts() == ()
            assert [task["state"] for task in durable.collection_tasks()] == ["RUNNING", "RUNNING"]
            with pytest.raises(sqlite3.OperationalError) as blocked_drain:
                durable.close_after_confirmed_exit()
            assert blocked_drain.value.sqlite_errorcode == sqlite3.SQLITE_BUSY
            reader.rollback()
        untouched.update({path: path.read_bytes() for path in (*run.iterdir(), *control.glob("*.proof"))})
        assert untouched[run / "1.raw"] == payload and untouched[run / "1.receipt"]
        assert untouched[run / "2.raw"] == untouched[run / "2.receipt"] == b""
    finally:
        durable.close_after_confirmed_exit()
    assert [task["state"] for task in durable.collection_tasks()] == ["FAILED", "CANCELLED"]
    with closing(sqlite3.connect(leaf / "tasks.sqlite3")) as cold:
        assert cold.execute("SELECT t.task_id,t.state,a.outcome,a.error_code FROM tasks t "
                            "JOIN collection_admissions a USING(task_id) ORDER BY task_id").fetchall() == [
            (first, "FAILED", "FAILED", "HEARTBEAT_CAPTURE_FAILED"),
            (second, "CANCELLED", "CANCELLED", "HEARTBEAT_CAPTURE_FAILED"),
        ]
    with closing(sqlite3.connect(leaf / "history.sqlite3")) as cold:
        assert cold.execute("SELECT task_id,outcome FROM collection_history_index ORDER BY task_id").fetchall() == [
            (first, "FAILED"), (second, "CANCELLED"),
        ]
        assert cold.execute("SELECT COUNT(*) FROM heartbeat_facts").fetchone() == (0,)
    assert all(path.read_bytes() == original for path, original in untouched.items())


def _heartbeat_exit_after_fact(tmp_path, reservation, leaf, guard):
    import os

    with pytest.MonkeyPatch.context() as patch:
        owned, *_ = runtime_site_fixture(patch, tmp_path, (reservation, leaf, guard, [], set()), reuse=True)

        def fping(**kwargs):
            kwargs["process_observer"](_Child())
            payload = json.dumps({"resp": {"host": kwargs["target"], "seq": 1, "rtt": 2.25}}).encode()
            kwargs["persist_timed_output"](payload, _STAMP, kwargs["timeout_ms"])
            return iter(())

        def hard_exit(_site, _admission, **kwargs):
            if kwargs["outcome"] == "OBSERVED":
                os._exit(73)
            raise RuntimeError("Heartbeat hard-exit injection did not reach the verified Fact boundary")

        patch.setattr(adapter, "run_fping_v5_json", fping)
        patch.setattr(adapter, "finish_collection_task", hard_exit)
        application = runtime_hb.prepare_runtime_heartbeat(owned, 11, 22)()
        application.start()
        Event().wait(10)
        raise RuntimeError("Heartbeat hard-exit injection was not reached")


def test_new_runtime_recovers_verified_heartbeat_after_process_exit(monkeypatch, tmp_path, enrolled):
    import multiprocessing
    import sqlite3

    owned, leaf, control, _, _ = runtime_site_fixture(monkeypatch, tmp_path, enrolled)
    owned.register_local_source(11, 22)
    reservation, _, guard, _, _ = enrolled
    child = multiprocessing.get_context("spawn").Process(
        target=_heartbeat_exit_after_fact, args=(tmp_path, reservation, leaf, guard),
    )
    child.start()
    child.join(15)
    try:
        assert child.exitcode == 73
    finally:
        if child.is_alive():
            child.kill()
            child.join(5)
        child.close()

    binding, = control.glob("heartbeat-runtime-*-task-*.proof")
    task_id = int(json.loads(binding.read_bytes())["task_id"])
    with sqlite3.connect(leaf / "tasks.sqlite3") as db:
        assert db.execute("SELECT state FROM tasks WHERE task_id=?", (task_id,)).fetchone() == ("RUNNING",)
    with sqlite3.connect(leaf / "history.sqlite3") as db:
        original_fact, = db.execute("SELECT * FROM heartbeat_facts").fetchall()
        assert db.execute("SELECT count(*) FROM collection_history_index").fetchone() == (0,)

    restarted = runtime.ProductRuntimeAdmission(owned._selection, owned._receipt, "b" * 32)
    assert restarted.collector_guard_drained
    with sqlite3.connect(leaf / "history.sqlite3") as db:
        assert db.execute("SELECT * FROM heartbeat_facts").fetchall() == [original_fact]
        assert db.execute(
            "SELECT task_id,outcome,fact_count,raw_receipt_sha256 FROM collection_history_index",
        ).fetchone() == (task_id, "OBSERVED", 1, original_fact[-1])
    with sqlite3.connect(leaf / "tasks.sqlite3") as db:
        assert db.execute("SELECT state FROM tasks WHERE task_id=?", (task_id,)).fetchone() == ("COMPLETED",)


@pytest.mark.parametrize("later_healthy", [False, True])
@pytest.mark.parametrize("proven_writer", [False, True])
@pytest.mark.parametrize("extended_busy", [False, True])
def test_cold_heartbeat_busy_counts_unconfirmed_without_terminal_write(
    later_healthy, proven_writer, extended_busy,
):
    import sqlite3
    from contextlib import nullcontext
    from types import SimpleNamespace
    from unittest.mock import Mock, patch

    from netconsole.backend import v2_product_runtime_heartbeat_recovery as recovery

    identity = SimpleNamespace(source_id=7, generation_id=11)
    site = SimpleNamespace(site_id=1, transaction_guard=nullcontext)
    writer = "b" * 32 if proven_writer else None
    runtime = SimpleNamespace(
        launch_id="a" * 32, recovered_writer_launch_id=writer, _local_profile_id=8,
        hold_site=lambda **_: nullcontext((site, None, None)),
        hold_local_source=lambda _: nullcontext(identity),
    )
    busy = sqlite3.OperationalError("database is locked")
    busy.sqlite_errorcode = sqlite3.SQLITE_BUSY_SNAPSHOT if extended_busy else sqlite3.SQLITE_BUSY
    blocked = (3, 4, 5, 6, "PRIMARY")
    healthy = (2, 7, 5, 6, "PRIMARY")
    pages = [((blocked,), 3), ((healthy,), None)] if later_healthy else [((blocked,), None)]
    windows = {4: (writer, object()), 7: (writer, object())}
    read_page = Mock(side_effect=pages)
    recover = Mock(side_effect=[busy, "OBSERVED"] if later_healthy else [busy])
    with (
        patch.object(recovery, "hold_profile", return_value=nullcontext((None, None, identity, 8))),
        patch.object(recovery, "read_pending_heartbeat_recovery_page", read_page),
        patch.object(recovery, "_read_writer_windows", return_value=windows) as read_windows,
        patch.object(recovery, "_recover_slot", recover),
        patch.object(recovery, "finish_collection_task") as finish,
    ):
        result = recovery.recover_prior_heartbeat_completions(runtime)
    finish.assert_not_called()
    assert [call.kwargs["before_session_id"] for call in read_page.call_args_list] == (
        [None, 3] if later_healthy else [None]
    )
    assert [call.args[-1] for call in recover.call_args_list] == ([blocked, healthy] if later_healthy else [blocked])
    assert read_windows.call_count == (len(pages) if proven_writer else 0)
    assert result == (int(later_healthy), 1), result
