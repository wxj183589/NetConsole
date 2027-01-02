"""Actual source-only stage and marker admission, never an executable."""
import json
import os
from pathlib import Path
from tempfile import mkdtemp
from types import SimpleNamespace

import pytest

from netconsole.core.rc_storage_admission import RcStorageRejected
from netconsole.storage import v2_windows_rc_test_preflight as native
from scripts.build import prepare_rc_stage
from scripts.testing import verify_rc_owned_stage as verification
from tests.test_v2_windows_rc_test_preflight import _configure_test_env, _set_fixture_acl

_RUN = "same-stage"
_MARKER = ".netconsole-rc-owner.json"


@pytest.fixture
def fixture(tmp_path, monkeypatch):
    _configure_test_env(monkeypatch)
    workspace = tmp_path.resolve(strict=True)
    assert workspace == tmp_path and workspace.is_dir()
    run = workspace / "test-data" / "NetConsole" / "_runs" / "rc-owner" / _RUN
    run.mkdir(parents=True)
    if os.name == "nt":
        monkeypatch.setattr(native, "repository_workspace_root", lambda: workspace)
        _set_fixture_acl(workspace, run)
    else:
        # Linux exercises actual stage/admit logic and checks native scope
        # ordering with a stand-in. It cannot certify Windows handles or ACLs.
        monkeypatch.setattr(verification, "_test_run", lambda role, run_id: run)
        opened = []

        class TestNative:
            def open_checked(self, path, stack, *, directory, read_control=False, snapshot_reader=False):
                assert path == path.parent or path.parent in opened
                info = path.lstat()
                assert path.is_dir() is directory and not path.is_symlink(), path
                opened.append(path)
                stack.callback(opened.remove, path)
                # The cloud root and scratch are distinct Linux mounts;
                # this stand-in models one drive, not real NTFS identity.
                return path, SimpleNamespace(volume=1, file_id=info.st_ino.to_bytes(16, "little"))

            def _require_local_ntfs(self, drive, handle):
                assert handle.anchor == drive and handle in opened

            def snapshot_length(self, handle, maximum):
                assert handle in opened and handle.stat().st_size <= maximum
                return handle.stat().st_size

            def read_snapshot(self, handle, length):
                raw = handle.read_bytes()
                assert handle in opened and len(raw) == length
                return raw

        class TestAcl:
            def check(self, handle, *, protected):
                assert handle in opened

        original = verification.admit_owned_rc_storage

        def admit_while_pinned(anchor, plan):
            assert anchor == run and anchor in opened
            for key in ("profileNamespace", "backendDataNamespace"):
                assert anchor / plan[key] in opened and anchor / plan[key] / _MARKER in opened
            return original(anchor, plan)

        monkeypatch.setattr(verification, "_Win32", TestNative)
        monkeypatch.setattr(verification, "_PrivateCaptureAcl", TestAcl)
        monkeypatch.setattr(verification, "admit_owned_rc_storage", admit_while_pinned)
    manifest_bytes = (verification._CHECKOUT / prepare_rc_stage._IDENTITY_PATH).read_bytes()
    input_file = run / "stage-source" / prepare_rc_stage._IDENTITY_PATH
    input_file.parent.mkdir(parents=True)
    input_file.write_bytes(manifest_bytes)
    output = run / "stage-source" / "dist" / "_v2_rc_isolated_stages"
    output.mkdir(parents=True)
    if os.name == "nt":
        _set_fixture_acl(workspace, output)
    else:
        # The shared writer and admission are real. Only Win32 allocation and
        # native pin/ACL operations are substituted in this Linux fixture.
        monkeypatch.setattr(
            verification, "_create_owned_stage_leaf",
            lambda role, run_id, acl: Path(mkdtemp(prefix=f"{role.value}-", dir=output)),
        )
    legacy = run / "NetConsole"
    legacy.mkdir()
    sentinel = legacy / "untouched"
    sentinel.write_bytes(b"legacy TEST sentinel")
    return workspace, run, output, sentinel, json.loads(manifest_bytes)


def _owners(fixture, role, invalid=""):
    workspace, run, _, _, manifest = fixture
    plan = prepare_rc_stage.identity_plan(manifest, role.value)
    peer_role = native.RcTestRole.PORTABLE if role is native.RcTestRole.INSTALLED else native.RcTestRole.INSTALLED
    peer = prepare_rc_stage.identity_plan(manifest, peer_role.value)
    for key, kind in (("profileNamespace", "profile"), ("backendDataNamespace", "backend")):
        directory = run / plan[key]
        if invalid == "renamed" and kind == "backend":
            directory = directory.with_name("renamed-backend")
        directory.mkdir()
        if os.name == "nt":
            _set_fixture_acl(workspace, directory)
        marker = {name: plan[name] for name in ("schemaVersion", "flavor", "artifactKind", "appId")}
        marker.update(namespace=plan[key], role=kind)
        if invalid == "peer" and kind == "backend":
            marker.update(appId=peer["appId"], artifactKind=peer["artifactKind"])
        raw = json.dumps(marker)
        if invalid == "duplicate" and kind == "backend":
            raw = raw[:-1] + ', "role":"backend"}'
        if invalid == "malformed" and kind == "backend":
            raw = '{"role":'
        (directory / _MARKER).write_text(raw, encoding="utf-8")
    return plan


@pytest.mark.parametrize("role", tuple(native.RcTestRole))
def test_real_stage_and_owner_admission_use_same_closed_role(fixture, role):
    _, run, output, sentinel, _ = fixture
    plan = _owners(fixture, role)
    before = {path: path.read_bytes() for path in run.glob(f"*/{_MARKER}")}
    assert verification.verify_rc_owned_stage(role, _RUN) is None
    stage, = output.iterdir()
    assert {file.name for file in stage.iterdir()} == {
        "rc-stage.json", "electron-package-metadata.json", "rc_backend_entry.py",
    }
    descriptor = json.loads((stage / "rc-stage.json").read_bytes())
    assert descriptor["artifactKind"] == role.value and not descriptor["buildEnabled"]
    assert descriptor["profileNamespace"] == plan["profileNamespace"] and not descriptor["freezePlan"]["enabled"]
    assert {path: path.read_bytes() for path in before} == before
    assert sentinel.read_bytes() == b"legacy TEST sentinel"
    # No native handle leaks out of the verification. This rename succeeds only
    # after the context has released its directory and marker handles.
    path = run / plan["profileNamespace"]
    path.rename(run / "released-profile").rename(path)


@pytest.mark.parametrize(("invalid", "exception"), (
    ("peer", RcStorageRejected), ("duplicate", RcStorageRejected),
    ("malformed", RcStorageRejected), ("renamed", OSError),
))
def test_wrong_storage_pair_fails_without_staging_or_fallback(fixture, invalid, exception):
    _, run, output, sentinel, _ = fixture
    _owners(fixture, native.RcTestRole.INSTALLED, invalid)
    before = {path: path.read_bytes() for path in run.glob(f"*/{_MARKER}")}
    with pytest.raises(exception):
        verification.verify_rc_owned_stage(native.RcTestRole.INSTALLED, _RUN)
    assert list(output.iterdir()) == []
    assert {path: path.read_bytes() for path in before} == before
    assert sentinel.read_bytes() == b"legacy TEST sentinel"



def test_source_only_stage_does_not_trust_caller_modified_fixture_manifest(fixture):
    _, run, output, sentinel, manifest = fixture
    _owners(fixture, native.RcTestRole.PORTABLE)
    manifest["portable"]["profileNamespace"] = "NetConsoleV2RcOther"
    path = run / "stage-source" / prepare_rc_stage._IDENTITY_PATH
    path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(RcStorageRejected, match="trusted checkout"):
        verification.verify_rc_owned_stage(native.RcTestRole.PORTABLE, _RUN)
    assert list(output.iterdir()) == []
    assert sentinel.read_bytes() == b"legacy TEST sentinel"



def test_shared_writer_never_leaves_completed_descriptor_on_output_failure(fixture, monkeypatch):
    _, _, output, sentinel, _ = fixture
    _owners(fixture, native.RcTestRole.INSTALLED)
    open_file = Path.open

    def fail_one_stage_write(path, mode="r", *args, **kwargs):
        if mode == "x" and path.parent.parent == output and path.name == "electron-package-metadata.json":
            raise OSError("synthetic stage write failure")
        return open_file(path, mode, *args, **kwargs)

    monkeypatch.setattr(Path, "open", fail_one_stage_write)
    with pytest.raises(OSError, match="synthetic stage write"):
        verification.verify_rc_owned_stage(native.RcTestRole.INSTALLED, _RUN)
    stage, = output.iterdir()
    assert {file.name for file in stage.iterdir()} == {"rc_backend_entry.py"}
    assert sentinel.read_bytes() == b"legacy TEST sentinel"
    stage.rename(output / "released-stage").rename(stage)
