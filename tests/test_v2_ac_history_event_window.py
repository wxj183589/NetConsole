"""History event request errors must not masquerade as unavailable Raw evidence."""
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from netconsole.backend import v2_persistent_fit_ap_resources as routes
from netconsole.backend.desktop_session import DESKTOP_SESSION_HEADER, DesktopSessionMiddleware


@pytest.fixture
def history_client(monkeypatch):
    calls = []

    def unavailable(*args, **kwargs):
        calls.append(kwargs)
        raise ValueError("retained Raw evidence differs")

    monkeypatch.setattr(routes, "read_fit_ap_resource_snapshot_event_page", unavailable)
    app = FastAPI()
    token, launch = "a" * 32, "b" * 32
    app.add_middleware(DesktopSessionMiddleware, token=token)
    routes.install_persistent_fit_ap_resources_route(app, SimpleNamespace(site_id=1, active=lambda: True), launch)
    params = {"site_id": "1", "requested_launch_id": launch, "ac_id": "2", "address_id": "3",
              "from_ns": "100", "before_ns": "200"}
    with TestClient(app) as client:
        yield client, params, {DESKTOP_SESSION_HEADER: token}, calls


@pytest.mark.parametrize("changes", [
    {"from_ns": "200"},
    {"before_ns": "99"},
    {"from_ns": "0", "before_ns": str(31 * 86400 * 10**9 + 1)},
    {"from_ns": "01"},
    {"before_ns": str(1 << 63)},
    {"after_ns": "99", "after_task_id": "4"},
    {"after_ns": "200", "after_task_id": "4"},
])
def test_invalid_event_window_is_400_before_history_read(history_client, changes):
    client, params, headers, calls = history_client
    response = client.get("/api/v2/integer/catalog/ac-fit-ap-resources/history-events",
                          params=params | changes, headers=headers)
    assert response.status_code == 400, response.text
    assert response.headers["cache-control"] == "no-store"
    assert calls == []


def test_valid_event_window_still_reports_unavailable_evidence_as_503(history_client):
    client, params, headers, calls = history_client
    response = client.get("/api/v2/integer/catalog/ac-fit-ap-resources/history-events",
                          params=params, headers=headers)
    assert response.status_code == 503
    assert response.headers["cache-control"] == "no-store"
    assert len(calls) == 1
