"""Optical owner cancellation uses only its current transport; no device I/O."""
from contextlib import contextmanager
from socket import SHUT_RDWR
from threading import Event, Lock, Thread
from types import SimpleNamespace

import pytest

from netconsole.backend.v2_product_fit_ap_optical_approval import ProductFitApOpticalOwner
from test_v2_product_fit_ap_optical_approval import protected_optical  # noqa: F401
from test_v2_persistent_fit_ap import enrolled_fit_ap  # noqa: F401
from test_v2_persistent_fit_ap_optical import native_optics  # noqa: F401


def _owner():
    owner = object.__new__(ProductFitApOpticalOwner)
    owner._stop, owner._lock = Event(), Lock()
    owner._credential_provider = None
    owner._active_io_lock, owner._active_io = Lock(), None
    owner._active_io_interrupted = False
    owner._close_unconfirmed = False
    return owner


def test_cancel_interrupts_active_optical_io_and_leaves_close_to_session_owner():
    owner = _owner()
    entered, interrupted, exited = Event(), Event(), Event()
    calls, errors = [], []

    class Socket:
        def shutdown(self, how):
            assert how == SHUT_RDWR
            calls.append("interrupt")
            interrupted.set()

    session = SimpleNamespace(remote_conn=SimpleNamespace(transport=SimpleNamespace(sock=Socket())))

    @contextmanager
    def native_session():
        try:
            yield session
        finally:
            calls.append("close-confirmed")

    def capture():
        try:
            with native_session() as current, owner._hold_active_io(current):
                entered.set()
                assert interrupted.wait(1), "active command was not interrupted"
                raise OSError("synthetic transport interrupted")
        except BaseException as exc:
            errors.append(exc)
        finally:
            exited.set()

    worker = Thread(target=capture)
    worker.start()
    try:
        assert entered.wait(1)
        owner.request_shutdown()
        assert exited.wait(2)
    finally:
        interrupted.set()
        worker.join(2)
    assert not worker.is_alive()
    assert len(errors) == 1 and isinstance(errors[0], InterruptedError)
    assert calls == ["interrupt", "close-confirmed"]
    assert owner._active_io is None
    owner.request_shutdown()
    assert calls == ["interrupt", "close-confirmed"]


def test_cancel_between_session_open_and_capture_prevents_command():
    owner = _owner()
    calls = []
    session = SimpleNamespace(remote_conn=SimpleNamespace(transport=SimpleNamespace(
        sock=SimpleNamespace(shutdown=lambda how: calls.append(how)))))
    owner.request_shutdown()
    with pytest.raises(InterruptedError):
        with owner._hold_active_io(session):
            pytest.fail("cancelled session must not start an optical command")
    assert owner._active_io is None
    assert calls == [SHUT_RDWR]


def test_failed_socket_shutdown_does_not_reclassify_transport_failure():
    owner = _owner()
    failure = ConnectionError("independent SSH read failure")

    def shutdown(how):
        assert how == SHUT_RDWR
        raise OSError("peer already disconnected")

    session = SimpleNamespace(remote_conn=SimpleNamespace(transport=SimpleNamespace(
        sock=SimpleNamespace(shutdown=shutdown))))
    with pytest.raises(ConnectionError) as caught:
        with owner._hold_active_io(session):
            owner.request_shutdown()
            raise failure

    assert caught.value is failure
    assert owner._active_io is None


def test_real_optical_owner_cancelled_io_finishes_cancelled_after_native_close(protected_optical, monkeypatch):
    from netconsole.backend import v2_product_fit_ap_optical_approval as product
    from netconsole.repositories.v2_persistent_collection_tasks import read_collection_task

    f = protected_optical
    owner = f.owner()
    owner._collector = None
    owner._credential_provider = lambda _target: None
    calls = []
    session = f.session
    session.remote_conn = SimpleNamespace(transport=SimpleNamespace(
        sock=SimpleNamespace(shutdown=lambda how: calls.append(("interrupt", how)))))

    def reply():
        owner.request_shutdown()
        raise OSError("synthetic cancelled command")

    session.on_read = reply

    @contextmanager
    def native_session(*args, **kwargs):
        assert kwargs["stop"] is owner._stop
        try:
            yield session
        finally:
            calls.append("close-confirmed")

    monkeypatch.setattr(product, "open_native_fit_ap_ssh_session", native_session)
    with pytest.raises(InterruptedError):
        owner.run()
    assert calls == [("interrupt", SHUT_RDWR), "close-confirmed"]
    with product._reserve_persistent_v2_collector(
        f.slot.target.reservation, approved_static_file_id=f.slot.static_file_id,
    ) as site:
        assert read_collection_task(site, owner.last_task_id).state == "CANCELLED"
    assert f.raw.read_bytes() == b""
    assert owner.shutdown_drained
