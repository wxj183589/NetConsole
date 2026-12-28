"""Syslog Static settings must publish the approved Catalog generation."""
import hashlib
import json
import socket

import pytest
from fastapi.testclient import TestClient

from netconsole.application.rail_transit import (
    v2_persistent_raw_pair as pair,
    v2_persistent_syslog_history as history,
    v2_persistent_syslog_raw_run as raw,
    v2_persistent_syslog_segment as segment,
)
from netconsole.backend import v2_persistent_catalog as catalog
from netconsole.backend import v2_persistent_catalog_writer as catalog_writer
from netconsole.backend import v2_product_local_source as local_source
from netconsole.backend import v2_product_primary_anchor as primary_anchor
from netconsole.backend import v2_product_runtime_admission as runtime
from netconsole.backend import v2_product_runtime_heartbeat as runtime_heartbeat
from netconsole.backend import v2_product_runtime_resident_plan as resident_plan
from netconsole.backend import v2_product_runtime_syslog_history as replay
from netconsole.backend import v2_product_syslog_evidence as evidence
from netconsole.repositories import v2_integer_foundation as foundation
from netconsole.services.local_network_services.syslog_listener_config import SyslogListenerConfig
from test_v2_product_heartbeat_approval import _wait
from test_v2_product_runtime_syslog import _port, runtime_site_fixture
from test_v2_persistent_syslog_raw_run import runtime_syslog_test_receive_bounds
from test_v2_product_runtime_heartbeat import enrolled  # noqa: F401
from test_v2_runtime_metadata_write import _additive_runtime, admitted  # noqa: F401


def _scope(owner):
    return {"site_id": str(owner.enrollment.site_id), "launch_id": owner.launch_id}


def _open_product(owner, token):
    return catalog.open_v2_persistent_catalog(
        owner.enrollment, session_token=token, launch_id=owner.launch_id,
        runtime_admission=owner, live_static_enrollment=owner.live_static_enrollment,
    )


def test_syslog_config_put_publishes_static_generation_and_cold_readback(monkeypatch, tmp_path, enrolled):
    owner, _leaf, control, _pin, _protected = runtime_site_fixture(
        monkeypatch, tmp_path, enrolled, writable_receipt=True,
    )
    token = "a" * 32
    headers = {"x-netconsole-session": token}
    scope = _scope(owner)
    endpoint = "/api/v2/integer/syslog/config"
    new_config = SyslogListenerConfig("127.0.0.1", 5514, True, False)
    prior_receipt = owner.static_receipt
    marker_path = owner.enrollment.root / ".netconsole-v2-persistent"
    prior_generation = json.loads(marker_path.read_bytes()).get("catalog_generation", 0)

    with _open_product(owner, token) as app, TestClient(app) as client:
        before = client.get(endpoint, params=scope, headers=headers)
        assert before.status_code == 200, before.text
        saved = client.put(endpoint, params=scope, headers=headers, json={
            **new_config.as_settings(), "expected_revision": before.json()["saved_listener"]["revision"],
        })
        assert saved.status_code == 200, saved.text
        assert saved.json()["saved_listener"]["port"] == 5514
        assert saved.json()["saved_listener"]["udp_enabled"] is False

    assert owner.static_receipt != prior_receipt
    marker = json.loads(marker_path.read_bytes())
    assert marker["state"] == "READY"
    assert marker["catalog_generation"] == prior_generation + 1
    snapshot_digest = hashlib.sha256(catalog_writer._static_snapshot(
        foundation.PersistentIntegerSite(owner.enrollment.root, owner.enrollment.site_id),
    )).hexdigest()
    assert snapshot_digest == owner.static_receipt.static_snapshot_sha256 == marker["static_snapshot_sha256"]
    receipt = json.loads((control / "catalog-enrollment.json").read_bytes())
    assert receipt["static_snapshot_sha256"] == snapshot_digest
    assert receipt["ready_marker_sha256"] == hashlib.sha256(marker_path.read_bytes()).hexdigest()

    cold = runtime.ProductRuntimeAdmission(owner._selection, owner.static_receipt, "b" * 32)
    with _open_product(cold, "b" * 32) as app, TestClient(app) as client:
        reopened = client.get(endpoint, params=_scope(cold), headers={"x-netconsole-session": "b" * 32})
        assert reopened.status_code == 200, reopened.text
        assert reopened.json()["saved_listener"]["port"] == 5514
        assert reopened.json()["saved_listener"]["udp_enabled"] is False


def test_syslog_config_failed_generation_marks_catalog_incomplete(monkeypatch, tmp_path, enrolled):
    owner, _leaf, _control, _pin, _protected = runtime_site_fixture(
        monkeypatch, tmp_path, enrolled, writable_receipt=True,
    )
    token = "c" * 32
    headers = {"x-netconsole-session": token}
    scope = _scope(owner)
    endpoint = "/api/v2/integer/syslog/config"
    marker_path = owner.enrollment.root / ".netconsole-v2-persistent"
    prior_marker = marker_path.read_bytes()
    prior_receipt = owner.static_receipt
    with _open_product(owner, token) as app, TestClient(app) as client:
        before = client.get(endpoint, params=scope, headers=headers)
        assert before.status_code == 200, before.text

        def fail_publish(self, marker_handle, receipt_handle, grant_handle):
            raise OSError("synthetic Catalog generation publication failure")

        with monkeypatch.context() as patch:
            patch.setattr(catalog_writer.PersistentCatalogWriteSession, "_publish_generation", fail_publish)
            failed = client.put(endpoint, params=scope, headers=headers, json={
                **SyslogListenerConfig("127.0.0.1", 5515, True, True).as_settings(),
                "expected_revision": before.json()["saved_listener"]["revision"],
            })
        assert failed.status_code == 409, failed.text

    marker = json.loads(marker_path.read_bytes())
    assert marker["state"] == "INCOMPLETE"
    assert marker_path.read_bytes() != prior_marker
    assert owner.static_receipt == prior_receipt
    with pytest.raises((PermissionError, ValueError)):
        runtime.ProductRuntimeAdmission(owner._selection, prior_receipt, "d" * 32)


def test_syslog_config_without_catalog_receipt_fails_closed(monkeypatch, tmp_path, enrolled):
    owner, _leaf, _control, _pin, _protected = runtime_site_fixture(monkeypatch, tmp_path, enrolled)
    token = "e" * 32
    headers = {"x-netconsole-session": token}
    scope = _scope(owner)
    endpoint = "/api/v2/integer/syslog/config"
    with _open_product(owner, token) as app, TestClient(app) as client:
        before = client.get(endpoint, params=scope, headers=headers)
        assert before.status_code == 200, before.text
        failed = client.put(endpoint, params=scope, headers=headers, json={
            **SyslogListenerConfig("127.0.0.1", 5516, True, True).as_settings(),
            "expected_revision": before.json()["saved_listener"]["revision"],
        })
    assert failed.status_code == 409, failed.text


def test_additive_syslog_change_preserves_the_existing_generation(admitted, monkeypatch):
    config = SyslogListenerConfig("127.0.0.1", _port(), True, True)

    def initialize_formal_site(root, site_id):
        site = foundation.IntegerSite(root, site_id)
        site.directory.mkdir()
        foundation._build_integer_site(site.directory, site_id, include_formal_syslog=True)
        site.save_device("native Syslog source", kind="switch", primary_address="127.0.0.1")
        return site

    set_syslog_settings = foundation.IntegerSite.set_syslog_settings

    def seed_syslog_settings(site):
        set_syslog_settings(site, bind_address=config.address, port=config.port)

    # Establish the production Syslog schema before publishing the additive
    # receipt. The generic TEST initializer omits native Syslog schema/indexes.
    with monkeypatch.context() as provision:
        provision.setattr(foundation, "initialize_integer_site", initialize_formal_site)
        provision.setattr(foundation.IntegerSite, "set_syslog_settings", seed_syslog_settings)
        additive = _additive_runtime(admitted, monkeypatch)
    owner = additive.owner
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "desktop")
    for module in (raw, history, segment):
        monkeypatch.setattr(module, "pin_persistent_windows_root", catalog_writer.pin_persistent_windows_root)
    for module in (raw, evidence, local_source, runtime_heartbeat):
        monkeypatch.setattr(module, "_write_marker_handle", lambda path, data: path.write_bytes(data))
    for module in (evidence, replay, resident_plan):
        monkeypatch.setattr(module, "_protected_profile", primary_anchor._protected_profile)
    monkeypatch.setattr(segment, "_publish_approved_empty_pair", lambda *args, **kwargs:
        pair._publish_approved_empty_pair(*args, **kwargs, write_and_flush=lambda path, data: path.write_bytes(data)))
    marker_before = additive.marker.read_bytes()
    static = owner.enrollment.root / str(owner.enrollment.site_id) / "static.sqlite3"
    endpoint = "/api/v2/integer/syslog/config"
    scope = _scope(owner)
    headers = {"x-netconsole-session": "a" * 32}

    syslog = "/api/v2/integer/syslog"
    with _open_product(owner, "a" * 32) as app, TestClient(app) as client:
        approved = client.post("/api/v2/integer/runtime/local-source", params=scope, headers=headers,
                               json={"device_id": "1", "address_id": "1"})
        assert approved.status_code == 200, approved.text
        started = client.post(f"{syslog}/reopen", params=scope, headers=headers)
        assert started.status_code == 200, started.text
        current = client.get(endpoint, params=scope, headers=headers)
        assert current.status_code == 200, current.text
        settings = current.json()["saved_listener"]
        revised = {**config.as_settings(), "expected_revision": settings["revision"],
                   "port": 5517 if config.port != 5517 else 5518}
        restart = client.post(f"{endpoint}/restart", params=scope, headers=headers,
                              json={**revised, "confirm_restart": True})
        assert restart.status_code == 409, restart.text
        assert client.get(f"{syslog}/status", params=scope, headers=headers).json()["state"] == "RUNNING"
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
            udp.sendto(b"<34>Dec 22 12:00:00 host additive history", (config.address, config.port))
        _wait(lambda: client.get(f"{syslog}/status", params=scope, headers=headers).json()["storage"]["sealed_records"] == 1)
        stopped = client.post(f"{syslog}/stop", params=scope, headers=headers)
        assert stopped.status_code == 200, stopped.text
        low, high = runtime_syslog_test_receive_bounds(static.parent)
        query = {"site_id": scope["site_id"], "requested_launch_id": scope["launch_id"],
                 "device_id": "1", "address_id": "1", "received_from_ns": str(low), "received_before_ns": str(high + 1)}
        facts = "/api/v2/integer/history-index/syslog-facts"
        before = client.get(facts, params=query, headers=headers)
        assert before.status_code == 200, before.text
        assert [row["message"] for row in before.json()["items"]] == ["additive history"]
        static_before = static.read_bytes()
        no_op = {key: value for key, value in settings.items() if key != "revision"}
        no_op["expected_revision"] = settings["revision"]
        saved = client.put(endpoint, params=scope, headers=headers, json=no_op)
        assert saved.status_code == 200, saved.text
        denied = client.put(endpoint, params=scope, headers=headers, json=revised)
        assert denied.status_code == 409, denied.text
        assert client.get(endpoint, params=scope, headers=headers).json()["saved_listener"] == settings
        after = client.get(facts, params=query, headers=headers)
        assert after.status_code == 200, after.text
        assert after.json() == before.json()

    assert owner.static_receipt == additive.original
    assert additive.marker.read_bytes() == marker_before
    assert static.read_bytes() == static_before
