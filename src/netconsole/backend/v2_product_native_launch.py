"""Consume one independently staged product launch, never issue collector authority."""

from contextlib import ExitStack
from hashlib import sha256
import json
from time import time

from netconsole.application.rail_transit.v2_integer_persistent_bootstrap import _write_marker_handle
from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object
from netconsole.application.rail_transit.v2_persistent_syslog_raw_run import _create_file
from netconsole.storage.v2_catalog_operator_receipt import ApprovedCatalogReceipt, ApprovedCatalogSelection, _hex
from netconsole.storage.v2_host_operator_approval import _hold_product_grant

_FILENAME = "product-native-launch-intent.json"
_KIND = "netconsole-v2-product-native-launch-intent"
_FIELDS = {
    "kind", "schema", "site_id", "root_volume_id", "root_file_id", "ready_marker_sha256",
    "static_snapshot_sha256", "launch_id", "issued_at_unix", "expires_at_unix",
}
_LIMIT = 2048


def _canonical(value: dict) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _require_current(record: dict) -> None:
    issued, expires = record["issued_at_unix"], record["expires_at_unix"]
    if (
        type(issued) is not int or type(expires) is not int
        or not 0 < expires - issued <= 900 or not issued <= time() < expires
    ):
        raise PermissionError("native launch intent is not currently valid")



def _consumed_bytes(receipt, launch, record):
    return _canonical({
        "kind": "netconsole-v2-product-native-launch-consumed-proof", "schema": 1,
        "site_id": str(receipt.site_id), "launch_id": launch,
        "intent_sha256": sha256(_canonical(record)).hexdigest(),
        "root_volume_id": receipt.root_volume_id, "root_file_id": receipt.root_file_id,
    })


def _closed_bytes(receipt, launch, record, consumed):
    return _canonical({
        "kind": "netconsole-v2-product-native-launch-closed-proof", "schema": 1,
        "site_id": str(receipt.site_id), "launch_id": launch,
        "intent_sha256": sha256(_canonical(record)).hexdigest(),
        "consumed_sha256": sha256(consumed).hexdigest(),
        "root_volume_id": receipt.root_volume_id, "root_file_id": receipt.root_file_id,
    })


def persist_product_native_launch_closed(selection, receipt, launch_id):
    """Private managed Host callback after positive owned shutdown and lease exit.

    No operator command or renderer route issues this proof. A missing,
    malformed or incomplete consumed marker must never certify clean closure.
    """
    with _hold_product_grant(selection, receipt, filename=_FILENAME, kind=_KIND, fields=_FIELDS) as (
        record, control,
    ), ExitStack() as readers:
        if (
            not _hex(launch_id, 32) or launch_id == "0"*32 or record["launch_id"] != launch_id
            or record["static_snapshot_sha256"] != receipt.static_snapshot_sha256
            or receipt.root.is_relative_to(selection.location.directory)
            or selection.location.directory.is_relative_to(receipt.root)
            or (receipt.root_volume_id, receipt.root_file_id) == (control.volume_id, control.file_id)
        ):
            raise PermissionError("native close scope differs from original launch")
        consumed_path = selection.location.directory / f"product-native-launch-{launch_id}-consumed.proof"
        handle, consumed_id = _pin_raw_object(control, consumed_path, readers)
        consumed = control.api.read_snapshot(handle, control.api.snapshot_length(handle, _LIMIT))
        if consumed != _consumed_bytes(receipt, launch_id, record):
            raise PermissionError("native launch consumption proof changed")
        data = _closed_bytes(receipt, launch_id, record, consumed)
        path = selection.location.directory / f"product-native-launch-{launch_id}-closed.proof"
        with ExitStack() as writers:
            handle, identity = _create_file(
                control, path, writers, {selection.location.file_id, receipt.root_file_id, consumed_id},
            )
            _write_marker_handle(handle, data)
        handle, reopened = _pin_raw_object(control, path, readers)
        if reopened != identity or control.api.read_snapshot(
            handle, control.api.snapshot_length(handle, _LIMIT),
        ) != data:
            raise PermissionError("native launch close proof readback unconfirmed")

def consume_product_native_launch(
    selection: ApprovedCatalogSelection, receipt: ApprovedCatalogReceipt,
) -> str | None:
    """Select only an immutable, independently authorized launch identity.

    A missing, expired, malformed, already consumed or uncertain intent never
    enables launch-bound collectors. An occupied proof is never overwritten,
    even when a prior publication was interrupted. This record neither issues
    a collector grant nor gives authority to start any collector.
    """
    try:
        with (
            _hold_product_grant(selection, receipt, filename=_FILENAME, kind=_KIND, fields=_FIELDS) as (
                record, control,
            ),
            ExitStack() as readers,
        ):
            launch = record["launch_id"]
            if (
                not _hex(launch, 32) or launch == "0" * 32
                or record["static_snapshot_sha256"] != receipt.static_snapshot_sha256
                or receipt.root.is_relative_to(selection.location.directory)
                or selection.location.directory.is_relative_to(receipt.root)
                or (receipt.root_volume_id, receipt.root_file_id) == (control.volume_id, control.file_id)
            ):
                raise PermissionError("native launch intent differs from exact enrolled site")
            _require_current(record)
            data = _consumed_bytes(receipt, launch, record)
            if len(data) > _LIMIT:
                raise ValueError("native launch proof too large")
            # Scope the marker to the launch, not the site or variation of
            # the intent. CREATE_NEW is the one-use claim across processes.
            path = selection.location.directory / f"product-native-launch-{launch}-consumed.proof"
            with ExitStack() as writers:
                handle, identity = _create_file(
                    control, path, writers, {selection.location.file_id, receipt.root_file_id},
                )
                _write_marker_handle(handle, data)
            handle, reopened = _pin_raw_object(control, path, readers)
            if (
                reopened != identity or control.api.read_snapshot(
                    handle, control.api.snapshot_length(handle, _LIMIT),
                ) != data
            ):
                raise ValueError("native launch consumed proof readback changed")
            _require_current(record)
            return launch
    except (OSError, RuntimeError, TypeError, ValueError):
        return None
