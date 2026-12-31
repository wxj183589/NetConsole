"""General enrolled pagination keeps verified persisted H3C filter semantics."""
from contextlib import closing
from hashlib import sha256
from pathlib import Path
import socket
import sqlite3
import subprocess

import pytest
from fastapi.testclient import TestClient

from netconsole.backend import v2_product_runtime_syslog_history as replay
from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission
from netconsole.services.local_network_services import syslog_facts_parser as parser
from test_v2_product_runtime_syslog import (
    SyslogListenerConfig, _port, _wait, catalog, evidence, history, pair, raw, runtime_site_fixture, segment,
)
from test_v2_product_runtime_heartbeat import enrolled  # noqa: F401


@pytest.mark.parametrize("shape", ["old-to-new", "new-to-old", "trailing"])
def test_general_enrolled_h3c_page_preserves_verified_stored_vocabulary(monkeypatch, tmp_path, enrolled, shape):  # noqa: F811
    owned, leaf, _, pin, protected = runtime_site_fixture(monkeypatch, tmp_path, enrolled, writable_receipt=True)
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "desktop")
    for module in (raw, history, segment):
        monkeypatch.setattr(module, "pin_persistent_windows_root", pin)
    for module in (raw, evidence):
        monkeypatch.setattr(module, "_write_marker_handle", lambda path, data: path.write_bytes(data))
    for module in (evidence, replay):
        monkeypatch.setattr(module, "_protected_profile", protected)
    monkeypatch.setattr(segment, "_publish_approved_empty_pair", lambda *a, **kw: pair._publish_approved_empty_pair(
        *a, **kw, write_and_flush=lambda path, data: path.write_bytes(data)))
    source = subprocess.run(["git", "show", "9d2b3510358de1e63dd688dca97a763170a42bbb:src/netconsole/services/local_network_services/protocols.py"],
                            cwd=Path(__file__).resolve().parents[1], check=True, stdout=subprocess.PIPE).stdout
    old = {"__name__": "baseline_protocols"}
    exec(compile(source, "baseline_protocols", "exec"), old)
    prefix = b"Dec" + b" " * (49 if shape == "new-to-old" else 1) + b"21 17:18:50"
    host = b"H" * (105 if shape == "old-to-new" else 8)
    payloads = [b"<189>" + prefix + b" 2026 " + host + b" %%10WMESH/5/MESH_LINKUP: needle" + str(i).encode()
                + (b"   " if shape == "trailing" else b"") for i in range(2)]
    headers = {"x-netconsole-session": "a" * 32}
    scope = {"site_id": str(owned.enrollment.site_id), "launch_id": owned.launch_id}
    with catalog.open_v2_persistent_catalog(owned.enrollment, session_token="a" * 32, launch_id=owned.launch_id,
            runtime_admission=owned, live_static_enrollment=owned.live_static_enrollment) as app, TestClient(app) as client:
        assert client.post("/api/v2/integer/runtime/local-source", params=scope, headers=headers,
                           json={"device_id": "11", "address_id": "22"}).status_code == 200
        def status():
            return client.get("/api/v2/integer/syslog/status", params=scope, headers=headers).json()
        config = SyslogListenerConfig("127.0.0.1", _port(), False, True)
        assert client.put("/api/v2/integer/syslog/config", params=scope, headers=headers, json={
            **config.as_settings(), "expected_revision": status()["saved_listener"]["revision"]}).status_code == 200
        with monkeypatch.context() as baseline:
            baseline.setattr(parser, "parse_syslog_record", old["parse_syslog_record"])
            assert client.post("/api/v2/integer/syslog/reopen", params=scope, headers=headers).status_code == 200
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
                for payload in payloads:
                    sender.sendto(payload, (config.address, config.port))
            _wait(lambda: status()["storage"]["sealed_records"] == 2)
            assert client.post("/api/v2/integer/syslog/stop", params=scope, headers=headers).status_code == 200
    with closing(sqlite3.connect(leaf / "history.sqlite3")) as db:
        expected = db.execute("SELECT parse_state,message,reported_time_text FROM syslog_facts ORDER BY sequence").fetchall()
        low, high = db.execute("SELECT min(received_ns),max(received_ns) FROM syslog_facts").fetchone()
    snapshot = {p: sha256(p.read_bytes()).hexdigest() for p in leaf.rglob("*") if p.is_file()}
    cold = ProductRuntimeAdmission(owned._selection, owned._receipt, "b" * 32)
    with cold.hold_site() as (site, root, _):
        selection = dict(device_id=11, address_id=22, received_from_ns=low, received_before_ns=high + 1, limit=1)
        first, more = replay.read_held_enrolled_syslog_page(cold, site, root, **selection)
        assert more and len(first) == 1
        cursor = (first[0][8], first[0][0], first[0][1], first[0][2])
        second, more = replay.read_held_enrolled_syslog_page(cold, site, root, **selection, after=cursor)
        assert not more and len(second) == 1
        assert [(r[-9], r[-6], r[-5]) for r in (*first, *second)] == expected
        filtered, more = replay.read_held_enrolled_syslog_page(cold, site, root, **selection, keyword="needle")
        assert bool(filtered) == (shape != "old-to-new")
        if filtered:
            assert filtered[0][-6] is not None and "needle" in filtered[0][-6]
    assert {p: sha256(p.read_bytes()).hexdigest() for p in snapshot} == snapshot
