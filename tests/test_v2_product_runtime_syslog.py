"""Ordinary product Syslog dual-protocol sockets, native Raw/Facts and restart."""
from contextlib import contextmanager
import socket
import sqlite3

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from netconsole.application.rail_transit import (
    v2_persistent_syslog_raw_run as raw,
    v2_persistent_syslog_history as history,
    v2_persistent_syslog_segment as segment,
    v2_persistent_raw_pair as pair,
)
from netconsole.backend import v2_product_syslog_evidence as evidence
from netconsole.backend.v2_product_runtime_syslog import ProductRuntimeSyslog, install_runtime_syslog_settings_route
from netconsole.backend.v2_persistent_catalog import DesktopSessionMiddleware
from netconsole.services.local_network_services.syslog_listener_config import SyslogListenerConfig
from test_v2_product_runtime_heartbeat import runtime_site_fixture, enrolled  # noqa: F401
from test_v2_product_heartbeat_approval import _wait


def _port():
    with socket.socket() as tcp, socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
        tcp.bind(("127.0.0.1", 0))
        port = tcp.getsockname()[1]
        udp.bind(("127.0.0.1", port))
        return port


def test_runtime_syslog_two_real_dual_protocol_runs_and_saved_config(monkeypatch, tmp_path, enrolled):
    owned, leaf, control, pin, protected = runtime_site_fixture(monkeypatch, tmp_path, enrolled)
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "desktop")
    for module in (raw, history, segment):
        monkeypatch.setattr(module, "pin_persistent_windows_root", pin)
    for module in (raw, evidence):
        monkeypatch.setattr(module, "_write_marker_handle", lambda path, data: path.write_bytes(data))
    monkeypatch.setattr(segment, "_publish_approved_empty_pair", lambda *a, **kw: pair._publish_approved_empty_pair(*a, **kw, write_and_flush=lambda path,data:path.write_bytes(data)))
    monkeypatch.setattr(evidence, "_protected_profile", protected)
    owned.register_local_source(11, 22)
    owner = ProductRuntimeSyslog(owned)
    assert owner.state == "READY" and owner.current_scope is None
    assert not list(control.glob("syslog-runtime*"))
    first = SyslogListenerConfig("127.0.0.1", _port(), True, True)
    token = "a" * 32
    headers = {"x-netconsole-session": token}
    scope = {"site_id": str(owned.enrollment.site_id), "launch_id": owned.launch_id}
    app = FastAPI()
    app.add_middleware(DesktopSessionMiddleware, token=token)
    @contextmanager
    def application_for(response, site_id, launch_id):
        if {"site_id":site_id,"launch_id":launch_id} != scope:
            raise HTTPException(409)
        yield owner
    install_runtime_syslog_settings_route(app, application_for=application_for,
        binding={"model":"netconsole-v2-integer","schema_version":1, **scope})
    with TestClient(app) as client:
        payload = {**first.as_settings(),"expected_revision":owner.saved_revision}
        url = "/api/v2/integer/syslog/config"
        assert client.put(url,params=scope,json=payload).status_code == 401
        assert client.put(url,params={**scope,"site_id":"9"},headers=headers,json=payload).status_code == 409
        response = client.put(url,params=scope, headers=headers,json=payload)
        assert response.status_code == 200, response.text
        assert response.json()["saved_listener"] == {**first.as_settings(),"revision":owner.saved_revision}
        assert client.put(url,params=scope,headers=headers,json=payload).status_code == 409
    with pytest.raises(PermissionError):
        owner.save_config(SyslogListenerConfig("127.0.0.1", _port()), "a"*64)
    run_ids = []
    try:
        for idx in range(2):
            config = SyslogListenerConfig("127.0.0.1", _port(), True, True)
            owner.save_config(config, owner.saved_revision)
            address = owner.reopen()
            run_ids.append(owner.current_scope.run_id)
            assert owner.tcp_address == owner.udp_address == address == ("127.0.0.1",config.port)
            with pytest.raises(RuntimeError):
                owner.save_config(first, owner.saved_revision)
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
                udp.sendto(f"<34>Dec 22 12:00:00 host UDP-{idx}".encode(), address)
            with socket.create_connection(address, timeout=2) as tcp:
                payload = f"<34>Dec 22 12:00:00 host TCP-{idx}".encode()
                tcp.sendall(str(len(payload)).encode()+b" "+payload)
            _wait(lambda: len(owner.collection_tasks()) == 2)
            assert owner.stop() and owner.shutdown_resources_released
            rows = owner.readback()
            assert {row["transport"] for row in rows} == {"UDP", "TCP"}
            assert all(row["device_id"] == 11 for row in rows)
        assert run_ids[1] > run_ids[0]
    finally:
        owner.stop()
    with sqlite3.connect(leaf/"history.sqlite3") as db:
        assert db.execute("SELECT count(*) FROM syslog_facts").fetchone() == (4,)
        assert db.execute("SELECT count(*) FROM collection_history_index WHERE operation='SYSLOG' AND outcome='OBSERVED'").fetchone() == (4,)
    assert len(list(control.glob("syslog-runtime-*-closed.proof"))) == 2
