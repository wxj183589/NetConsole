"""One-use protected product launch: no DATA operations and no collector issuance."""

from hashlib import sha256
import json
import os
from time import time
from dataclasses import replace

import pytest

from netconsole.backend import v2_product_native_launch as launch
from netconsole.storage.v2_catalog_operator_receipt import (
    ApprovedCatalogReceipt, ApprovedCatalogSelection, TrustedCatalogReceiptLocation,
)
from test_v2_product_heartbeat_approval import _LAUNCH, _product_fixture
from test_v2_product_quick_ping_native_control import _acl, control_temp  # noqa: F401


def launch_record(receipt):
    now = int(time())
    return {
        "kind": launch._KIND, "schema": 1, "site_id": str(receipt.site_id),
        "root_volume_id": receipt.root_volume_id, "root_file_id": receipt.root_file_id,
        "ready_marker_sha256": receipt.ready_marker_sha256,
        "static_snapshot_sha256": receipt.static_snapshot_sha256, "launch_id": _LAUNCH,
        "issued_at_unix": now - 1, "expires_at_unix": now + 30,
    }


def stage(control, record):
    path = control / launch._FILENAME
    data = json.dumps(record, sort_keys=True, separators=(",", ":")).encode("utf-8")
    path.write_bytes(data)
    return path, data


def test_missing_and_one_use_native_launch(monkeypatch, tmp_path):
    f = _product_fixture(monkeypatch, tmp_path)
    monkeypatch.setattr(launch, "_write_marker_handle", f.driver.flush)
    assert launch.consume_product_native_launch(f.selection, f.receipt) is None
    record = launch_record(f.receipt)
    path, raw = stage(f.control, record)
    assert launch.consume_product_native_launch(f.selection, f.receipt) == _LAUNCH
    marker = f.control / f"product-native-launch-{_LAUNCH}-consumed.proof"
    witness = marker.read_bytes()
    assert json.loads(witness)["intent_sha256"] == sha256(raw).hexdigest()
    assert path.read_bytes() == raw
    assert launch.consume_product_native_launch(f.selection, f.receipt) is None
    assert marker.read_bytes() == witness
    stage(f.control, {**record, "expires_at_unix": record["expires_at_unix"] + 20})
    assert launch.consume_product_native_launch(f.selection, f.receipt) is None
    assert marker.read_bytes() == witness
    assert not f.invoked and not list(f.evidence.iterdir())


@pytest.mark.parametrize("fault", ["expired", "future", "long", "bool", "wrong-root", "wrong-static",
                                  "wrong-site", "invalid-id", "zero-id", "extra-field", "additive"])
def test_bad_intent_never_consumes_or_selects(monkeypatch, tmp_path, fault):
    f = _product_fixture(monkeypatch, tmp_path)
    monkeypatch.setattr(launch, "_write_marker_handle", f.driver.flush)
    record = launch_record(f.receipt)
    now = int(time())
    mutations = {
        "expired": {"issued_at_unix": now-10, "expires_at_unix": now-1},
        "future": {"issued_at_unix": now+10, "expires_at_unix": now+20},
        "long": {"expires_at_unix": now+1000},
        "bool": {"issued_at_unix": True}, "wrong-root": {"root_file_id": "f"*32},
        "wrong-static": {"static_snapshot_sha256": "f"*64}, "wrong-site": {"site_id": "13"},
        "invalid-id": {"launch_id": "../x"}, "zero-id": {"launch_id": "0"*32},
        "extra-field": {"path": "not allowed"}, "additive": {},
    }
    stage(f.control, {**record, **mutations[fault]})
    selection = replace(f.selection, additive=True) if fault == "additive" else f.selection
    assert launch.consume_product_native_launch(selection, f.receipt) is None
    assert not list(f.control.glob("*.proof")) and not f.invoked


def test_failed_marker_never_reuses_launch(monkeypatch, tmp_path):
    f = _product_fixture(monkeypatch, tmp_path)
    monkeypatch.setattr(launch, "_write_marker_handle", f.driver.flush)
    stage(f.control, launch_record(f.receipt))
    marker = f.control / f"product-native-launch-{_LAUNCH}-consumed.proof"
    f.driver.fail_flush = marker.name
    assert launch.consume_product_native_launch(f.selection, f.receipt) is None
    assert marker.read_bytes() == b""
    f.driver.fail_flush = None
    assert launch.consume_product_native_launch(f.selection, f.receipt) is None
    assert marker.read_bytes() == b""


@pytest.mark.skipif(os.name != "nt", reason="requires Windows owner-only protected CONTROL")
def test_native_control_one_use_no_data_open(control_temp):  # noqa: F811
    from netconsole.storage.v2_persistent_bootstrap import pin_operator_private_windows_profile

    operator = control_temp / "NetConsole-V2-Operator"
    operator.mkdir()
    _acl(operator)
    control = operator / "catalog-control"
    control.mkdir()
    _acl(control)
    with pin_operator_private_windows_profile(control) as profile:
        selection = ApprovedCatalogSelection(
            TrustedCatalogReceiptLocation(control, profile.volume_id, profile.file_id), 12,
        )
        receipt = ApprovedCatalogReceipt(
            control_temp / "never-create-data", profile.volume_id, "d"*32, 12, 3, "e"*64, "f"*64,
        )
    path, _ = stage(control, launch_record(receipt))
    _acl(path, shared=True)
    assert launch.consume_product_native_launch(selection, receipt) is None
    assert not list(control.glob("*.proof"))
    _acl(path)
    assert launch.consume_product_native_launch(selection, receipt) == _LAUNCH
    assert launch.consume_product_native_launch(selection, receipt) is None
    assert len(list(control.glob("*.proof"))) == 1 and not receipt.root.exists()


@pytest.mark.parametrize("case", ["approved", "packaged", "missing", "additive", "occupied", "occupied-guess",
                                  "writer-conflict", "unknown-process"])
def test_managed_product_child_emits_verified_launch_correlation(monkeypatch, tmp_path, case):
    from contextlib import contextmanager, nullcontext
    from io import StringIO
    from types import SimpleNamespace

    from netconsole.backend import v2_persistent_catalog_child as child
    from netconsole.backend import v2_product_host_approval as host
    from netconsole.core.version import V2_PRODUCT_VERSION
    from netconsole.storage import v2_persistent_bootstrap as bootstrap

    f = _product_fixture(monkeypatch, tmp_path)
    monkeypatch.setattr(launch, "_write_marker_handle", f.driver.flush)
    f.stage(f.record)  # actual independent Heartbeat grant
    selection = replace(f.selection, additive=True) if case == "additive" else f.selection
    if case != "missing":
        stage(f.control, launch_record(f.receipt))
    if case.startswith("occupied"):
        assert launch.consume_product_native_launch(f.selection, f.receipt) == _LAUNCH
    writer_path = f.control / f"product-native-launch-{_LAUNCH}-writer.proof"
    if case == "writer-conflict":
        writer_path.write_bytes(b"incomplete prior writer proof")
    if case == "unknown-process":
        monkeypatch.setattr(launch, "process_identity", lambda _pid: "unknown")
    monkeypatch.setattr(child, "read_fixed_catalog_selection", lambda _: selection)
    monkeypatch.setattr(child, "read_fixed_catalog_roster", lambda *_: {})
    monkeypatch.setattr(child, "read_approved_catalog_receipt", lambda *_a, **_kw: f.receipt)

    @contextmanager
    def synthetic_data_root(candidate):
        assert candidate == f.receipt.root
        yield SimpleNamespace(
            canonical_root=candidate, api=f.driver, acl=SimpleNamespace(check=lambda *_a, **_k: None),
            volume_id=f.receipt.root_volume_id,
            file_id=f.receipt.root_file_id,
        )

    monkeypatch.setattr(bootstrap, "pin_persistent_windows_root", synthetic_data_root)
    monkeypatch.setattr(bootstrap, "pin_operator_private_windows_profile", lambda *_: nullcontext())
    monkeypatch.setattr(child, "_mount_fixed_renderer", lambda *_: None)

    def missing(*_args):
        raise FileNotFoundError

    monkeypatch.setattr(child, "open_static_export_destination", missing)
    monkeypatch.setattr(child, "read_static_catalog_import_approval", missing)
    # This older mocked child has no native stopped DATA authority. Real
    # renewal and close proofs are exercised by the managed subprocess test.
    monkeypatch.setattr(child, "rotate_stopped_product_native_launch", missing)
    # This handoff-only fixture deliberately has no pinned runtime DATA scope.
    # Runtime selected-site admission is exercised with real SQLite separately.
    from netconsole.backend import v2_product_runtime_admission as runtime
    monkeypatch.setattr(runtime, "ProductRuntimeAdmission", missing)
    seen = []

    @contextmanager
    def owner(enrollment, **kwargs):
        seen.append(kwargs)
        yield SimpleNamespace(state=SimpleNamespace(probe_owned_shutdown=lambda: "closed"))

    class FakeSocket:
        def bind(self, address):
            assert address == ("127.0.0.1", 0)

        def getsockname(self):
            return "127.0.0.1", 12345

        def close(self):
            pass

    control_readers = []

    class FakeServer:
        started = should_exit = False

        def run(self, *, sockets):
            assert len(sockets) == 1
            self.started = True
            reader, = control_readers
            reader()
            assert self.should_exit

    monkeypatch.setattr(child, "socket", SimpleNamespace(AF_INET=2, SOCK_STREAM=1, socket=lambda *_: FakeSocket()))
    monkeypatch.setattr(child, "uvicorn", SimpleNamespace(Config=lambda *_a, **_k: None, Server=lambda *_: FakeServer()))
    monkeypatch.setattr(child, "Thread", lambda *, target, **_kwargs: SimpleNamespace(
        start=lambda: control_readers.append(target),
    ))
    requested_launch = _LAUNCH if case == "occupied-guess" else "b" * 32
    wire = {
        "schema": 1, "profile": "persistent-readonly", "session_token": "synthetic-correlation-only-token",
        "operator_directory": str(f.control.parent), "launch_id": requested_launch,
    }
    approved = case in ("approved", "packaged")
    expected = _LAUNCH if approved else requested_launch
    from netconsole.application.rail_transit import v2_static_catalog_selected as selected
    monkeypatch.setattr(selected, "preview_selected_static", lambda *_a, **_kw: pytest.fail("unadmitted import preview"))
    monkeypatch.setattr(selected, "apply_selected_static", lambda *_a, **_kw: pytest.fail("unadmitted import write"))
    common = {"site_id": 12, "launch_id": expected}
    preview = {**common, "command": "preview-selected-static", "request_id": "c" * 32,
               "path": str(tmp_path / "selected-static.json")}
    apply = {**common, "command": "import-selected-static", "request_id": "d" * 32, "preview_id": "c" * 32}
    output = StringIO()
    backend_build = {"version": V2_PRODUCT_VERSION, "commit": "a" * 40, "dirty": False}
    packaged_build = {"backend_build": backend_build} if case == "packaged" else {}
    assert child.serve_from_parent(
        StringIO("".join(json.dumps(message) + "\n" for message in (wire, preview, apply))), output, app_owner=owner,
        product_approval_provider=host.ProductCollectorApprovalProvider(), **packaged_build,
    ) == 0
    events = [json.loads(line) for line in output.getvalue().splitlines()]
    assert events == [
        {"event": "listening", "port": 12345, "site_id": "12", "site_choices": ["12"],
         "launch_id": expected, "requested_launch_id": requested_launch,
         "selected_static_export": True, **packaged_build},
        {"event": "static-selected-preview", "request_id": "c" * 32, "status": "failed"},
        {"event": "static-selected-import", "request_id": "d" * 32, "status": "failed"},
        {"event": "closed"},
    ]
    assert seen[0]["launch_id"] == expected
    assert ("heartbeat_application_factory" in seen[0]) == approved
    close_path = f.control / f"product-native-launch-{_LAUNCH}-closed.proof"
    assert close_path.exists() is approved
    if approved:
        consumed = (f.control / f"product-native-launch-{_LAUNCH}-consumed.proof").read_bytes()
        assert close_path.read_bytes() == launch._closed_bytes(
            f.receipt, _LAUNCH, json.loads((f.control / launch._FILENAME).read_bytes()), consumed,
        )
    elif case == "writer-conflict":
        assert writer_path.read_bytes() == b"incomplete prior writer proof"
    else:
        assert not writer_path.exists()
    assert not f.invoked
