"""Authenticated stop receipts for the typed Syslog adapter."""
from contextlib import ExitStack
import socket

from fastapi.testclient import TestClient
import pytest

from netconsole.application.rail_transit.v2_integer_syslog_desktop import (
    IntegerSyslogDesktopRuntime,
    TrustedIntegerSyslogDesktopApproval,
    syslog_listener_revision,
)
from netconsole.services.local_network_services.syslog_listener_config import SyslogListenerConfig
from test_v2_integer_syslog_desktop_adapter import _Durable, _wait_for
from test_v2_persistent_catalog import _HEADERS, _LAUNCH, _SITE, _open
from test_v2_persistent_catalog import enrolled as enrolled


@pytest.mark.parametrize("failure", ["DURABILITY_UNCONFIRMED", "PUBLICATION_FAILED"])
@pytest.mark.parametrize("recovery", ["no_restart", "resume", "no_cursor"])
def test_catalog_syslog_stop_distinguishes_released_socket_from_durable_completion(enrolled, monkeypatch, failure, recovery):
    class FailingStore(_Durable):
        fail = True

        def persist(self, envelope):
            if self.fail and failure == "DURABILITY_UNCONFIRMED":
                raise OSError("isolated Raw write failed")
            return super().persist(envelope)

        def project(self, envelope, receipt):
            if self.fail:
                raise OSError("isolated Facts publication failed")
            return super().project(envelope, receipt)

    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "desktop")
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    config = SyslogListenerConfig("127.0.0.1", port, False, True)
    durable = FailingStore()
    if recovery == "no_cursor":
        durable.next_sequence = None
    owner = IntegerSyslogDesktopRuntime(TrustedIntegerSyslogDesktopApproval(
        _SITE, 1, config, syslog_listener_revision(_SITE, config), durable,
    ))
    _, issue = enrolled
    params = {"site_id": str(_SITE), "launch_id": _LAUNCH}
    url = "/api/v2/integer/syslog"
    resources = ExitStack()
    shutdown_error = None
    try:
        app = resources.enter_context(_open(issue(), syslog_application_factory=lambda: owner))
        client = resources.enter_context(TestClient(app))
        assert client.post(url + "/reopen", params=params, headers=_HEADERS).status_code == 200
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
            udp.sendto(b"<13>desktop stop after persistence failure", ("127.0.0.1", port))
        _wait_for(lambda: owner.loss_snapshot.get("failure_code") == failure)
        before = client.get(url + "/status", params=params, headers=_HEADERS).json()
        assert before["resources_released"] is False
        for _ in range(2):
            stopped = client.post(url + "/stop", params=params, headers=_HEADERS)
            assert stopped.status_code == 503, stopped.text
            assert owner.shutdown_resources_released
            assert owner.loss_snapshot.get("failure_code") == failure
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
                probe.bind(("127.0.0.1", port))
        status = client.get(url + "/status", params=params, headers=_HEADERS).json()
        assert status["resources_released"] is True
        assert status["restart_available"] is (recovery != "no_cursor")
        assert status["previous_stop_failure"]["failure_code"] == failure
        assert status["tcp_address"] is status["udp_address"] is None
        aggregate = client.get("/api/v2/integer/unattended/status", params=params, headers=_HEADERS).json()
        assert aggregate["state"] == "OPEN" and not aggregate["terminal_for_launch"]
        assert aggregate["owners"]["syslog"]["drain"] == "FINALIZATION_FAILED"
        if recovery == "no_cursor":
            assert client.post(url + "/reopen", params=params, headers=_HEADERS).status_code == 503
            assert client.get(url + "/status", params=params, headers=_HEADERS).json() == status
        if recovery == "resume":
            durable.fail = False
            prior = tuple(durable.receipts)
            assert client.post(url + "/reopen", params={**params, "launch_id": "9" * 32}, headers=_HEADERS).status_code == 409
            reopened = client.post(url + "/reopen", params=params, headers=_HEADERS)
            assert reopened.status_code == 200, reopened.text
            assert reopened.json()["udp_address"] == {"host": "127.0.0.1", "port": port}
            assert reopened.json()["resources_released"] is False and not reopened.json()["restart_available"]
            assert reopened.json()["previous_stop_failure"] == status["previous_stop_failure"]
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
                udp.sendto(b"<13>desktop resumed after failure", ("127.0.0.1", port))
            _wait_for(lambda: len(durable.facts) == 1)
            assert tuple(durable.receipts[:-1]) == prior
            assert durable.receipts[-1].sequence == len(prior) + 1
            active = client.get("/api/v2/integer/unattended/status", params=params, headers=_HEADERS).json()
            assert active["owners"]["syslog"]["state"] == "RUNNING"
            assert active["owners"]["syslog"]["drain"] == "NOT_PROBED"
            assert client.post(url + "/stop", params=params, headers=_HEADERS).status_code == 200
    finally:
        # Do not overwrite a red endpoint assertion with the shutdown check.
        try:
            resources.close()
        except RuntimeError as exc:
            shutdown_error = str(exc)
    assert shutdown_error == (None if recovery == "resume" else "Syslog owner drain remains unconfirmed")
