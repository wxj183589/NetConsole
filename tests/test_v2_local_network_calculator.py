from fastapi.testclient import TestClient
from netconsole.backend import v2_persistent_catalog as catalog
from test_v2_runtime_metadata_write import admitted  # noqa:F401


def test_enrolled_local_calculator_has_no_network_or_database_side_effects(admitted,monkeypatch):
    owner=admitted.owner
    headers={"x-netconsole-session":"a"*32}
    prefix="/api/v2/integer/local-calculator/"
    before={p:p.read_bytes() for p in admitted.site.directory.glob("*.sqlite3")}
    # Pure calculators must not open a socket for any target.
    import socket
    def reject(*args,**kwargs):
        raise AssertionError("network I/O in calculator")
    with catalog.open_v2_persistent_catalog(owner.enrollment,session_token="a"*32,launch_id=owner.launch_id,
        runtime_admission=owner,live_static_enrollment=owner.live_static_enrollment) as app,TestClient(app) as client:
        monkeypatch.setattr(socket,"create_connection",reject)
        assert client.post(prefix+"ipv4",json={"text":"192.0.2.1/24"}).status_code==401
        def call(operation,**payload):
            response=client.post(prefix+operation,headers=headers,json=payload)
            assert response.status_code==200,response.text
            return response.json()
        assert call("ipv4",text="192.0.2.1/31")["summary"]["usable_hosts"]==2
        assert call("ipv6",text="::/0")["summary"]["total_addresses"]=="340282366920938463463374607431768211456"
        assert call("subnets",parent="192.0.2.0/24",target_prefix=26,page=2,page_size=2)["summary"]["total"]==4
        assert len(call("vlsm",parent="192.0.2.0/24",requests="A,40\nB,20")["rows"])==2
        assert len(call("summarize",text="192.0.2.0/25\n192.0.2.128/25")["rows"])==1
        assert call("wildcard",text="192.0.2.0/24")["rows"]
        assert client.post(prefix+"subnets",headers=headers,json={"parent":"192.0.2.0/24","target_prefix":26,"page":1,"page_size":501}).status_code==422
        assert client.post(prefix+"ipv4",headers=headers,json={"text":"a"*16385}).status_code==422
        assert client.post(prefix+"dns",headers=headers,json={"text":"example.com"}).status_code==404
        assert client.post("/api/network-tools/tasks",headers=headers,json={"target":"192.0.2.1"}).status_code==404
    assert all(p.read_bytes()==raw for p,raw in before.items())
