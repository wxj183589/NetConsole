"""C202 recovery: only explicit readback touches already-drained evidence."""
from dataclasses import replace
from threading import Event, RLock, Thread
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from netconsole.backend.v2_product_ac_resource_batch import ProductAcResourceBatch
from netconsole.backend.v2_product_runtime_ac_resources import ProductRuntimeAcResourceCoordinator
from netconsole.repositories.v2_persistent_collection_tasks import CollectionHistoryItem


def setup_pending(count=2):
    owner = object.__new__(ProductRuntimeAcResourceCoordinator)
    owner._lock = RLock()
    owner._prepared = {}
    owner._stopping = False
    owner.operation = 'AC_FIT_AP_RESOURCES'
    owner._admission = SimpleNamespace(enrollment=SimpleNamespace(site_id=1))
    batch = owner.batch = ProductAcResourceBatch(owner, None, lambda: True)
    batch._group, batch._status = 'a'*32, 'partial'
    evidence = CollectionHistoryItem(11, 12, 1, owner.operation, 2, 3, 9, 10, 'PRIMARY',
                                     42, 'OBSERVED', 1, 'a'*64, 'b'*32, 'c'*32, 'raw/session-12/1.raw')
    readers = []
    for i in range(count):
        item = replace(evidence, task_id=11+i, session_id=12+i, device_id=9+i, address_id=10+i)
        reader = Mock(return_value=item)
        readers.append(reader)
        batch._rows.append(dict(ac_id=str(item.device_id), address_id=str(item.address_id), role=item.role,
                                task_id=str(item.task_id), session_id=str(item.session_id),
                                state='readback_unconfirmed', raw_receipt_sha256=None, fact_count=None))
        batch._observed_readback[i] = SimpleNamespace(recover_dispatch_result=reader), item, 1, item.raw_receipt_sha256
    return owner, batch, readers


def test_shutdown_and_repeated_poll_never_retry_already_drained_evidence():
    owner, batch, readers = setup_pending(40)
    owner.request_shutdown()
    assert sum(r.call_count for r in readers) == 0
    for _ in range(3):
        assert owner.shutdown_drained
        assert batch.recover_drain(batch._group)
    assert sum(r.call_count for r in readers) == 0
    assert len(batch._observed_readback) == 40
    assert all(row['state'] == 'readback_unconfirmed' for row in batch._rows)


def test_explicit_recovery_is_single_attempt_fair_and_keeps_mismatch_unconfirmed():
    _, batch, readers = setup_pending()
    readers[0].side_effect = PermissionError('evidence unavailable')
    assert batch.recover(batch._group)
    assert [r.call_count for r in readers] == [1, 0]
    assert batch._rows[0]['state'] == 'readback_unconfirmed'
    assert batch.recover(batch._group)
    assert [r.call_count for r in readers] == [1, 1]
    assert batch._rows[1]['state'] == 'observed'
    assert batch._rows[1]['raw_receipt_sha256'] == 'a'*64
    readers[0].side_effect = None
    exact = readers[0].return_value
    readers[0].return_value = replace(exact, generation_id=99)
    assert batch.recover(batch._group)
    assert batch._rows[0]['state'] == 'readback_unconfirmed'
    readers[0].return_value = exact
    assert batch.recover(batch._group)
    assert batch._rows[0]['state'] == 'observed'
    assert not batch._observed_readback


def test_readback_in_flight_does_not_block_physical_drain_poll_or_duplicate_read():
    owner, batch, readers = setup_pending()
    entered, release, done = Event(), Event(), Event()
    result = readers[0].return_value
    failures = []
    def slow():
        entered.set()
        assert release.wait(5)
        return result
    readers[0].side_effect = slow
    def run():
        try:
            assert batch.recover(batch._group)
        except BaseException as e:
            failures.append(e)
        finally:
            done.set()
    thread = Thread(target=run)
    thread.start()
    try:
        assert entered.wait(2)
        owner.request_shutdown()
        assert batch.recover_drain(batch._group)
        assert not owner.shutdown_drained  # launched readback still holds resources
        assert batch.recover(batch._group)
        assert [r.call_count for r in readers] == [1, 0]
        assert not done.is_set()
    finally:
        release.set()
        thread.join(6)
    assert done.is_set() and not failures
    assert batch._rows[0]['state'] == 'observed'
    assert batch._rows[1]['state'] == 'readback_unconfirmed'
    assert owner.shutdown_drained
    assert batch.recover(batch._group)
    assert [r.call_count for r in readers] == [1, 0]


def test_true_parked_drain_cannot_be_overridden_by_observed_readback():
    owner, batch, readers = setup_pending()
    batch._rows.append(dict(ac_id='999', state='drain_unconfirmed'))
    batch._parked[2] = object()
    batch._status = 'drain_unconfirmed'
    owner.recover_parked_owner = Mock(return_value=None)
    assert not batch.recover(batch._group)
    assert batch._rows[0]['state'] == 'observed'
    owner.request_shutdown()
    assert not owner.shutdown_drained
    assert batch._rows[2]['state'] == 'drain_unconfirmed'
    assert batch._parked


def test_wrong_batch_id_cannot_retry_or_change_scope():
    _, batch, readers = setup_pending()
    with pytest.raises(PermissionError):
        batch.recover('b'*32)
    with pytest.raises(PermissionError):
        batch.recover_drain('b'*32)
    assert sum(r.call_count for r in readers) == 0
