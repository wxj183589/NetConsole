"""Internal bounded Raw/receipt publication under a caller-held Windows directory pin."""

from contextlib import ExitStack
import re

from netconsole.application.rail_transit.v2_integer_persistent_bootstrap import _write_marker_handle


def _pin_raw_object(root, path, stack, *, directory=False, write=False) -> tuple[int, str]:
    handle, identity = root.api.open_checked(
        path, stack, directory=directory, read_control=True, raw_writer=write,
        snapshot_reader=not directory and not write,
    )
    root.acl.check(handle, protected=False)
    if f"{int(identity.volume):016x}" != root.volume_id:
        raise ValueError("Approved Raw slot crossed its approved volume")
    return handle, bytes(identity.file_id).hex()


def _publish_approved_empty_pair(
    root, scoped, *, sequence: int, raw_file_id: str, receipt_file_id: str,
    payload: bytes | None, receipt: bytes | None, payload_limit: int, receipt_limit: int,
    write_and_flush=_write_marker_handle,
) -> None:
    """Preflight or write one existing pair; never create or repair files.

    The product owner must independently authorize the root, directory and
    immutable file IDs and hold their directory pins for the entire call.
    This primitive does not grant access or certify a complete run.
    """
    if (
        type(sequence) is not int or sequence < 1
        or any(type(limit) is not int or limit < 1 for limit in (payload_limit, receipt_limit))
        or any(
            type(file_id) is not str or re.fullmatch("[0-9a-f]{32}", file_id) is None
            for file_id in (raw_file_id, receipt_file_id)
        )
        or raw_file_id == receipt_file_id
    ):
        raise ValueError("Approved Raw pair requires bounded limits and distinct file identities")
    preflight = payload is None and receipt is None
    if not preflight and (
        type(payload) is not bytes or not 1 <= len(payload) <= payload_limit
        or type(receipt) is not bytes or not 1 <= len(receipt) <= receipt_limit
    ):
        raise ValueError("Approved Raw pair requires bounded payload and receipt bytes")

    raw = scoped / f"{sequence}.raw"
    index = scoped / f"{sequence}.receipt"
    with ExitStack() as held:
        with ExitStack() as receipt_hold:
            with ExitStack() as raw_hold:
                raw_handle, raw_id = _pin_raw_object(root, raw, raw_hold, write=True)
                receipt_handle, receipt_id = _pin_raw_object(root, index, receipt_hold, write=True)
                if (raw_id, receipt_id) != (raw_file_id, receipt_file_id):
                    raise ValueError("Approved Raw files differ from approved identities")
                if root.api.snapshot_length(raw_handle, 1) != 0 or root.api.snapshot_length(receipt_handle, 1) != 0:
                    raise ValueError("Approved Raw slot is occupied or incomplete; preserve evidence")
                if preflight:
                    return
                write_and_flush(raw_handle, payload)

            # Keep the verified Raw reader pinned while publishing the receipt.
            raw_reader, opened_id = _pin_raw_object(root, raw, held)
            if opened_id != raw_id or root.api.read_snapshot(
                raw_reader, root.api.snapshot_length(raw_reader, len(payload)),
            ) != payload:
                raise ValueError("Approved flushed Raw readback mismatch")
            write_and_flush(receipt_handle, receipt)

        receipt_reader, opened_id = _pin_raw_object(root, index, held)
        if opened_id != receipt_id or root.api.read_snapshot(
            receipt_reader, root.api.snapshot_length(receipt_reader, receipt_limit),
        ) != receipt:
            raise ValueError("Approved flushed receipt readback mismatch")
