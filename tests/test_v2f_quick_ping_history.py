"""One simulated child output through the real Quick Ping worker and offline backend API."""
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory

import pytest
from fastapi.testclient import TestClient

from netconsole.application.rail_transit.v2_ground_wiring import GroundV2Wiring
from netconsole.application.rail_transit.v2_quick_ping_context import sender_quick_ping_handoff, timed_quick_ping_output
from netconsole.application.rail_transit.v2_quick_ping_history import PARSER
from netconsole.backend.api.main import create_app
from netconsole.core.paths import PathResolver
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.site_identity import DEFAULT_SITE
from netconsole.core.v2_collection_engine import CollectionMode
from netconsole.repositories.v2_shadow import Domain, FactKind, Shadow
from netconsole.services.ground_unattended import quick_ping as qp
from netconsole.storage.v2_collection_file_raw import FileReceiptSink
from netconsole.storage.v2_sealed_transfer import export_sealed_transfer
from test_v2_quick_ping_product import SITE, install_child, run_targets
from test_v2_sealed_transfer import sink as sender_workspace  # noqa: F401


@pytest.mark.parametrize(("role", "payload", "outcome"), [
    ("PRIMARY", b'{"resp":{"host":"192.0.2.4","seq":0,"rtt":0.0,"size":0}}\r\n', True),
    ("BACKUP", b'{"timeout":{"host":"192.0.2.4","seq":7}}\n', False),
    ("BACKUP", b'diagnostic\xff\n', None),
])
def test_receiver_product_history(sender_workspace, monkeypatch, role, payload, outcome):  # noqa: F811
    sender_root = sender_workspace.root
    timed = timed_quick_ping_output(site_alias=DEFAULT_SITE, site_uuid=SITE, capture_root=sender_root,
                                   mode=CollectionMode.COLLECT_ONLY)
    observations = []
    def record(scope, observation, stamp, timeout):
        receipt = timed.persist_timed(scope, observation, stamp, timeout)
        observations.append((scope, receipt, stamp, timeout))
        return receipt
    with TemporaryDirectory(dir="/tmp") as private:
        with monkeypatch.context() as m:
            children = install_child(m, Path(private), {"192.0.2.4": payload})
            svc = qp.QuickPingService(site_id=DEFAULT_SITE, output_root=Path(private),
                                      v2_output=replace(timed, persist_timed=record))
            run = run_targets(svc, [qp.QuickPingTarget("192.0.2.4", mr_id="MR-X", address_role=role)])
            assert not run.recent_samples and len(children) == 1
    [(scope, receipt, stamp, timeout)] = observations
    key = receipt.key
    sender = FileReceiptSink(sender_root, key.stream)
    seal = sender.seal(first_sequence=1, confirmed_count=1)
    handoff = sender_quick_ping_handoff(sender, key, scope)
    out = sender_root.parent / "v2-transfer" / "one.zip"
    out.parent.mkdir(mode=0o700)
    archive_pin = export_sealed_transfer(sender, out).pin
    with TemporaryDirectory(dir=sender_root.parent.parent) as work:
        dest = Path(work)
        staged = dest / "v2-transfer" / "one.zip"
        staged.parent.mkdir(mode=0o700)
        copyfile(out, staged)
        staged.chmod(0o600)
        monkeypatch.setenv("NETCONSOLE_DATA_ROOT", str(dest / "active"))
        monkeypatch.setenv("NETCONSOLE_COLLECTION_MODE", "disabled")
        monkeypatch.setenv("NETCONSOLE_V2_REPOSITORY_ROOT", str(dest / "v2-shadow"))
        monkeypatch.setenv("NETCONSOLE_V2_SITE_UUID", SITE)
        for k in ("NETCONSOLE_ACTIVE_SITE_ID", "NETCONSOLE_SITE_DATA_MODE", "NETCONSOLE_V2_REPOSITORY_PROFILE"):
            monkeypatch.delenv(k, raising=False)
        shadow = Shadow(dest / "v2-shadow", SITE)
        shadow.create()
        opts = dict(staged=staged, site_alias=DEFAULT_SITE, shadow=shadow, archive_pin=archive_pin,
                    origin=handoff.origin, witness=handoff.witness, expected_witness_sha256=handoff.witness_sha256)
        for change in (dict(witness=handoff.witness + b" "), dict(site_alias="other"),
                       dict(archive_pin=replace(archive_pin, archive_sha256="0"*64))):
            with pytest.raises(ValueError):
                GroundV2Wiring.for_received_quick_ping(**(opts | change))
        assert not (dest / "v2-capture").exists()
        fact_at = (key, FactKind.QUICK_PING_SAMPLE, key.stream.source_id, PARSER)
        history_digest = None
        for turn in range(2):
            # Cold application construction—no in-process duplicate ledger.
            wiring = GroundV2Wiring.for_received_quick_ping(**opts)
            assert wiring.ports(DEFAULT_SITE).collect_only is None
            app = create_app(RuntimeMode.TEST, paths=PathResolver(data_root=dest / "active"), ground_v2_wiring=wiring)
            with TestClient(app) as client:
                url = "/api/rail-transit/ground-unattended/history"
                query = dict(projection="v2_quick_ping", data_type="quick_ping", expected_site_id=DEFAULT_SITE,
                             page=1, page_size=1)
                capabilities = client.get("/api/rail-transit/ground-unattended/execution-modes").json()
                assert capabilities["v2_quick_ping_history_available"] and "v2_syslog_history_available" not in capabilities
                legacy = client.get(url, params={"data_type": "quick_ping"})
                assert legacy.status_code == 200 and legacy.content == client.get(
                    url, params={"projection": "legacy", "data_type": "quick_ping"},
                ).content
                if turn == 0:
                    assert client.get(url, params=query).status_code == 409  # GET never projects
                if turn == 0 and outcome is not None:
                    with monkeypatch.context() as fail:
                        def interrupted(*args, **kwargs):
                            raise OSError("simulated History write interruption")
                        fail.setattr(Shadow, "fact", interrupted)
                        fault = client.post("/api/rail-transit/ground-unattended/start",
                                            json={"mode": "OFFLINE_REPLAY", "expected_site_id": DEFAULT_SITE})
                        assert fault.status_code == 202 and fault.json()["progress"]["projected"] == 0
                        assert not fault.json()["accepted"] and shadow.find_fact(*fact_at) is None
                        assert shadow.locate(key)[0] == sha256(payload).hexdigest()
                action = client.post("/api/rail-transit/ground-unattended/start",
                                     json={"mode": "OFFLINE_REPLAY", "expected_site_id": DEFAULT_SITE})
                assert action.status_code == 202, action.text
                resp = action.json()
                assert resp["progress"]["projected"] == (turn == 0 and outcome is not None)
                assert resp["accepted"] is (outcome is not None), action.text
                _check_history_read(client, url, query, outcome, key, scope, stamp, handoff, shadow, monkeypatch, dest)
                assert legacy.content == client.get(url, params={"data_type": "quick_ping"}).content
            assert shadow.locate(key)[:2] == (receipt.raw.sha256, len(payload))
            fact = shadow.find_fact(*fact_at)
            if outcome is None:
                assert fact is None
            else:
                assert fact == dict(host_read_time=stamp, target=scope.target_ip, fping_sequence=0 if outcome else 7,
                                    ok=outcome, rtt_ms=0.0 if outcome else None, timeout_ms=timeout,
                                    size=0 if outcome else None, error="" if outcome else "timeout",
                                    backend="fping_v5_json", raw_type="resp" if outcome else "timeout",
                                    mr_id=scope.mr_id, address_role=role, device_time=None,
                                    raw_sha256=receipt.raw.sha256, capture_witness_sha256=handoff.witness_sha256)
            with shadow._db(Domain.HISTORY) as audit:
                assert audit.execute("SELECT count(*) FROM observation").fetchone() == (1,)
                assert audit.execute("SELECT count(*) FROM fact").fetchone() == (int(outcome is not None),)
            # Closed History byte digest must be identical on a cold duplicate replay.
            current_digest = sha256((shadow.root / "v2-history.sqlite").read_bytes()).hexdigest()
            if turn:
                assert current_digest == history_digest
            history_digest = current_digest
            assert shadow.rebuild_current() == 0 and shadow.current(*fact_at) is None
        receiver = FileReceiptSink(dest / "v2-capture", key.stream)
        assert sha256(staged.read_bytes()).hexdigest() == sha256(out.read_bytes()).hexdigest() == archive_pin.archive_sha256
        assert receiver.verify_seal() == seal
        assert receiver.inspect_receipt(key, max_bytes=len(payload)).received.capture.payload == payload


def _check_history_read(client, url, query, outcome, key, scope, stamp, handoff, shadow, monkeypatch, dest):
    history = shadow.root / "v2-history.sqlite"
    before = sha256(history.read_bytes()).digest()
    with monkeypatch.context() as m:
        # All explicit-source paths must fail closed rather than consulting the legacy reader.
        from netconsole.services.ground_unattended.application_service import GroundUnattendedApplicationService
        m.setattr(GroundUnattendedApplicationService, "history", lambda *a, **kw: pytest.fail("legacy fallback"))
        for extra, code in ((dict(expected_site_id="other"), 409), (dict(expected_site_id=""), 422),
                            (dict(data_type="syslog_parsed"), 422), (dict(cursor="legacy"), 422),
                            (dict(target_ip="192.0.2.4"), 422), (dict(projection="v2_syslog"), 409)):
            assert client.get(url, params=query | extra).status_code == code
        reply = client.get(url, params=query)
        assert reply.headers["cache-control"] == "no-store"
        if outcome is None:
            assert reply.status_code == 409
        else:
            assert reply.status_code == 200, reply.text
            [row] = reply.json()["items"]
            stream = key.stream
            assert row["record_id"] == f"v2_quick_ping:{stream.site_id}:{stream.source_id}:{stream.session_id}:{stream.generation_id}:{key.sequence}"
            assert (row["ts"], row["mr_id"], row["mr_role"], row["train_id"]) == (stamp, scope.mr_id, scope.address_role, "")
            assert row["status"] == ("REPLY" if outcome else "TIMEOUT")
            d = row["details"]
            assert (d["device_state"], d["gap_state"], d["device_time"]) == ("UNKNOWN", "UNASSESSED", None)
            assert (d["raw_sha256"], d["capture_witness_sha256"]) == (handoff.origin.raw.sha256, handoff.witness_sha256)
            assert (d["ok"], d["rtt_ms"], d["fping_sequence"]) == (outcome, 0.0 if outcome else None, 0 if outcome else 7)
            with m.context() as f:
                f.setattr(FileReceiptSink, "inspect_receipt", lambda *a, **kw: pytest.fail("cross-scope raw read"))
                for field, val in (("run_id", "unknown"), ("mr_id", "different"), ("mr_role", "BACKUP" if outcome else "PRIMARY")):
                    assert client.get(url, params=query | {field: val}).status_code == 409
            exact = query | dict(run_id=scope.run_id, mr_role=scope.address_role, mr_id=scope.mr_id)
            assert client.get(url, params=exact).content == reply.content
            with m.context() as f:
                original = shadow.find_fact(key, FactKind.QUICK_PING_SAMPLE, stream.source_id, PARSER)
                f.setattr(Shadow, "find_fact", lambda *a: original | {"rtt_ms": 9999})
                assert client.get(url, params=query).status_code == 409
            # Only synthetic receiver bytes are changed, and restored before cold-restart verification.
            seal_file = FileReceiptSink(dest / "v2-capture", stream).stream_root / "generation.seal"
            saved = seal_file.read_bytes()
            try:
                seal_file.write_bytes(b"invalid")
                assert client.get(url, params=query).status_code == 409
            finally:
                seal_file.write_bytes(saved)
        assert sha256(history.read_bytes()).digest() == before
