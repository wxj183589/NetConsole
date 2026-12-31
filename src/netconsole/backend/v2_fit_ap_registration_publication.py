"""Private v4 registration writer using the existing native publication witness."""

from contextlib import ExitStack, closing
from hashlib import sha256
import json
import sqlite3
from threading import Event
from types import SimpleNamespace

from netconsole.application.rail_transit.v2_integer_persistent_bootstrap import _verify_built_site, _write_marker_handle
from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object
from netconsole.backend.v2_persistent_catalog_writer import _GRANT, _parse_grant, _require_no_additive_successor
from netconsole.backend.v2_product_first_run import verify_first_run_completion
from netconsole.backend.v2_product_primary_anchor import enrollment_for_receipt
from netconsole.backend.v2_product_static_publication import (
    FIT_AP_SPLIT_REGISTRATION, _read, require_no_pending_publication, retire_pending_publication, stage_pending_publication,
)
from netconsole.repositories.v2_fit_ap_static_registration import register_verified_fit_ap
from netconsole.repositories.v2_fit_ap_static_schema import FIT_AP_SPLIT_SITE_VERSION
from netconsole.repositories.v2_integer_foundation import _DATA_LAYERS, _split_static_bytes, _verify_split_static_ddl
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite, _no_live_journals, _ready_marker, _rollback_header
from netconsole.storage.v2_catalog_operator_receipt import _parse, _protected_profile, read_fixed_catalog_selection
from netconsole.storage.v2_persistent_bootstrap import PERSISTENT_COLLECTOR_GUARD_NAME, pin_persistent_windows_root


def publish_fit_ap_registration(operator, *, launch_id, observation, verify_observation):
    """Publish one registration under the existing explicit write approval.

    The evidence callback receives the owned four-store reader, the original
    observation, and whether a new observation requires freshness. It must
    not acquire a second writer. No route or grant minting is provided here.
    An interrupted publication blocks another write until stopped recovery.
    """
    if type(launch_id) is not str or len(launch_id) != 32 or any(c not in "0123456789abcdef" for c in launch_id):
        raise ValueError("exact registration writer launch is required")
    selection = read_fixed_catalog_selection(operator)
    if selection.additive or selection.site_id != observation.site_id:
        raise PermissionError("registration requires the selected split primary site")
    location = selection.location
    with _protected_profile(location.directory) as control, ExitStack() as held:
        if (control.volume_id, control.file_id) != (location.volume_id, location.file_id):
            raise PermissionError("registration CONTROL identity changed")
        require_no_pending_publication(control.canonical_root)
        rh, receipt_id = _pin_raw_object(control, control.canonical_root / "catalog-enrollment.json", held, write=True)
        receipt_raw = _read(control, rh)
        receipt = _parse(receipt_raw, location, selection.site_id, FIT_AP_SPLIT_SITE_VERSION)
        verify_first_run_completion(operator, receipt)
        gh, grant_id = _pin_raw_object(control, control.canonical_root / _GRANT, held)
        _parse_grant(_read(control, gh), receipt)
        if len({control.file_id, receipt_id, grant_id}) != 3:
            raise PermissionError("registration CONTROL objects alias")
        enrollment = enrollment_for_receipt(receipt)
        root = held.enter_context(pin_persistent_windows_root(receipt.root))
        if (root.volume_id, root.file_id) != (receipt.root_volume_id, receipt.root_file_id):
            raise PermissionError("registration DATA root identity changed")
        _require_no_additive_successor(root.canonical_root, receipt.site_id)
        mh, marker_id = _pin_raw_object(root, root.canonical_root / ".netconsole-v2-persistent", held, write=True)
        marker_raw = _read(root, mh)
        _ready_marker(enrollment, marker_raw, root.volume_id, root.file_id)
        directory = root.canonical_root / str(receipt.site_id)
        _, directory_id = _pin_raw_object(root, directory, held, directory=True)
        guard, guard_id = _pin_raw_object(root, directory / PERSISTENT_COLLECTOR_GUARD_NAME, held, write=True)
        if root.api.snapshot_length(guard, 0) != 0:
            raise PermissionError("registration collector guard is not empty")
        ready, ready_id = _pin_raw_object(root, directory / "ready", held)
        if root.api.snapshot_length(ready, 0) != 0:
            raise PermissionError("registration site readiness is not empty")
        layers = {layer: _pin_raw_object(root, directory / layer, held, directory=True)[1] for layer in _DATA_LAYERS}
        raw_id = layers["raw"]
        ids = {}
        for domain in ("static", "dynamic", "tasks", "history"):
            path = directory / f"{domain}.sqlite3"
            _no_live_journals(path)
            if domain == "static":
                # Retain the physical file without denying SQLite its write
                # handle. The guard and SQLite transaction own the write fence.
                handle, identity = root.api.open_checked(path, held, directory=False, read_control=True, pinned_index=True)
                root.acl.check(handle, protected=False)
                if f"{int(identity.volume):016x}" != root.volume_id:
                    raise PermissionError("registration Static volume changed")
                file_id = bytes(identity.file_id).hex()
            else:
                handle, file_id = _pin_raw_object(root, path, held)
            length = root.api.snapshot_length(handle, 1 << 50)
            _rollback_header(next(root.api.snapshot_chunks(handle, length), b""))
            ids[domain] = file_id
        data_ids = (root.file_id, directory_id, marker_id, guard_id, ready_id, *layers.values(), *ids.values())
        if len(set(data_ids)) != len(data_ids) or (root.volume_id == control.volume_id
                and set(data_ids) & {control.file_id, receipt_id, grant_id}):
            raise PermissionError("registration protected file identities alias")
        _verify_built_site(directory, receipt.site_id, require_collector_guard=True, site_schema=receipt.site_schema)
        require_no_pending_publication(control.canonical_root)
        closed = Event()
        held.callback(closed.set)
        reader = _ReadOnlySite(directory, receipt.site_id, closed, site_schema=receipt.site_schema)
        uri = (directory / "static.sqlite3").as_uri() + "?mode=rw"
        with closing(sqlite3.connect(uri, uri=True)) as db, db:
            db.execute("PRAGMA foreign_keys=ON")
            if db.execute("PRAGMA journal_mode").fetchone() != ("delete",):
                raise PermissionError("registration requires DELETE journal mode")
            db.execute("PRAGMA synchronous=FULL")
            db.execute("BEGIN IMMEDIATE")
            _verify_split_static_ddl(db)
            before = _split_static_bytes(db, receipt.site_id)
            if sha256(before).hexdigest() != receipt.static_snapshot_sha256:
                raise PermissionError("registration Static differs from its published receipt")
            result = register_verified_fit_ap(db, observation, verify_observation=lambda row, fresh: verify_observation(reader, row, fresh))
            after = _split_static_bytes(db, receipt.site_id)
            if after == before:
                return result
            _require_no_additive_successor(root.canonical_root, receipt.site_id)
            # The witness format is the existing protected Static publication
            # record, including the physical pins and actual process identity.
            witness_scope = SimpleNamespace(
                runtime_pins=SimpleNamespace(**{f"{domain}_file_id": file_id for domain, file_id in ids.items()},
                                             reservation=SimpleNamespace(guard_file_id=guard_id), raw_layer_id=raw_id),
                grant_id=grant_id, receipt=receipt, marker_value=json.loads(marker_raw),
                directory_id=SimpleNamespace(file_id=bytes.fromhex(directory_id)),
                marker_id=SimpleNamespace(file_id=bytes.fromhex(marker_id)),
                receipt_id=bytes.fromhex(receipt_id),
                control=control, root=root, launch_id=launch_id,
            )
            witness = stage_pending_publication(witness_scope, marker_raw, receipt_raw, sha256(after).hexdigest(),
                                                FIT_AP_SPLIT_REGISTRATION)
        # Do not catch or retry a failed publication here. The original
        # witness is still present and blocks writes until stopped recovery.
        with closing(sqlite3.connect((directory / "static.sqlite3").as_uri() + "?mode=ro", uri=True)) as db:
            if _split_static_bytes(db, receipt.site_id) != after:
                raise PermissionError("committed registration Static differs from the staged generation")
        successor = json.loads(witness.payload)
        next_marker, next_receipt = successor["next_marker"].encode(), successor["next_receipt"].encode()
        _write_marker_handle(mh, next_marker)
        _write_marker_handle(rh, next_receipt)
        if (_read(root, mh), _read(control, rh)) != (next_marker, next_receipt):
            raise PermissionError("registration publication readback differs")
        published = _parse(next_receipt, location, selection.site_id, FIT_AP_SPLIT_SITE_VERSION)
        _ready_marker(enrollment_for_receipt(published), next_marker, root.volume_id, root.file_id)
        retire_pending_publication(control, witness)
        return result
