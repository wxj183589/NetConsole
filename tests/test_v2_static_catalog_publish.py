from contextlib import contextmanager
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from netconsole.application.rail_transit import v2_static_catalog_publish as publisher
from netconsole.repositories import v2_integer_foundation as foundation


@pytest.fixture
def fixture_snapshot(tmp_path, monkeypatch):
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "test")
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    monkeypatch.delenv("NETCONSOLE_DEV_REAL_DATA", raising=False)
    monkeypatch.setattr(foundation, "test_data_root_base", lambda: tmp_path)
    root = tmp_path / "_runs" / "snapshot-publish" / "fixture"
    root.mkdir(parents=True)
    site = foundation.initialize_integer_site(root, 12)
    line = site.register_organization("Synthetic", "line")
    site.register_site_profile("Synthetic site", line)
    site.register_device("Synthetic station switch")
    return site.export_static_snapshot(include_site_profile=True)


def _synthetic_held(root):
    return SimpleNamespace(
        canonical_root=root, volume_id="0" * 15 + "1",
        api=SimpleNamespace(
            open_checked=lambda path, *_a, **_kw: (path, SimpleNamespace(volume=1)),
            snapshot_length=lambda path, cap: min(path.stat().st_size, cap),
            read_snapshot=lambda path, _length: path.read_bytes(),
        ),
        acl=SimpleNamespace(check=lambda *a, **k: None),
    )


def test_static_publish_exclusive_never_touches_existing_or_invalid_destination(tmp_path, monkeypatch, fixture_snapshot):
    held = _synthetic_held(tmp_path)

    def no_clobber(source, target):
        os.link(source, target)
        source.unlink()

    monkeypatch.setattr(publisher, "_rename_no_replace", no_clobber)
    name = "Static-12.json"
    publisher.publish_static_catalog_export(held, name, fixture_snapshot, site_id=12)
    final = tmp_path / name
    assert final.read_bytes() == fixture_snapshot
    with pytest.raises(FileExistsError):
        publisher.publish_static_catalog_export(held, name, fixture_snapshot, site_id=12)
    for invalid in ["../outside.json", "folder\\file.json", "NUL.json", "data.json:alt", "public.exe"]:
        with pytest.raises(ValueError, match="filename"):
            publisher.publish_static_catalog_export(held, invalid, fixture_snapshot, site_id=12)
    with pytest.raises(ValueError):
        publisher.publish_static_catalog_export(held, "Other.json", fixture_snapshot, site_id=13)
    assert final.read_bytes() == fixture_snapshot and not list(tmp_path.glob(".*.netconsole-v2-persistent-*"))
    assert not (tmp_path / "Other.json").exists()


def test_static_publish_error_does_not_expose_partial_bytes(tmp_path, monkeypatch, fixture_snapshot):
    held = _synthetic_held(tmp_path)

    def reject_sync(_):
        raise OSError("synthetic write-through failure")

    monkeypatch.setattr(publisher.os, "fsync", reject_sync)
    with pytest.raises(OSError, match="write-through"):
        publisher.publish_static_catalog_export(held, "Static.json", fixture_snapshot, site_id=12)
    assert not (tmp_path / "Static.json").exists() and not list(tmp_path.glob(".*.netconsole-v2-persistent-*"))


def test_static_publish_reserves_inherited_stage_and_rejects_unrelated_acl_before_bytes(
    tmp_path, monkeypatch, fixture_snapshot,
):
    held = _synthetic_held(tmp_path)
    calls = []
    original = Path.mkdir

    def remember(directory, *args, **kwargs):
        if directory.parent == tmp_path and ".netconsole-v2-persistent-" in directory.name:
            calls.append((args, kwargs))
        original(directory, *args, **kwargs)

    def bad_acl(_handle, *, protected):
        assert not protected
        stage, = tmp_path.glob(".*.netconsole-v2-persistent-*")
        assert not list(stage.iterdir())
        raise ValueError("synthetic unrelated inherited identity")

    monkeypatch.setattr(Path, "mkdir", remember)
    monkeypatch.setattr(held.acl, "check", bad_acl)
    monkeypatch.setattr(publisher, "_rename_no_replace", lambda *a: pytest.fail("unverified ACL reached publication"))
    with pytest.raises(ValueError, match="unrelated inherited"):
        publisher.publish_static_catalog_export(held, "Static.json", fixture_snapshot, site_id=12)
    assert calls == [((), {})]  # Default mkdir mode; do not request Windows special 0o700.
    assert not (tmp_path / "Static.json").exists() and not list(tmp_path.glob(".*.netconsole-v2-persistent-*"))


def test_static_destination_uses_only_explicit_protected_receipt_and_independent_native_pin(tmp_path, monkeypatch):
    control, data, target = (tmp_path / name for name in ("operator", "data", "exports"))
    receipt = {
        "schema": 1, "kind": "netconsole-v2-static-export-target", "directory": str(target),
        "volume_id": "0" * 15 + "1", "file_id": "2" * 32,
    }
    seen = []

    class Native:
        def open_checked(self, path, held, **flags):
            assert path == control / "catalog-export-target.json"
            assert flags == {"directory": False, "read_control": True, "snapshot_reader": True}
            return object(), SimpleNamespace(volume=1)

        def snapshot_length(self, _handle, cap):
            assert cap == 4096
            return 1

        def read_snapshot(self, _handle, _length):
            return json.dumps(receipt, sort_keys=True, separators=(",", ":")).encode()

    @contextmanager
    def pin(path):
        seen.append(path)
        yield SimpleNamespace(canonical_root=path, api=Native(), acl=SimpleNamespace(check=lambda *a, **k: None),
                              volume_id="0" * 15 + "1", file_id="2" * 32)

    monkeypatch.setattr(publisher, "pin_operator_private_windows_profile", pin)
    with publisher.open_static_export_destination(control, data) as approved:
        assert approved.canonical_root == target
    assert seen == [control, target]
    for invalid in (control, control / "child", data, data / "child", tmp_path):
        receipt["directory"] = str(invalid)
        seen.clear()
        with pytest.raises(ValueError, match="overlaps"):
            with publisher.open_static_export_destination(control, data):
                pytest.fail("overlap reached native destination")
        assert seen == [control]
    receipt.update(directory=str(target), file_id="3" * 32)
    with pytest.raises(ValueError, match="identity changed"):
        with publisher.open_static_export_destination(control, data):
            pytest.fail("wrong native identity was accepted")


def test_private_catalog_command_requires_current_owned_site_and_launch(tmp_path, monkeypatch, fixture_snapshot):
    from io import StringIO

    from netconsole.backend import v2_persistent_catalog_child as child

    root = tmp_path / "exports"
    root.mkdir()

    def no_clobber(source, target):
        os.link(source, target)
        source.unlink()

    monkeypatch.setattr(publisher, "_rename_no_replace", no_clobber)
    output = StringIO()
    message = {
        "command": "export-static", "request_id": "a" * 32,
        "site_id": 12, "launch_id": "b" * 32, "filename": "Static.json",
    }

    def command(value, capture=lambda: fixture_snapshot, destination=_synthetic_held(root)):
        return child._export_command(
            value, destination=destination, site_id=12, launch_id="b" * 32, capture=capture, output=output,
        )

    def deny_capture():
        pytest.fail("wrong or missing owner scope attempted Static read")

    for changed in ({"site_id": 13}, {"launch_id": "c" * 32}, {"path": str(root)}):
        assert command({**message, **changed}, capture=deny_capture)
    assert command(message, capture=deny_capture, destination=None)
    assert not command({"command": "shutdown"})
    assert not list(root.iterdir())

    def closed_scope():
        raise ValueError("closed")

    assert command(message, capture=closed_scope)
    assert not list(root.iterdir())
    assert command(message)
    assert (root / "Static.json").read_bytes() == fixture_snapshot
    assert command(message)
    results = [json.loads(line) for line in output.getvalue().splitlines()]
    assert [row["status"] for row in results] == ["failed"] * 5 + ["saved", "exists"]
    assert all(row.keys() == {"event", "request_id", "status"} for row in results)


def test_owned_export_uses_ready_child_pipe_not_a_public_save_api(tmp_path, monkeypatch, fixture_snapshot):
    from io import BytesIO, StringIO
    from threading import Thread
    from time import monotonic, sleep

    import uvicorn
    from fastapi import FastAPI
    from openpyxl import Workbook, load_workbook

    from netconsole.application.rail_transit.v2_trackside_ap_export import TracksideApWorkbook
    from netconsole.backend import v2_persistent_catalog_child as child
    from netconsole.storage import v2_persistent_bootstrap as native

    control = tmp_path / "control"
    data = tmp_path / "data"
    exports = tmp_path / "exports"
    exports.mkdir()
    scope = SimpleNamespace(
        root=data, site_id=12, ready_marker_sha256="a" * 64, root_volume_id="0" * 16, root_file_id="0" * 32,
        static_snapshot_sha256="b" * 64, primary_site_id=None, primary_ready_marker_sha256=None,
    )
    monkeypatch.setattr(child, "read_fixed_catalog_selection", lambda _: SimpleNamespace(
        location=control, site_id=12, additive=False,
    ))
    monkeypatch.setattr(child, "read_fixed_catalog_roster", lambda *_: {})
    monkeypatch.setattr(child, "read_approved_catalog_receipt", lambda *a, **k: scope)
    monkeypatch.setattr(child, "_mount_fixed_renderer", lambda app: None)

    @contextmanager
    def windows_runtime(_):
        yield

    @contextmanager
    def destination(operator, enrolled):
        assert operator == control and enrolled == data
        yield _synthetic_held(exports)

    workbook = Workbook()
    workbook.active.append(["synthetic AP workbook"])
    workbook_bytes = BytesIO()
    workbook.save(workbook_bytes)
    workbook.close()
    ap_capture = TracksideApWorkbook(12, "b" * 32, 0, workbook_bytes.getvalue())

    @contextmanager
    def app_owner(enrolled, *, session_token, launch_id):
        assert enrolled.site_id == 12 and launch_id == "b" * 32 and session_token == "synthetic-session"
        app = FastAPI()
        app.state.capture_static_snapshot = lambda: fixture_snapshot
        app.state.capture_trackside_ap_workbook = lambda: ap_capture
        yield app

    def no_clobber(source, target):
        os.link(source, target)
        source.unlink()

    monkeypatch.setattr(native, "pin_operator_private_windows_profile", windows_runtime)
    monkeypatch.setattr(child, "open_static_export_destination", destination)
    monkeypatch.setattr(publisher, "_rename_no_replace", no_clobber)
    # Observe Uvicorn's true ready point without issuing an unrelated HTTP
    # request or sending a private command before the listener is active.
    live = []
    start = uvicorn.Server.startup

    async def observed_start(server, *args, **kwargs):
        await start(server, *args, **kwargs)
        live.append(server.started)

    monkeypatch.setattr(uvicorn.Server, "startup", observed_start)
    read_fd, write_fd = os.pipe()
    output, result = StringIO(), []
    with os.fdopen(read_fd) as incoming, os.fdopen(write_fd, "w") as sender:
        receiver = Thread(target=lambda: result.append(child.serve_from_parent(
            incoming, output, app_owner=app_owner,
        )), daemon=True)
        receiver.start()
        try:
            startup = {
                "operator_directory": str(control), "profile": "persistent-readonly", "schema": 1,
                "session_token": "synthetic-session", "launch_id": "b" * 32,
            }
            sender.write(json.dumps(startup) + "\n")
            sender.flush()
            deadline = monotonic() + 5
            while not live and receiver.is_alive() and monotonic() < deadline:
                sleep(0.01)
            assert live == [True] and not list(exports.iterdir())
            request = {
                "command": "export-static", "site_id": 12, "launch_id": "b" * 32,
                "request_id": "c" * 32, "filename": "Static.json",
            }
            ap_request = {**request, "command": "export-trackside-ap", "request_id": "d"*32, "filename": "Trackside.xlsx"}
            wrong_ap = {**ap_request, "launch_id": "f"*32}
            sender.write("\n".join(json.dumps(item) for item in (
                request, wrong_ap, ap_request, ap_request, {"command": "shutdown"},
            )) + "\n")
            sender.flush()
            receiver.join(8)
        finally:
            sender.close()
            receiver.join(8)
    assert not receiver.is_alive() and result == [0]
    events = [json.loads(line) for line in output.getvalue().splitlines()]
    assert events[0]["event"] == "listening" and events[0]["export_directory"] == str(exports)
    assert events[1] == {"event": "static-export", "request_id": "c" * 32, "status": "saved"}
    assert events[0]["trackside_ap_export"] is True
    assert events[2:5] == [
        {"event": "trackside-ap-export", "request_id": "d"*32, "status": status}
        for status in ("failed", "saved", "exists")
    ]
    assert events[5] == {"event": "closed"}
    assert (exports / "Static.json").read_bytes() == fixture_snapshot
    assert (exports / "Trackside.xlsx").read_bytes() == ap_capture.data
    reloaded = load_workbook(exports / "Trackside.xlsx")
    try:
        assert reloaded.active["A1"].value == "synthetic AP workbook"
    finally:
        reloaded.close()


@pytest.mark.parametrize("fault", ["same-length-bytes", "wrong-volume", "read-failure"])
def test_static_owner_never_reports_saved_without_final_independent_readback(
    tmp_path, monkeypatch, fixture_snapshot, fault,
):
    from io import StringIO

    from netconsole.backend import v2_persistent_catalog_child as child

    held = _synthetic_held(tmp_path)
    target = tmp_path / "Static.json"
    def no_clobber(source, destination):
        os.link(source, destination)
        source.unlink()
        if fault == "same-length-bytes":
            raw = destination.read_bytes()
            destination.write_bytes(b"!" + raw[1:])
    monkeypatch.setattr(publisher, "_rename_no_replace", no_clobber)
    original_open = held.api.open_checked
    def open_checked(path, *args, **flags):
        if path == target:
            if fault == "read-failure":
                raise OSError("synthetic final reader failure")
            if fault == "wrong-volume":
                return path, SimpleNamespace(volume=2)
        return original_open(path, *args, **flags)
    monkeypatch.setattr(held.api, "open_checked", open_checked)
    message = {"command": "export-static", "request_id": "a"*32,
               "site_id": 12, "launch_id": "b"*32, "filename": target.name}
    output = StringIO()
    def execute():
        assert child._export_command(message, destination=held, site_id=12, launch_id="b"*32,
                                     capture=lambda: fixture_snapshot, output=output)
    execute()
    published = target.read_bytes()
    assert len(published) == len(fixture_snapshot)
    execute()
    assert target.read_bytes() == published  # failed verification never deletes or overwrites evidence
    assert [json.loads(line)["status"] for line in output.getvalue().splitlines()] == ["failed", "exists"]
    assert not list(tmp_path.glob(".*.netconsole-v2-persistent-*"))
