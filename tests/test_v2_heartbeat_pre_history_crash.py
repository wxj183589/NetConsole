"""Process termination after retained Heartbeat proof, before the first History write."""
from contextlib import ExitStack, closing, contextmanager
from hashlib import sha256
from http.client import HTTPConnection
import json
import multiprocessing
import os
from pathlib import Path
from queue import Queue
import sqlite3
import subprocess
import sys
from threading import Event, Thread
from types import SimpleNamespace

from fastapi.testclient import TestClient
import pytest

from netconsole.backend import v2_persistent_catalog_child as managed, v2_persistent_product_child as product
from netconsole.backend import v2_product_launch_rotation as rotation, v2_product_native_launch as launch
from netconsole.repositories import v2_persistent_catalog as repository, v2_persistent_heartbeat_facts as facts_repository
from netconsole.storage import v2_catalog_operator_receipt as controls, v2_host_operator_approval as approval_storage
from netconsole.storage import v2_persistent_bootstrap as storage
from test_v2_persistent_collector_lease import enrolled  # noqa: F401
from test_v2_product_native_launch import launch_record, stage
from test_v2_product_runtime_heartbeat import _STAMP, adapter, catalog, heartbeat, runtime, runtime_site_fixture

_TOKEN = "synthetic-heartbeat-crash-boundary-token"
_HEADERS = {"x-netconsole-session": _TOKEN}


def _capture_before_first_history(folder, reservation, leaf, guard, reached, boundary):
    with pytest.MonkeyPatch.context() as patch:
        owned, *_ = runtime_site_fixture(patch, folder, (reservation, leaf, guard, [], set()), reuse=True)
        scope = {"site_id": str(owned.enrollment.site_id), "launch_id": owned.launch_id}

        class RunningChild:
            def poll(self):
                return None

        def capture(**kwargs):
            kwargs["process_observer"](RunningChild())
            payload = json.dumps({"resp": {"host": kwargs["target"], "seq": 1, "rtt": 2.25}}).encode()
            kwargs["persist_timed_output"](payload, _STAMP, kwargs["timeout_ms"])
            return iter(())

        def pause_before_history(_site, _database, _key, exact):
            assert exact is not None
            reached.set()
            Event().wait()

        patch.setattr(adapter, "run_fping_v5_json", capture)
        if boundary == "before-write":
            patch.setattr(heartbeat, "publish_native_heartbeat_fact", pause_before_history)
        else:
            def pause_before_commit(sql):
                if sql == "COMMIT":
                    reached.set()
                    Event().wait()

            def connect(*args, **kwargs):
                connection = sqlite3.connect(*args, **kwargs)
                connection.set_trace_callback(pause_before_commit)
                return connection

            patch.setattr(facts_repository, "sqlite3", SimpleNamespace(connect=connect))
        with catalog.open_v2_persistent_catalog(
            owned.enrollment, session_token=_TOKEN, launch_id=owned.launch_id, runtime_admission=owned,
            live_static_enrollment=owned.live_static_enrollment,
        ) as app, TestClient(app) as client:
            result = client.post("/api/v2/integer/heartbeat/start", params=scope, headers=_HEADERS,
                                 json={"device_id": "11", "address_id": "22"})
            assert result.status_code == 202, result.text
            Event().wait()


def _serve_after_exit(folder):
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(controls, "_BOUNDARY_NAMES", frozenset())
        return _serve_after_exit_bound(folder)


def _serve_after_exit_bound(folder):
    assert "test-data" in folder.parts and os.environ["NETCONSOLE_RUNTIME_MODE"] == "test"
    profile = folder / "synthetic-operator-control"
    root = folder / "synthetic-catalog"
    ticket = json.loads((profile / launch._FILENAME).read_bytes())
    site_id = int(ticket["site_id"])
    volume = ticket["root_volume_id"]
    selection = controls.ApprovedCatalogSelection(controls.TrustedCatalogReceiptLocation(profile, volume, "c"*32), site_id)
    receipt = controls.ApprovedCatalogReceipt(root, volume, ticket["root_file_id"], site_id, 3,
                                              ticket["static_snapshot_sha256"], ticket["ready_marker_sha256"])
    class Driver:
        def open_checked(self, path, held, *, directory, **_):
            if not path.exists():
                raise FileNotFoundError(path)
            assert path.is_dir() == directory
            return path, SimpleNamespace(volume=int(volume, 16), file_id=sha256(str(path).encode()).digest()[:16])

        def create_empty_raw_slot(self, path, held):
            if path.exists():
                raise FileExistsError(path)
            raise AssertionError(f"unexpected replacement launch write: {path.name}")

        def snapshot_length(self, handle, limit):
            size = handle.stat().st_size
            assert size <= limit
            return size

        def read_snapshot(self, handle, limit):
            return handle.read_bytes()[:limit]

        def snapshot_chunks(self, handle, length):
            with handle.open("rb") as stream:
                yield stream.read(min(4096, length))

    @contextmanager
    def protected(path):
        assert path.is_relative_to(folder) and path.is_dir()
        yield SimpleNamespace(api=Driver(), acl=SimpleNamespace(check=lambda *_a, **_k: None),
                              volume_id=volume, file_id=selection.location.file_id if path == profile else "d" * 32,
                              canonical_root=path)

    @contextmanager
    def rename_pin(control, path):
        with ExitStack() as held:
            yield rotation._pin_raw_object(control, path, held)

    @contextmanager
    def pin_root(path):
        assert path == root
        yield SimpleNamespace(volume_id=volume, file_id=receipt.root_file_id)

    class Acl:
        def check(self, *_args, **_kwargs):
            pass

    def absent(*_):
        raise FileNotFoundError

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(approval_storage, "_protected_profile", protected)
        patch.setattr(rotation, "_protected_profile", protected)
        patch.setattr(rotation, "_rename_ticket", rename_pin)
        patch.setattr(managed, "read_fixed_catalog_selection", lambda _: selection)
        patch.setattr(managed, "read_approved_catalog_receipt", lambda *_a, **_k: receipt)
        patch.setattr(managed, "read_fixed_catalog_roster", lambda *_: {})
        patch.setattr(managed, "_mount_fixed_renderer", lambda _: None)
        patch.setattr(storage, "pin_persistent_windows_root", pin_root)
        patch.setattr(repository, "_Win32", Driver)
        patch.setattr(repository, "_PrivateCaptureAcl", Acl)
        patch.setattr(storage, "pin_operator_private_windows_profile", protected)
        patch.setattr(managed, "open_static_export_destination", absent)
        patch.setattr(managed, "read_static_catalog_import_approval", absent)
        return product.serve_product_from_parent(sys.stdin, sys.stdout)


@pytest.mark.parametrize("boundary", ["before-write", "before-commit"])
def test_pre_history_kill_reopens_read_only_without_terminal_evidence(monkeypatch, tmp_path, enrolled, boundary):  # noqa: F811
    owned, leaf, profile, _, protect = runtime_site_fixture(monkeypatch, tmp_path, enrolled)
    owned.register_local_source(11, 22)
    monkeypatch.setattr(approval_storage, "_protected_profile", protect)
    monkeypatch.setattr(launch, "_write_marker_handle", lambda path, data: path.write_bytes(data))
    stage(profile, {**launch_record(owned._receipt), "launch_id": owned.launch_id})
    assert launch.consume_product_native_launch(owned._selection, owned._receipt) == owned.launch_id
    closed = profile / f"product-native-launch-{owned.launch_id}-closed.proof"
    reservation, _, guard, *_ = enrolled
    ctx = multiprocessing.get_context("spawn")
    reached = ctx.Event()
    child = ctx.Process(target=_capture_before_first_history, args=(tmp_path, reservation, leaf, guard, reached, boundary))
    child.start()
    try:
        assert reached.wait(15), child.exitcode
        child.kill()
        child.join(5)
        assert child.exitcode not in (None, 0)
    finally:
        if child.is_alive():
            child.kill()
            child.join(5)
        child.close()
    assert not closed.exists()

    task_proof, = profile.glob("heartbeat-runtime-*-task-*.proof")
    binding = json.loads(task_proof.read_bytes())
    raw = leaf / "raw" / "heartbeat" / f"run-{binding['run_id']}" / f"{binding['sequence']}.raw"
    receipt = raw.with_suffix(".receipt")
    seal_path, = profile.glob("heartbeat-runtime-*-slot-*.proof")
    seal = json.loads(seal_path.read_bytes())
    digest = sha256(receipt.read_bytes()).hexdigest()
    assert digest == binding["receipt_sha256"] == seal["receipt_sha256"]
    assert sha256(raw.read_bytes()).hexdigest() == seal["raw_sha256"]
    with closing(sqlite3.connect((leaf / "tasks.sqlite3").as_uri() + "?mode=ro", uri=True)) as db:
        assert db.execute("SELECT state FROM tasks WHERE task_id=?", (int(binding["task_id"]),)).fetchone() == ("RUNNING",)
    journal = leaf / "history.sqlite3-journal"
    assert journal.exists() == (boundary == "before-commit")
    if not journal.exists():
        with closing(sqlite3.connect((leaf / "history.sqlite3").as_uri() + "?mode=ro", uri=True)) as db:
            assert db.execute("SELECT count(*) FROM heartbeat_facts").fetchone() == (0,)
            assert db.execute("SELECT count(*) FROM collection_history_index").fetchone() == (0,)

    # Exercise the admitted successor's recovery check separately. This does not
    # grant either subprocess a closed proof or relax the formal rotation gate.
    watched = (*leaf.glob("*.sqlite3*"), *raw.parent.iterdir(), *profile.glob("*"))
    retained = {path: path.read_bytes() for path in watched if path.is_file()}
    if boundary == "before-write":
        successor = runtime.ProductRuntimeAdmission(owned._selection, owned._receipt, "9" * 32)
        assert successor.local_source_state() == "READY"
    else:
        with pytest.raises(ValueError, match="closed, checkpointed"):
            runtime.ProductRuntimeAdmission(owned._selection, owned._receipt, "9" * 32)
    assert {path: path.read_bytes() for path in retained} == retained

    child_source = Path(__file__).resolve().parents[1]
    child_env = {**os.environ, "PYTHONPATH": os.pathsep.join(map(str, (child_source / "tests", child_source / "src")))}
    runtime_dir = tmp_path / "catalog-runtime"
    runtime_dir.mkdir()
    command = [sys.executable, "-c", "from pathlib import Path; import sys; "
               "from test_v2_heartbeat_pre_history_crash import _serve_after_exit; "
               "raise SystemExit(_serve_after_exit(Path(sys.argv[1])))", str(tmp_path)]
    events = Queue()
    wire = {"schema": 1, "profile": "persistent-readonly", "session_token": _TOKEN,
            "operator_directory": str(tmp_path), "launch_id": "b" * 32}
    with (tmp_path / "heartbeat-fallback-stderr.log").open("w", encoding="utf-8") as log:
        process = subprocess.Popen(command, cwd=child_source, env=child_env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                   stderr=log, text=True, encoding="utf-8")
        def pump():
            for line in process.stdout:
                events.put(line)
            events.put(None)
        reader = Thread(target=pump, daemon=True)
        reader.start()
        try:
            process.stdin.write(json.dumps(wire) + "\n")
            process.stdin.flush()
            line = events.get(timeout=15)
            assert line is not None, (tmp_path / "heartbeat-fallback-stderr.log").read_text(encoding="utf-8")
            listening = json.loads(line)
            if boundary == "before-commit":
                assert listening == {"event": "startup-blocked"}, listening
                assert process.wait(timeout=10) != 0
                assert not closed.exists()
                assert {path: path.read_bytes() for path in retained} == retained
                return
            assert listening["event"] == "listening", listening
            with closing(HTTPConnection("127.0.0.1", listening["port"], timeout=3)) as conn:
                def request(method, path, headers=_HEADERS):
                    conn.request(method, path, headers=headers)
                    response = conn.getresponse()
                    return response.status, json.loads(response.read())

                base = "/api/v2/integer"
                code, ready = request("GET", base + "/ready")
                assert code == 200 and ready["launch_fallback_reason"] == "PRIOR_LAUNCH_CLOSE_PROOF_MISSING"
                assert not ready["write_enabled"] and not ready["metadata_edit_enabled"]
                scope = f"site_id={owned.enrollment.site_id}&requested_launch_id={listening['launch_id']}"
                task_url = base + f"/tasks/history?{scope}&operation=HEARTBEAT&state=RUNNING"
                assert request("GET", task_url, {})[0] == 401
                for _ in range(2):
                    code, page = request("GET", task_url)
                    assert code == 200, page
                    item, = (row for row in page["items"] if str(row["task_id"]) == binding["task_id"])
                    assert (str(item["session_id"]), item["state"], item["outcome"], item["fact_count"],
                            item["completed_at_ns"], item["raw_receipt_sha256"]) == (
                        binding["session_id"], "RUNNING", None, None, None, None,
                    )
                assert request("GET", base + f"/tasks/history/{binding['task_id']}/raw?{scope}"
                               f"&session_id={binding['session_id']}&receipt_sha256={digest}")[0] == 404
                hb_scope = f"site_id={owned.enrollment.site_id}&launch_id={listening['launch_id']}"
                for operation in ("start", "stop"):
                    assert request("POST", base + f"/heartbeat/{operation}?{hb_scope}")[0] == 403
            process.stdin.close()
            assert process.wait(timeout=15) == 0
            assert json.loads(events.get(timeout=5)) == {"event": "closed"}
        finally:
            if not process.stdin.closed:
                process.stdin.close()
            if process.poll() is None:
                process.kill()
                process.wait(timeout=5)
            process.stdout.close()
            reader.join(2)
    assert not closed.exists()
    assert sorted(p.name for p in profile.iterdir() if p.is_file()) == sorted(p.name for p in retained if p.parent == profile)
    assert {path: path.read_bytes() for path in retained} == retained
