"""Real Windows Product first-run and read-only open of a fresh split site."""
from contextlib import closing, contextmanager
from hashlib import sha256
from http.client import HTTPConnection
from io import StringIO
import json
import os
from queue import Empty, Queue
import sqlite3
import subprocess
import sys
from threading import Thread

import pytest

from netconsole.core.v2_integer_identity import decode_id
from netconsole.storage.v2_catalog_operator_receipt import read_approved_catalog_receipt, read_fixed_catalog_selection
from netconsole.storage.v2_operator_evidence_profile import _create_native_directory
from netconsole.storage.v2_persistent_bootstrap import pin_selected_windows_directory
from netconsole.storage.v2_windows_capture_acl import _PrivateCaptureAcl
from test_v2_device_replacement_publication_recovery import _CHILD, _TOKEN, _call
from test_v2_product_quick_ping_native_control import control_temp  # noqa: F401


_PREVIEW_ID = "a" * 32
_END = object()


def _write_redacted(log, line):
    log.write(line.replace(_TOKEN, "<redacted>").replace(_PREVIEW_ID, "<redacted>"))
    log.flush()


def _drain(pipe, log, *, events=None, errors):
    try:
        with pipe, log:
            for line in pipe:
                _write_redacted(log, line)
                if events is not None:
                    try:
                        event = json.loads(line)
                        if not isinstance(event, dict) or not isinstance(event.get("event"), str):
                            raise ValueError
                    except ValueError:
                        # Keep draining so a malformed event cannot deadlock the child.
                        event = ValueError("invalid managed stdout event; see private transcript")
                    events.put(event)
    except (OSError, UnicodeError, ValueError) as exc:
        errors.put(type(exc).__name__)
    finally:
        if events is not None:
            events.put(_END)


def _next_event(events, timeout=20):
    try:
        event = events.get(timeout=timeout)
    except Empty:
        raise AssertionError("timed out waiting for child event; see private transcript") from None
    assert event is not _END, "child stdout closed before expected event"
    if isinstance(event, ValueError):
        raise event
    return event


@contextmanager
def _owned_child(command, *, evidence, role, launch_id, env, request):
    events, errors = Queue(), Queue()
    with (
        (evidence / f"{role}.stdout.jsonl").open("x", encoding="utf-8", newline="") as stdout,
        (evidence / f"{role}.stderr.log").open("x", encoding="utf-8", newline="") as stderr,
        (evidence / f"{role}.process.jsonl").open("x", encoding="utf-8") as process,
    ):
        child = subprocess.Popen(command, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                 stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")

        def record(phase, **extra):
            process.write(json.dumps(dict(phase=phase, pid=child.pid, parent_pid=os.getpid(),
                                          role=role, launch_id=launch_id, **extra)) + "\n")
            process.flush()

        readers = [Thread(target=_drain, args=(pipe, log), kwargs=dict(events=queue, errors=errors), daemon=True)
                   for pipe, log, queue in ((child.stdout, stdout, events), (child.stderr, stderr, None))]
        started = []
        try:
            for reader in readers:
                reader.start()
                started.append(reader)
            record("started")
            retention = getattr(request.node, "_native_control_retention", None)
            if retention is not None:
                retention.watch_process(child)
            yield child, events
        finally:
            # EOF requests normal close. On timeout retain evidence and report
            # a live owned child to the supervisor; no PID lookup or kill here.
            try:
                if not child.stdin.closed:
                    child.stdin.close()
            except OSError:
                record("stdin-close-error")
            try:
                code = child.wait(timeout=10)
            except subprocess.TimeoutExpired:
                record("exit-unknown")
                pytest.fail(f"owned child did not exit after EOF: {role}, PID {child.pid}; retain CONTROL")
            record("exited", returncode=code)
            for reader in started:
                reader.join(timeout=5)
            assert not any(reader.is_alive() for reader in started), "owned child output drain stuck"
            assert errors.empty(), "child transcript could not be completely recorded"


def test_native_child_transcript_redacts_before_reporting_parse_failure(tmp_path):
    transcript = tmp_path / "stdout.jsonl"
    events, errors = Queue(), Queue()
    _drain(StringIO(f"malformed {_TOKEN}\n" + '{"event":"closed"}\n'),
           transcript.open("x", encoding="utf-8"), events=events, errors=errors)
    text = transcript.read_text(encoding="utf-8")
    assert text.startswith("malformed <redacted>\n") and _TOKEN not in text
    with pytest.raises(ValueError, match="invalid managed stdout event"):
        _next_event(events)
    assert _next_event(events) == {"event": "closed"}
    assert events.get_nowait() is _END and errors.empty()


@pytest.mark.skipif(os.name != "nt", reason="requires native Windows Product CONTROL")
@pytest.mark.parametrize("scenario", ["start", "stage-rejected", "fit-ap-read"])
def test_split_product_first_run_and_managed_open(control_temp, scenario, request):  # noqa: F811
    fail_before_publish = scenario == "stage-rejected"
    read_fit_ap = scenario == "fit-ap-read"
    # Default Windows creation can assign a group owner instead of TokenUser.
    # Create only new fixture parents with the exact owner and protected DACL.
    owner = _PrivateCaptureAcl()._owner
    operator_parent = control_temp / "operator-parent"
    business = control_temp / "business"
    evidence = control_temp / "process-evidence"
    _create_native_directory(evidence, owner)
    _create_native_directory(operator_parent, owner)
    _create_native_directory(business, owner)
    with (
        pin_selected_windows_directory(operator_parent) as operator_pin,
        pin_selected_windows_directory(business) as business_pin,
    ):
        assert operator_pin.canonical_root == operator_parent
        assert business_pin.canonical_root == business
        assert operator_pin.file_id != business_pin.file_id
    operator = operator_parent / "NetConsole-V2-Operator"
    renderer = control_temp / "renderer"
    (renderer / "assets").mkdir(parents=True)
    (renderer / "index.html").write_text("<!doctype html><title>Synthetic</title>", encoding="utf-8")
    env = os.environ.copy()
    env.update(NETCONSOLE_RUNTIME_MODE="desktop-development", NETCONSOLE_ALLOW_PRODUCTION_WRITE="0")
    for key in ("NETCONSOLE_DATA_ROOT", "NETCONSOLE_STORAGE_MODE", "NETCONSOLE_DEV_REAL_DATA"):
        env.pop(key, None)
    setup = (
        "from pathlib import Path; import sys; "
        "from netconsole.backend import v2_product_quick_ping_prepare as profiles, v2_product_first_run as first; "
        "profiles._windows_operator_directory = lambda: Path(sys.argv[1]); "
        "first.token_hex = lambda n: 'a' * 32"
    )
    failure = """
from contextlib import closing
import sqlite3
from netconsole.application.rail_transit import v2_integer_persistent_bootstrap as bootstrap
from netconsole.repositories import v2_integer_foundation as foundation
original_provision = bootstrap._provision_fresh_collector_guard
original_verify = foundation._verify_split_static_ddl
def tamper(admission, stage):
    result = original_provision(admission, stage)
    with closing(sqlite3.connect((stage / 'static.sqlite3').as_uri() + '?mode=rw', uri=True)) as db, db:
        db.execute('CREATE INDEX unexpected_static_index ON fit_ap_devices(name)')
        assert db.execute('PRAGMA foreign_key_check').fetchall() == []
    return result
def prove_rejection(db):
    try:
        original_verify(db)
    except ValueError as exc:
        if str(exc) == 'split Static does not match the exact candidate DDL':
            print('canonical Static DDL rejected', file=sys.stderr, flush=True)
        raise
bootstrap._provision_fresh_collector_guard = tamper
foundation._verify_split_static_ddl = prove_rejection
""" if fail_before_publish else "\n"
    if read_fit_ap:
        # Seed authenticated fixture facts before the genuine publisher writes
        # its marker and receipt. Never rewrite published fixture bytes/pins.
        failure = """
from hashlib import sha256
original_preview = first.first_empty_preview
@first.contextmanager
def fixture_preview(*args, **kwargs):
    with original_preview(*args, **kwargs) as (offer, selected, raw, op, data, target):
        value = __import__('json').loads(raw)
        value['records']['devices'] = [[1, 'AC 1', 'ac', 1, 0], [2, 'AC 2', 'ac', 1, 0]]
        value['records']['fit_ap_devices'] = [[1, 1, 'ac', 'AP same number', 0],
                                              [2, 1, 'ac', 'AP second', 0], [3, 2, 'ac', 'AP other AC', 0]]
        raw = first._canonical(value)
        digest = sha256(raw).hexdigest()
        offer = offer | {'devices': 2, 'installed_snapshot_sha256': digest, 'source_snapshot_sha256': digest}
        yield offer, selected, raw, op, data, target
first.first_empty_preview = fixture_preview
"""
    check_write_boundary = """
    from netconsole.backend.v2_product_native_launch_prepare import stage_fixed_product_native_launch

    def unexpected_approval(*args):
        raise AssertionError('split site reached native launch approval')

    try:
        stage_fixed_product_native_launch(Path(sys.argv[1]), review=unexpected_approval, confirm=unexpected_approval)
    except ValueError as exc:
        if str(exc) != 'operator Catalog receipt has invalid canonical fields':
            raise
    else:
        raise AssertionError('read-only split site staged a native writer launch')
    first._event(sys.stdout, 'split-writer-launch-rejected')
""" if read_fit_ap else ""
    first = setup + failure + """
code = first.main()
if code == 0:
    # Reopen only the fixture DATA root in the same approved first-run child.
    # The TEST parent must not call the persistent DATA admission API.
    from netconsole.storage.v2_persistent_bootstrap import pin_persistent_windows_root

    with pin_persistent_windows_root(Path(sys.argv[2])) as pinned:
        first._event(sys.stdout, 'fixture-data-identity', root=str(pinned.canonical_root),
                     volume_id=pinned.volume_id, file_id=pinned.file_id)
""" + check_write_boundary + "\nraise SystemExit(code)\n"
    steps = [{"command": "preview-first-empty-fit-ap-split", "display_name": "Synthetic split site", "data_parent": str(business)},
             {"command": "confirm-first-import", "preview_id": _PREVIEW_ID}]
    root = business / "NetConsoleData-v2"
    marker = root / ".netconsole-v2-persistent"
    selection_path = operator / "catalog-selection.json"
    receipt_path = operator / "catalog-control" / "catalog-enrollment.json"

    def record_check(name, **details):
        with (evidence / "checks.jsonl").open("a", encoding="utf-8") as log:
            log.write(json.dumps(dict(check=name, **details)) + "\n")

    def create(role, *, success):
        with _owned_child([sys.executable, "-B", "-c", first, str(operator), str(root)], evidence=evidence,
                          role=role, launch_id=None, env=env, request=request) as (child, events):
            child.stdin.write("".join(json.dumps(step) + "\n" for step in steps))
            child.stdin.close()
            assert child.wait(timeout=20) == (0 if success else 1), role
            messages = []
            for event in iter(lambda: events.get(timeout=5), _END):
                if isinstance(event, ValueError):
                    raise event
                messages.append(event)
            names = [event["event"] for event in messages]
            if success:
                expected = ["preview", "created", "fixture-data-identity"]
                if read_fit_ap:
                    expected.append("split-writer-launch-rejected")
                assert names == expected, names
                return messages[2]
            if fail_before_publish:
                assert names == ["preview", "failed"], names
            else:
                assert names == ["failed"], names

    identity = create("first-run", success=not fail_before_publish)
    if fail_before_publish:
        assert "canonical Static DDL rejected" in (evidence / "first-run.stderr.log").read_text(encoding="utf-8")
        assert json.loads(marker.read_bytes())["state"] == "INCOMPLETE"
        assert not (root / "1").exists()
        assert not selection_path.exists() and not receipt_path.exists()
        record_check("stage-rejected", marker_state="INCOMPLETE", published=False, registered=False)
        return

    selection = read_fixed_catalog_selection(operator)
    receipt = read_approved_catalog_receipt(selection.location, expected_site_id=1, expected_site_schema=4)
    assert receipt.root == root and (selection.site_id, receipt.site_id, receipt.site_schema) == (1, 1, 4)
    assert identity == {"event": "fixture-data-identity", "root": str(receipt.root),
                        "volume_id": receipt.root_volume_id, "file_id": receipt.root_file_id}
    raw = marker.read_bytes()
    ready_marker = json.loads(raw)
    assert ready_marker["state"] == "READY" and ready_marker["site_schema"] == 4
    assert decode_id(ready_marker["site_id"]) == 1
    assert sha256(raw).hexdigest() == receipt.ready_marker_sha256
    for field in ("root_volume_id", "root_file_id", "static_snapshot_sha256"):
        assert ready_marker[field] == getattr(receipt, field)
    site = root / "1"
    domains = {f"{name}.sqlite3": name for name in ("static", "dynamic", "tasks", "history")}
    assert {path.name for path in site.glob("*.sqlite3")} == domains.keys()
    for filename, domain in domains.items():
        with closing(sqlite3.connect((site / filename).as_uri() + "?mode=ro", uri=True)) as db:
            assert db.execute("SELECT site_id, domain, version FROM site_meta").fetchall() == [(1, domain, 4)]
            assert db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
            assert db.execute("PRAGMA foreign_key_check").fetchall() == []

    def snapshot():
        files = [marker, selection_path, receipt_path, *(site / name for name in domains)]
        listing = {str(path.relative_to(root)) for path in root.rglob("*")}
        controls = {str(path.relative_to(operator)) for path in operator.rglob("*")}
        return {path: path.read_bytes() for path in files}, listing, controls

    record_check("first-ready", domains=list(domains.values()), site_id=1, site_schema=4,
                 ready_marker_sha256=receipt.ready_marker_sha256)
    if read_fit_ap:
        assert not list(selection.location.directory.glob("product-native-launch*"))
        record_check("split-writer-launch-rejected", approval_reached=False, launch_proof_created=False)
    baseline = snapshot()
    create("repeat-create", success=False)
    assert snapshot() == baseline
    record_check("repeat-rejected", directories_and_bytes_unchanged=True)

    def run(*, role, launch_id, permitted, stale_launch=None):
        child_source = _CHILD.replace("raise SystemExit(managed.serve_from_parent(", """
original_split = managed._serve_split_catalog
def explain_split(*args, **kwargs):
    try:
        return original_split(*args, **kwargs)
    except Exception:
        traceback.print_exc()
        raise
managed._serve_split_catalog = explain_split
raise SystemExit(managed.serve_from_parent(""")
        command = [sys.executable, "-B", "-c", child_source, str(operator), str(renderer), "current",
                   str(control_temp / "arm"), "device-replacement"]
        with _owned_child(command, evidence=evidence, role=role, launch_id=launch_id,
                          env=env, request=request) as (child, events):
            wire = {"schema": 1, "profile": "persistent-readonly", "operator_directory": str(operator),
                    "session_token": _TOKEN, "launch_id": launch_id}
            child.stdin.write(json.dumps(wire) + "\n")
            child.stdin.flush()
            event = _next_event(events)
            if not permitted:
                assert event == {"event": "startup-blocked"}, event
                # Keep stdin open until the child exits, so EOF is not the cause.
                assert child.wait(timeout=10) == 1
                assert events.get(timeout=5) is _END, "rejected child emitted additional events"
                return

            assert event["event"] == "listening", event
            assert event["site_id"] == "1" and event["site_choices"] == ["1"]
            assert event["launch_id"] == event["requested_launch_id"] == launch_id
            assert type(event["port"]) is int and 0 < event["port"] <= 65535
            code, ready = _call(event, "GET", "/api/v2/integer/ready")
            assert code == 200 and ready["site_schema"] == 4 and ready["write_enabled"] is False, ready
            assert _call(event, "POST", "/api/v2/integer/syslog/reopen")[0] == 404
            if read_fit_ap:
                suffix = f"?site_id=1&requested_launch_id={launch_id}"
                collect = "/api/v2/integer/catalog/ac-fit-ap-resources/collect" + suffix + "&ac_id=1&address_id=1"
                code, rejection = _call(event, "POST", collect)
                assert (code, rejection) == (404, {"detail": "Not Found"})
                record_check("split-ac-collection-unmounted", launch_id=launch_id, http_status=code)
                path = "/api/v2/integer/catalog/acs/1/fit-aps"
                with closing(HTTPConnection("127.0.0.1", event["port"], timeout=3)) as connection:
                    connection.request("GET", path + suffix)
                    assert connection.getresponse().status == 401
                if stale_launch is not None:
                    with closing(HTTPConnection("127.0.0.1", event["port"], timeout=3)) as connection:
                        old_scope = f"?site_id=1&requested_launch_id={stale_launch}"
                        connection.request("GET", path + old_scope, headers={"x-netconsole-session": _TOKEN})
                        reply = connection.getresponse()
                        assert reply.status == 409 and reply.getheader("Cache-Control") == "no-store"
                        assert json.loads(reply.read()) == {"detail": "FIT-AP catalog scope changed"}
                        record_check("stale-scope", launch_id=launch_id, requested_launch_id=stale_launch,
                                     http_status=reply.status, cache_control=reply.getheader("Cache-Control"))
                code, page = _call(event, "GET", path + suffix + "&limit=1")
                assert code == 200 and page["site_id"] == 1 and page["launch_id"] == launch_id
                assert str(page["next_after_fit_ap_id"]) == "1"
                assert page["items"] == [{"entity_kind": "FIT_AP", "fit_ap_id": 1, "ac_id": 1,
                                          "name": "AP same number", "retired": False}]
                code, last = _call(event, "GET", path + suffix + "&limit=1&after_fit_ap_id=1")
                assert code == 200 and last["items"][0]["fit_ap_id"] == 2 and last["next_after_fit_ap_id"] is None
                code, detail = _call(event, "GET", path + "/1" + suffix)
                assert code == 200 and detail == {"site_id": 1, "launch_id": launch_id, **page["items"][0]}
                assert _call(event, "GET", path + "/3" + suffix)[0] == 404
                assert _call(event, "POST", path + "/1" + suffix)[0] == 405
            child.stdin.write('{"command":"shutdown"}\n')
            child.stdin.flush()
            # Prove the command closes the child without relying on EOF.
            assert child.wait(timeout=10) == 0
            assert _next_event(events, timeout=5) == {"event": "closed"}
            assert events.get(timeout=5) is _END
            record_check("managed-closed", launch_id=launch_id, site_id=1, site_schema=4,
                         ready_status=200, fit_ap_read=read_fit_ap)

    first_launch = "c" * 32
    run(role="managed-start", launch_id=first_launch, permitted=True)
    if read_fit_ap:
        run(role="managed-reopen", launch_id="d" * 32, permitted=True, stale_launch=first_launch)
    assert snapshot() == baseline
    with closing(sqlite3.connect((site / "tasks.sqlite3").as_uri() + "?mode=rw", uri=True)) as db, db:
        assert db.execute("UPDATE site_meta SET version=3 WHERE site_id=1 AND domain='tasks' AND version=4").rowcount == 1
    mixed = snapshot()
    run(role="managed-mixed", launch_id="e" * 32, permitted=False)
    assert snapshot() == mixed
