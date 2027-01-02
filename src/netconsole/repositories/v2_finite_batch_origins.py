"""Exact member identity shared by ordinary finite collection batches."""

from dataclasses import dataclass
from hashlib import sha256
import json

from netconsole.storage.v2_catalog_operator_receipt import _hex


@dataclass(frozen=True, slots=True)
class FiniteBatchOrigin:
    batch_id: str
    position: int
    selected_count: int

    def __post_init__(self):
        if (not _hex(self.batch_id, 32) or type(self.position) is not int
                or type(self.selected_count) is not int or not 1 <= self.position <= self.selected_count <= 1000):
            raise ValueError("invalid ordinary collection batch identity")


def batch_origin_proof(admission, address, launch_id, origin, *target_context):
    values = (
        admission.site_id, admission.operation, launch_id, origin.batch_id, origin.position, origin.selected_count,
        admission.task_id, admission.session_id, admission.source_id, admission.generation_id,
        admission.device_id, admission.address_id, admission.role, address, *target_context,
    )
    return sha256(json.dumps(values, separators=(",", ":")).encode("ascii")).hexdigest()
