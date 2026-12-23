"""Formal Catalog admission for finite, separately Host-approved collectors."""

from collections.abc import Callable, Iterator
from concurrent.futures import CancelledError, TimeoutError
from contextlib import contextmanager
from threading import Event
from time import monotonic

from fastapi import HTTPException

from netconsole.core.v2_collection_scheduler import CollectionScheduler, ScheduleAdmission

_RAW_LIMIT = 4 * 1024 * 1024
_QUEUE_START_SECONDS = 5
_NO_STORE = {"Cache-Control": "no-store"}


@contextmanager
def open_catalog_collection_scheduler(*, runtime_shared: bool = False) -> Iterator[CollectionScheduler]:
    # Legacy grants keep one finite worker. The enrolled parent-native
    # broker supports two device owners, independent Raw slots, and a short
    # SQLite transaction gate. Unconverted finite owners retain an exclusive
    # scheduler barrier until their full native writer path is verified.
    scheduler = CollectionScheduler(max_active=2 if runtime_shared else 1, max_queue=4,
                                    raw_budget_bytes=4 * _RAW_LIMIT)
    try:
        yield scheduler
    finally:
        scheduler.shutdown()


def catalog_collection_job_id(operation: str, site_id: int, device_id: int) -> str:
    return f"{operation}:{site_id}:{device_id}"


def run_catalog_collection(
    scheduler: CollectionScheduler, *, operation: str, site_id: int, device_id: int,
    lease_active: Callable[[], bool], run: Callable[[], dict],
) -> dict:
    """Dispatch only after route and Host scope validation; join started work.

    The owner still independently checks its protected grant, credentials,
    durable Tasks/Raw and native reservations. The scheduler supplies no such
    authority. Expire a pending request without beginning a hidden collection;
    once running, always await the owner's actual outcome.
    """
    deadline = monotonic() + _QUEUE_START_SECONDS
    job_id = catalog_collection_job_id(operation, site_id, device_id)

    def dispatch(stop: Event) -> dict:
        if stop.is_set() or monotonic() >= deadline or not lease_active():
            raise HTTPException(503, "collection admission expired or stopped before start", headers=_NO_STORE)
        return run()

    admission, future = scheduler.submit(
        job_id, f"{site_id}:{device_id}", dispatch, estimated_raw_bytes=_RAW_LIMIT,
        exclusive=operation != "QUICK_PING",
    )
    if admission != ScheduleAdmission.ACCEPTED or future is None:
        raise HTTPException(503, "collection admission unavailable", headers=_NO_STORE)
    try:
        try:
            return future.result(timeout=max(0.0, deadline - monotonic()))
        except TimeoutError:
            if scheduler.cancel_pending(job_id, future):
                raise HTTPException(503, "collection queue start deadline exceeded", headers=_NO_STORE) from None
            # It has started or already reached terminal state. A caller
            # deadline cannot be used as proof of a drained owner or lost Raw.
            return future.result()
    except CancelledError:
        raise HTTPException(503, "collection admission stopped before start", headers=_NO_STORE) from None
