"""Internal fixed Product Host session renewal, never collector authorization."""

from contextlib import ExitStack, contextmanager
import ctypes
from dataclasses import replace
from ctypes import wintypes
from hashlib import sha256
import json
import os
from secrets import token_hex
from threading import Event
from time import time

from netconsole.application.rail_transit.v2_integer_persistent_bootstrap import _write_marker_handle
from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object
from netconsole.application.rail_transit.v2_persistent_syslog_raw_run import _create_file
from netconsole.backend import v2_product_native_launch as native
from netconsole.core.v2_integer_identity import decode_id
from netconsole.repositories.v2_persistent_catalog import (
    _MARKER, _ADDITIVE_MARKER, _MAX_MARKER, _ReadOnlySite,
    _no_live_journals, _ready_marker, _rollback_header,
)
from netconsole.repositories.v2_persistent_quick_ping_admission import _require_completed_facts_scope
from netconsole.storage.v2_catalog_operator_receipt import ApprovedCatalogReceipt, ApprovedCatalogSelection, _hex, _protected_profile
from netconsole.storage.v2_host_operator_approval import _hold_product_grant
from netconsole.storage.v2_persistent_bootstrap import PERSISTENT_COLLECTOR_GUARD_NAME, pin_persistent_windows_root


class PriorLaunchCloseProofMissing(PermissionError):
    """A verified consumed intent has no durable close evidence."""


def _read(control, path, held, limit=native._LIMIT):
    handle, identity = _pin_raw_object(control, path, held)
    return control.api.read_snapshot(handle, control.api.snapshot_length(handle, limit)), identity


def _absent(control, path):
    with ExitStack() as held:
        try:
            _pin_raw_object(control, path, held)
        except FileNotFoundError:
            return
    raise FileExistsError("native launch evidence already exists")


@contextmanager
def _stopped_data(receipt, *, verified_primary_anchor=None):
    from netconsole.backend.v2_product_primary_anchor import enrollment_for_receipt
    enrollment = enrollment_for_receipt(receipt, verified_primary_anchor=verified_primary_anchor)
    with pin_persistent_windows_root(receipt.root) as root, ExitStack() as held:
        if (root.volume_id, root.file_id) != (receipt.root_volume_id, receipt.root_file_id):
            raise PermissionError("rotation DATA enrollment changed")
        # All formal Catalog sessions hold the root marker read-pin. These
        # two exclusive write-capable exclusion handles only READ bytes.
        marker, marker_id = _pin_raw_object(root, receipt.root / _MARKER, held, write=receipt.primary_site_id is None)
        _ready_marker(enrollment, root.api.read_snapshot(marker, root.api.snapshot_length(marker, _MAX_MARKER)),
                      root.volume_id, root.file_id, primary=receipt.primary_site_id is not None)
        leaf = receipt.root / str(receipt.site_id)
        _, leaf_id = _pin_raw_object(root, leaf, held, directory=True)
        if receipt.primary_site_id is not None:
            primary = receipt.root / str(receipt.primary_site_id)
            _pin_raw_object(root, primary, held, directory=True)
            ready, _ = _pin_raw_object(root, primary / "ready", held)
            if root.api.snapshot_length(ready, 0) != 0:
                raise PermissionError("primary site readiness changed")
            selected, selected_id = _pin_raw_object(root, leaf / _ADDITIVE_MARKER, held, write=True)
            _ready_marker(enrollment, root.api.read_snapshot(selected, root.api.snapshot_length(selected, _MAX_MARKER)),
                          root.volume_id, root.file_id)
            if selected_id in {marker_id, leaf_id}:
                raise PermissionError("selected marker aliases primary")
        guard, guard_id = _pin_raw_object(root, leaf / PERSISTENT_COLLECTOR_GUARD_NAME, held, write=True)
        ready, ready_id = _pin_raw_object(root, leaf / "ready", held)
        if (
            len({root.file_id, marker_id, leaf_id, guard_id, ready_id}) != 5
            or root.api.snapshot_length(guard, 0) != 0 or root.api.snapshot_length(ready, 0) != 0
        ):
            raise PermissionError("rotation DATA exclusion unconfirmed")
        for domain in ("static", "dynamic", "tasks", "history"):
            path = leaf / (domain + ".sqlite3")
            _no_live_journals(path)
            handle, _ = _pin_raw_object(root, path, held)
            length = root.api.snapshot_length(handle, 1 << 50)
            _rollback_header(next(root.api.snapshot_chunks(handle, length), b""))
            _no_live_journals(path)
        closed = Event()
        held.callback(closed.set)
        yield _ReadOnlySite(leaf, receipt.site_id, closed)


@contextmanager
def _rename_ticket(control, path):
    if os.name != "nt":
        raise PermissionError("native launch rotation requires Windows")
    with ExitStack() as held:
        # GENERIC_READ | READ_CONTROL | DELETE, no sharing, OPEN_EXISTING,
        # OPEN_REPARSE_POINT. No path-based TOCTOU move.
        handle = control.api.create(str(path), 0x80030000, 0, None, 3, 0x00200000, None)
        handle, identity = control.api._checked_identity(handle, held, directory=False)
        control.acl.check(handle, protected=False)
        if f"{int(identity.volume):016x}" != control.volume_id:
            raise PermissionError("rotation ticket volume changed")
        yield handle, bytes(identity.file_id).hex()


class _RenameInfo(ctypes.Structure):
    _fields_ = [("flags", wintypes.DWORD), ("root", wintypes.HANDLE),
                ("name_bytes", wintypes.DWORD), ("name", wintypes.WCHAR * 1)]


def _move_ticket(handle, target):
    fn = ctypes.WinDLL("kernel32", use_last_error=True).SetFileInformationByHandle
    fn.argtypes = (wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD)
    fn.restype = wintypes.BOOL
    name = str(target).encode("utf-16-le")
    buffer = ctypes.create_string_buffer(_RenameInfo.name.offset + len(name) + 2)
    info = _RenameInfo.from_buffer(buffer)
    info.flags, info.root, info.name_bytes = 0, None, len(name)
    ctypes.memmove(ctypes.addressof(buffer) + _RenameInfo.name.offset, name, len(name))
    if not fn(handle, 3, ctypes.byref(buffer), len(buffer)):
        raise ctypes.WinError(ctypes.get_last_error())


def _ticket(raw, receipt):
    record = json.loads(raw)
    if (
        type(record) is not dict or record.keys() != native._FIELDS or native._canonical(record) != raw
        or record["kind"] != native._KIND or type(record["schema"]) is not int or record["schema"] != 1
        or record["site_id"] != str(receipt.site_id) or record["root_volume_id"] != receipt.root_volume_id
        or record["root_file_id"] != receipt.root_file_id or record["ready_marker_sha256"] != receipt.ready_marker_sha256
        or record["static_snapshot_sha256"] != receipt.static_snapshot_sha256
        or not _hex(record["launch_id"], 32) or record["launch_id"] == "0"*32
        or type(record["issued_at_unix"]) is not int or type(record["expires_at_unix"]) is not int
        or not 0 < record["expires_at_unix"] - record["issued_at_unix"] <= 900 or record["issued_at_unix"] > time()
    ):
        raise PermissionError("rotation ticket differs from protected scope")
    return record


def _ticket_predecessor(raw, receipt):
    """Resolve only a candidate predecessor; it confers no rotation authority."""
    try:
        return _ticket(raw, receipt), receipt
    except PermissionError:
        candidate = json.loads(raw)
        if (
            type(candidate) is not dict
            or not _hex(candidate.get("ready_marker_sha256"), 64)
            or not _hex(candidate.get("static_snapshot_sha256"), 64)
        ):
            raise PermissionError("Catalog predecessor generation is invalid")
        previous = replace(
            receipt, ready_marker_sha256=candidate["ready_marker_sha256"],
            static_snapshot_sha256=candidate["static_snapshot_sha256"],
        )
        if (
            previous.ready_marker_sha256 == receipt.ready_marker_sha256
        ):
            raise PermissionError("Catalog predecessor generation is not a verified successor")
        return _ticket(raw, previous), previous


def _verify_consumed_launch_close(selection, receipt, control, held, *, record, previous, consumed, consumed_id, forbidden):
    old = record["launch_id"]
    if consumed != native._consumed_bytes(previous, old, record) or consumed_id in forbidden:
        raise PermissionError("old launch consumption unconfirmed")
    try:
        closed, closed_id = _read(control, selection.location.directory / f"product-native-launch-{old}-closed.proof", held)
    except FileNotFoundError as exc:
        raise PriorLaunchCloseProofMissing("old consumed launch close proof missing") from exc
    advanced = previous != receipt
    runtime_successor = advanced and closed == native._catalog_successor_closed_bytes(
        previous, old, record, consumed, receipt, runtime_successor=True,
    )
    if advanced and selection.additive and not runtime_successor:
        raise PermissionError("additive Catalog rotation requires runtime successor proof")
    expected_closed = (
        native._catalog_successor_closed_bytes(previous, old, record, consumed, receipt,
                                               runtime_successor=runtime_successor)
        if advanced else native._closed_bytes(receipt, old, record, consumed)
    )
    if closed != expected_closed or closed_id in forbidden | {consumed_id}:
        raise PermissionError("old consumed launch closure unconfirmed")
    forbidden.update((consumed_id, closed_id))
    if advanced:
        current_ids = native._hold_catalog_successor(control, selection, receipt, held, runtime_successor=runtime_successor)
        if forbidden & current_ids:
            raise PermissionError("Catalog successor control aliases prior launch")
        forbidden.update(current_ids)


def require_retired_launch_closed(selection, receipt, control, held, *, launch_id, static_file_id):
    """Read exact, protected close evidence for an already retired launch."""
    if not _hex(launch_id, 32) or launch_id == "0" * 32:
        raise PermissionError("retired native launch identity is invalid")
    profile = selection.location.directory
    raw, retired_id = _read(control, profile / f"product-native-launch-{launch_id}-retired.json", held)
    record, previous = _ticket_predecessor(raw, receipt)
    forbidden = {control.file_id, receipt.root_file_id, static_file_id}
    if record["launch_id"] != launch_id or retired_id in forbidden:
        raise PermissionError("retired native launch differs from exact scope")
    forbidden.add(retired_id)
    consumed, consumed_id = _read(control, profile / f"product-native-launch-{launch_id}-consumed.proof", held)
    _verify_consumed_launch_close(
        selection, receipt, control, held, record=record, previous=previous, consumed=consumed,
        consumed_id=consumed_id, forbidden=forbidden,
    )


def _spent_grants(selection, receipt, control, held, site, old_launch):
    """No automatic adoption/deletion of pending grants, including old task-bound Quick Ping."""
    from netconsole.backend import (
        v2_product_heartbeat_approval as heartbeat, v2_product_switch_lldp_approval as switch,
        v2_product_fit_ap_optical_approval as fitap, v2_product_syslog_approval as syslog,
    )
    from netconsole.backend.v2_product_quick_ping_approval import read_product_quick_ping_approval
    from netconsole.backend.v2_product_syslog_evidence import ProtectedSyslogSegmentEvidence

    profile = selection.location.directory
    # Each launch-bound grant is verified against its own exact protected
    # consumed witness. No old grant becomes a new launch's authority.
    for module, folder in ((heartbeat, "heartbeat-evidence"), (switch, "switch-lldp-evidence"),
                           (fitap, "fit-ap-optical-evidence"), (syslog, "syslog-evidence")):
        try:
            record, _ = held.enter_context(_hold_product_grant(
                selection, receipt, filename=module._FILENAME, kind=module._KIND, fields=module._FIELDS,
            ))
        except FileNotFoundError:
            _absent(control, profile / module._FILENAME)
            continue
        previous = record["launch_id"]
        if not _hex(previous, 32):
            raise PermissionError("old native grant launch unconfirmed")
        if module is syslog:
            g = syslog._read_native_grant(selection, receipt, previous, record["settings_revision"])
            ProtectedSyslogSegmentEvidence(g.raw, g.proof, previous).read_close(
                static_file_id=g.static, history_file_id=g.history,
            )
            continue
        # Identical canonical consumed-proof format used by each existing
        # owner, scoped to its original immutable grant digest.
        base = {"schema": 1, "site_id": str(receipt.site_id), "launch_id": previous,
                "grant_sha256": sha256(native._canonical(record)).hexdigest()}
        if module is heartbeat:
            run = str(decode_id(record["run_id"]))
            name = f"heartbeat-site-{receipt.site_id}-run-{run}-consumed.proof"
            expected = dict(base, kind="netconsole-v2-product-heartbeat-consumed-proof",
                            run_id=run, slots=len(record["slots"]))
        else:
            session = str(decode_id(record["session_id"]))
            if module is switch:
                name = f"switch-lldp-{receipt.site_id}-{session}-consumed.proof"
                expected = dict(base, kind="netconsole-v2-product-switch-lldp-consumed-proof", session_id=session)
            else:
                seq = str(decode_id(record["sequence"]))
                name = f"fit-ap-optical-{receipt.site_id}-{session}-{seq}-consumed.proof"
                expected = dict(base, kind="netconsole-v2-product-fit-ap-optical-consumed-proof",
                                session_id=session, sequence=seq)
        evidence = held.enter_context(_protected_profile(profile / folder))
        if (evidence.volume_id, evidence.file_id) != (record["evidence_volume_id"], record["evidence_file_id"]):
            raise PermissionError("old grant evidence profile changed")
        proof, ident = _read(evidence, profile / folder / name, held)
        if proof != native._canonical(expected) or ident in {evidence.file_id, control.file_id}:
            raise PermissionError("old native grant consumption unconfirmed")
    try:
        _, _id = _pin_raw_object(control, profile / "product-quick-ping-approval.json", held)
    except FileNotFoundError:
        return
    approval, _ = read_product_quick_ping_approval(selection, receipt, old_launch)
    _require_completed_facts_scope(site, approval.start.scope.approved_request, approval.start.approved_admission)


def rotate_stopped_product_native_launch(selection, receipt, *, verified_primary_anchor=None):
    """Only from fixed trusted Product startup; generate identity, never collection permission.

    A prior consumed ticket requires its exact durable close proof. Pending
    old collector grants block; no evidence or DATA is removed or overwritten.
    """
    fresh, _ = _rotate_product_native_launch(selection, receipt, verified_primary_anchor=verified_primary_anchor)
    return fresh


def rotate_interrupted_product_native_launch(selection, receipt, writer_lifetime: ExitStack, *, verified_primary_anchor=None):
    """Recover the selected fixed Product writer after normal rotation refused."""
    if not isinstance(writer_lifetime, ExitStack):
        raise TypeError("interrupted launch requires managed writer lifetime")
    return _rotate_product_native_launch(
        selection, receipt, verified_primary_anchor=verified_primary_anchor, writer_lifetime=writer_lifetime,
    )


def _rotate_product_native_launch(selection, receipt, *, verified_primary_anchor=None, writer_lifetime=None):
    interrupted = writer_lifetime is not None
    if (
        type(selection) is not ApprovedCatalogSelection or type(receipt) is not ApprovedCatalogReceipt
        or selection.additive != (receipt.primary_site_id is not None) or selection.site_id != receipt.site_id
        or receipt.root.is_relative_to(selection.location.directory)
        or selection.location.directory.is_relative_to(receipt.root)
    ):
        raise PermissionError("rotation requires selected Product scope")
    profile = selection.location.directory
    ticket = profile / native._FILENAME
    with _protected_profile(profile) as control, ExitStack() as held:
        if (control.volume_id, control.file_id) != (selection.location.volume_id, selection.location.file_id):
            raise PermissionError("rotation CONTROL identity changed")
        verify_anchor = None
        if interrupted and selection.additive:
            from netconsole.backend.v2_persistent_catalog_writer import hold_additive_writer_anchor
            from netconsole.backend.v2_product_primary_anchor import enrollment_for_receipt

            enrollment = enrollment_for_receipt(receipt, verified_primary_anchor=verified_primary_anchor)
            verify_anchor = held.enter_context(hold_additive_writer_anchor(selection, receipt, enrollment))
        stopped = held.enter_context(ExitStack())
        with _rename_ticket(control, ticket) as (handle, old_id):
            raw = control.api.read_snapshot(handle, control.api.snapshot_length(handle, native._LIMIT))
            record, previous = _ticket_predecessor(raw, receipt)
            advanced = previous != receipt
            old = record["launch_id"]
            consumed_path = profile / f"product-native-launch-{old}-consumed.proof"
            closed_path = profile / f"product-native-launch-{old}-closed.proof"
            forbidden = {control.file_id, receipt.root_file_id, old_id}
            try:
                consumed, consumed_id = _read(control, consumed_path, held)
            except FileNotFoundError:
                if interrupted or advanced or time() < record["expires_at_unix"]:
                    raise PermissionError("old unconsumed launch remains current")
                _absent(control, closed_path)
            else:
                if len(forbidden) != 3:
                    raise PermissionError("old launch consumption unconfirmed")
                if interrupted:
                    if consumed != native._consumed_bytes(previous, old, record) or consumed_id in forbidden:
                        raise PermissionError("interrupted launch differs from exact consumed generation")
                    _absent(control, closed_path)
                    forbidden.add(consumed_id)
                else:
                    _verify_consumed_launch_close(
                        selection, receipt, control, held, record=record, previous=previous, consumed=consumed,
                        consumed_id=consumed_id, forbidden=forbidden,
                    )
            site = stopped.enter_context(_stopped_data(receipt, **({"verified_primary_anchor": verified_primary_anchor} if verified_primary_anchor is not None else {})))
            if interrupted:
                from netconsole.backend.v2_product_abrupt_writer_recovery import (
                    verify_abrupt_writer, verify_interrupted_tasks,
                )
                from netconsole.backend.v2_product_closed_config_upgrade import _verify_pending_config_proofs
                from netconsole.backend.v2_product_primary_anchor import verify_site_static_ancestor

                verify_abrupt_writer(control, previous, site, held, launch_id=old, consumed=consumed,
                                     consumed_id=consumed_id, forbidden=forbidden)
                current_ids = native._hold_catalog_successor(control, selection, receipt, held, runtime_successor=True)
                if forbidden & current_ids:
                    raise PermissionError("interrupted launch receipt aliases prior launch")
                forbidden.update(current_ids)
                verify_site_static_ancestor(
                    selection, receipt, previous.ready_marker_sha256, previous.static_snapshot_sha256,
                )
                _verify_pending_config_proofs(control, receipt, held)
                verify_interrupted_tasks(site, prior_launch_id=old, receipt=receipt)
            if advanced or interrupted:
                from netconsole.backend.v2_persistent_catalog_writer import _static_snapshot
                from netconsole.repositories.v2_integer_foundation import PersistentIntegerSite

                if sha256(_static_snapshot(PersistentIntegerSite(receipt.root, site.site_id))).hexdigest() != (
                    receipt.static_snapshot_sha256
                ):
                    raise PermissionError("Catalog successor Static differs from verified final generation")
            if not selection.additive and not interrupted:
                _spent_grants(selection, receipt, control, held, site, old)
            archive = profile / f"product-native-launch-{old}-retired.json"
            _absent(control, archive)
            fresh = token_hex(16)
            if not _hex(fresh, 32) or fresh in ("0"*32, old):
                raise PermissionError("fresh launch identity unconfirmed")
            for suffix in ("consumed.proof", "closed.proof", "retired.json", "writer.proof"):
                _absent(control, profile / f"product-native-launch-{fresh}-{suffix}")
            if verify_anchor is not None:
                verify_anchor()
            _move_ticket(handle, archive)
        moved, ident = _read(control, archive, held)
        if moved != raw or ident != old_id:
            raise PermissionError("retired native launch readback unconfirmed")
        _absent(control, ticket)
        issued = int(time())
        fresh_record = dict(
            record, launch_id=fresh, issued_at_unix=issued, expires_at_unix=issued+900,
            ready_marker_sha256=receipt.ready_marker_sha256, static_snapshot_sha256=receipt.static_snapshot_sha256,
        )
        replacement = native._canonical(fresh_record)
        with ExitStack() as writer:
            handle, new_id = _create_file(control, ticket, writer, forbidden)
            _write_marker_handle(handle, replacement)
            control.api.rewind(handle)
            if control.api.read_snapshot(handle, control.api.snapshot_length(handle, native._LIMIT)) != replacement:
                raise PermissionError("new launch ticket readback unconfirmed")
            if interrupted:
                # The successor that proved the interruption must claim the
                # ticket before publishing it. A competing ordinary startup
                # must never consume the renewed identity without that proof.
                native._consume_held_launch(control, receipt, fresh_record, held, writer_lifetime)
            # A normal consumer cannot open the ticket before DATA exclusion releases.
            stopped.close()
        readback, new_readback_id = _read(control, ticket, held)
        if readback != replacement or new_id != new_readback_id:
            raise PermissionError("new launch ticket identity changed")
        return fresh, old if interrupted else None

def stage_first_additive_runtime_launch(selection, receipt, *, verified_primary_anchor=None):
    """Trusted Product child startup after protected roster selection.

    Never overwrite or recreate an uncertain prior launch. Guard and both
    READY markers are verified before any protected ticket publication.
    """
    if (not selection.additive or receipt.primary_site_id is None or selection.site_id != receipt.site_id):
        raise PermissionError("first additive runtime launch requires explicit protected roster entry")
    profile = selection.location.directory
    with _protected_profile(profile) as control, ExitStack() as held:
        if (control.volume_id, control.file_id) != (selection.location.volume_id, selection.location.file_id):
            raise PermissionError("additive launch CONTROL identity changed")
        ticket = profile / native._FILENAME
        _absent(control, ticket)
        # A missing ticket with any earlier launch evidence is ambiguous,
        # not permission to regenerate a session.
        if any(profile.glob("product-native-launch-*")):
            raise PermissionError("additive native launch predecessor evidence exists")
        stopped = held.enter_context(ExitStack())
        stopped.enter_context(_stopped_data(receipt, **({"verified_primary_anchor": verified_primary_anchor} if verified_primary_anchor is not None else {})))
        fresh = token_hex(16)
        issued = int(time())
        record = dict(kind=native._KIND, schema=1, site_id=str(receipt.site_id),
                      root_volume_id=receipt.root_volume_id, root_file_id=receipt.root_file_id,
                      ready_marker_sha256=receipt.ready_marker_sha256, static_snapshot_sha256=receipt.static_snapshot_sha256,
                      launch_id=fresh, issued_at_unix=issued, expires_at_unix=issued+900)
        payload = native._canonical(record)
        with ExitStack() as writer:
            handle, identity = _create_file(control, ticket, writer, {control.file_id, receipt.root_file_id})
            _write_marker_handle(handle, payload)
            control.api.rewind(handle)
            if control.api.read_snapshot(handle, control.api.snapshot_length(handle, native._LIMIT)) != payload:
                raise PermissionError("first additive launch write unconfirmed")
            # Do not let a second child consume the ticket while our own
            # startup guard is still held.
            stopped.close()
        raw, actual = _read(control, ticket, held)
        if identity != actual or raw != payload:
            raise PermissionError("first additive launch publication unconfirmed")
        return fresh
