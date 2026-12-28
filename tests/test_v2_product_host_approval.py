"""Product-only Syslog owner binding; fake native handles, no listening sockets."""

from contextlib import contextmanager
from dataclasses import replace
from io import StringIO
import json
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

import pytest

from netconsole.application.rail_transit.v2_integer_syslog_desktop import (
    TrustedIntegerSyslogDesktopApproval, syslog_listener_revision,
)
from netconsole.backend import v2_persistent_catalog_child as child
from netconsole.backend import v2_product_host_approval as provider
from netconsole.backend.v2_persistent_product_child import serve_product_from_parent
from netconsole.services.local_network_services.syslog_listener_config import SyslogListenerConfig
from netconsole.storage import v2_host_operator_approval as storage
from netconsole.storage.v2_catalog_operator_receipt import (
    ApprovedCatalogReceipt, ApprovedCatalogSelection, TrustedCatalogReceiptLocation,
)

_SITE = 9007199254740993
_VOLUME = "0" * 15 + "1"
_LAUNCH = "b" * 32
_CONFIG = SyslogListenerConfig()
_REVISION = syslog_listener_revision(_SITE, _CONFIG)


def test_product_and_first_run_import_without_default_data_root(monkeypatch):
    repository = Path(__file__).resolve().parents[1]
    environment = dict(os.environ)
    environment.pop("NETCONSOLE_DATA_ROOT", None)
    environment["NETCONSOLE_RUNTIME_MODE"] = "desktop-development"
    environment["PYTHONPATH"] = str(repository / "src")
    probe = """
import socket
import sqlite3
import subprocess
import asyncio
import uvicorn
from netconsole.core import runtime_environment

def reject_default_data_root():
    raise AssertionError("Product import tried to resolve the default data root")

def reject_side_effect(*args, **kwargs):
    raise AssertionError("Product import attempted an I/O side effect")

class RejectPopen(subprocess.Popen):
    def __init__(self, *args, **kwargs):
        reject_side_effect(*args, **kwargs)

runtime_environment.data_root = reject_default_data_root
sqlite3.connect = reject_side_effect
socket.socket.bind = reject_side_effect
subprocess.Popen = RejectPopen
from netconsole.backend import v2_persistent_product_child, v2_product_first_run
"""
    result = subprocess.run(
        [sys.executable, "-B", "-c", probe], cwd=repository, env=environment,
        capture_output=True, text=True, timeout=30,
    )
    assert result.returncode == 0, result.stderr


def test_product_log_path_uses_only_the_pinned_enrollment_root(tmp_path, monkeypatch):
    from contextlib import contextmanager

    from netconsole.backend import v2_persistent_catalog_child as child
    from netconsole.repositories.v2_persistent_catalog import TrustedV2CatalogEnrollment
    from netconsole.storage import v2_persistent_bootstrap as bootstrap

    root = tmp_path / "approved-data"
    root.mkdir()
    enrollment = TrustedV2CatalogEnrollment(root, _SITE, "1" * 64, _VOLUME, "2" * 32, "3" * 64)
    pins = []

    @contextmanager
    def pin(candidate):
        pins.append(candidate)
        yield SimpleNamespace(canonical_root=root, volume_id=_VOLUME, file_id="2" * 32)

    monkeypatch.setattr(bootstrap, "pin_persistent_windows_root", pin)
    assert child._product_log_path(enrollment) == root / "runtime" / "logs" / "app.log"
    assert pins == [root]

    @contextmanager
    def wrong_identity(candidate):
        yield SimpleNamespace(canonical_root=root, volume_id=_VOLUME, file_id="4" * 32)

    monkeypatch.setattr(bootstrap, "pin_persistent_windows_root", wrong_identity)
    with pytest.raises(PermissionError, match="verified Catalog enrollment"):
        child._product_log_path(enrollment)


@pytest.fixture()
def approval_fixture(monkeypatch):
    root = Path.cwd()
    operator = root / "NetConsole-V2-Operator"
    location = TrustedCatalogReceiptLocation(operator / "catalog-control", _VOLUME, "c" * 32)
    selection = ApprovedCatalogSelection(location, _SITE)
    receipt = ApprovedCatalogReceipt(root / "synthetic-data", _VOLUME, "d" * 32, _SITE, 3, "e" * 64, "f" * 64)
    fields = {
        "kind": "netconsole-v2-product-syslog-approval", "schema": 1, "site_id": str(_SITE),
        "root_volume_id": _VOLUME, "root_file_id": receipt.root_file_id,
        "ready_marker_sha256": receipt.ready_marker_sha256, "settings_revision": _REVISION,
    }
    native = SimpleNamespace(file_id=location.file_id, volume=1, unavailable=False, suffix=b"", prefix=b"",
                             calls=[], run=None, selected=None)
    handle = object()

    def open_checked(path, _held, **kwargs):
        if path.name in {
            "product-quick-ping-history-approval.json", "product-syslog-history-approval.json",
            "product-heartbeat-native-run-approval.json", "product-native-launch-intent.json",
            "product-heartbeat-history-approval.json", "product-history-index-approval.json",
        }:
            raise FileNotFoundError(path)
        if path == location.directory / "product-quick-ping-approval.json":
            raise FileNotFoundError
        native.calls.append("open")
        assert path in {location.directory / "product-syslog-approval.json",
                        location.directory / "product-syslog-native-run-approval.json"}
        native.selected = path.name
        if path.name == "product-syslog-native-run-approval.json" and native.run is None:
            raise FileNotFoundError(path)
        assert kwargs == {"directory": False, "read_control": True, "snapshot_reader": True}
        if native.unavailable:
            raise FileNotFoundError
        return handle, SimpleNamespace(volume=native.volume)

    def check(candidate, **kwargs):
        native.calls.append("acl")
        assert candidate is handle and kwargs == {"protected": False}

    def snapshot(candidate, limit):
        native.calls.append("length")
        assert candidate is handle and limit == 4096
        return len(raw())

    def raw():
        canonical = json.dumps(native.run if native.selected == "product-syslog-native-run-approval.json" else fields, sort_keys=True, separators=(",", ":")).encode()
        return (native.prefix + canonical[1:] if native.prefix else canonical) + native.suffix

    def read(candidate, length):
        native.calls.append("read")
        assert candidate is handle and length == len(raw())
        return raw()

    @contextmanager
    def protected(path):
        assert path == location.directory
        yield SimpleNamespace(
            volume_id=location.volume_id, file_id=native.file_id,
            api=SimpleNamespace(open_checked=open_checked, snapshot_length=snapshot, read_snapshot=read),
            acl=SimpleNamespace(check=check),
        )

    monkeypatch.setattr(storage, "_protected_profile", protected)
    monkeypatch.setattr(child, "read_fixed_catalog_selection", lambda _path: selection)
    monkeypatch.setattr(child, "read_approved_catalog_receipt", lambda *_a, **_k: receipt)
    monkeypatch.setattr(child, "read_fixed_catalog_roster", lambda *_a: {})
    return SimpleNamespace(selection=selection, receipt=receipt, operator=operator, fields=fields, native=native)


def test_protected_product_grant_is_bounded_and_identity_checked(approval_fixture):
    f = approval_fixture
    assert storage._read_product_syslog_revision(f.selection, f.receipt) == _REVISION
    assert f.native.calls == ["open", "acl", "length", "read"]
    f.native.file_id = "0" * 32
    with pytest.raises(PermissionError):
        storage._read_product_syslog_revision(f.selection, f.receipt)
    assert f.native.calls == ["open", "acl", "length", "read"]


@pytest.mark.parametrize("field,value", [
    ("site_id", "7"), ("site_id", _SITE), ("schema", True), ("ready_marker_sha256", "0" * 64),
    ("root_volume_id", "2" * 16), ("root_file_id", "3" * 32), ("settings_revision", "G" * 64),
    ("listener", {"address": "0.0.0.0"}), ("path", "arbitrary"),
])
def test_product_grant_rejects_changed_scope_or_arbitrary_runtime_arguments(approval_fixture, field, value):
    f = approval_fixture
    f.fields[field] = value
    with pytest.raises(ValueError, match="product (Syslog revision|grant)"):
        storage._read_product_syslog_revision(f.selection, f.receipt)


def test_product_grant_rejects_noncanonical_duplicate_keys_and_volume(approval_fixture):
    f = approval_fixture
    f.native.suffix = b"\n"
    with pytest.raises(ValueError):
        storage._read_product_syslog_revision(f.selection, f.receipt)
    f.native.suffix = b""
    f.native.prefix = b'{"schema":1,'
    with pytest.raises(ValueError):
        storage._read_product_syslog_revision(f.selection, f.receipt)
    f.native.prefix = b""
    f.native.volume = 2
    with pytest.raises(PermissionError):
        storage._read_product_syslog_revision(f.selection, f.receipt)


def test_product_owner_rechecks_grant_before_binding_typed_owner(approval_fixture, monkeypatch):
    f = approval_fixture
    calls = []
    sink = SimpleNamespace(
        **dict.fromkeys(("admit", "persist", "project", "replay_facts", "read_facts"), lambda: None),
    )
    typed = TrustedIntegerSyslogDesktopApproval(_SITE, 12, _CONFIG, _REVISION, sink)

    def build(receipt, launch_id, revision):
        calls.append((receipt, launch_id, revision))
        return typed

    monkeypatch.setattr(provider, "IntegerSyslogDesktopRuntime", lambda approval: approval)
    approval = provider.ProductSyslogApprovalProvider(build).bind(f.selection, f.receipt, _LAUNCH)
    assert approval is not None and approval.quick_ping_application_factory is None
    assert calls == []
    assert approval.syslog_application_factory() is typed
    assert calls == [(f.receipt, _LAUNCH, _REVISION)]
    f.native.unavailable = True
    with pytest.raises(PermissionError):
        approval.syslog_application_factory()
    assert calls == [(f.receipt, _LAUNCH, _REVISION)]


@pytest.mark.parametrize("failure", ["untyped", "different-site", "different-revision"])
def test_product_builder_cannot_return_unbound_application(approval_fixture, failure):
    f = approval_fixture
    target_site = _SITE + 1 if failure == "different-site" else _SITE
    config = SyslogListenerConfig(port=1514) if failure == "different-revision" else _CONFIG
    sink = SimpleNamespace(
        **dict.fromkeys(("admit", "persist", "project", "replay_facts", "read_facts"), lambda: None),
    )
    candidate = (
        object() if failure == "untyped" else
        TrustedIntegerSyslogDesktopApproval(target_site, 12, config, syslog_listener_revision(target_site, config), sink)
    )
    approval = provider.ProductSyslogApprovalProvider(lambda *_: candidate).bind(f.selection, f.receipt, _LAUNCH)
    assert approval is not None
    with pytest.raises(PermissionError, match="unbound owner"):
        approval.syslog_application_factory()


@pytest.mark.parametrize("surface,mode,available", [
    ("catalog", "fixed", True), ("product", "fixed", True), ("product", "fixed", False),
    ("product", "direct", True), ("product", "alternate", True), ("product", "additive", True),
])
def test_child_forwards_only_verified_fixed_primary_product_grant(
    approval_fixture, monkeypatch, surface, mode, available,
):
    from netconsole.backend import v2_persistent_product_child as product

    f = approval_fixture
    f.native.unavailable = not available
    owned = []

    @contextmanager
    def stop_before_socket(_enrollment, **kwargs):
        owned.append(kwargs)
        raise RuntimeError("synthetic owner stops before mounting routes or binding")
        yield  # pragma: no cover

    wire = {"schema": 1, "profile": "persistent-readonly",
            "session_token": "synthetic-only", "launch_id": _LAUNCH}
    if mode == "direct":
        wire.update(control_directory=str(f.selection.location.directory),
                    control_volume_id=_VOLUME, control_file_id="c" * 32, site_id=str(_SITE))
    else:
        wire["operator_directory"] = str(f.operator)
        if mode == "alternate":
            wire["requested_site_id"] = 12
            alternate = replace(
                f.receipt, site_id=12, ready_marker_sha256="1" * 64,
                primary_site_id=_SITE, primary_ready_marker_sha256=f.receipt.ready_marker_sha256,
            )
            monkeypatch.setattr(child, "read_fixed_catalog_roster", lambda *_: {12: f.selection.location})
            monkeypatch.setattr(child, "read_approved_catalog_receipt", lambda *_a, **kw:
                                f.receipt if kw["expected_site_id"] == _SITE else alternate)
        if mode == "additive":
            monkeypatch.setattr(child, "read_fixed_catalog_selection", lambda _path:
                                replace(f.selection, additive=True))

    text = StringIO(json.dumps(wire) + "\n")
    output = StringIO()
    if surface == "product":
        monkeypatch.setattr(product, "serve_from_parent", lambda control, output, **kwargs:
                            child.serve_from_parent(control, output, app_owner=stop_before_socket, **kwargs))
        assert serve_product_from_parent(text, output, build_syslog_approval=lambda *_: pytest.fail("started")) == 1
    else:
        assert child.serve_from_parent(text, output, app_owner=stop_before_socket) == 1

    assert output.getvalue() == '{"event":"startup-blocked"}\n'
    if mode == "direct":
        assert not owned and not f.native.calls
    else:
        assert len(owned) == 1
        assert "syslog_application_factory" not in owned[0]  # no independent one-use launch intent
        assert "open" not in f.native.calls  # no native Syslog grant without consumed launch


def test_native_product_owner_requires_full_enrollment_and_bound_proof_receiver(approval_fixture, monkeypatch):
    from netconsole.application.rail_transit.v2_integer_persistent_collector_lease import ApprovedV2CollectorReservation
    from netconsole.application.rail_transit.v2_persistent_syslog_raw_run import TrustedPersistentSyslogRawRun
    from netconsole.repositories.v2_persistent_catalog import TrustedV2CatalogEnrollment
    from netconsole.services.ground_unattended.integer_syslog_ingress import IntegerSyslogRawAdmission

    f = approval_fixture
    r = f.receipt
    enrolled = TrustedV2CatalogEnrollment(
        r.root, r.site_id, r.ready_marker_sha256, r.root_volume_id, r.root_file_id, r.static_snapshot_sha256,
    )
    raw = TrustedPersistentSyslogRawRun(
        ApprovedV2CollectorReservation(enrolled, "1" * 32),
        IntegerSyslogRawAdmission(_SITE, 12, 13, 14), _REVISION, "2" * 32,
    )
    from netconsole.backend import v2_product_syslog_evidence as evidence

    monkeypatch.setattr(evidence, "_protected_profile", storage._protected_profile)
    proof = provider.ProtectedSyslogSegmentEvidence(raw, f.selection.location, _LAUNCH)
    candidate = TrustedIntegerSyslogDesktopApproval(
        _SITE, 12, _CONFIG, _REVISION, proof.make_handoff(r, static_file_id="3" * 32, history_file_id="4" * 32),
    )
    monkeypatch.setattr(provider, "IntegerSyslogDesktopRuntime", lambda approval: approval)
    factory = provider.ProductSyslogApprovalProvider(lambda *_: candidate).bind(f.selection, r, _LAUNCH)
    assert factory.syslog_application_factory() is candidate
    with pytest.raises(PermissionError, match="Catalog receipt"):
        proof.make_handoff(replace(r, static_snapshot_sha256="0" * 64),
                           static_file_id="3" * 32, history_file_id="4" * 32)

    wrong_launch = provider.ProductSyslogApprovalProvider(lambda *_: candidate).bind(f.selection, r, "0" * 32)
    with pytest.raises(PermissionError, match="different launch"):
        wrong_launch.syslog_application_factory()

    candidate = replace(candidate, durable=replace(candidate.durable, retain=lambda _: None))
    with pytest.raises(PermissionError, match="protected independent"):
        factory.syslog_application_factory()


def test_default_product_builder_reads_fixed_native_grant_and_revalidates_before_io(approval_fixture, monkeypatch):
    from netconsole.backend import v2_product_syslog_approval as native
    from netconsole.backend import v2_product_syslog_evidence as evidence

    f = approval_fixture
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "desktop")
    configs = []
    monkeypatch.setattr(native, "_saved_listener", lambda grant: configs.append(grant) or _CONFIG)

    @contextmanager
    def profile(path):
        assert path == f.selection.location.directory / "syslog-evidence"
        yield SimpleNamespace(volume_id=_VOLUME, file_id="a" * 32)

    monkeypatch.setattr(evidence, "_protected_profile", profile)
    assert provider.ProductSyslogApprovalProvider().bind(f.selection, f.receipt, _LAUNCH) is None
    assert not configs

    f.native.run = {
        **f.fields, "kind": native._KIND, "launch_id": _LAUNCH,
        "run_id": 11, "session_id": 12, "raw_stream_id": 13,
        "guard_file_id": "1" * 32, "raw_layer_id": "2" * 32, "static_file_id": "3" * 32, "history_file_id": "4" * 32,
        "evidence_volume_id": _VOLUME, "evidence_file_id": "a" * 32,
    }
    approval = provider.ProductSyslogApprovalProvider().bind(f.selection, f.receipt, _LAUNCH)
    assert type(approval.syslog_application_factory) is native.ProductSyslogFactory
    assert not configs
    runtime = approval.syslog_application_factory()
    assert len(configs) == 1 and runtime.address is None
    grant = configs[0]
    assert grant.raw.scope.run_id == 11 and grant.proof.file_id == "a" * 32

    f.native.run["raw_layer_id"] = "5" * 32
    with pytest.raises(PermissionError, match="approval or saved listener changed"):
        runtime.start()
    assert runtime.address is None and len(configs) == 1
    f.native.run["launch_id"] = "0" * 32
    with pytest.raises(PermissionError, match="current launch"):
        approval.syslog_application_factory()
    f.native.run["launch_id"] = _LAUNCH
    f.native.run["path"] = "arbitrary"
    with pytest.raises(ValueError, match="invalid product grant"):
        approval.syslog_application_factory()


def test_syslog_only_live_static_scope_and_conflicting_writer_grants(approval_fixture, monkeypatch):
    from netconsole.backend import v2_product_syslog_approval as native
    from netconsole.backend import v2_product_syslog_evidence as evidence
    from netconsole.backend.v2_persistent_catalog import open_v2_persistent_catalog

    f = approval_fixture
    f.native.run = {
        **f.fields, "kind": native._KIND, "launch_id": _LAUNCH,
        "run_id": 11, "session_id": 12, "raw_stream_id": 13,
        "guard_file_id": "1" * 32, "raw_layer_id": "2" * 32, "static_file_id": "3" * 32, "history_file_id": "4" * 32,
        "evidence_volume_id": _VOLUME, "evidence_file_id": "a" * 32,
    }

    @contextmanager
    def profile(path):
        assert path == f.selection.location.directory / "syslog-evidence"
        yield SimpleNamespace(volume_id=_VOLUME, file_id="a" * 32)

    monkeypatch.setattr(evidence, "_protected_profile", profile)
    monkeypatch.setattr(native, "_saved_listener", lambda *_: pytest.fail("DATA preflight during CONTROL binding"))
    bound, live = provider.ProductCollectorApprovalProvider().bind(f.selection, f.receipt, _LAUNCH)
    factory = bound.syslog_application_factory
    assert type(factory) is native.ProductSyslogFactory
    assert live == factory.live_static_enrollment
    assert live.approved_static_file_id == "3" * 32 and factory.matches(live.catalog, _LAUNCH)
    with pytest.raises(ValueError, match="exact independently approved live Static"):
        with open_v2_persistent_catalog(
            live.catalog, session_token="synthetic-product-catalog-session",
            launch_id=_LAUNCH, syslog_application_factory=factory,
        ):
            pytest.fail("native Syslog accepted all-domain read-only Catalog")
    with pytest.raises(ValueError, match="exact independently approved live Static"):
        with open_v2_persistent_catalog(
            live.catalog, session_token="synthetic-product-catalog-session", launch_id="b1"*16,
            syslog_application_factory=factory, live_static_enrollment=live,
        ):
            pytest.fail("native Syslog accepted incorrect launch")

    class CompetingHeartbeat:
        live_static_enrollment = replace(live, approved_static_file_id="5"*32)

        def __call__(self):
            pytest.fail("constructed conflicting owner")

    monkeypatch.setattr(provider, "bind_product_heartbeat_factory", lambda *_: CompetingHeartbeat())
    bound, selected = provider.ProductCollectorApprovalProvider().bind(f.selection, f.receipt, _LAUNCH)
    assert bound.syslog_application_factory is None and selected == CompetingHeartbeat.live_static_enrollment
    monkeypatch.setattr(provider, "bind_product_heartbeat_factory", lambda *_: None)
    monkeypatch.setattr(provider, "read_product_quick_ping_approval", lambda *_: (object(), CompetingHeartbeat.live_static_enrollment))
    monkeypatch.setattr(provider, "TrustedQuickPingHistoryReader", lambda *_: object())
    bound, selected = provider.ProductCollectorApprovalProvider().bind(f.selection, f.receipt, _LAUNCH)
    assert bound.syslog_application_factory is None and selected == CompetingHeartbeat.live_static_enrollment
