"""Read-only dual-source preflight through the actual TEST Ground backend."""
import os
from hashlib import sha256

import pytest
from fastapi.testclient import TestClient

from netconsole.core.site_identity import DEFAULT_SITE
from netconsole.core.v2_identity_contract import CaptureFormat, ObservationEnvelope, TargetRole
from netconsole.storage.v2_collection_file_raw import FileReceiptSink
from test_v2_quick_ping_product import SITE
from test_v2_sealed_transfer import sink as sender_workspace  # noqa: F401
from test_v2f_ground_dual_replay import _app, _BASE, _count, _start, dual  # noqa: F401
from test_v2f_quick_ping_batch_history import _QUERY, lanes  # noqa: F401

_URL = _BASE + "/execution-replay-preflight"


def _inspect(client, source, **query):
    return client.get(_URL, params={"expected_site_id": DEFAULT_SITE, "source": source} | query)


def _assert_http_evidence(res, source, state, n, *, issue=None):
    assert res.status_code == 200 and res.headers["cache-control"] == "no-store", res.text
    result = res.json()
    assert (result["site_id"], result["source"], result["state"], result.get("issue")) == (
        DEFAULT_SITE, source, state, issue,
    )
    assert result["expected_observations"] == n
    assert result["verified_observations"] == (0 if issue == "RAW_UNVERIFIED" else n)
    assert result["verified_facts"] == (n if state == "PUBLISHED" else 0)
    assert set(result) <= {"site_id", "source", "state", "source_run_id", "expected_observations",
                           "verified_observations", "verified_facts", "issue"}


def _digest(root):
    files = [p for folder in ("v2-capture", "v2-shadow", "v2-transfer") for p in (root / folder).rglob("*") if p.is_file()]
    return {str(p.relative_to(root)): sha256(p.read_bytes()).hexdigest() for p in files}


def test_preflight_is_on_demand_and_leaves_raw_and_sqlite_untouched(dual, monkeypatch):  # noqa: F811
    dest, shadow, _, config = dual
    with TestClient(_app(dest, config)) as c:
        before = _digest(dest)
        with monkeypatch.context() as m:
            m.setattr(FileReceiptSink, "inspect_receipt", lambda *a, **kw: pytest.fail("implicit raw scan"))
            assert c.get(_BASE + "/execution-modes").json()["v2_replay_preflight_available"]
            wrong = _inspect(c, "syslog", expected_site_id="other")
            assert wrong.status_code == 409 and wrong.headers["cache-control"] == "no-store"
            assert c.get(_URL, params={"source": "syslog"}).status_code == 422
            assert _inspect(c, "unknown").status_code == 422
            assert _inspect(c, "syslog", path="/some/other/file").status_code == 422
            duplicate = c.get(_URL, params=[("source", "syslog"), ("source", "quick_ping"),
                                           ("expected_site_id", DEFAULT_SITE)])
            assert duplicate.status_code == 422
        ping = _inspect(c, "quick_ping")
        syslog = _inspect(c, "syslog")
        _assert_http_evidence(ping, "quick_ping", "NEEDS_REPLAY", 3)
        _assert_http_evidence(syslog, "syslog", "NEEDS_REPLAY", 1)
        assert ping.json()["source_run_id"] == config["ping_handoffs"][0].origin.scope.run_id
        assert syslog.json()["source_run_id"] == config["syslog_origin"].scope.run_id
        assert _digest(dest) == before and _count(shadow) == (0, 0)
        assert _start(c, "quick_ping").json()["progress"]["projected"] == 3
        _assert_http_evidence(_inspect(c, "quick_ping"), "quick_ping", "PUBLISHED", 3)
        _assert_http_evidence(_inspect(c, "syslog"), "syslog", "NEEDS_REPLAY", 1)
        assert _start(c, "syslog").json()["progress"]["projected"] == 1
        closed = _digest(dest)
        for turn in range(2):
            _assert_http_evidence(_inspect(c, "quick_ping"), "quick_ping", "PUBLISHED", 3)
            _assert_http_evidence(_inspect(c, "syslog"), "syslog", "PUBLISHED", 1)
        assert _digest(dest) == closed and _count(shadow) == (4, 4)
        with monkeypatch.context() as m:
            m.setenv("NETCONSOLE_DATA_ROOT", str(dest / "different-active-run"))
            assert not c.get(_BASE + "/execution-modes").json().get("v2_replay_preflight_available")
            assert _inspect(c, "syslog").status_code == _inspect(c, "quick_ping").status_code == 409


@pytest.mark.parametrize("broken", ["syslog", "quick_ping"])
def test_verified_other_source_keeps_its_state_after_bad_raw(dual, broken):  # noqa: F811
    dest, shadow, _, config = dual
    good = "quick_ping" if broken == "syslog" else "syslog"
    with TestClient(_app(dest, config)) as c:
        assert _start(c, good).json()["accepted"]
        key = config["syslog_archive_pin"].stream if broken == "syslog" else config["ping_archive_pin"].stream
        receiver = FileReceiptSink(dest / "v2-capture", key)
        (receiver.stream_root / "generation.seal").write_bytes(b"synthetic bad seal")
        before = _digest(dest)
        _assert_http_evidence(_inspect(c, broken), broken, "BLOCKED", 1 if broken == "syslog" else 3,
                              issue="RAW_UNVERIFIED")
        _assert_http_evidence(_inspect(c, good), good, "PUBLISHED", 3 if good == "quick_ping" else 1)
        assert _digest(dest) == before


@pytest.mark.parametrize("lanes", [True], indirect=True)
def test_valid_raw_with_unsupported_record_is_not_pending_or_published(dual):  # noqa: F811
    dest, shadow, _, config = dual
    with TestClient(_app(dest, config)) as c:
        before = _digest(dest)
        _assert_http_evidence(_inspect(c, "quick_ping"), "quick_ping", "BLOCKED", 3, issue="PARSER_REJECTED")
        _assert_http_evidence(_inspect(c, "syslog"), "syslog", "NEEDS_REPLAY", 1)
        assert _digest(dest) == before and _count(shadow) == (0, 0)


def test_catalog_only_batch_is_conflict_but_unpublished_syslog_can_retry(dual, monkeypatch):  # noqa: F811
    dest, shadow, _, config = dual
    with TestClient(_app(dest, config)) as c:
        last = config["ping_handoffs"][-1]
        shadow.record(ObservationEnvelope(last.origin.observation, last.origin.raw, CaptureFormat.PROCESS_OUTPUT_BYTES,
                                         "ground.quick_ping.timed_native_output.v1", TargetRole.PRIMARY,
                                         last.witness_sha256))
        with monkeypatch.context() as m:
            def interrupted(*args, **kwargs):
                raise OSError("simulated projection write interruption")
            m.setattr(type(shadow), "fact", interrupted)
            assert _start(c, "syslog").json()["progress"]["projected"] == 0
        before = _digest(dest)
        _assert_http_evidence(_inspect(c, "quick_ping"), "quick_ping", "BLOCKED", 3, issue="HISTORY_UNVERIFIED")
        _assert_http_evidence(_inspect(c, "syslog"), "syslog", "NEEDS_REPLAY", 1)
        assert _digest(dest) == before and _count(shadow) == (2, 0)
        assert _start(c, "syslog").json()["progress"]["projected"] == 1
        _assert_http_evidence(_inspect(c, "syslog"), "syslog", "PUBLISHED", 1)


def test_api_without_dual_registration_cannot_use_preflight(dual):  # noqa: F811
    from netconsole.application.rail_transit.v2_ground_wiring import GroundV2Wiring
    from netconsole.backend.api.main import create_app
    from netconsole.core.paths import PathResolver
    from netconsole.core.runtime_mode import RuntimeMode

    dest, shadow, _, config = dual
    wiring = GroundV2Wiring.for_received_syslog(
        site_alias=DEFAULT_SITE, shadow=shadow, staged=config["syslog_staged"],
        archive_pin=config["syslog_archive_pin"], origin=config["syslog_origin"],
    )
    assert wiring.authority_site == SITE
    app = create_app(RuntimeMode.TEST, paths=PathResolver(data_root=dest / "active"), ground_v2_wiring=wiring)
    with TestClient(app) as c:
        assert not c.get(_BASE + "/execution-modes").json().get("v2_replay_preflight_available")
        assert _inspect(c, "syslog").status_code == 409
        assert _count(shadow) == (0, 0)


@pytest.mark.parametrize("lanes", [32], indirect=True)
def test_bounded_product_workflow_at_32_plus_1_reopens_with_no_hidden_state(dual, record_property):  # noqa: F811
    dest, shadow, _, config = dual
    with TestClient(_app(dest, config)) as c:
        _assert_http_evidence(_inspect(c, "quick_ping"), "quick_ping", "NEEDS_REPLAY", 32)
        _assert_http_evidence(_inspect(c, "syslog"), "syslog", "NEEDS_REPLAY", 1)
        syslog_first = _start(c, "syslog").json()["progress"]["projected"]
        ping_first = _start(c, "quick_ping").json()["progress"]["projected"]
        assert (ping_first, syslog_first) == (32, 1)
        result = c.get(_BASE + "/history", params=_QUERY)
        assert result.status_code == 200
        rows = result.json()["items"]
        assert len(rows) == 32 and len({row["record_id"] for row in rows}) == 32
        assert [[row["status"], row["details"]["rtt_ms"]] for row in rows] == [["REPLY", 0.0], ["TIMEOUT", None]] * 16
    before = _digest(dest)
    pid = os.fork()
    if pid == 0:
        try:
            with TestClient(_app(dest, config)) as reopened:
                _assert_http_evidence(_inspect(reopened, "quick_ping"), "quick_ping", "PUBLISHED", 32)
                _assert_http_evidence(_inspect(reopened, "syslog"), "syslog", "PUBLISHED", 1)
                assert _start(reopened, "syslog").json()["progress"]["projected"] == 0
                assert _start(reopened, "quick_ping").json()["progress"]["projected"] == 0
                assert _count(shadow) == (33, 33) and _digest(dest) == before
        except BaseException:
            os._exit(68)
        os._exit(0)
    result = os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1])
    assert result == 0 and _count(shadow) == (33, 33) and _digest(dest) == before
    record_property("environment", "isolated TEST; fully synthetic")
    record_property("syslog_capture_transport", config["syslog_origin"].scope.transport)
    record_property("syslog_peer_receive_sequence", config["syslog_origin"].scope.peer_receive_sequence)
    record_property("quick_ping_initial_post_projected", ping_first)
    record_property("syslog_initial_post_projected", syslog_first)
    record_property("quick_ping_reply_zero_rtt", len([row for row in rows if row["details"]["rtt_ms"] == 0]))
    record_property("quick_ping_timeout_null_rtt", len([row for row in rows if row["details"]["rtt_ms"] is None]))
    record_property("quick_ping_archive_sha256", config["ping_archive_pin"].archive_sha256)
    record_property("syslog_archive_sha256", config["syslog_archive_pin"].archive_sha256)
    record_property("separate_pid_reopen_zero_additions_and_evidence_unchanged", result == 0)
