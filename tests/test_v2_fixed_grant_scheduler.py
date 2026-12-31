from types import SimpleNamespace

from netconsole.backend.v2_persistent_heartbeat import _HeartbeatProductOwner
from netconsole.core.v2_collection_scheduler import CollectionScheduler


class _DrainedHeartbeatApplication:
    drained = True
    state = "STOPPED"

    def stop(self):
        return True

    def request_shutdown(self):
        return None


def _owner(scheduler):
    factory = SimpleNamespace(site_id=7, device_id=11, run_id=99)
    owner = _HeartbeatProductOwner(factory, None, scheduler=scheduler)
    owner._start_native = lambda selection, scheduled_stop=None: (
        setattr(owner, "_application", _DrainedHeartbeatApplication()) or {"started": True}
    )
    return owner


def test_fixed_heartbeat_grant_submits_catalog_scheduler_ticket():
    scheduler = CollectionScheduler(max_active=1, max_queue=2)
    calls = []
    original_submit = scheduler.submit

    def submit(job_id, device_key, run, **kwargs):
        calls.append((job_id, device_key))
        return original_submit(job_id, device_key, run, **kwargs)

    scheduler.submit = submit
    try:
        owner = _owner(scheduler)
        assert owner.start(None) == {"started": True}
        assert calls == [("HEARTBEAT:7:11", "7:11")]
    finally:
        scheduler.shutdown()


def test_fixed_heartbeat_stop_confirms_native_and_scheduler_drain():
    scheduler = CollectionScheduler(max_active=1, max_queue=2)
    try:
        owner = _owner(scheduler)
        owner.start(None)
        result = owner.stop()
        assert result["drained"] is True
        budget = scheduler.budget_snapshot()
        assert budget["dispatched_slots"] == 0
        assert budget["pending_tickets"] == 0
    finally:
        scheduler.shutdown()


def test_fixed_quick_ping_route_contains_scheduler_dispatch():
    import inspect

    from netconsole.backend import v2_persistent_catalog

    source = inspect.getsource(v2_persistent_catalog.open_v2_persistent_catalog)
    assert 'operation="QUICK_PING"' in source
    assert "quick_ping_application_factory.device_id" in source
