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
def test_native_v4_reservation_precheck(control_temp, request, tmp_path):
    from netconsole.core.runtime_environment import runtime_mode
    from netconsole.core.runtime_mode import RuntimeMode
    assert runtime_mode() is RuntimeMode.TEST
    scenario = "fresh-both"  # noqa: F811
    fail_before_publish = scenario == "stage-rejected"
    read_fit_ap = True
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
        value['records']['management_addresses'] = [[1,1,'PRIMARY','192.0.2.10']]
        value['records']['sources'] = [[1,'synthetic source']]
        value['records']['source_generations'] = [[1,1]]
        value['records']['source_device_bindings'] = [[1,1,1,1]]
        value['records']['fit_ap_management_addresses'] = [[1,1,'FIT_AP','PRIMARY','192.0.2.11']]
        value['records']['source_fit_ap_bindings'] = [[1,1,1,1,'FIT_AP']]
        raw = first._canonical(value)
        digest = sha256(raw).hexdigest()
        offer = offer | {'devices': 2, 'installed_snapshot_sha256': digest, 'source_snapshot_sha256': digest}
        yield offer, selected, raw, op, data, target
first.first_empty_preview = fixture_preview
"""
    first = setup + failure + """
code = first.main()
if code == 0:
    # Reopen only the fixture DATA root in the same approved first-run child.
    # The TEST parent must not call the persistent DATA admission API.
    from netconsole.storage.v2_persistent_bootstrap import pin_persistent_windows_root

    with pin_persistent_windows_root(Path(sys.argv[2])) as pinned:
        first._event(sys.stdout, 'fixture-data-identity', root=str(pinned.canonical_root),
                     volume_id=pinned.volume_id, file_id=pinned.file_id)
raise SystemExit(code)
"""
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
                assert names == ["preview", "created", "fixture-data-identity"], names
                return messages[-1]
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


    probe = r'''

from contextlib import ExitStack, closing
from dataclasses import replace
from pathlib import Path
import json, sqlite3, sys
from netconsole.core.runtime_environment import runtime_mode
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.storage.v2_catalog_operator_receipt import read_fixed_catalog_selection, read_approved_catalog_receipt, _protected_profile
from netconsole.storage.v2_persistent_bootstrap import pin_persistent_windows_root
from netconsole.application.rail_transit import v2_integer_persistent_collector_lease as lease
from netconsole.application.rail_transit.v2_integer_persistent_bootstrap import _write_marker_handle
from netconsole.application.rail_transit.v2_persistent_syslog_raw_run import _create_file
from netconsole.backend import v2_product_fit_ap_optical_approval as optical
from netconsole.repositories.v2_persistent_catalog import TrustedV2CatalogEnrollment
import os
assert runtime_mode() is RuntimeMode.DESKTOP
assert os.environ['NETCONSOLE_RUNTIME_MODE']=='desktop-development'
assert os.environ['NETCONSOLE_ALLOW_PRODUCTION_WRITE']=='0'
assert not any(k in os.environ for k in ('NETCONSOLE_DATA_ROOT','NETCONSOLE_STORAGE_MODE','NETCONSOLE_DEV_REAL_DATA'))
assert Path(sys.argv[2]).is_relative_to(Path(os.environ['NETCONSOLE_TEST_WINDOWS_CONTROL_DIR']).parent)
assert 'nc-v2-native-control-d206-' in str(Path(sys.argv[2]))
operator=Path(sys.argv[1]); root=Path(sys.argv[2]); folder=root/'1'
selection=read_fixed_catalog_selection(operator)
receipt=read_approved_catalog_receipt(selection.location,expected_site_id=1,expected_site_schema=4)
enrollment=TrustedV2CatalogEnrollment(root,1,receipt.ready_marker_sha256,receipt.root_volume_id,receipt.root_file_id,receipt.static_snapshot_sha256,site_schema=4)
with pin_persistent_windows_root(root) as pinned, ExitStack() as held:
    def identity(path):
        handle, obj=pinned.api.open_checked(path,held,directory=False,read_control=True,snapshot_reader=True)
        pinned.acl.check(handle,protected=False)
        assert f'{int(obj.volume):016x}'==receipt.root_volume_id
        return bytes(obj.file_id).hex()
    guard_id=identity(folder/lease._GUARD); static_id=identity(folder/'static.sqlite3')
record=dict(kind=optical._KIND,schema=1,site_id='1',root_volume_id=receipt.root_volume_id,root_file_id=receipt.root_file_id,ready_marker_sha256=receipt.ready_marker_sha256,static_snapshot_sha256=receipt.static_snapshot_sha256,launch_id='a'*32,source_id=1,generation_id=1,controller_local_id=1,target_local_id=1,ac_id=1,fit_ap_id=1,address_id=1,role='PRIMARY',address='192.0.2.11',session_id=1,sequence=1,guard_file_id=guard_id,static_file_id=static_id,dynamic_file_id='5'*32,raw_directory_id='6'*32,raw_file_id='7'*32,receipt_file_id='8'*32,evidence_volume_id=receipt.root_volume_id,evidence_file_id='9'*32)
# New TEST-only protected approval, never a production credential or writer.
with _protected_profile(selection.location.directory) as control, ExitStack() as held:
    handle,_=_create_file(control,control.canonical_root/optical._FILENAME,held,{control.file_id})
    _write_marker_handle(handle,optical._canonical(record))
files=[root/'.netconsole-v2-persistent',folder/'ready',folder/lease._GUARD,*[folder/(name+'.sqlite3') for name in ('static','dynamic','tasks','history')],operator/'catalog-selection.json',selection.location.directory/'catalog-enrollment.json',selection.location.directory/optical._FILENAME]
def snapshot(): return {str(p):p.read_bytes() for p in files}
before=snapshot()
assert optical._check_split_optical_target(enrollment,record) is None
approval=lease.ApprovedV2CollectorReservation(enrollment,guard_id)
with lease._reserve_persistent_v2_collector(approval,approved_static_file_id=static_id) as view:
    assert view.site_schema==4
    with closing(view._open('static')) as db:
        assert db.execute('PRAGMA query_only').fetchone()==(1,)
        try: db.execute('CREATE TABLE forbidden(value)')
        except sqlite3.OperationalError: pass
        else: raise AssertionError('DDL accepted')
try: view._open('static')
except ValueError: pass
else: raise AssertionError('closed lease accepted')
def rejected(fn):
    try: fn()
    except (ValueError,PermissionError,LookupError,OSError): return
    raise AssertionError('invalid reservation accepted')
def reserve(a=approval,**kw):
    with lease._reserve_persistent_v2_collector(a,**kw): raise AssertionError('invalid lease yielded')
for field,value in [('ac_id',2),('fit_ap_id',2),('address_id',2),('source_id',2),('generation_id',2),('controller_local_id',2),('target_local_id',2),('role','BACKUP'),('address','192.0.2.10'),('static_file_id','e'*32),('guard_file_id','e'*32)]:
    rejected(lambda f=field,v=value: optical._check_split_optical_target(enrollment,record|{f:v}))
for changes in [dict(approved_root_file_id='e'*32),dict(approved_ready_marker_sha256='e'*64),dict(approved_snapshot_sha256='e'*64),dict(site_id=2)]:
    rejected(lambda c=changes: optical._check_split_optical_target(replace(enrollment,**c),record))
rejected(lambda: reserve())
rejected(lambda: reserve(approved_static_file_id=static_id,native_static_write=True))
rejected(lambda: lease.ApprovedV2CollectorReservation(replace(enrollment,approved_snapshot_sha256=None),guard_id))
for action in ('grant','owner'):
    try:
        if action=='grant':
            with optical._hold_native_grant(selection,receipt,'a'*32): raise AssertionError('v4 grant yielded')
        else:
            from netconsole.core.v2_collection_resources import ResourceBudget
            optical.ProductFitApOpticalOwner(selection,receipt,'a'*32,session=object(),budget=ResourceBudget(),sample=lambda:None)
    except PermissionError as exc: assert 'capture authorization unavailable' in str(exc),str(exc)
    else: raise AssertionError('owner constructed')
assert snapshot()==before
for missing in (root/'.netconsole-v2-persistent',folder/lease._GUARD,folder/'static.sqlite3'):
    moved=missing.with_name(missing.name+'.d206-held')
    missing.rename(moved)
    try: rejected(lambda: optical._check_split_optical_target(enrollment,record))
    finally: moved.rename(missing)
static=folder/'static.sqlite3'
original=static.read_bytes()
try:
    with closing(sqlite3.connect(static)) as db,db:
        db.execute("UPDATE devices SET name='changed TEST snapshot' WHERE device_id=1")
    rejected(lambda: optical._check_split_optical_target(enrollment,record))
finally: static.write_bytes(original)
assert snapshot()==before
print('D206_NATIVE_PRECHECK_PASS exact_binding readonly closed mismatch missing_pin writer_rejected protected_grant_owner_rejected unchanged',flush=True)
'''
    with _owned_child([sys.executable, '-B', '-c', probe, str(operator), str(root)],
                      evidence=evidence, role='reservation', launch_id=None, env=env, request=request) as (child, events):
        child.stdin.close()
        assert child.wait(timeout=30) == 0
    assert 'D206_NATIVE_PRECHECK_PASS' in (evidence/'reservation.stdout.jsonl').read_text(encoding='utf-8')
    # Retain redacted native transcripts in the named TEST run before CONTROL cleanup.
    import shutil
    shutil.copytree(evidence, tmp_path / 'native-evidence')
