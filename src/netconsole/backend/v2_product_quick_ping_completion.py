"""Persist evidence for one confirmed Quick Ping; never issue a read grant."""

from contextlib import ExitStack
import json

from netconsole.application.rail_transit.v2_integer_persistent_bootstrap import _write_marker_handle
from netconsole.application.rail_transit.v2_persistent_quick_ping_facts import PublishedQuickPingCompletion
from netconsole.backend.v2_product_quick_ping_approval import (
    _HISTORY_FIELDS, _decode_completed_quick_ping_approval,
)
from netconsole.storage.v2_catalog_operator_receipt import _hex
from netconsole.storage.v2_host_operator_approval import _MAX_PRODUCT_GRANT, _hold_product_grant

_WITNESS_FILENAME = "product-quick-ping-completion-witness.json"
_WITNESS_KIND = "netconsole-v2-product-quick-ping-completion-witness"
_INTENT_FILENAME = "product-quick-ping-completion-intent.json"
_INTENT_KIND = "netconsole-v2-product-quick-ping-completion-intent"
_INTENT_FIELDS = (_HISTORY_FIELDS - {"expected_facts_sha256"}) | {"destination_file_id"}


def persist_product_quick_ping_completion(selection, receipt, approval, completion, *, static_file_id: str) -> bool:
    """Write a single exact run into a preauthorized empty protected slot."""
    intent_opened = False
    try:
        with _hold_product_grant(
            selection, receipt, filename=_INTENT_FILENAME, kind=_INTENT_KIND, fields=_INTENT_FIELDS,
        ) as (intent, control), ExitStack() as writer:
            intent_opened = True
            if type(completion) is not PublishedQuickPingCompletion or (
                completion.admitted != approval.start.approved_admission
                or completion.launch_id != approval.launch_id or completion.probes != 3
            ):
                raise PermissionError("Quick Ping completion evidence differs from dispatch")
            witness = {key: intent[key] for key in _INTENT_FIELDS - {"destination_file_id"}}
            witness.update(kind=_WITNESS_KIND, expected_facts_sha256=completion.facts_sha256)
            scope = approval.start.scope
            bound = _decode_completed_quick_ping_approval(receipt, witness)
            if (
                bound.reservation != scope.reservation or bound.request != scope.approved_request
                or bound.admitted != completion.admitted or bound.prior_launch_id != completion.launch_id
                or bound.static_file_id != static_file_id
                or bound.tasks_file_id != scope.tasks_file_id or bound.history_file_id != approval.history_file_id
            ):
                raise PermissionError("Quick Ping completion intent differs from the completed run")
            destination_id = intent["destination_file_id"]
            if not _hex(destination_id, 32) or destination_id in {
                selection.location.file_id, receipt.root_file_id, bound.reservation.guard_file_id,
                bound.static_file_id, bound.tasks_file_id, bound.history_file_id,
                *(slot.directory_id for slot in approval.slots),
                *(identity for slot in approval.slots for identity in (slot.raw_file_id, slot.receipt_file_id)),
            }:
                raise PermissionError("Quick Ping completion requires an independent witness slot")
            handle, identity = control.api.open_checked(
                selection.location.directory / _WITNESS_FILENAME, writer,
                directory=False, read_control=True, raw_writer=True,
            )
            control.acl.check(handle, protected=False)
            if (
                f"{int(identity.volume):016x}" != control.volume_id
                or bytes(identity.file_id).hex() != destination_id
                or control.api.snapshot_length(handle, 0) != 0
            ):
                raise PermissionError("Quick Ping completion slot differs or is already occupied")
            payload = json.dumps(witness, sort_keys=True, separators=(",", ":")).encode()
            if len(payload) > _MAX_PRODUCT_GRANT:
                raise ValueError("Quick Ping completion witness exceeds the protected record limit")
            _write_marker_handle(handle, payload)
            control.api.rewind(handle)
            if control.api.read_snapshot(handle, control.api.snapshot_length(handle, len(payload))) != payload:
                raise RuntimeError("Quick Ping completion witness readback is unconfirmed")
            return True
    except FileNotFoundError:
        if intent_opened:
            raise
        return False
