from __future__ import annotations

from datetime import datetime, timezone

import pytest

from netconsole.repositories.ac_repository import AcRepository
from netconsole.services import h3c_ac_collect_service, h3c_collect_service, h3c_optical_refresh_service
from netconsole.services.rail_transit import trackside_optical_collection


@pytest.mark.parametrize(
    "producer",
    [
        h3c_ac_collect_service._now,
        h3c_collect_service._now,
        h3c_optical_refresh_service._now,
        AcRepository._now,
        trackside_optical_collection._now,
    ],
)
def test_collection_timestamps_are_explicit_utc(producer) -> None:
    value = producer()
    parsed = datetime.fromisoformat(value)
    assert parsed.tzinfo is not None
    assert parsed.utcoffset() == timezone.utc.utcoffset(parsed)
