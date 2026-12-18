"""F09 product replay/History integration with an actual worker and synthetic child bytes."""
import os
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory

import pytest
from fastapi.testclient import TestClient

from netconsole.application.rail_transit.v2_ground_wiring import GroundV2Wiring
from netconsole.application.rail_transit.v2_native_sender_handoff import export_witnessed_quick_ping_batch
from netconsole.application.rail_transit.v2_quick_ping_context import timed_quick_ping_output
from netconsole.backend.api.main import create_app
from netconsole.core.paths import PathResolver
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.site_identity import DEFAULT_SITE
from netconsole.core.v2_collection_engine import CollectionMode
from netconsole.core.v2_identity_contract import CaptureFormat, ObservationEnvelope, TargetRole
from netconsole.repositories import v2_shadow
from netconsole.repositories.v2_shadow import Domain, FactKind, Shadow
from netconsole.services.ground_unattended.history_v2_quick_ping import PARSER
from netconsole.services.ground_unattended import quick_ping as qp
from netconsole.storage.v2_collection_file_raw import FileReceiptSink
from test_v2_quick_ping_product import SITE, install_child, run_targets
from test_v2_sealed_transfer import sink as sender_workspace  # noqa: F401

_BASE = "/api/rail-transit/ground-unattended"
_QUERY = dict(projection="v2_quick_ping", data_type="quick_ping", expected_site_id=DEFAULT_SITE,
              page=1, page_size=32, sort_order="asc")
_REPLY = b'{"resp":{"host":"192.0.2.4","seq":0,"rtt":0.0,"size":0}}\r\n'
_TIMEOUT = b'{"timeout":{"host":"192.0.2.4","seq":7}}\n'


@pytest.fixture
def lanes(sender_workspace, monkeypatch, request):  # noqa: F811
    sender_root = sender_workspace.root
    timed = timed_quick_ping_output(site_alias=DEFAULT_SITE, site_uuid=SITE, capture_root=sender_root,
                                   mode=CollectionMode.COLLECT_ONLY)
    rows = []
    def record(scope, item, stamp, timeout):
        receipt = timed.persist_timed(scope, item, stamp, timeout)
        rows.append((scope, receipt.key))
        return receipt
    requested = getattr(request, "param", False)
    bad_end = requested is True
    record_count = requested if type(requested) is int else 3
    archives = []
    for role in ("PRIMARY", "BACKUP"):
        rows.clear()
        payload = (_REPLY + _TIMEOUT) * (record_count // 2)
        if record_count % 2:
            payload += b"bad:\xff\n" if bad_end else _REPLY
        with TemporaryDirectory(dir="/tmp") as private, monkeypatch.context() as m:
            children = install_child(m, Path(private), {"192.0.2.4": payload})
            service = qp.QuickPingService(site_id=DEFAULT_SITE, output_root=Path(private),
                                         v2_output=replace(timed, persist_timed=record))
            result = run_targets(service, [qp.QuickPingTarget("192.0.2.4", mr_id="MR-X", address_role=role)])
            assert len(children) == 1 and not result.recent_samples and result.state == "FAILED"
        sender = FileReceiptSink(sender_root, rows[0][1].stream)
        seal = sender.seal(first_sequence=1, confirmed_count=record_count)
        out = sender_root.parent / "v2-transfer" / (role + ".zip")
        out.parent.mkdir(mode=0o700, exist_ok=True)
        sent = export_witnessed_quick_ping_batch(sender, rows[0][0], out)
        assert [handoff.origin.observation for handoff in sent.handoffs] == [key for _, key in rows]
        archives.append((out, sent.archive_pin, seal, sent.handoffs))
    with TemporaryDirectory(dir=sender_root.parent.parent) as work:
        dest = Path(work)
        monkeypatch.setenv("NETCONSOLE_DATA_ROOT", str(dest / "active"))
        monkeypatch.setenv("NETCONSOLE_COLLECTION_MODE", "disabled")
        monkeypatch.setenv("NETCONSOLE_V2_REPOSITORY_ROOT", str(dest / "v2-shadow"))
        monkeypatch.setenv("NETCONSOLE_V2_SITE_UUID", SITE)
        for key in ("NETCONSOLE_ACTIVE_SITE_ID", "NETCONSOLE_SITE_DATA_MODE", "NETCONSOLE_V2_REPOSITORY_PROFILE"):
            monkeypatch.delenv(key, raising=False)
        shadow = Shadow(dest / "v2-shadow", SITE)
        shadow.create()
        enrollments = {}
        for out, pin, seal, handoffs in archives:
            staged = dest / "v2-transfer" / out.name
            staged.parent.mkdir(mode=0o700, exist_ok=True)
            copyfile(out, staged)
            staged.chmod(0o600)
            enrollments[out.stem] = (seal, dict(site_alias=DEFAULT_SITE, shadow=shadow, staged=staged,
                                              archive_pin=pin, handoffs=handoffs))
        yield dest, shadow, enrollments
        for out, pin, _, _ in archives:
            assert sha256(out.read_bytes()).hexdigest() == pin.archive_sha256


def _app(dest, enroll):
    wiring = GroundV2Wiring.for_received_quick_ping_batch(**enroll)
    assert wiring.ports(DEFAULT_SITE).collect_only is None
    return create_app(RuntimeMode.TEST, paths=PathResolver(data_root=dest / "active"), ground_v2_wiring=wiring)


def _start(client):
    return client.post(_BASE + "/start", json={"mode": "OFFLINE_REPLAY", "expected_site_id": DEFAULT_SITE})


def _count(shadow):
    with shadow._db(Domain.HISTORY) as db:
        return tuple(db.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in ("observation", "fact"))


def test_actual_api_batch_cold_repeat_and_role_separation(lanes, monkeypatch):
    dest, shadow, e = lanes
    monkeypatch.setattr(qp.QuickPingService, "start", lambda *_a, **_kw: pytest.fail("offline acquired data"))
    for role, other, ordinal in (("PRIMARY", "BACKUP", 1), ("BACKUP", "PRIMARY", 2)):
        seal, config = e[role]
        first_digest = None
        for attempt in range(2):
            with TestClient(_app(dest, config)) as client:
                query = _QUERY | {"mr_role": role}
                capabilities = client.get(_BASE + "/execution-modes").json()
                assert capabilities["v2_quick_ping_history_available"] and capabilities["v2_quick_ping_history_batch"]
                before = client.get(_BASE + "/history", params=query)
                assert before.status_code == (409 if not attempt else 200)
                action = _start(client)
                assert action.status_code == 202 and action.json()["accepted"], action.text
                progress = action.json()["progress"]
                assert [progress[key] for key in ("received", "persisted", "parsed", "projected")] == [
                    3, 3, 3, 0 if attempt else 3,
                ]
                reply = client.get(_BASE + "/history", params=query)
                assert reply.status_code == 200 and reply.headers["cache-control"] == "no-store", reply.text
                rows = reply.json()["items"]
                assert reply.json()["total"] == 3
                assert [r["status"] for r in rows] == ["REPLY", "TIMEOUT", "REPLY"]
                assert [r["details"]["rtt_ms"] for r in rows] == [0.0, None, 0.0]
                assert [r["details"]["fping_sequence"] for r in rows] == [0, 7, 0]
                assert all(r["details"]["device_state"] == "UNKNOWN" and r["mr_role"] == role for r in rows)
                assert len({r["record_id"] for r in rows}) == 3
                assert {r["details"]["source_id"] for r in rows} == {seal.stream.source_id}
                assert client.get(_BASE + "/history", params=query | {"mr_role": other}).status_code == 409
                page = client.get(_BASE + "/history", params=query | dict(page=2, page_size=1))
                assert page.json()["items"] == [rows[1]] and page.json()["has_more"]
                beyond = client.get(_BASE + "/history", params=query | dict(page=4, page_size=1))
                assert beyond.status_code == 200 and beyond.json()["items"] == []
                assert beyond.json()["total"] == 3 and not beyond.json()["has_more"]
                for extra, status in (
                    ({"page": 33}, 422), ({"page_size": 33}, 422), ({"cursor": "not-this-api"}, 422),
                    ({"include_total": False}, 422), ({"expected_site_id": "other-site"}, 409),
                    ({"run_id": e[other][1]["handoffs"][0].origin.scope.run_id}, 409),
                ):
                    assert client.get(_BASE + "/history", params=query | extra).status_code == status
                assert client.get(_BASE + "/history", params=query | dict(sort_order="desc")).json()["items"] == rows[::-1]
            assert _count(shadow) == (3 * ordinal, 3 * ordinal)
            disk = shadow.root / "v2-history.sqlite"
            digest = sha256(disk.read_bytes()).digest()
            if first_digest is None:
                first_digest = digest
            else:
                assert digest == first_digest


def test_bad_last_witness_and_mixed_pins_are_rejected_before_raw(lanes):
    dest, shadow, e = lanes
    _, config = e["PRIMARY"]
    handoffs = config["handoffs"]
    for wrong in (replace(handoffs[-1], witness=handoffs[-1].witness + b" "), e["BACKUP"][1]["handoffs"][-1]):
        with pytest.raises(ValueError):
            _app(dest, config | {"handoffs": (*handoffs[:-1], wrong)})
    assert not (dest / "v2-capture").exists() and _count(shadow) == (0, 0)


@pytest.mark.parametrize("lanes", [True], indirect=True)
def test_valid_raw_but_unparsed_last_record_does_not_publish_prefix(lanes):
    dest, shadow, e = lanes
    seal, config = e["PRIMARY"]
    with TestClient(_app(dest, config)) as client:
        outcome = _start(client)
        assert outcome.status_code == 202 and not outcome.json()["accepted"]
        assert outcome.json()["progress"]["projected"] == 0 and _count(shadow) == (0, 0)
        assert client.get(_BASE + "/history", params=_QUERY).status_code == 409
    assert FileReceiptSink(dest / "v2-capture", seal.stream).verify_seal() == seal


def test_product_read_and_replay_require_complete_received_evidence(lanes):
    dest, shadow, e = lanes
    seal, config = e["PRIMARY"]
    with TestClient(_app(dest, config)) as client:
        sink = FileReceiptSink(dest / "v2-capture", seal.stream)
        last = sink.stream_root / "3.json"
        saved = last.read_bytes()
        last.unlink()
        assert _start(client).status_code == 409 and _count(shadow) == (0, 0)
        last.write_bytes(saved)
        assert _start(client).json()["accepted"]
        before = sha256((shadow.root / "v2-history.sqlite").read_bytes()).digest()
        last.unlink()
        assert client.get(_BASE + "/history", params=_QUERY | {"page_size": 1}).status_code == 409
        assert _start(client).status_code == 409
        assert sha256((shadow.root / "v2-history.sqlite").read_bytes()).digest() == before


@pytest.mark.parametrize("cut_after_commit", [False, True])
def test_process_dies_around_history_commit_no_partial_fact(lanes, cut_after_commit):
    dest, shadow, e = lanes
    _, config = e["PRIMARY"]
    pid = os.fork()
    if pid == 0:
        original = v2_shadow._insert
        def interrupt(db, table, cols, row):
            result = original(db, table, cols, row)
            if not cut_after_commit and table == "fact" and row[3] == 2:
                os._exit(76)
            return result
        v2_shadow._insert = interrupt
        if cut_after_commit:
            persist = Shadow.publish_quick_ping_batch
            def exit_after_commit(self, rows, parser):
                persist(self, rows, parser)
                os._exit(76)
            Shadow.publish_quick_ping_batch = exit_after_commit
        try:
            with TestClient(_app(dest, config)) as client:
                _start(client)
        finally:
            os._exit(77)
    assert os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]) == 76
    # Recover via the authorized writer; no requirement that a readonly SQLite
    # connection can clear a hot rollback journal on every SQLite/platform build.
    with TestClient(_app(dest, config)) as client:
        assert client.get(_BASE + "/history", params=_QUERY).status_code == (200 if cut_after_commit else 409)
        done = _start(client)
        assert done.json()["progress"]["projected"] == (0 if cut_after_commit else 3)
        assert _count(shadow) == (3, 3)
        assert _start(client).json()["progress"]["projected"] == 0


def test_late_fact_collision_rolls_back_all_other_new_rows(lanes):
    dest, shadow, e = lanes
    _, config = e["PRIMARY"]
    last = config["handoffs"][-1]
    key = last.origin.observation
    env = ObservationEnvelope(key, last.origin.raw, CaptureFormat.PROCESS_OUTPUT_BYTES,
                              "ground.quick_ping.timed_native_output.v1", TargetRole.PRIMARY, last.witness_sha256)
    shadow.record(env)
    shadow.fact(key, FactKind.QUICK_PING_SAMPLE, key.stream.source_id, PARSER, {"wrong": True})
    before = sha256((shadow.root / "v2-history.sqlite").read_bytes()).digest()
    with TestClient(_app(dest, config)) as client:
        assert client.get(_BASE + "/history", params=_QUERY | {"page_size": 1}).status_code == 409
        action = _start(client)
        assert action.status_code == 202 and not action.json()["accepted"]
        assert action.json()["progress"]["projected"] == 0
    assert _count(shadow) == (1, 1)
    assert sha256((shadow.root / "v2-history.sqlite").read_bytes()).digest() == before
