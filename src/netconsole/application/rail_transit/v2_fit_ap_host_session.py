"""Ephemeral direct H3C SSH session owned by an explicitly approved V2 Host."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
import socket
from threading import Event, Thread
from time import monotonic

from netconsole.application.rail_transit.v2_integer_persistent_collector_lease import _reserve_persistent_v2_collector
from netconsole.application.rail_transit.v2_persistent_fit_ap import H3cOpticalSession, TrustedFitApTargetApproval
from netconsole.application.rail_transit.v2_persistent_fit_ap_optical import ApprovedFitApOpticalSlot
from netconsole.core.runtime_environment import runtime_mode
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample, decide_pressure
from netconsole.repositories.v2_persistent_fit_ap_target import _read_current_fit_ap_address
from netconsole.services.netmiko_connection import H3C_NETMIKO_DEVICE_TYPE, ConnectionTarget, build_netmiko_params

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
    """Native SSH resource closure could not be proven; do not report drain."""


def _check_start(stop: Event, budget: ResourceBudget, sample: Callable[[], ResourceSample]) -> None:
    if stop.is_set():
        raise InterruptedError("FIT-AP SSH setup cancelled")
    if not decide_pressure(sample(), budget).may_start_capture:
        raise RuntimeError("FIT-AP SSH setup held by resource budget")
    if stop.is_set():
        raise InterruptedError("FIT-AP SSH setup cancelled")


def _close_socket(owned: socket.socket) -> None:
    try:
        owned.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass
    owned.close()


def _close_owned(session, owned: socket.socket) -> None:
    # Netmiko's disconnect clears its references even when internal cleanup
    # fails. Keep the actual SSH handles long enough to verify their closure.
    try:
        channel = getattr(session, "remote_conn", None)
        client = getattr(session, "remote_conn_pre", None)
        transport = getattr(channel, "transport", None)
        if transport is None and client is not None:
            transport = client.get_transport()
    except Exception:
        raise HostFitApSshCloseUnconfirmed("FIT-AP SSH resource identity unavailable") from None
    finally:
        # This is the independently opened, finite direct socket, never a shared
        # relay. Closing it first bounds failed CLI logout/handshake cleanup.
        try:
            _close_socket(owned)
        except OSError:
            raise HostFitApSshCloseUnconfirmed("FIT-AP SSH socket close unconfirmed") from None
    if session is not None:
        try:
            session.disconnect()
        except Exception:
            # A library cleanup error must not hide native resource state.
            pass
    try:
        if transport is not None:
            transport.close()
            transport.join(_CLOSE_SECONDS)
        if channel is not None and not channel.closed:
            channel.close()
        if (
            owned.fileno() != -1 or (transport is not None and (transport.is_active() or transport.is_alive()))
            or (channel is not None and not channel.closed)
        ):
            raise HostFitApSshCloseUnconfirmed("FIT-AP SSH resource close unconfirmed")
    except Exception:
        raise HostFitApSshCloseUnconfirmed("FIT-AP SSH resource close unconfirmed") from None


def _open_direct(approval, credential, stop, *, connector):
    # Reuse NetConsole's H3C type/encoding and bounded connection parameters,
    # but do not invoke the legacy Site Registry/Device/SSH relay resolver.
    params = build_netmiko_params(ConnectionTarget(
        "SSH", H3C_NETMIKO_DEVICE_TYPE, approval.target.approved_address, credential.port,
        credential.username, credential.password,
    ))
    params.pop("_netconsole_protocol")
    owned = session = None
    done, interrupted = Event(), Event()
    watcher = None
    try:
        owned = socket.create_connection((approval.target.approved_address, credential.port), timeout=params["conn_timeout"])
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

        watcher = Thread(target=watch_setup, name="v2-fit-ap-ssh-setup", daemon=True)
        watcher.start()
        if stop.is_set():
            raise InterruptedError("FIT-AP SSH setup cancelled")
        params.update(sock=owned, auto_connect=False, blocking_timeout=5, session_timeout=15,
                      read_timeout_override=12, allow_agent=False, use_keys=False)
        session = connector(**params)
        # Establish and prepare this fixed Comware session with the actual
        # Netmiko methods. Holding the instance before handshake lets cleanup
        # verify native handles even when setup fails partway through.
        session.establish_connection()
        session.write_channel(session.RETURN)
        session.session_preparation()
        if (
            stop.is_set() or interrupted.is_set() or monotonic() >= deadline
            or session.host != approval.target.approved_address or session.protocol != "ssh"
        ):
            if stop.is_set():
                raise InterruptedError("FIT-AP SSH setup cancelled")
            if interrupted.is_set() or monotonic() >= deadline:
                raise TimeoutError("FIT-AP SSH setup exceeded its bounded window")
            raise PermissionError("FIT-AP SSH session differs from approved endpoint")
    except Exception:
        done.set()
        if watcher is not None:
            watcher.join(_CLOSE_SECONDS)
        if owned is not None:
            _close_owned(session, owned)
        if watcher is not None and watcher.is_alive():
            raise HostFitApSshCloseUnconfirmed("FIT-AP SSH setup monitor exit unconfirmed")
        if stop.is_set():
            raise InterruptedError("FIT-AP SSH setup cancelled") from None
        if interrupted.is_set():
            raise TimeoutError("FIT-AP SSH setup exceeded its bounded window") from None
        # Do not let underlying transport/credential text escape this boundary.
        raise ConnectionError("FIT-AP SSH setup unavailable") from None
    finally:
        params.clear()
        done.set()
        if watcher is not None:
            watcher.join(_CLOSE_SECONDS)
    if watcher is not None and watcher.is_alive():
        _close_owned(session, owned)
        raise HostFitApSshCloseUnconfirmed("FIT-AP SSH setup monitor exit unconfirmed")
    return session, owned


@contextmanager
def open_native_fit_ap_ssh_session(
    approval: ApprovedFitApOpticalSlot, *, credential_provider: HostFitApCredentialProvider,
    budget: ResourceBudget, sample: Callable[[], ResourceSample], stop: Event,
    connector=None,
) -> Iterator[H3cOpticalSession]:
    """Open one authorized direct session; caller runs native Raw-first capture.

    The Host supplies credentials in memory and holds this context through the
    finite operation. No renderer inputs, credentials store, or fallback target
    is consulted. Stop during acquisition is handled by the existing Raw
    drain owner; only setup is interrupted here.
    """
    if runtime_mode() is not RuntimeMode.DESKTOP or type(approval) is not ApprovedFitApOpticalSlot:
        raise PermissionError("FIT-AP SSH requires independently approved Desktop scope")
    if (
        not callable(credential_provider) or type(budget) is not ResourceBudget
        or not callable(sample) or type(stop) is not Event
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
                session, owned = _open_direct(approval, credential, stop, connector=connector)
            finally:
                del credential
        # The capture runner independently re-acquires the same Static guard.
        if stop.is_set():
            raise InterruptedError("FIT-AP SSH setup cancelled")
        yield session
    finally:
        if owned is not None:
            _close_owned(session, owned)
