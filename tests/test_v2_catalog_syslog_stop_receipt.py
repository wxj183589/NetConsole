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
def test_catalog_syslog_stop_distinguishes_released_socket_from_durable_completion(enrolled, monkeypatch, failure):
    class FailingStore(_Durable):
        def persist(self, envelope):
            if failure == "DURABILITY_UNCONFIRMED":
                raise OSError("isolated Raw write failed")
            return super().persist(envelope)

        def project(self, envelope, receipt):
            raise OSError("isolated Facts publication failed")

    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "desktop")
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    config = SyslogListenerConfig("127.0.0.1", port, False, True)
    owner = IntegerSyslogDesktopRuntime(TrustedIntegerSyslogDesktopApproval(
        _SITE, 1, config, syslog_listener_revision(_SITE, config), FailingStore(),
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
        for _ in range(2):
            stopped = client.post(url + "/stop", params=params, headers=_HEADERS)
            assert stopped.status_code == 503, stopped.text
            assert owner.shutdown_resources_released
            assert owner.loss_snapshot.get("failure_code") == failure
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
                probe.bind(("127.0.0.1", port))
    finally:
        # Do not overwrite a red endpoint assertion with the shutdown check.
        try:
            resources.close()
        except RuntimeError as exc:
            shutdown_error = str(exc)
    assert shutdown_error == "Syslog owner drain remains unconfirmed"
