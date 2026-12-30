"""Native selected user terminal lifecycle; no real network or legacy UUID."""
from pathlib import Path
from subprocess import run
import sys
from types import SimpleNamespace

import pytest

from netconsole.backend.v2_product_runtime_terminal import (
    NativeTerminalCredential,
    NativeTerminalSelection,
    ProductRuntimeTerminal,
    _transport,
)
from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample
from test_v2_persistent_fit_ap import enrolled_fit_ap  # noqa: F401
from test_v2_product_runtime_optical import ordinary  # noqa: F401


class Transport:
    def __init__(self, target, credential):
        self.target=target
        self.password_seen=credential.password=="synthetic"
        self.connected=False
        self.close_failure=False
        self.calls=[]
        self.outputs=["test prompt", "next"]

    def connect(self,cols,rows):
        self.connected=True
        self.calls.append(("connect",cols,rows))

    def read(self,maximum):
        self.calls.append(("read",maximum))
        return self.outputs.pop(0) if self.outputs else ""

    def write_input(self,data,*,input_key):
        self.calls.append(("input",data,input_key))

    def resize(self,cols,rows):
        self.calls.append(("resize",cols,rows))

    def interrupt(self):
        self.calls.append(("interrupt",))

    def close(self):
        if self.close_failure:
            raise RuntimeError("synthetic unconfirmed close")
        self.connected=False
        self.calls.append(("close",))


def test_native_terminal_integer_live_scope_replay_and_confirmed_cleanup(ordinary):
    transports=[]
    def factory(target,credential):
        transport=Transport(target,credential);transports.append(transport)
        return transport
    budget=ResourceBudget()
    terminal=ProductRuntimeTerminal(ordinary.runtime,budget=budget,
        sample=lambda:ResourceSample(budget.disk_soft_bytes+1),factory=factory)
    selected=terminal.selection(ordinary.ap,ordinary.backup,"SSH")
    assert selected.role=="BACKUP"
    credential=NativeTerminalCredential(22,"fixture","synthetic")
    with pytest.raises((PermissionError,ValueError,LookupError)):
        terminal.selection(ordinary.ap,ordinary.other_address,"SSH")
    assert not transports
    opened=terminal.open(selected,credential)
    assert opened["session_handle"]==1 and opened["state"]=="OPEN"
    assert "synthetic" not in repr(opened) and transports[0].password_seen
    assert terminal.poll(1,0)=={"sequence":1,"data":"test prompt"}
    assert terminal.poll(1,0)=={"sequence":1,"data":"test prompt"}
    assert terminal.poll(1,1)=={"sequence":2,"data":"next"}
    with pytest.raises(ValueError):
        terminal.poll(1,0)
    terminal.write(1,"show interface")
    terminal.resize(1,80,24)
    with pytest.raises(ValueError):
        terminal.write(1,"x"*17000)
    assert terminal.close(1) and terminal.list_sessions()==[]
    with pytest.raises(PermissionError):
        terminal.poll(1,2)
    next_session=terminal.open(terminal.selection(ordinary.ap,ordinary.backup,"TELNET"),credential)
    assert next_session["session_handle"]==2
    transports[1].close_failure=True
    terminal.request_shutdown()
    assert terminal.shutdown_drained is False
    assert terminal.list_sessions()[0]["state"]=="DRAIN_UNCONFIRMED"
    with pytest.raises(RuntimeError):
        terminal.open(selected,credential)
    transports[1].close_failure=False
    assert terminal.shutdown_drained is True
    assert terminal.list_sessions()==[]


@pytest.mark.parametrize("release_from_handle", [False, True])
def test_private_terminal_failed_open_retains_exact_handle_until_drain(ordinary, release_from_handle):  # noqa: F811
    from io import StringIO
    import json

    from netconsole.backend.v2_product_runtime_terminal import (
        ProductTerminalPrivateRequests, runtime_terminal_private_command,
    )

    class FailedOpen(Transport):
        def connect(self, cols, rows):
            super().connect(cols, rows)
            raise ConnectionError("synthetic connect failure after resource acquisition")

    transports = []

    def factory(target, credential):
        transport_type = FailedOpen if len(transports) < 2 else Transport
        transport = transport_type(target, credential)
        transport.close_failure = len(transports) == 1
        transports.append(transport)
        return transport

    budget = ResourceBudget()
    terminal = ProductRuntimeTerminal(ordinary.runtime, budget=budget,
        sample=lambda: ResourceSample(budget.disk_soft_bytes + 1), factory=factory)
    private = ProductTerminalPrivateRequests(terminal)
    site_id, launch = ordinary.runtime.enrollment.site_id, ordinary.runtime.launch_id

    def request(command, token, **fields):
        output = StringIO()
        message = {"command": command, "request_id": token, **fields}
        assert runtime_terminal_private_command(message, requests=private, site_id=site_id, launch_id=launch,
            running=lambda: True, output=output)
        assert message == {}
        return json.loads(output.getvalue())

    def attempt(token, protocol="SSH"):
        prepared = request("prepare-runtime-terminal", token, site_id=str(site_id), launch_id=launch,
            device_id=str(ordinary.ap), address_id=str(ordinary.backup), protocol=protocol)
        assert prepared["status"] == "prepared"
        return request("provide-runtime-terminal-credential", token, scope=prepared["scope"], port=22,
            username="fixture", password="synthetic", cols=120, rows=32)

    try:
        assert attempt("a" * 32) == {"event": "runtime-terminal-open", "request_id": "a" * 32, "status": "failed"}
        assert terminal.list_sessions() == []
        pending = attempt("b" * 32)
        assert pending["status"] == "unconfirmed"
        retained = {
            "session_handle": 2, "device_id": ordinary.ap, "address_id": ordinary.backup,
            "role": "BACKUP", "address": terminal.selection(ordinary.ap, ordinary.backup, "SSH").address,
            "protocol": "SSH", "state": "DRAIN_UNCONFIRMED",
        }
        assert pending["session"] == {**retained, "session_handle": "2", "device_id": str(ordinary.ap),
                                      "address_id": str(ordinary.backup)}
        assert "synthetic" not in repr(pending)
        assert terminal.close(2) is False
        assert attempt("c" * 32) == {**pending, "request_id": "c" * 32}
        assert attempt("e" * 32, "TELNET") == {**pending, "request_id": "e" * 32}
        assert len(transports) == 2
        assert terminal.list_sessions() == [retained]

        transports[1].close_failure = False
        if release_from_handle:
            assert terminal.close(2) is True
        opened = attempt("d" * 32)
        assert opened["status"] == "opened"
        assert opened["session"]["session_handle"] == 3
        assert terminal.list_sessions() == [opened["session"]]
        assert not transports[1].connected
        assert terminal.close(2) is True
    finally:
        for transport in transports:
            transport.close_failure = False
        assert terminal.shutdown_drained


def test_native_terminal_shutdown_before_open_receipt_drains_the_connection(ordinary, monkeypatch):  # noqa: F811
    from contextlib import contextmanager

    budget = ResourceBudget()
    terminal = ProductRuntimeTerminal(ordinary.runtime, budget=budget,
        sample=lambda: ResourceSample(budget.disk_soft_bytes + 1), factory=Transport)
    selected = terminal.selection(ordinary.ap, ordinary.backup, "SSH")
    hold_site = terminal.admission.hold_site

    @contextmanager
    def stop_on_site_exit():
        with hold_site() as held:
            yield held
        terminal.request_shutdown()

    monkeypatch.setattr(terminal.admission, "hold_site", stop_on_site_exit)
    with pytest.raises(RuntimeError, match="native terminal connection unavailable"):
        terminal.open(selected, NativeTerminalCredential(22, "fixture", "synthetic"))
    assert terminal.shutdown_drained


def test_native_terminal_factory_does_not_import_legacy_transport_dependencies():
    script = """
import sys
sys.path.insert(0, sys.argv[1])
from netconsole.services import terminal_transport_io
legacy = {
    'netconsole.core.database',
    'netconsole.services.host_key_manager',
    'netconsole.services.site_ssh_relay',
    'netconsole.services.terminal_transports',
    'netconsole.services.netmiko_connection',
}
assert not legacy.intersection(sys.modules), legacy.intersection(sys.modules)
from netconsole.backend.v2_product_runtime_terminal import NativeTerminalCredential, NativeTerminalSelection, _transport
already_loaded = legacy.intersection(sys.modules)
for protocol, expected in (('SSH', terminal_transport_io.NativeDirectSshInteractiveTransport),
                           ('TELNET', terminal_transport_io.NativeDirectTelnetInteractiveTransport)):
    selected = NativeTerminalSelection(4, 8, 'BACKUP', '192.0.2.10', protocol)
    transport = _transport(selected, NativeTerminalCredential(2200, 'fixture', 'synthetic'))
    assert type(transport) is expected
    assert (transport.target.host, transport.target.port, transport.encoding) == ('192.0.2.10', 2200, 'gb2312')
assert legacy.intersection(sys.modules) == already_loaded, legacy.intersection(sys.modules) - already_loaded
"""
    source = Path(__file__).resolve().parents[1] / "src"
    result = run([sys.executable, "-c", script, str(source)], capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("protocol",["SSH","TELNET"])
def test_native_direct_transport_real_localhost_shell_and_release(protocol):
    from test_terminal_transports import _start_ssh_server, _start_telnet_server, _wait_for_output
    if protocol=="SSH":
        port, server, received, thread=_start_ssh_server()
        prompt="<LAB-SW>"
    else:
        port, received, thread=_start_telnet_server()
        prompt="<LAB-TELNET>"
    selected = NativeTerminalSelection(4, 8, "BACKUP", "127.0.0.1", protocol)
    transport = _transport(selected, NativeTerminalCredential(port, "operator", "secret"))
    try:
        transport.connect(120,32)
        assert transport.target.password=="" and transport.target.username==""
        assert prompt in _wait_for_output(transport,prompt)
        if protocol=="SSH":
            with pytest.raises(RuntimeError, match="native SSH connection already reserved"):
                transport.connect(120,32)
        # The localhost server only echoes bytes; it never executes commands.
        transport.write_input("system-view\r")
        _wait_for_output(transport,"system-view")
        transport.write_input("\x03")
        if protocol=="SSH":
            _wait_for_output(transport,"\x03")
    finally:
        transport.close()
        thread.join(timeout=4)
    assert not thread.is_alive()
    assert b"system-view" in b"".join(received)


def test_native_ssh_preserves_host_key_rejection_and_clears_credentials(monkeypatch):
    import paramiko
    from netconsole.services import terminal_transport_io as terminal_io

    sock = SimpleNamespace(closed=False)
    sock.shutdown = lambda _how: None
    sock.close = lambda: setattr(sock, "closed", True)
    sock.fileno = lambda: -1 if sock.closed else 42
    received = SimpleNamespace(get_base64=lambda: "received-fixture-key")
    expected = SimpleNamespace(get_base64=lambda: "expected-fixture-key")
    rejected_key = paramiko.BadHostKeyException("192.0.2.10", received, expected)

    class RefusingClient:
        closed = False

        def set_missing_host_key_policy(self, policy):
            assert isinstance(policy, paramiko.AutoAddPolicy)

        def connect(self, **kwargs):
            assert (kwargs["hostname"], kwargs["port"], kwargs["sock"]) == ("192.0.2.10", 2200, sock)
            assert (kwargs["username"], kwargs["password"]) == ("fixture", "synthetic")
            assert kwargs["look_for_keys"] is kwargs["allow_agent"] is False
            raise rejected_key

        def get_transport(self):
            return None

        def close(self):
            self.closed = True

    client = RefusingClient()
    monkeypatch.setattr(paramiko, "SSHClient", lambda: client)
    monkeypatch.setattr(terminal_io.socket, "create_connection", lambda *_args, **_kwargs: sock)
    monkeypatch.setattr(terminal_io, "_enable_tcp_keepalive", lambda _sock: None)
    selected = NativeTerminalSelection(4, 8, "BACKUP", "192.0.2.10", "SSH")
    transport = _transport(selected, NativeTerminalCredential(2200, "fixture", "synthetic"))
    with pytest.raises(paramiko.BadHostKeyException) as rejected:
        transport.connect(120, 32)
    assert rejected.value is rejected_key
    assert sock.closed and client.closed
    assert transport.target.username == transport.target.password == ""


def test_native_terminal_and_scheduled_collection_share_ssh_slots_until_proven_close(ordinary, monkeypatch):  # noqa: F811
    from concurrent.futures import ThreadPoolExecutor
    from contextlib import ExitStack
    import socket
    from threading import BoundedSemaphore, Event

    import paramiko

    from netconsole.application.rail_transit import v2_fit_ap_host_session as host
    from netconsole.backend import v2_persistent_collection_admission as catalog
    from netconsole.services import terminal_transport_io, v2_native_ssh_budget

    waiting = Event()
    opened = []
    terminal_witnesses = []

    class Slots(BoundedSemaphore):
        def acquire(self, *args, timeout=None):
            if timeout:
                waiting.set()
            return super().acquire(*args, timeout=timeout)

    class Witness:
        closed = False

        def __init__(self):
            self.exited = Event()

        def is_active(self):
            return not self.exited.is_set()

        is_alive = is_active

        def join(self, timeout):
            assert timeout > 0

        def close(self):
            self.closed = True

        def settimeout(self, timeout):
            pass

    class TerminalClient:
        def __init__(self):
            self.witness = Witness()
            terminal_witnesses.append(self.witness)

        def set_missing_host_key_policy(self, policy):
            pass

        def connect(self, **params):
            assert params["sock"].fileno() != -1

        def invoke_shell(self, **params):
            return self.witness

        def get_transport(self):
            return self.witness

        def close(self):
            pass

    class FiniteSession:
        RETURN = "\n"
        protocol = "ssh"

        def __init__(self, *, host, sock, **params):
            self.host = host
            self.remote_conn = Witness()
            self.remote_conn.transport = self.remote_conn
            self.establish_connection = lambda: None
            self.write_channel = lambda _text: None
            self.session_preparation = lambda: None
            self.disconnect = lambda: None

    budget = ResourceBudget(max_connections=1)
    slots = Slots(budget.max_connections)
    monkeypatch.setattr(v2_native_ssh_budget, "_slots", slots)
    monkeypatch.setattr(paramiko, "SSHClient", TerminalClient)
    monkeypatch.setattr(terminal_transport_io, "_enable_tcp_keepalive", lambda _socket: None)
    terminal = ProductRuntimeTerminal(ordinary.runtime, budget=budget, sample=lambda: ResourceSample(budget.disk_soft_bytes + 1))
    selection = terminal.selection(ordinary.ap, ordinary.backup, "SSH")
    credential = NativeTerminalCredential(22, "fixture", "synthetic")

    with ExitStack() as sockets, ThreadPoolExecutor(max_workers=1) as executor:
        def connect(endpoint, *, timeout):
            owned, peer = socket.socketpair()
            sockets.enter_context(owned)
            sockets.enter_context(peer)
            opened.append(owned)
            return owned

        monkeypatch.setattr(socket, "create_connection", connect)
        stop = Event()
        stop.set()
        with pytest.raises(InterruptedError):
            host._open_direct("192.0.2.50", credential, stop, connector=FiniteSession)
        assert not opened
        stop.clear()

        def refuse_dial(*_args, **_kwargs):
            raise OSError("simulated TCP dial failure")

        with monkeypatch.context() as dial_failure:
            dial_failure.setattr(socket, "create_connection", refuse_dial)
            with pytest.raises(ConnectionError, match="FIT-AP SSH setup unavailable"):
                host._open_direct("192.0.2.50", credential, stop, connector=FiniteSession)

        handle = terminal.open(selection, credential)["session_handle"]
        assert not terminal.close(handle)
        assert terminal.list_sessions()[0]["state"] == "DRAIN_UNCONFIRMED"
        with catalog.open_catalog_collection_scheduler(runtime_shared=True) as scheduler:
            def run():
                session, owned = host._open_direct("192.0.2.50", credential, stop, connector=FiniteSession)
                session.remote_conn.exited.set()
                host._close_owned(session, owned)
                return {"outcome": "closed"}

            def scheduled():
                return catalog.run_catalog_collection(scheduler, operation="SWITCH_PORT_INVENTORY",
                    site_id=ordinary.runtime.enrollment.site_id, device_id=ordinary.ap + 1,
                    lease_active=lambda: True, run=run, runtime_shared_owner=True)

            try:
                cancelled = executor.submit(scheduled)
                assert waiting.wait(3) and len(opened) == 1
                stop.set()
                with pytest.raises(InterruptedError):
                    cancelled.result(timeout=3)
                assert len(opened) == 1
                stop.clear()
                waiting.clear()
                continued = executor.submit(scheduled)
                assert waiting.wait(3) and len(opened) == 1
                terminal_witnesses[0].exited.set()
                assert terminal.close(handle)
                assert continued.result(timeout=3) == {"outcome": "closed"}
                assert len(opened) == 2 and scheduler.budget_snapshot()["dispatched_slots"] == 0
            finally:
                stop.set()

        session, owned = host._open_direct("192.0.2.50", credential, Event(), connector=FiniteSession)
        with pytest.raises(host.HostFitApSshCloseUnconfirmed) as unconfirmed:
            host._close_owned(session, owned)
        retry = unconfirmed.value.take_exit_probe()
        assert retry is not None and not retry()
        with pytest.raises(RuntimeError, match="native terminal connection unavailable"):
            terminal.open(selection, credential)
        assert len(opened) == 3 and len(terminal_witnesses) == 1
        session.remote_conn.exited.set()
        assert retry() and retry()
        handle = terminal.open(selection, credential)["session_handle"]
        terminal_witnesses[-1].exited.set()
        assert terminal.close(handle)
        assert len(opened) == 4 and all(sock.fileno() == -1 for sock in opened)
        assert not terminal.list_sessions()


def test_private_terminal_prepare_open_and_authenticated_live_io(ordinary,monkeypatch):
    from io import StringIO
    import json
    from threading import Event
    from fastapi.testclient import TestClient
    from netconsole.backend.desktop_session import DESKTOP_SESSION_HEADER
    from netconsole.backend.v2_product_runtime_terminal import ProductTerminalPrivateRequests, runtime_terminal_private_command
    from netconsole.backend import v2_persistent_catalog as product
    from contextlib import contextmanager
    from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
    transports=[]
    def factory(target,credential):
        session=Transport(target,credential);transports.append(session);return session
    budget=ResourceBudget()
    owner=ProductRuntimeTerminal(ordinary.runtime,budget=budget,
        sample=lambda:ResourceSample(budget.disk_soft_bytes+1),factory=factory)
    requests=ProductTerminalPrivateRequests(owner)
    output=StringIO()
    scope={"site_id":str(ordinary.site.site_id),"launch_id":ordinary.launch}
    def private(message):
        assert runtime_terminal_private_command(message,requests=requests,site_id=ordinary.site.site_id,
                                                launch_id=ordinary.launch,running=lambda:True,output=output)
        assert message=={}
        return json.loads(output.getvalue().splitlines()[-1])
    def prepared(token):
        return private({"command":"prepare-runtime-terminal","request_id":token,**scope,
                        "device_id":str(ordinary.ap),"address_id":str(ordinary.backup),"protocol":"SSH"})
    invalid=prepared("a"*32)
    assert invalid["status"]=="prepared" and not transports
    def provide(token,specified):
        return private({"command":"provide-runtime-terminal-credential","request_id":token,"scope":specified,
                        "port":22,"username":"fixture","password":"synthetic","cols":120,"rows":32})
    assert provide("a"*32,invalid["scope"]|{"address":"192.0.2.99"})["status"]=="failed"
    assert provide("a"*32,invalid["scope"])["status"]=="failed" and not transports
    prepared_ok=prepared("b"*32)
    opened=provide("b"*32,prepared_ok["scope"])
    assert opened["status"]=="opened" and opened["session"]["session_handle"]==1
    assert "synthetic" not in output.getvalue()
    assert prepared("c"*32)["status"]=="prepared"
    assert private({"command":"cancel-runtime-terminal","request_id":"c"*32,**scope})["status"]=="cancelled"
    @contextmanager
    def live_scope(enrollment, **kwargs):
        view=_ReadOnlySite(ordinary.site.directory,ordinary.site.site_id,Event(),domains=("static",))
        try:
            yield view
        finally:
            view.closed.set()
    monkeypatch.setattr(product,"open_pinned_live_static_catalog_scope",live_scope)
    with product.open_v2_persistent_catalog(ordinary.runtime.enrollment,session_token="b"*32,launch_id=ordinary.launch,
        live_static_enrollment=ordinary.runtime.live_static_enrollment,runtime_admission=ordinary.runtime,
        runtime_terminal=owner) as app:
        path="/api/v2/integer/terminal/sessions"
        params={"site_id":scope["site_id"],"requested_launch_id":ordinary.launch}
        headers={DESKTOP_SESSION_HEADER:"b"*32}
        with TestClient(app) as client:
            assert client.get(path,params=params).status_code==401
            assert client.post(path,params=params,headers=headers,json={"host":"192.0.2.99"}).status_code==405
            assert client.get(path,params=params|{"site_id":"999"},headers=headers).status_code==409
            assert client.get(path,params=params,headers=headers).json()["sessions"][0]["state"]=="OPEN"
            response=client.get(path+"/1/output",params=params|{"after_sequence":0},headers=headers)
            assert response.status_code==200 and response.headers["cache-control"]=="no-store"
            assert response.json()["data"]=="test prompt"
            assert client.post(path+"/1/input",params=params,headers=headers,json={"data":"echo","input_key":""}).json()["status"]=="accepted"
            assert client.post(path+"/1/input",params=params,headers=headers,json={"data":"x","input_key":"","host":"other"}).status_code==400
            assert client.post(path+"/1/resize",params=params,headers=headers,json={"cols":90,"rows":30}).json()["status"]=="accepted"
            assert client.delete(path+"/1",params=params,headers=headers).json()["status"]=="closed"
            assert client.get(path+"/1/output",params=params|{"after_sequence":1},headers=headers).status_code==403
        # Product close must drain a live terminal even after the unattended
        # aggregate has already stopped (interactive sessions are not collectors).
        assert prepared("d"*32)["status"]=="prepared"
        opened_two=provide("d"*32,json.loads(output.getvalue().splitlines()[-1])["scope"])
        assert opened_two["status"]=="opened"
        with TestClient(app) as client:
            aggregate=client.post("/api/v2/integer/unattended/stop",params=scope,headers=headers)
            assert aggregate.status_code==200
            assert owner.list_sessions()[0]["state"]=="OPEN"
        transports[-1].close_failure=True
        app.state.request_quick_ping_shutdown()
        assert app.state.probe_owned_shutdown()=="pending"
        transports[-1].close_failure=False
        assert app.state.probe_owned_shutdown()=="closed"
    assert owner.shutdown_drained


from test_v2_runtime_metadata_write import admitted  # noqa: F401,E402
from test_v2_product_ssh_credentials import configured_store  # noqa: F401,E402


def test_saved_local_ssh_native_terminal_uses_only_explicit_exact_private_target(admitted, configured_store):
    from io import StringIO
    import json
    from netconsole.backend.v2_product_ssh_credentials import SshConfiguration
    from netconsole.backend.v2_product_runtime_terminal import ProductTerminalPrivateRequests,runtime_terminal_private_command

    runtime=admitted.owner
    store=configured_store
    store.save(admitted.device,1,SshConfiguration(2222,"saved-user","synthetic"))
    status=store.status(admitted.device,1)
    calls=[]
    def factory(selection,credential):
        calls.append((selection.device_id,selection.address_id,selection.role,credential.port,credential.password=="synthetic"))
        return Transport(selection,credential)
    budget=ResourceBudget()
    terminal=ProductRuntimeTerminal(runtime,budget=budget,sample=lambda:ResourceSample(budget.disk_soft_bytes+1),factory=factory)
    requests=ProductTerminalPrivateRequests(terminal)
    output=StringIO()
    scope={"site_id":str(admitted.site.site_id),"launch_id":runtime.launch_id}
    def private(message):
        assert runtime_terminal_private_command(message,requests=requests,ssh_store=store,
            site_id=admitted.site.site_id,launch_id=runtime.launch_id,running=lambda:True,output=output)
        assert not message and "saved-user" not in output.getvalue() and "synthetic" not in output.getvalue()
        return json.loads(output.getvalue().splitlines()[-1])
    def prepare(token,protocol="SSH"):
        return private({"command":"prepare-runtime-terminal","request_id":token,**scope,
            "device_id":str(admitted.device),"address_id":"1","protocol":protocol})["scope"]
    def use(token,prepared,scope_key):
        return private({"command":"runtime-terminal-use-saved","request_id":token,"scope":prepared,
            "scope_key":scope_key,"cols":120,"rows":32})
    first=prepare("a"*32)
    assert use("a"*32,first,"0"*64)["status"]=="failed"
    assert use("a"*32,first,status["scope_key"])["status"]=="failed"
    assert use("b"*32,prepare("b"*32,"TELNET"),status["scope_key"])["status"]=="failed"
    assert not calls
    result=use("c"*32,prepare("c"*32),status["scope_key"])
    assert result["status"]=="opened" and calls==[(admitted.device,1,"PRIMARY",2222,True)]
    assert terminal.close(1) and terminal.shutdown_drained
