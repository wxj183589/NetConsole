"""Ephemeral H3C SSH session owned by an explicitly approved V2 Host."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
import socket
from threading import Event, Thread, Lock
from time import monotonic

from netconsole.application.rail_transit.v2_integer_persistent_collector_lease import _reserve_persistent_v2_collector
from netconsole.application.rail_transit.v2_persistent_fit_ap import H3cOpticalSession, TrustedFitApTargetApproval
from netconsole.application.rail_transit.v2_persistent_fit_ap_optical import ApprovedFitApOpticalSlot
from netconsole.core.runtime_environment import runtime_mode
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample, decide_pressure
from netconsole.models.connection_target import ConnectionTarget
from netconsole.repositories.v2_persistent_fit_ap_target import _read_current_fit_ap_address
from netconsole.services.netmiko_params import (
    H3C_NETMIKO_DEVICE_TYPE, ZTE_NETMIKO_DEVICE_TYPE, build_netmiko_params, encoding_for_vendor,
)
from netconsole.services.v2_native_ssh_budget import reserve_native_ssh_slot, take_native_ssh_dispatch_slot
from netconsole.services.v2_site_ssh_relay import (
    SiteSshRelayConfiguration, SiteSshRelayRoute, SiteSshRelayTransport, SiteSshRelayUnavailable, SiteSshTargetKey,
)

_SETUP_SECONDS = 40
_CLOSE_SECONDS = 2


@dataclass(frozen=True, slots=True, repr=False)
class HostFitApSshCredential:
    """Explicit ephemeral credential for one current integer scope; never serialized."""

    target: TrustedFitApTargetApproval
    port: int
    username: str
    password: str

    def __post_init__(self):
        if (
            type(self.target) is not TrustedFitApTargetApproval
            or type(self.port) is not int or not 1 <= self.port <= 65535
            or type(self.username) is not str or not 1 <= len(self.username) <= 255 or "\0" in self.username
            or type(self.password) is not str or not 1 <= len(self.password) <= 1024 or "\0" in self.password
        ):
            raise ValueError("explicit scoped H3C SSH credential required")


HostFitApCredentialProvider = Callable[[TrustedFitApTargetApproval], HostFitApSshCredential]


class HostFitApSshCloseUnconfirmed(RuntimeError):
    """An unresolved actual native SSH closure, optionally retry-verifiable."""
    def __init__(self, message, confirm=None):
        super().__init__(message)
        self._confirm = confirm
        self._confirmed = False
        self._confirm_lock = Lock()

    def take_exit_probe(self):
        """Transfer retained handle verification without retaining traceback."""
        with self._confirm_lock:
            if self._confirmed:
                return lambda: True
            retained, self._confirm = self._confirm, None
        if retained is None:
            return None
        lock = Lock()
        confirmed = False
        def retry():
            nonlocal retained, confirmed
            with lock:
                if confirmed:
                    return True
                try:
                    confirmed = retained() is True
                except Exception:
                    return False
                if confirmed:
                    retained = None
                return confirmed
        return retry

    def confirm_exit(self) -> bool:
        """Retry only the retained known native handles; never reconnect."""
        with self._confirm_lock:
            if self._confirmed:
                return True
            if self._confirm is None:
                return False
            try:
                confirmed = self._confirm() is True
            except Exception:
                return False
            if confirmed:
                self._confirmed = True
                self._confirm = None
            return confirmed


def _check_start(stop: Event, budget: ResourceBudget, sample: Callable[[], ResourceSample]) -> None:
    if stop.is_set():
        raise InterruptedError("FIT-AP SSH setup cancelled")
    if not decide_pressure(sample(), budget).may_start_capture:
        raise RuntimeError("FIT-AP SSH setup held by resource budget")
    if stop.is_set():
        raise InterruptedError("FIT-AP SSH setup cancelled")


def _tcp_socket(owned):
    return owned.socket if isinstance(owned, SiteSshRelayTransport) else owned


def _close_socket(owned: socket.socket | SiteSshRelayTransport) -> None:
    tcp = _tcp_socket(owned)
    try:
        tcp.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass
    tcp.close()


def _verify_closed_handles(owned, channel, transport) -> bool:
    # The socket is independently created by this owner. No credentials,
    # connection factory or Netmiko resolver participates in this retry.
    try:
        tcp = _tcp_socket(owned)
        if tcp.fileno() != -1:
            _close_socket(owned)
        relayed = isinstance(owned, SiteSshRelayTransport)
        relay_closed = not relayed or owned.confirm_closed(timeout=_CLOSE_SECONDS)
        if transport is not None and (transport.is_active() or transport.is_alive()):
            # A relayed transport reads from the forwarding channel. Once that
            # stream closes, wait for EOF to drain SSH without sending on it.
            if not relayed:
                transport.close()
            transport.join(_CLOSE_SECONDS)
        if channel is not None and not channel.closed:
            channel.close()
        return (tcp.fileno() == -1 and relay_closed
                and (transport is None or not transport.is_active() and not transport.is_alive())
                and (channel is None or bool(channel.closed)))
    except Exception:
        return False


@dataclass(frozen=True, slots=True)
class _OwnedSsh:
    native: socket.socket | SiteSshRelayTransport
    release: Callable[[], None]


def _release_after_close(confirm, release) -> bool:
    if not confirm():
        return False
    release()
    return True


def _close_owned(session, owned: _OwnedSsh | socket.socket | SiteSshRelayTransport) -> None:
    release = None
    if isinstance(owned, _OwnedSsh):
        release, owned = owned.release, owned.native
    # Netmiko's disconnect clears its references even when internal cleanup
    # fails. Preserve only the actual native handles in the retry proof.
    try:
        channel = getattr(session, "remote_conn", None)
        client = getattr(session, "remote_conn_pre", None)
        transport = getattr(channel, "transport", None)
        if transport is None and client is not None:
            transport = client.get_transport()
    except Exception:
        try:
            _close_socket(owned)
            if isinstance(owned, SiteSshRelayTransport):
                owned.confirm_closed(timeout=_CLOSE_SECONDS)
        except Exception:
            pass
        # Native resource identity was never established. No later callback
        # can truthfully assert that an unknown transport has exited.
        raise HostFitApSshCloseUnconfirmed("FIT-AP SSH resource identity unavailable") from None

    def confirm():
        if not _verify_closed_handles(owned, channel, transport):
            return False
        if release is not None:
            release()
        return True

    try:
        _close_socket(owned)
    except OSError:
        raise HostFitApSshCloseUnconfirmed("FIT-AP SSH socket close unconfirmed", confirm) from None
    if session is not None:
        try:
            session.disconnect()
        except Exception:
            pass
    if not confirm():
        raise HostFitApSshCloseUnconfirmed("FIT-AP SSH resource close unconfirmed", confirm)


def _verify_setup_monitor(watcher) -> bool:
    watcher.join(_CLOSE_SECONDS)
    return not watcher.is_alive()


def _open_direct(address, credential, stop, *, connector, device_type=H3C_NETMIKO_DEVICE_TYPE):
    return _open_target_ssh(address, credential, stop, connector=connector, device_type=device_type)


def _open_target_ssh(address, credential, stop, *, connector, device_type=H3C_NETMIKO_DEVICE_TYPE, relay=None):
    if device_type not in (H3C_NETMIKO_DEVICE_TYPE, ZTE_NETMIKO_DEVICE_TYPE):
        raise PermissionError("unsupported native switch SSH driver")
    if relay is not None and (
        type(relay) is not SiteSshRelayRoute or type(relay.jump) is not SiteSshRelayConfiguration
        or type(relay.target) is not SiteSshTargetKey
        or (relay.target.address, relay.target.port) != (address, credential.port)
    ):
        raise PermissionError("V2 SSH relay requires an approved configuration")
    params = build_netmiko_params(ConnectionTarget(
        "SSH", device_type, address, credential.port,
        credential.username, credential.password,
        encoding=encoding_for_vendor("ZTE" if device_type==ZTE_NETMIKO_DEVICE_TYPE else "H3C"),
    ))
    params.pop("_netconsole_protocol")
    try:
        release = take_native_ssh_dispatch_slot(stop)
        if release is None:
            release = reserve_native_ssh_slot(stop, wait=True)
        try:
            session, owned = _establish_target_ssh(address, credential.port, stop, params, connector, relay)
        except HostFitApSshCloseUnconfirmed as error:
            confirm = error.take_exit_probe()
            raise HostFitApSshCloseUnconfirmed(str(error),
                None if confirm is None else lambda: _release_after_close(confirm, release)) from None
        except BaseException:
            release()
            raise
    finally:
        params.clear()
    return session, _OwnedSsh(owned, release)


def _establish_target_ssh(address, port, stop, params, connector, relay):
    owned = session = None
    done, interrupted = Event(), Event()
    watcher = None
    try:
        endpoint = (address, port) if relay is None else (relay.jump.host, relay.jump.port)
        if stop.is_set():
            raise InterruptedError("FIT-AP SSH setup cancelled")
        owned = socket.create_connection(endpoint, timeout=params["conn_timeout"])
        if relay is not None:
            owned = SiteSshRelayTransport(owned)
        deadline = monotonic() + _SETUP_SECONDS

        def watch_setup():
            while not done.wait(0.05):
                if stop.is_set() or monotonic() >= deadline:
                    interrupted.set()
                    try:
                        _close_socket(owned)
                    except OSError:
                        # The main owner must still complete and verify cleanup.
                        pass
                    return

        setup_watcher = Thread(target=watch_setup, name="v2-fit-ap-ssh-setup", daemon=True)
        setup_watcher.start()
        watcher = setup_watcher
        if stop.is_set():
            raise InterruptedError("FIT-AP SSH setup cancelled")
        channel = owned if relay is None else owned.open_target(
            relay.jump, address, port, deadline=deadline, stop=stop,
        )
        if stop.is_set():
            raise InterruptedError("FIT-AP SSH setup cancelled")
        params.update(sock=channel, auto_connect=False, blocking_timeout=5, session_timeout=15,
                      read_timeout_override=12, allow_agent=False, use_keys=False)
        if relay is not None:
            params.update(ssh_strict=True, system_host_keys=False, alt_host_keys=False)
        session = connector(**params)
        if relay is not None:
            session.key_policy = relay.target
        # Establish and prepare this fixed Comware session with the actual
        # Netmiko methods. Holding the instance before handshake lets cleanup
        # verify native handles even when setup fails partway through.
        session.establish_connection()
        session.write_channel(session.RETURN)
        session.session_preparation()
        if (
            stop.is_set() or interrupted.is_set() or monotonic() >= deadline
            or session.host != address or session.protocol != "ssh"
        ):
            if stop.is_set():
                raise InterruptedError("FIT-AP SSH setup cancelled")
            if interrupted.is_set() or monotonic() >= deadline:
                raise TimeoutError("FIT-AP SSH setup exceeded its bounded window")
            raise PermissionError("FIT-AP SSH session differs from approved endpoint")
    except BaseException as error:
        done.set()
        if watcher is not None:
            watcher.join(_CLOSE_SECONDS)
        if owned is not None:
            try:
                _close_owned(session, owned)
            except HostFitApSshCloseUnconfirmed as native:
                if watcher is not None and watcher.is_alive():
                    retry = native.take_exit_probe()
                    raise HostFitApSshCloseUnconfirmed("FIT-AP SSH setup drain unconfirmed",
                        None if retry is None else lambda: retry() and _verify_setup_monitor(watcher)) from None
                raise
        if watcher is not None and watcher.is_alive():
            raise HostFitApSshCloseUnconfirmed("FIT-AP SSH setup monitor exit unconfirmed",
                lambda: _verify_setup_monitor(watcher))
        if not isinstance(error, Exception):
            raise
        if stop.is_set():
            raise InterruptedError("FIT-AP SSH setup cancelled") from None
        if interrupted.is_set():
            raise TimeoutError("FIT-AP SSH setup exceeded its bounded window") from None
        # Do not let underlying transport/credential text escape this boundary.
        if relay is not None:
            raise SiteSshRelayUnavailable("V2 SSH relay session unavailable") from None
        raise ConnectionError("FIT-AP SSH setup unavailable") from None
    finally:
        done.set()
        if watcher is not None:
            watcher.join(_CLOSE_SECONDS)
    if watcher is not None and watcher.is_alive():
        try:
            _close_owned(session, owned)
        except HostFitApSshCloseUnconfirmed as native:
            retry = native.take_exit_probe()
            raise HostFitApSshCloseUnconfirmed("FIT-AP SSH setup drain unconfirmed",
                None if retry is None else lambda: retry() and _verify_setup_monitor(watcher)) from None
        raise HostFitApSshCloseUnconfirmed("FIT-AP SSH setup monitor exit unconfirmed",
            lambda: _verify_setup_monitor(watcher))
    return session, owned


@contextmanager
def open_native_fit_ap_ssh_session(
    approval: ApprovedFitApOpticalSlot, *, credential_provider: HostFitApCredentialProvider,
    budget: ResourceBudget, sample: Callable[[], ResourceSample], stop: Event,
    connector=None, relay_provider: Callable[[HostFitApSshCredential], SiteSshRelayRoute | None] | None = None,
) -> Iterator[H3cOpticalSession]:
    """Open one authorized session; caller runs native Raw-first capture.

    The Host supplies the approved credentials and route in memory. Stop during
    acquisition is handled by the Raw drain owner. This context interrupts setup.
    """
    if runtime_mode() is not RuntimeMode.DESKTOP or type(approval) is not ApprovedFitApOpticalSlot:
        raise PermissionError("FIT-AP SSH requires independently approved Desktop scope")
    if (
        not callable(credential_provider) or type(budget) is not ResourceBudget
        or not callable(sample) or type(stop) is not Event
        or (relay_provider is not None and not callable(relay_provider))
    ):
        raise ValueError("FIT-AP SSH requires explicit Host credentials, resource evidence and stop signal")
    if connector is None:
        from netmiko import ConnectHandler

        connector = ConnectHandler
    if not callable(connector):
        raise ValueError("FIT-AP SSH requires a Host connector")
    _check_start(stop, budget, sample)
    session = owned = None
    try:
        with _reserve_persistent_v2_collector(
            approval.target.reservation, approved_static_file_id=approval.static_file_id,
        ) as site:
            if _read_current_fit_ap_address(site, approval.capture.target) != approval.target.approved_address:
                raise PermissionError("FIT-AP SSH target is no longer current in the approved Static scope")
            try:
                credential = credential_provider(approval.target)
            except Exception:
                raise PermissionError("approved FIT-AP SSH credential unavailable") from None
            if type(credential) is not HostFitApSshCredential or credential.target != approval.target:
                raise PermissionError("FIT-AP SSH credential scope differs from approved target")
            _check_start(stop, budget, sample)
            try:
                relay = None if relay_provider is None else relay_provider(credential)
                _check_start(stop, budget, sample)
                if relay is None:
                    session, owned = _open_direct(
                        approval.target.approved_address, credential, stop, connector=connector,
                    )
                else:
                    session, owned = _open_target_ssh(
                        approval.target.approved_address, credential, stop, connector=connector, relay=relay,
                    )
            finally:
                del credential
        # The capture runner independently re-acquires the same Static guard.
        if stop.is_set():
            raise InterruptedError("FIT-AP SSH setup cancelled")
        yield session
    finally:
        if owned is not None:
            _close_owned(session, owned)
