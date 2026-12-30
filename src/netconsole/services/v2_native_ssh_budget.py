"""Atomic outbound SSH slots for the native backend process."""

from collections.abc import Callable
from threading import BoundedSemaphore, Event, Lock

from netconsole.core.v2_collection_resources import ResourceBudget


_slots = BoundedSemaphore(ResourceBudget().max_connections)


def reserve_native_ssh_slot(stop: Event, *, wait: bool) -> Callable[[], None]:
    """Reserve before dialing and return an idempotent release for proven close."""
    slots = _slots
    while not stop.is_set():
        if slots.acquire(timeout=0.05 if wait else 0):
            if stop.is_set():
                slots.release()
                break
            released = False
            lock = Lock()

            def release():
                nonlocal released
                with lock:
                    if not released:
                        slots.release()
                        released = True

            return release
        if not wait:
            raise RuntimeError("native SSH connection budget unavailable")
    raise InterruptedError("native SSH connection wait cancelled")
