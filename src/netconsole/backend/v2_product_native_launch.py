"""Consume one independently staged product launch, never issue collector authority."""

from contextlib import ExitStack, contextmanager
from dataclasses import replace
from hashlib import sha256
import json
from os import getpid
from time import time

from netconsole.application.rail_transit.v2_integer_persistent_bootstrap import _write_marker_handle
from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object
from netconsole.application.rail_transit.v2_persistent_syslog_raw_run import _create_file
from netconsole.services.ground_unattended.quick_ping_ownership import process_identity
from netconsole.storage.v2_catalog_operator_receipt import (ApprovedCatalogReceipt, ApprovedCatalogSelection, _hex, _protected_profile, read_approved_catalog_receipt)
from netconsole.storage.v2_host_operator_approval import _hold_product_grant

_FILENAME = "product-native-launch-intent.json"
_KIND = "netconsole-v2-product-native-launch-intent"
_RECOVERY_KIND = "netconsole-v2-product-additive-writer-recovery-intent"
_FIELDS = {
    "kind", "schema", "site_id", "root_volume_id", "root_file_id", "ready_marker_sha256",
    "static_snapshot_sha256", "launch_id", "issued_at_unix", "expires_at_unix",
}
_LIMIT = 2048


def _canonical(value: dict) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8")


@contextmanager
def _hold_launch_record(selection, receipt, *, current_receipt=None):
    """Read one native launch record for an independently enrolled site.

    Only the launch lifecycle accepts additive receipts. Existing operation
    grant readers keep their original explicit primary-only constraints.
    """
    if not selection.additive:
        with _hold_product_grant(selection, receipt, filename=_FILENAME, kind=_KIND, fields=_FIELDS) as result:
            yield result
        return
    current_receipt = receipt if current_receipt is None else current_receipt
    if (type(selection) is not ApprovedCatalogSelection or type(receipt) is not ApprovedCatalogReceipt
            or type(current_receipt) is not ApprovedCatalogReceipt
            or replace(receipt,ready_marker_sha256=current_receipt.ready_marker_sha256,
                       static_snapshot_sha256=current_receipt.static_snapshot_sha256)!=current_receipt
            or selection.site_id != receipt.site_id or receipt.primary_site_id is None
            or read_approved_catalog_receipt(selection.location, expected_site_id=receipt.site_id,
                                            expected_site_schema=receipt.site_schema, additive=True) != current_receipt):
        raise PermissionError("additive native launch enrollment differs")
    with _protected_profile(selection.location.directory) as control, ExitStack() as held:
        if (control.volume_id, control.file_id) != (selection.location.volume_id, selection.location.file_id):
            raise PermissionError("additive native launch CONTROL identity changed")
        handle, identity = _pin_raw_object(control, selection.location.directory / _FILENAME, held)
        if identity in {control.file_id, receipt.root_file_id}:
            raise PermissionError("additive native launch identity aliases enrollment")
        raw = control.api.read_snapshot(handle, control.api.snapshot_length(handle, _LIMIT))
        record = json.loads(raw)
        if (type(record) is not dict or record.keys() != _FIELDS or _canonical(record) != raw
                or record["kind"] not in (_KIND, _RECOVERY_KIND) or record["schema"] != 1
                or record["site_id"] != str(receipt.site_id)
                or record["root_volume_id"] != receipt.root_volume_id or record["root_file_id"] != receipt.root_file_id
                or record["ready_marker_sha256"] != receipt.ready_marker_sha256):
            raise PermissionError("additive native launch scope changed")
        yield record, control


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


def _bind_writer_instance(control, receipt, launch, consumed, consumed_id, writer_lifetime):
    from netconsole.storage.v2_persistent_bootstrap import pin_persistent_windows_root

    pid = getpid()
    creation_stamp = process_identity(pid)
    if not creation_stamp.isascii() or not creation_stamp.isdecimal() or not 0 < int(creation_stamp) < 2**64:
        raise PermissionError("native launch writer process identity is unconfirmed")
    with pin_persistent_windows_root(receipt.root) as root, ExitStack() as held:
        if (root.volume_id, root.file_id) != (receipt.root_volume_id, receipt.root_file_id):
            raise PermissionError("native launch writer DATA identity changed")
        _, site_file_id = _pin_raw_object(root, receipt.root / str(receipt.site_id), held, directory=True)
        if site_file_id == root.file_id or (root.volume_id == control.volume_id and site_file_id == control.file_id):
            raise PermissionError("native launch writer site identity aliases enrollment")
        data = _canonical({
            "kind": "netconsole-v2-product-native-launch-writer", "schema": 1,
            "site_id": str(receipt.site_id), "launch_id": launch,
            "control_volume_id": control.volume_id, "control_file_id": control.file_id,
            "root_volume_id": root.volume_id, "root_file_id": root.file_id, "site_file_id": site_file_id,
            "consumed_file_id": consumed_id, "consumed_sha256": sha256(consumed).hexdigest(),
            "pid": pid, "process_creation_stamp": creation_stamp,
        })
        path = control.canonical_root / f"product-native-launch-{launch}-writer.proof"
        forbidden = {control.file_id, consumed_id}
        if root.volume_id == control.volume_id:
            forbidden.update((root.file_id, site_file_id))
        with ExitStack() as writer:
            handle, _ = _create_file(control, path, writer, forbidden)
            _write_marker_handle(handle, data)
            control.api.rewind(handle)
            if control.api.read_snapshot(handle, control.api.snapshot_length(handle, _LIMIT)) != data:
                raise PermissionError("native launch writer proof readback unconfirmed")
            writer_lifetime.enter_context(writer.pop_all())


def _closed_bytes(receipt, launch, record, consumed):
    return _canonical({
        "kind": "netconsole-v2-product-native-launch-closed-proof", "schema": 1,
        "site_id": str(receipt.site_id), "launch_id": launch,
        "intent_sha256": sha256(_canonical(record)).hexdigest(),
        "consumed_sha256": sha256(consumed).hexdigest(),
        "root_volume_id": receipt.root_volume_id, "root_file_id": receipt.root_file_id,
    })


def _catalog_successor_closed_bytes(receipt, launch, record, consumed, successor, *, runtime_successor=False):
    """Prove the exact prior consumed ticket and the verified final generation."""
    if (
        type(successor) is not ApprovedCatalogReceipt
        or replace(receipt, ready_marker_sha256=successor.ready_marker_sha256,
                   static_snapshot_sha256=successor.static_snapshot_sha256) != successor
        or not _hex(successor.ready_marker_sha256, 64) or not _hex(successor.static_snapshot_sha256, 64)
        or successor.ready_marker_sha256 == receipt.ready_marker_sha256
        or not runtime_successor and successor.static_snapshot_sha256 == receipt.static_snapshot_sha256
    ):
        raise PermissionError("Catalog successor differs from exact original identity or generation")
    return _canonical({
        **json.loads(_closed_bytes(receipt, launch, record, consumed)),
        "kind": ("netconsole-v2-product-native-launch-runtime-successor-closed-proof" if runtime_successor else
                 "netconsole-v2-product-native-launch-catalog-successor-closed-proof"),
        "successor_ready_marker_sha256": successor.ready_marker_sha256,
        "successor_static_snapshot_sha256": successor.static_snapshot_sha256,
    })


def _hold_catalog_successor(control, selection, successor, held, *, runtime_successor=False):
    """Pin the independently protected current enrollment and write grant."""
    from netconsole.backend.v2_persistent_catalog_writer import _GRANT, _MAX_MARKER, _RECEIPT, _parse_grant
    from netconsole.repositories.v2_integer_foundation import _SCHEMA_VERSION
    from netconsole.storage.v2_catalog_operator_receipt import _parse

    profile = selection.location.directory
    receipt_handle, receipt_id = _pin_raw_object(control, profile / _RECEIPT, held)
    identities = {control.file_id, successor.root_file_id, receipt_id}
    if len(identities) != 3:
        raise PermissionError("Catalog successor control identities alias")
    current = _parse(
        control.api.read_snapshot(receipt_handle, control.api.snapshot_length(receipt_handle, _MAX_MARKER)),
        selection.location, selection.site_id, _SCHEMA_VERSION, additive=selection.additive,
    )
    if current != successor:
        raise PermissionError("Catalog successor receipt changed after native publication")
    if runtime_successor:
        return {receipt_id}
    if selection.additive:
        raise PermissionError("additive Catalog successor requires confirmed runtime writer")
    grant_handle, grant_id = _pin_raw_object(control, profile / _GRANT, held)
    if grant_id in identities:
        raise PermissionError("Catalog successor write grant aliases identity")
    _parse_grant(control.api.read_snapshot(
        grant_handle, control.api.snapshot_length(grant_handle, _MAX_MARKER),
    ), successor)
    return {receipt_id, grant_id}


def persist_product_native_launch_closed(selection, receipt, launch_id, *, catalog_successor=None, runtime_successor=False):
    """Private managed Host callback after positive owned shutdown and lease exit.

    No operator command or renderer route issues this proof. A missing,
    malformed or incomplete consumed marker must never certify clean closure.
    """
    if selection.additive and catalog_successor is not None and not runtime_successor:
        raise PermissionError("additive Catalog close requires confirmed runtime successor")
    with _hold_launch_record(selection, receipt, **({"current_receipt":catalog_successor} if selection.additive and catalog_successor is not None else {})) as (
        record, control,
    ), ExitStack() as readers:
        from netconsole.backend.v2_product_device_replacement_recovery import require_no_pending_replacement

        require_no_pending_replacement(control.canonical_root)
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
        forbidden = {selection.location.file_id, receipt.root_file_id, consumed_id}
        if catalog_successor is None:
            data = _closed_bytes(receipt, launch_id, record, consumed)
        else:
            data = _catalog_successor_closed_bytes(receipt, launch_id, record, consumed, catalog_successor,
                                                    runtime_successor=runtime_successor)
            current_ids = _hold_catalog_successor(control, selection, catalog_successor, readers,
                                                  runtime_successor=runtime_successor)
            if forbidden & current_ids:
                raise PermissionError("Catalog successor identities alias previous launch")
            forbidden.update(current_ids)
        path = selection.location.directory / f"product-native-launch-{launch_id}-closed.proof"
        with ExitStack() as writers:
            handle, identity = _create_file(control, path, writers, forbidden)
            _write_marker_handle(handle, data)
        handle, reopened = _pin_raw_object(control, path, readers)
        if reopened != identity or control.api.read_snapshot(
            handle, control.api.snapshot_length(handle, _LIMIT),
        ) != data:
            raise PermissionError("native launch close proof readback unconfirmed")

def _consume_held_launch(control, receipt, record, readers, writer_lifetime, *, verified_recovery=False):
    """Publish one-use writer authority for a validated, pinned launch record."""
    if verified_recovery:
        if record["kind"] != _RECOVERY_KIND or receipt.primary_site_id is None or writer_lifetime is None:
            raise PermissionError("renewal requires an additive recovered writer")
    else:
        if record["kind"] == _RECOVERY_KIND:
            raise PermissionError("additive recovery requires its protected handoff")
        _require_current(record)
    launch = record["launch_id"]
    data = _consumed_bytes(receipt, launch, record)
    if len(data) > _LIMIT:
        raise ValueError("native launch proof too large")
    # CREATE_NEW is the one-use claim across processes.
    path = control.canonical_root / f"product-native-launch-{launch}-consumed.proof"
    with ExitStack() as writers:
        handle, identity = _create_file(control, path, writers, {control.file_id, receipt.root_file_id})
        _write_marker_handle(handle, data)
    handle, reopened = _pin_raw_object(control, path, readers)
    if reopened != identity or control.api.read_snapshot(
        handle, control.api.snapshot_length(handle, _LIMIT),
    ) != data:
        raise ValueError("native launch consumed proof readback changed")
    if not verified_recovery:
        _require_current(record)
    if writer_lifetime is not None:
        _bind_writer_instance(control, receipt, launch, data, reopened, writer_lifetime)
        if not verified_recovery:
            _require_current(record)
    return launch


def consume_product_native_launch(
    selection: ApprovedCatalogSelection, receipt: ApprovedCatalogReceipt,
    writer_lifetime: ExitStack | None = None,
) -> str | None:
    """Select only an immutable, independently authorized launch identity.

    A missing, expired, malformed, already consumed or uncertain intent never
    enables launch-bound collectors. An occupied proof is never overwritten,
    even when a prior publication was interrupted. This record neither issues
    a collector grant nor gives authority to start any collector. The managed
    backend additionally records and holds its process instance before admission.
    """
    try:
        with (
            _hold_launch_record(selection, receipt) as (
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
            if selection.additive:
                from netconsole.backend.v2_product_launch_rotation import _ADDITIVE_STAGE, _absent

                _absent(control, control.canonical_root / _ADDITIVE_STAGE)
            # Configuration DDL pending/indeterminate proof is not a
            # condition that can be cured by issuing another launch ID.
            from netconsole.backend.v2_product_closed_config_upgrade import _verify_pending_config_proofs
            _verify_pending_config_proofs(control,receipt,readers)
            return _consume_held_launch(control, receipt, record, readers, writer_lifetime)
    except (OSError, RuntimeError, TypeError, ValueError):
        return None
