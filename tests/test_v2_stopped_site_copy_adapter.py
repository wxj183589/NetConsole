"""The stopped-site-copy hook binds one registered owner to an approved guard."""

from contextlib import contextmanager, nullcontext
from dataclasses import replace
import pytest

from netconsole.application.rail_transit import v2_stopped_site_copy_adapter as adapter
from netconsole.repositories.v2_integer_site_copy_source import TrustedStoppedSiteCopySource
from netconsole.repositories.v2_persistent_catalog import TrustedV2CatalogEnrollment
from netconsole.application.rail_transit.v2_integer_persistent_collector_lease import (
    ApprovedV2CollectorReservation,
)


@pytest.fixture
def binding(tmp_path):
    root = tmp_path / "catalog"
    directory = root / "8"
    directory.mkdir(parents=True)
    source = TrustedStoppedSiteCopySource(
        directory, 8, "a" * 16, "b" * 32, "c" * 32, approved_data_root_file_id="e" * 32,
    )
    enrollment = TrustedV2CatalogEnrollment(
        root, 8, "d" * 64, "a" * 16, "e" * 32, "f" * 64,
    )
    reservation = ApprovedV2CollectorReservation(enrollment, source.approved_guard_file_id)
    events = []
    active = set()

    class RegisteredOwner:
        def writer(self, kind):
            @contextmanager
            def held():
                events.append(f"writer:{kind}:open")
                active.add(kind)
                try:
                    yield
                finally:
                    active.remove(kind)
                    events.append(f"writer:{kind}:close")

            return held()

        def stop(self):
            events.append("stop")
            return True

        def drain(self):
            events.append("drain")
            return True

        def close(self):
            events.append("close")
            return True

        def release(self):
            events.append("release")
            return True

    owner = RegisteredOwner()

    lifecycle = adapter.bind_stopped_site_copy_lifecycle(source, reservation, owner)
    return source, lifecycle, events, active


def test_binding_delegates_registered_writers_and_lifecycle(binding):
    source, lifecycle, events, active = binding

    with lifecycle.writer("task"):
        assert active == {"task"}
    with lifecycle.writer("collector"):
        assert active == {"collector"}

    with lifecycle.hold_stopped_owner() as evidence:
        assert evidence.site_id == source.site_id
        assert evidence.source_file_id == source.source_file_id
        with pytest.raises(RuntimeError, match="not accepting writers"):
            with lifecycle.writer("task"):
                pytest.fail("a stopped copy admitted a new registered writer")

    assert not active
    assert events == [
        "writer:task:open", "writer:task:close",
        "writer:collector:open", "writer:collector:close",
        "stop", "drain", "close", "release",
    ]


def test_binding_does_not_claim_positive_stop_with_an_active_registered_writer(binding):
    _source, lifecycle, events, active = binding

    with lifecycle.writer("collector"):
        with pytest.raises(RuntimeError, match="still has active writers"):
            with lifecycle.hold_stopped_owner():
                pytest.fail("active writer was treated as drained")
        assert active == {"collector"}

    assert events[:2] == ["writer:collector:open", "stop"]
    assert "native-guard:open" not in events and "release" not in events


def test_binding_rejects_source_not_bound_to_existing_reservation(binding):
    source, _lifecycle, _events, _active = binding
    other = TrustedStoppedSiteCopySource(
        source.directory.with_name("9"), source.site_id + 1,
        source.source_volume_id, source.source_file_id, source.approved_guard_file_id,
    )
    with pytest.raises(ValueError, match="does not bind"):
        adapter.bind_stopped_site_copy_lifecycle(other, _reservation(binding), _owner(binding))


@pytest.mark.parametrize("root_file_id", [None, "f" * 32])
def test_binding_requires_exact_approved_data_root_identity(binding, root_file_id):
    source, _lifecycle, _events, _active = binding
    unbound = replace(source, approved_data_root_file_id=root_file_id)
    with pytest.raises(ValueError, match="does not bind"):
        adapter.bind_stopped_site_copy_lifecycle(unbound, _reservation(binding), _owner(binding))


def _reservation(binding):
    # The fixture keeps the public lifecycle result intentionally small; this
    # helper only recreates the independently approved reservation for the
    # negative binding test.
    source = binding[0]
    root = source.directory.parent
    enrollment = TrustedV2CatalogEnrollment(root, source.site_id, "d" * 64, "a" * 16, "e" * 32, "f" * 64)
    return ApprovedV2CollectorReservation(enrollment, source.approved_guard_file_id)


def _owner(binding):
    del binding

    class Owner:
        def writer(self, _kind):
            return nullcontext()

        stop = drain = close = release = lambda self: True

    return Owner()
