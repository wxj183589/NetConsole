import socket

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tests.support.isolated_http_network import guard_isolated_http_network


def test_in_process_http_works_but_direct_app_network_is_still_denied(monkeypatch):
    guard_isolated_http_network(monkeypatch, "application network is disabled")
    app = FastAPI()

    @app.get("/fixture")
    async def endpoint():
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            for operation in (sock.bind, sock.connect, sock.connect_ex):
                with pytest.raises(pytest.fail.Exception, match="network is disabled"):
                    operation(("127.0.0.1", 0))
        with pytest.raises(pytest.fail.Exception, match="network is disabled"):
            socket.getaddrinfo("localhost", 0)
        return {"guarded": True}

    response = TestClient(app).get("/fixture")
    assert response.status_code == 200
    assert response.json() == {"guarded": True}
