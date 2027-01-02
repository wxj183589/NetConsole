"""Independent interactive operator preparation of one bounded Heartbeat run."""

from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from ipaddress import ip_address
import os
from sqlite3 import DatabaseError
import sys

from netconsole.application.rail_transit.v2_integer_persistent_bootstrap import _write_marker_handle
from netconsole.application.rail_transit.v2_integer_persistent_collector_lease import _GUARD
from netconsole.application.rail_transit.v2_persistent_heartbeat_desktop import _MAX_SLOTS, _MAX_WINDOW_MS
from netconsole.application.rail_transit.v2_persistent_quick_ping_native import verify_bundled_quick_ping_tools
from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object
from netconsole.application.rail_transit.v2_persistent_syslog_raw_run import _create_file
from netconsole.backend import v2_product_heartbeat_approval as approval
from netconsole.backend import v2_product_native_launch as launch
from netconsole.backend.v2_product_native_launch_prepare import _local_console
from netconsole.backend.v2_product_quick_ping_intent import _console_id
from netconsole.backend.v2_product_quick_ping_prepare import _windows_operator_directory
from netconsole.core.v2_integer_identity import encode_id, require_id
from netconsole.repositories.v2_integer_foundation import _SCHEMA_VERSION
from netconsole.repositories.v2_persistent_catalog import TrustedV2CatalogEnrollment, open_pinned_catalog_scope
from netconsole.repositories.v2_persistent_heartbeat_facts import (
    require_current_heartbeat_target, require_unused_native_heartbeat_run,
)
from netconsole.storage.v2_catalog_operator_receipt import (
    _hex, _protected_profile, read_approved_catalog_receipt, read_fixed_catalog_selection,
)
from netconsole.storage.v2_host_operator_approval import _hold_product_grant, _MAX_PRODUCT_GRANT
from netconsole.storage.v2_operator_evidence_profile import create_heartbeat_evidence_profile
from netconsole.storage.v2_persistent_bootstrap import pin_persistent_windows_root

_COMMAND = "--v2-heartbeat-prepare"
_MODES = ("--preview-run", "--confirm-run", "--prepare-evidence")


@dataclass(frozen=True, slots=True)
class HeartbeatPreparationRequest:
    site_id: int
    run_id: int
    source_id: int
    generation_id: int
    device_id: int
    address_id: int
    role: str
    target: str
    slot_count: int
    period_ms: int
    timeout_ms: int
    window_ms: int

    def __post_init__(self):
        for value in (self.site_id, self.run_id, self.source_id, self.generation_id, self.device_id, self.address_id):
            require_id(value)
        if type(self.target) is not str or self.role not in ("PRIMARY", "BACKUP"):
            raise ValueError("explicit Heartbeat address and role required")
        address = ip_address(self.target)
        if str(address) != self.target or address.is_unspecified or address.is_multicast:
            raise ValueError("Heartbeat requires a canonical usable literal address")
        if (
            type(self.slot_count) is not int or not 1 <= self.slot_count <= _MAX_SLOTS
            or any(type(value) is not int or not 1 <= value <= _MAX_WINDOW_MS
                   for value in (self.period_ms, self.timeout_ms, self.window_ms))
            or max(self.period_ms, self.timeout_ms) > self.window_ms
        ):
            raise ValueError("Heartbeat requires exact bounded native slots, period, timeout and window")


def _absent(root, path, *, directory=False):
    with ExitStack() as held:
        try:
            _pin_raw_object(root, path, held, directory=directory)
        except FileNotFoundError:
            return
    raise FileExistsError("Heartbeat run, proof or protected approval already occupied")


@contextmanager
def _primary_control(operator):
    """Hold original selection and primary receipt under protected native pins."""
    if operator.name != "NetConsole-V2-Operator":
        raise PermissionError("fixed local operator directory required")
    with _protected_profile(operator) as authority, ExitStack() as held:
        _, selection_id = _pin_raw_object(authority, operator / "catalog-selection.json", held)
        selection = read_fixed_catalog_selection(operator)
        if selection.additive or selection.location.directory != operator / "catalog-control":
            raise PermissionError("Heartbeat requires fixed primary selection")
        location = selection.location
        with _protected_profile(location.directory) as control, ExitStack() as receipt_hold:
            if (control.volume_id, control.file_id) != (location.volume_id, location.file_id):
                raise PermissionError("Heartbeat CONTROL identity changed")
            _, receipt_id = _pin_raw_object(control, location.directory / "catalog-enrollment.json", receipt_hold)
            receipt = read_approved_catalog_receipt(
                location, expected_site_id=selection.site_id, expected_site_schema=_SCHEMA_VERSION,
            )
            if receipt.primary_site_id is not None or receipt.site_id != selection.site_id or (
                receipt.root.is_relative_to(location.directory) or location.directory.is_relative_to(receipt.root)
            ):
                raise PermissionError("Heartbeat requires independent primary receipt")
            control_ids = {authority.file_id, control.file_id, selection_id, receipt_id}
            if len(control_ids) != 4 or (
                control.volume_id == receipt.root_volume_id and receipt.root_file_id in control_ids
            ):
                raise PermissionError("Heartbeat operator and DATA identities alias")

            def recheck():
                if (
                    read_fixed_catalog_selection(operator) != selection
                    or read_approved_catalog_receipt(
                        location, expected_site_id=selection.site_id, expected_site_schema=_SCHEMA_VERSION,
                    ) != receipt
                ):
                    raise PermissionError("Heartbeat enrollment changed during review")

            yield selection, receipt, control, control_ids, recheck


def prepare_fixed_heartbeat_evidence(operator, *, review, confirm):
    """Create only a new fixed owner-protected evidence child."""
    with _primary_control(operator) as (selection, receipt, control, ids, recheck):
        path = selection.location.directory / "heartbeat-evidence"
        _absent(control, path, directory=True)
        review(f"Site {receipt.site_id}; create new owner-protected Heartbeat evidence directory only.")
        if confirm() is not True:
            raise PermissionError("explicit Heartbeat evidence profile creation required")
        recheck()
        _absent(control, path, directory=True)
        return create_heartbeat_evidence_profile(control, forbidden=ids | {receipt.root_file_id})


@contextmanager
def _scope(operator, request):
    if type(request) is not HeartbeatPreparationRequest:
        raise PermissionError("explicit Heartbeat run preparation request required")
    with _primary_control(operator) as (selection, receipt, control, control_ids, recheck_control):
        if receipt.site_id != request.site_id:
            raise PermissionError("Heartbeat request differs from selected primary site")
        location = selection.location
        enrollment = TrustedV2CatalogEnrollment(
            receipt.root, receipt.site_id, receipt.ready_marker_sha256,
            receipt.root_volume_id, receipt.root_file_id, receipt.static_snapshot_sha256,
        )
        with (
            _hold_product_grant(selection, receipt, filename=launch._FILENAME, kind=launch._KIND,
                                fields=launch._FIELDS) as (ticket, _),
            open_pinned_catalog_scope(enrollment) as site,
            pin_persistent_windows_root(receipt.root) as root,
            _protected_profile(location.directory / "heartbeat-evidence") as proof,
            ExitStack() as pins,
        ):
            launch_id = ticket["launch_id"]
            if (
                not _hex(launch_id, 32) or launch_id == "0"*32
                or ticket["static_snapshot_sha256"] != receipt.static_snapshot_sha256
                or (root.volume_id, root.file_id) != (receipt.root_volume_id, receipt.root_file_id)
                or site.site_id != request.site_id or site.directory != receipt.root / str(request.site_id)
            ):
                raise PermissionError("Heartbeat launch or DATA identity differs from exact enrollment")
            launch._require_current(ticket)
            leaf = site.directory
            _, leaf_id = _pin_raw_object(root, leaf, pins, directory=True)
            # Exclusive guard reservation, even for read-only preview. No
            # existing collector may be active while this approval is prepared.
            guard, guard_id = _pin_raw_object(root, leaf / _GUARD, pins, write=True)
            if root.api.snapshot_length(guard, 0) != 0:
                raise PermissionError("Heartbeat collector guard is not empty")
            layer = leaf / "raw"
            _, raw_id = _pin_raw_object(root, layer, pins, directory=True)
            _, static_id = _pin_raw_object(root, leaf / "static.sqlite3", pins)
            _, history_id = _pin_raw_object(root, leaf / "history.sqlite3", pins)
            ids = {root.file_id, leaf_id, guard_id, raw_id, static_id, history_id}
            if (
                len(ids) != 6 or proof.volume_id != control.volume_id or proof.file_id in control_ids
                or root.volume_id == control.volume_id and ids & (control_ids | {proof.file_id})
            ):
                raise PermissionError("Heartbeat DATA and CONTROL native scope aliases")
            forbidden = ids | control_ids | {proof.file_id}
            claim = location.directory / f"product-native-launch-{launch_id}-consumed.proof"
            grant_path = location.directory / approval._FILENAME
            folder = layer / "heartbeat" / f"run-{request.run_id}"
            record = {
                "kind": approval._KIND, "schema": 1, "site_id": str(receipt.site_id),
                "root_volume_id": root.volume_id, "root_file_id": root.file_id,
                "ready_marker_sha256": receipt.ready_marker_sha256,
                "static_snapshot_sha256": receipt.static_snapshot_sha256, "launch_id": launch_id,
                **{key: encode_id(getattr(request, key)) for key in (
                    "run_id", "source_id", "generation_id", "device_id", "address_id",
                )},
                **{key: getattr(request, key) for key in ("role", "target", "period_ms", "timeout_ms", "window_ms")},
                "guard_file_id": guard_id, "static_file_id": static_id, "history_file_id": history_id,
                "raw_layer_id": raw_id, "evidence_volume_id": proof.volume_id, "evidence_file_id": proof.file_id,
            }

            def recheck(*, new_folder=True):
                recheck_control()
                launch._require_current(ticket)
                _absent(control, claim)
                _absent(control, grant_path)
                require_current_heartbeat_target(site, request)
                require_unused_native_heartbeat_run(site, request.run_id)
                _absent(proof, location.directory / "heartbeat-evidence" /
                        f"heartbeat-site-{receipt.site_id}-run-{request.run_id}-consumed.proof")
                for seq in range(1, request.slot_count + 1):
                    _absent(proof, location.directory / "heartbeat-evidence" / f"heartbeat-{launch_id}-{request.run_id}-{seq}.proof")
                if new_folder:
                    with ExitStack() as container_hold:
                        try:
                            _pin_raw_object(root, folder.parent, container_hold, directory=True)
                        except FileNotFoundError:
                            return
                        _absent(root, folder, directory=True)

            recheck()
            verify_bundled_quick_ping_tools()
            yield control, root, folder, record, forbidden, recheck


def _describe(request, record):
    return (
        f"Site {request.site_id}; launch {record['launch_id']}; unused run {request.run_id}; "
        f"source {request.source_id}, generation {request.generation_id}, device {request.device_id}, "
        f"address {request.address_id} ({request.role} {request.target}).\n"
        f"At most {request.slot_count} Raw records or {request.window_ms} ms; "
        f"period {request.period_ms} ms, timeout {request.timeout_ms} ms.\n"
        "Approval provisions empty Raw slots and the exact future run only. No device collection starts now."
    )


def preview_fixed_product_heartbeat_run(operator, request):
    with _scope(operator, request) as (_control, _root, _folder, record, _ids, _recheck):
        return _describe(request, record)


def confirm_fixed_product_heartbeat_run(operator, request, *, review, confirm):
    with _scope(operator, request) as (control, root, folder, record, forbidden, recheck):
        review(_describe(request, record))
        if confirm() is not True:
            raise PermissionError("explicit Heartbeat run approval required")
        recheck()
        verify_bundled_quick_ping_tools()
        # The exact collector guard remains reserved and every allocated
        # identity remains pinned until independent CONTROL publication.
        try:
            folder.parent.mkdir()
        except FileExistsError:
            pass
        with ExitStack() as held:
            _, capture_id = _pin_raw_object(root, folder.parent, held, directory=True)
            if capture_id in forbidden:
                raise PermissionError("Heartbeat Raw container identity aliases approved scope")
            forbidden.add(capture_id)
            folder.mkdir()  # CREATE_NEW: never adopt partial/old run allocation.
            _, directory_id = _pin_raw_object(root, folder, held, directory=True)
            if directory_id in forbidden:
                raise PermissionError("Heartbeat Raw run identity aliases approved scope")
            forbidden.add(directory_id)
            paths = tuple(folder / f"{seq}.{suffix}" for seq in range(1, request.slot_count + 1)
                          for suffix in ("raw", "receipt"))
            identities = []
            with ExitStack() as writers:
                for path in paths:
                    handle, file_id = _create_file(root, path, writers, forbidden)
                    _write_marker_handle(handle, b"")
                    identities.append(file_id)
                    forbidden.add(file_id)
            for path, expected in zip(paths, identities, strict=True):
                handle, reopened = _pin_raw_object(root, path, held)
                if reopened != expected or root.api.snapshot_length(handle, 0) != 0:
                    raise PermissionError("Heartbeat Raw slot allocation readback unconfirmed")
            record.update(directory_id=directory_id, slots=[
                [identities[i], identities[i + 1]] for i in range(0, len(identities), 2)
            ])
            payload = approval._canonical(record)
            if record.keys() != approval._FIELDS or len(payload) > _MAX_PRODUCT_GRANT:
                raise ValueError("Heartbeat native grant scope exceeds fixed contract")
            recheck(new_folder=False)
            profile = control.canonical_root
            with ExitStack() as writer:
                handle, identity = _create_file(control, profile / approval._FILENAME, writer, forbidden)
                _write_marker_handle(handle, payload)
            handle, reopened = _pin_raw_object(control, profile / approval._FILENAME, held)
            if identity != reopened or control.api.read_snapshot(handle, control.api.snapshot_length(handle, len(payload))) != payload:
                raise PermissionError("Heartbeat grant native flush/readback unconfirmed")
        return record["launch_id"]


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1 or args[0] not in _MODES or not _local_console(packaged=False):
        return 1
    try:
        operator = _windows_operator_directory()
        if args[0] == "--prepare-evidence":
            volume, identity = prepare_fixed_heartbeat_evidence(
                operator, review=print,
                confirm=lambda: input("Create protected evidence directory? Type CREATE EVIDENCE: ") == "CREATE EVIDENCE",
            )
            print(f"NETCONSOLE_V2_HEARTBEAT_EVIDENCE_READY volume={volume} identity={identity}; no grant or collection.")
            return 0
        selected = read_fixed_catalog_selection(operator)
        request = HeartbeatPreparationRequest(
            selected.site_id, _console_id("Unused Heartbeat run ID: "), _console_id("Existing source ID: "),
            _console_id("Current generation ID: "), _console_id("Device ID: "), _console_id("Management address ID: "),
            input("Address role (PRIMARY/BACKUP): ").strip(), input("Exact management IP: ").strip(),
            _console_id("Raw slot count (1-32): "), _console_id("Period milliseconds: "),
            _console_id("Timeout milliseconds: "), _console_id("Window milliseconds (max 60000): "),
        )
        if args[0] == "--preview-run":
            print(preview_fixed_product_heartbeat_run(operator, request))
        else:
            launch_id = confirm_fixed_product_heartbeat_run(
                operator, request, review=print,
                confirm=lambda: input("Approve this exact future Heartbeat? Type APPROVE HEARTBEAT: ") == "APPROVE HEARTBEAT",
            )
            print(f"NETCONSOLE_V2_HEARTBEAT_APPROVED launch={launch_id}; no collection started.")
    except (OSError, ValueError, TypeError, RuntimeError, EOFError, DatabaseError):
        print("NETCONSOLE_V2_HEARTBEAT_PREPARATION_UNCONFIRMED; preserve any partial allocation.", file=sys.stderr)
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
