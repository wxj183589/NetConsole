"""Isolated C202 timing probe: no DB, devices, sockets or Product startup."""
from dataclasses import replace
from threading import RLock
from time import perf_counter, sleep
from types import SimpleNamespace
import argparse
import json

from netconsole.backend.v2_product_ac_resource_batch import ProductAcResourceBatch
from netconsole.backend.v2_product_runtime_ac_resources import ProductRuntimeAcResourceCoordinator
from netconsole.repositories.v2_persistent_collection_tasks import CollectionHistoryItem


def exercise(count, delay, retry_success):
    coordinator = object.__new__(ProductRuntimeAcResourceCoordinator)
    coordinator._lock = RLock()
    coordinator._prepared = {}
    coordinator._admission = SimpleNamespace(enrollment=SimpleNamespace(site_id=1))
    coordinator.operation = 'AC_FIT_AP_RESOURCES'
    coordinator._stopping = False
    batch = coordinator.batch = ProductAcResourceBatch(coordinator, None, lambda: True)
    batch._group, batch._status = 'a' * 32, 'partial'
    calls = []
    evidence = CollectionHistoryItem(11, 12, 1, coordinator.operation, 2, 3, 9, 10,
                                     'PRIMARY', 42, 'OBSERVED', 1, 'a'*64,
                                     'b'*32, 'c'*32, 'ac_fit_ap_resources/session-12/1.raw')
    for i in range(count):
        item = replace(evidence, task_id=11+i, session_id=12+i, device_id=9+i, address_id=10+i)
        def readback(item=item):
            calls.append(item.task_id)
            sleep(delay)
            if retry_success:
                return item
            raise PermissionError('synthetic unavailable evidence')
        owner = SimpleNamespace(recover_dispatch_result=readback)
        batch._rows.append(dict(ac_id=str(item.device_id), address_id=str(item.address_id),
                                role=item.role, task_id=str(item.task_id), session_id=str(item.session_id),
                                state='readback_unconfirmed', raw_receipt_sha256=None, fact_count=None))
        batch._observed_readback[i] = owner, item, item.fact_count, item.raw_receipt_sha256
    t = perf_counter()
    coordinator.request_shutdown()
    request = perf_counter()-t
    first_calls = len(calls)
    pending = len(batch._observed_readback)
    t = perf_counter()
    drained = coordinator.shutdown_drained
    polling = perf_counter()-t
    assert first_calls == count
    assert pending == (0 if retry_success else count)
    assert len(calls)-first_calls == (0 if retry_success else count)
    assert drained
    # The synthetic terminal owners have no native resources to release.
    # Unavailable readback remains explicitly unconfirmed, never promoted.
    assert all(row['state'] == ('observed' if retry_success else 'readback_unconfirmed') for row in batch._rows)
    return dict(rows=count, injected_seconds_per_read=delay, retry_success=retry_success,
                shutdown_seconds=round(request, 4), poll_seconds=round(polling,4),
                shutdown_reads=first_calls, poll_reads=len(calls)-first_calls,
                pending_after_shutdown=pending, drained=drained)


if __name__ == '__main__':
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument('--count', type=int, default=40)
    args.add_argument('--delay', type=float, default=0.18)
    p = args.parse_args()
    if not 0 <= p.count <= 1000 or not 0 <= p.delay <= 1:
        args.error('count 0..1000 and delay 0..1 only')
    for n, delay, ok in [(0, 0, False), (p.count, p.delay, True), (p.count, p.delay, False)]:
        print(json.dumps(exercise(n, delay, ok)), flush=True)
