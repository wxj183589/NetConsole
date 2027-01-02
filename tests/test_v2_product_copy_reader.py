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
    if fault in {"export-heartbeat", "export-heartbeat-missing", "export-heartbeat-mismatch",
                 "export-heartbeat-roles", "export-heartbeat-run"}:
        from contextlib import closing
        import sqlite3
        from threading import Event
        from netconsole.repositories import v2_integer_foundation as foundation
        from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
        from test_v2_unattended_history_export import _seed

        with closing(sqlite3.connect(f.source.directory / "static.sqlite3")) as db, db:
            device = db.execute("SELECT device_id FROM devices").fetchone()[0]
            db.execute("INSERT INTO management_addresses(address_id,device_id,role,address) VALUES (?,?,?,?)",
                       (2, device, "PRIMARY", "192.0.2.9"))
        with closing(sqlite3.connect(f.source.directory / "history.sqlite3")) as db, db:
            db.execute(foundation._HEARTBEAT_FACTS_DDL)
            db.execute(foundation._HEARTBEAT_HISTORY_RANGE_DDL)
        source = _ReadOnlySite(f.source.directory, f.source.site_id, Event())
        target = dict(device_id=device, address_id=2, target_ip="192.0.2.9")
        first, _, _ = _seed(source, "HEARTBEAT", publish=fault != "export-heartbeat-missing", **target)
        if fault == "export-heartbeat-roles":
            _seed(source, "HEARTBEAT", heartbeat_run_id=112, heartbeat_role="BACKUP", **target)
        if fault == "export-heartbeat-run":
            assert first.session_id != 111
            _seed(source, "HEARTBEAT", heartbeat_run_id=first.session_id, **target)
            _seed(source, "HEARTBEAT", heartbeat_sequence=223, heartbeat_role="BACKUP", **target)
            _seed(source, "HEARTBEAT", heartbeat_sequence=224,
                  heartbeat_received_at="2027-01-15T08:00:00.001+08:00", **target)
        if fault == "export-heartbeat-mismatch":
            with closing(sqlite3.connect(f.source.directory / "history.sqlite3")) as db, db:
                db.execute("UPDATE heartbeat_facts SET rtt_ms=3.5")
    elif fault == "export-syslog":
        from contextlib import closing
        import sqlite3
        from threading import Event
        from netconsole.repositories import v2_integer_foundation as foundation
        from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
        from test_v2_unattended_history_export import _seed

        with closing(sqlite3.connect(f.source.directory / "static.sqlite3")) as db, db:
            db.execute(foundation._SYSLOG_ADDRESS_LOOKUP_DDL)
        with closing(sqlite3.connect(f.source.directory / "history.sqlite3")) as db, db:
            db.execute(foundation._SYSLOG_FACTS_DDL)
            db.execute(foundation._SYSLOG_BY_SEGMENT_DDL)
            db.execute(foundation._SYSLOG_SITE_RANGE_DDL)
        source = _ReadOnlySite(f.source.directory, f.source.site_id, Event())
        _seed(source, "SYSLOG", syslog_span_ns=1_000_000)
        device = None
    else:
        device = _seed_copy_reader_http_fixture(f.source, quick_ping_fault=fault)
        if fault == "syslog-old-offsets":
            from contextlib import closing
            import sqlite3

            with closing(sqlite3.connect(f.source.directory / "history.sqlite3")) as db, db:
                db.execute("UPDATE syslog_facts SET reported_time_text=?,device_time_with_offset=? WHERE sequence IN (2,6)",
                           ("2026-12-22T08:00:00+00:60", "2026-12-22T08:00:00+01:00"))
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

    f, result, device, operator, record, stage, source_before, copy_before = reader_copy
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
                history = httpx.get(
                    base + _PREFIX + "/history-index",
                    params={
                        "site_id": str(result.site_id), "requested_launch_id": _LAUNCH,
                        "kind": "HEARTBEAT", "device_id": str(device), "address_id": "2",
                        "role": "PRIMARY", "received_from": "2026-12-22T00:00:00.000Z",
                        "received_before": "2026-12-22T01:00:00.000Z", "limit": 1,
                    }, headers=_HEADERS, timeout=5, trust_env=False,
                )
                assert history.status_code == 200 and history.json()["items"][0]["run_id"] == 10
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


@pytest.mark.parametrize("reader_copy", ["syslog-old-offsets"], indirect=True)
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
                assert tail["items"][0]["reported_time_text"] == "2026-12-22T08:00:00+00:60"
                assert tail["items"][0]["device_time_with_offset"] is None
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


@pytest.mark.parametrize("reader_copy", ["syslog-old-offsets"], indirect=True)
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
                assert tail["items"][0]["reported_time_text"] == "2026-12-22T08:00:00+00:60"
                assert tail["items"][0]["device_time_with_offset"] is None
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
    enrolled, monkeypatch, tmp_path, fault,  # noqa: F811
):
    """Actual private product handoff; opaque old binding never authorizes changed DATA."""
    import os
    from contextlib import nullcontext
    from dataclasses import replace
    from io import StringIO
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
    operator = tmp_path / "NetConsole-V2-Operator"
    operator.mkdir()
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


@pytest.mark.parametrize("reader_copy", ["export-heartbeat", "export-heartbeat-missing",
                                         "export-heartbeat-mismatch"], indirect=True)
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
                fault = request.node.callspec.params["reader_copy"]
                if fault != "export-heartbeat":
                    assert response.status_code == (404 if fault == "export-heartbeat-missing" else 409)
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


@pytest.mark.parametrize("reader_copy", ["export-heartbeat-run"], indirect=True)
def test_stopped_copy_heartbeat_export_matches_replay_run_and_receive_window(reader_copy):
    f, result, device, operator, record, stage, source_before, copy_before = reader_copy
    stage(record)
    start, end = "2027-01-15T00:00:00.000Z", "2027-01-15T00:00:00.001Z"
    target = {"site_id": str(result.site_id), "requested_launch_id": _LAUNCH,
              "device_id": str(device), "address_id": "2", "role": "PRIMARY", "collection_id": "111"}
    path = _PREFIX + "/unattended/history/export"
    with reader.hold_approved_product_copy_reader(operator) as (enrollment, manifest):
        with open_v2_stopped_copy_catalog(enrollment, manifest, session_token=_TOKEN, launch_id=_LAUNCH) as app:
            with TestClient(app) as client:
                page = client.get(_PREFIX + "/history-index", headers=_HEADERS, params=target | {
                    "kind": "HEARTBEAT", "received_from": start, "received_before": end,
                })
                assert page.status_code == 200
                row, = page.json()["items"]
                params = target | {"operation": "HEARTBEAT", "from_at": start, "before_at": end}
                exported = client.get(path, headers=_HEADERS, params=params)
                assert exported.status_code == 200, exported.text
                document = exported.json()
                assert document["collection_id"] == 111 and document["interval"]["time_basis"] == "RECEIVED_AT"
                assert document["coverage"] == "COMMITTED_FACTS_ONLY_RAW_ONLY_OR_MISSING_NOT_ENUMERATED"
                item, = document["items"]
                fact, = item["facts"]
                assert (fact["run_id"], fact["sequence"], fact["role"], fact["received_at"]) == (
                    row["run_id"], row["sequence"], row["role"], row["received_at"],
                )
                session = item["task"]["session_id"]
                assert session != fact["run_id"]
                collision = client.get(path, headers=_HEADERS, params=params | {"collection_id": str(session)})
                assert collision.status_code == 200, collision.text
                other, = collision.json()["items"]
                assert other["facts"][0]["run_id"] == session and other["task"]["session_id"] != session

                all_runs = client.get(path, headers=_HEADERS, params={k: v for k, v in params.items() if k != "collection_id"})
                assert all_runs.status_code == 200, all_runs.text
                assert {(item["facts"][0]["run_id"], item["facts"][0]["sequence"]) for item in all_runs.json()["items"]} == {
                    (111, 222), (session, 222),
                }
                fractional = client.get(path, headers=_HEADERS, params=params | {
                    "from_at": "2027-01-15T00:00:00.000500Z", "before_at": "2027-01-15T00:00:00.001500Z",
                })
                assert fractional.status_code == 200, fractional.text
                last, = fractional.json()["items"]
                assert last["facts"][0]["sequence"] == 224
    assert _directory_rows(f.source.directory) == source_before
    assert _directory_rows(result.directory) == copy_before


@pytest.mark.parametrize("reader_copy", ["export-heartbeat-roles"], indirect=True)
def test_stopped_copy_heartbeat_export_uses_captured_role_before_row_limit(reader_copy, monkeypatch):
    from netconsole.backend import v2_unattended_history_export as export

    f, result, device, operator, record, stage, source_before, copy_before = reader_copy
    stage(record)
    params = {"site_id": str(result.site_id), "requested_launch_id": _LAUNCH,
              "operation": "HEARTBEAT", "device_id": str(device), "address_id": "2",
              "from_at": "2027-01-15T00:00:00Z", "before_at": "2027-01-16T00:00:00Z"}
    path = _PREFIX + "/unattended/history/export"
    with reader.hold_approved_product_copy_reader(operator) as (enrollment, manifest):
        with open_v2_stopped_copy_catalog(enrollment, manifest, session_token=_TOKEN, launch_id=_LAUNCH) as app:
            with TestClient(app) as client:
                unfiltered = client.get(path, params=params, headers=_HEADERS)
                assert unfiltered.status_code == 200
                assert "role" not in unfiltered.json()
                assert {item["history"]["role"] for item in unfiltered.json()["items"]} == {"PRIMARY", "BACKUP"}

                monkeypatch.setattr(export, "_MAX_ROWS", 2)
                over_limit = client.get(path, params=params, headers=_HEADERS)
                assert over_limit.status_code == 409
                assert "content-disposition" not in over_limit.headers
                for role, run_id in [("PRIMARY", 111), ("BACKUP", 112)]:
                    selected = client.get(path, params=params | {"role": role}, headers=_HEADERS)
                    assert selected.status_code == 200
                    document = selected.json()
                    assert document["role"] == role
                    item, = document["items"]
                    assert item["history"]["role"] == role
                    assert [(fact["role"], fact["run_id"]) for fact in item["facts"]] == [(role, run_id)]
                    assert selected.headers["content-disposition"].startswith("attachment;")

                syslog = {key: value for key, value in params.items() if key not in {"device_id", "address_id"}}
                for invalid in [params | {"role": "OTHER"}, syslog | {"operation": "SYSLOG", "role": "PRIMARY"}]:
                    rejected = client.get(path, params=invalid, headers=_HEADERS)
                    assert rejected.status_code == 409
                    assert "content-disposition" not in rejected.headers
    assert _directory_rows(f.source.directory) == source_before
    assert _directory_rows(result.directory) == copy_before


@pytest.mark.parametrize("reader_copy", ["export-syslog"], indirect=True)
def test_stopped_copy_site_syslog_export_uses_receive_window_and_complete_original_segment(reader_copy):
    import base64
    from test_v2_unattended_history_export import _OBSERVED

    f, result, _, operator, record, stage, source_before, copy_before = reader_copy
    stage(record)
    original = f.source.directory / "raw/syslog/run-111-session-222-stream-333/1.raw"
    path = _PREFIX + "/unattended/history/export"
    params = {
        "site_id": str(result.site_id), "requested_launch_id": _LAUNCH, "operation": "SYSLOG",
        "from_at": "2027-01-15T16:00:00.001+08:00", "before_at": "2027-01-15T08:00:00.065Z",
    }
    with reader.hold_approved_product_copy_reader(operator) as (enrollment, manifest):
        with open_v2_stopped_copy_catalog(enrollment, manifest, session_token=_TOKEN, launch_id=_LAUNCH) as app:
            with TestClient(app) as client:
                exported = client.get(path, headers=_HEADERS, params=params)
                assert exported.status_code == 200, exported.text
                assert exported.headers["content-disposition"].startswith("attachment;")
                document = exported.json()
                assert document["interval"]["time_basis"] == "RECEIVED_AT"
                assert document["interval"]["end_inclusive"] is False
                item, = document["items"]
                assert item["history"]["observed_at_ns"] == _OBSERVED
                assert [row["received_ns"] for row in item["facts"]] == [
                    _OBSERVED + seq * 1_000_000 for seq in range(1, 65)
                ]
                assert base64.b64decode(item["raw"]["payload_base64"]) == original.read_bytes()
                assert base64.b64decode(item["raw"]["receipt_base64"]) == original.with_suffix(".receipt").read_bytes()

                for bounds, status in [
                    ({"from_at": "2027-01-15T08:00:00.001000001Z"}, 409),
                    ({"before_at": "2027-01-15T08:00:00.064Z"}, 409),
                    ({"from_at": "2027-01-15T08:00:00Z", "before_at": "2027-01-15T08:00:00.001Z"}, 404),
                ]:
                    rejected = client.get(path, headers=_HEADERS, params=params | bounds)
                    assert rejected.status_code == status, rejected.text
                    assert "content-disposition" not in rejected.headers
                assert app.state.wait_copy_drained(0.1)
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
