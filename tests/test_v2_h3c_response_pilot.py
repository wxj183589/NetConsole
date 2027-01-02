from __future__ import annotations

import json
import os
import subprocess
import sys
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

from netconsole.core.v2_identity_contract import CaptureFormat, ReplayDisposition, StreamKey, TargetRole
from netconsole.services import v2_raw_response_store as raw_store
from netconsole.tools.v2_h3c_response_pilot import StepOutcome, run_h3c_response_pilot

pytestmark = pytest.mark.skipif(os.name != "posix", reason="POSIX TEST slice only")
STREAM = StreamKey(*(f"00000000-0000-4000-8000-{n:012x}" for n in range(1, 5)))
ROLE = TargetRole.PRIMARY
TEXT = "\r\n轨旁响应 N/A\x00 \r\n"


@pytest.fixture
def workspace():
    with TemporaryDirectory(prefix="netconsole-v2b-b03-", dir="/tmp") as path:
        yield Path(path)


def test_two_fake_responses_survive_third_failure_and_parse_exception(workspace):
    store = raw_store.TestRawResponseStore(workspace, stream=STREAM)
    calls = []

    def fake(command):
        calls.append(command)
        if len(calls) == 3:
            raise TimeoutError("mock third command")
        return TEXT

    parsed = []

    def parse(receipt):
        sequence = receipt.observation.key.sequence
        assert store.read(sequence) == receipt
        parsed.append(sequence)
        if sequence == 1:
            raise ValueError("injected parser failure")

    result = run_h3c_response_pilot(
        store, first_sequence=1, mock_execute=fake, parse=parse, role=ROLE
    )
    assert calls == [
        "display interface brief",
        "display transceiver diagnosis interface",
        "display lldp neighbor-information list",
    ]
    assert result == (
        StepOutcome(1, "interfaces", "DURABLE", "PARSE_FAILED"),
        StepOutcome(2, "optical", "PARSED"),
        StepOutcome(3, "lldp", "NOT_RECEIVED", "COMMAND_FAILED"),
    )
    assert parsed == [1, 2]
    first, second = store.read(1), store.read(2)
    assert first.observation.key != second.observation.key
    assert first.observation.raw == second.observation.raw
    assert first.observation.capture_format is CaptureFormat.CLI_RESPONSE_TEXT
    assert first.observation.raw.sha256 == sha256(TEXT.encode("utf-8")).hexdigest()
    assert first.response_bytes == TEXT.encode("utf-8")
    assert second.response_text == TEXT
    assert store.read(3) is None
    assert len(list(store.objects.glob("*.bin"))) == 1
    assert len(list(store.receipts.glob("*.json"))) == 2


def test_write_exception_does_not_ack_or_parse_orphan_raw_bytes(workspace, monkeypatch):
    store = raw_store.TestRawResponseStore(workspace, stream=STREAM)
    original = raw_store._publish
    receipt_calls = 0

    def fail_second_receipt(path, data):
        nonlocal receipt_calls
        if path.parent == store.receipts:
            receipt_calls += 1
            if receipt_calls == 2:
                raise OSError("simulated receipt write failure")
        original(path, data)

    responses = iter(["first", "second"])
    parsed = []
    monkeypatch.setattr(raw_store, "_publish", fail_second_receipt)
    result = run_h3c_response_pilot(
        store,
        first_sequence=4,
        mock_execute=lambda _: next(responses),
        parse=lambda response: parsed.append(response.observation.key.sequence),
        role=ROLE,
    )
    assert result == (
        StepOutcome(4, "interfaces", "PARSED"),
        StepOutcome(5, "optical", "RECEIVED", "DURABILITY_UNCONFIRMED"),
    )
    assert parsed == [4]
    assert store.read(5) is None
    assert len(list(store.objects.glob("*.bin"))) == 2
    monkeypatch.setattr(raw_store, "_publish", original)
    restarted = raw_store.TestRawResponseStore(workspace, stream=STREAM)
    assert restarted.commit(5, "optical", "second", role=ROLE)[1] is ReplayDisposition.NEW
    assert restarted.read(5).response_bytes == b"second"


@pytest.mark.parametrize("exit_stage", ["after_ack", "after_receipt_link"])
def test_process_exit_restarts_and_confirms_exact_replay(workspace, exit_stage):
    program = """
import os
import sys
from pathlib import Path
from netconsole.core.v2_identity_contract import StreamKey, TargetRole
from netconsole.services import v2_raw_response_store as raw
workspace, exit_stage, *ids = sys.argv[1:]
store = raw.TestRawResponseStore(Path(workspace), stream=StreamKey(*ids))
store.commit(1, "interfaces", "first", role=TargetRole.PRIMARY)
if exit_stage == "after_receipt_link":
    real_link = os.link
    def interrupted_link(source, target, **kwargs):
        real_link(source, target, **kwargs)
        if target.parent == store.receipts:
            os._exit(77)
    raw.os.link = interrupted_link
store.commit(2, "optical", "second", role=TargetRole.PRIMARY)
os._exit(77)
"""
    root = Path(__file__).resolve().parents[1]
    child = subprocess.run(
        [
            sys.executable, "-c", program, str(workspace), exit_stage,
            STREAM.site_id, STREAM.source_id, STREAM.session_id, STREAM.generation_id,
        ],
        env={**os.environ, "PYTHONPATH": str(root / "src")},
        check=False,
        capture_output=True,
        timeout=10,
    )
    assert child.returncode == 77, child.stderr.decode()
    store = raw_store.TestRawResponseStore(workspace, stream=STREAM)
    staged = list(store.receipts.glob(".*.tmp"))
    assert bool(staged) == (exit_stage == "after_receipt_link")
    for index, selector, text in [(1, "interfaces", "first"), (2, "optical", "second")]:
        observed = store.read(index)
        assert observed.response_bytes == text.encode()
        assert store.commit(index, selector, text, role=ROLE) == (
            observed, ReplayDisposition.IDENTICAL_REPLAY
        )
    assert not list(store.receipts.glob(".*.tmp"))
    assert len(list(store.receipts.glob("*.json"))) == 2


def test_changed_content_selector_or_role_conflicts_without_clobber(workspace):
    store = raw_store.TestRawResponseStore(workspace, stream=STREAM)
    first, disposition = store.commit(1, "interfaces", TEXT, role=ROLE)
    assert disposition is ReplayDisposition.NEW
    for selector, content, role in [
        ("interfaces", TEXT + "!", ROLE),
        ("optical", TEXT, ROLE),
        ("interfaces", TEXT, TargetRole.BACKUP),
    ]:
        with pytest.raises(raw_store.RawResponseConflict):
            store.commit(1, selector, content, role=role)
    assert store.read(1) == first
    assert len(list(store.objects.glob("*.bin"))) == 1


@pytest.mark.parametrize("corrupt", ["blob", "schema"])
def test_corruption_rejected_not_repaired_by_replay(workspace, corrupt):
    store = raw_store.TestRawResponseStore(workspace, stream=STREAM)
    store.commit(1, "interfaces", TEXT, role=ROLE)
    if corrupt == "blob":
        file = next(store.objects.glob("*.bin"))
        content = file.read_bytes()
        changed = b"x" + content[1:]
    else:
        file = next(store.receipts.glob("*.json"))
        content = json.loads(file.read_bytes())
        content["schema_version"] = 0
        changed = json.dumps(content).encode()
    file.write_bytes(changed)
    with pytest.raises(raw_store.RawResponseIntegrityError):
        store.read(1)
    with pytest.raises(raw_store.RawResponseIntegrityError):
        store.commit(1, "interfaces", TEXT, role=ROLE)
    assert file.read_bytes() == changed


def test_store_rejects_workspace_and_subdirectory_symlinks(workspace):
    actual = workspace / "actual"
    actual.mkdir(mode=0o700)
    link = workspace / "link"
    link.symlink_to(actual, target_is_directory=True)
    for path in (Path("."), Path("/tmp"), link):
        with pytest.raises(ValueError):
            raw_store.TestRawResponseStore(path, stream=STREAM)
    private = workspace / "TEST-v2b-raw"
    private.mkdir(mode=0o700)
    (private / "receipts").symlink_to(actual, target_is_directory=True)
    with pytest.raises(ValueError):
        raw_store.TestRawResponseStore(workspace, stream=STREAM)
    assert not list(actual.iterdir())


@pytest.mark.parametrize(("name", "value"), [
    ("NETCONSOLE_RUNTIME_MODE", "server"),
    ("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "1"),
])
def test_non_test_mode_or_production_flag_denied_without_writes(workspace, monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    with pytest.raises(PermissionError):
        raw_store.TestRawResponseStore(workspace, stream=STREAM)
    assert not list(workspace.iterdir())


def test_dataroot_overlap_and_runtime_change_rejected_at_each_operation(workspace, monkeypatch):
    store = raw_store.TestRawResponseStore(workspace, stream=STREAM)
    observed = store.commit(1, "interfaces", TEXT, role=ROLE)
    for configured in (workspace.parent, workspace, workspace / "business"):
        monkeypatch.setenv("NETCONSOLE_DATA_ROOT", str(configured))
        with pytest.raises(PermissionError):
            store.read(1)
        with pytest.raises(PermissionError):
            store.commit(2, "optical", TEXT, role=ROLE)
        with pytest.raises(PermissionError):
            raw_store.TestRawResponseStore(workspace, stream=STREAM)

    monkeypatch.delenv("NETCONSOLE_DATA_ROOT")
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "desktop")
    with pytest.raises(PermissionError):
        store.read(1)
    with pytest.raises(PermissionError):
        store.commit(2, "optical", TEXT, role=ROLE)
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "test")
    assert store.read(1) == observed[0]
    assert store.read(2) is None
