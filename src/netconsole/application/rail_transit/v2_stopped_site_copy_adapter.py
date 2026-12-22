"""Bind the stopped-site-copy lease to one already registered site writer.

The product owner supplies the task/collector lifecycle. This adapter does not
discover global tasks, recover another process, or create a second native guard.
"""

from __future__ import annotations

from contextlib import AbstractContextManager
from typing import Protocol

from netconsole.application.rail_transit.v2_integer_persistent_collector_lease import ApprovedV2CollectorReservation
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
    lifecycle. The reservation binds the exact approved source and guard; the
    copy preparation acquires the guard's single native read pin after close.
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
        or source.approved_data_root_file_id != enrollment.approved_root_file_id
    ):
        raise ValueError("stopped site copy source does not bind the collector reservation")
    required = ("writer", "stop", "drain", "close", "release")
    if any(not callable(getattr(owner, name, None)) for name in required):
        raise ValueError("stopped site copy requires the registered writer lifecycle")

    def close_owner() -> bool:
        return owner.close() is True

    def release_owner() -> bool:
        return owner.release() is True

    return StoppedSiteCopyLifecycle(
        source,
        stop=owner.stop,
        drain=owner.drain,
        close=close_owner,
        release=release_owner,
        writer=owner.writer,
    )


__all__ = ["RegisteredStoppedSiteWriter", "bind_stopped_site_copy_lifecycle"]
