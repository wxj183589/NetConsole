"""Exact owner-only native directory CREATE_NEW and independent readback."""

from contextlib import ExitStack
from types import SimpleNamespace

import pytest

from netconsole.backend import v2_product_syslog_prepare as prepare
from netconsole.storage import v2_operator_evidence_profile as evidence
from netconsole.storage.v2_persistent_bootstrap import pin_operator_private_windows_profile
from test_v2_product_quick_ping_native_control import (
    _acl, _record, _records, control_temp as control_temp, windows_control,
)


def test_evidence_creation_only_fixed_child_and_never_adopts(tmp_path, monkeypatch):
    parent = tmp_path / "catalog-control"
    parent.mkdir()
    child = parent / "syslog-evidence"
    control = SimpleNamespace(canonical_root=parent, volume_id="1"*16, file_id="2"*32,
                              acl=SimpleNamespace(_owner="S-1-5-21-1"))
    calls = []
    def create(path, owner):
        calls.append((path, owner))
        path.mkdir(exist_ok=False)
    from contextlib import contextmanager
    @contextmanager
    def protect(path):
        assert path == child
        yield SimpleNamespace(canonical_root=child, volume_id=control.volume_id, file_id="3"*32)
    monkeypatch.setattr(evidence, "_create_native_directory", create)
    monkeypatch.setattr(evidence, "_protected_profile", protect)
    assert evidence.create_syslog_evidence_profile(control, forbidden=set()) == ("1"*16, "3"*32)
    assert calls == [(child, "S-1-5-21-1")] and list(child.iterdir()) == []
    marker = child / "existing.proof"
    marker.write_bytes(b"retain")
    with pytest.raises(FileExistsError):
        evidence.create_syslog_evidence_profile(control, forbidden=set())
    assert marker.read_bytes() == b"retain"


@windows_control
def test_actual_new_protected_evidence_via_operator_confirmation(control_temp):
    operator = control_temp / "NetConsole-V2-Operator"
    operator.mkdir()
    _acl(operator)
    profile = operator / "catalog-control"
    profile.mkdir()
    _acl(profile)
    with pin_operator_private_windows_profile(profile) as parent:
        volume, identity = parent.volume_id, parent.file_id
    selection, enrollment, _ = _records(control_temp, volume, identity, "6"*32)
    _record(operator / "catalog-selection.json", **selection)
    _record(profile / "catalog-enrollment.json", **enrollment)
    seen = []
    with pytest.raises(PermissionError):
        prepare.prepare_fixed_syslog_evidence(operator, review=seen.append, confirm=lambda: False)
    child = profile / "syslog-evidence"
    assert not child.exists()
    created = prepare.prepare_fixed_syslog_evidence(operator, review=seen.append, confirm=lambda: True)
    with pin_operator_private_windows_profile(child) as readback, ExitStack() as held:
        assert created == (readback.volume_id, readback.file_id)
        assert readback.file_id != identity and list(child.iterdir()) == []
        proof = child / "fixture.proof"
        proof.touch(exist_ok=False)
        handle, _ = readback.api.open_checked(proof, held, directory=False, read_control=True, snapshot_reader=True)
        readback.acl.check(handle, protected=False)
    with pytest.raises(FileExistsError):
        prepare.prepare_fixed_syslog_evidence(operator, review=seen.append, confirm=lambda: True)
    assert proof.is_file()
    assert not (profile / prepare._REVISION_FILE).exists()
    assert not (profile / prepare.approval._FILENAME).exists()
    assert not (control_temp / "never-created-data").exists()
