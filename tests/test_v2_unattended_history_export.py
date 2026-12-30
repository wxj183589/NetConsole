from contextlib import closing
from dataclasses import replace
from hashlib import sha256
from threading import Event
from types import SimpleNamespace
import base64
import json
import sqlite3

import pytest

from netconsole.application.rail_transit.v2_persistent_heartbeat import _receipt, _project
from netconsole.application.rail_transit.v2_persistent_syslog_segment import _encode_records, _decode, PersistentSyslogSeal
from netconsole.application.rail_transit.v2_persistent_syslog_history import _base_rows
from netconsole.backend.v2_unattended_history_export import build_v2_unattended_history_export
from netconsole.backend import v2_unattended_history_export as enrolled_export
from netconsole.core.v2_history_index_scope import history_epoch_millis, history_epoch_nanos, history_utc_millis
from netconsole.repositories import v2_integer_foundation as foundation
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.repositories.v2_persistent_collection_tasks import (
    CollectionHistoryItem, CollectionTaskStatus, admit_collection_task, finish_collection_task,
    read_collection_history, read_collection_task, read_collection_raw_evidence, transition_collection_task,
)
from netconsole.repositories.v2_persistent_history_index import MeshHistoryIndexItem
from netconsole.repositories.v2_persistent_heartbeat_facts import publish_native_heartbeat_fact
from netconsole.repositories.v2_persistent_syslog_facts import _publish_verified_syslog_facts
from netconsole.repositories.v2_persistent_syslog_facts import read_stopped_copy_syslog_facts
from netconsole.services.ground_unattended.integer_syslog_ingress import (
    IntegerSyslogRawAdmission, IntegerSyslogEnvelope, IntegerSyslogTransport,
)

_OBSERVED = 1_800_000_000_000_000_000


@pytest.mark.parametrize(("value", "expected"), [
    ("1970-01-01T08:00:00.000000001+08:00", 1),
    ("1969-12-31T23:59:59.999999999Z", -1),
    ("1969-12-31T23:00:00-01:00", 0),
    ("", None),
])
def test_history_epoch_nanos_preserves_explicit_offset_and_precision(value, expected):
    assert history_epoch_nanos(value) == expected


@pytest.mark.parametrize(("invalid_start", "message"), [
    ("", "导出时间范围必须为非空"),
    ("2027-01-15T08:00:00-00:00", "请提供带时区的 ISO 时间"),
    ("2027-01-15T08:00:00", "请提供带时区的 ISO 时间"),
    ("2027-01-15T08:00:00.0000000001Z", "请提供带时区的 ISO 时间"),
    ("2027-01-15T08:00:00+01:60", "请提供带时区的 ISO 时间"),
    ("2027-02-29T08:00:00Z", "请提供带时区的 ISO 时间"),
])
def test_stopped_copy_syslog_export_rejects_invalid_window_before_reading(invalid_start, message):
    with pytest.raises(ValueError, match=message):
        build_v2_unattended_history_export(
            None, operation="SYSLOG", from_at=invalid_start, before_at="2027-02-01T08:00:00Z",
            device_id=None, address_id=None, stopped_copy=True,
            read_history=None, read_task=None, read_raw=None,
        )


@pytest.fixture
def site(tmp_path):
    folder = tmp_path / "19"
    folder.mkdir()
    foundation._build_integer_site(folder, 19, include_formal_heartbeat=True, include_formal_syslog=True)
    return _ReadOnlySite(folder, 19, Event())


def _seed(site, operation, *, publish=True, device_id=17, address_id=13, target_ip="192.0.2.1", syslog_span_ns=1,
          heartbeat_run_id=111, heartbeat_role="PRIMARY", heartbeat_sequence=222,
          heartbeat_received_at="2027-01-15T08:00:00.000+08:00", observed_at_ns=_OBSERVED, admitted_at_ns=None):
    if operation == "HEARTBEAT":
        scope = (heartbeat_run_id, heartbeat_sequence, site.site_id, 3, 4, device_id, address_id, heartbeat_role, target_ip)
        slot = SimpleNamespace(scope=lambda: scope, target=scope[-1])
        payload = json.dumps({"resp": {"host": target_ip, "seq": 9, "rtt": 2.5}}, separators=(",", ":")).encode()
        stamp = heartbeat_received_at
        receipt, seal = _receipt(slot, payload, stamp, 200)
        row = _project(slot, payload, stamp, 200, seal)
        locator = f"heartbeat/run-{heartbeat_run_id}/{heartbeat_sequence}.raw"
        if publish:
            publish_native_heartbeat_fact(site, site.directory / "history.sqlite3", scope[:2], row)
        count = 1
        target = dict(source_id=3, generation_id=4, device_id=device_id, address_id=address_id, role=heartbeat_role)
    else:
        scope = IntegerSyslogRawAdmission(site.site_id, 111, 222, 333)
        # 64 long IPv6 observations produce a valid native receipt large enough
        # to catch the previous (non-Syslog) 4 KiB receipt limit in formal export.
        messages = tuple(IntegerSyslogEnvelope(
            site.site_id, scope.run_id, scope.session_id, scope.raw_stream_id, seq,
            f"<13>Jan 15 00:00:01 switch audit-{seq}".encode(), "2001:db8:ffff:ffff:ffff:ffff:ffff:ffff",
            514, IntegerSyslogTransport.TCP if seq % 2 else IntegerSyslogTransport.UDP, _OBSERVED + seq*syslog_span_ns,
        ) for seq in range(1, 65))
        revision = "a" * 64
        payload, receipt = _encode_records(scope, revision, 1, 1, messages)
        assert len(receipt) > 4096
        seal = PersistentSyslogSeal(len(messages), sha256(payload).hexdigest(), sha256(receipt).hexdigest())
        slot = SimpleNamespace(scope=scope, settings_revision=revision, segment_id=1, first_sequence=1)
        locator = "syslog/run-111-session-222-stream-333/1.raw"
        if publish:
            rows = _base_rows(slot, seal, _decode(slot, seal, payload, receipt))
            _publish_verified_syslog_facts(
                site, site.directory / "history.sqlite3", rows,
                mapped_rows=tuple((*row, None, None, "UNMAPPED") for row in rows),
            )
        count = 64
        target = dict(source_id=None, generation_id=None, device_id=None, address_id=None, role=None)

    path = site.directory / "raw" / locator
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)
    path.with_suffix(".receipt").write_bytes(receipt)
    admission = admit_collection_task(
        site, operation=operation, session_id=None,
        admitted_at_ns=observed_at_ns-1 if admitted_at_ns is None else admitted_at_ns, **target,
    )
    transition_collection_task(site, admission, expected="ADMITTED", state="RUNNING")
    finish_collection_task(
        site, admission, outcome="OBSERVED", fact_count=count, raw_receipt_sha256=sha256(receipt).hexdigest(),
        raw_file_id="b"*32, receipt_file_id="c"*32, raw_locator=locator, observed_at_ns=observed_at_ns,
    )
    return admission, payload, receipt


def _build(site, operation="HEARTBEAT", **overrides):
    kwargs = dict(operation=operation, from_at="2027-01-15T00:00:00Z", before_at="2027-01-16T00:00:00Z",
                  device_id=17 if operation == "HEARTBEAT" else None, address_id=13 if operation == "HEARTBEAT" else None,
                  read_history=read_collection_history, read_task=read_collection_task, read_raw=read_collection_raw_evidence)
    kwargs.update(overrides)
    return build_v2_unattended_history_export(site, **kwargs)


@pytest.mark.parametrize("operation,count", [("HEARTBEAT", 1), ("SYSLOG", 64)])
def test_export_reconciles_actual_tasks_history_raw_receipt_and_facts(site, operation, count):
    admission, raw, receipt = _seed(site, operation)
    payload = json.loads(_build(site, operation))
    assert payload["evidence"] == "V2_TASKS_HISTORY_RAW_FACTS_RECONCILED"
    assert payload["interval"]["end_inclusive"] is False
    item = payload["items"][0]
    assert item["task"]["state"] == "COMPLETED" and item["task"]["task_id"] == admission.task_id
    assert base64.b64decode(item["raw"]["payload_base64"]) == raw
    assert base64.b64decode(item["raw"]["receipt_base64"]) == receipt
    assert len(item["facts"]) == count
    assert all(fact["receipt_sha256"] == sha256(receipt).hexdigest() for fact in item["facts"])
    if operation == "HEARTBEAT":
        assert item["facts"][0]["rtt_ms"] == 2.5
    else:
        assert [fact["sequence"] for fact in item["facts"]] == list(range(1, 65))
        assert item["facts"][0]["mapping_state"] == "UNMAPPED"
        assert item["facts"][0]["transport"] == "TCP"
        assert item["facts"][1]["transport"] == "UDP"


def test_stopped_copy_syslog_query_filters_exact_run_and_session(site):
    _seed(site, "SYSLOG")
    with closing(sqlite3.connect(site.directory / "history.sqlite3")) as db, db:
        db.execute("UPDATE syslog_facts SET device_id=17,address_id=13,mapping_state='MAPPED'")

    rows, more = read_stopped_copy_syslog_facts(
        site, device_id=17, address_id=13, run_id=111, session_id=222,
        received_from_ns=_OBSERVED, received_before_ns=_OBSERVED + 1_000_000, limit=64, max_work=2000,
    )
    assert len(rows) == 64 and not more
    assert {row[3] for row in rows} == {111}
    assert {row[0] for row in rows} == {222}

    rows, more = read_stopped_copy_syslog_facts(
        site, device_id=17, address_id=13, run_id=112, received_from_ns=_OBSERVED,
        received_before_ns=_OBSERVED + 1_000_000, limit=64, max_work=2000,
    )
    assert rows == () and not more


def test_export_can_filter_exact_collection_session(site):
    admission, _raw, _receipt = _seed(site, "HEARTBEAT")
    payload = json.loads(_build(site, "HEARTBEAT", collection_id=admission.session_id))
    assert [item["task"]["task_id"] for item in payload["items"]] == [admission.task_id]
    assert payload["collection_id"] == admission.session_id


@pytest.mark.parametrize("operation", ["HEARTBEAT", "SYSLOG"])
def test_export_rejects_missing_facts_despite_matching_tasks_history_and_raw(site, operation):
    _seed(site, operation, publish=False)
    with pytest.raises(ValueError, match="实际 Facts"):
        _build(site, operation)


@pytest.mark.parametrize("operation, mutation", [
    ("HEARTBEAT", "UPDATE heartbeat_facts SET rtt_ms=4.5"),
    ("HEARTBEAT", "UPDATE heartbeat_facts SET address_id=999"),
    ("SYSLOG", "UPDATE syslog_facts SET message='tampered' WHERE sequence=1"),
    ("SYSLOG", "DELETE FROM syslog_facts WHERE sequence=1"),
])
def test_export_rejects_actual_fact_mismatch_even_when_metadata_counts_match(site, operation, mutation):
    _seed(site, operation)
    with closing(sqlite3.connect(site.directory / "history.sqlite3")) as db, db:
        db.execute(mutation)
    with pytest.raises(ValueError, match="实际 Facts"):
        _build(site, operation)


@pytest.mark.parametrize("change", [{"state":"RAW_ONLY"}, {"fact_count":99}, {"session_id":999}])
def test_export_rejects_inconsistent_task(site, change):
    _seed(site, "HEARTBEAT")
    with pytest.raises(ValueError, match="不一致"):
        _build(site, read_task=lambda *args: replace(read_collection_task(*args), **change))


def test_export_rejects_task_raw_receipt_digest_mismatch(site):
    _seed(site, "HEARTBEAT")
    with closing(sqlite3.connect(site.directory / "tasks.sqlite3")) as db, db:
        db.execute("UPDATE collection_admissions SET raw_receipt_sha256=?", ("d" * 64,))
    with pytest.raises(ValueError, match="Tasks/Facts 状态不一致"):
        _build(site)


def test_export_rejects_raw_only_even_if_facts_are_present(site):
    _seed(site, "HEARTBEAT")
    with closing(sqlite3.connect(site.directory / "history.sqlite3")) as db, db:
        db.execute("UPDATE collection_history_index SET outcome='RAW_ONLY'")
    with pytest.raises(ValueError, match="不完整"):
        _build(site)


def test_export_rejects_invalid_scope(site):
    with pytest.raises(ValueError, match="非空"):
        _build(site, from_at="2027-01-16T00:00:00Z", before_at="2027-01-15T00:00:00Z")
    with pytest.raises(ValueError, match="Syslog"):
        _build(site, "SYSLOG", device_id=17, address_id=13)


def test_formal_catalog_export_route_requires_committed_facts(site, monkeypatch):
    # Exercise actual authenticated product route/SQLite; only native Windows
    # Catalog lease acquisition is replaced by the isolated synthetic lease.
    from contextlib import contextmanager
    from fastapi.testclient import TestClient
    from netconsole.backend import v2_persistent_catalog as backend

    first, _, _ = _seed(site, "HEARTBEAT")
    second, _, _ = _seed(site, "HEARTBEAT", heartbeat_run_id=first.session_id)
    assert first.session_id != second.session_id

    @contextmanager
    def held(_enrollment):
        yield site

    monkeypatch.setattr(backend, "open_pinned_catalog_scope", held)
    token = "synthetic-desktop-session-export-12345"
    launch = "a" * 32
    request = {"site_id": str(site.site_id), "requested_launch_id": launch,
               "operation": "HEARTBEAT", "device_id": "17", "address_id": "13",
               "from_at": "2027-01-15T00:00:00Z", "before_at": "2027-01-16T00:00:00Z"}
    enrollment = backend.TrustedV2CatalogEnrollment(site.directory.parent, site.site_id, "b" * 64)
    endpoint = "/api/v2/integer/unattended/history/export"
    with backend.open_v2_persistent_catalog(enrollment, session_token=token, launch_id=launch) as app, TestClient(app) as client:
        assert client.get(endpoint, params=request).status_code == 401
        headers = {"x-netconsole-session": token}
        assert client.get(endpoint, params={**request, "site_id":"20"}, headers=headers).status_code == 409
        prohibited = client.get(endpoint, params={**request, "operation":"QUICK_PING"}, headers=headers)
        assert prohibited.status_code == 409 and "content-disposition" not in prohibited.headers
        response = client.get(endpoint, params=request, headers=headers)
        assert response.status_code == 200
        items = response.json()["items"]
        assert [item["task"]["session_id"] for item in items] == [first.session_id, second.session_id]
        assert [item["facts"][0]["run_id"] for item in items] == [111, first.session_id]
        assert items[0]["facts"][0]["rtt_ms"] == 2.5
        assert response.headers["content-disposition"].startswith("attachment;")
        # A requested run can share its integer with a different run's task session.
        scoped = client.get(endpoint, params={**request, "collection_id": str(first.session_id)}, headers=headers)
        assert scoped.status_code == 409 and "content-disposition" not in scoped.headers
        assert "运行筛选" in scoped.json()["detail"]
        with closing(sqlite3.connect(site.directory / "tasks.sqlite3")) as db, db:
            db.execute("UPDATE collection_admissions SET raw_receipt_sha256=?", ("d" * 64,))
        mismatch = client.get(endpoint, params=request, headers=headers)
        assert mismatch.status_code == 409
        assert "content-disposition" not in mismatch.headers
        with closing(sqlite3.connect(site.directory / "history.sqlite3")) as db, db:
            db.execute("DELETE FROM heartbeat_facts")
        rejected = client.get(endpoint, params=request, headers=headers)
        assert rejected.status_code == 409
        assert "content-disposition" not in rejected.headers


def test_enrolled_syslog_export_refuses_cut_original_segment_without_attachment(site, monkeypatch):
    from contextlib import contextmanager
    from datetime import UTC, datetime, timedelta
    from netconsole.backend import v2_unattended_history_export as export
    from netconsole.backend import v2_product_runtime_syslog_history as native_replay
    from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission
    from netconsole.storage import v2_catalog_operator_receipt as controls

    admission,payload,receipt = _seed(site,"SYSLOG",syslog_span_ns=1_000_000)
    bound = read_collection_history(site,operation="SYSLOG",device_id=None,address_id=None)[0]
    facts = export._committed_facts(site,bound,payload,receipt)
    rows = tuple(tuple(item[name] for name in export._SYSLOG_FIELDS) for item in facts)
    runtime = object.__new__(ProductRuntimeAdmission)
    runtime._selection = SimpleNamespace(location=SimpleNamespace(directory=site.directory.parent,volume_id="v",file_id="f"))

    @contextmanager
    def held(_runtime, *, exclusive=False):
        assert exclusive
        yield site,None,None

    @contextmanager
    def protected(_path):
        yield SimpleNamespace(volume_id="v",file_id="f")

    # Isolate the segment boundary policy; the supplied row sequence was
    # actually decoded from the original persisted fixture Raw/receipt above.
    monkeypatch.setattr(ProductRuntimeAdmission,"hold_site",held)
    monkeypatch.setattr(ProductRuntimeAdmission,"collector_guard_drained",property(lambda _: True))
    monkeypatch.setattr(controls,"_protected_profile",protected)
    monkeypatch.setattr(native_replay,"_runtime_run_evidence",lambda *_: (None,None))
    monkeypatch.setattr(native_replay,"read_enrolled_syslog_segment",lambda *_: (bound,rows,payload,receipt))
    epoch = datetime(1970,1,1,tzinfo=UTC)
    start = (epoch+timedelta(milliseconds=_OBSERVED//1_000_000)).isoformat(timespec="milliseconds")
    cut = (epoch+timedelta(milliseconds=_OBSERVED//1_000_000+32)).isoformat(timespec="milliseconds")
    end = (epoch+timedelta(milliseconds=_OBSERVED//1_000_000+65)).isoformat(timespec="milliseconds")
    selection = dict(operation="SYSLOG",from_at=start,before_at=cut,device_id=None,address_id=None)
    with pytest.raises(ValueError,match="截断 Syslog 原始封段"):
        export.build_enrolled_unattended_history_export(runtime,**selection)
    spool = export.build_enrolled_unattended_history_export(runtime,**(selection|{"before_at":end}))
    doc = json.loads(b"".join(export.iter_enrolled_export(spool)))
    assert spool.closed and doc["summary"] == {"items":1,"facts":64,"complete_committed_range":True}
    monkeypatch.setattr(native_replay,"read_enrolled_syslog_segment",
                        lambda *_: (replace(bound, outcome="RAW_ONLY"), rows, payload, receipt))
    with pytest.raises(ValueError, match="已提交 Facts"):
        export.build_enrolled_unattended_history_export(runtime,**(selection|{"before_at":end}))


def test_enrolled_mesh_export_reconciles_history_tasks_facts_and_raw(monkeypatch):
    from contextlib import contextmanager
    from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission
    from netconsole.repositories import v2_persistent_collection_tasks as tasks
    from netconsole.repositories import v2_persistent_history_index as history_index
    from netconsole.backend import v2_product_runtime_mr_history as mesh_history

    start_text = history_utc_millis("2027-01-15T00:00:00Z")
    before_text = history_utc_millis("2027-01-16T00:00:00Z")
    received = history_epoch_millis(start_text) * 1_000_000 + 1
    payload, receipt = b"mesh-raw", b"mesh-receipt"
    bound = CollectionHistoryItem(
        101, 202, 19, "MR_MESH_LINK", 3, 4, 17, 13, "PRIMARY", received,
        "OBSERVED", 1, sha256(receipt).hexdigest(), "a" * 32, "b" * 32,
        "mr_mesh_link/session-202/1.raw",
    )
    indexed = MeshHistoryIndexItem(
        bound.task_id, bound.session_id, bound.site_id, bound.operation, bound.source_id,
        bound.generation_id, bound.device_id, bound.address_id, bound.role, bound.observed_at_ns,
        1, bound.fact_count, bound.raw_receipt_sha256, bound.raw_file_id, bound.receipt_file_id,
        bound.raw_locator,
    )
    task = CollectionTaskStatus(101, 202, "MR_MESH_LINK", "COMPLETED", "OBSERVED", 1, received, bound.raw_receipt_sha256)
    site = SimpleNamespace(site_id=19, active=lambda: True)
    root = object()
    runtime = object.__new__(ProductRuntimeAdmission)

    @contextmanager
    def held(_runtime, *, exclusive=False):
        assert exclusive
        yield site, root, None

    monkeypatch.setattr(ProductRuntimeAdmission, "hold_site", held)
    monkeypatch.setattr(ProductRuntimeAdmission, "collector_guard_drained", property(lambda _: True))
    monkeypatch.setattr(tasks, "read_collection_history", lambda *args, **kwargs: (bound,))
    monkeypatch.setattr(tasks, "read_collection_task", lambda *_: task)
    monkeypatch.setattr(tasks, "read_collection_raw_evidence", lambda *_: (bound, payload, receipt))
    monkeypatch.setattr(history_index, "read_mesh_history_index", lambda *_args, **_kwargs: ((indexed,), False))
    monkeypatch.setattr(mesh_history, "_verified_command", lambda *_args, **_kwargs: (
        {"observations": [{"peer_name": "peer-a", "reported_link_state": "UP"}]}, payload, receipt,
    ))

    spool = enrolled_export.build_enrolled_unattended_history_export(
        runtime, operation="MR_MESH_LINK", from_at=start_text, before_at=before_text,
        device_id=17, address_id=13,
    )
    document = json.loads(b"".join(enrolled_export.iter_enrolled_export(spool)))
    assert document["operation"] == "MR_MESH_LINK"
    item = document["items"][0]
    assert item["origin"] == "NATIVE_CAPTURE"
    assert item["history"]["raw_receipt_sha256"] == sha256(receipt).hexdigest()
    assert item["task"]["operation"] == "MR_MESH_LINK"
    assert item["facts"] == [{"peer_name": "peer-a", "reported_link_state": "UP"}]
    assert base64.b64decode(item["raw"]["payload_base64"]) == payload
    assert base64.b64decode(item["raw"]["receipt_base64"]) == receipt


@pytest.mark.parametrize("opposite_run,selected_run,registered_role,allowed", [
    (112, 111, "PRIMARY", True),
    (112, None, "PRIMARY", False),
    (111, 111, "PRIMARY", False),
    (112, 111, "BACKUP", False),
])
def test_enrolled_heartbeat_export_checks_other_role_within_selected_run(
    monkeypatch, opposite_run, selected_run, registered_role, allowed,
):
    from contextlib import contextmanager, nullcontext
    from io import BytesIO
    import tempfile
    from netconsole.application.rail_transit import v2_persistent_history_index as probe_history
    from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission
    from netconsole.repositories import v2_persistent_collection_tasks as tasks

    runtime = object.__new__(ProductRuntimeAdmission)
    folder = "file:heartbeat-role-scope?mode=memory&cache=shared"
    site = SimpleNamespace(site_id=19, active=lambda: True, transaction_guard=nullcontext,
                           _open=lambda domain: sqlite3.connect(folder, uri=True))
    stamp = "2027-01-15T00:00:00.000+00:00"
    target_ip = "192.0.2.1"
    payload = b'{"resp":{"host":"192.0.2.1","seq":9,"rtt":2.5}}'

    def evidence(run, sequence, role):
        scope = (run, sequence, site.site_id, 3, 4, 17, 13, role, target_ip)
        slot = SimpleNamespace(scope=lambda: scope, target=target_ip)
        receipt, seal = _receipt(slot, payload, stamp, 200)
        return _project(slot, payload, stamp, 200, seal), receipt

    primary, receipt = evidence(111, 222, "PRIMARY")
    opposite, _ = evidence(opposite_run, 223, "BACKUP")
    bound = CollectionHistoryItem(101, 202, 19, "HEARTBEAT", 3, 4, 17, 13, "PRIMARY", _OBSERVED,
                                  "OBSERVED", 1, sha256(receipt).hexdigest(), "b"*32, "c"*32,
                                  "heartbeat/run-111/222.raw")
    terminal = CollectionTaskStatus(101, 202, "HEARTBEAT", "COMPLETED", "OBSERVED", 1, _OBSERVED, bound.raw_receipt_sha256)

    @contextmanager
    def held(_runtime, *, exclusive=False):
        assert exclusive
        yield site, None, None

    def verified(_site, _root, _held, **scope):
        assert (scope["run_id"], scope["sequence"], scope["role"], scope["include_raw"]) == (111, 222, "PRIMARY", True)
        return primary, bound, payload, receipt

    monkeypatch.setattr(ProductRuntimeAdmission, "hold_site", held)
    monkeypatch.setattr(ProductRuntimeAdmission, "collector_guard_drained", property(lambda _: True))
    monkeypatch.setattr(tempfile, "TemporaryFile", lambda **_: BytesIO())
    monkeypatch.setattr(probe_history, "read_enrolled_heartbeat_fact", verified)
    monkeypatch.setattr(tasks, "read_collection_task", lambda *_: terminal)
    selection = dict(operation="HEARTBEAT", from_at=stamp, before_at="2027-01-16T00:00:00Z",
                     device_id=17, address_id=13, collection_id=selected_run, role="PRIMARY")
    with closing(site._open("history")) as db:
        with db:
            db.execute("CREATE TABLE devices(device_id INTEGER PRIMARY KEY)")
            db.execute("CREATE TABLE management_addresses(address_id INTEGER PRIMARY KEY, device_id INTEGER, role TEXT)")
            db.execute("INSERT INTO devices VALUES (17)")
            db.execute("INSERT INTO management_addresses VALUES (13, 17, ?)", (registered_role,))
            db.execute(foundation._HEARTBEAT_FACTS_DDL)
            db.execute(foundation._HEARTBEAT_HISTORY_RANGE_DDL)
            db.executemany("INSERT INTO heartbeat_facts VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (primary, opposite))
        if registered_role != selection["role"]:
            # Current registration alone would choose BACKUP; it must never replace the replay role.
            def unexpected_read(*_args, **_kwargs):
                pytest.fail("changed role must be rejected before reading history")

            from netconsole.repositories import v2_persistent_history_index as index
            monkeypatch.setattr(index, "read_history_index", unexpected_read)
            with pytest.raises(ValueError, match="所选管理地址角色已变化"):
                enrolled_export.build_enrolled_unattended_history_export(runtime, **selection)
            return
        if not allowed:
            with pytest.raises(PermissionError, match="拒绝不完整导出"):
                enrolled_export.build_enrolled_unattended_history_export(runtime, **selection)
            return
        spool = enrolled_export.build_enrolled_unattended_history_export(runtime, **selection)
        document = json.loads(b"".join(enrolled_export.iter_enrolled_export(spool)))
    assert document["collection_id"] == 111
    assert [(fact["run_id"], fact["role"]) for item in document["items"] for fact in item["facts"]] == [(111, "PRIMARY")]
    assert document["summary"] == {"items": 1, "facts": 1, "complete_committed_range": True}


@pytest.mark.parametrize("transition", ["swap", "replace"])
@pytest.mark.parametrize("same_millisecond", [False, True], ids=["stable-milliseconds", "same-millisecond"])
def test_enrolled_heartbeat_export_preserves_exact_address_history(site, monkeypatch, transition, same_millisecond):
    from contextlib import contextmanager

    from netconsole.application.rail_transit import v2_persistent_history_index as probe_history
    from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission
    from netconsole.repositories import v2_persistent_management_address as addresses

    writer = foundation.PersistentIntegerSite(site.directory.parent, site.site_id)
    line = writer.register_organization("Fixture line", "line")
    writer.register_site_profile("Fixture site", line)
    writer.set_syslog_settings()
    device = writer.register_device("Fixture switch", kind="switch")
    other_device = writer.register_device("Other fixture switch", kind="switch")
    primary_ip = "192.0.2.1"
    address = writer.register_management_address(device, "PRIMARY", primary_ip)
    writer.register_management_address(device, "BACKUP", "192.0.2.2")
    first_at = "2027-01-15T00:00:00.000+00:00"
    boundary = "2027-01-15T00:00:01.000+00:00"
    end = "2027-01-15T00:00:02.000+00:00"
    bucket = history_epoch_nanos(boundary)
    changed_at_ns = bucket + (500_000 if same_millisecond else 0)
    first_ns = bucket + 300_000 if same_millisecond else history_epoch_nanos(first_at)
    second_ns = bucket + 700_000 if same_millisecond else bucket
    first, first_raw, first_receipt = _seed(
        site, "HEARTBEAT", device_id=device, address_id=address,
        heartbeat_received_at=boundary if same_millisecond else first_at, observed_at_ns=first_ns,
    )
    monkeypatch.setattr(addresses, "time_ns", lambda: changed_at_ns)
    if transition == "swap":
        original = addresses.read_management_address_roles(writer, device)
        addresses.swap_management_address_roles(writer, device, expected=original, allow_role_swap_schema=True)
        second_address, second_role, second_ip = address, "BACKUP", primary_ip
    else:
        second_ip = "192.0.2.3"
        second_address = addresses.change_management_address(
            writer, device, role="PRIMARY", expected_address_id=address, expected_address=primary_ip,
            replacement_address=second_ip, allow_period_schema=True,
        )
        second_role = "PRIMARY"
    second, _, _ = _seed(
        site, "HEARTBEAT", device_id=device, address_id=second_address, heartbeat_run_id=112,
        target_ip=second_ip, heartbeat_role=second_role, heartbeat_received_at=boundary,
        observed_at_ns=second_ns,
    )
    task_by_run = {111: first.task_id, 112: second.task_id}
    origin_override = {}

    @contextmanager
    def held(_runtime, *, exclusive=False):
        assert exclusive
        yield site, None, None

    def verify_fixture_raw(_site, _root, _held, *, include_raw, **scope):
        assert include_raw
        bound, raw, receipt = read_collection_raw_evidence(site, task_by_run[scope["run_id"]])
        facts = enrolled_export._committed_facts(site, bound, raw, receipt)
        if scope["run_id"] in origin_override:
            bound = replace(bound, raw_locator=origin_override[scope["run_id"]])
        return tuple(facts[0][field] for field in enrolled_export._HEARTBEAT_FIELDS), bound, raw, receipt

    monkeypatch.setattr(ProductRuntimeAdmission, "hold_site", held)
    monkeypatch.setattr(ProductRuntimeAdmission, "collector_guard_drained", property(lambda _: True))
    monkeypatch.setattr(probe_history, "read_enrolled_heartbeat_fact", verify_fixture_raw)
    runtime = object.__new__(ProductRuntimeAdmission)

    def export(**changes):
        selection = dict(operation="HEARTBEAT", from_at=first_at, before_at=end if same_millisecond else boundary,
                         device_id=device, address_id=address, role="PRIMARY")
        spool = enrolled_export.build_enrolled_unattended_history_export(runtime, **(selection | changes))
        return json.loads(b"".join(enrolled_export.iter_enrolled_export(spool)))

    item, = export(collection_id=111 if same_millisecond else None)["items"]
    assert item["task"]["task_id"] == first.task_id
    assert item["facts"][0]["role"] == "PRIMARY"
    assert base64.b64decode(item["raw"]["payload_base64"]) == first_raw
    assert base64.b64decode(item["raw"]["receipt_base64"]) == first_receipt
    assert export(from_at=boundary, before_at=end, address_id=second_address, role=second_role,
                  collection_id=112 if same_millisecond else None)["items"][0]["task"]["task_id"] == second.task_id
    with pytest.raises(PermissionError, match="不属于当前局点"):
        export(device_id=other_device)
    if transition == "swap":
        with pytest.raises(PermissionError, match="拒绝不完整导出"):
            export(before_at=end)
        assert export(before_at=end, collection_id=111)["items"][0]["task"]["task_id"] == first.task_id

    # An internally reconciled row with the old assignment must still fail if
    # its receive instant falls after that role or address ceased to be valid.
    late, _, _ = _seed(
        site, "HEARTBEAT", device_id=device, address_id=address, heartbeat_run_id=113,
        heartbeat_received_at=boundary, observed_at_ns=second_ns,
    )
    task_by_run[113] = late.task_id
    message = "事实接收时的登记不一致" if transition == "swap" else "不在管理地址有效期内"
    with pytest.raises(PermissionError, match=message):
        export(before_at=end, collection_id=113)

    native_proof = verify_fixture_raw(site, None, None, include_raw=True, run_id=112)
    origin_override[112] = "machine-transfer/0123456789abcdef-1.raw"
    returned = dict(from_at=boundary, before_at=end, address_id=second_address, role=second_role, collection_id=112)
    if not same_millisecond:
        assert export(**returned)["items"][0]["origin"] == "MACHINE_RETURN"
        return
    with pytest.raises(PermissionError, match="缺少原始任务时间证据"):
        export(**returned)

    ambiguous, _, _ = _seed(
        site, "HEARTBEAT", device_id=device, address_id=address, heartbeat_run_id=114,
        heartbeat_received_at=boundary, admitted_at_ns=bucket + 400_000, observed_at_ns=bucket + 800_000,
    )
    task_by_run[114] = ambiguous.task_id
    with pytest.raises(PermissionError, match="原始任务时间无法确定"):
        export(collection_id=114)

    # Existing proof without the shared timestamp binding cannot resolve a
    # transition inside the receipt's millisecond.
    monkeypatch.setattr(probe_history, "read_enrolled_heartbeat_fact", lambda *_args, **_scope: native_proof)
    with closing(writer._open("tasks", writable=True)) as db, db:
        db.execute("DELETE FROM collection_admissions WHERE task_id=?", (second.task_id,))
    with pytest.raises(PermissionError, match="缺少原始任务时间证据"):
        export(**returned)
