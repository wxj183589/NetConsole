import os
import tempfile
from pathlib import Path
from uuid import UUID

import pytest

from netconsole.core.v2_identity_contract import BatchKey, ObservationKey, StreamKey, TargetRole
from netconsole.repositories.v2_shadow import FactKind, Shadow
from netconsole.services.v2_raw_response_store import COMMANDS, TestRawResponseStore
from netconsole.storage.v2_batch_journal import Step, TestBatchJournal
from netconsole.tools.v2_h3c_response_pilot import run_h3c_response_pilot
from netconsole.tools.v2_h3c_shadow_replay import manifest_sha256, replay_h3c_shadow

pytestmark = pytest.mark.skipif(os.name != "posix", reason="POSIX TEST shadow pilot")


def uid(i):
    return str(UUID(int=i))


@pytest.fixture
def lane(tmp_path, monkeypatch):
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "test")
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    monkeypatch.setenv("NETCONSOLE_DATA_ROOT", str(tmp_path / "active-test"))
    stream = StreamKey(uid(1), uid(2), uid(3), uid(4))
    shadow = Shadow(tmp_path / "v2-shadow", stream.site_id)
    shadow.create()
    journal = TestBatchJournal(tmp_path / "v2-b04-journal", stream.site_id)
    outputs = {
        COMMANDS[0][1]: "Brief information on interfaces in bridge mode:\r\nGE1/0/1 UP 1G F A 1 TEST\r\n",
        COMMANDS[1][1]: "GigabitEthernet1/0/1 transceiver diagnostic information:\r\nRX Power: -3.2 dBm\r\n",
    }

    def fake(cmd):
        if cmd not in outputs:
            raise TimeoutError("test third command")
        return outputs[cmd]

    with tempfile.TemporaryDirectory(prefix="nc-v2-shadow-", dir="/tmp") as td:
        store = TestRawResponseStore(Path(td).resolve(), stream=stream)
        result = run_h3c_response_pilot(store, first_sequence=1, mock_execute=fake,
                                       parse=lambda _r: None, role=TargetRole.PRIMARY)
        assert result[2].state == "NOT_RECEIVED"
        a, b = store.read(1), store.read(2)
        assert a is not None and b is not None and store.read(3) is None
        assert (a.response_text, b.response_text) == tuple(outputs.values())
        yield store, shadow, journal, BatchKey(stream, 1, 2), manifest_sha256([a, b])


def test_first_two_responses_replay_and_failed_third_is_not_synthesized(lane, monkeypatch):
    store, shadow, journal, batch, digest = lane
    rebuild = Shadow.rebuild_current
    with monkeypatch.context() as m:
        def stop(_self):
            raise OSError("simulated interrupted dynamic domain")
        m.setattr(Shadow, "rebuild_current", stop)
        with pytest.raises(OSError, match="interrupted"):
            replay_h3c_shadow(store, shadow, journal, batch, subject=uid(6), expected_manifest_sha256=digest)
    assert shadow.locate(ObservationKey(batch.stream, 1)) is not None
    assert shadow.locate(ObservationKey(batch.stream, 3)) is None
    assert shadow.receipt(batch, "projected") is None
    assert Shadow.rebuild_current is rebuild
    reopened = TestRawResponseStore(store.root.parent, stream=batch.stream)
    state = replay_h3c_shadow(reopened, Shadow(shadow.root, shadow.site),
                             TestBatchJournal(journal.root, journal.site_id), batch,
                             subject=uid(6), expected_manifest_sha256=digest)
    assert state.finalized
    assert state.completed_steps == (Step.HISTORY, Step.DYNAMIC, Step.TASKS)
    assert shadow.receipt(batch, "projected") == (digest,)
    assert shadow.find_fact(ObservationKey(batch.stream, 2), FactKind.OPTICAL, uid(6),
                            "shadow.h3c-pilot.v1") == {"row_count": 1, "selector": "optical"}
    before = {p: p.read_bytes() for p in shadow.root.iterdir() if p.is_file()}
    assert replay_h3c_shadow(reopened, shadow, journal, batch,
                             subject=uid(6), expected_manifest_sha256=digest) == state
    assert before == {p: p.read_bytes() for p in shadow.root.iterdir() if p.is_file()}


def test_wrong_pin_and_missing_receipt_do_not_start_shadow_migration(lane):
    store, shadow, journal, batch, digest = lane
    with pytest.raises(ValueError, match="manifest mismatch"):
        replay_h3c_shadow(store, shadow, journal, batch, subject=uid(6), expected_manifest_sha256="f" * 64)
    with pytest.raises(ValueError, match="not durably recorded"):
        replay_h3c_shadow(store, shadow, journal, BatchKey(batch.stream, 1, 3),
                          subject=uid(6), expected_manifest_sha256=digest)
    assert shadow.locate(ObservationKey(batch.stream, 1)) is None
    assert not journal.root.exists()
