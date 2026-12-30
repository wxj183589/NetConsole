from __future__ import annotations

from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import closing
from hashlib import sha256
import json
import sqlite3
from threading import Event, Lock
from time import monotonic, time_ns

import pytest
from fastapi.testclient import TestClient

from netconsole.application.rail_transit import (
    v2_persistent_quick_ping_facts as facts,
    v2_persistent_quick_ping_native as native,
    v2_persistent_quick_ping_raw as raw,
    v2_persistent_quick_ping_raw_provision as provision,
    v2_persistent_quick_ping_runner as runner,
)
from netconsole.backend import electron_integer_quick_ping as desktop
from netconsole.backend import v2_persistent_catalog as catalog
from netconsole.backend import v2_product_quick_ping_batch as batch_module
from netconsole.backend.v2_product_local_source import hold_profile
from netconsole.backend.v2_product_quick_ping_batch import ProductQuickPingBatch, _TargetOutcome
from netconsole.backend.v2_product_runtime_quick_ping_recovery import require_retired_resident_quick_ping_terminal
from test_v2_persistent_collector_lease import enrolled as enrolled
from test_v2_product_heartbeat_approval import _wait
from test_v2_product_runtime_heartbeat import runtime_site_fixture


def _require_retired_probe(owned, successor, admitted_from_ns, *, allow_unadmitted=False):
    with (successor.hold_site() as (site, root, _),
          hold_profile(successor) as (control, _, identity, _)):
        owner = {"launch_id": owned.launch_id, "source_id": identity.source_id,
                 "generation_id": identity.generation_id,
                 "plan": {"quick_ping": [{"device_id": 11, "address_id": 22}]}}
        require_retired_resident_quick_ping_terminal(
            successor, site, root, control, owner, admitted_from_ns=admitted_from_ns, allow_unadmitted=allow_unadmitted,
        )


@pytest.mark.parametrize(("during_claim", "busy", "shutdown"), [
    pytest.param(False, False, False, id="before-claim"),
    pytest.param(True, False, False, id="after-claim"),
    pytest.param(False, True, False, id="before-claim-sqlite-busy"),
    pytest.param(False, True, True, id="shutdown-before-claim-sqlite-busy"),
])
def test_direct_quick_ping_stop_settles_original_prelaunch_task(monkeypatch, tmp_path, enrolled, during_claim, busy, shutdown):
    owned, leaf, _, pin, _ = runtime_site_fixture(monkeypatch, tmp_path, enrolled)
    for module in (facts, raw, provision, runner):
        monkeypatch.setattr(module, "pin_persistent_windows_root", pin)
    for module in (raw, provision):
        monkeypatch.setattr(module, "_write_marker_handle", lambda path, data: path.write_bytes(data))
    monkeypatch.setattr(desktop, "runtime_mode", lambda: desktop.RuntimeMode.DESKTOP)
    monkeypatch.setattr(native, "runtime_mode", lambda: desktop.RuntimeMode.DESKTOP)
    paused, stopped, resume = Event(), Event(), Event()
    seam = "_claim_dispatch_under_held_pins" if during_claim else "_publish_pair"
    prelaunch = getattr(runner, seam)
    request_stop = runner._BoundedQuickPingOwner.request_stop

    def pause_after_prelaunch(*args):
        result = prelaunch(*args)
        if not paused.is_set():
            paused.set()
            assert resume.wait(5)
        return result

    def observe_stop(owner):
        result = request_stop(owner)
        stopped.set()
        return result

    def spawn(*_args):
        pytest.fail("Quick Ping must not spawn a child after a prelaunch stop")

    monkeypatch.setattr(runner, seam, pause_after_prelaunch)
    monkeypatch.setattr(runner._BoundedQuickPingOwner, "request_stop", observe_stop)
    monkeypatch.setattr(native, "_spawn_desktop", spawn)
    headers = {"x-netconsole-session": "a" * 32}
    scope = {"site_id": str(owned.enrollment.site_id), "launch_id": owned.launch_id}
    selection = {"device_id": "11", "address_id": "22"}
    base = "/api/v2/integer/"
    with catalog.open_v2_persistent_catalog(
        owned.enrollment, session_token="a" * 32, launch_id=owned.launch_id,
        runtime_admission=owned, live_static_enrollment=owned.live_static_enrollment,
    ) as app, TestClient(app) as client, ThreadPoolExecutor(max_workers=2) as pool, closing(
        sqlite3.connect(leaf / "tasks.sqlite3"),
    ) as db:
        assert client.post(base + "runtime/local-source", params=scope, headers=headers, json=selection).status_code == 200
        start = pool.submit(client.post, base + "quick-ping/start", params=scope, headers=headers, json=selection)
        try:
            assert paused.wait(5), "Quick Ping prelaunch did not start"
            running = client.get(base + "quick-ping/status", params=scope, headers=headers).json()
            identity = {key: running[key] for key in ("task_id", "session_id")}
            task, session = int(identity["task_id"]), int(identity["session_id"])
            if busy:
                db.execute("BEGIN IMMEDIATE")
            if shutdown:
                assert app.state.probe_owned_shutdown() == "pending"
            else:
                stop = pool.submit(client.post, base + "quick-ping/stop", params=scope, headers=headers)
            assert stopped.wait(5), "native owner did not receive the stop request"
        finally:
            resume.set()

        result = start.result(timeout=5)
        assert result.status_code == (503 if busy else 200), result.text
        if not shutdown:
            result = stop.result(timeout=5)
            assert result.status_code == 200, result.text
            assert result.json()["status"] == ("drain_unconfirmed" if busy else "cancelled")
        if busy:
            assert db.execute("SELECT state FROM tasks WHERE task_id=?", (task,)).fetchone() == ("ADMITTED",)
            db.rollback()
            if shutdown:
                assert app.state.probe_owned_shutdown() == "closed"
            else:
                result = client.post(base + "quick-ping/stop", params=scope, headers=headers)
                assert result.status_code == 200, result.text
                assert result.json()["status"] == "cancelled"

        outcome = client.get(base + "quick-ping/status", params=scope, headers=headers).json()
        assert outcome["status"] == "cancelled" and outcome["raw_records"] == 0
        assert {key: outcome[key] for key in identity} == identity
        persisted = "CANCELLED" if during_claim else "PREPARATION_ABANDONED"
        assert db.execute("SELECT state FROM tasks WHERE task_id=?", (task,)).fetchone() == (persisted,)
        assert db.execute(
            "SELECT task_id,session_id FROM quick_ping_admissions JOIN sessions USING (session_id)",
        ).fetchall() == [(task, session)]
        assert db.execute("SELECT session_id FROM sessions WHERE task_id=?", (task,)).fetchall() == [(session,)]
        with closing(sqlite3.connect(leaf / "history.sqlite3")) as history:
            assert history.execute("SELECT outcome FROM collection_history_index WHERE task_id=?", (task,)).fetchall() == (
                [("CANCELLED",)] if during_claim else []
            )
        assert owned.collector_guard_drained
        if not during_claim and not busy:
            health = client.post(
                base + "catalog/site-storage/health", headers=headers,
                params={"site_id": scope["site_id"], "requested_launch_id": scope["launch_id"]},
                json={"confirmed": True},
            )
            assert health.status_code == 200, health.text
            assert [(item["domain"], item["status"]) for item in health.json()["databases"]] == [
                (domain, "OK") for domain in ("static", "dynamic", "tasks", "history")
            ]


@pytest.mark.parametrize("entry", ["direct", "batch"])
@pytest.mark.parametrize("fault", ["verified-prefix", "empty-prefix", "damaged-receipt", "busy-after-commit", "unproven-exit",
                                   "verified-prefix-cutover"])
def test_native_quick_ping_deadline_settles_exact_task(monkeypatch, tmp_path, enrolled, entry, fault):
    cutover = fault == "verified-prefix-cutover"
    verified_prefix = cutover or fault == "verified-prefix"
    owned, leaf, control, pin, _ = runtime_site_fixture(monkeypatch, tmp_path, enrolled, writable_receipt=cutover)
    for module in (facts, raw, provision, runner):
        monkeypatch.setattr(module, "pin_persistent_windows_root", pin)
    for module in (raw, provision):
        monkeypatch.setattr(module, "_write_marker_handle", lambda path, data: path.write_bytes(data))
    monkeypatch.setattr(desktop, "runtime_mode", lambda: desktop.RuntimeMode.DESKTOP)
    monkeypatch.setattr(native, "runtime_mode", lambda: desktop.RuntimeMode.DESKTOP)
    payload = b"one original probe before the native deadline\n"
    launches = []
    busy = fault == "busy-after-commit"
    exit_confirmed = fault != "unproven-exit"
    finish_collection_task = facts.finish_collection_task

    def settle(*args, **kwargs):
        finish_collection_task(*args, **kwargs)
        if busy:
            error = sqlite3.OperationalError("injected SQLITE_BUSY after Quick Ping deadline commit")
            error.sqlite_errorcode = sqlite3.SQLITE_BUSY
            raise error

    monkeypatch.setattr(facts, "finish_collection_task", settle)

    class Child:
        def records(self):
            if fault != "empty-prefix":
                yield payload, "2026-12-28T12:00:00.000+00:00", 100
            if fault == "damaged-receipt":
                receipt, = (leaf / "raw" / "quick_ping").glob("*/1.receipt")
                receipt.write_bytes(b"{}")
            raise runner._QuickPingNativeDeadline("injected Quick Ping output deadline")

        def finish(self):
            return -1 if exit_confirmed else None

        def request_stop(self):
            pass

    def spawn(*args):
        launches.append(args)
        return Child()

    monkeypatch.setattr(native, "_spawn_desktop", spawn)
    headers = {"x-netconsole-session": "a" * 32}
    scope = {"site_id": str(owned.enrollment.site_id), "launch_id": owned.launch_id}
    source_target = {"device_id": "11", "address_id": "22"}
    target = {"device_id": "33", "address_id": "23"} if cutover else source_target
    base = "/api/v2/integer/"
    route = base + ("quick-ping/batch" if entry == "batch" else "quick-ping")
    request = {"targets": [target]} if entry == "batch" else target
    expected_failure = verified_prefix or fault in {"busy-after-commit", "unproven-exit"}
    admitted_from_ns = time_ns()
    with catalog.open_v2_persistent_catalog(
        owned.enrollment, session_token="a" * 32, launch_id=owned.launch_id,
        runtime_admission=owned, live_static_enrollment=owned.live_static_enrollment,
    ) as app, TestClient(app) as client:
        assert client.post(base + "runtime/local-source", params=scope, headers=headers, json=source_target).status_code == 200
        original_current = (leaf / "dynamic.sqlite3").read_bytes()
        needs_retry = busy or not exit_confirmed
        try:
            result = client.post(route + "/start", params=scope, headers=headers, json=request)
            assert result.status_code == (200 if entry == "batch" or verified_prefix else 503), result.text
            status = client.get(route + "/status", params=scope, headers=headers).json()
            observed = status["items"][0] if entry == "batch" else status
            task, session = int(observed["task_id"]), int(observed["session_id"])
            assert observed["raw_records"] == (0 if fault == "empty-prefix" else 1)
            folder = leaf / "raw" / "quick_ping" / f"task-{task}-session-{session}"
            original_raw = {path.name: path.read_bytes() for path in folder.iterdir()}
            assert original_raw["1.raw"] == (b"" if fault == "empty-prefix" else payload)
            exact_task = {**scope, "session_id": str(session), "operation": "QUICK_PING"}
            history_query = {**scope, "task_id": str(task), "session_id": str(session)}
            raw_route = base + f"quick-ping/history/{task}/raw"
            receipt_digest = sha256(original_raw["1.receipt"]).hexdigest()
            raw_query = {**scope, "session_id": str(session), "probe_sequence": 0, "receipt_sha256": receipt_digest}
            if needs_retry:
                assert status["status"] == "drain_unconfirmed"
                if not exit_confirmed:
                    assert client.get(route + "/history", params=history_query, headers=headers).status_code in {403, 503}
                    assert client.get(raw_route, params=raw_query, headers=headers).status_code in {403, 503}
                    with closing(sqlite3.connect(leaf / "tasks.sqlite3")) as db:
                        assert db.execute("SELECT state FROM tasks WHERE task_id=?", (task,)).fetchone() == ("DISPATCH_CLAIMED",)
        finally:
            busy = False
            exit_confirmed = True
        if needs_retry:
            stop = client.post(base + f"unattended/tasks/{task}/cancel", params=exact_task, headers=headers)
            assert stop.status_code == 200 and stop.json()["drain"] == "DRAINED", stop.text
            status = client.get(route + "/status", params=scope, headers=headers).json()
        if entry == "batch":
            assert status["status"] == "partial"
            assert status["items"][0]["state"] == ("FAILED" if expected_failure else "FAILED_UNCONFIRMED")
        else:
            assert status["status"] == "failed"
            assert status.get("reason") == ("QUICK_PING_NATIVE_DEADLINE" if expected_failure else None)
        tasks = client.get(base + "unattended/tasks", params=scope, headers=headers)
        assert tasks.status_code == 200, tasks.text
        expected_state = "FAILED" if expected_failure else "DISPATCH_CLAIMED"
        if entry == "batch":
            row, = [row for row in tasks.json()["quick_ping_batch_tasks"] if int(row["task_id"]) == task]
            assert (int(row["session_id"]), row["state"], row["individual_cancel_available"]) == (session, expected_state, False)
        else:
            evidence = tasks.json()["quick_ping_task"]
            assert evidence["status"] == "READ"
            assert evidence["task"] == {
                "task_id": task, "session_id": session, "persisted_state": expected_state,
                "fact_evidence": "NOT_COMPLETED", "verified_facts": None,
            }
        assert {path.name: path.read_bytes() for path in folder.iterdir()} == original_raw
        assert (leaf / "dynamic.sqlite3").read_bytes() == original_current
        assert owned.collector_guard_drained and len(launches) == 1
        with closing(sqlite3.connect(leaf / "tasks.sqlite3")) as db:
            assert db.execute("SELECT state FROM tasks WHERE task_id=?", (task,)).fetchone() == (expected_state,)
            assert db.execute("SELECT error_code FROM collection_admissions WHERE task_id=?", (task,)).fetchone() == (
                "QUICK_PING_NATIVE_DEADLINE" if expected_failure else None,
            )
        with closing(sqlite3.connect(leaf / "history.sqlite3")) as db:
            assert db.execute("SELECT session_id, outcome, fact_count FROM collection_history_index WHERE task_id=?", (task,)).fetchall() == (
                [(session, "FAILED", None)] if expected_failure else []
            )
            assert db.execute("SELECT COUNT(*) FROM quick_ping_facts WHERE session_id=?", (session,)).fetchone() == (0,)

        history = client.get(route + "/history", params=history_query, headers=headers)
        download = client.get(raw_route, params=raw_query, headers=headers)
        if not expected_failure:
            assert history.status_code in {403, 503}
            assert download.status_code in {403, 503}
            return
        assert history.status_code == 200, history.text
        assert history.json()["facts"] == []
        assert history.json()["reason"] == "QUICK_PING_NATIVE_DEADLINE"
        assert history.json()["raw_receipts"] == [{"sequence": 0, "received_at": "2026-12-28T12:00:00.000+00:00",
                                                  "receipt_sha256": receipt_digest}]
        assert download.status_code == 200 and download.content == payload
        assert download.headers["X-NetConsole-Raw-Receipt-SHA256"] == receipt_digest
        assert download.headers["X-NetConsole-Raw-Payload-SHA256"] == sha256(payload).hexdigest()
        if not verified_prefix:
            return
        assert client.get(raw_route, params=raw_query).status_code == 401
        for mismatch in ({"receipt_sha256": "e" * 64}, {"probe_sequence": 1}, {"session_id": str(session + 1)},
                         {"prior_launch_id": "f" * 32}):
            assert client.get(raw_route, params=raw_query | mismatch, headers=headers).status_code in {403, 503}
        assert client.get(route + "/history", params=history_query | {"session_id": str(session + 1)},
                          headers=headers).status_code in {403, 503}
        empty_page = client.get(base + "quick-ping/history", params=history_query | {"after_probe_sequence": 0},
                                headers=headers)
        assert empty_page.status_code == 200
        assert (empty_page.json()["raw_receipts"], empty_page.json()["has_more"], empty_page.json()["next_cursor"]) == ([], False, None)

    successor = type(owned)(owned._selection, owned._receipt, "b" * 32)
    successor._recovered_writer_launch_id = owned.launch_id

    def require_terminal():
        _require_retired_probe(owned, successor, admitted_from_ns, allow_unadmitted=True)

    require_terminal()
    with catalog.open_v2_persistent_catalog(
        successor.enrollment, session_token="a" * 32, launch_id=successor.launch_id,
        runtime_admission=successor, live_static_enrollment=successor.live_static_enrollment,
    ) as app, TestClient(app) as client:
        capture_scope = {"launch_id": successor.launch_id, "prior_launch_id": owned.launch_id}
        cold_history = client.get(base + "quick-ping/history", params=history_query | capture_scope, headers=headers)
        assert cold_history.status_code == 200 and cold_history.json()["raw_receipts"] == history.json()["raw_receipts"]
        cold_download = client.get(raw_route, params=raw_query | capture_scope, headers=headers)
        assert cold_download.status_code == 200 and cold_download.content == payload
        task_page = client.get(base + "tasks/history", headers=headers, params={
            "site_id": scope["site_id"], "requested_launch_id": successor.launch_id, "operation": "QUICK_PING", "state": "FAILED",
        })
        assert task_page.status_code == 200, task_page.text
        saved_task, = task_page.json()["items"]
        assert (saved_task["task_id"], saved_task["session_id"], saved_task["quick_ping_deadline_capture_launch_id"],
                saved_task["quick_ping_fact_evidence"], saved_task["fact_count"]) == (task, session, owned.launch_id, None, None)
        if cutover:
            change_route = base + "catalog/devices/33/change-primary-address"
            change_scope = {"site_id": scope["site_id"], "requested_launch_id": successor.launch_id}
            change = {"expected_primary_address_id": "23", "expected_primary_address": "192.0.2.3",
                      "replacement_primary_address": "192.0.2.103"}
            static_before = (leaf / "static.sqlite3").read_bytes()

            def reject_cutover(database, damage, restore, *, damage_args=(task,), restore_args=(task,)):
                with closing(sqlite3.connect(leaf / f"{database}.sqlite3")) as db, db:
                    assert db.execute(damage, damage_args).rowcount == 1
                try:
                    rejected = client.post(change_route, params=change_scope, headers=headers, json=change)
                    assert rejected.status_code == 409, rejected.text
                    assert (leaf / "static.sqlite3").read_bytes() == static_before
                finally:
                    with closing(sqlite3.connect(leaf / f"{database}.sqlite3")) as db, db:
                        assert db.execute(restore, restore_args).rowcount == 1

            reject_cutover("tasks", "UPDATE collection_admissions SET error_code='UNCONFIRMED' WHERE task_id=?",
                           "UPDATE collection_admissions SET error_code='QUICK_PING_NATIVE_DEADLINE' WHERE task_id=?")
            reject_cutover("history", "UPDATE collection_history_index SET observed_at_ns=observed_at_ns+1 WHERE task_id=?",
                           "UPDATE collection_history_index SET observed_at_ns=observed_at_ns-1 WHERE task_id=?")
            reject_cutover("tasks", "UPDATE quick_ping_admissions SET address_id=address_id+1 WHERE session_id=?",
                           "UPDATE quick_ping_admissions SET address_id=address_id-1 WHERE session_id=?",
                           damage_args=(session,), restore_args=(session,))
            reject_cutover("tasks", "DELETE FROM quick_ping_runtime_origins WHERE task_id=?",
                           "INSERT INTO quick_ping_runtime_origins(task_id,session_id,launch_id) VALUES (?,?,?)",
                           restore_args=(task, session, owned.launch_id))
            with closing(sqlite3.connect(leaf / "tasks.sqlite3")) as db:
                original_admission = db.execute("SELECT * FROM collection_admissions WHERE task_id=?", (task,)).fetchone()
            placeholders = ",".join("?" for _ in original_admission)
            reject_cutover("tasks", "DELETE FROM collection_admissions WHERE task_id=?",
                           f"INSERT INTO collection_admissions VALUES ({placeholders})", restore_args=original_admission)

            changed = client.post(change_route, params=change_scope, headers=headers, json=change)
            assert changed.status_code == 200, changed.text
            new_id = str(changed.json()["address_id"])
            assert new_id != target["address_id"]
            assert (leaf / "dynamic.sqlite3").read_bytes() == original_current
            retained = client.get(raw_route, params=raw_query | capture_scope, headers=headers)
            assert retained.status_code == 200 and retained.content == payload
            preview = base + "quick-ping/target"
            target_scope = scope | {"launch_id": successor.launch_id, "device_id": target["device_id"]}
            assert client.get(preview, params=target_scope | {"address_id": target["address_id"]}, headers=headers).status_code == 403
            next_target = client.get(preview, params=target_scope | {"address_id": new_id}, headers=headers)
            assert next_target.status_code == 200 and next_target.json()["address"] == change["replacement_primary_address"]
            next_selection = target | {"address_id": new_id}
            next_run = client.post(route + "/start", params=scope | {"launch_id": successor.launch_id}, headers=headers,
                                   json={"targets": [next_selection]} if entry == "batch" else next_selection)
            assert next_run.status_code == 200, next_run.text
            assert len(launches) == 2 and launches[-1][0] == change["replacement_primary_address"]
            assert (leaf / "dynamic.sqlite3").read_bytes() == original_current
            return
        origin, = control.glob("quick-ping-runtime-*-origin.proof")
        original_origin = origin.read_bytes()
        forged_origin = json.loads(original_origin)
        forged_origin["generation_id"] += 1
        origin.write_bytes(json.dumps(forged_origin, sort_keys=True, separators=(",", ":")).encode())
        assert client.get(raw_route, params=raw_query | capture_scope, headers=headers).status_code == 403
        with pytest.raises(PermissionError, match="origin differs from the recovered writer scope"):
            require_terminal()
        origin.write_bytes(original_origin)
        (folder / "1.raw").write_bytes(b"Raw no longer matches its original receipt")
        assert client.get(raw_route, params=raw_query | capture_scope, headers=headers).status_code == 403
        with pytest.raises(PermissionError, match="receipt differs from its original probe"):
            require_terminal()
        (folder / "1.raw").write_bytes(b"")
        (folder / "1.receipt").write_bytes(b"")
        with pytest.raises(PermissionError, match="no matching verified Raw receipt"):
            require_terminal()
        (folder / "1.raw").write_bytes(original_raw["1.raw"])
        (folder / "1.receipt").write_bytes(original_raw["1.receipt"])
        with closing(sqlite3.connect(leaf / "tasks.sqlite3")) as db, db:
            db.execute("UPDATE collection_admissions SET error_code='QUICK_PING_UNCONFIRMED' WHERE task_id=?", (task,))
        with pytest.raises(PermissionError, match="lacks a verified terminal Task"):
            require_terminal()

@pytest.mark.parametrize("during_claim,cycle_stop,syslog_busy", [
    pytest.param(False, False, False, id="raw-preflight-exact-task-stop"),
    pytest.param(True, False, False, id="dispatch-claim-exact-task-stop"),
    pytest.param(False, True, False, id="raw-preflight-ground-cycle-stop"),
    pytest.param(True, True, False, id="dispatch-claim-ground-cycle-stop"),
    pytest.param(False, True, True, id="ground-cycle-stop-independent-syslog-busy"),
])
def test_exact_batch_cancel_before_native_launch_never_starts_child(
    monkeypatch, tmp_path, enrolled, during_claim, cycle_stop, syslog_busy,
):
    owned, leaf, _, pin, _ = runtime_site_fixture(monkeypatch, tmp_path, enrolled)
    for module in (facts, raw, provision, runner):
        monkeypatch.setattr(module, "pin_persistent_windows_root", pin)
    for module in (raw, provision):
        monkeypatch.setattr(module, "_write_marker_handle", lambda path, data: path.write_bytes(data))
    monkeypatch.setattr(desktop, "runtime_mode", lambda: desktop.RuntimeMode.DESKTOP)
    monkeypatch.setattr(native, "runtime_mode", lambda: desktop.RuntimeMode.DESKTOP)
    paused, resume = Event(), Event()
    publish_pair = runner._publish_pair
    launches = []
    admitted_from_ns = time_ns()

    def pause_after(operation):
        def paused_operation(*args):
            result = operation(*args)
            if not paused.is_set():
                paused.set()
                assert resume.wait(5)
            return result
        return paused_operation

    class Child:
        def request_stop(self):
            pass

        def records(self):
            return iter(())

        def finish(self):
            return 0

    def spawn(*args):
        launches.append(args)
        return Child()

    if during_claim:
        monkeypatch.setattr(runner, "_claim_dispatch_under_held_pins", pause_after(runner._claim_dispatch_under_held_pins))
    else:
        monkeypatch.setattr(runner, "_publish_pair", pause_after(publish_pair))
    monkeypatch.setattr(native, "_spawn_desktop", spawn)
    headers = {"x-netconsole-session": "a" * 32}
    scope = {"site_id": str(owned.enrollment.site_id), "launch_id": owned.launch_id}
    selection = {"device_id": "11", "address_id": "22"}
    base = "/api/v2/integer/"
    with catalog.open_v2_persistent_catalog(
        owned.enrollment, session_token="a" * 32, launch_id=owned.launch_id,
        runtime_admission=owned, live_static_enrollment=owned.live_static_enrollment,
    ) as app, TestClient(app) as client, ThreadPoolExecutor(max_workers=1) as pool:
        assert client.post(base + "runtime/local-source", params=scope, headers=headers, json=selection).status_code == 200
        batch_status_path = base + "quick-ping/batch/status"
        ground_status_path = base + "unattended/status"
        if cycle_stop:
            started = client.post(base + "unattended/start", params=scope, headers=headers, json={
                "quick_ping_targets": [selection], "heartbeat_targets": [], "syslog": False,
                "syslog_revision": None, "period_seconds": 20,
            })
            assert started.status_code == 202, started.text
            plan = {"generation": started.json()["cycle"]["generation"]}
            cycle_stop_path = base + "unattended/cycle/stop"
        else:
            future = pool.submit(client.post, base + "quick-ping/batch/start", params=scope, headers=headers,
                                 json={"targets": [selection]})
        try:
            assert paused.wait(5), "native preflight did not start"
            status = client.get(batch_status_path, params=scope, headers=headers).json()
            item, = status["items"]
            cancel_path = base + f"unattended/tasks/{item['task_id']}/cancel"
            cancel_scope = {**scope, "session_id": item["session_id"], "operation": "QUICK_PING"}
            if cycle_stop:
                accepted = client.post(cycle_stop_path, params=scope, headers=headers, json=plan)
                assert accepted.status_code == 202, accepted.text
                assert accepted.json()["cycle"]["local_stop_pending"]
            else:
                accepted = client.post(cancel_path, params=cancel_scope, headers=headers)
                assert accepted.status_code == 202, accepted.text
                assert accepted.json()["state"] == ("DISPATCH_CLAIMED" if during_claim else "ADMITTED")
        finally:
            resume.set()
        if cycle_stop:
            _wait(lambda: not client.get(ground_status_path, params=scope, headers=headers).json()["cycle"]["active"])
            if syslog_busy:
                # The independent status route holds the Syslog lock without
                # acquiring a listener. The selected batch has already drained.
                assert owned.collector_guard_drained
                status_entered, release_status = Event(), Event()
                refresh = catalog.ProductRuntimeSyslog.refresh_idle_config

                def pause_status(application):
                    status_entered.set()
                    assert release_status.wait(8)
                    return refresh(application)

                monkeypatch.setattr(catalog.ProductRuntimeSyslog, "refresh_idle_config", pause_status)
                status_request = pool.submit(client.get, base + "syslog/status", params=scope, headers=headers)
                try:
                    assert status_entered.wait(5)
                    drained = client.post(cycle_stop_path, params=scope, headers=headers, json=plan)
                    assert not status_request.done()
                    assert drained.status_code == 200, drained.text
                    assert drained.json()["aggregate_start_available"]
                    assert not drained.json()["aggregate_reserved_owners"]
                    assert drained.json()["cycle"]["state"] == "STOPPED"
                finally:
                    release_status.set()
                assert status_request.result(timeout=5).status_code == 200
            else:
                drained = client.post(cycle_stop_path, params=scope, headers=headers, json=plan)
            assert drained.status_code == 200, drained.text
            reopened = client.get(ground_status_path, params=scope, headers=headers).json()
            assert reopened["state"] == "OPEN" and not reopened["terminal_for_launch"]
            assert reopened["aggregate_start_available"] and not reopened["cycle"]["local_stop_pending"]
            assert reopened["cycle"]["state"] == "STOPPED"
            assert reopened["cycle"]["last_results"] == [{"owner": "quick_ping", "status": "CANCELLED"}]
            assert reopened["owners"]["quick_ping"]["state"] == "STOPPED"
            completed = client.get(batch_status_path, params=scope, headers=headers)
            assert completed.json()["status"] == "cancelled"
            assert not completed.json()["drain_unconfirmed"]
        else:
            completed = future.result(timeout=5)
        assert completed.status_code == 200, completed.text
        assert not launches, "an already-cancelled probe must not launch a native child"
        item, = completed.json()["items"]
        assert item["state"] == "CANCELLED" and item["raw_records"] == 0, (item["reason"], item["persisted_state"])
        persisted = "CANCELLED" if during_claim else "PREPARATION_ABANDONED"
        assert item["persisted_state"] == persisted
        cancelled = client.post(cancel_path, params=cancel_scope, headers=headers)
        assert cancelled.status_code == 200 and cancelled.json()["drain"] == "DRAINED", cancelled.text
        assert cancelled.json()["state"] == persisted and cancelled.json()["native_outcome"] == "CANCELLED"
        assert owned.collector_guard_drained
        with sqlite3.connect(leaf / "tasks.sqlite3") as db:
            assert db.execute("SELECT state FROM tasks WHERE task_id=?", (int(item["task_id"]),)).fetchone() == (persisted,)
        with sqlite3.connect(leaf / "history.sqlite3") as db:
            history = db.execute("SELECT outcome,fact_count FROM collection_history_index WHERE task_id=?",
                                 (int(item["task_id"]),)).fetchall()
            assert history == ([("CANCELLED", None)] if during_claim else [])

    successor = type(owned)(owned._selection, owned._receipt, "b" * 32)
    successor._recovered_writer_launch_id = owned.launch_id
    _require_retired_probe(owned, successor, admitted_from_ns, allow_unadmitted=True)
    if during_claim:
        with pytest.raises(PermissionError, match="interruption differs from its terminal admission"):
            _require_retired_probe(owned, successor, admitted_from_ns)
    else:
        with pytest.raises(PermissionError, match="preparation already has a Raw allocation"):
            _require_retired_probe(owned, successor, admitted_from_ns)
        folder = leaf / "raw" / "quick_ping" / f"task-{item['task_id']}-session-{item['session_id']}"
        (folder / "1.raw").write_bytes(b"unconfirmed abandoned preparation bytes")
        with pytest.raises(PermissionError, match="unconfirmed Raw tail"):
            _require_retired_probe(owned, successor, admitted_from_ns, allow_unadmitted=True)


@pytest.mark.parametrize("cause", [None, "receipt", "occupied-tail", "exit", "exit-incomplete", "exit-immediate"])
def test_quick_ping_cancellation_requires_exact_raw_and_exit(monkeypatch, tmp_path, enrolled, cause):
    owned, leaf, _, pin, _ = runtime_site_fixture(monkeypatch, tmp_path, enrolled)
    for module in (facts, raw, provision, runner):
        monkeypatch.setattr(module, "pin_persistent_windows_root", pin)
    for module in (raw, provision):
        monkeypatch.setattr(module, "_write_marker_handle", lambda path, data: path.write_bytes(data))
    monkeypatch.setattr(desktop, "runtime_mode", lambda: desktop.RuntimeMode.DESKTOP)
    monkeypatch.setattr(native, "runtime_mode", lambda: desktop.RuntimeMode.DESKTOP)
    record_saved, stop_child, drain_records, recover_exit = Event(), Event(), Event(), Event()
    launches = []
    delayed_exit = cause in {"exit", "exit-incomplete"}
    immediate_retry = cause == "exit-immediate"
    finish_calls = 0
    admitted_from_ns = time_ns()

    class Child:
        def request_stop(self):
            stop_child.set()

        def records(self):
            yield b"finite raw evidence", "2026-12-28T12:00:00.000+00:00", 100
            record_saved.set()
            assert stop_child.wait(5)
            assert drain_records.wait(5)
            if cause == "exit-incomplete":
                raise OSError("pipe closed before EOF")

        def finish(self):
            nonlocal finish_calls
            finish_calls += 1
            if immediate_retry and finish_calls == 1:
                return None
            return None if delayed_exit and not recover_exit.is_set() else 0

    def spawn(*args):
        launches.append(args)
        return Child()

    monkeypatch.setattr(native, "_spawn_desktop", spawn)
    headers = {"x-netconsole-session": "a" * 32}
    scope = {"site_id": str(owned.enrollment.site_id), "launch_id": owned.launch_id}
    selection = {"device_id": "11", "address_id": "22"}
    base = "/api/v2/integer/"
    with catalog.open_v2_persistent_catalog(
        owned.enrollment, session_token="a" * 32, launch_id=owned.launch_id,
        runtime_admission=owned, live_static_enrollment=owned.live_static_enrollment,
    ) as app, TestClient(app) as client, ThreadPoolExecutor(max_workers=1) as pool:
        assert client.post(base + "runtime/local-source", params=scope, headers=headers, json=selection).status_code == 200
        future = pool.submit(client.post, base + "quick-ping/batch/start", params=scope, headers=headers,
                             json={"targets": [selection]})
        try:
            assert record_saved.wait(5)
            item, = client.get(base + "quick-ping/batch/status", params=scope, headers=headers).json()["items"]
            task_id, session_id = int(item["task_id"]), int(item["session_id"])
            cancel_scope = {**scope, "session_id": str(session_id), "operation": "QUICK_PING"}
            cancel_path = base + f"unattended/tasks/{task_id}/cancel"
            wrong_scope = {**cancel_scope, "session_id": str(session_id + 1)}
            assert client.post(cancel_path, params=wrong_scope, headers=headers).status_code == 403
            assert not stop_child.is_set()
            folder = leaf / "raw" / "quick_ping" / f"task-{task_id}-session-{session_id}"
            if cause == "receipt":
                (folder / "1.receipt").write_bytes(b"{}")
            if cause == "occupied-tail":
                (folder / "2.raw").write_bytes(b"unreceipted evidence")
            saved = {path: path.read_bytes() for path in folder.iterdir()}
            accepted = client.post(cancel_path, params=cancel_scope, headers=headers)
            assert accepted.status_code == 202, accepted.text
            assert accepted.json()["state"] == "DISPATCH_CLAIMED"
            drain_records.set()
            completed = future.result(timeout=5)
            assert completed.status_code == 200, completed.text
            final, = completed.json()["items"]
            assert (int(final["task_id"]), int(final["session_id"])) == (task_id, session_id)
            assert final["raw_records"] == 1 and final["facts"] is None
            assert (folder / "1.raw").read_bytes() == b"finite raw evidence"
            assert {path: path.read_bytes() for path in folder.iterdir()} == saved
            persisted = "CANCELLED" if cause is None or immediate_retry else "DISPATCH_CLAIMED"
            if delayed_exit:
                assert final["state"] == "DRAIN_UNCONFIRMED" and final["persisted_state"] is None
                pending = client.post(cancel_path, params=cancel_scope, headers=headers)
                assert pending.status_code == 202 and pending.json()["state"] == "DISPATCH_CLAIMED", pending.text
                recover_exit.set()
            else:
                assert final["state"] == ("CANCELLED" if persisted == "CANCELLED" else "FAILED_UNCONFIRMED")
                assert final["persisted_state"] == persisted
            with sqlite3.connect(leaf / "tasks.sqlite3") as db:
                assert db.execute("SELECT state FROM tasks WHERE task_id=?", (task_id,)).fetchone() == (persisted,)
            with sqlite3.connect(leaf / "history.sqlite3") as db:
                assert db.execute("SELECT session_id,outcome,fact_count FROM collection_history_index WHERE task_id=?",
                                  (task_id,)).fetchall() == ([(session_id, "CANCELLED", None)] if persisted == "CANCELLED" else [])
                assert db.execute("SELECT count(*) FROM quick_ping_facts WHERE session_id=?", (session_id,)).fetchone() == (0,)
            retry = client.post(cancel_path, params=cancel_scope, headers=headers)
            recovered_state = "CANCELLED" if cause == "exit" else persisted
            assert retry.status_code == 200 and retry.json()["state"] == recovered_state, retry.text
            assert retry.json()["drain"] == "DRAINED" and len(launches) == 1
            if delayed_exit:
                repeated = client.post(cancel_path, params=cancel_scope, headers=headers)
                assert repeated.status_code == 200 and repeated.json() == retry.json()
                assert {path: path.read_bytes() for path in folder.iterdir()} == saved
                with closing(sqlite3.connect(leaf / "tasks.sqlite3")) as db:
                    rows = db.execute("SELECT state FROM tasks WHERE task_id=?", (task_id,)).fetchall()
                    assert rows == [(recovered_state,)]
                with closing(sqlite3.connect(leaf / "history.sqlite3")) as db:
                    rows = db.execute(
                        "SELECT session_id,outcome,fact_count FROM collection_history_index WHERE task_id=?", (task_id,),
                    ).fetchall()
                    assert rows == ([(session_id, "CANCELLED", None)] if cause == "exit" else [])
                    count = db.execute("SELECT count(*) FROM quick_ping_facts WHERE session_id=?", (session_id,)).fetchone()
                    assert count == (0,)
        finally:
            stop_child.set()
            drain_records.set()
            recover_exit.set()

    successor = type(owned)(owned._selection, owned._receipt, "b" * 32)
    successor._recovered_writer_launch_id = owned.launch_id
    if recovered_state == "CANCELLED":
        _require_retired_probe(owned, successor, admitted_from_ns, allow_unadmitted=True)
        (folder / "2.raw").write_bytes(b"unreceipted evidence after terminal commit")
        with pytest.raises(PermissionError, match="unconfirmed Raw tail"):
            _require_retired_probe(owned, successor, admitted_from_ns, allow_unadmitted=True)
    else:
        with pytest.raises(PermissionError, match="lacks its terminal History record"):
            _require_retired_probe(owned, successor, admitted_from_ns, allow_unadmitted=True)


@pytest.mark.parametrize(("entry", "fault"), [
    ("direct", "corrupt_raw"),
    ("direct", "rollback"),
    ("direct", "after_commit"),
    ("direct", "late_exit_after_commit"),
    ("direct", "late_cleanup_after_commit"),
    ("direct", "shutdown_rollback"),
    ("batch", "rollback"),
    ("batch", "after_commit"),
    ("batch", "post_commit_readback"),
    ("batch", "late_exit_after_commit"),
    ("batch", "late_cleanup_after_commit"),
    ("batch", "shutdown_rollback"),
])
def test_quick_ping_cancellation_preserves_original_evidence(monkeypatch, tmp_path, enrolled, entry, fault):
    from netconsole.repositories import v2_persistent_collection_tasks as collection_tasks
    owned, leaf, _, pin, _ = runtime_site_fixture(monkeypatch, tmp_path, enrolled)
    for module in (facts, raw, provision, runner):
        monkeypatch.setattr(module, "pin_persistent_windows_root", pin)
    for module in (raw, provision):
        monkeypatch.setattr(module, "_write_marker_handle", lambda path, data: path.write_bytes(data))
    monkeypatch.setattr(desktop, "runtime_mode", lambda: desktop.RuntimeMode.DESKTOP)
    monkeypatch.setattr(native, "runtime_mode", lambda: desktop.RuntimeMode.DESKTOP)
    raw_saved, child_stopped, drain = Event(), Event(), Event()
    terminal_entered, terminal_resume = Event(), Event()
    late_exit = fault in {"late_exit_after_commit", "late_cleanup_after_commit"}
    recover_exit = Event()
    payload = b"finite Quick Ping raw evidence"
    launches = []
    terminal_attempts = []
    busy = True
    terminal_committed = False
    commit = collection_tasks._commit_collection_finish
    finish = facts.finish_collection_task
    read_task = batch_module.read_persisted_quick_ping_task_state

    def inject_busy():
        error = sqlite3.OperationalError("injected SQLite BUSY during cancellation")
        error.sqlite_errorcode = sqlite3.SQLITE_BUSY
        raise error

    def commit_terminal(db, site, admission, **kwargs):
        commit(db, site, admission, **kwargs)
        if kwargs["outcome"] == "CANCELLED" and fault in {"rollback", "shutdown_rollback"} and busy:
            assert db.in_transaction
            inject_busy()

    def finish_terminal(site, admission, **kwargs):
        nonlocal terminal_committed
        if kwargs["outcome"] == "CANCELLED":
            terminal_attempts.append(admission)
            if fault == "shutdown_rollback" and len(terminal_attempts) == 1:
                terminal_entered.set()
                assert terminal_resume.wait(8)
        finish(site, admission, **kwargs)
        if kwargs["outcome"] == "CANCELLED":
            terminal_committed = True
        if kwargs["outcome"] == "CANCELLED" and (fault == "after_commit" or late_exit) and busy:
            inject_busy()

    def read_task_after_finish(approval):
        if fault == "post_commit_readback" and terminal_committed and busy:
            inject_busy()
        return read_task(approval)

    monkeypatch.setattr(collection_tasks, "_commit_collection_finish", commit_terminal)
    monkeypatch.setattr(facts, "finish_collection_task", finish_terminal)
    monkeypatch.setattr(batch_module, "read_persisted_quick_ping_task_state", read_task_after_finish)

    class Child:
        def request_stop(self):
            child_stopped.set()

        def records(self):
            yield payload, "2026-12-28T12:00:00.000+00:00", 100
            raw_saved.set()
            assert child_stopped.wait(5)
            assert drain.wait(5)

        def finish(self):
            if late_exit and not recover_exit.is_set():
                if fault == "late_cleanup_after_commit":
                    raise OSError("transient stdout cleanup failure")
                return None
            return 0

    def spawn(*args):
        launches.append(args)
        return Child()

    monkeypatch.setattr(native, "_spawn_desktop", spawn)
    headers = {"x-netconsole-session": "a" * 32}
    scope = {"site_id": str(owned.enrollment.site_id), "launch_id": owned.launch_id}
    selection = {"device_id": "11", "address_id": "22"}
    base = "/api/v2/integer/"
    route = base + ("quick-ping/batch" if entry == "batch" else "quick-ping")
    request_body = {"targets": [selection]} if entry == "batch" else selection
    with catalog.open_v2_persistent_catalog(
        owned.enrollment, session_token="a" * 32, launch_id=owned.launch_id,
        runtime_admission=owned, live_static_enrollment=owned.live_static_enrollment,
    ) as app, TestClient(app) as client, ThreadPoolExecutor(max_workers=1) as pool:
        assert client.post(base + "runtime/local-source", params=scope, headers=headers, json=selection).status_code == 200
        start = pool.submit(client.post, route + "/start", params=scope, headers=headers, json=request_body)
        try:
            assert raw_saved.wait(5)
            status = client.get(route + "/status", params=scope, headers=headers).json()
            item = status["items"][0] if entry == "batch" else status
            task, session = int(item["task_id"]), int(item["session_id"])
            folder = leaf / "raw" / "quick_ping" / f"task-{task}-session-{session}"
            if fault == "corrupt_raw":
                (folder / "1.receipt").write_bytes(b"{}")
            saved = {path.name: path.read_bytes() for path in folder.iterdir()}
            cancel_path = base + f"unattended/tasks/{task}/cancel"
            params = {**scope, "session_id": str(session), "operation": "QUICK_PING"}
            wrong = client.post(cancel_path, params={**params, "session_id": str(session + 1)}, headers=headers)
            assert wrong.status_code == 403 and not child_stopped.is_set()
            accepted = client.post(cancel_path, params=params, headers=headers)
            assert accepted.status_code == 202 and accepted.json()["state"] == "DISPATCH_CLAIMED"
            drain.set()
            if fault == "shutdown_rollback":
                assert terminal_entered.wait(5)
                assert app.state.probe_owned_shutdown() == "pending"
                terminal_resume.set()
            result = start.result(timeout=5)
            assert result.status_code == (200 if entry == "batch" else 503), result.text
            status = client.get(route + "/status", params=scope, headers=headers).json()
            assert status["status"] == ("failed" if fault == "corrupt_raw" else "drain_unconfirmed")
            if entry == "batch":
                assert status["drain_unconfirmed"] is True
                assert status["items"][0]["raw_records"] == 1
                assert status["items"][0]["facts"] is None
                if fault != "shutdown_rollback":
                    blocked = client.post(route + "/start", params=scope, headers=headers, json=request_body)
                    assert blocked.status_code == 409, blocked.text
            durable_state = "CANCELLED" if fault in {"after_commit", "post_commit_readback"} else "DISPATCH_CLAIMED"
            with closing(sqlite3.connect(leaf / "tasks.sqlite3")) as db:
                row = db.execute(
                    "SELECT state FROM tasks JOIN sessions USING (task_id) WHERE task_id=? AND session_id=?",
                    (task, session),
                ).fetchone()
                assert row == (durable_state,)
            with closing(sqlite3.connect(leaf / "history.sqlite3")) as db:
                history = db.execute(
                    "SELECT outcome, fact_count, raw_locator, observed_at_ns FROM collection_history_index "
                    "WHERE task_id=? AND session_id=?",
                    (task, session),
                ).fetchall()
                assert [row[:3] for row in history] == ([("CANCELLED", None, None)] if durable_state == "CANCELLED" else [])
                assert db.execute("SELECT count(*) FROM quick_ping_facts WHERE session_id=?", (session,)).fetchone() == (0,)
                assert db.execute(
                    "SELECT count(*) FROM quick_ping_completion_evidence WHERE task_id=? AND session_id=?", (task, session),
                ).fetchone() == (0,)
            if fault != "corrupt_raw":
                if late_exit:
                    recover_exit.set()
                    raw_file = folder / "1.raw"
                    raw_file.write_bytes(payload[:-1] + b"!")
                    pending = client.post(cancel_path, params=params, headers=headers)
                    assert pending.status_code == 202 and pending.json()["state"] == "DISPATCH_CLAIMED", pending.text
                    assert not terminal_attempts
                    raw_file.write_bytes(saved[raw_file.name])
                previous = len(terminal_attempts)
                pending = client.post(cancel_path, params=params, headers=headers)
                if fault == "post_commit_readback":
                    assert pending.status_code == 503, pending.text
                else:
                    assert pending.status_code == 202, pending.text
                    pending_state = "CANCELLED" if late_exit else durable_state
                    assert (pending.json()["state"], pending.json()["drain"]) == (pending_state, "DRAIN_PENDING")
                assert len(terminal_attempts) > previous
                previous = len(terminal_attempts)
                wrong = client.post(cancel_path, params={**params, "session_id": str(session + 1)}, headers=headers)
                assert wrong.status_code == 403 and len(terminal_attempts) == previous
                busy = False
                if entry == "batch" and fault == "rollback":
                    receipt = folder / "1.receipt"
                    receipt.write_bytes(b"{}")
                    pending = client.post(cancel_path, params=params, headers=headers)
                    assert pending.status_code == 202, pending.text
                    assert pending.json()["state"] == "DISPATCH_CLAIMED"
                    assert len(terminal_attempts) == previous
                    receipt.write_bytes(saved[receipt.name])
                if fault == "shutdown_rollback":
                    assert app.state.probe_owned_shutdown() == "closed"
                if fault == "after_commit":
                    stopped = client.post(route + "/stop", params=scope, headers=headers)
                    assert stopped.status_code == 200, stopped.text
                    if entry == "batch":
                        assert stopped.json()["drain_unconfirmed"] is False
                        assert stopped.json()["items"][0]["state"] == "CANCELLED"
                    else:
                        assert stopped.json()["status"] == "cancelled"

            drained = client.post(cancel_path, params=params, headers=headers)
            expected = "DISPATCH_CLAIMED" if fault == "corrupt_raw" else "CANCELLED"
            assert drained.status_code == 200 and drained.json()["state"] == expected, drained.text
            assert drained.json()["drain"] == "DRAINED"
            if expected == "CANCELLED":
                assert drained.json()["native_outcome"] == "CANCELLED"
                assert terminal_attempts and all((item.task_id, item.session_id) == (task, session)
                                                 for item in terminal_attempts)
                with closing(sqlite3.connect(leaf / "history.sqlite3")) as db:
                    committed = db.execute(
                        "SELECT outcome, fact_count, raw_locator, observed_at_ns FROM collection_history_index "
                        "WHERE task_id=? AND session_id=?", (task, session),
                    ).fetchall()
                assert [row[:3] for row in committed] == [("CANCELLED", None, None)]
                if history:
                    assert committed == history
                previous = len(terminal_attempts)
                repeated = client.post(cancel_path, params=params, headers=headers)
                assert repeated.status_code == 200 and repeated.json() == drained.json()
                assert len(terminal_attempts) == previous
            assert len(launches) == 1
            assert saved["1.raw"] == payload
            assert {path.name: path.read_bytes() for path in folder.iterdir()} == saved
        finally:
            busy = False
            recover_exit.set()
            terminal_resume.set()
            child_stopped.set()
            drain.set()


def test_batch_continues_after_one_scheduler_admission_rejection(monkeypatch):
    batch = object.__new__(ProductQuickPingBatch)
    batch._runtime = object()
    batch._scheduler = type("Scheduler", (), {"max_active": 1})()
    batch._lease_active = lambda: True
    batch._lock = Lock()
    batch._drain_lock = Lock()
    batch._stop = Event()
    batch._closed = False
    batch._running = False
    batch._sequence = 0
    batch._state = "READY"
    batch._rows = []
    batch._pending = {}
    batch._active = {}
    submitted = []

    def submit(row, *, immediate_slot, connection_hold_stop):
        assert immediate_slot is False
        submitted.append(row.device_id)
        if row.device_id == 1:
            batch._update(row, state="NOT_STARTED", admission="SATURATED", reason="ADMISSION_REJECTED")
            return None
        future = Future()
        future.set_result(None)
        return row, "job-2", future, monotonic() + 1

    monkeypatch.setattr(batch, "_submit_one", submit)

    result = batch.start({"targets": [
        {"device_id": "1", "address_id": "11"},
        {"device_id": "2", "address_id": "22"},
    ]})

    assert submitted == [1, 2]
    assert result["status"] == "partial"
    assert result["items"][0]["reason"] == "ADMISSION_REJECTED"
    assert result["items"][1]["state"] == "NOT_STARTED"


@pytest.mark.parametrize(("raw_records", "expected"), [(0, "cancelled"), (1, "partial")])
def test_cancelled_batch_aggregate_reflects_retained_raw_evidence(monkeypatch, raw_records, expected):
    batch = object.__new__(ProductQuickPingBatch)
    batch._runtime = object()
    batch._scheduler = type("Scheduler", (), {"max_active": 1})()
    batch._lease_active = lambda: True
    batch._lock = Lock()
    batch._drain_lock = Lock()
    batch._stop = Event()
    batch._closed = False
    batch._running = False
    batch._sequence = 0
    batch._state = "READY"
    batch._rows = []
    batch._pending = {}
    batch._active = {}

    def stop_after_native_evidence(row, *, immediate_slot=False, connection_hold_stop=None):
        assert immediate_slot is False
        batch._stop.set()
        row.state = "CANCELLED"
        row.raw_records = raw_records
        return None

    monkeypatch.setattr(batch, "_submit_one", stop_after_native_evidence)
    result = batch.start({"targets": [{"device_id": "11", "address_id": "22"}]})

    assert result["status"] == expected
    assert result["items"][0]["state"] == "CANCELLED"
    assert result["items"][0]["raw_records"] == raw_records


@pytest.mark.parametrize("blocked_by", ["task-readback", "scheduler-release"])
def test_parked_quick_ping_release_requires_both_proofs_and_is_retryable(blocked_by):
    batch = object.__new__(ProductQuickPingBatch)
    batch._runtime = type("Runtime", (), {"enrollment": type("Enrollment", (), {"site_id": 8})()})()
    batch._lock = Lock()
    batch._drain_lock = Lock()
    batch._running = False
    batch._state = "DRAIN_UNCONFIRMED"
    row = _TargetOutcome(11, 22, task_id=33, session_id=44)
    class Application:
        def release_after_confirmed_exit(self):
            return application_release["value"]

        def take_recovered_stop(self):
            return None

        def settle_timeout(self):
            return False

    application = Application()
    batch._active = {(11, 22): (application, row)}
    batch._scheduler = type("Scheduler", (), {
        "owns_job": lambda self, job, token: False,
        "owns_parked_device": lambda self, key, owner: True,
    })()
    release_calls = []
    unblock = Event()
    def release_parked(key, owner):
        release_calls.append((key, owner))
        return unblock.is_set()
    batch._scheduler.release_parked_device = release_parked
    batch._stop = Event()
    batch._lease_active = lambda: True
    application_release = {"value": True}
    readback = {"value": blocked_by != "task-readback"}
    batch._record_persisted = lambda _application, _row: "PREPARATION_ABANDONED" if readback["value"] else None

    assert batch.shutdown_drained() is False
    assert batch.busy and row.state == "NOT_STARTED"
    assert len(release_calls) == 0 if blocked_by == "task-readback" else len(release_calls) == 1
    unblock.set()
    readback["value"] = True
    assert batch.shutdown_drained() is True
    assert not batch.busy and row.state == "FAILED_UNCONFIRMED"
    assert batch.shutdown_drained() is True
