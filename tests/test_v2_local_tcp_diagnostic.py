"""Real localhost only; deterministic simulated pending transport for cancel."""
import errno
import socket
from threading import Event,Thread

from fastapi.testclient import TestClient
from netconsole.backend import v2_persistent_catalog as catalog
from netconsole.backend import v2_local_tcp_diagnostic as diagnostic
from test_v2_runtime_metadata_write import admitted  # noqa:F401


def test_native_tcp_diagnostic_local_listener_exact_scope_and_drain(admitted,monkeypatch):
    owner=admitted.owner
    headers={"x-netconsole-session":"a"*32}
    prefix="/api/v2/integer/local-diagnostic/tcp"
    scope={"site_id":"8","requested_launch_id":owner.launch_id}
    token="1"*32
    before={p:p.read_bytes() for p in admitted.site.directory.glob("*.sqlite3")}
    with catalog.open_v2_persistent_catalog(owner.enrollment,session_token="a"*32,launch_id=owner.launch_id,
        runtime_admission=owner,live_static_enrollment=owner.live_static_enrollment) as app,TestClient(app) as client:
        with socket.socket() as listener:
            listener.bind(("127.0.0.1",0))
            port=listener.getsockname()[1]
            listener.listen()
            values={"request_token":token,"target":"127.0.0.1","port":port,"timeout_ms":1000}
            assert client.post(prefix,params=scope,json=values).status_code==401
            result=client.post(prefix,params=scope,headers=headers,json=values)
            assert result.status_code==200,result.text
            assert result.json()["result"]["status"]=="open"
            connection,_=listener.accept()
            with connection:
                assert connection.recv(1)==b""  # no application payload
        # Winsock may report loopback refusal after more than one second.
        refused = client.post(prefix, params=scope, headers=headers,
                              json=values | {"request_token": "2" * 32, "timeout_ms": 5000})
        assert refused.json()["result"]["status"] == "closed"
        for invalid in ("example.com","127.0.0.1/24","0.0.0.0","224.0.0.1","255.255.255.255","::1"):
            assert client.post(prefix,params=scope,headers=headers,json=values|{"target":invalid}).status_code==422
        assert client.post(prefix,params=scope|{"requested_launch_id":"b"*32},headers=headers,json=values).status_code==409

        # A deterministic pending socket permits real HTTP stop, exact token
        # isolation and native close proof without contacting any other host.
        entered,closing,closed=Event(),Event(),Event()
        allow_close=Event()
        allow_close.set()
        dials=[]
        actual_socket=socket.socket
        class Pending:
            def __init__(self): self.owned=actual_socket()
            def setblocking(self,value): self.owned.setblocking(value)
            def connect_ex(self,target):
                assert target==("127.0.0.1",port)
                dials.append(target)
                entered.set()
                return errno.EINPROGRESS
            def close(self):
                closing.set()
                allow_close.wait()
                self.owned.close()
                closed.set()
        class SocketFacade:
            AF_INET=socket.AF_INET;SOCK_STREAM=socket.SOCK_STREAM;SOL_SOCKET=socket.SOL_SOCKET;SO_ERROR=socket.SO_ERROR
            @staticmethod
            def socket(*_a):return Pending()
        monkeypatch.setattr(diagnostic,"socket",SocketFacade)
        monkeypatch.setattr(diagnostic,"select",type("Wait",(),{"select":staticmethod(lambda *_args:([],[],[]))}))
        output=[]
        thread=Thread(target=lambda:output.append(client.post(prefix,params=scope,headers=headers,json=values)))
        thread.start()
        assert entered.wait(2)
        assert client.post(prefix,params=scope,headers=headers,json=values|{"request_token":"3"*32}).status_code==409
        assert client.post(prefix+"/stop",params=scope,headers=headers,json={"request_token":"4"*32}).json()["stop_requested"] is False
        assert not closed.is_set()
        assert client.post(prefix+"/stop",params=scope,headers=headers,json={"request_token":token}).json()["stop_requested"] is True
        thread.join(2)
        assert not thread.is_alive() and closed.is_set()
        assert output[0].json()["result"]["status"]=="cancelled"
        ready = client.get("/api/v2/integer/ready", headers=headers)
        assert ready.json()["collection_finite_budget"]["admission_closed"] is False
        assert client.post(prefix+"/stop",params=scope,headers=headers,json={"request_token":token}).json()["stop_requested"] is False
        closed.clear()
        again=client.post(prefix,params=scope,headers=headers,json=values|{"request_token":"5"*32,"timeout_ms":100})
        assert again.json()["result"]["status"]=="timeout" and closed.is_set()

        entered.clear()
        closing.clear()
        closed.clear()
        allow_close.clear()
        output.clear()
        host_probe = values | {"request_token": "6" * 32, "timeout_ms": 5000}
        thread = Thread(target=lambda: output.append(client.post(prefix, params=scope, headers=headers, json=host_probe)))
        thread.start()
        try:
            assert entered.wait(2)
            app.state.request_quick_ping_shutdown()
            assert closing.wait(2) and not closed.is_set()
            assert app.state.probe_owned_shutdown() == "pending"
        finally:
            allow_close.set()
            thread.join(6)
        assert not thread.is_alive() and closed.is_set()
        assert output[0].json()["result"]["status"] == "cancelled"
        assert app.state.probe_owned_shutdown() == "closed"
        dial_count = len(dials)
        blocked = client.post(prefix, params=scope, headers=headers,
                              json=values | {"request_token": "7" * 32, "timeout_ms": 100})
        assert blocked.status_code == 409 and len(dials) == dial_count
    assert all(p.read_bytes()==raw for p,raw in before.items())
