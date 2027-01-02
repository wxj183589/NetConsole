"""Allocate fixed empty Raw slots for one independently authorized Quick Ping task."""

from contextlib import ExitStack
import re

from netconsole.application.rail_transit.v2_integer_persistent_bootstrap import _write_marker_handle
from netconsole.application.rail_transit.v2_integer_persistent_collector_lease import (
    TrustedQuickPingDispatchApproval, _reserve_persistent_v2_collector,
)
from netconsole.application.rail_transit.v2_persistent_quick_ping_raw import (
    _MAX_SEQUENCE, TrustedQuickPingRawSlot,
)
from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object
from netconsole.storage.v2_persistent_bootstrap import pin_persistent_windows_root


def provision_persistent_quick_ping_raw(
    start: TrustedQuickPingDispatchApproval, *, approved_raw_layer_id: str, slot_count: int,
) -> tuple[TrustedQuickPingRawSlot, ...]:
    """Prepare once for the exact pending task; neither claim it nor start a probe.

    The trusted caller obtains the raw-layer pin independently. No renderer
    input or grant file authorizes directory/file creation. A failed attempt
    leaves any created objects intact and does not issue a witness; manual
    reconciliation is required rather than automatic reuse or removal.
    """
    if (
        type(start) is not TrustedQuickPingDispatchApproval
        or type(approved_raw_layer_id) is not str or re.fullmatch("[0-9a-f]{32}", approved_raw_layer_id) is None
        or type(slot_count) is not int or not 4 <= slot_count <= _MAX_SEQUENCE
    ):
        raise ValueError("Quick Ping Raw provisioning requires independent bounded task approval")

    # Tasks owns this read-only check; no Tasks/History write is performed here.
    from netconsole.repositories.v2_persistent_quick_ping_admission import _require_pending_raw_scope

    authority = start.scope
    enrollment = authority.reservation.enrollment
    with _reserve_persistent_v2_collector(
        authority.reservation, approved_tasks_file_id=authority.tasks_file_id,
    ) as site, pin_persistent_windows_root(enrollment.root) as root, ExitStack() as held:
        if (root.volume_id, root.file_id) != (enrollment.approved_root_volume_id, enrollment.approved_root_file_id):
            raise ValueError("Quick Ping Raw root differs from approved enrollment")
        _require_pending_raw_scope(
            site, start.approved_admission, authority.approved_request, start.approved_address,
        )
        raw_layer = site.directory / "raw"
        _, raw_layer_id = _pin_raw_object(root, raw_layer, held, directory=True)
        if raw_layer_id != approved_raw_layer_id:
            raise ValueError("Quick Ping Raw layer differs from approved identity")

        identities = {root.file_id, authority.tasks_file_id, authority.reservation.guard_file_id, raw_layer_id}
        if len(identities) != 4:
            raise ValueError("Quick Ping provisioning approval contains aliased native objects")

        capture_layer = raw_layer / "quick_ping"
        try:
            capture_layer.mkdir()
        except FileExistsError:
            # Other scopes may already use this fixed private container.
            # The following native pin rejects anything other than a private, non-reparse directory.
            pass
        _, capture_id = _pin_raw_object(root, capture_layer, held, directory=True)
        admitted = start.approved_admission
        scoped = capture_layer / f"task-{admitted.task_id}-session-{admitted.session_id}"
        if capture_id in identities:
            raise ValueError("Quick Ping Raw container aliases a previously pinned object")
        identities.add(capture_id)
        # Never attach to an existing task directory, even when it looks empty.
        scoped.mkdir()
        _, directory_id = _pin_raw_object(root, scoped, held, directory=True)
        if directory_id in identities:
            raise ValueError("Quick Ping Raw task directory aliases a previously pinned object")
        identities.add(directory_id)

        paths = tuple(
            scoped / f"{sequence}.{suffix}"
            for sequence in range(1, slot_count + 1)
            for suffix in ("raw", "receipt")
        )
        files = []
        with ExitStack() as writers:
            for path in paths:
                handle, identity = root.api.create_empty_raw_slot(path, writers)
                root.acl.check(handle, protected=False)
                file_id = bytes(identity.file_id).hex()
                if f"{int(identity.volume):016x}" != root.volume_id or file_id in identities:
                    raise ValueError("Quick Ping Raw allocation returned an aliased or cross-volume file")
                if root.api.snapshot_length(handle, 0) != 0:
                    raise ValueError("Quick Ping Raw allocation did not return an empty file")
                # CREATE_NEW produced an empty file. Flush its native handle;
                # this is not a directory-level power-loss guarantee.
                _write_marker_handle(handle, b"")
                identities.add(file_id)
                files.append(file_id)

        for path, expected in zip(paths, files, strict=True):
            handle, file_id = _pin_raw_object(root, path, held)
            if file_id != expected or root.api.snapshot_length(handle, 0) != 0:
                raise ValueError("Quick Ping Raw slot changed after native creation")
        return tuple(
            TrustedQuickPingRawSlot(start, slot + 1, directory_id, files[2 * slot], files[2 * slot + 1])
            for slot in range(slot_count)
        )
