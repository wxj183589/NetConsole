"""Bind the stopped-site-copy lease to one already registered site writer.

The product owner supplies the task/collector lifecycle. This adapter does not
discover global tasks, recover another process, or create a second native guard.
"""

from __future__ import annotations

from contextlib import AbstractContextManager, ExitStack
from typing import Protocol

from netconsole.application.rail_transit.v2_integer_persistent_collector_lease import (
    ApprovedV2CollectorReservation, _reserve_persistent_v2_collector,
)
from netconsole.repositories.v2_integer_site_copy_source import (
    StoppedSiteCopyLifecycle, TrustedStoppedSiteCopySource,
)


class RegisteredStoppedSiteWriter(Protocol):
    """The existing site-scoped owner contract required by stopped copy."""

    def writer(self, kind: str) -> AbstractContextManager[None]: ...

    def stop(self) -> bool: ...

    def drain(self) -> bool: ...

    def close(self) -> bool: ...

    def release(self) -> bool: ...


def bind_stopped_site_copy_lifecycle(
    source: TrustedStoppedSiteCopySource,
    reservation: ApprovedV2CollectorReservation,
    owner: RegisteredStoppedSiteWriter,
) -> StoppedSiteCopyLifecycle:
    """Create the copy lifecycle from the current registered writer owner.

    ``owner.writer`` is used by every task/collector writer through the returned
    lifecycle. The existing native collector reservation is acquired only after
    stop, drain and close have all returned ``True`` and held through the copy.
    """
    if type(source) is not TrustedStoppedSiteCopySource:
        raise ValueError("stopped site copy requires an approved source")
    if type(reservation) is not ApprovedV2CollectorReservation:
        raise ValueError("stopped site copy requires the existing collector reservation")
    enrollment = reservation.enrollment
    if (
        source.site_id != enrollment.site_id
        or source.directory != enrollment.root / str(source.site_id)
        or source.source_volume_id != enrollment.approved_root_volume_id
        or source.approved_guard_file_id != reservation.guard_file_id
    ):
        raise ValueError("stopped site copy source does not bind the collector reservation")
    required = ("writer", "stop", "drain", "close", "release")
    if any(not callable(getattr(owner, name, None)) for name in required):
        raise ValueError("stopped site copy requires the registered writer lifecycle")

    native_guard: ExitStack | None = None

    def close_owner_and_hold_guard() -> bool:
        nonlocal native_guard
        if owner.close() is not True:
            return False
        held = ExitStack()
        try:
            held.enter_context(_reserve_persistent_v2_collector(reservation))
        except BaseException:
            held.close()
            raise
        native_guard = held
        return True

    def release_owner_and_guard() -> bool:
        nonlocal native_guard
        held = native_guard
        if held is None:
            return False
        native_guard = None
        held.close()
        return owner.release() is True

    return StoppedSiteCopyLifecycle(
        source,
        stop=owner.stop,
        drain=owner.drain,
        close=close_owner_and_hold_guard,
        release=release_owner_and_guard,
        writer=owner.writer,
    )


__all__ = ["RegisteredStoppedSiteWriter", "bind_stopped_site_copy_lifecycle"]
