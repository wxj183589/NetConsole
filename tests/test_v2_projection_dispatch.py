from dataclasses import replace
from threading import Event
from uuid import UUID

import pytest

from netconsole.core.v2_collection_engine import (
    Capture, CollectionEngine, CollectionIssue, CollectionMode, DispatchAdmission,
    DurableReceipt, Received, VerifiedReplay,
)
from netconsole.core.v2_identity_contract import CaptureFormat, ObservationKey, RawObject, StreamKey, TargetRole
from netconsole.core.v2_projection_dispatch import ProjectionDispatcher


STREAM = StreamKey(*(str(UUID(int=n)) for n in (1, 2, 3, 4)))


def make(n=1, payload=b"abc"):
    return Received(ObservationKey(STREAM, n), "interfaces", 1,
                    Capture(payload, CaptureFormat.CLI_RESPONSE_TEXT, TargetRole.PRIMARY), 123)


def receipt(r):
    return DurableReceipt(r.key, RawObject.from_bytes(STREAM.site_id, r.capture.payload))


def dispatcher(**options):
    return ProjectionDispatcher(**(dict(
        parser="interfaces", version="v1", capacity=1, max_bytes=1024,
        load=lambda ticket: make(ticket.observation.sequence), completed=lambda _: False,
        parse=lambda r: r.capture.payload.upper(), project=lambda *_: None,
        record_failure=lambda *_: None) | options))


def test_reject_wrong_receipt_identity_hash_size():
    worker = dispatcher(max_bytes=3)
    try:
        with pytest.raises(ValueError, match="observation"):
            worker.submit(make(), receipt(make(2)))
        with pytest.raises(ValueError, match="hash"):
            worker.submit(make(), receipt(make(payload=b"abd")))
        with pytest.raises(ValueError, match="limit"):
            worker.submit(make(payload=b"abcd"), receipt(make(payload=b"abcd")))
        assert worker.stats().outstanding == 0
    finally:
        assert worker.stop(2)


def test_saturated_inflight_no_wait_on_collection_stop_and_no_payload_in_ticket():
    entered, resume = Event(), Event()
    seen = []

    def load(ticket):
        assert not hasattr(ticket, "payload") and not hasattr(ticket, "capture")
        entered.set()
        assert resume.wait(2)
        return make()

    worker = dispatcher(load=load, project=lambda t, value: seen.append((t.work_key, value)))
    try:
        assert worker.submit(make(), receipt(make())) is DispatchAdmission.ACCEPTED
        assert entered.wait(2)
        assert worker.submit(make(), receipt(make())) is DispatchAdmission.ALREADY_ACTIVE
        with pytest.raises(ValueError, match="conflicting"):
            worker.submit(replace(make(), host_received_ns=124), receipt(make()))
        assert worker.submit(make(2), receipt(make(2))) is DispatchAdmission.SATURATED
        assert worker.stats().outstanding == 1
        assert not worker.stop()
        assert worker.submit(make(2), receipt(make(2))) is DispatchAdmission.STOPPED
    finally:
        resume.set()
        assert worker.stop(2)
    assert seen == [((make().key, "interfaces", "v1"), b"ABC")]
    assert worker.stats().outstanding == 0


@pytest.mark.parametrize(("point", "reason"), [
    ("changed_hash", "READ_FAILED"), ("changed_clock", "READ_FAILED"),
    ("parse", "PARSE_FAILED"), ("project", "PROJECT_FAILED"), ("ledger", "LEDGER_FAILED"),
])
def test_fault_after_durability_preserves_raw_and_never_marks_completed(point, reason):
    item = make()
    errors = []

    def fail(*_):
        raise OSError("not exposed")

    hooks = {"changed_hash": dict(load=lambda _: make(payload=b"xyz")),
             "changed_clock": dict(load=lambda _: replace(item, host_received_ns=0)),
             "parse": dict(parse=fail), "project": dict(project=fail), "ledger": dict(completed=fail)}
    worker = dispatcher(**hooks[point], record_failure=lambda t, why: errors.append((t, why)))
    assert worker.submit(item, receipt(item)) is DispatchAdmission.ACCEPTED
    assert worker.stop(2)
    assert [why for _, why in errors] == [reason]
    assert worker.stats().failures == 1 and worker.stats().projected == 0
    assert errors[0][0].raw == receipt(item).raw
    assert worker.stats().parsed == int(point == "project")


def test_recover_from_durable_receipts_and_versioned_markers_after_worker_replacement(tmp_path):
    # All persisted bytes and marker files are test-only. A single projector is
    # used here; actual projection adapters must atomically publish facts+marker.
    archive = tmp_path / "raw"
    archive.mkdir()
    results = tmp_path / "projection"
    results.mkdir()
    rows = {}
    for n in (1, 2):
        item = make(n)
        (archive / str(n)).write_bytes(item.capture.payload)
        rows[n] = receipt(item)

    def reload(n):
        return make(n, (archive / str(n)).read_bytes())

    def target(ticket):
        return results / (str(ticket.observation.sequence) + "-" + ticket.version)

    def commit(ticket, value):
        with target(ticket).open("xb") as output:
            output.write((ticket.raw.sha256 + ":").encode() + value)

    def exists(ticket):
        f = target(ticket)
        if not f.exists():
            return False
        if not f.read_bytes().startswith(ticket.raw.sha256.encode() + b":"):
            raise ValueError("immutable evidence conflicts")
        return True

    def run(version):
        worker = dispatcher(capacity=2, version=version, load=lambda t: reload(t.observation.sequence),
                            completed=exists, project=commit)
        outcome = CollectionEngine().execute(
            CollectionMode.OFFLINE_REPLAY, stream=STREAM, stop=Event(), timeout_s=2,
            replay=(VerifiedReplay(reload(n), rows[n]) for n in (1, 2)), dispatch=worker.submit)
        assert worker.stop(2)
        assert (outcome.persisted, outcome.dispatched, outcome.parsed, outcome.projected) == (2, 2, 0, 0)
        return worker.stats()

    assert run("v1").projected == 2
    assert run("v1").duplicates == 2
    assert run("v2").projected == 2
    assert sorted(f.name for f in results.iterdir()) == ["1-v1", "1-v2", "2-v1", "2-v2"]


def test_live_acquisition_keeps_persisting_when_notifications_not_admitted():
    args = dict(stream=STREAM, stop=Event(), selectors=("first", "second"), timeout_s=2,
                acquire=lambda *_: make().capture, persist=receipt)
    out = CollectionEngine().execute(CollectionMode.STANDARD, **args,
                                     dispatch=lambda *_: DispatchAdmission.SATURATED)
    assert (out.persisted, out.dispatched, out.deferred, out.parsed, out.projected) == (2, 0, 2, 0, 0)
    assert out.last_issue is CollectionIssue.ANALYSIS_DEFERRED
    with pytest.raises(ValueError, match="collect-only"):
        CollectionEngine().execute(CollectionMode.COLLECT_ONLY, **args, dispatch=lambda *_: None)
