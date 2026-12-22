"""Independent local operator selection of exact retained prior Heartbeat slots."""

from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from hashlib import sha256
import json
import os
from sqlite3 import DatabaseError
import sys

from netconsole.application.rail_transit import v2_persistent_heartbeat as native
from netconsole.application.rail_transit.v2_integer_persistent_bootstrap import _write_marker_handle
from netconsole.application.rail_transit.v2_integer_persistent_collector_lease import ApprovedV2CollectorReservation, _GUARD
from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object
from netconsole.application.rail_transit.v2_persistent_syslog_raw_run import _create_file
from netconsole.backend import v2_persistent_heartbeat_history as history
from netconsole.backend import v2_product_heartbeat_history_approval as approval
from netconsole.backend import v2_product_native_launch as launch
from netconsole.backend.v2_product_heartbeat_prepare import _absent, _primary_control
from netconsole.backend.v2_product_native_launch_prepare import _local_console
from netconsole.backend.v2_product_quick_ping_intent import _console_id
from netconsole.backend.v2_product_quick_ping_prepare import _windows_operator_directory
from netconsole.core.v2_integer_identity import encode_id, require_id
from netconsole.repositories.v2_persistent_catalog import TrustedV2CatalogEnrollment, open_pinned_catalog_scope
from netconsole.repositories.v2_persistent_heartbeat_facts import read_native_heartbeat_fact
from netconsole.storage.v2_catalog_operator_receipt import _hex, _protected_profile, TrustedCatalogReceiptLocation
from netconsole.storage.v2_host_operator_approval import _hold_product_grant, _MAX_PRODUCT_GRANT
from netconsole.storage.v2_persistent_bootstrap import pin_persistent_windows_root

_COMMAND = "--v2-heartbeat-history-prepare"
_MODES = ("--preview-history", "--confirm-history")


@dataclass(frozen=True, slots=True)
class PriorHeartbeatSelection:
    capture_launch_id: str
    run_id: int
    sequences: tuple[int, ...]

    def __post_init__(self):
        require_id(self.run_id)
        if (
            not _hex(self.capture_launch_id, 32) or self.capture_launch_id == "0"*32
            or type(self.sequences) is not tuple or not 1 <= len(self.sequences) <= history._MAX_SLOTS
            or any(type(i) is not int or not 1 <= i <= history._MAX_SLOTS for i in self.sequences)
            or self.sequences != tuple(sorted(set(self.sequences)))
        ):
            raise ValueError("explicit prior Heartbeat launch and ordered distinct slot selection required")


def _consumed(profile, selection, site_id, held, identities):
    path = profile.canonical_root / f"heartbeat-site-{site_id}-run-{selection.run_id}-consumed.proof"
    data, value = history._proof(profile, path, held, identities)
    digest, count = value.get("grant_sha256"), value.get("slots")
    base = {
        "schema": 1, "launch_id": selection.capture_launch_id, "grant_sha256": digest,
        "site_id": str(site_id), "run_id": str(selection.run_id),
    }
    if (
        not _hex(digest, 64) or type(count) is not int or not 1 <= count <= history._MAX_SLOTS
        or selection.sequences[-1] > count
        or data != history._canonical({**base, "kind": "netconsole-v2-product-heartbeat-consumed-proof", "slots": count})
    ):
        raise ValueError("Heartbeat consumed proof differs from requested prior run")
    return base, count


def _slot_from_proof(
    profile, root, folder, held, identities, selection, sequence, base, reservation,
    static_id, history_id, raw_id, directory_id,
):
    path = profile.canonical_root / f"heartbeat-{selection.capture_launch_id}-{selection.run_id}-{sequence}.proof"
    data, value = history._proof(profile, path, held, identities)
    pair_ids = (value.get("raw_file_id"), value.get("receipt_file_id"))
    seal = native.HeartbeatNativeSeal(value.get("raw_sha256"), value.get("receipt_sha256"))
    if (
        any(not _hex(identity, 32) for identity in pair_ids) or len(set(pair_ids)) != 2
        or identities & set(pair_ids)
        or not _hex(seal.raw_sha256, 64) or not _hex(seal.receipt_sha256, 64)
        or data != history._canonical({
            **base, "kind": "netconsole-v2-product-heartbeat-slot-proof", "sequence": str(sequence),
            "raw_file_id": pair_ids[0], "receipt_file_id": pair_ids[1],
            "raw_sha256": seal.raw_sha256, "receipt_sha256": seal.receipt_sha256,
        })
    ):
        raise ValueError("Heartbeat retained proof differs from exact selected slot")
    # Extract the ORIGINAL transport identity only from the retained hash-
    # verified timed receipt, not by looking up today's management IP.
    with ExitStack() as receipt_read:
        handle, actual_id = _pin_raw_object(root, folder / f"{sequence}.receipt", receipt_read)
        body = root.api.read_snapshot(handle, root.api.snapshot_length(handle, native._RECEIPT_LIMIT))
        if actual_id != pair_ids[1] or sha256(body).hexdigest() != seal.receipt_sha256:
            raise ValueError("Heartbeat timed receipt differs from original retained seal")
        receipt = json.loads(body, object_pairs_hook=native._unique)
        scope = receipt.get("scope") if type(receipt) is dict else None
        if (
            type(scope) is not list or len(scope) != 9
            or any(type(value) is not int for value in scope[:7])
            or tuple(scope[:3]) != (selection.run_id, sequence, reservation.enrollment.site_id)
        ):
            raise ValueError("Heartbeat timed receipt does not identify requested run/slot/site")
    slot = native.TrustedHeartbeatNativeSlot(
        reservation, selection.run_id, sequence, *scope[3:], static_id, history_id,
        raw_id, directory_id, *pair_ids,
    )
    identities.update(pair_ids)
    # This existing verifier reopens the same retained IDs, checks canonical
    # receipt bytes and Raw hash, and pins both through approval publication.
    expected = native._cold_project(root, folder, held, slot, seal)
    return slot, expected


@contextmanager
def _scope(operator, requested):
    if type(requested) is not PriorHeartbeatSelection:
        raise PermissionError("explicit prior Heartbeat selection required")
    with _primary_control(operator) as (selection, receipt, control, control_ids, recheck_control):
        location = selection.location
        enrollment = TrustedV2CatalogEnrollment(
            receipt.root, receipt.site_id, receipt.ready_marker_sha256, receipt.root_volume_id,
            receipt.root_file_id, receipt.static_snapshot_sha256,
        )
        with (
            _hold_product_grant(selection, receipt, filename=launch._FILENAME, kind=launch._KIND,
                                fields=launch._FIELDS) as (ticket, _),
            open_pinned_catalog_scope(enrollment) as site,
            pin_persistent_windows_root(receipt.root) as root,
            _protected_profile(location.directory / "heartbeat-evidence") as evidence,
            ExitStack() as held,
        ):
            audience = ticket["launch_id"]
            if (
                not _hex(audience, 32) or audience == "0"*32 or audience == requested.capture_launch_id
                or ticket["static_snapshot_sha256"] != receipt.static_snapshot_sha256
                or (root.volume_id, root.file_id) != (receipt.root_volume_id, receipt.root_file_id)
                or site.site_id != receipt.site_id or site.directory != receipt.root / str(receipt.site_id)
            ):
                raise PermissionError("Heartbeat History requires a distinct exact audience launch and enrolled site")
            launch._require_current(ticket)
            if evidence.volume_id != control.volume_id or evidence.file_id in control_ids:
                raise PermissionError("Heartbeat evidence profile differs from independent CONTROL")
            leaf = site.directory
            _, leaf_id = _pin_raw_object(root, leaf, held, directory=True)
            # Exclude capture while verifying original Raw and History only;
            # the guard handle is never written or replaced.
            guard, guard_id = _pin_raw_object(root, leaf / _GUARD, held, write=True)
            if root.api.snapshot_length(guard, 0) != 0:
                raise PermissionError("Heartbeat History collector guard is not empty")
            _, static_id = _pin_raw_object(root, leaf / "static.sqlite3", held)
            _, history_id = _pin_raw_object(root, leaf / "history.sqlite3", held)
            _, raw_id = _pin_raw_object(root, leaf / "raw", held, directory=True)
            capture = leaf / "raw" / "heartbeat"
            _, capture_id = _pin_raw_object(root, capture, held, directory=True)
            folder = capture / f"run-{requested.run_id}"
            _, directory_id = _pin_raw_object(root, folder, held, directory=True)
            data_ids = {root.file_id, leaf_id, guard_id, static_id, history_id, raw_id, capture_id, directory_id}
            if len(data_ids) != 8 or data_ids & (control_ids | {evidence.file_id}):
                raise PermissionError("Heartbeat History native DATA and CONTROL identities alias")
            identities = data_ids | control_ids | {evidence.file_id}
            base, count = _consumed(evidence, requested, receipt.site_id, held, identities)
            reservation = ApprovedV2CollectorReservation(enrollment, guard_id)
            selections = tuple(_slot_from_proof(
                evidence, root, folder, held, identities, requested, sequence, base, reservation,
                static_id, history_id, raw_id, directory_id,
            ) for sequence in requested.sequences)
            read_scope = history.TrustedProductHeartbeatHistoryApproval(
                audience, requested.capture_launch_id, base["grant_sha256"], count,
                tuple(slot for slot, _expected in selections),
                TrustedCatalogReceiptLocation(location.directory / "heartbeat-evidence", evidence.volume_id, evidence.file_id),
                location,
            )
            observations = tuple(
                read_native_heartbeat_fact(site, slot.scope()[:2], expected)
                for slot, expected in selections
            )
            grant_path = location.directory / approval._FILENAME
            audience_claim = location.directory / f"product-native-launch-{audience}-consumed.proof"

            def recheck():
                recheck_control()
                launch._require_current(ticket)
                _absent(control, audience_claim)
                _absent(control, grant_path)
                # Raw and proofs are held read-share-only until the new grant
                # is published. Recheck immutable projected rows, no writes.
                if tuple(
                    read_native_heartbeat_fact(site, slot.scope()[:2], expected)
                    for slot, expected in selections
                ) != observations:
                    raise ValueError("Heartbeat prior Facts changed while reviewing read scope")

            recheck()
            yield control, grant_path, read_scope, observations, identities, recheck


def _description(scope, observations):
    first = scope.slots[0]
    ids = ", ".join(str(i) for i in scope.sequences)
    return (
        f"Site {scope.enrollment.site_id}; current audience launch {scope.audience_launch_id}; "
        f"original launch {scope.capture_launch_id}; run {scope.run_id}; slots {ids}.\n"
        f"Original source {first.source_id}, generation {first.generation_id}, device {first.device_id}, "
        f"address {first.address_id} ({first.role} {first.target}).\n"
        f"Verified {sum(bool(rows) for rows in observations)} Fact slots and "
        f"{sum(not rows for rows in observations)} Raw-only slots. "
        "Read-only approval does not collect or publish Facts."
    )


def preview_fixed_product_heartbeat_history(operator, requested):
    with _scope(operator, requested) as (_control, _path, scope, observations, _ids, _recheck):
        return _description(scope, observations)


def confirm_fixed_product_heartbeat_history(operator, requested, *, review, confirm):
    with _scope(operator, requested) as (control, path, scope, observations, forbidden, recheck):
        review(_description(scope, observations))
        if confirm() is not True:
            raise PermissionError("explicit prior Heartbeat History approval required")
        recheck()
        first = scope.slots[0]
        record = {
            "kind": approval._KIND, "schema": 1, "site_id": str(scope.enrollment.site_id),
            "root_volume_id": scope.enrollment.approved_root_volume_id,
            "root_file_id": scope.enrollment.approved_root_file_id,
            "ready_marker_sha256": scope.enrollment.approved_ready_marker_sha256,
            "static_snapshot_sha256": scope.enrollment.approved_snapshot_sha256,
            "audience_launch_id": scope.audience_launch_id, "capture_launch_id": scope.capture_launch_id,
            "capture_grant_sha256": scope.capture_grant_sha256, "capture_slot_count": scope.capture_slot_count,
            **{key: encode_id(getattr(first, key)) for key in ("run_id", "source_id", "generation_id", "device_id", "address_id")},
            **{key: getattr(first, key) for key in (
                "role", "target", "static_file_id", "history_file_id", "raw_layer_id", "directory_id",
            )},
            "guard_file_id": first.reservation.guard_file_id,
            "evidence_volume_id": scope.location.volume_id, "evidence_file_id": scope.location.file_id,
            "slots": [[encode_id(slot.sequence), slot.raw_file_id, slot.receipt_file_id] for slot in scope.slots],
        }
        raw = history._canonical(record)
        if record.keys() != approval._FIELDS or len(raw) > _MAX_PRODUCT_GRANT:
            raise ValueError("Heartbeat History approval exceeds exact fixed contract")
        with ExitStack() as held:
            with ExitStack() as writer:
                handle, identity = _create_file(control, path, writer, forbidden)
                _write_marker_handle(handle, raw)
            handle, reopened = _pin_raw_object(control, path, held)
            if reopened != identity or control.api.read_snapshot(handle, control.api.snapshot_length(handle, len(raw))) != raw:
                raise PermissionError("Heartbeat History grant native flush/readback unconfirmed")
        return scope


def _slot_numbers(text: str) -> tuple[int, ...]:
    items = text.split(",")
    if len(items) > history._MAX_SLOTS or any(
        not item.isascii() or not item.isdecimal() or len(item) > 2 or str(int(item)) != item for item in items
    ):
        raise ValueError("explicit canonical comma-separated slot numbers required")
    result = tuple(int(item) for item in items)
    if any(not 1 <= item <= history._MAX_SLOTS for item in result) or result != tuple(sorted(set(result))):
        raise ValueError("Heartbeat slot numbers must be ordered and distinct in range")
    return result


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1 or args[0] not in _MODES or not _local_console(packaged=False):
        return 1
    try:
        operator = _windows_operator_directory()
        requested = PriorHeartbeatSelection(
            input("Original captured launch ID: ").strip(), _console_id("Original run ID: "),
            _slot_numbers(input("Retained slot numbers (ascending, comma-separated, 1-32): ").strip()),
        )
        if args[0] == "--preview-history":
            print(preview_fixed_product_heartbeat_history(operator, requested))
            print("NETCONSOLE_V2_HEARTBEAT_HISTORY_PREVIEW; no grant or collection.")
        else:
            scope = confirm_fixed_product_heartbeat_history(
                operator, requested, review=print,
                confirm=lambda: input("Permit this exact prior read? Type APPROVE HISTORY: ") == "APPROVE HISTORY",
            )
            print(f"NETCONSOLE_V2_HEARTBEAT_HISTORY_APPROVED audience={scope.audience_launch_id}; no collection.")
    except (OSError, ValueError, TypeError, RuntimeError, EOFError, DatabaseError):
        print("NETCONSOLE_V2_HEARTBEAT_HISTORY_APPROVAL_UNCONFIRMED; preserve existing evidence.", file=sys.stderr)
        return 1
    return 0


def packaged_main():
    args = sys.argv[1:]
    if len(args) != 2 or args[0] != _COMMAND or args[1] not in _MODES or not _local_console(packaged=True):
        return 1
    from netconsole.backend.v2_persistent_product_child import _packaged_renderer_root
    try:
        _packaged_renderer_root()
    except (OSError, RuntimeError, ValueError):
        return 1
    os.environ["NETCONSOLE_RUNTIME_MODE"] = "desktop-packaged"
    return main(args[1:])


if __name__ == "__main__":
    raise SystemExit(main())
