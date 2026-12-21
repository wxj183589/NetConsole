"""H2 synthetic checks for the mounted integer TEST owner seam."""

from threading import Event

import pytest

from netconsole.application.rail_transit.v2_integer_managed_owner import (
    IntegerManagedOwner, IntegerManagedProfile, IntegerManagedTask, IntegerManagedTestManifest,
)


@pytest.fixture
def manifest_raw(monkeypatch):
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "test")
    monkeypatch.setenv("NETCONSOLE_STORAGE_MODE", "isolated_test")
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    monkeypatch.setenv("NETCONSOLE_COLLECTION_MODE", "disabled")
    return {
        "site_id": 1, "task_id": 2, "session_id": 3, "source_id": 4,
        "generation_id": 5, "device_id": 6, "address_id": 7,
        "task": "quick_ping", "profile": "quick_ping", "role": "PRIMARY",
        "launch_id": "launch", "start_capability": "a" * 48,
    }


def _manifest(raw):
    return IntegerManagedTestManifest.from_raw(
        raw,
        launch_id="launch",
        session_token="s" * 32,
        expected_task=IntegerManagedTask.QUICK_PING,
        expected_profile=IntegerManagedProfile.QUICK_PING,
    )


def test_manifest_requires_typed_profile_and_canonical_ids(manifest_raw):
    manifest = _manifest(manifest_raw)
    assert (manifest.task, manifest.profile, manifest.source_id, manifest.role) == (
        IntegerManagedTask.QUICK_PING, IntegerManagedProfile.QUICK_PING, 4, "PRIMARY",
    )

    cross_profile = {**manifest_raw, "profile": "heartbeat"}
    with pytest.raises(ValueError, match="task/profile"):
        _manifest(cross_profile)

    invalid_id = {**manifest_raw, "task_id": 0}
    with pytest.raises(ValueError, match="resource IDs"):
        _manifest(invalid_id)


def test_bad_authority_is_rejected_before_capture_or_thread_spawn(manifest_raw):
    called = []
    owner = IntegerManagedOwner(
        _manifest(manifest_raw),
        capture=lambda: called.append("capture"),
        stop=lambda: None,
        child_exit_confirmed=lambda: True,
        on_completed=lambda _result: None,
        on_failed=lambda _error: "FAILED",
        thread_name="h2-test-owner",
    )

    with pytest.raises(PermissionError, match="authority"):
        owner.start(["d" * 48])
    assert called == [] and owner.snapshot().state == "READY"


def test_shutdown_records_cancellation_and_confirms_child_drain(manifest_raw):
    started = Event()
    stopped = Event()

    def capture():
        started.set()
        assert stopped.wait(2)
        raise RuntimeError("synthetic cancellation")

    owner = IntegerManagedOwner(
        _manifest(manifest_raw),
        capture=capture,
        stop=stopped.set,
        child_exit_confirmed=lambda: True,
        on_completed=lambda _result: None,
        on_failed=lambda _error: "CANCELLED",
        thread_name="h2-test-owner",
    )
    owner.start(["a" * 48])
    assert started.wait(2)
    assert owner.stop_and_join()
    assert owner.snapshot().state == "CANCELLED"
    assert not owner.snapshot().drain_unconfirmed


def test_shutdown_keeps_unconfirmed_drain_evidence(manifest_raw):
    owner = IntegerManagedOwner(
        _manifest(manifest_raw),
        capture=lambda: None,
        stop=lambda: None,
        child_exit_confirmed=lambda: False,
        on_completed=lambda _result: None,
        on_failed=lambda _error: "FAILED",
        thread_name="h2-test-owner",
    )
    owner.start(["a" * 48])
    assert not owner.stop_and_join()
    assert owner.snapshot().drain_unconfirmed

def test_implicit_old_manifest_is_only_for_explicitly_approved_quick_ping_mount(manifest_raw):
    raw = {key: value for key, value in manifest_raw.items() if key not in {"task", "profile"}}
    with pytest.raises(ValueError, match="manifest"):
        _manifest(raw)
    owner = IntegerManagedTestManifest.from_raw(
        raw, launch_id="launch", session_token="s" * 32,
        expected_task=IntegerManagedTask.QUICK_PING, expected_profile=IntegerManagedProfile.QUICK_PING,
        allow_existing_quick_ping_manifest=True,
    )
    assert owner.task is IntegerManagedTask.QUICK_PING and owner.profile is IntegerManagedProfile.QUICK_PING
    with pytest.raises(ValueError, match="manifest"):
        IntegerManagedTestManifest.from_raw(
            raw, launch_id="launch", session_token="s" * 32,
            expected_task=IntegerManagedTask.HEARTBEAT, expected_profile=IntegerManagedProfile.HEARTBEAT,
            allow_existing_quick_ping_manifest=True,
        )
