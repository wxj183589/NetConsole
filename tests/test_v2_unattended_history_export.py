from dataclasses import dataclass
import base64
import json

import pytest

from netconsole.backend.v2_unattended_history_export import build_v2_unattended_history_export
from netconsole.repositories.v2_persistent_collection_tasks import CollectionHistoryItem, CollectionTaskStatus


@dataclass(frozen=True)
class _Site:
    site_id: int = 19


def _history(*, outcome="OBSERVED", fact_count=2):
    return CollectionHistoryItem(
        101, 202, 19, "HEARTBEAT", 3, 4, 17, 13, "PRIMARY", 1_800_000_000_000_000_000,
        outcome, fact_count, "receipt-digest", "raw-file", "receipt-file", "raw/heartbeat.json",
    )


def _task(row, *, state="COMPLETED", outcome="OBSERVED", fact_count=2):
    return CollectionTaskStatus(row.task_id, row.session_id, row.operation, state, outcome, fact_count, row.observed_at_ns)


def _build(row=None, task=None, raw=b'{"heartbeat":true}'):
    row = row or _history()
    task = task or _task(row)
    return build_v2_unattended_history_export(
        _Site(), operation="HEARTBEAT", from_at="2027-01-15T00:00:00Z", before_at="2027-01-16T00:00:00Z",
        device_id=17, address_id=13,
        read_history=lambda *_a, **_k: (row,), read_task=lambda *_a, **_k: task,
        read_raw=lambda *_a, **_k: (row, raw),
    )


def test_export_reconciles_tasks_history_and_raw_and_keeps_raw_payload():
    payload = json.loads(_build())
    assert payload["evidence"] == "V2_TASKS_HISTORY_RAW_FACTS_RECONCILED"
    assert payload["interval"]["end_inclusive"] is False
    assert payload["items"][0]["task"]["state"] == "COMPLETED"
    assert base64.b64decode(payload["items"][0]["raw"]["payload_base64"]) == b'{"heartbeat":true}'


@pytest.mark.parametrize("row,task", [
    (_history(outcome="RAW_ONLY"), _task(_history(outcome="RAW_ONLY"), outcome="RAW_ONLY")),
    (_history(), _task(_history(), state="RAW_ONLY")),
    (_history(fact_count=2), _task(_history(fact_count=2), fact_count=1)),
])
def test_export_rejects_incomplete_tasks_or_facts(row, task):
    with pytest.raises(ValueError, match="不完整|不一致"):
        _build(row, task)


def test_export_rejects_invalid_or_oversized_scope():
    with pytest.raises(ValueError, match="非空"):
        build_v2_unattended_history_export(
            _Site(), operation="HEARTBEAT", from_at="2027-01-16T00:00:00Z", before_at="2027-01-15T00:00:00Z",
            device_id=17, address_id=13, read_history=lambda *_a, **_k: (), read_task=lambda *_a, **_k: None,
            read_raw=lambda *_a, **_k: (None, b""),
        )
    with pytest.raises(ValueError, match="Syslog"):
        build_v2_unattended_history_export(
            _Site(), operation="SYSLOG", from_at="2027-01-15T00:00:00Z", before_at="2027-01-16T00:00:00Z",
            device_id=17, address_id=13, read_history=lambda *_a, **_k: (), read_task=lambda *_a, **_k: None,
            read_raw=lambda *_a, **_k: (None, b""),
        )
