"""V2-only SSH relay Control records and localhost interoperability."""

from base64 import b64encode
from contextlib import closing, contextmanager
from dataclasses import replace
from hashlib import sha256
import socket
from threading import Event, Thread
from types import SimpleNamespace

import paramiko
import pytest

from netconsole.application.rail_transit import v2_fit_ap_host_session as host
from netconsole.application.rail_transit import v2_persistent_fit_ap as fit_ap
from netconsole.application.rail_transit import v2_persistent_fit_ap_optical as optical
from netconsole.backend.v2_product_site_ssh_relay import (
    ProductSiteSshRelayStore, SiteSshRelayConfigurationUnreadable,
)
from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample
from netconsole.services.v2_site_ssh_relay import (
    SiteSshRelayConfiguration, SiteSshRelayRoute, SiteSshRelayUnavailable, SiteSshTargetKey,
)
from test_v2_fit_ap_host_session import _USER, _PASSWORD, loopback_slot, simulator, simulator_identity  # noqa: F401
from test_v2_persistent_fit_ap_optical import native_optics  # noqa: F401
from test_v2_persistent_fit_ap import enrolled_fit_ap  # noqa: F401
from test_v2_product_runtime_optical import optical_relay, ordinary  # noqa: F401


def test_relay_control_record_is_encrypted_and_bound_to_the_current_site(ordinary, optical_relay):  # noqa: F811
    store = ProductSiteSshRelayStore(ordinary.runtime._selection, ordinary.runtime.static_receipt)
    optical_relay = optical_relay.jump
    site_id = ordinary.site.site_id
    direct_path = ordinary.profile_path.parent / f"site-ssh-relay-{site_id}.json"
    stored = direct_path.read_bytes()
    assert b"relay-user" not in stored and b"relay-secret" not in stored
    assert store.resolve(site_id) == optical_relay
    with pytest.raises(PermissionError, match="exact admitted site"):
        store.resolve(site_id + 1)
    with pytest.raises(PermissionError, match="replacement"):
        store.save(site_id, replace(optical_relay, host="next.example"))
    assert direct_path.read_bytes() == stored
    direct_path.write_bytes(stored[:-4])
    with pytest.raises(SiteSshRelayConfigurationUnreadable):
        store.resolve(site_id)
    store.disable(site_id)
    assert store.resolve(site_id) is None
    assert direct_path.read_bytes() != stored
    store.save(site_id, replace(optical_relay, host="next.example"))
    assert store.resolve(site_id).host == "next.example"


def test_target_key_approval_cannot_follow_another_address_or_port(ordinary, optical_relay):  # noqa: F811
    store = ProductSiteSshRelayStore(ordinary.runtime._selection, ordinary.runtime.static_receipt)
    request = SimpleNamespace(site_id=ordinary.site.site_id, fit_ap_id=ordinary.ap, address_id=ordinary.backup, role="BACKUP")
    target = SimpleNamespace(request=request, approved_address=optical_relay.target.address)
    credential = SimpleNamespace(target=target, port=optical_relay.target.port)
    assert store.resolve_for_credential(credential) == optical_relay
    credential.port += 1
    with pytest.raises(SiteSshRelayConfigurationUnreadable):
        store.resolve_for_credential(credential)
    credential.port = optical_relay.target.port
    target.approved_address = "192.0.2.252"
    with pytest.raises(SiteSshRelayConfigurationUnreadable):
        store.resolve_for_credential(credential)
    target.approved_address = optical_relay.target.address
    request.role = "PRIMARY"
    with pytest.raises(SiteSshRelayConfigurationUnreadable):
        store.resolve_for_credential(credential)


def test_operator_entry_confirms_exact_v2_scope_and_controls_replacement(ordinary, optical_relay, monkeypatch, capsys):  # noqa: F811
    from netconsole.backend import v2_product_site_ssh_relay_prepare as cli

    site_id = ordinary.site.site_id
    loaded = ordinary.runtime._selection, ordinary.runtime.static_receipt, ordinary.runtime.enrollment
    operator = ordinary.profile_path.parent
    monkeypatch.setattr(cli, "_local_console", lambda *, packaged: True)
    monkeypatch.setattr(cli, "_windows_operator_directory", lambda: operator)
    monkeypatch.setattr(cli, "_load_selection", lambda path, selected: loaded if (path, selected) == (operator, site_id) else None)

    @contextmanager
    def hold_fixture(enrollment):
        assert enrollment == loaded[2]
        with ordinary.runtime.hold_site() as (site, _, __):
            yield site

    monkeypatch.setattr(cli, "open_pinned_catalog_scope", hold_fixture)
    monkeypatch.setattr(cli, "getpass", lambda _: "new-secret")
    store = ProductSiteSshRelayStore(loaded[0], loaded[1])
    fingerprint = "SHA256:" + "A" * 43

    def run(mode, answers):
        prompts = iter(answers)
        monkeypatch.setattr("builtins.input", lambda _: next(prompts))
        return cli.main([mode, str(site_id)])

    assert run("--enable", ["jump-next.example", "22", fingerprint, "jump-user", "ENABLE"]) == 1
    assert store.resolve(site_id) == optical_relay.jump
    assert run("--enable", ["jump-next.example", "22", fingerprint, "jump-user", "REPLACE"]) == 0
    assert store.resolve(site_id).host == "jump-next.example"
    assert run("--approve-target", [str(ordinary.ap), str(ordinary.backup), "222", fingerprint, "CANCEL"]) == 0
    target_path = ordinary.profile_path.parent / f"site-ssh-target-{site_id}-{ordinary.ap}-{ordinary.backup}-222.json"
    assert not target_path.exists()
    assert run("--approve-target", [str(ordinary.ap), str(ordinary.backup), "222", fingerprint, "APPROVE"]) == 0
    assert target_path.is_file()
    assert run("--disable", ["DISABLE"]) == 0 and store.resolve(site_id) is None
    assert "new-secret" not in capsys.readouterr().out


def test_packaged_relay_command_rejects_a_noninteractive_operator(monkeypatch, capsys):
    import sys
    from netconsole.backend import v2_persistent_product_child as child, v2_product_site_ssh_relay_prepare as cli
    from netconsole.backend.v2_product_entrypoint import dispatch_v2_product_command

    monkeypatch.setattr(sys, "argv", ["NetConsoleBackend.exe", "--v2-site-ssh-relay-prepare", "--disable", "8"])
    monkeypatch.setattr(child, "_packaged_renderer_root", lambda: None)
    monkeypatch.setattr(cli, "_local_console", lambda *, packaged: False)
    monkeypatch.setattr(cli, "_windows_operator_directory", lambda: pytest.fail("unapproved console opened Control"))
    assert dispatch_v2_product_command() == 1
    assert "REQUIRES_LOCAL_OPERATOR" in capsys.readouterr().err


class _JumpServer(paramiko.ServerInterface):
    def __init__(self, endpoint, behavior):
        self.endpoint = endpoint
        self.behavior = behavior
        self.stop = Event()
        self.release_auth = Event()
        self.authentication = []
        self.requests = []

    def check_auth_password(self, username, password):
        self.authentication.append((username, password))
        if self.behavior == "cancel_during_auth":
            self.stop.set()
            self.release_auth.wait(4)
        return paramiko.AUTH_SUCCESSFUL if (username, password) == ("jump-user", "jump-password") else paramiko.AUTH_FAILED

    def check_channel_direct_tcpip_request(self, chanid, origin, destination):
        self.requests.append(destination)
        if destination != self.endpoint or self.behavior == "channel_denied":
            return paramiko.OPEN_FAILED_ADMINISTRATIVELY_PROHIBITED
        return paramiko.OPEN_SUCCEEDED


@pytest.fixture
def jump_route(simulator, request):  # noqa: F811
    target_port, _, _ = simulator
    behavior = request.param
    endpoint = ("127.0.0.1", target_port)
    server = _JumpServer(endpoint, behavior)
    key = paramiko.RSAKey.generate(2048)
    fingerprint = b64encode(sha256(key.asbytes()).digest()).decode("ascii").rstrip("=")
    dial = socket.create_connection
    finished = Event()
    failures = []
    with closing(socket.socket(socket.AF_INET, socket.SOCK_STREAM)) as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        listener.settimeout(6)
        config = SiteSshRelayConfiguration(
            "127.0.0.1", listener.getsockname()[1],
            "SHA256:" + ("A" * 43 if behavior == "wrong_key" else fingerprint),
            "jump-user", "jump-password",
        )

        def serve():
            try:
                sock, _ = listener.accept()
                with closing(sock), closing(paramiko.Transport(sock)) as transport:
                    transport.add_server_key(key)
                    transport.start_server(server=server)
                    channel = transport.accept(5)
                    if channel is None:
                        return
                    with closing(channel), dial(endpoint, timeout=2) as target:
                        target.settimeout(0.02)
                        while transport.is_active() and not channel.closed:
                            if channel.recv_ready():
                                target.sendall(channel.recv(65536))
                            try:
                                payload = target.recv(65536)
                            except TimeoutError:
                                continue
                            if not payload:
                                return
                            channel.sendall(payload)
            except (EOFError, OSError, paramiko.SSHException) as exc:
                if behavior == "success":
                    failures.append(exc)
            except BaseException as exc:
                failures.append(exc)
            finally:
                finished.set()

        worker = Thread(target=serve, name="v2-synthetic-ssh-relay", daemon=True)
        worker.start()
        try:
            yield behavior, config, server, finished
        finally:
            listener.close()
            worker.join(7)
            assert not worker.is_alive() and not failures


@pytest.mark.parametrize("jump_route", ["success", "wrong_key", "channel_denied", "cancel_during_auth", "wrong_target_key"], indirect=True)
def test_fit_ap_real_netmiko_routes_only_via_approved_ssh_jump(
    loopback_slot, simulator, simulator_identity, jump_route, monkeypatch,  # noqa: F811
):
    _, slot, _ = loopback_slot
    target_port, commands, target_finished = simulator
    behavior, relay, server, jump_finished = jump_route
    target_key, target_authentication = simulator_identity
    fingerprint = b64encode(sha256(target_key.asbytes()).digest()).decode("ascii").rstrip("=")
    if behavior == "wrong_target_key":
        fingerprint = "A" * 43
    route = SiteSshRelayRoute(relay, SiteSshTargetKey("127.0.0.1", target_port, "SHA256:" + fingerprint))
    original_connect = socket.create_connection
    attempts = []
    sockets = []

    def connect(endpoint, *args, **kwargs):
        attempts.append(endpoint)
        assert endpoint == (relay.host, relay.port)
        tcp = original_connect(endpoint, *args, **kwargs)
        sockets.append(tcp)
        return tcp

    monkeypatch.setattr(host.socket, "create_connection", connect)
    credential = host.HostFitApSshCredential(slot.target, target_port, _USER, _PASSWORD)
    budget, stop = ResourceBudget(), server.stop

    def sample():
        return ResourceSample(budget.disk_soft_bytes + 1)

    session = host.open_native_fit_ap_ssh_session(
        slot, credential_provider=lambda _: credential, budget=budget, sample=sample, stop=stop,
        relay_provider=lambda _: route,
    )
    if behavior == "success":
        with session as connected:
            target_channel = connected.remote_conn
            target_transport = target_channel.transport
            jump_channel = target_transport.sock
            jump_transport = jump_channel.transport
            witness, count = optical.run_native_fit_ap_optical(
                slot, collect=fit_ap.ApprovedH3cFitApOpticalCollector(slot.target, connected),
                budget=budget, sample=sample, stop=stop,
            )
            assert count == 1 and witness.capture == slot.capture
        assert target_channel.closed and jump_channel.closed
        assert not target_transport.is_alive() and not jump_transport.is_alive()
        assert target_finished.wait(3)
        assert b"display transceiver diagnosis interface" in commands
    elif behavior == "cancel_during_auth":
        try:
            with pytest.raises(InterruptedError, match="SSH setup cancelled"), session:
                pytest.fail("cancelled relay opened a device session")
        finally:
            server.release_auth.set()
        assert not commands
    else:
        with pytest.raises(SiteSshRelayUnavailable, match="relay session unavailable"), session:
            pytest.fail("failed relay opened a direct device session")
        assert not commands
    assert jump_finished.wait(6)
    assert attempts == [(relay.host, relay.port)]
    assert all(tcp.fileno() == -1 for tcp in sockets)
    assert server.authentication == ([] if behavior == "wrong_key" else [("jump-user", "jump-password")])
    requested = behavior in {"success", "channel_denied", "wrong_target_key"}
    assert server.requests == ([("127.0.0.1", target_port)] if requested else [])
    assert target_authentication == ([(_USER, _PASSWORD)] if behavior == "success" else [])
