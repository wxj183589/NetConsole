"""Process termination after retained Heartbeat proof, before the first History write."""
from contextlib import ExitStack, closing, contextmanager
from hashlib import sha256
from http.client import HTTPConnection
import json
import multiprocessing
import os
from pathlib import Path
from queue import Queue
import shutil
import sqlite3
import subprocess
import sys
from threading import Event, Thread
from time import monotonic, sleep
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


def _serve_after_exit(folder, sqlite_code=None):
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(controls, "_BOUNDARY_NAMES", frozenset())
        if sqlite_code is not None:
            original_open = repository._ReadOnlySite._open

            def open_site(site, store):
                try:
                    return original_open(site, store)
                except sqlite3.OperationalError as error:
                    assert error.sqlite_errorcode == sqlite3.SQLITE_BUSY
                    extended = sqlite3.OperationalError(str(error))
                    extended.sqlite_errorcode = int(sqlite_code)
                    raise extended from error

            patch.setattr(repository._ReadOnlySite, "_open", open_site)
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
        yield SimpleNamespace(volume_id=volume, file_id=receipt.root_file_id, canonical_root=root)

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

    # Check fallback before constructing a write-capable successor. Admission
    # performs terminal recovery and would change the fixture under test.
    watched = (*leaf.glob("*.sqlite3*"), *raw.parent.iterdir(), *profile.glob("*"))
    retained = {path: path.read_bytes() for path in watched if path.is_file()}
    if boundary == "before-commit":
        with pytest.raises(ValueError, match="closed, checkpointed"):
            runtime.ProductRuntimeAdmission(owned._selection, owned._receipt, "9" * 32)
    assert {path: path.read_bytes() for path in retained} == retained

    child_source, child_env, command, wire = _product_child_command(tmp_path)
    events = Queue()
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
                assert listening == {"event": "startup-blocked", "reason": "DATABASE_SIDECARS_REQUIRE_REVIEW"}, listening
                assert process.wait(timeout=10) != 0
                assert not closed.exists()
                assert {path: path.read_bytes() for path in retained} == retained
                return
            assert listening["event"] == "listening", listening
            with closing(HTTPConnection("127.0.0.1", listening["port"], timeout=3)) as conn:
                # The child announces its bound port before Uvicorn starts accepting.
                # Retry only the connection, never an HTTP request.
                deadline = monotonic() + 5
                while True:
                    try:
                        conn.connect()
                        break
                    except ConnectionRefusedError:
                        if process.poll() is not None or monotonic() >= deadline:
                            raise
                        sleep(0.025)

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

    # Only a separately admitted runtime can settle these abandoned slots.
    # The verified capture survives without a Fact or a confirmed drain.
    successor = runtime.ProductRuntimeAdmission(owned._selection, owned._receipt, "9" * 32)
    assert successor.local_source_state() == "READY"
    with closing(sqlite3.connect((leaf / "tasks.sqlite3").as_uri() + "?mode=ro", uri=True)) as db:
        abandoned = db.execute(
            "SELECT tasks.task_id, sessions.session_id FROM tasks JOIN sessions USING (task_id) "
            "WHERE tasks.state='DRAIN_UNCONFIRMED' ORDER BY tasks.task_id"
        ).fetchall()
        assert abandoned[0] == (int(binding["task_id"]), int(binding["session_id"]))
        assert len(abandoned) == db.execute("SELECT count(*) FROM tasks").fetchone()[0] > 1
    with closing(sqlite3.connect((leaf / "history.sqlite3").as_uri() + "?mode=ro", uri=True)) as db:
        assert db.execute("SELECT count(*) FROM heartbeat_facts").fetchone() == (0,)
        history = db.execute(
            "SELECT task_id, session_id, raw_receipt_sha256 FROM collection_history_index "
            "WHERE operation='HEARTBEAT' AND outcome='DRAIN_UNCONFIRMED' AND fact_count IS NULL ORDER BY task_id"
        ).fetchall()
        assert history == [(*pair, digest if pair == abandoned[0] else None) for pair in abandoned]
    with catalog.open_v2_persistent_catalog(
        successor.enrollment, session_token=_TOKEN, launch_id=successor.launch_id, runtime_admission=successor,
        live_static_enrollment=successor.live_static_enrollment,
    ) as app, TestClient(app) as client:
        route = "/api/v2/integer/tasks/history"
        scope = {"site_id": binding["site_id"], "requested_launch_id": successor.launch_id}
        page = client.get(route, params={**scope, "operation": "HEARTBEAT"}, headers=_HEADERS)
        assert page.status_code == 200, page.text
        items = sorted(page.json()["items"], key=lambda item: int(item["task_id"]))
        assert [(int(item["task_id"]), int(item["session_id"])) for item in items] == abandoned
        assert {(item["state"], item["outcome"], item["fact_count"]) for item in items} == {
            ("DRAIN_UNCONFIRMED", "DRAIN_UNCONFIRMED", None),
        }
        fields = ("source_id", "generation_id", "device_id", "address_id", "role")
        assert {tuple(str(item[field]) for field in fields) for item in items} == {tuple(binding[field] for field in fields)}
        assert [item["raw_receipt_sha256"] for item in items] == [row[2] for row in history]
        raw_route = f"{route}/{binding['task_id']}/raw"
        raw_query = {**scope, "session_id": binding["session_id"], "receipt_sha256": digest}
        result = client.get(raw_route, params=raw_query, headers=_HEADERS)
        assert (result.status_code, result.content) == (200, retained[raw])
        wrong_session = {**raw_query, "session_id": items[1]["session_id"]}
        assert client.get(raw_route, params=wrong_session, headers=_HEADERS).status_code == 409
        assert client.get(f"{route}/{items[1]['task_id']}/raw", params=wrong_session, headers=_HEADERS).status_code == 409
    for path, content in retained.items():
        if path.name not in {"tasks.sqlite3", "history.sqlite3"}:
            assert path.read_bytes() == content


def _product_child_command(folder):
    source = Path(__file__).resolve().parents[1]
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(map(str, (source / "tests", source / "src")))}
    (folder / "catalog-runtime").mkdir(exist_ok=True)
    command = [sys.executable, "-c", "from pathlib import Path; import sys; "
               "from test_v2_heartbeat_pre_history_crash import _serve_after_exit; "
               "raise SystemExit(_serve_after_exit(Path(sys.argv[1]), *sys.argv[2:]))", str(folder)]
    wire = {"schema": 1, "profile": "persistent-readonly", "session_token": _TOKEN,
            "operator_directory": str(folder), "launch_id": "b" * 32}
    return source, env, command, wire


def _hold_uncommitted_update(database, reached):
    with closing(sqlite3.connect(database)) as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("UPDATE site_meta SET version=version+1")
        reached.set()
        Event().wait()


@pytest.mark.parametrize(("domain", "crash"), [("tasks", False), ("dynamic", True), ("tasks", True)])
def test_formal_startup_distinguishes_sqlite_busy_and_retained_sidecars(monkeypatch, tmp_path, enrolled, domain, crash):  # noqa: F811
    owned, leaf, profile, _, protect = runtime_site_fixture(monkeypatch, tmp_path, enrolled)
    monkeypatch.setattr(approval_storage, "_protected_profile", protect)
    monkeypatch.setattr(launch, "_write_marker_handle", lambda path, data: path.write_bytes(data))
    stage(profile, {**launch_record(owned._receipt), "launch_id": owned.launch_id})
    assert launch.consume_product_native_launch(owned._selection, owned._receipt) == owned.launch_id
    database = leaf / f"{domain}.sqlite3"
    journal = database.with_suffix(".sqlite3-journal")
    source, env, command, wire = _product_child_command(tmp_path)

    def assert_refusal(reason, sqlite_code=None):
        evidence = {p: p.read_bytes() for root in (leaf, profile) for p in root.rglob("*") if p.is_file()}
        args = command if sqlite_code is None else [*command, str(sqlite_code)]
        result = subprocess.run(args, cwd=source, env=env, input=json.dumps(wire) + chr(10),
                                capture_output=True, text=True, encoding="utf-8", timeout=25, check=False)
        assert result.returncode == 1, result.stderr
        event = {"event": "startup-blocked"}
        if reason is not None:
            event["reason"] = reason
        assert [json.loads(line) for line in result.stdout.splitlines()] == [event]
        assert {p: p.read_bytes() for root in (leaf, profile) for p in root.rglob("*") if p.is_file()} == evidence

    if crash:
        ctx = multiprocessing.get_context("spawn")
        reached = ctx.Event()
        child = ctx.Process(target=_hold_uncommitted_update, args=(database, reached))
        child.start()
        try:
            assert reached.wait(15), child.exitcode
            assert journal.is_file()
        finally:
            if child.is_alive():
                child.kill()
            child.join(5)
            assert child.exitcode not in (None, 0)
            child.close()
        assert journal.is_file()
        assert_refusal("DATABASE_SIDECARS_REQUIRE_REVIEW")
    else:
        with closing(sqlite3.connect(database)) as db:
            db.execute("BEGIN EXCLUSIVE")
            assert not journal.exists()
            assert_refusal("DATABASE_BUSY")
            assert_refusal("DATABASE_BUSY", sqlite3.SQLITE_BUSY_TIMEOUT)
            assert_refusal(None, sqlite3.SQLITE_LOCKED_SHAREDCACHE)
            db.rollback()
        reopened = subprocess.run(command, cwd=source, env=env, input=json.dumps(wire) + chr(10),
                                  capture_output=True, text=True, encoding="utf-8", timeout=25, check=False)
        assert reopened.returncode == 0, reopened.stderr
        assert [json.loads(line)["event"] for line in reopened.stdout.splitlines()] == ["listening", "closed"]
        assert not journal.exists()


def test_electron_launcher_accepts_only_a_confirmed_startup_refusal(tmp_path):
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is required for the Electron owner protocol check")
    source = Path(__file__).resolve().parents[1]
    fake_backend = tmp_path / "netconsole" / "backend"
    fake_backend.mkdir(parents=True)
    (fake_backend.parent / "__init__.py").write_bytes(b"")
    (fake_backend / "__init__.py").write_bytes(b"")
    # Standalone module executed by the real launcher through its fixed spawn
    # contract, without any Windows profile or actual command authority.
    (fake_backend / "v2_persistent_product_child.py").write_text(
        "import json, sys\n"
        "request = json.loads(sys.stdin.readline())\n"
        "case = request['operator_directory'].split('/')[-1].split(chr(92))[-1]\n"
        "reason = {'busy': 'DATABASE_BUSY', 'review': 'DATABASE_SIDECARS_REQUIRE_REVIEW',\n"
        "          'extra': 'DATABASE_BUSY', 'duplicate': 'DATABASE_BUSY', 'clean': 'DATABASE_BUSY',\n"
        "          'listening': 'DATABASE_BUSY', 'partial': 'DATABASE_BUSY'}.get(case, 'unknown')\n"
        "event = dict(event='startup-blocked', reason=reason)\n"
        "if case == 'extra': event['data'] = '__PRIVATE_FIXTURE__'\n"
        "print(json.dumps(event), flush=True)\n"
        "if case == 'duplicate': print(json.dumps(event), flush=True)\n"
        "if case == 'listening': print(json.dumps(dict(event='listening', port=1)), flush=True)\n"
        "if case == 'partial': sys.stdout.write('{'); sys.stdout.flush()\n"
        "sys.exit(0 if case == 'clean' else 1)\n",
        encoding="utf-8",
    )
    script = """
import assert from 'node:assert/strict'
import {join} from 'node:path'
const [module, pythonExecutable, backendSourceRoot] = process.argv.slice(1)
const {launchApprovedCatalog} = await import(module)
for (const [name, expected] of [['busy', 'DATABASE_BUSY'], ['review', 'DATABASE_SIDECARS_REQUIRE_REVIEW'],
    ['unknown', undefined], ['extra', undefined], ['duplicate', undefined], ['clean', undefined],
    ['listening', undefined], ['partial', undefined]]) {
  const operatorDirectory = join(backendSourceRoot, name)
  await assert.rejects(launchApprovedCatalog({pythonExecutable, backendSourceRoot, operatorDirectory},
    {surface: 'product', timeoutMs: 3000}), err => {
      assert.equal(err.childClosed, true)
      assert.equal(err.startupReason, expected, name)
      assert.equal(err.message, 'Persistent V2 Catalog start unconfirmed')
      assert.equal(err.retryClose, undefined)
      return true
    })
}
"""
    launcher = source / "apps" / "desktop_electron" / "scripts" / "persistent-catalog-launch.mjs"
    result = subprocess.run([node, "--input-type=module", "-e", script, launcher.as_uri(), sys.executable, str(tmp_path)],
                            capture_output=True, text=True, encoding="utf-8", timeout=35, check=False)
    assert result.returncode == 0, result.stdout + result.stderr
