from concurrent.futures import CancelledError

import pytest

from netconsole.backend.v2_persistent_collection_admission import (
    CatalogCollectionNotStarted,
    run_catalog_collection,
)
from netconsole.core.v2_collection_resources import Pressure, ResourceAction
from netconsole.core.v2_collection_scheduler import CollectionScheduler


def test_catalog_classifies_stop_during_preflight_as_not_started():
    owner_token = object()
    probes = 0

    def probe():
        nonlocal probes
        probes += 1
        if probes == 2:
            assert scheduler.cancel_owned("SWITCH_LLDP:7:11", owner_token)
        return Pressure(ResourceAction.NORMAL, ())

    def run():
        pytest.fail("cancelled ticket started its owner")

    scheduler = CollectionScheduler(max_active=1, resource_probe=probe)
    try:
        with pytest.raises(CatalogCollectionNotStarted, match="collection admission stopped before start"):
            run_catalog_collection(scheduler, operation="SWITCH_LLDP", site_id=7, device_id=11,
                                   lease_active=lambda: True, run=run, owner_token=owner_token)
        assert scheduler.job_state("SWITCH_LLDP:7:11") is None
        assert run_catalog_collection(scheduler, operation="SWITCH_LLDP", site_id=7, device_id=11,
                                      lease_active=lambda: True, run=lambda: {"started": True}) == {"started": True}
    finally:
        scheduler.shutdown()


def test_catalog_preserves_cancellation_raised_by_started_owner():
    failure = CancelledError("owner cancelled after start")

    def run():
        raise failure

    scheduler = CollectionScheduler(max_active=1)
    try:
        with pytest.raises(CancelledError) as caught:
            run_catalog_collection(scheduler, operation="SWITCH_LLDP", site_id=7, device_id=11,
                                   lease_active=lambda: True, run=run)
        assert caught.value is failure
    finally:
        scheduler.shutdown()
