"""Real isolated copy -> separate read approval -> authenticated Catalog and indexed History."""

from contextlib import ExitStack, contextmanager
import json

import pytest
from fastapi.testclient import TestClient

from netconsole.backend import v2_product_copy_reader as reader
from netconsole.backend.v2_persistent_copy_catalog import open_v2_stopped_copy_catalog
from netconsole.storage.v2_persistent_bootstrap import HeldPrivateWindowsDirectory
from test_v2_integer_site_copy_read import (
    _directory_rows, _seed_copy_reader_http_fixture,
    copied_site, copy_destination, stopped_source,  # noqa: F401
)
from test_v2_product_closed_site_copy import approved_closed_copy  # noqa: F401
from test_v2_persistent_catalog import enrolled  # noqa: F401

_TOKEN = "s"*32
_LAUNCH = "f"*32
_HEADERS = {"x-netconsole-session": _TOKEN}
_PREFIX = "/api/v2/integer"


@pytest.fixture
def reader_copy(approved_closed_copy, monkeypatch, request):  # noqa: F811
    f = approved_closed_copy
    fault = getattr(request, "param", None)
    device = _seed_copy_reader_http_fixture(f.source, quick_ping_fault=fault)
    if fault in {"export-heartbeat", "export-heartbeat-missing"}:
        from threading import Event
        from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
        from test_v2_unattended_history_export import _seed

        _seed(_ReadOnlySite(f.source.directory, f.source.site_id, Event()), "HEARTBEAT",
              publish=fault == "export-heartbeat", device_id=device, address_id=2, target_ip="192.0.2.9")
    source_before = _directory_rows(f.source.directory)
    assert f.consume() == "a"*32
    f.close()
    result = f.copy()

    operator = f.control.parent
    @contextmanager
    def protected(path):
        assert path == operator
        with ExitStack() as held:
            yield HeldPrivateWindowsDirectory(
                path, f.driver, type("Acl", (), {"check": lambda *_a, **_k: None})(), held,
                f.source.source_volume_id, "ad"*16,
            )
    monkeypatch.setattr(reader, "pin_operator_private_windows_profile", protected)
    copy_before = _directory_rows(result.directory)
    record = {
        "kind": reader._KIND, "schema": 1, "site_id": str(result.site_id),
        "directory": str(result.directory), "destination_volume_id": result.destination_volume_id,
        "destination_file_id": result.destination_file_id,
        "destination_parent_file_id": f.destination.approved_parent_file_id,
        "source_manifest_sha256": result.manifest_sha256,
    }

    def stage(value):
        (operator / reader._RECEIPT).write_bytes(json.dumps(
            value, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
        ).encode())
        (operator / reader._MANIFEST).write_bytes(result.manifest)

    return f, result, device, operator, record, stage, source_before, copy_before


def test_copy_read_requires_separate_receipt_and_real_http_catalog_and_history(reader_copy):
    f, result, device, operator, record, stage, source_before, copy_before = reader_copy
    # The existing approved full-copy grant and valid result never grant read.
    with pytest.raises(FileNotFoundError):
        with reader.hold_approved_product_copy_reader(operator):
            pytest.fail("copy grant incorrectly grants independent read")
    stage(record)
    with reader.hold_approved_product_copy_reader(operator) as (enrollment, manifest):
        with open_v2_stopped_copy_catalog(enrollment, manifest, session_token=_TOKEN, launch_id=_LAUNCH) as app:
            with TestClient(app) as client:
                query = {"site_id": str(result.site_id)}
                assert client.get(_PREFIX + "/ready").status_code == 401
                ready = client.get(_PREFIX + "/ready", headers=_HEADERS)
                assert ready.json()["site_id"] == str(result.site_id) and ready.json()["launch_id"] == _LAUNCH
                manifest_entries=json.loads(result.manifest)["entries"]
                manifest_files=[entry for entry in manifest_entries if "bytes" in entry]
                assert ready.json()["stopped_copy_readonly"] is True
                assert ready.json()["copy_verification"]=={
                    "scope":"STOPPED_SOURCE_MANIFEST_VERIFIED_ON_OPEN",
                    "manifest_sha256":result.manifest_sha256,
                    "file_count":len(manifest_files),
                    "directory_count":len(manifest_entries)-len(manifest_files),
                    "total_bytes":sum(entry["bytes"] for entry in manifest_files),
                }
                assert ready.headers["cache-control"]=="no-store"
                assert "source_file_id" not in ready.json()["copy_verification"]
                assert "path" not in ready.json()["copy_verification"]
                devices = client.get(_PREFIX + "/catalog/devices", params=query, headers=_HEADERS)
                assert devices.json()["items"][0]["name"] == "Copied switch"
                detail = client.get(f"{_PREFIX}/catalog/devices/{device}", params=query, headers=_HEADERS)
                assert detail.json()["addresses"]["items"][0]["address"] == "192.0.2.9"
                # The same mature product inventory UI must receive the exact
                # native filtering/detail shape from an independently opened copy.
                inventory = client.get(_PREFIX + "/catalog/devices", params={**query, "inventory": True, "search": "192.0.2.9"}, headers=_HEADERS)
                assert inventory.status_code == 200
                assert [item["device_id"] for item in inventory.json()["items"]] == [device]
                assert inventory.json()["items"][0]["primary_address"] == "192.0.2.9"
                assert client.get(_PREFIX + "/catalog/devices", params={**query, "inventory": True, "kind": "invalid"}, headers=_HEADERS).status_code == 400
                inventory_detail = client.get(f"{_PREFIX}/catalog/devices/{device}", params={**query, "inventory": True}, headers=_HEADERS)
                assert inventory_detail.status_code == 200 and "fit_aps" in inventory_detail.json()
                assert "controller_name" in inventory_detail.json()
                history_query = {**query, "requested_launch_id": _LAUNCH, "kind": "HEARTBEAT",
                                 "device_id": str(device), "address_id": "2", "role": "PRIMARY",
                                 "received_from": "2026-12-22T00:00:00.000Z",
                                 "received_before": "2026-12-22T01:00:00.000Z", "limit": 1}
                page = client.get(_PREFIX + "/history-index", params=history_query, headers=_HEADERS).json()
                assert page["items"][0]["run_id"] == 10 and page["has_more"]
                cursor = page["next_cursor"]
                tail = client.get(_PREFIX + "/history-index", headers=_HEADERS, params={
                    **history_query, "after_received_utc": cursor["received_utc"],
                    "after_collection_id": cursor["collection_id"], "after_sequence": cursor["sequence"],
                }).json()
                assert not tail["has_more"] and tail["items"][0]["sequence"] == 2
                assert client.get(_PREFIX + "/catalog/devices", params={"site_id": "1"}, headers=_HEADERS).status_code == 409
                assert client.get(_PREFIX + "/history-index", params={
                    **history_query, "requested_launch_id": "0"*32,
                }, headers=_HEADERS).status_code == 409
                assert client.post(_PREFIX + "/catalog/devices", json={"name": "must not write"}, headers=_HEADERS).status_code == 405
                assert client.post(_PREFIX + "/heartbeat/start", params=query, headers=_HEADERS).status_code == 405
                assert app.state.capture_trackside_ap_workbook is None
    assert _directory_rows(result.directory) == copy_before
    assert _directory_rows(f.source.directory) == source_before


@pytest.mark.parametrize("fault", ["wrong-kind", "wrong-parent", "wrong-target", "tampered-manifest"])
def test_copy_reader_rejects_unapproved_identity_or_manifest(reader_copy, fault):
    _, result, _, operator, record, stage, _, before = reader_copy
    if fault == "wrong-kind":
        record = {**record, "kind": "netconsole-v2-product-stopped-site-copy-approval"}
    elif fault == "wrong-parent":
        record = {**record, "destination_parent_file_id": "ff"*16}
    elif fault == "wrong-target":
        record = {**record, "destination_file_id": "ff"*16}
    stage(record)
    if fault == "tampered-manifest":
        (operator / reader._MANIFEST).write_bytes(b"tampered")
    with pytest.raises((ValueError, PermissionError)):
        with reader.hold_approved_product_copy_reader(operator) as (enrollment, manifest):
            with open_v2_stopped_copy_catalog(enrollment, manifest, session_token=_TOKEN, launch_id=_LAUNCH):
                pytest.fail("unapproved copy opened")
    assert _directory_rows(result.directory) == before


@pytest.mark.parametrize("valid, command", [
    (True, {"command": "shutdown"}), (True, {"command": "export-static"}),
    (True, {"command": "shutdown", "unexpected": True}), (False, None),
])
def test_product_copy_child_actual_private_pipe_and_http_never_selects_original(reader_copy, monkeypatch, valid, command):
    import os
    from contextlib import nullcontext
    from io import StringIO
    from threading import Event, Thread
    import httpx
    import uvicorn
    from netconsole.backend import v2_persistent_catalog_child as child
    from netconsole.backend import v2_persistent_copy_catalog as copy_app
    from netconsole.backend.v2_product_host_approval import ProductCollectorApprovalProvider

    f, result, _, operator, record, stage, source_before, copy_before = reader_copy
    stage(record)
    with reader.hold_approved_product_copy_reader(operator) as (enrollment, _):
        digest = reader.copy_reader_binding(enrollment)
    def forbidden(*_args, **_kwargs):
        pytest.fail("copy-only child must never read original source or bind its collectors")

    monkeypatch.setattr(child, "read_fixed_catalog_selection", forbidden)
    monkeypatch.setattr(child, "read_approved_catalog_receipt", forbidden)
    monkeypatch.setattr(ProductCollectorApprovalProvider, "bind", forbidden)
    monkeypatch.setattr(child, "_mount_fixed_renderer", lambda *_a, **_kw: None)
    monkeypatch.setattr(copy_app, "pin_operator_private_windows_profile", lambda *_: nullcontext())
    ready = Event()
    startup = uvicorn.Server.startup

    async def observed_start(server, *args, **kwargs):
        await startup(server, *args, **kwargs)
        if server.started:
            ready.set()
    monkeypatch.setattr(uvicorn.Server, "startup", observed_start)
    read_fd, write_fd = os.pipe()
    output, exit_codes = StringIO(), []
    with os.fdopen(read_fd) as incoming, os.fdopen(write_fd, "w") as sender:
        receiver = Thread(target=lambda: exit_codes.append(child.serve_from_parent(
            incoming, output, product_approval_provider=ProductCollectorApprovalProvider(),
        )), daemon=True)
        receiver.start()
        try:
            sender.write(json.dumps({
                "schema": 1, "profile": "persistent-readonly", "session_token": _TOKEN,
                "operator_directory": str(operator), "launch_id": _LAUNCH,
                "copy_reader_digest": digest if valid else "0"*64,
            }) + "\n")
            sender.flush()
            if valid:
                assert ready.wait(5), output.getvalue()
                listening = json.loads(output.getvalue().splitlines()[0])
                assert listening["stopped_copy_readonly"] is True
                assert listening["site_choices"] == [str(result.site_id)]
                assert "export_directory" not in listening and "fit_ap_credential_scope" not in listening
                base = f"http://127.0.0.1:{listening['port']}"
                response = httpx.get(base + _PREFIX + "/catalog/devices", params={"site_id": str(result.site_id)},
                                     headers=_HEADERS, timeout=5, trust_env=False)
                assert response.json()["items"][0]["name"] == "Copied switch"
                assert httpx.post(base + _PREFIX + "/catalog/devices", json={}, headers=_HEADERS,
                                  timeout=5, trust_env=False).status_code == 405
                sender.write(json.dumps(command) + "\n")
                sender.flush()
            receiver.join(10)
        finally:
            sender.close()
            receiver.join(10)
    clean = valid and command == {"command": "shutdown"}
    assert not receiver.is_alive() and exit_codes == [0 if clean else 1]
    events = [json.loads(line) for line in output.getvalue().splitlines()]
    if clean:
        assert events[-1] == {"event": "closed"}
    elif valid:
        assert [event["event"] for event in events] == ["listening"]  # no false clean close
    else:
        assert events[-1] == {"event": "startup-blocked"}
    assert _directory_rows(f.source.directory) == source_before
    assert _directory_rows(result.directory) == copy_before


def _qp_history_query(result):
    return {"site_id": str(result.site_id), "launch_id": _LAUNCH, "prior_launch_id": "a"*32,
            "task_id": "110", "session_id": "10"}


def test_copy_quick_ping_mature_history_index_and_detail(reader_copy):
    f, result, device, operator, record, stage, source_before, copy_before = reader_copy
    stage(record)
    path = _PREFIX + "/quick-ping/history"
    query = _qp_history_query(result)
    with reader.hold_approved_product_copy_reader(operator) as (enrollment, manifest):
        with open_v2_stopped_copy_catalog(enrollment, manifest, session_token=_TOKEN, launch_id=_LAUNCH) as app:
            with TestClient(app) as client:
                index = client.get(_PREFIX + "/history-index", params={
                    "site_id": query["site_id"], "requested_launch_id": _LAUNCH, "kind": "QUICK_PING",
                    "device_id": str(device), "address_id": "2", "role": "PRIMARY",
                    "received_from": "2026-12-22T00:00:00.000Z", "received_before": "2026-12-22T01:00:00.000Z",
                }, headers=_HEADERS)
                assert index.status_code == 200
                items = index.json()["items"]
                assert len(items) == 3 and all(i["task_id"] == 110 and i["session_id"] == 10 for i in items)
                assert client.get(path, params=query).status_code == 401
                first = client.get(path, params={**query, "limit": 1}, headers=_HEADERS)
                assert first.status_code == 200
                body = first.json()
                assert body["evidence"] == "MANIFEST_BOUND_COMMITTED_FACTS"
                assert body["target"] == {"device_id": device, "address_id": 2, "role": "PRIMARY", "approved_address": None}
                assert body["facts"] == [{"probe_sequence": 0, "received_at": "2026-12-22T00:10:00.000+00:00",
                                         "outcome": "REPLY", "rtt_ms": 0.0}]
                assert body["has_more"] and body["next_cursor"] == 0
                tail = client.get(path, params={**query, "after_probe_sequence": 0}, headers=_HEADERS).json()
                assert [row["probe_sequence"] for row in tail["facts"]] == [1, 2]
                assert tail["facts"][0]["outcome"] == "NO_REPLY" and tail["facts"][0]["rtt_ms"] is None
                assert not tail["has_more"] and tail["next_cursor"] is None
                assert client.get(path, params={**query, "received_from": "2026-12-22T00:10:00.001Z",
                    "received_before": "2026-12-22T00:10:00.002Z"}, headers=_HEADERS).json()["facts"] == [tail["facts"][0]]
                for changes, status in [({"site_id": "1"}, 409), ({"launch_id": "0"*32}, 409),
                    ({"prior_launch_id": _LAUNCH}, 403), ({"prior_launch_id": "b"*32}, 503),
                    ({"task_id": "111"}, 403), ({"session_id": "11"}, 403),
                    ({"address_id": "3"}, 400), ({"role": "BACKUP"}, 400)]:
                    assert client.get(path, params={**query, **changes}, headers=_HEADERS).status_code == status
                assert client.get(path, params={k: v for k, v in query.items() if k != "prior_launch_id"},
                                  headers=_HEADERS).status_code == 403
                assert client.post(path, params=query, headers=_HEADERS).status_code == 405
        with TestClient(app) as client:
            assert client.get(path, params=query, headers=_HEADERS).status_code == 503
    assert _directory_rows(f.source.directory) == source_before
    assert _directory_rows(result.directory) == copy_before


@pytest.mark.parametrize("reader_copy", ["pending", "missing-probe", "site", "device", "address", "role", "launch",
                                         "task", "receipt"], indirect=True)
def test_copy_quick_ping_refuses_incomplete_or_mixed_facts(reader_copy):
    f, result, _, operator, record, stage, source_before, copy_before = reader_copy
    stage(record)
    with reader.hold_approved_product_copy_reader(operator) as (enrollment, manifest):
        with open_v2_stopped_copy_catalog(enrollment, manifest, session_token=_TOKEN, launch_id=_LAUNCH) as app:
            with TestClient(app) as client:
                response = client.get(_PREFIX + "/quick-ping/history", params=_qp_history_query(result), headers=_HEADERS)
                assert response.status_code in {403, 503} and "facts" not in response.json()
    assert _directory_rows(f.source.directory) == source_before
    assert _directory_rows(result.directory) == copy_before


def test_copy_heartbeat_fact_is_exact_selected_committed_observation(reader_copy):
    f, result, device, operator, record, stage, source_before, copy_before = reader_copy
    stage(record)
    path = _PREFIX + "/history-index/heartbeat-fact"
    with reader.hold_approved_product_copy_reader(operator) as (enrollment, manifest):
        with open_v2_stopped_copy_catalog(enrollment, manifest, session_token=_TOKEN, launch_id=_LAUNCH) as app:
            with TestClient(app) as client:
                assert client.get(_PREFIX + "/ready", headers=_HEADERS).json()["stopped_copy_readonly"] is True
                index_query = {"site_id": str(result.site_id), "requested_launch_id": _LAUNCH,
                    "kind": "HEARTBEAT", "device_id": str(device), "address_id": "2", "role": "PRIMARY",
                    "received_from": "2026-12-22T00:00:00.000Z", "received_before": "2026-12-22T01:00:00.000Z"}
                index = client.get(_PREFIX + "/history-index", params=index_query, headers=_HEADERS)
                assert index.status_code == 200
                chosen = index.json()["items"][0]
                assert chosen["capture_launch_id"] is None
                query = {k: str(chosen[k]) for k in ("run_id", "sequence", "source_id", "generation_id",
                    "device_id", "address_id", "role", "received_utc")}
                query.update(site_id=str(result.site_id), requested_launch_id=_LAUNCH)
                assert client.get(path, params=query).status_code == 401
                result_page = client.get(path, params=query, headers=_HEADERS)
                assert result_page.status_code == 200
                body = result_page.json()
                assert body["evidence"] == "MANIFEST_BOUND_COMMITTED_FACTS"
                assert "capture_launch_id" not in body and "prior_launch_id" not in body
                assert body["fact"] == {"received_at": chosen["received_at"], "probe_sequence": 0,
                    "observed_target": "192.0.2.9", "outcome": "REPLY", "rtt_ms": 0.0, "timeout_ms": 500}
                for changes, status in [({"site_id": "1"}, 409), ({"requested_launch_id": "0"*32}, 409),
                    ({"run_id": "11"}, 403), ({"address_id": "3"}, 403), ({"role": "BACKUP"}, 403),
                    ({"generation_id": "5"}, 403), ({"received_utc": "2026-12-22T00:00:01.000Z"}, 503),
                    ({"received_utc": "2026-12-22T08:00:00.000+08:00"}, 400), ({"prior_launch_id": "a"*32}, 400)]:
                    assert client.get(path, params={**query, **changes}, headers=_HEADERS).status_code == status
                assert client.post(path, params=query, headers=_HEADERS).status_code == 405
        with TestClient(app) as client:
            assert client.get(path, params=query, headers=_HEADERS).status_code == 503
    assert _directory_rows(f.source.directory) == source_before
    assert _directory_rows(result.directory) == copy_before


def test_copy_syslog_manifest_bound_saved_identity_and_bounded_cursor(reader_copy):
    f, result, device, _, record, stage, source_before, copy_before = reader_copy
    stage(record)
    path = _PREFIX + "/history-index/syslog-facts"
    start = 1797897600000000000
    query = dict(site_id=str(result.site_id), requested_launch_id=_LAUNCH, device_id=str(device),
                 address_id="2", received_from_ns=str(start), received_before_ns=str(start+10), limit=1)
    with reader.hold_approved_product_copy_reader(f.control.parent) as (enrollment, manifest):
        with open_v2_stopped_copy_catalog(enrollment, manifest, session_token=_TOKEN, launch_id=_LAUNCH) as app:
            with TestClient(app) as client:
                assert client.get(path, params=query).status_code == 401
                response = client.get(path, params=query, headers=_HEADERS)
                assert response.status_code == 200, response.text
                page = response.json()
                assert page["evidence"] == "MANIFEST_BOUND_COMMITTED_FACTS"
                assert page["coverage"] == "MAPPED_COMMITTED_FACTS_ONLY"
                assert page["has_more"]
                item = page["items"][0]
                assert item["message"] == "ordinary log" and item["transport"] == "TCP"
                assert item["received_ns"] == str(start)
                assert item["device_time_with_offset"] == "2026-12-22T08:00:00+08:00"
                assert item["reported_time_text"] == item["device_time_with_offset"]
                assert not ({"role", "radio_event", "capture_launch_id", "source_id", "generation_id"} & item.keys())
                cursor = {"after_" + k: v for k, v in page["next_cursor"].items()}
                tail = client.get(path, params={**query, **cursor}, headers=_HEADERS).json()
                assert not tail["has_more"] and tail["next_cursor"] is None
                assert tail["items"][0]["transport"] == "UDP"
                assert tail["items"][0]["message"] == "unclassified radio text"
                for changes, code in [
                    ({"site_id": "1"}, 409), ({"requested_launch_id": "0"*32}, 409),
                    ({"role": "PRIMARY"}, 400), ({"capture_launch_id": "a"*32}, 400),
                    ({"received_before_ns": str(start)}, 400),
                    ({"received_before_ns": str(start+32*86400*10**9)}, 400),
                    ({"after_sequence": "1"}, 400),
                    ({**cursor, "after_sequence": "3"}, 403),
                    ({**cursor, "address_id": "3"}, 403),
                ]:
                    assert client.get(path, params={**query, **changes}, headers=_HEADERS).status_code == code
                assert client.post(path, params=query, headers=_HEADERS).status_code == 405
        with TestClient(app) as client:
            assert client.get(path, params=query, headers=_HEADERS).status_code == 503
    assert _directory_rows(f.source.directory) == source_before
    assert _directory_rows(result.directory) == copy_before


def test_copy_unassociated_syslog_preserves_exact_source_state_and_cursor(reader_copy):
    f, result, device, operator, record, stage, source_before, copy_before = reader_copy
    stage(record)
    path = _PREFIX + "/history-index/syslog-unassociated-facts"
    start = 1797897600000000000
    query = dict(site_id=str(result.site_id), requested_launch_id=_LAUNCH, source_ip="192.0.2.9",
                 mapping_state="UNMAPPED", received_from_ns=str(start), received_before_ns=str(start + 10), limit=1)
    with reader.hold_approved_product_copy_reader(operator) as (enrollment, manifest):
        with open_v2_stopped_copy_catalog(enrollment, manifest, session_token=_TOKEN, launch_id=_LAUNCH) as app:
            with TestClient(app) as client:
                assert client.get(path, params=query).status_code == 401
                response = client.get(path, params=query, headers=_HEADERS)
                assert response.status_code == 200, response.text
                page = response.json()
                assert page["evidence"] == "MANIFEST_BOUND_COMMITTED_FACTS"
                assert page["coverage"] == "UNASSOCIATED_COMMITTED_FACTS_ONLY"
                assert page["items"][0]["message"] == "unmapped"
                assert page["items"][0]["device_id"] is page["items"][0]["address_id"] is None
                assert page["items"][0]["mapping_state"] == "UNMAPPED" and page["has_more"]
                assert not ({"role", "capture_launch_id", "source_id", "generation_id", "raw_sha256"} & page["items"][0].keys())
                cursor = {"after_" + k: v for k, v in page["next_cursor"].items()}
                tail = client.get(path, params={**query, **cursor}, headers=_HEADERS).json()
                assert not tail["has_more"] and tail["next_cursor"] is None
                assert tail["items"][0]["message"] == "second unmapped"
                ambiguous = client.get(path, params={**query, "mapping_state": "AMBIGUOUS"}, headers=_HEADERS).json()
                assert [row["message"] for row in ambiguous["items"]] == ["ambiguous"]
                other = client.get(path, params={**query, "source_ip": "192.0.2.10"}, headers=_HEADERS).json()
                assert [row["message"] for row in other["items"]] == ["different source"]
                for changes, code in [
                    ({"site_id": "1"}, 409), ({"requested_launch_id": "0"*32}, 409),
                    ({"source_ip": "*"}, 400), ({"source_ip": "fe80::1%eth0"}, 400),
                    ({"mapping_state": "MAPPED"}, 400), ({"device_id": str(device)}, 400),
                    ({"received_before_ns": str(start+32*86400*10**9)}, 400),
                    ({**cursor, "source_ip": "192.0.2.10"}, 403),
                    ({**cursor, "mapping_state": "AMBIGUOUS"}, 403),
                    ({**cursor, "after_sequence": "2"}, 403),
                ]:
                    assert client.get(path, params={**query, **changes}, headers=_HEADERS).status_code == code
                assert client.post(path, params=query, headers=_HEADERS).status_code == 405
        with TestClient(app) as client:
            assert client.get(path, params=query, headers=_HEADERS).status_code == 503
    assert _directory_rows(f.source.directory) == source_before
    assert _directory_rows(result.directory) == copy_before


def test_copy_shutdown_cancels_actual_sqlite_history_worker_and_drains(reader_copy, monkeypatch):
    """Use real SQLite progress cancellation through the authenticated HTTP route."""
    from contextlib import closing
    from threading import Event, Thread
    from netconsole.backend import v2_persistent_copy_catalog as copy_app

    f, result, device, operator, record, stage, source_before, copy_before = reader_copy
    stage(record)
    entered, released = Event(), Event()
    real_read = copy_app.read_history_index

    def slow_read(site, selection, **kwargs):
        # Synthetic workload stands in for a large History scan, but reads
        # the actual independently approved immutable History connection.
        with closing(site._open("history")) as db:
            entered.set()
            try:
                db.execute("""WITH RECURSIVE rows(n) AS (
                    VALUES(0) UNION ALL SELECT n+1 FROM rows WHERE n<1000000000
                ) SELECT sum(n) FROM rows""").fetchone()
            finally:
                released.set()
        return real_read(site, selection, **kwargs)

    monkeypatch.setattr(copy_app, "read_history_index", slow_read)
    query = {"site_id": str(result.site_id), "requested_launch_id": _LAUNCH,
             "kind": "HEARTBEAT", "device_id": str(device), "address_id": "2", "role": "PRIMARY",
             "received_from": "2026-12-22T00:00:00.000Z", "received_before": "2026-12-22T01:00:00.000Z"}
    with reader.hold_approved_product_copy_reader(operator) as (enrollment, manifest):
        with open_v2_stopped_copy_catalog(enrollment, manifest, session_token=_TOKEN, launch_id=_LAUNCH) as app:
            with TestClient(app) as client:
                responses = []
                worker = Thread(target=lambda: responses.append(client.get(
                    _PREFIX + "/history-index", params=query, headers=_HEADERS)), daemon=True)
                worker.start()
                try:
                    assert entered.wait(3)
                    assert not app.state.wait_copy_drained(0)
                    app.state.begin_copy_shutdown()
                    assert app.state.wait_copy_drained(3)
                    assert released.wait(3)
                    worker.join(3)
                    assert not worker.is_alive() and responses[0].status_code == 503
                    assert responses[0].json()["detail"] == "copied History metadata unavailable"
                    assert client.get(_PREFIX + "/history-index", params=query, headers=_HEADERS).status_code == 503
                    assert client.get(_PREFIX + "/ready", headers=_HEADERS).status_code == 503
                finally:
                    app.state.begin_copy_shutdown()
                    worker.join(3)
        # A later explicitly approved independent open works again. Closing
        # the previous worker has not left its read scope or DB handle open.
        monkeypatch.setattr(copy_app, "read_history_index", real_read)
        with open_v2_stopped_copy_catalog(enrollment, manifest, session_token=_TOKEN, launch_id=_LAUNCH) as app:
            with TestClient(app) as client:
                assert client.get(_PREFIX + "/history-index", params=query, headers=_HEADERS).status_code == 200
    assert _directory_rows(result.directory) == copy_before
    assert _directory_rows(f.source.directory) == source_before


@pytest.mark.parametrize("fault", [None, "different-root", "different-root-file", "changed-ready", "revoked"])
def test_native_copy_return_revalidates_original_ready_scope_before_any_host_action(
    enrolled, monkeypatch, fault,  # noqa: F811
):
    """Actual private product handoff; opaque old binding never authorizes changed DATA."""
    import os
    from contextlib import nullcontext
    from dataclasses import replace
    from io import StringIO
    from pathlib import Path
    from threading import Thread
    from time import monotonic, sleep
    from types import SimpleNamespace
    import httpx
    from netconsole.backend import v2_persistent_catalog_child as child
    from netconsole.backend.v2_product_host_approval import ProductCollectorApprovalProvider
    from netconsole.storage import v2_persistent_bootstrap as storage
    from netconsole.storage.v2_catalog_operator_receipt import ApprovedCatalogReceipt
    from test_v2_persistent_catalog import _ROOT_ID, _VOLUME, _snapshot

    site, issue = enrolled
    enrollment = issue()
    receipt = ApprovedCatalogReceipt(enrollment.root, f"{_VOLUME:016x}", _ROOT_ID, enrollment.site_id, 3,
                                     "a"*64, enrollment.approved_ready_marker_sha256)
    digest = reader.copy_origin_binding(receipt)
    before = _snapshot(enrollment.root)
    operator = Path(Path.cwd().anchor) / "synthetic-appdata" / "NetConsole-V2-Operator"
    selection = SimpleNamespace(location=object(), site_id=receipt.site_id, additive=False)
    monkeypatch.setattr(child, "read_fixed_catalog_selection", lambda _: selection)
    monkeypatch.setattr(child, "read_fixed_catalog_roster", lambda *_: {})
    calls = []
    def current_receipt(*args, **kwargs):
        calls.append("read-current-receipt")
        if fault == "revoked":
            raise FileNotFoundError("operator receipt revoked")
        if fault == "different-root":
            return replace(receipt, root=receipt.root.with_name("other-root"))
        if fault == "different-root-file":
            return replace(receipt, root_file_id="f"*32)
        if fault == "changed-ready":
            return replace(receipt, ready_marker_sha256="e"*64)
        return receipt
    monkeypatch.setattr(child, "read_approved_catalog_receipt", current_receipt)

    def consume(*_args):
        assert fault is None, "wrong return reached native launch grant"
        calls.append("ordinary-launch")
        return None
    def bind(*_args, **_kwargs):
        assert fault is None, "wrong return reached Host binding"
        calls.append("ordinary-host")
        return None, None
    def absent(*_args):
        raise FileNotFoundError("fixture has no unrelated action grant")
    monkeypatch.setattr(child, "consume_product_native_launch", consume)
    monkeypatch.setattr(child, "rotate_stopped_product_native_launch", absent)
    monkeypatch.setattr(ProductCollectorApprovalProvider, "bind", bind)
    monkeypatch.setattr(child, "_mount_fixed_renderer", lambda *_a, **_kw: None)
    monkeypatch.setattr(child, "open_static_export_destination", absent)
    monkeypatch.setattr(child, "read_static_catalog_import_approval", absent)
    from netconsole.repositories.v2_integer_site_copy_read import TrustedStoppedSiteCopyEnrollment
    independent_copy = TrustedStoppedSiteCopyEnrollment(
        enrollment.root.with_name("independent-copy"), receipt.site_id + 1,
        "0"*16, "f"*32, "c"*64,
    )
    @contextmanager
    def copy_preview(_operator):
        # Independently approved preview metadata, no copy open or grant issue.
        yield independent_copy, b"fixture"
    monkeypatch.setattr(child, "hold_approved_product_copy_reader", copy_preview)
    monkeypatch.setattr(storage, "pin_operator_private_windows_profile", lambda *_: nullcontext())
    payload = {"schema": 1, "profile": "persistent-readonly", "session_token": _TOKEN,
               "operator_directory": str(operator), "launch_id": _LAUNCH,
               "requested_site_id": str(receipt.site_id), "return_origin_binding": digest}
    output = StringIO()
    provider = ProductCollectorApprovalProvider()
    if fault:
        assert child.serve_from_parent(StringIO(json.dumps(payload) + "\n"), output,
                                       product_approval_provider=provider) == 1
        assert json.loads(output.getvalue()) == {"event": "startup-blocked"}
        assert calls == ["read-current-receipt"]
    else:
        codes = []
        read_fd, write_fd = os.pipe()
        with os.fdopen(read_fd) as incoming, os.fdopen(write_fd, "w") as sender:
            thread = Thread(target=lambda: codes.append(child.serve_from_parent(
                incoming, output, product_approval_provider=provider)), daemon=True)
            thread.start()
            try:
                sender.write(json.dumps(payload) + "\n")
                sender.flush()
                deadline = monotonic() + 5
                while not output.getvalue() and monotonic() < deadline:
                    sleep(0.01)
                announcement = json.loads(output.getvalue().splitlines()[0])
                assert announcement["event"] == "listening"
                assert announcement["copy_reader_scope"] == {
                    "digest": reader.copy_reader_binding(independent_copy), "origin_binding": digest,
                    "site_id": str(independent_copy.site_id), "directory": str(independent_copy.directory),
                }
                base = f"http://127.0.0.1:{announcement['port']}"
                while monotonic() < deadline:
                    try:
                        response = httpx.get(base + _PREFIX + "/catalog/devices", headers=_HEADERS,
                                             params={"site_id": str(receipt.site_id)}, timeout=1, trust_env=False)
                        break
                    except httpx.ConnectError:
                        sleep(0.01)
                assert response.status_code == 200
                assert response.json()["items"][0]["name"] == "SYNTHETIC ENROLLED CATALOG"
                sender.write('{"command":"shutdown"}\n')
                sender.flush()
            finally:
                sender.close()
                thread.join(10)
        assert not thread.is_alive() and codes == [0]
        assert json.loads(output.getvalue().splitlines()[-1]) == {"event": "closed"}
        assert calls == ["read-current-receipt", "ordinary-launch", "ordinary-host"]
    assert _snapshot(enrollment.root) == before


@pytest.mark.parametrize("reader_copy", ["export-heartbeat", "export-heartbeat-missing"], indirect=True)
def test_stopped_copy_export_reconciles_actual_facts_with_verified_manifest(reader_copy, request):
    import base64
    from hashlib import sha256

    f, result, device, operator, record, stage, source_before, copy_before = reader_copy
    stage(record)
    params = {"site_id": str(result.site_id), "requested_launch_id": _LAUNCH,
              "operation": "HEARTBEAT", "device_id": str(device), "address_id": "2",
              "from_at": "2027-01-15T00:00:00Z", "before_at": "2027-01-16T00:00:00Z"}
    path = _PREFIX + "/unattended/history/export"
    with reader.hold_approved_product_copy_reader(operator) as (enrollment, manifest):
        with open_v2_stopped_copy_catalog(enrollment, manifest, session_token=_TOKEN, launch_id=_LAUNCH) as app:
            with TestClient(app) as client:
                assert client.get(path, params=params).status_code == 401
                assert client.get(path, params={**params, "requested_launch_id": "c"*32}, headers=_HEADERS).status_code == 409
                response = client.get(path, params=params, headers=_HEADERS)
                missing = request.node.callspec.params["reader_copy"] == "export-heartbeat-missing"
                if missing:
                    assert response.status_code == 409
                    assert "content-disposition" not in response.headers
                else:
                    assert response.status_code == 200
                    item = response.json()["items"][0]
                    assert item["facts"][0]["rtt_ms"] == 2.5
                    receipt = base64.b64decode(item["raw"]["receipt_base64"])
                    assert sha256(receipt).hexdigest() == item["facts"][0]["receipt_sha256"]
                    assert item["task"]["state"] == "COMPLETED"
                    assert response.headers["content-disposition"].startswith("attachment;")
                assert app.state.wait_copy_drained(0.1)
        from netconsole.repositories.v2_integer_site_copy_read import open_verified_stopped_site_copy
        from netconsole.repositories.v2_persistent_collection_tasks import admit_collection_task
        with open_verified_stopped_site_copy(enrollment, manifest) as copy_site:
            with pytest.raises(ValueError, match="lease is not active"):
                admit_collection_task(copy_site, operation="SYSLOG", session_id=None, source_id=None,
                                      generation_id=None, device_id=None, address_id=None, role=None)
            assert copy_site.wait_drained(0.1)
    assert _directory_rows(f.source.directory) == source_before
    assert _directory_rows(result.directory) == copy_before


def test_copy_shutdown_waits_for_logical_read_scope_between_sqlite_connections(reader_copy):
    from contextlib import closing
    from netconsole.repositories.v2_integer_site_copy_read import open_verified_stopped_site_copy
    f,result,device,operator,record,stage,source_before,copy_before=reader_copy
    stage(record)
    with reader.hold_approved_product_copy_reader(operator) as (enrollment,manifest):
        with open_verified_stopped_site_copy(enrollment,manifest) as site:
            with pytest.raises(PermissionError,match="lease ended"):
                with site.transaction_guard():
                    with closing(site._open("history")):pass
                    # Even with no open connection, an ongoing logical read
                    # owns the native snapshot until its entire scope exits.
                    site.begin_shutdown()
                    assert not site.wait_drained(0)
            assert site.wait_drained(0)
            with pytest.raises(PermissionError):
                with site.transaction_guard():pass
    assert _directory_rows(f.source.directory)==source_before
    assert _directory_rows(result.directory)==copy_before


@pytest.mark.parametrize("reader_copy", ["export-heartbeat"], indirect=True)
def test_copied_device_archive_reads_manifest_bound_index_and_indexed_original_raw(reader_copy):
    from hashlib import sha256

    f,result,device,operator,record,stage,source_before,copy_before=reader_copy
    stage(record)
    params={"site_id":str(result.site_id),"requested_launch_id":_LAUNCH,"operation":"HEARTBEAT",
            "device_id":str(device),"address_id":"2","limit":1}
    base=_PREFIX+"/collection-history"
    with reader.hold_approved_product_copy_reader(operator) as (enrollment,manifest):
        with open_v2_stopped_copy_catalog(enrollment,manifest,session_token=_TOKEN,launch_id=_LAUNCH) as app:
            with TestClient(app) as client:
                assert client.get(base,params=params).status_code==401
                assert client.get(base,params={**params,"site_id":"999"},headers=_HEADERS).status_code==409
                assert client.get(base,params={**params,"requested_launch_id":"0"*32},headers=_HEADERS).status_code==409
                assert client.get(base,params=[*params.items(),("address_id","3")],headers=_HEADERS).status_code==400
                assert client.get(base,params={**params,"device_id":"01"},headers=_HEADERS).status_code==400
                page=client.get(base,params=params,headers=_HEADERS)
                assert page.status_code==200,page.text
                body=page.json()
                assert body["evidence"]=="MANIFEST_BOUND_COLLECTION_HISTORY_INDEX"
                assert str(body["device_id"])==str(device) and str(body["address_id"])=="2"
                item,=body["items"]
                assert item["outcome"]=="OBSERVED" and item["fact_count"]==1
                cursor=body["next_cursor"]
                tail=client.get(base,params={**params,"after_observed_at_ns":cursor["observed_at_ns"],
                    "after_task_id":cursor["task_id"]},headers=_HEADERS)
                assert tail.status_code==200 and tail.json()["items"]==[]
                assert client.get(base,params={**params,"address_id":"999","after_observed_at_ns":cursor["observed_at_ns"],
                    "after_task_id":cursor["task_id"]},headers=_HEADERS).status_code==400
                path=f"{base}/{item['task_id']}/raw"
                raw_params={"site_id":params["site_id"],"requested_launch_id":_LAUNCH}
                assert client.get(path,params=raw_params).status_code==401
                raw=client.get(path,params=raw_params,headers=_HEADERS)
                assert raw.status_code==200,raw.text
                source_raw=f.source.directory/"raw"/item["raw_locator"]
                assert raw.content==source_raw.read_bytes()
                assert raw.headers["x-netconsole-raw-receipt-sha256"]==sha256(source_raw.with_suffix(".receipt").read_bytes()).hexdigest()
                assert raw.headers["x-netconsole-raw-payload-sha256"]==sha256(raw.content).hexdigest()
                assert raw.headers["cache-control"]=="no-store"
                assert client.get(path,params={**raw_params,"requested_launch_id":"0"*32},headers=_HEADERS).status_code==409
                assert client.get(path,params={**raw_params,"path":"../raw"},headers=_HEADERS).status_code==400
                assert client.get(f"{base}/99999/raw",params=raw_params,headers=_HEADERS).status_code==404
                assert client.post(path,params=raw_params,headers=_HEADERS).status_code==405
                assert app.state.wait_copy_drained(0.1)
    assert _directory_rows(f.source.directory)==source_before
    assert _directory_rows(result.directory)==copy_before


@pytest.mark.parametrize("reader_copy", ["export-heartbeat"], indirect=True)
def test_stopped_copy_persisted_task_history_is_manifest_bound_not_live_owner(reader_copy):
    f,result,device,operator,record,stage,source_before,copy_before=reader_copy
    stage(record)
    path=_PREFIX+"/tasks/history"
    query={"site_id":str(result.site_id),"requested_launch_id":_LAUNCH,"operation":"HEARTBEAT","limit":50}
    with reader.hold_approved_product_copy_reader(operator) as (enrollment,manifest):
        with open_v2_stopped_copy_catalog(enrollment,manifest,session_token=_TOKEN,launch_id=_LAUNCH) as app:
            with TestClient(app) as client:
                assert client.get(path,params=query).status_code==401
                assert client.get(path,params={**query,"requested_launch_id":"a"*32},headers=_HEADERS).status_code==409
                assert client.get(path,params={**query,"site_id":"999"},headers=_HEADERS).status_code==409
                assert client.get(path,params=[*query.items(),("limit","1")],headers=_HEADERS).status_code==400
                response=client.get(path,params=query,headers=_HEADERS)
                assert response.status_code==200,response.text
                body=response.json()
                assert body["evidence"]=="MANIFEST_BOUND_TASK_HISTORY"
                task,=body["items"]
                assert task["device_id"]==device and task["current_address"]=="192.0.2.9"
                assert task["state"]=="COMPLETED" and task["outcome"]=="OBSERVED" and task["fact_count"]==1
                result_page=client.get(path,params={**query,"state":"RUNNING"},headers=_HEADERS)
                assert result_page.status_code==200 and not result_page.json()["items"]
                result_page=client.get(path,params={**query,"before_session_id":str(task["session_id"])},headers=_HEADERS)
                assert result_page.status_code==200 and not result_page.json()["items"]
                result_page=client.get(path,params={**query,"time_kind":"COMPLETED","from_at":"2027-01-15T00:00:00Z",
                    "before_at":"2027-01-16T00:00:00Z"},headers=_HEADERS)
                assert result_page.status_code==200 and result_page.json()["items"]==[task]
                assert client.post(path,params=query,headers=_HEADERS).status_code==405
                assert client.post(_PREFIX+"/unattended/stop",params=query,headers=_HEADERS).status_code==405
                assert client.get(_PREFIX+"/unattended/tasks",params=query,headers=_HEADERS).status_code==404
                assert app.state.wait_copy_drained(0.1)
    assert _directory_rows(f.source.directory)==source_before
    assert _directory_rows(result.directory)==copy_before


def test_copy_current_runtime_diagnostics_are_bounded_and_never_source_logs(reader_copy):
    f,result,device,operator,record,stage,source_before,copy_before=reader_copy
    stage(record)
    diagnostic=_PREFIX+"/diagnostics/requests"
    params={"site_id":str(result.site_id),"requested_launch_id":_LAUNCH}
    devices=_PREFIX+"/catalog/devices"
    with reader.hold_approved_product_copy_reader(operator) as (enrollment,manifest):
        with open_v2_stopped_copy_catalog(enrollment,manifest,session_token=_TOKEN,launch_id=_LAUNCH) as app:
            with TestClient(app) as client:
                assert client.get(diagnostic,params=params).status_code==401
                assert client.get(diagnostic,params={**params,"site_id":"999"},headers=_HEADERS).status_code==409
                assert client.get(diagnostic,params={**params,"requested_launch_id":"0"*32},headers=_HEADERS).status_code==409
                assert client.get(diagnostic,params={**params,"secret":"SECRET_QUERY"},headers=_HEADERS).status_code==400
                assert client.get(diagnostic,params=params,headers=_HEADERS).json()["items"]==[]
                for _ in range(201):
                    assert client.get(_PREFIX+"/ready",headers=_HEADERS).status_code==200
                assert client.get(devices,params={"site_id":params["site_id"],"name":"SECRET_NAME"},headers=_HEADERS).status_code==200
                assert client.get(devices+"/999999",params={"site_id":params["site_id"]},headers=_HEADERS).status_code==404
                assert client.get(devices,params={"site_id":params["site_id"]}).status_code==401
                assert client.post(devices,params={"site_id":params["site_id"]},headers=_HEADERS,content="SECRET_BODY").status_code==405
                response=client.get(diagnostic,params=params,headers=_HEADERS)
                assert response.status_code==200 and response.headers["cache-control"]=="no-store"
                data=response.json()
                assert data["runtime_kind"]=="STOPPED_COPY" and data["retention"]=="CURRENT_LAUNCH_BOUNDED"
                assert data["total_observed"]==203 and data["capacity"]==len(data["items"])==200
                assert [row["route_template"] for row in data["items"][:2]]==[devices+"/{device_id}",devices]
                assert [row["http_status"] for row in data["items"][:2]]==[404,200]
                assert [row["sequence"] for row in data["items"]]==list(range(203,3,-1))
                assert all(set(row)=={"sequence","observed_at","method","route_template","http_status","completed","elapsed_ms"} for row in data["items"])
                assert all(secret not in response.text for secret in ("SECRET_NAME","SECRET_QUERY","SECRET_BODY","999999",_TOKEN))
                assert client.get(diagnostic,params=params,headers=_HEADERS).json()==data
        # The journal is neither embedded in the copy nor inherited from another launch.
        with open_v2_stopped_copy_catalog(enrollment,manifest,session_token=_TOKEN,launch_id="a"*32) as app:
            with TestClient(app) as client:
                result_read=client.get(diagnostic,params={**params,"requested_launch_id":"a"*32},headers=_HEADERS)
                assert result_read.status_code==200 and result_read.json()["items"]==[]
    assert _directory_rows(f.source.directory)==source_before
    assert _directory_rows(result.directory)==copy_before
