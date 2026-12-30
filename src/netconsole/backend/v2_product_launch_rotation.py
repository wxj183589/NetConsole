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


_ADDITIVE_STAGE = "product-native-launch-additive-staged.json"
_HANDOFF_KIND = "netconsole-v2-product-additive-writer-handoff"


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
        or (record["kind"] != native._KIND
            and (receipt.primary_site_id is None or record["kind"] != native._RECOVERY_KIND))
        or type(record["schema"]) is not int or record["schema"] != 1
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


def _launch_scope(record, file_id):
    return {
        "launch_id": record["launch_id"], "file_id": file_id,
        "sha256": sha256(native._canonical(record)).hexdigest(),
    }


def _handoff_path(control, launch_id):
    return control.canonical_root / f"product-native-launch-{launch_id}-handoff.proof"


def _handoff(control, receipt, held, record, ticket_id):
    launch_id = record["launch_id"]
    pending = _handoff_path(control, launch_id)
    ready = _handoff_ready(control, launch_id)
    try:
        raw, identity = _read(control, pending, held)
    except FileNotFoundError:
        try:
            raw, identity = _read(control, ready, held)
        except FileNotFoundError:
            if record["kind"] == native._RECOVERY_KIND:
                raise PermissionError("additive recovery has no handoff evidence")
            return None
        completed = True
    else:
        _absent(control, ready)
        completed = False
    proof = json.loads(raw)
    if type(proof) is not dict:
        raise PermissionError("additive handoff is malformed")
    previous, origin = proof.get("previous"), proof.get("origin")
    for scope in (previous, origin):
        if (
            type(scope) is not dict or scope.keys() != {"launch_id", "file_id", "sha256"}
            or not _hex(scope["launch_id"], 32) or scope["launch_id"] in {"0" * 32, record["launch_id"]}
            or not _hex(scope["file_id"], 32) or not _hex(scope["sha256"], 64)
        ):
            raise PermissionError("additive handoff predecessor is malformed")
    forbidden = {control.file_id, receipt.root_file_id, ticket_id, previous["file_id"], origin["file_id"]}
    expected = _handoff_payload(control, record, ticket_id, previous, origin)
    if record["kind"] != native._RECOVERY_KIND or raw != native._canonical(expected) or identity in forbidden:
        raise PermissionError("additive handoff differs from protected scope")
    return proof, identity, completed


def _handoff_payload(control, record, ticket_id, previous, origin):
    return {
        "kind": _HANDOFF_KIND, "schema": 1, "control_volume_id": control.volume_id,
        "control_file_id": control.file_id, "successor": _launch_scope(record, ticket_id),
        "previous": previous, "origin": origin,
    }


def _handoff_ready(control, launch_id):
    return control.canonical_root / f"product-native-launch-{launch_id}-handoff-ready.proof"


def _write_evidence(control, path, payload, forbidden):
    with ExitStack() as writer:
        handle, identity = _create_file(control, path, writer, forbidden)
        _write_marker_handle(handle, payload)
        control.api.rewind(handle)
        if control.api.read_snapshot(handle, control.api.snapshot_length(handle, native._LIMIT)) != payload:
            raise PermissionError("additive handoff evidence readback differs")
    return identity


def _verify_writer_witness(control, previous, site, held, record, forbidden):
    from netconsole.backend.v2_product_abrupt_writer_recovery import verify_abrupt_writer

    old = record["launch_id"]
    profile = control.canonical_root
    _absent(control, profile / f"product-native-launch-{old}-closed.proof")
    consumed, consumed_id = _read(control, profile / f"product-native-launch-{old}-consumed.proof", held)
    if consumed != native._consumed_bytes(previous, old, record) or consumed_id in forbidden:
        raise PermissionError("additive handoff writer consumption differs")
    forbidden.add(consumed_id)
    verify_abrupt_writer(control, previous, site, held, launch_id=old, consumed=consumed,
                         consumed_id=consumed_id, forbidden=forbidden)


def _verified_writer(control, receipt, site, held, raw, ticket_id, expected, forbidden):
    record, previous = _ticket_predecessor(raw, receipt)
    if _launch_scope(record, ticket_id) != expected or ticket_id in forbidden:
        raise PermissionError("additive handoff writer ticket differs")
    forbidden.add(ticket_id)
    _verify_writer_witness(control, previous, site, held, record, forbidden)
    return record, previous


def require_retired_writer_exited(selection, receipt, site, control, held, *, launch_id, static_file_id):
    """Reverify a protected archived writer while the caller holds exclusive DATA."""
    from netconsole.backend.v2_product_primary_anchor import verify_site_static_ancestor

    location = selection.location
    if (not _hex(launch_id, 32) or launch_id == "0" * 32 or not site.active()
            or (site.site_id, site.directory) != (receipt.site_id, receipt.root / str(receipt.site_id))
            or (control.volume_id, control.file_id) != (location.volume_id, location.file_id)):
        raise PermissionError("archived writer recovery differs from the selected site")
    raw, retired_id = _read(control, location.directory / f"product-native-launch-{launch_id}-retired.json", held)
    record, previous = _ticket_predecessor(raw, receipt)
    forbidden = {control.file_id, receipt.root_file_id, static_file_id}
    if record["launch_id"] != launch_id or retired_id in forbidden:
        raise PermissionError("archived writer ticket differs from its original launch")
    _verify_writer_witness(control, previous, site, held, record, forbidden | {retired_id})
    verify_site_static_ancestor(selection, receipt, previous.ready_marker_sha256, previous.static_snapshot_sha256)


def _verified_handoff_writers(selection, control, receipt, site, held, raw, ticket_id, direct, origin, forbidden):
    from netconsole.backend.v2_product_primary_anchor import verify_site_static_ancestor

    scope = direct
    interim = []
    while True:
        record, previous = _verified_writer(control, receipt, site, held, raw, ticket_id, scope, forbidden)
        if scope == origin:
            return previous, tuple(interim)
        handoff = _handoff(control, receipt, held, record, ticket_id)
        if handoff is None or handoff[2] or handoff[0]["origin"] != origin or handoff[1] in forbidden:
            raise PermissionError("additive predecessor handoff chain differs")
        forbidden.add(handoff[1])
        verify_site_static_ancestor(selection, receipt, previous.ready_marker_sha256, previous.static_snapshot_sha256)
        interim.append(scope["launch_id"])
        scope = handoff[0]["previous"]
        archive = control.canonical_root / f"product-native-launch-{scope['launch_id']}-retired.json"
        raw, ticket_id = _read(control, archive, held)


def _validate_interrupted_site(selection, receipt, control, held, site, previous, old, forbidden):
    from netconsole.backend.v2_persistent_catalog_writer import _static_snapshot
    from netconsole.backend.v2_product_abrupt_writer_recovery import verify_interrupted_tasks
    from netconsole.backend.v2_product_closed_config_upgrade import _verify_pending_config_proofs
    from netconsole.backend.v2_product_primary_anchor import verify_site_static_ancestor
    from netconsole.repositories.v2_integer_foundation import PersistentIntegerSite

    current_ids = native._hold_catalog_successor(control, selection, receipt, held, runtime_successor=True)
    if forbidden & current_ids:
        raise PermissionError("interrupted launch receipt aliases prior launch")
    forbidden.update(current_ids)
    verify_site_static_ancestor(
        selection, receipt, previous.ready_marker_sha256, previous.static_snapshot_sha256,
    )
    _verify_pending_config_proofs(control, receipt, held)
    verify_interrupted_tasks(site, prior_launch_id=old, receipt=receipt)
    if sha256(_static_snapshot(PersistentIntegerSite(receipt.root, site.site_id))).hexdigest() != receipt.static_snapshot_sha256:
        raise PermissionError("Catalog successor Static differs from verified final generation")


def _rotate_additive_writer(selection, receipt, control, writer_lifetime, *, verified_primary_anchor):
    from netconsole.backend.v2_persistent_catalog_writer import hold_additive_writer_anchor
    from netconsole.backend.v2_product_primary_anchor import enrollment_for_receipt

    profile = selection.location.directory
    ticket = profile / native._FILENAME
    stage = profile / _ADDITIVE_STAGE
    with ExitStack() as held, ExitStack() as stopped:
        try:
            candidate, candidate_id = held.enter_context(_rename_ticket(control, stage))
        except FileNotFoundError:
            candidate = None
        staged = candidate is not None
        published = False
        # Validate the fixed ticket under the same exclusion as publication.
        with ExitStack() as current:
            try:
                handle, current_id = current.enter_context(_rename_ticket(control, ticket))
            except FileNotFoundError:
                handle = None
            if handle is None and candidate is None:
                return None
            raw = None if handle is None else _handle_bytes(control, handle)
            current_record = None if raw is None else _ticket_predecessor(raw, receipt)[0]
            if candidate is None and current_record is not None:
                handoff = _handoff(control, receipt, held, current_record, current_id)
                if handoff is not None:
                    try:
                        _absent(control, profile / f"product-native-launch-{current_record['launch_id']}-consumed.proof")
                    except FileExistsError:
                        pass
                    else:
                        # Published by the prior process, but still unconsumed.
                        candidate, candidate_id = handle, current_id
                        candidate_record = _ticket(raw, receipt)
                        handle = None
                        published = True
            if staged:
                candidate_record = _ticket(_handle_bytes(control, candidate), receipt)
                handoff = _handoff(control, receipt, held, candidate_record, candidate_id)
                if handoff is None:
                    raise PermissionError("staged additive ticket has no handoff evidence")
            if candidate is None and current_record is not None:
                old = current_record["launch_id"]
                # A clean close takes the existing normal rotation path.
                try:
                    _absent(control, profile / f"product-native-launch-{old}-closed.proof")
                    _read(control, profile / f"product-native-launch-{old}-consumed.proof", held)
                except (FileExistsError, FileNotFoundError):
                    return None
                direct = _launch_scope(current_record, current_id)
                # A pending handoff may already have started a resident round.
                # Keep the original owner and prove each intervening writer.
                origin = direct if handoff is None or handoff[2] else handoff[0]["origin"]
            else:
                proof, _, completed = handoff
                if completed:
                    raise PermissionError("unconsumed additive ticket already has readiness evidence")
                direct, origin = proof["previous"], proof["origin"]
            enrollment = enrollment_for_receipt(receipt, verified_primary_anchor=verified_primary_anchor)
            verify_anchor = held.enter_context(hold_additive_writer_anchor(selection, receipt, enrollment))
            site = stopped.enter_context(_stopped_data(receipt, verified_primary_anchor=verified_primary_anchor))
            archive = profile / f"product-native-launch-{direct['launch_id']}-retired.json"
            if handle is None:
                old_raw, old_id = _read(control, archive, held)
            else:
                _absent(control, archive)
                old_raw, old_id = raw, current_id
            forbidden = {control.file_id, receipt.root_file_id}
            if candidate is not None:
                forbidden.update((candidate_id, handoff[1]))
                fresh = candidate_record["launch_id"]
                for suffix in ("consumed.proof", "closed.proof", "retired.json", "writer.proof", "handoff-ready.proof"):
                    _absent(control, profile / f"product-native-launch-{fresh}-{suffix}")
            previous, interim = _verified_handoff_writers(
                selection, control, receipt, site, held, old_raw, old_id, direct, origin, forbidden,
            )
            _validate_interrupted_site(selection, receipt, control, held, site, previous, origin["launch_id"], forbidden)
            verify_anchor()
            if candidate is None:
                candidate_record = _fresh_record(receipt, current_record, kind=native._RECOVERY_KIND)
                fresh = candidate_record["launch_id"]
                for suffix in ("consumed.proof", "closed.proof", "retired.json", "writer.proof", "handoff-ready.proof"):
                    _absent(control, profile / f"product-native-launch-{fresh}-{suffix}")
                # PREPARE uses an unguessable intermediate name so a partial
                # write cannot leave a false fixed name behind.
                prepare = profile / f"product-native-launch-{fresh}-prepare.json"
                candidate_id = _write_evidence(control, prepare, native._canonical(candidate_record), forbidden)
                proof = _handoff_payload(control, candidate_record, candidate_id, direct, origin)
                _write_evidence(control, _handoff_path(control, fresh), native._canonical(proof), forbidden | {candidate_id})
                candidate, actual = held.enter_context(_rename_ticket(control, prepare))
                if candidate_id != actual or _handle_bytes(control, candidate) != native._canonical(candidate_record):
                    raise PermissionError("prepared additive ticket readback differs")
                _move_ticket(candidate, stage)
            if handle is not None:
                _move_ticket(handle, archive)
                current.close()
                if _read(control, archive, held) != (old_raw, old_id):
                    raise PermissionError("retired additive ticket readback differs")
            if not published:
                _move_ticket(candidate, ticket)
            # Each resumed claim has re-established stopped DATA, exact writer
            # evidence and current enrollment. Intent age is irrelevant here.
            native._consume_held_launch(control, receipt, candidate_record, held, writer_lifetime,
                                        verified_recovery=True)
            return fresh, origin["launch_id"], interim


def claim_additive_writer_handoff(selection, receipt, writer_lifetime, *, verified_primary_anchor=None):
    """Resume or start a protected additive abrupt-writer handoff."""
    if (type(selection) is not ApprovedCatalogSelection or type(receipt) is not ApprovedCatalogReceipt
            or not selection.additive or selection.site_id != receipt.site_id or receipt.primary_site_id is None
            or receipt.root.is_relative_to(selection.location.directory)
            or selection.location.directory.is_relative_to(receipt.root)
            or not isinstance(writer_lifetime, ExitStack)):
        raise PermissionError("additive handoff requires managed selected-site writer")
    with _protected_profile(selection.location.directory) as control:
        if (control.volume_id, control.file_id) != (selection.location.volume_id, selection.location.file_id):
            raise PermissionError("additive handoff CONTROL identity changed")
        return _rotate_additive_writer(selection, receipt, control, writer_lifetime,
                                       verified_primary_anchor=verified_primary_anchor)


def persist_additive_handoff_ready(selection, receipt, launch_id):
    """Commit the handoff after startup recovery and before requests can run."""
    with native._hold_launch_record(selection, receipt) as (record, control), ExitStack() as held:
        if record["launch_id"] != launch_id:
            raise PermissionError("additive handoff readiness launch changed")
        _, ticket_id = _read(control, control.canonical_root / native._FILENAME, held)
        result = _handoff(control, receipt, held, record, ticket_id)
        if result is None:
            raise PermissionError("additive handoff readiness evidence missing")
        proof, identity, completed = result
        if completed:
            raise PermissionError("additive handoff already marked ready")
        pending = _handoff_path(control, launch_id)
        ready = _handoff_ready(control, launch_id)
        payload = native._canonical(proof)
        held.close()
        with _rename_ticket(control, pending) as (handle, actual):
            if actual != identity or _handle_bytes(control, handle) != payload:
                raise PermissionError("additive handoff changed before readiness")
            _move_ticket(handle, ready)
        if _read(control, ready, held) != (payload, identity):
            raise PermissionError("additive handoff readiness readback differs")


def _handle_bytes(control, handle):
    return control.api.read_snapshot(handle, control.api.snapshot_length(handle, native._LIMIT))


def _fresh_record(receipt, record, *, kind=native._KIND):
    fresh = token_hex(16)
    if not _hex(fresh, 32) or fresh in ("0" * 32, record["launch_id"]):
        raise PermissionError("fresh launch identity unconfirmed")
    issued = int(time())
    return dict(record, kind=kind, launch_id=fresh, issued_at_unix=issued, expires_at_unix=issued + 900,
                ready_marker_sha256=receipt.ready_marker_sha256, static_snapshot_sha256=receipt.static_snapshot_sha256)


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
    if selection.additive:
        result = claim_additive_writer_handoff(
            selection, receipt, writer_lifetime, verified_primary_anchor=verified_primary_anchor,
        )
        if result is None:
            raise PermissionError("additive launch has no interrupted handoff")
        launch_id, origin, _ = result
        return launch_id, origin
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
        stopped = held.enter_context(ExitStack())
        with _rename_ticket(control, ticket) as (handle, old_id):
            if selection.additive:
                _absent(control, profile / _ADDITIVE_STAGE)
            raw = _handle_bytes(control, handle)
            record, previous = _ticket_predecessor(raw, receipt)
            advanced = previous != receipt
            old = record["launch_id"]
            consumed_path = profile / f"product-native-launch-{old}-consumed.proof"
            closed_path = profile / f"product-native-launch-{old}-closed.proof"
            forbidden = {control.file_id, receipt.root_file_id, old_id}
            try:
                consumed, consumed_id = _read(control, consumed_path, held)
            except FileNotFoundError:
                if record["kind"] == native._RECOVERY_KIND:
                    raise PermissionError("additive recovery intent requires exact handoff")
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
                from netconsole.backend.v2_product_abrupt_writer_recovery import verify_abrupt_writer

                verify_abrupt_writer(control, previous, site, held, launch_id=old, consumed=consumed,
                                     consumed_id=consumed_id, forbidden=forbidden)
                _validate_interrupted_site(selection, receipt, control, held, site, previous, old, forbidden)
            elif advanced:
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
            fresh_record = _fresh_record(receipt, record)
            fresh = fresh_record["launch_id"]
            for suffix in ("consumed.proof", "closed.proof", "retired.json", "writer.proof"):
                _absent(control, profile / f"product-native-launch-{fresh}-{suffix}")
            _move_ticket(handle, archive)
        moved, ident = _read(control, archive, held)
        if moved != raw or ident != old_id:
            raise PermissionError("retired native launch readback unconfirmed")
        _absent(control, ticket)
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
