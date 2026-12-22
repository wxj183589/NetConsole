"""Managed loopback child for the optional persistent V2 Catalog."""
from __future__ import annotations

from contextlib import ExitStack, closing
from dataclasses import asdict
import json
import re
import sqlite3
from shutil import disk_usage
from pathlib import Path
import socket
import sys
from threading import Thread
from time import sleep
from typing import TextIO

import uvicorn
from fastapi.responses import FileResponse
from starlette.staticfiles import StaticFiles

from netconsole.application.rail_transit.v2_static_catalog_import_approval import read_static_catalog_import_approval
from netconsole.application.rail_transit.v2_static_catalog_publish import (
    open_static_export_destination, publish_static_catalog_export,
)
from netconsole.application.rail_transit.v2_trackside_ap_export import publish_trackside_ap_workbook
from netconsole.backend.v2_persistent_catalog import open_v2_persistent_catalog
from netconsole.backend.v2_product_closed_site_copy import copy_closed_product_site, preview_stopped_product_copy
from netconsole.backend.v2_persistent_copy_catalog import serve_stopped_copy_from_parent
from netconsole.backend.v2_product_copy_reader import copy_origin_binding, copy_reader_binding, hold_approved_product_copy_reader
from netconsole.backend.v2_product_host_approval import ProductCollectorApprovalProvider
from netconsole.backend.v2_product_fit_ap_credentials import (
    PendingFitApCredential, PendingSwitchLldpCredential, PendingSwitchPortCredential,
    PendingAcResourceCredential, PrivateFitApCredential,
)
from netconsole.backend.v2_product_fit_ap_optical_approval import _hold_native_grant
from netconsole.backend.v2_product_switch_lldp_approval import _hold_native_grant as _hold_switch_grant
from netconsole.backend.v2_product_ac_resources_approval import _hold_native_grant as _hold_ac_resource_grant
from netconsole.backend.v2_product_switch_ports_approval import _hold_native_grant as _hold_switch_port_grant
from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample
from netconsole.backend.v2_product_native_launch import consume_product_native_launch, persist_product_native_launch_closed
from netconsole.backend.v2_product_launch_rotation import rotate_stopped_product_native_launch
from netconsole.core.test_storage import safe_path
from netconsole.core.v2_integer_identity import decode_id
from netconsole.repositories.v2_integer_foundation import _SCHEMA_VERSION
from netconsole.repositories.v2_persistent_catalog import TrustedV2CatalogEnrollment
from netconsole.storage.v2_catalog_operator_receipt import (
    TrustedCatalogReceiptLocation, _hex, read_approved_catalog_receipt, read_fixed_catalog_roster, read_fixed_catalog_selection,
)
from netconsole.storage.v2_host_operator_approval import (
    CatalogHostApproval, TrustedCatalogHostApprovalSupplier,
)

_MAX_LINE = 8192
_PROFILE = "persistent-readonly"
_BASE_FIELDS = {"schema", "profile", "session_token", "launch_id"}
_DIRECT_FIELDS = _BASE_FIELDS | {"control_directory", "control_volume_id", "control_file_id", "site_id"}
_FIXED_FIELDS = _BASE_FIELDS | {"operator_directory"}


def _path(value: object) -> Path:
    if not isinstance(value, str) or not 1 <= len(value) <= 2048:
        raise ValueError("invalid Catalog control path")
    path = Path(value)
    if str(path) != value or not path.is_absolute():
        raise ValueError("operator control path spelling must be canonical")
    return path


def _read_control(stream):
    def unique(pairs):
        fields = {}
        for key, value in pairs:
            if key in fields:
                raise ValueError("duplicate Catalog control field")
            fields[key] = value
        return fields

    line = stream.readline(_MAX_LINE + 1)
    if not line or len(line) > _MAX_LINE or not line.endswith("\n"):
        raise ValueError("invalid managed Catalog control line")
    return json.loads(line, object_pairs_hook=unique)


def _event(output, event, **fields):
    print(json.dumps({"event": event, **fields}, separators=(",", ":")), file=output, flush=True)


def _mount_fixed_renderer(app, *, bundled_root: Path | None = None) -> None:
    # Source checkout build, or the first-party frozen host's fixed bundled
    # asset root. No receipt, launcher argument or request names assets.
    root = bundled_root if bundled_root is not None else (
        Path(__file__).resolve().parents[3] / "apps" / "desktop_renderer" / "dist"
    )
    index, assets = root / "index.html", root / "assets"
    for path in (root, index, assets):
        if safe_path(path) != path:
            raise ValueError("Catalog renderer build path is not canonical")
    if not index.is_file() or not assets.is_dir():
        raise ValueError("build the existing desktop renderer before starting the Catalog")
    app.add_api_route(
        "/network/devices", lambda: FileResponse(index, headers={"Cache-Control": "no-store"}), methods=["GET"],
    )
    app.mount("/assets", StaticFiles(directory=assets, follow_symlink=False), name="persistent-catalog-assets")


def _export_command(message, *, destination, site_id, launch_id, capture, output):
    """Handle one native owner request; no credentials or paths are echoed."""
    if type(message) is not dict or message.get("command") != "export-static":
        return False
    request_id = message.get("request_id")
    if type(request_id) is not str or not re.fullmatch("[0-9a-f]{32}", request_id):
        return False
    try:
        if (
            message.keys() != {"command", "request_id", "site_id", "launch_id", "filename"}
            or destination is None or decode_id(message["site_id"]) != site_id
            or message["launch_id"] != launch_id
        ):
            raise ValueError("Static export owner scope declined")
        publish_static_catalog_export(destination, message["filename"], capture(), site_id=site_id)
        result = "saved"
    except FileExistsError:
        result = "exists"
    except (OSError, ValueError, RuntimeError, sqlite3.DatabaseError):
        result = "failed"
    _event(output, "static-export", request_id=request_id, status=result)
    return True


def _trackside_ap_export_command(message, *, destination, site_id, launch_id, capture, output):
    """Handle one bounded workbook request from the native owner only."""
    if type(message) is not dict or message.get("command") != "export-trackside-ap":
        return False
    request_id = message.get("request_id")
    if not _hex(request_id, 32):
        return False
    try:
        if (
            message.keys() != {"command", "request_id", "site_id", "launch_id", "filename"}
            or destination is None or not callable(capture) or decode_id(message["site_id"]) != site_id
            or message["launch_id"] != launch_id
        ):
            raise ValueError("trackside AP export owner scope declined")
        publish_trackside_ap_workbook(
            destination, message["filename"], capture(), site_id=site_id, launch_id=launch_id,
        )
        result = "saved"
    except FileExistsError:
        result = "exists"
    except (OSError, ValueError, RuntimeError, sqlite3.DatabaseError):
        result = "failed"
    _event(output, "trackside-ap-export", request_id=request_id, status=result)
    return True


def _import_command(message, *, approval, site_id, launch_id, apply, output):
    """Accept only explicit owned import commands with no caller-selected file or target."""
    if type(message) is not dict or message.get("command") != "import-static":
        return False
    request_id = message.get("request_id")
    if type(request_id) is not str or not re.fullmatch("[0-9a-f]{32}", request_id):
        return False
    try:
        if (
            message.keys() != {"command", "request_id", "site_id", "launch_id"}
            or approval is None or decode_id(message["site_id"]) != site_id
            or message["launch_id"] != launch_id
        ):
            raise ValueError("Static import owner scope declined")
        apply()
        result = "imported"
    except FileExistsError:
        result = "exists"
    except (OSError, ValueError, RuntimeError, sqlite3.DatabaseError):
        result = "failed"
    _event(output, "static-import", request_id=request_id, status=result)
    return True


def _fit_ap_credential_command(message, *, pending, owner, selection, receipt, launch_id, running, output, operation="fit-ap"):
    """One private native-owner action; never start collection or echo credentials."""
    if type(message) is not dict or message.get("command") != f"provide-{operation}-credential":
        return False
    request_id = message.get("request_id")
    if not _hex(request_id, 32):
        message.clear()
        return False
    result = "failed"
    try:
        if (
            message.keys() != {"command", "request_id", "scope", "port", "username", "password"}
            or pending is None or owner is None or not running()
        ):
            raise PermissionError("private credential handoff unavailable")
        holder = (
            _hold_native_grant if operation == "fit-ap" else
            _hold_switch_grant if operation == "switch-lldp" else
            _hold_switch_port_grant if operation == "switch-port-inventory" else _hold_ac_resource_grant
        )
        with holder(selection, receipt, launch_id) as grant:
            if not owner.accepts_pending_credential(grant, pending):
                raise PermissionError("private credential scope changed")
            pending.supply(message["scope"], message["port"], message["username"], message["password"], request_id)
        result = "accepted"
    except (OSError, ValueError, TypeError, RuntimeError):
        pass
    finally:
        message.clear()
    _event(output, f"{operation}-credential", request_id=request_id, status=result)
    return True


def serve_from_parent(
    control: TextIO, output: TextIO, *, app_owner=open_v2_persistent_catalog,
    host_approval_supplier: TrustedCatalogHostApprovalSupplier | None = None,
    product_approval_provider: ProductCollectorApprovalProvider | None = None,
    fixed_operator_directory: Path | None = None,
    bundled_renderer_root: Path | None = None,
    allow_private_fit_ap_credential: bool = False,
) -> int:
    """Read private parent input; never select an enrollment through argv or env."""
    failed = "startup-blocked"
    private_credential = None
    prompt_credential = None
    switch_prompt = None
    switch_port_prompt = None
    ac_resource_prompt = None
    approved_launch = None
    shutdown_confirmed = False
    catalog_successor = None
    copy_action = None
    copy_request_id = None
    copy_reader_scope = None
    try:
        request = _read_control(control)
        if type(request) is dict and "fit_ap_credential" in request:
            if not allow_private_fit_ap_credential or product_approval_provider is None:
                raise ValueError("private FIT-AP credential requires first-party product handoff")
            wire = request.pop("fit_ap_credential")
            try:
                private_credential = PrivateFitApCredential.from_control(wire)
            finally:
                if type(wire) is dict:
                    wire.clear()
                del wire
        if (
            type(request) is not dict or request.keys() not in (_DIRECT_FIELDS, _FIXED_FIELDS, _FIXED_FIELDS | {"requested_site_id"},
                                                     _FIXED_FIELDS | {"copy_reader_digest"},
                                                     _FIXED_FIELDS | {"requested_site_id", "return_origin_binding"})
            or type(request["schema"]) is not int or request["schema"] != 1
            or request["profile"] != _PROFILE
        ):
            raise ValueError("invalid approved Catalog handoff")
        requested_launch = request["launch_id"]
        if not _hex(requested_launch, 32):
            raise ValueError("invalid managed Catalog launch correlation")
        is_fixed = "operator_directory" in request
        if host_approval_supplier is not None and type(host_approval_supplier) is not TrustedCatalogHostApprovalSupplier:
            raise TypeError("invalid Host approval supplier")
        if host_approval_supplier is not None and not is_fixed:
            raise ValueError("Host approval requires the protected operator selection handoff")
        if product_approval_provider is not None and (
            not is_fixed or host_approval_supplier is not None
            or type(product_approval_provider) is not ProductCollectorApprovalProvider
        ):
            raise ValueError("Product approval requires a distinct fixed operator handoff")
        if fixed_operator_directory is not None and (
            not is_fixed or _path(request["operator_directory"]) != fixed_operator_directory
        ):
            raise ValueError("packaged product requires the current Windows operator profile")
        if "copy_reader_digest" in request:
            if (
                product_approval_provider is None or not is_fixed or private_credential is not None
                or not _hex(request["copy_reader_digest"], 64)
            ):
                raise PermissionError("copy reader requires its own fixed product handoff")
            return serve_stopped_copy_from_parent(
                control, output, operator=_path(request["operator_directory"]), request=request,
                read_control=_read_control, event=_event,
                mount_renderer=lambda app: _mount_fixed_renderer(app, bundled_root=bundled_renderer_root),
            )
        site_choices: list[str] = []
        if is_fixed:
            operator = _path(request["operator_directory"])
            selection = read_fixed_catalog_selection(operator)
            site_id = selection.site_id
            receipt = read_approved_catalog_receipt(
                selection.location, expected_site_id=site_id, expected_site_schema=_SCHEMA_VERSION,
                additive=selection.additive,
            )
            roster = {}
            if not selection.additive:
                try:
                    roster = read_fixed_catalog_roster(operator, site_id)
                except (OSError, ValueError):
                    # Unavailable roster cannot admit another site. Default
                    # independently approved Catalog remains unchanged.
                    pass
            site_choices = [str(site_id), *[str(item) for item in roster]]
            if "requested_site_id" in request:
                selected_id = decode_id(request["requested_site_id"])
                if selected_id != site_id:
                    alternative = roster.get(selected_id)
                    if alternative is None:
                        raise ValueError("Catalog site is not in the protected roster")
                    candidate = read_approved_catalog_receipt(
                        alternative, expected_site_id=selected_id, expected_site_schema=_SCHEMA_VERSION, additive=True,
                    )
                    if (
                        candidate.primary_site_id != site_id
                        or candidate.primary_ready_marker_sha256 != receipt.ready_marker_sha256
                        or (candidate.root, candidate.root_volume_id, candidate.root_file_id)
                        != (receipt.root, receipt.root_volume_id, receipt.root_file_id)
                    ):
                        raise ValueError("Catalog choice is not anchored to the approved primary DATA root")
                    receipt, site_id = candidate, selected_id
        else:
            location = TrustedCatalogReceiptLocation(
                _path(request["control_directory"]), request["control_volume_id"], request["control_file_id"],
            )
            site_id = decode_id(request["site_id"])
            receipt = read_approved_catalog_receipt(
                location, expected_site_id=site_id, expected_site_schema=_SCHEMA_VERSION,
            )
        if "return_origin_binding" in request:
            # Fresh normal receipt selection is mandatory; the opaque prior
            # comparison is not an authorization and cannot select any root.
            if (
                product_approval_provider is None or not is_fixed or private_credential is not None
                or not _hex(request["return_origin_binding"], 64)
                or request["return_origin_binding"] != copy_origin_binding(receipt)
            ):
                raise PermissionError("original local READY scope changed during copy return")
        enrollment = TrustedV2CatalogEnrollment(
            receipt.root, receipt.site_id, receipt.ready_marker_sha256,
            receipt.root_volume_id, receipt.root_file_id, receipt.static_snapshot_sha256,
            receipt.primary_site_id, receipt.primary_ready_marker_sha256,
        )
        host_approval: CatalogHostApproval | None = None
        if host_approval_supplier is not None and site_id == selection.site_id:
            host_approval = host_approval_supplier.supply(selection)
        live_catalog = None
        if product_approval_provider is not None and site_id == selection.site_id:
            renewed_identity = False
            # Do not spend one-use launch authority on a malformed parent
            # session. The ordinary owner still enforces its session contract.
            token = request["session_token"]
            approved_launch = (
                consume_product_native_launch(selection, receipt)
                if type(token) is str and 32 <= len(token) <= 256
                and re.fullmatch("[A-Za-z0-9_-]+", token) else None
            )
            if approved_launch is None and is_fixed and type(token) is str and 32 <= len(token) <= 256 and re.fullmatch("[A-Za-z0-9_-]+", token):
                # Explicit normal Product startup of the already protected
                # fixed site can renew only session identity. It does not
                # inherit or create collection authorization. A pending/failed
                # proof leaves the existing read-only fallback unchanged.
                try:
                    renewed = rotate_stopped_product_native_launch(selection, receipt)
                    approved_launch = consume_product_native_launch(selection, receipt)
                    if approved_launch != renewed:
                        approved_launch = None
                    else:
                        renewed_identity = True
                except (OSError, RuntimeError, ValueError, TypeError, sqlite3.DatabaseError):
                    pass
            if approved_launch is not None:
                request["launch_id"] = approved_launch
            native_providers = {}
            if private_credential is not None:
                try:
                    if approved_launch is None or renewed_identity or approved_launch != private_credential.launch_id:
                        raise PermissionError("private FIT-AP credential has no exact native launch")
                    with _hold_native_grant(selection, receipt, approved_launch) as grant:
                        if not private_credential.matches(grant.slot.target):
                            raise PermissionError("private FIT-AP credential scope differs from approval")
                    native_providers.update(
                        fit_ap_optical_credential_provider=private_credential,
                        fit_ap_optical_budget=ResourceBudget(),
                        fit_ap_optical_sample=lambda: ResourceSample(disk_usage(receipt.root).free),
                    )
                except (OSError, ValueError, TypeError, RuntimeError):
                    private_credential.discard()
            elif allow_private_fit_ap_credential and approved_launch is not None and not renewed_identity:
                try:
                    with _hold_native_grant(selection, receipt, approved_launch) as grant:
                        prompt_credential = PendingFitApCredential(approved_launch, grant.slot.target)
                    native_providers.update(
                        fit_ap_optical_credential_provider=prompt_credential,
                        fit_ap_optical_budget=ResourceBudget(),
                        fit_ap_optical_sample=lambda: ResourceSample(disk_usage(receipt.root).free),
                    )
                except (OSError, ValueError, TypeError, RuntimeError):
                    prompt_credential = None
            if allow_private_fit_ap_credential and approved_launch is not None and not renewed_identity:
                try:
                    with _hold_switch_grant(selection, receipt, approved_launch) as grant:
                        switch_prompt = PendingSwitchLldpCredential(approved_launch, grant.slot)
                    native_providers.update(
                        switch_lldp_credential_provider=switch_prompt,
                        switch_lldp_budget=ResourceBudget(),
                        switch_lldp_sample=lambda: ResourceSample(disk_usage(receipt.root).free),
                    )
                except (OSError, ValueError, TypeError, RuntimeError):
                    switch_prompt = None
            if allow_private_fit_ap_credential and approved_launch is not None and not renewed_identity:
                try:
                    with _hold_switch_port_grant(selection, receipt, approved_launch) as grant:
                        switch_port_prompt = PendingSwitchPortCredential(approved_launch, grant.host_slot)
                    native_providers.update(
                        switch_port_credential_provider=switch_port_prompt,
                        switch_port_budget=ResourceBudget(),
                        switch_port_sample=lambda: ResourceSample(disk_usage(receipt.root).free),
                    )
                except (OSError, ValueError, TypeError, RuntimeError):
                    switch_port_prompt = None
            if allow_private_fit_ap_credential and approved_launch is not None and not renewed_identity:
                try:
                    with _hold_ac_resource_grant(selection, receipt, approved_launch) as grant:
                        ac_resource_prompt = PendingAcResourceCredential(approved_launch, grant.slot)
                    native_providers.update(
                        ac_resource_credential_provider=ac_resource_prompt,
                        ac_resource_budget=ResourceBudget(),
                        ac_resource_sample=lambda: ResourceSample(disk_usage(receipt.root).free),
                    )
                except (OSError, ValueError, TypeError, RuntimeError):
                    ac_resource_prompt = None
            if native_providers:
                product_approval_provider = ProductCollectorApprovalProvider(**native_providers)
            host_approval, live_catalog = product_approval_provider.bind(
                selection, receipt, request["launch_id"], allow_launch_bound=approved_launch is not None and not renewed_identity,
                allow_catalog_write=approved_launch is not None,
            )
        if private_credential is not None and (host_approval is None or host_approval.fit_ap_optical_owner is None):
            private_credential.discard()
        if prompt_credential is not None and (host_approval is None or host_approval.fit_ap_optical_owner is None):
            prompt_credential.discard()
            prompt_credential = None
        if switch_prompt is not None and (host_approval is None or host_approval.switch_lldp_owner is None):
            switch_prompt.discard()
            switch_prompt = None
        if switch_port_prompt is not None and (host_approval is None or host_approval.switch_port_owner is None):
            switch_port_prompt.discard()
            switch_port_prompt = None
        if ac_resource_prompt is not None and (host_approval is None or host_approval.ac_resource_owner is None):
            ac_resource_prompt.discard()
            ac_resource_prompt = None
        with ExitStack() as held:
            owner_kwargs = {"session_token": request["session_token"], "launch_id": request["launch_id"]}
            if live_catalog is not None:
                owner_kwargs["live_static_enrollment"] = live_catalog
            if host_approval is not None:
                if host_approval.quick_ping_application_factory is not None:
                    owner_kwargs["quick_ping_application_factory"] = host_approval.quick_ping_application_factory
                if host_approval.quick_ping_history is not None:
                    owner_kwargs["quick_ping_history"] = host_approval.quick_ping_history
                if host_approval.quick_ping_prior_history is not None:
                    owner_kwargs["quick_ping_prior_history"] = host_approval.quick_ping_prior_history
                if host_approval.syslog_application_factory is not None:
                    owner_kwargs["syslog_application_factory"] = host_approval.syslog_application_factory
                if host_approval.syslog_history_reader is not None:
                    owner_kwargs["syslog_history_reader"] = host_approval.syslog_history_reader
                if host_approval.heartbeat_application_factory is not None:
                    owner_kwargs["heartbeat_application_factory"] = host_approval.heartbeat_application_factory
                if host_approval.heartbeat_history_reader is not None:
                    owner_kwargs["heartbeat_history_reader"] = host_approval.heartbeat_history_reader
                if host_approval.history_index_reader is not None:
                    owner_kwargs["history_index_reader"] = host_approval.history_index_reader
                if host_approval.fit_ap_optical_owner is not None:
                    owner_kwargs["fit_ap_optical_owner"] = host_approval.fit_ap_optical_owner
                if host_approval.switch_lldp_owner is not None:
                    owner_kwargs["switch_lldp_owner"] = host_approval.switch_lldp_owner
                if host_approval.switch_port_owner is not None:
                    owner_kwargs["switch_port_owner"] = host_approval.switch_port_owner
                if host_approval.ac_resource_owner is not None:
                    owner_kwargs["ac_resource_owner"] = host_approval.ac_resource_owner
                if host_approval.catalog_write_owner is not None:
                    owner_kwargs["catalog_write_owner"] = host_approval.catalog_write_owner
            app = held.enter_context(app_owner(enrollment, **owner_kwargs))
            export_destination = import_approval = import_preview = None
            if is_fixed:
                from netconsole.storage.v2_persistent_bootstrap import pin_operator_private_windows_profile

                held.enter_context(pin_operator_private_windows_profile(_path(request["operator_directory"]) / "catalog-runtime"))
                if bundled_renderer_root is None:
                    _mount_fixed_renderer(app)
                else:
                    _mount_fixed_renderer(app, bundled_root=bundled_renderer_root)
                try:
                    export_destination = held.enter_context(open_static_export_destination(operator, enrollment.root))
                except (OSError, ValueError):
                    # Missing/invalid export-only authority cannot weaken or
                    # prevent the already approved read-only Catalog.
                    pass
                if product_approval_provider is not None:
                    try:
                        with hold_approved_product_copy_reader(operator) as (copy_enrollment, _):
                            directory = copy_enrollment.directory
                            if len(str(directory)) <= 2048 and not (
                                directory.is_relative_to(receipt.root) or receipt.root.is_relative_to(directory)
                            ):
                                copy_reader_scope = {
                                    "digest": copy_reader_binding(copy_enrollment),
                                    "site_id": str(copy_enrollment.site_id), "directory": str(directory),
                                    "origin_binding": copy_origin_binding(receipt),
                                }
                    except (OSError, ValueError, RuntimeError, TypeError):
                        pass
                try:
                    approved_import = read_static_catalog_import_approval(operator, receipt)
                    if str(approved_import.target_site_id) not in site_choices:
                        verified = approved_import.preview(receipt.root)
                        import_preview = asdict(verified) | {"site_id": str(verified.site_id)}
                        import_approval = approved_import
                except (OSError, ValueError, RuntimeError, TypeError):
                    # No independent approval does not affect read-only operation.
                    pass
            listener = held.enter_context(closing(socket.socket(socket.AF_INET, socket.SOCK_STREAM)))
            listener.bind(("127.0.0.1", 0))
            server = uvicorn.Server(uvicorn.Config(
                app, access_log=False, log_config=None, proxy_headers=False, lifespan="off",
                timeout_keep_alive=3, timeout_graceful_shutdown=5, limit_concurrency=16,
            ))

            def capture():
                if not server.started or server.should_exit:
                    raise ValueError("Static export owner is not ready")
                return app.state.capture_static_snapshot()

            capture_trackside_ap = getattr(app.state, "capture_trackside_ap_workbook", None)
            can_export_trackside_ap = export_destination is not None and callable(capture_trackside_ap)

            def capture_ap():
                if not server.started or server.should_exit or not can_export_trackside_ap:
                    raise ValueError("trackside AP export owner is not ready")
                return capture_trackside_ap()

            def apply_import():
                if not server.started or server.should_exit:
                    raise ValueError("Static import owner is not ready")
                current = read_static_catalog_import_approval(operator, receipt)
                if current != import_approval:
                    raise ValueError("Static import approval changed")
                current.apply(receipt.root)

            if approved_launch is not None and product_approval_provider is not None:
                try:
                    copy_action = preview_stopped_product_copy(selection, receipt, approved_launch)
                except (OSError, RuntimeError, ValueError, TypeError):
                    pass

            def stop() -> None:
                nonlocal copy_request_id, copy_action
                try:
                    while True:
                        command = _read_control(control)
                        if type(command) is dict and command.get("command") == "stop-and-copy-site":
                            if _hex(command.get("request_id"), 32):
                                copy_request_id = command["request_id"]
                            try:
                                if (
                                    copy_action is None or copy_request_id is None
                                    or command.keys() != {"command", "request_id", "site_id", "launch_id"}
                                    or decode_id(command["site_id"]) != site_id
                                    or command["launch_id"] != approved_launch
                                ):
                                    copy_action = None
                            except ValueError:
                                copy_action = None
                            break
                        if not (
                            _export_command(
                                command, destination=export_destination, site_id=site_id,
                                launch_id=request["launch_id"], capture=capture, output=output,
                            )
                            or _trackside_ap_export_command(
                                command, destination=export_destination if can_export_trackside_ap else None,
                                site_id=site_id, launch_id=request["launch_id"], capture=capture_ap, output=output,
                            )
                            or _fit_ap_credential_command(
                                command, pending=prompt_credential,
                                owner=host_approval.fit_ap_optical_owner if host_approval else None,
                                selection=selection if is_fixed else None, receipt=receipt,
                                launch_id=request["launch_id"], running=lambda: server.started and not server.should_exit,
                                output=output,
                            )
                            or _fit_ap_credential_command(
                                command, pending=switch_prompt,
                                owner=host_approval.switch_lldp_owner if host_approval else None,
                                selection=selection if is_fixed else None, receipt=receipt,
                                launch_id=request["launch_id"], running=lambda: server.started and not server.should_exit,
                                output=output, operation="switch-lldp",
                            )
                            or _fit_ap_credential_command(
                                command, pending=switch_port_prompt,
                                owner=host_approval.switch_port_owner if host_approval else None,
                                selection=selection if is_fixed else None, receipt=receipt,
                                launch_id=request["launch_id"], running=lambda: server.started and not server.should_exit,
                                output=output, operation="switch-port-inventory",
                            )
                            or _fit_ap_credential_command(
                                command, pending=ac_resource_prompt,
                                owner=host_approval.ac_resource_owner if host_approval else None,
                                selection=selection if is_fixed else None, receipt=receipt,
                                launch_id=request["launch_id"], running=lambda: server.started and not server.should_exit,
                                output=output, operation="ac-fit-ap-resources",
                            )
                            or _import_command(
                                command, approval=import_approval, site_id=site_id,
                                launch_id=request["launch_id"], apply=apply_import, output=output,
                            )
                        ):
                            break
                except (OSError, ValueError):
                    pass
                finally:
                    request_shutdown = getattr(app.state, "request_quick_ping_shutdown", None)
                    if callable(request_shutdown):
                        request_shutdown()
                    server.should_exit = True

            _event(output, "listening", port=listener.getsockname()[1], **(
                {"site_id": str(site_id), "site_choices": site_choices} if is_fixed else {}
            ), **(
                {"launch_id": request["launch_id"], "requested_launch_id": requested_launch}
                if product_approval_provider is not None else {}
            ), **(
                {"export_directory": str(export_destination.canonical_root)} if export_destination is not None else {}
            ), **(
                {"trackside_ap_export": True} if can_export_trackside_ap else {}
            ), **(
                {"import_site_id": str(import_approval.target_site_id), "import_preview": import_preview}
                if import_approval is not None and import_preview is not None else {}
            ), **({"copy_reader_scope": copy_reader_scope} if copy_reader_scope is not None else {}),
                **({"stopped_site_copy_target": copy_action.target} if copy_action is not None else {}),
                **({"fit_ap_credential_scope": prompt_credential.scope} if prompt_credential is not None else {}),
                **({"switch_lldp_credential_scope": switch_prompt.scope} if switch_prompt is not None else {}),
                **({"switch_port_inventory_credential_scope": switch_port_prompt.scope} if switch_port_prompt is not None else {}),
                **({"ac_fit_ap_resources_credential_scope": ac_resource_prompt.scope} if ac_resource_prompt is not None else {}))
            Thread(target=stop, name="v2-catalog-owned-control", daemon=True).start()
            failed = "shutdown-unconfirmed"
            try:
                server.run(sockets=[listener])
            finally:
                probe = getattr(app.state, "probe_owned_shutdown", None)
                if callable(probe):
                    # HTTP is no longer serving new work. Keep this exact
                    # ExitStack alive through any unresolved owned operation;
                    # EOF from the parent is an instruction to drain, not
                    # permission to release native reservations prematurely.
                    # A pending protocol event would invalidate the parent's
                    # eventual exact closed proof, so pending is silent.
                    result = probe()
                    while result == "pending":
                        sleep(0.25)
                        result = probe()
                    shutdown_confirmed = result == "closed"
                    capture = getattr(app.state, "capture_catalog_successor", None)
                    if shutdown_confirmed and approved_launch is not None and callable(capture):
                        catalog_successor = capture()
            if not server.started:
                _event(output, failed)
                return 1
        # Only a successful positive owned drain AND successful lease exit
        # can publish durable close evidence for the exact consumed launch.
        # If persistence fails the original closure event still describes
        # the closed child; future rotation rejects the missing/partial proof.
        close_proof_saved = False
        if approved_launch is not None and shutdown_confirmed:
            try:
                if catalog_successor is not None:
                    persist_product_native_launch_closed(
                        selection, receipt, approved_launch, catalog_successor=catalog_successor,
                    )
                else:
                    persist_product_native_launch_closed(selection, receipt, approved_launch)
                close_proof_saved = True
            except (OSError, RuntimeError, ValueError, TypeError):
                pass
        if copy_request_id is not None:
            status = "failed"
            if copy_action is not None and close_proof_saved:
                try:
                    copy_closed_product_site(selection, receipt, approved_launch, action=copy_action)
                    status = "saved"
                except FileExistsError:
                    status = "exists"
                except (OSError, RuntimeError, ValueError, TypeError, sqlite3.DatabaseError):
                    status = "unconfirmed"
            _event(output, "stopped-site-copy", request_id=copy_request_id, status=status)
        _event(output, "closed")
        return 0
    except Exception:
        # Only fixed stages leave this process, no root/path/token strings.
        _event(output, failed)
        return 1
    finally:
        if private_credential is not None:
            private_credential.discard()
        if prompt_credential is not None:
            prompt_credential.discard()
        if switch_prompt is not None:
            switch_prompt.discard()
        if ac_resource_prompt is not None:
            ac_resource_prompt.discard()


def main() -> int:
    if sys.platform != "win32" or len(sys.argv) != 1:
        _event(sys.stdout, "startup-blocked")
        return 1
    return serve_from_parent(sys.stdin, sys.stdout)


if __name__ == "__main__":
    raise SystemExit(main())
