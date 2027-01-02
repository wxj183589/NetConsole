"""Metric projection for verified V2-native MR Mesh-Link sessions."""

from dataclasses import dataclass
import re

from netconsole.repositories.v2_persistent_collection_tasks import CollectionHistoryItem
from netconsole.core.v2_integer_identity import encode_id


@dataclass(frozen=True, slots=True)
class NativeMrSessionMetricFact:
    """One RSSI metric projection from a persisted observation and its Raw lineage."""

    task_id: int
    session_id: int
    site_id: int
    source_id: int
    generation_id: int
    device_id: int
    address_id: int
    role: str
    observed_at_ns: int
    ordinal: int
    metric_name: str
    metric_value: int
    unit: str
    peer_mac: str
    bssid: str
    interface: str
    link_state: str
    radio_mode: str
    raw_receipt_sha256: str


def project_native_mr_session_metric_facts(
    item: CollectionHistoryItem, command: dict,
) -> tuple[NativeMrSessionMetricFact, ...]:
    """Project RSSI only from a fully reconciled, terminal native MR command."""
    if (
        type(item) is not CollectionHistoryItem
        or item.operation != "MR_MESH_LINK"
        or item.outcome != "OBSERVED"
        or item.fact_count is None
        or not 1 <= item.fact_count <= 256
        or type(command) is not dict
    ):
        raise ValueError("verified observed MR Mesh-Link history item required")

    expected = {
        "task_id": encode_id(item.task_id),
        "session_id": encode_id(item.session_id),
        "site_id": encode_id(item.site_id),
        "received_ns": str(item.observed_at_ns),
        "source_id": encode_id(item.source_id),
        "generation_id": encode_id(item.generation_id),
        "device_id": encode_id(item.device_id),
        "address_id": encode_id(item.address_id),
        "historical_role": item.role,
        "origin": "NATIVE_CAPTURE",
        "observation_semantics": "OBSERVATION_ONLY",
        "raw_receipt_sha256": item.raw_receipt_sha256,
    }
    if any(command.get(key) != value for key, value in expected.items()):
        raise ValueError("verified MR command lineage differs from the indexed task")
    if re.fullmatch(r"[0-9a-f]{64}", item.raw_receipt_sha256 or "") is None:
        raise ValueError("verified MR Raw receipt identity is missing")

    observations = command.get("observations")
    if type(observations) is not list or len(observations) != item.fact_count:
        raise ValueError("verified MR observations differ from the indexed fact count")

    facts = []
    for expected_ordinal, observation in enumerate(observations, 1):
        if (type(observation) is not dict or type(observation.get("ordinal")) is not int
                or observation["ordinal"] != expected_ordinal):
            raise ValueError("verified MR observation ordinal changed")
        value = observation.get("rssi")
        if type(value) is not int or not -256 <= value <= 256:
            raise ValueError("verified MR RSSI value is outside its parser contract")
        dimensions = tuple(observation.get(key) for key in (
            "peer_mac", "bssid", "interface", "reported_link_state", "radio_mode",
        ))
        if any(type(field) is not str for field in dimensions):
            raise ValueError("verified MR RSSI dimensions are incomplete")
        facts.append(NativeMrSessionMetricFact(
            task_id=item.task_id,
            session_id=item.session_id,
            site_id=item.site_id,
            source_id=item.source_id,
            generation_id=item.generation_id,
            device_id=item.device_id,
            address_id=item.address_id,
            role=item.role,
            observed_at_ns=item.observed_at_ns,
            ordinal=expected_ordinal,
            metric_name="reported_rssi",
            metric_value=value,
            unit="device-reported",
            peer_mac=dimensions[0],
            bssid=dimensions[1],
            interface=dimensions[2],
            link_state=dimensions[3],
            radio_mode=dimensions[4],
            raw_receipt_sha256=item.raw_receipt_sha256,
        ))
    return tuple(facts)


__all__ = ["NativeMrSessionMetricFact", "project_native_mr_session_metric_facts"]
