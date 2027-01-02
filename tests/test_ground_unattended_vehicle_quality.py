import hashlib
import io
import json
from datetime import datetime, timedelta, timezone

import pytest

from netconsole.repositories.ground_probe_facts import (
    VEHICLE_QUALITY_GROUP_BY,
    GroundProbeFactsRepository,
)


START = datetime(2026, 12, 23, tzinfo=timezone.utc)


def _payload(rows: list[dict]) -> bytes:
    return b"".join(json.dumps(row).encode() + b"\n" for row in rows)


def _probe(*, role: str, target_ip: str, at: datetime, **values: object) -> dict:
    return {
        "report_schema": 2,
        "site_id": "test",
        "train_id": "train-001",
        "mr_id": f"mr-{role.lower()}",
        "mr_role": role,
        "target_ip": target_ip,
        "ts": at.isoformat(),
        "ok": True,
        "rtt_ms": 12,
        "line_id": "L1",
        "direction": "UP",
        "station_id": "station-1",
        "section_id": "section-1",
        "ap_id": "ap-1",
        "ac_received_at": at.isoformat(),
        "position_quality": "MATCHED",
        **values,
    }


def test_vehicle_quality_keeps_mr_identity_and_location_evidence(tmp_path):
    store = GroundProbeFactsRepository(tmp_path / "facts.sqlite", site_id="test")
    rows = [
        _probe(role="CT", target_ip="192.0.2.1", at=START),
        _probe(
            role="CW", target_ip="192.0.2.2", at=START + timedelta(seconds=30),
            ok=False, error="timeout", rtt_ms=None,
        ),
        _probe(
            role="CT", target_ip="192.0.2.1", at=START + timedelta(seconds=45),
            ac_received_at=(START + timedelta(minutes=1)).isoformat(),
        ),
    ]
    raw = _payload(rows)
    assert store.ingest(
        io.BytesIO(raw), source="heartbeat", segment_id="vehicle-1",
        sha256=hashlib.sha256(raw).hexdigest(),
    ) == 3

    report = store.vehicle_quality_report(
        start=START.isoformat(),
        end=(START + timedelta(minutes=1)).isoformat(),
    )

    assert report["schema"] == "ground_vehicle_quality_v2"
    assert report["group_by"] == VEHICLE_QUALITY_GROUP_BY
    assert report["location_evidence"] == {
        "located_probes": 2,
        "unlocated_probes": 1,
        "has_unlocated": True,
    }
    assert (report["page"], report["page_size"], report["total_rows"], report["has_more"]) == (1, 100, 3, False)
    assert {(row["target_ip"], row["mr_role"]) for row in report["rows"]} == {
        ("192.0.2.1", "CT"), ("192.0.2.2", "CW"),
    }
    unknown = next(row for row in report["rows"] if row["position_quality"] == "UNKNOWN")
    assert unknown["train_id"] == "train-001"
    assert unknown["mr_id"] == "mr-ct"
    assert unknown["direction"] == ""
    assert unknown["station_id"] == ""
    assert unknown["section_id"] == ""
    assert unknown["probe_total"] == 1
    assert unknown["loss"] == 0
    next_page = store.vehicle_quality_report(
        start=START.isoformat(), end=(START + timedelta(minutes=1)).isoformat(), page=2, page_size=1,
    )
    assert (next_page["page"], next_page["page_size"], next_page["total_rows"], next_page["has_more"]) == (2, 1, 3, True)
    assert len(next_page["rows"]) == 1


def test_vehicle_quality_rejects_invalid_page_bounds(tmp_path):
    store = GroundProbeFactsRepository(tmp_path / "facts.sqlite", site_id="test")
    with pytest.raises(ValueError, match="vehicle quality page"):
        store.vehicle_quality_report(
            start=START.isoformat(), end=(START + timedelta(minutes=1)).isoformat(), page=0,
        )
