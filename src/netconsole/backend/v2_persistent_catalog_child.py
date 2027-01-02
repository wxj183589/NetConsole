"""Managed loopback child for the optional persistent V2 Catalog."""
from __future__ import annotations

from contextlib import ExitStack, closing, contextmanager, nullcontext
from dataclasses import asdict
from hashlib import sha256
from zipfile import BadZipFile
import json
import os
import re
import sqlite3
from shutil import disk_usage
from pathlib import Path
import socket
import stat
import sys
from tempfile import NamedTemporaryFile
from threading import Thread, Lock
from time import sleep
from typing import TextIO

import uvicorn
from fastapi.responses import FileResponse
from starlette.staticfiles import StaticFiles

from netconsole.application.rail_transit.v2_static_catalog_import_approval import read_static_catalog_import_approval
from netconsole.application.rail_transit.v2_machine_transfer import (
    MachineReturnPublicationUnconfirmed, capture_machine_return_facts, export_machine_return, import_machine_return,
    native_machine_return_raw_reader, capture_machine_return_quick_ping, capture_machine_return_syslog, _return_task_ids, _normalize_resource, _planned_machine_return, _read_package,
)
from netconsole.application.rail_transit.v2_machine_return_approval import hold_machine_return_approval
from netconsole.application.rail_transit.v2_static_catalog_publish import (
    open_static_export_destination, publish_static_catalog_export,
)
from netconsole.application.rail_transit.v2_trackside_ap_export import publish_trackside_ap_workbook
from netconsole.backend.v2_persistent_catalog import open_v2_persistent_catalog
from netconsole.backend.v2_product_closed_site_copy import copy_closed_product_site, preview_stopped_product_copy
from netconsole.backend.v2_product_site_create import (
    ProductSiteImportUnconfirmed, hold_other_site_labels, import_new_product_site,
)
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
from netconsole.backend.v2_product_mr_mesh_approval import PendingMrMeshCredential, _hold_mr_grant
from netconsole.backend.v2_product_ac_mesh_approval import PendingAcMeshCredential, _hold_ac_grant
from netconsole.backend.v2_product_runtime_mesh import runtime_finite_private_command as _runtime_finite_command
from netconsole.backend.v2_product_config_batch import runtime_config_batch_private_command
from netconsole.backend.v2_product_config_save_force_private import config_save_force_private_command
from netconsole.backend.v2_product_mesh_cycle import runtime_mesh_cycle_private_command
from netconsole.backend.v2_product_optical_batch import optical_batch_private_command
from netconsole.backend.v2_product_ac_resource_batch import ac_resource_batch_private_command
from netconsole.backend.v2_product_ssh_credentials import ProductSshCredentialStore, local_ssh_private_command
from netconsole.backend.v2_product_runtime_terminal import runtime_terminal_private_command
from netconsole.core import app_logger
from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample
from netconsole.backend.v2_product_native_launch import consume_product_native_launch, persist_product_native_launch_closed
from netconsole.backend.v2_product_launch_rotation import (
    PriorLaunchCloseProofMissing, rotate_interrupted_product_native_launch, rotate_stopped_product_native_launch,
)
from netconsole.core.test_storage import safe_path
from netconsole.core.v2_integer_identity import decode_id
from netconsole.repositories.v2_integer_foundation import FIT_AP_SPLIT_SITE_VERSION, _SCHEMA_VERSION, PersistentIntegerSite
from netconsole.repositories.v2_config_snapshot_schema import AC_MESH_LINK_HISTORY_SCHEMA
from netconsole.repositories.v2_persistent_catalog import PersistentCatalogSidecarsPresent
from netconsole.storage.v2_catalog_operator_receipt import (
    ApprovedCatalogSelection, TrustedCatalogReceiptLocation, _hex, read_approved_catalog_receipt, read_fixed_catalog_roster, read_fixed_catalog_selection,
)
from netconsole.storage.v2_host_operator_approval import (
    CatalogHostApproval, TrustedCatalogHostApprovalSupplier,
)

_MAX_LINE = 8192
_PROFILE = "persistent-readonly"
_BASE_FIELDS = {"schema", "profile", "session_token", "launch_id"}
_DIRECT_FIELDS = _BASE_FIELDS | {"control_directory", "control_volume_id", "control_file_id", "site_id"}
_FIXED_FIELDS = _BASE_FIELDS | {"operator_directory"}


def _machine_transfer_scope(runtime_admission, enrollment, site_id):
    """Resolve the exact local source, not the complete peer source roster."""
    if runtime_admission is not None:
        with runtime_admission.hold_site() as (site, _, __), runtime_admission.hold_local_source(site) as identity:
            return site, identity.source_id, identity.generation_id
    candidate = PersistentIntegerSite(enrollment.root, site_id)
    candidate.verify_ready()
    with closing(candidate._open("static")) as db:
        scope = db.execute(
            "SELECT source_id,generation_id FROM source_generations "
            "ORDER BY source_id,generation_id LIMIT 2",
        ).fetchall()
    return (candidate, *scope[0]) if len(scope) == 1 else None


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
    # Only explicitly bounded native group commands may exceed the
    # legacy control-line cap; other commands retain the original limit.
    limit = 256 * 1024 if line.startswith(('{"command":"start-fit-ap-batch",','{"command":"start-ac-resource-batch",','{"command":"start-config-batch",')) else _MAX_LINE
    if len(line) > _MAX_LINE and limit > _MAX_LINE and not line.endswith("\n"):
        line += stream.readline(limit + 1 - len(line))
    if not line or len(line) > limit or not line.endswith("\n"):
        raise ValueError("invalid managed Catalog control line")
    return json.loads(line, object_pairs_hook=unique)


_EVENT_LOCK=Lock()


def _event(output, event, **fields):
    # Route-originated, committed display updates must not interleave with
    # any other owned child protocol output.
    with _EVENT_LOCK:
        print(json.dumps({"event": event, **fields}, ensure_ascii=False, separators=(",", ":")), file=output, flush=True)


def _install_config_save_force_owner(app, runtime):
    """Mount only when the real Catalog shares its task scheduler and drain."""
    install = getattr(app.state, "install_config_save_force", None)
    if runtime is None or not callable(install):
        return None
    from netconsole.backend.v2_product_runtime_config_save_force import ProductRuntimeConfigSaveForceCoordinator

    owner = ProductRuntimeConfigSaveForceCoordinator(
        runtime, budget=ResourceBudget(),
        sample=lambda: ResourceSample(disk_usage(runtime.enrollment.root).free),
    )
    try:
        owner.recover_unfinished_on_startup()
    except (OSError, ValueError, RuntimeError, TypeError, sqlite3.DatabaseError):
        owner.request_shutdown()
        return None
    install(owner)
    return owner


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


def _product_log_path(enrollment) -> Path:
    from netconsole.storage.v2_persistent_bootstrap import pin_persistent_windows_root

    with pin_persistent_windows_root(enrollment.root) as root:
        if (root.canonical_root != enrollment.root
                or (root.volume_id, root.file_id) != (
                    enrollment.approved_root_volume_id, enrollment.approved_root_file_id,
                )):
            raise PermissionError("Product log root differs from the verified Catalog enrollment")
        path = root.canonical_root / "runtime" / "logs" / "app.log"
        if safe_path(path) != path:
            raise PermissionError("Product log path is not canonical")
        lock = app_logger.log_lock_path(path)
        if safe_path(lock) != lock:
            raise PermissionError("Product log lock path is not canonical")
        for item in (path, lock):
            try:
                info = item.lstat()
            except FileNotFoundError:
                continue
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise PermissionError("Product log path must be a private regular file")
        return path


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


class _SelectedStaticActions:
    """Main-only selected path and one-use review state for the enrolled product."""

    def __init__(self, *, operator, receipt, capture, verify_owner, runtime=None, fit_ap_reassignment_guard=None):
        self.operator, self.receipt = operator, receipt
        self.capture, self.verify_owner = capture, verify_owner
        self.runtime = runtime
        self.fit_ap_reassignment_guard = fit_ap_reassignment_guard
        self.preview = None

    @property
    def can_import(self) -> bool:
        return self.runtime is not None and self.receipt.primary_site_id is None

    def upgrade_command(self,message,*,site_id,launch_id,output):
        from netconsole.application.rail_transit.v2_static_catalog_selected import (
            apply_selected_upgrade,export_selected_upgrade,preview_selected_upgrade,StaticUpgradeAlreadyCurrent,
        )
        from netconsole.backend.v2_persistent_catalog_writer import PersistentCatalogWriteBlocked
        from netconsole.application.rail_transit.v2_static_catalog_publish import StaticExportPublicationUnconfirmed
        events={"export-selected-static-upgrade":"static-upgrade-export",
            "preview-selected-static-upgrade":"static-upgrade-preview","apply-selected-static-upgrade":"static-upgrade-apply"}
        if type(message) is not dict or message.get("command") not in events:
            return False
        command = message["command"]
        request_id = message.get("request_id")
        result,fields="failed",{}
        previous=getattr(self,"upgrade_preview",None)
        self.upgrade_preview=None
        try:
            common={"command","request_id","site_id","launch_id"}
            expected={"base_path","path"} if command=="export-selected-static-upgrade" else {"path"} if command=="preview-selected-static-upgrade" else {"preview_id"}
            if (set(message)!=common|expected or not _hex(request_id,32) or decode_id(message["site_id"])!=site_id
                or message["launch_id"]!=launch_id or self.runtime is None or not self.verify_owner()):
                raise PermissionError("selected upgrade owner scope differs")
            if command=="export-selected-static-upgrade":
                export_selected_upgrade(_path(message["base_path"]),_path(message["path"]),operator=self.operator,runtime=self.runtime,capture=self.capture)
                result="saved"
            elif command=="preview-selected-static-upgrade":
                preview=preview_selected_upgrade(_path(message["path"]),operator=self.operator,runtime=self.runtime,capture=self.capture)
                self.upgrade_preview=(request_id,preview,self.runtime.static_receipt)
                fields={"preview_id":request_id,"preview":{"site_id":str(preview.site_id),
                    "base_snapshot_sha256":preview.base_snapshot_sha256,"target_snapshot_sha256":preview.target_snapshot_sha256,
                    "counts":dict(preview.counts),**({"review":preview.review} if preview.review else {})}}
                result="preview"
            else:
                if previous is None or previous[0]!=message["preview_id"] or previous[2]!=self.runtime.static_receipt:
                    raise PermissionError("confirmed upgrade preview missing or stale")
                apply_selected_upgrade(previous[1],operator=self.operator,runtime=self.runtime,capture=self.capture,
                    site_label_guard=lambda name:hold_other_site_labels(self.runtime,name),
                    fit_ap_reassignment_guard=self.fit_ap_reassignment_guard)
                result="imported"
                # A site display-name upgrade used the same native writer
                # and sibling proof as direct rename; notify only after commit.
                if previous[1].new_site_label is not None:
                    _event(output,"site-label-updated",site_id=str(site_id),launch_id=launch_id,name=previous[1].new_site_label)

        except (PersistentCatalogWriteBlocked,StaticExportPublicationUnconfirmed):
            result="unconfirmed"
        except StaticUpgradeAlreadyCurrent:
            result="unchanged" if command=="preview-selected-static-upgrade" else "failed"
        except FileExistsError:
            result="exists"
        except (OSError,ValueError,RuntimeError,TypeError,sqlite3.DatabaseError):
            result="failed"
        _event(output,events[command],request_id=request_id,status=result,**fields)
        return True

    def command(self, message, *, site_id, launch_id, output):
        if self.upgrade_command(message,site_id=site_id,launch_id=launch_id,output=output):
            return True
        from netconsole.application.rail_transit.v2_static_catalog_selected import (
            apply_selected_static, export_selected_static, preview_selected_static,
        )
        from netconsole.application.rail_transit.v2_static_catalog_publish import StaticExportPublicationUnconfirmed
        commands = {
            "export-selected-static": "static-selected-export",
            "preview-selected-static": "static-selected-preview",
            "import-selected-static": "static-selected-import",
        }
        if type(message) is not dict or message.get("command") not in commands:
            return False
        command = message["command"]
        request_id = message.get("request_id")
        result, fields = "failed", {}
        saved = None
        if command == "import-selected-static":
            saved, self.preview = self.preview, None
        elif command == "preview-selected-static":
            self.preview = None
        try:
            common = {"command", "request_id", "site_id", "launch_id"}
            key = "preview_id" if command == "import-selected-static" else "path"
            if (
                message.keys() != common | {key} or not _hex(request_id, 32)
                or decode_id(message["site_id"]) != site_id or message["launch_id"] != launch_id
                or not self.verify_owner()
            ):
                raise PermissionError("Static selected owner scope declined")
            if command != "export-selected-static" and not self.can_import:
                raise PermissionError("Static import requires the enrolled primary runtime")
            if command == "import-selected-static":
                if saved is None or message["preview_id"] != saved[0] or saved[2] != self.receipt:
                    raise PermissionError("Static import confirmation is missing or stale")
                apply_selected_static(saved[1], operator=self.operator, primary=self.receipt, runtime=self.runtime,
                    import_product_site=import_new_product_site)
                result = "imported"
            else:
                path = _path(message["path"])
                if command == "export-selected-static":
                    approved=self.receipt
                    export_selected_static(path, operator=self.operator, data_root=approved.root,
                                           site_id=site_id, capture=self.capture,
                                           expected_digest=approved.static_snapshot_sha256,
                                           verify_current=lambda:self.verify_owner() and self.receipt==approved)
                    result = "saved"
                else:
                    selected = preview_selected_static(path, operator=self.operator, primary=self.receipt)
                    self.preview = (request_id, selected, self.receipt)
                    fields = {"preview_id": request_id, "preview": {key:value for key,value in asdict(selected.preview).items() if value is not None} | {"site_id": str(selected.preview.site_id)}}
                    result = "preview"
        except StaticExportPublicationUnconfirmed:
            result = "unconfirmed"
        except FileExistsError:
            result = "exists"
        except ProductSiteImportUnconfirmed:
            result = "unconfirmed"
        except (OSError, ValueError, RuntimeError, TypeError, sqlite3.DatabaseError):
            result = "failed"
        _event(output, commands[command], request_id=request_id, status=result, **fields)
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


def _machine_filename(value: object) -> str:
    if type(value) is not str or not re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9_ -]{0,95}\.zip", value):
        raise ValueError("invalid V2 machine transfer filename")
    if re.fullmatch(r"(?:CON|PRN|AUX|NUL|COM[0-9]|LPT[0-9])\.zip", value, re.IGNORECASE):
        raise ValueError("reserved V2 machine transfer filename")
    return value


def _machine_resources(site: PersistentIntegerSite) -> list[dict[str, object]]:
    from netconsole.repositories.v2_static_resource_pack import UnsupportedStaticMetadataTransfer
    from netconsole.repositories.v2_integer_foundation import (
        _DEVICE_METADATA_DDL, _DEVICE_ENGINEERING_DDL, _verify_exact_table, fit_ap_point_metadata_schema,
        vehicle_operating_scope_schema_present,
    )
    from netconsole.repositories.v2_persistent_device_replacement import replacement_schema_present
    from netconsole.repositories.v2_persistent_fit_ap_controller_history import fit_ap_controller_history_schema_present
    from netconsole.repositories.v2_persistent_fit_ap_mac_periods import fit_ap_mac_period_schema_present
    from netconsole.application.rail_transit.v2_machine_transfer import _normalize_resource_metadata
    from netconsole.repositories.v2_persistent_management_address import (
        management_address_period_schema_present, management_address_role_swap_schema_present,
    )
    metadata = {}
    with closing(site._open("static")) as db:
        db.execute("BEGIN")
        if vehicle_operating_scope_schema_present(db):
            raise UnsupportedStaticMetadataTransfer("machine resource delta cannot carry vehicle operating scope; use full Static snapshot")
        if fit_ap_controller_history_schema_present(db):
            raise UnsupportedStaticMetadataTransfer("machine resource delta cannot carry FIT-AP controller history; use full Static snapshot")
        if fit_ap_mac_period_schema_present(db):
            raise UnsupportedStaticMetadataTransfer("machine resource delta cannot carry FIT-AP physical MAC evidence; use full Static snapshot")
        if fit_ap_point_metadata_schema(db):
            raise UnsupportedStaticMetadataTransfer("machine resource delta cannot carry FIT-AP point metadata; use full Static snapshot")
        if management_address_period_schema_present(db):
            raise UnsupportedStaticMetadataTransfer("machine resource delta cannot carry management address periods; use full Static snapshot")
        if management_address_role_swap_schema_present(db):
            raise UnsupportedStaticMetadataTransfer("machine resource delta cannot carry management address role history; use full Static snapshot")
        if replacement_schema_present(db):
            raise UnsupportedStaticMetadataTransfer("machine resource delta cannot carry device replacements; use full Static snapshot")
        if db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='organization_retirements'").fetchone():
            raise UnsupportedStaticMetadataTransfer("machine resource delta cannot represent organization retirement; use full Static snapshot")
        if db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='device_metadata'").fetchone():
            _verify_exact_table(db,"device_metadata",_DEVICE_METADATA_DDL,"Static device archive metadata")
            for row in db.execute("SELECT m.device_id,m.vendor,m.model,m.serial,m.source,m.updated_at_ns,d.retired FROM device_metadata m JOIN devices d ON d.device_id=m.device_id"):
                if row[-1]:
                    raise UnsupportedStaticMetadataTransfer("retired device metadata requires full Static snapshot; no source field omitted")
                metadata[row[0]] = _normalize_resource_metadata(dict(zip(
                    ("vendor","model","serial","source","updated_at_ns"),row[1:-1],strict=True)))
        if db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='device_engineering_attributes'").fetchone():
            _verify_exact_table(db,"device_engineering_attributes",_DEVICE_ENGINEERING_DDL,"Static device engineering attributes")
        if db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='vehicle_device_address_assignments'").fetchone():
            from netconsole.repositories.v2_integer_foundation import _verify_vehicle_assignment_schema
            _verify_vehicle_assignment_schema(db)
            raise UnsupportedStaticMetadataTransfer("machine resource delta cannot represent device engineering attributes; use full Static snapshot")
        devices = db.execute(
            "SELECT device_id,name,kind,org_id,retired FROM devices WHERE retired=0 ORDER BY device_id",
        ).fetchall()
        addresses = {}
        for device_id, role, address in db.execute(
            "SELECT device_id,role,address FROM management_addresses ORDER BY address_id",
        ):
            key = (device_id, role)
            if key in addresses:
                raise ValueError("machine transfer cannot represent multiple addresses for the same role")
            addresses[key] = address
        controllers = dict(db.execute("SELECT fit_ap_id,ac_id FROM fit_ap_ac").fetchall())
        ports = {}
        for device_id, name in db.execute("SELECT device_id,name FROM ports ORDER BY port_id"):
            ports.setdefault(device_id, []).append(name)
    resources = []
    for device_id, name, kind, org_id, _retired in devices:
        resources.append({
            "op": "upsert", "local_id": device_id, "expected_revision": 0,
            "name": name, "kind": kind, "org_id": org_id,
            "primary_address": addresses.get((device_id, "PRIMARY")), "backup_address": addresses.get((device_id, "BACKUP")),
            "controller_local_id": controllers.get(device_id), "ports": ports.get(device_id, []),
            **({"device_metadata": metadata[device_id]} if device_id in metadata else {}),
        })
    return resources


def _machine_export_delta(destination, site_id: int, source_id: int, generation_id: int, current: list[dict[str, object]]):
    """Read previous published delta state; no fabricated task high-watermark."""
    state_path = destination.canonical_root / "machine-transfer-export-state.json"
    pending = destination.canonical_root / "machine-transfer-export-pending.json"
    if pending.exists() or pending.is_symlink():
        raise ValueError("machine transfer previous publication is unconfirmed; reconcile before export")
    previous_revision = 0
    previous_tasks = set()
    prior_schema = 2
    previous: dict[int, dict[str, object]] = {}
    if state_path.exists():
        if safe_path(state_path) != state_path or state_path.stat().st_size > 16 * 1024 * 1024:
            raise ValueError("machine transfer export state is outside its bound")
        raw = state_path.read_bytes()
        try:
            state = json.loads(raw)
        except (UnicodeDecodeError, json.JSONDecodeError, RecursionError) as exc:
            raise ValueError("machine transfer export state is invalid") from exc
        base_fields = {"schema", "source_id", "generation_id", "revision", "resources"}
        if (
            type(state) is not dict
            or not (
                state.get("schema") == 1 and state.keys() == base_fields
                or state.get("schema") == 2 and state.keys() == base_fields | {"site_id", "exported_task_ids"}
                and state["site_id"] == site_id
            )
            or type(state["source_id"]) is not int or state["source_id"] != source_id
            or type(state["generation_id"]) is not int or state["generation_id"] != generation_id
            or type(state["revision"]) is not int
            or state["revision"] < 0 or type(state["resources"]) is not list
            or json.dumps(state, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode() != raw
        ):
            raise ValueError("machine transfer export state scope is invalid")
        previous_revision, prior_schema = state["revision"], state["schema"]
        previous_tasks = _return_task_ids(state.get("exported_task_ids", []))
        normalized = [_normalize_resource(item) for item in state["resources"]]
        previous = {item["local_id"]: item for item in normalized}
        if (
            normalized != state["resources"] or len(previous) != len(normalized)
            or any(item["op"] != "upsert" or item["expected_revision"] != 0 for item in normalized)
        ):
            raise ValueError("machine transfer export checkpoint resources differ")
    current_by_id = {item["local_id"]: {**item, "expected_revision": 0} for item in current}
    if prior_schema == 1 and any("device_metadata" in item for item in current_by_id.values()):
        prior_schema = 2
    changes = []
    for local_id in sorted(set(previous) | set(current_by_id)):
        old, new = previous.get(local_id), current_by_id.get(local_id)
        if old == new:
            continue
        if old is not None and "device_metadata" in old and new is not None and "device_metadata" not in new:
            from netconsole.repositories.v2_static_resource_pack import UnsupportedStaticMetadataTransfer
            raise UnsupportedStaticMetadataTransfer("machine transfer confirmed device metadata disappeared; no implicit deletion")
        if new is None:
            changes.append({
                "op": "retire", "local_id": local_id, "expected_revision": previous_revision,
                "name": None, "kind": None, "org_id": None, "primary_address": None,
                "backup_address": None, "controller_local_id": None, "ports": [],
            })
        else:
            changes.append({**new, "expected_revision": 0 if old is None else previous_revision})
    return changes, previous_revision, previous_tasks, prior_schema


def _machine_export_state_bytes(site_id: int, source_id: int, generation_id: int, revision: int, resources, exported_task_ids, schema):
    body = {"schema": schema, "source_id": source_id, "generation_id": generation_id,
            "revision": revision, "resources": [{**item, "expected_revision": 0} for item in resources]}
    if schema == 2:
        body.update(site_id=site_id, exported_task_ids=sorted(_return_task_ids(exported_task_ids)))
    elif exported_task_ids:
        raise ValueError("unscoped V2 export state may not acknowledge collection results")
    encoded = json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    if len(encoded) > 16 * 1024 * 1024:
        raise ValueError("machine transfer export state exceeds bound")
    return encoded


def _machine_export_checkpoint_bytes(destination):
    path = destination.canonical_root / "machine-transfer-export-state.json"
    if not path.exists():
        if path.is_symlink():
            raise ValueError("machine transfer checkpoint path is not canonical")
        return None
    if safe_path(path) != path or path.stat().st_size > 16 * 1024 * 1024:
        raise ValueError("machine transfer checkpoint path is not canonical")
    return path.read_bytes()


def _write_machine_export_state(destination, site_id, source_id, generation_id, revision, resources, exported_task_ids, schema):
    path = destination.canonical_root / "machine-transfer-export-state.json"
    encoded = _machine_export_state_bytes(site_id, source_id, generation_id, revision, resources, exported_task_ids, schema)
    if path.exists() and safe_path(path) != path:
        raise ValueError("machine transfer export state path is not canonical")
    staging = None
    try:
        with NamedTemporaryFile(prefix=".machine-state-", suffix=".part", dir=path.parent, delete=False) as stream:
            staging = Path(stream.name)
            stream.write(encoded)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(staging, path)
    finally:
        if staging is not None:
            staging.unlink(missing_ok=True)


def _publish_machine_delta(
    destination, path, *, site_id, source_id, generation_id, base_revision,
    resources, changes, facts, raw, exported_task_ids, schema, include_results=False, include_lldp_results=False, include_optical_results=False, include_heartbeat_results=False, include_quick_ping_results=False, include_syslog_results=False, include_mr_mesh_results=False, include_ac_mesh_results=False,
):
    # A crash after ZIP publication but before the revision checkpoint must
    # never release a second different package with the same revision.
    pending = destination.canonical_root / "machine-transfer-export-pending.json"
    base = _machine_export_checkpoint_bytes(destination)
    next_state = _machine_export_state_bytes(
        site_id, source_id, generation_id, base_revision + 1, resources, exported_task_ids, schema,
    )
    package_id, *_ = _planned_machine_return(
        site_id=site_id, source_id=source_id, generation_id=generation_id, base_revision=base_revision,
        revision=base_revision + 1, resources=changes, facts=facts, raw=raw,
    )
    marker = json.dumps({
        "schema": 9 if include_ac_mesh_results else 8 if include_mr_mesh_results else 7 if include_syslog_results else 6 if include_quick_ping_results else 5 if include_heartbeat_results else 4, "site_id": site_id, "source_id": source_id, "generation_id": generation_id,
        "revision": base_revision + 1, "filename": path.name, "package_id": package_id,
        "base_sha256": None if base is None else sha256(base).hexdigest(),
        "next_sha256": sha256(next_state).hexdigest(), "state_schema": schema,
        "collection_results": include_results, "lldp_results": include_lldp_results, "optical_results": include_optical_results,
        **({"heartbeat_results": True} if include_heartbeat_results else {}),
        **({"quick_ping_results": True} if include_quick_ping_results else {}),
        **({"syslog_results": True} if include_syslog_results else {}),
        **({"mr_mesh_results": True} if include_mr_mesh_results else {}),
        **({"ac_mesh_results": True} if include_ac_mesh_results else {}),
    }, sort_keys=True, separators=(",", ":")).encode()
    identity = None
    published = False
    package_written = False
    try:
        with pending.open("xb") as stream:
            stat = os.fstat(stream.fileno())
            identity = stat.st_dev, stat.st_ino
            stream.write(marker)
            stream.flush()
            os.fsync(stream.fileno())
        report = export_machine_return(
            path, site_id=site_id, source_id=source_id, generation_id=generation_id,
            base_revision=base_revision, revision=base_revision + 1, resources=changes, facts=facts, raw=raw,
        )
        package_written = True
        if report.package_id != package_id:
            raise ValueError("machine transfer prepared package identity changed")
        _write_machine_export_state(
            destination, site_id, source_id, generation_id, base_revision + 1,
            resources, exported_task_ids, schema,
        )
        if _machine_export_checkpoint_bytes(destination) != next_state:
            raise ValueError("machine transfer checkpoint readback differs")
        published = True
    except MachineReturnPublicationUnconfirmed:
        raise
    except (OSError, ValueError, RuntimeError, sqlite3.DatabaseError, BadZipFile) as exc:
        if package_written:
            raise MachineReturnPublicationUnconfirmed(f"published machine package checkpoint unconfirmed: {exc}") from exc
        raise
    finally:
        # A missing final package permits retry. An uncertain published package
        # retains the marker until independently reconciled. Never erase a
        # marker that was not created by this exact action.
        if identity is not None and (published or not path.exists()):
            try:
                found = pending.lstat()
                if (found.st_dev, found.st_ino) == identity:
                    pending.unlink()
            except FileNotFoundError:
                pass
            except OSError as exc:
                if published:
                    raise MachineReturnPublicationUnconfirmed("published machine checkpoint cleanup unconfirmed") from exc
                raise


def _recover_machine_export_state(
    destination, *, site_id, source_id, generation_id, include_results, hold_return,
    include_lldp_results=False, hold_lldp_return=None, include_optical_results=False, hold_optical_return=None,
    include_heartbeat_results=False, hold_heartbeat_return=None, include_quick_ping_results=False, hold_quick_ping_return=None, include_syslog_results=False, hold_syslog_return=None, include_mr_mesh_results=False, hold_mr_mesh_return=None, include_ac_mesh_results=False, hold_ac_mesh_return=None,
):
    """Recover only a previously published exact package after a lost checkpoint."""
    pending = destination.canonical_root / "machine-transfer-export-pending.json"
    if not pending.exists() and not pending.is_symlink():
        return False
    if safe_path(pending) != pending or pending.stat().st_size > 4096:
        raise ValueError("machine transfer pending export scope differs")
    marker = pending.read_bytes()
    pending_identity = pending.stat()
    record = json.loads(marker)
    if (
        type(record) is not dict
        or record.keys() != {"schema", "site_id", "source_id", "generation_id", "revision", "filename",
                             "package_id", "base_sha256", "next_sha256", "state_schema", "collection_results"} | (
                                 {"lldp_results", "optical_results", "ac_mesh_results"} if record.get("schema") == 9 else
                                 {"lldp_results", "optical_results", "mr_mesh_results"} if record.get("schema") == 8 else
                                 {"lldp_results", "optical_results", "syslog_results"} if record.get("schema") == 7 else
                                 {"lldp_results", "optical_results", "quick_ping_results"} if record.get("schema") == 6 else
                                 {"lldp_results", "optical_results", "heartbeat_results"} if record.get("schema") == 5 else
                                 {"lldp_results", "optical_results"} if record.get("schema") == 4 else
                                 {"lldp_results"} if record.get("schema") == 3 else set()
                             )
        or json.dumps(record, sort_keys=True, separators=(",", ":")).encode() != marker
        or record["schema"] not in (2, 3, 4, 5, 6, 7, 8, 9)
        or (record["site_id"], record["source_id"], record["generation_id"]) != (site_id, source_id, generation_id)
        or type(record["revision"]) is not int or record["revision"] < 1
        or record["state_schema"] not in (1, 2)
        or type(record["collection_results"]) is not bool
        or record["collection_results"] != include_results
        or type(record.get("lldp_results", False)) is not bool
        or record.get("lldp_results", False) != include_lldp_results
        or type(record.get("optical_results", False)) is not bool
        or record.get("optical_results", False) != include_optical_results
        or type(record.get("heartbeat_results", False)) is not bool
        or record.get("heartbeat_results", False) != include_heartbeat_results
        or type(record.get("quick_ping_results", False)) is not bool
        or record.get("quick_ping_results", False) != include_quick_ping_results
        or type(record.get("syslog_results", False)) is not bool
        or record.get("syslog_results", False) != include_syslog_results
        or type(record.get("mr_mesh_results", False)) is not bool
        or record.get("mr_mesh_results", False) != include_mr_mesh_results
        or type(record.get("ac_mesh_results", False)) is not bool
        or record.get("ac_mesh_results", False) != include_ac_mesh_results
        or not _hex(record["package_id"], 64) or not _hex(record["next_sha256"], 64)
        or record["base_sha256"] is not None and not _hex(record["base_sha256"], 64)
    ):
        raise ValueError("machine transfer previous publication cannot be independently reconciled")
    if include_results and not callable(hold_return) or include_lldp_results and not callable(hold_lldp_return) or include_optical_results and not callable(hold_optical_return) or include_heartbeat_results and not callable(hold_heartbeat_return) or include_quick_ping_results and not callable(hold_quick_ping_return) or include_syslog_results and not callable(hold_syslog_return) or include_mr_mesh_results and not callable(hold_mr_mesh_return) or include_ac_mesh_results and not callable(hold_ac_mesh_return):
        raise ValueError("machine return recovery requires the separate existing operator approval")
    path = destination.canonical_root / _machine_filename(record["filename"])
    if not path.exists() or safe_path(path) != path:
        raise ValueError("machine transfer previous package is not available")
    with hold_ac_mesh_return() if include_ac_mesh_results else hold_mr_mesh_return() if include_mr_mesh_results else hold_syslog_return() if include_syslog_results else hold_quick_ping_return() if include_quick_ping_results else hold_heartbeat_return() if include_heartbeat_results else hold_optical_return() if include_optical_results else hold_lldp_return() if include_lldp_results else hold_return() if include_results else nullcontext():
        package_id, manifest, changes, facts, _ = _read_package(path)
        if package_id != record["package_id"] or (
            manifest["site_id"], manifest["source_id"], manifest["generation_id"], manifest["revision"]
        ) != (site_id, source_id, generation_id, record["revision"]):
            raise ValueError("machine transfer previously published package identity differs")
        permitted = {"AC_MESH_LINK"} if include_ac_mesh_results else {"MR_MESH_LINK"} if include_mr_mesh_results else {"SYSLOG"} if include_syslog_results else {"QUICK_PING"} if include_quick_ping_results else {"HEARTBEAT"} if include_heartbeat_results else {"FIT_AP_OPTICAL"} if include_optical_results else {"SWITCH_LLDP"} if include_lldp_results else (
            {"AC_FIT_AP_RESOURCES", "SWITCH_PORT_INVENTORY"} if include_results else set()
        )
        if any(fact["operation"] not in permitted for fact in facts):
            raise ValueError("unexpected operation in machine return checkpoint")
        prior = _machine_export_checkpoint_bytes(destination)
        prior_digest = None if prior is None else sha256(prior).hexdigest()
        if prior_digest != record["next_sha256"]:
            if prior_digest != record["base_sha256"]:
                raise ValueError("machine transfer prior checkpoint changed")
            state = json.loads(prior) if prior is not None else {
                "resources": [], "revision": 0, "exported_task_ids": [],
            }
            if state["revision"] != manifest["base_revision"]:
                raise ValueError("machine transfer pending revision chain differs")
            resources = {item["local_id"]: item for item in state["resources"]}
            for delta in changes:
                if delta["op"] == "retire":
                    resources.pop(delta["local_id"], None)
                else:
                    resources[delta["local_id"]] = {**delta, "expected_revision": 0}
            tasks = _return_task_ids(state.get("exported_task_ids", []))
            tasks.update(fact["remote_task_id"] for fact in facts)
            resources = [resources[key] for key in sorted(resources)]
            next_state = _machine_export_state_bytes(
                site_id, source_id, generation_id, record["revision"], resources, tasks, record["state_schema"],
            )
            if sha256(next_state).hexdigest() != record["next_sha256"]:
                raise ValueError("machine transfer reconstructed checkpoint differs")
            _write_machine_export_state(
                destination, site_id, source_id, generation_id, record["revision"], resources, tasks, record["state_schema"],
            )
            if _machine_export_checkpoint_bytes(destination) != next_state:
                raise ValueError("machine transfer recovered checkpoint readback differs")
        found = pending.lstat()
        if (found.st_dev, found.st_ino) != (pending_identity.st_dev, pending_identity.st_ino) or pending.read_bytes() != marker:
            raise ValueError("machine transfer pending marker changed during reconciliation")
        pending.unlink()
    return True


def _machine_export_command(
    message, *, destination, site, site_id, launch_id, source_id, generation_id,
    output, capture_return=None, hold_return=None, capture_lldp_return=None, hold_lldp_return=None, capture_optical_return=None, hold_optical_return=None,
    capture_heartbeat_return=None, hold_heartbeat_return=None, capture_quick_ping_return=None, hold_quick_ping_return=None, capture_syslog_return=None, hold_syslog_return=None, capture_mr_mesh_return=None, hold_mr_mesh_return=None, capture_ac_mesh_return=None, hold_ac_mesh_return=None, require_facts=False,
):
    if type(message) is not dict or message.get("command") != "export-machine-transfer":
        return False
    from netconsole.repositories.v2_static_resource_pack import UnsupportedStaticMetadataTransfer
    request_id = message.get("request_id")
    result = "failed"
    try:
        filename = _machine_filename(message.get("filename"))
        fields = {"command", "request_id", "site_id", "launch_id", "filename"}
        include_results = message.get("include_collection_results", False)
        include_lldp = message.get("include_lldp_results", False)
        include_optical = message.get("include_optical_results", False)
        include_heartbeat = message.get("include_heartbeat_results", False)
        include_quick_ping = message.get("include_quick_ping_results", False)
        include_syslog = message.get("include_syslog_results", False)
        include_mr_mesh = message.get("include_mr_mesh_results", False)
        include_ac_mesh = message.get("include_ac_mesh_results", False)
        if (
            message.keys() not in (fields, fields | {"include_collection_results"}, fields | {"include_lldp_results"}, fields | {"include_optical_results"}, fields | {"include_heartbeat_results"}, fields | {"include_quick_ping_results"}, fields | {"include_syslog_results"}, fields | {"include_mr_mesh_results"}, fields | {"include_ac_mesh_results"})
            or type(include_results) is not bool or (include_results and not callable(capture_return))
            or type(include_lldp) is not bool or (include_lldp and not callable(capture_lldp_return))
            or type(include_optical) is not bool or (include_optical and not callable(capture_optical_return))
            or type(include_heartbeat) is not bool or (include_heartbeat and not callable(capture_heartbeat_return))
            or type(include_quick_ping) is not bool or (include_quick_ping and not callable(capture_quick_ping_return))
            or type(include_ac_mesh) is not bool or (include_ac_mesh and not callable(capture_ac_mesh_return))
            or type(include_mr_mesh) is not bool or (include_mr_mesh and not callable(capture_mr_mesh_return))
            or type(include_syslog) is not bool or (include_syslog and not callable(capture_syslog_return))
            or not _hex(request_id, 32) or destination is None or site is None
            or source_id is None or generation_id is None
            or decode_id(message["site_id"]) != site_id or message["launch_id"] != launch_id
        ):
            raise ValueError("machine transfer export owner scope declined")
        if _recover_machine_export_state(
            destination, site_id=site_id, source_id=source_id, generation_id=generation_id,
            include_results=include_results, hold_return=hold_return,
            include_lldp_results=include_lldp, hold_lldp_return=hold_lldp_return,
            include_optical_results=include_optical, hold_optical_return=hold_optical_return,
            include_heartbeat_results=include_heartbeat, hold_heartbeat_return=hold_heartbeat_return,
            include_quick_ping_results=include_quick_ping, hold_quick_ping_return=hold_quick_ping_return,
            include_syslog_results=include_syslog, hold_syslog_return=hold_syslog_return,
            include_mr_mesh_results=include_mr_mesh, hold_mr_mesh_return=hold_mr_mesh_return,
            include_ac_mesh_results=include_ac_mesh, hold_ac_mesh_return=hold_ac_mesh_return,
        ):
            _event(output, "machine-transfer-export", request_id=request_id, status="recovered")
            return True
        path = destination.canonical_root / filename
        resources = _machine_resources(site)
        changes, base_revision, previous_tasks, prior_schema = _machine_export_delta(destination, site_id, source_id, generation_id, resources)
        if (include_results or include_lldp or include_optical or include_heartbeat or include_quick_ping or include_syslog or include_mr_mesh or include_ac_mesh) and prior_schema != 2:
            raise ValueError("previous V2 Static export state lacks an independently bound site; reconcile before returning History")
        if path.exists():
            result = "exists"
        else:
            with (
                capture_ac_mesh_return(previous_tasks) if include_ac_mesh else
                capture_mr_mesh_return(previous_tasks) if include_mr_mesh else
                capture_syslog_return(previous_tasks) if include_syslog else
                capture_quick_ping_return(previous_tasks) if include_quick_ping else
                capture_heartbeat_return(previous_tasks) if include_heartbeat else
                capture_optical_return(previous_tasks) if include_optical else
                capture_lldp_return(previous_tasks) if include_lldp else
                capture_return(previous_tasks) if include_results else nullcontext(([], {}, set()))
            ) as (facts, raw, selected_tasks):
                if ((require_facts or include_heartbeat or include_quick_ping or include_syslog or include_mr_mesh or include_ac_mesh) and not facts) or (not changes and not facts):
                    result = "unchanged"
                else:
                    _publish_machine_delta(
                        destination, path, site_id=site_id, source_id=source_id, generation_id=generation_id,
                        base_revision=base_revision, resources=resources, changes=changes, facts=facts, raw=raw,
                        exported_task_ids=previous_tasks | selected_tasks, schema=prior_schema,
                        include_results=include_results, include_lldp_results=include_lldp, include_optical_results=include_optical,
                        include_heartbeat_results=include_heartbeat, include_quick_ping_results=include_quick_ping, include_syslog_results=include_syslog, include_mr_mesh_results=include_mr_mesh, include_ac_mesh_results=include_ac_mesh,
                    )
                    result = "saved"
    except UnsupportedStaticMetadataTransfer:
        result = "unsupported_static_extension"
    except MachineReturnPublicationUnconfirmed:
        result = "unconfirmed"
    except FileExistsError:
        result = "exists"
    except (OSError, ValueError, RuntimeError, sqlite3.DatabaseError, BadZipFile):
        result = "failed"
    _event(output, "machine-transfer-export", request_id=request_id, status=result)
    return True


class _MachineImportUnconfirmed(OSError):
    """An exact selected import may have published data before its receipt failed."""


def _import_machine_with_checkpoint_evidence(site, path, *, expected_package_id, manifest, **kwargs):
    from netconsole.application.rail_transit.v2_machine_transfer import (
        MAX_TRANSFER_BYTES, MachineMetadataUpgradeRequired, MachineMetadataConflict, _canonical,
    )
    try:
        return import_machine_return(site, path, expected_package_id=expected_package_id, **kwargs)
    except (MachineMetadataUpgradeRequired, MachineMetadataConflict):
        raise
    except (OSError, ValueError, RuntimeError, sqlite3.DatabaseError, BadZipFile) as exc:
        # The held writer already owns this exact site. Do not create or
        # repair a marker here: only report possible progress of THIS package.
        marker = site.directory / "raw" / "machine-transfer" / "import-pending.json"
        try:
            if marker.is_symlink() or not marker.is_file() or safe_path(marker) != marker or marker.stat().st_size > MAX_TRANSFER_BYTES:
                raise ValueError("no exact readable import checkpoint")
            raw = marker.read_bytes()
            record = json.loads(raw)
            scope = {key: manifest[key] for key in ("site_id", "source_id", "generation_id", "revision")}
            scope["package_id"] = expected_package_id
            exact = (type(record) is dict and record.get("schema") == 2
                     and raw == _canonical(record) and all(record.get(k) == v for k,v in scope.items()))
        except (OSError, ValueError, RuntimeError, TypeError):
            exact = False
        if exact:
            raise _MachineImportUnconfirmed("selected machine import may have committed; preserve checkpoint") from exc
        raise


def _machine_import_command(
    message, *, destination, write_owner, site_id, launch_id, source_id, generation_id, output,
    hold_return=None, hold_lldp_return=None, hold_optical_return=None,
):
    if type(message) is not dict or message.get("command") != "import-machine-transfer":
        return False
    from netconsole.application.rail_transit.v2_machine_transfer import MachineMetadataUpgradeRequired, MachineMetadataConflict
    request_id = message.get("request_id")
    result = "failed"
    imported = False
    try:
        filename = _machine_filename(message.get("filename"))
        if (
            message.keys() != {"command", "request_id", "site_id", "launch_id", "filename"}
            or not _hex(request_id, 32) or destination is None or write_owner is None
            or source_id is None or generation_id is None
            or decode_id(message["site_id"]) != site_id or message["launch_id"] != launch_id
        ):
            raise ValueError("machine transfer import owner scope declined")
        path = destination.canonical_root / filename
        expected_package_id, manifest, *_ = _read_package(path)
        with ExitStack() as held:
            operations = frozenset({"AC_FIT_AP_RESOURCES", "SWITCH_PORT_INVENTORY"})
            if callable(hold_return):
                try:
                    held.enter_context(hold_return())
                    operations |= frozenset({"MR_MESH_LINK", "AC_MESH_LINK"})
                except (OSError, ValueError, RuntimeError, TypeError):
                    pass  # Keep base imports available; MESH remains explicitly denied.
            if callable(hold_lldp_return):
                try:
                    held.enter_context(hold_lldp_return())
                    operations |= frozenset({"SWITCH_LLDP"})
                except (OSError, ValueError, RuntimeError, TypeError):
                    pass  # Existing Static/base imports remain available; LLDP still denied.
            if callable(hold_optical_return):
                try:
                    held.enter_context(hold_optical_return())
                    operations |= frozenset({"FIT_AP_OPTICAL"})
                except (OSError, ValueError, RuntimeError, TypeError):
                    pass
            with write_owner.open() as session:
                def apply(site):
                    nonlocal imported
                    report = _import_machine_with_checkpoint_evidence(
                        site, path, source_id=source_id, generation_id=generation_id, allowed_operations=operations,
                        expected_package_id=expected_package_id, manifest=manifest,
                    )
                    imported = True
                    return report
                session.mutate(apply)
        result = "imported"
    except MachineMetadataUpgradeRequired:
        result = "metadata_upgrade_required"
    except MachineMetadataConflict:
        result = "metadata_conflict"
    except _MachineImportUnconfirmed:
        result = "unconfirmed"
    except (OSError, ValueError, RuntimeError, sqlite3.DatabaseError, BadZipFile):
        result = "unconfirmed" if imported else "failed"
    _event(output, "machine-transfer-import", request_id=request_id, status=result)
    return True


def _runtime_collection_transfer_command(message, *, runtime, destination, site_id, launch_id, running, output):
    """Private Main action, never a generic Renderer permission or external per-op grant."""
    if type(message) is not dict or message.get("command") not in {"export-heartbeat-transfer","import-heartbeat-transfer","export-quick-ping-transfer","import-quick-ping-transfer","export-syslog-transfer","import-syslog-transfer","export-mr-mesh-transfer","import-mr-mesh-transfer","export-ac-mesh-transfer","import-ac-mesh-transfer","export-lldp-transfer","import-lldp-transfer","export-optical-transfer","import-optical-transfer","export-base-collection-transfer","import-base-collection-transfer"}:
        return False
    export = message["command"].startswith("export-")
    operation = "BASE_COLLECTION" if "base-collection" in message["command"] else "FIT_AP_OPTICAL" if "optical" in message["command"] else "SWITCH_LLDP" if "lldp" in message["command"] else "AC_MESH_LINK" if "ac-mesh" in message["command"] else "MR_MESH_LINK" if "mr-mesh" in message["command"] else "SYSLOG" if "syslog" in message["command"] else "QUICK_PING" if "quick-ping" in message["command"] else "HEARTBEAT"
    allowed_operations = frozenset({"AC_FIT_AP_RESOURCES","SWITCH_PORT_INVENTORY"}) if operation=="BASE_COLLECTION" else frozenset({operation})
    event = "machine-transfer-export" if export else "machine-transfer-import"
    request_id = message.get("request_id")
    imported = False
    from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission
    from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object
    from netconsole.application.rail_transit.v2_machine_transfer import MachineMetadataUpgradeRequired, MachineMetadataConflict
    from io import StringIO
    try:
        filename = _machine_filename(message.get("filename"))
        if (set(message) != {"command","request_id","site_id","launch_id","filename"}
                or not _hex(request_id,32) or type(runtime) is not ProductRuntimeAdmission
                or destination is None or not running() or decode_id(message["site_id"]) != site_id
                or message["launch_id"] != launch_id or not runtime.matches(runtime.enrollment,launch_id)
                or runtime.enrollment.site_id != site_id):
            raise PermissionError("runtime collection transfer scope declined")
        if export:
            from netconsole.backend.v2_product_runtime_syslog_history import _runtime_run_evidence, read_enrolled_syslog_segment
            with runtime.hold_site(exclusive=True) as (site, root, held), runtime.hold_local_source(site) as identity:
                candidate = PersistentIntegerSite(runtime.enrollment.root,site.site_id)
                # The elected local machine source is protected independently
                # of any peer source in Static. No message-supplied IDs.
                @contextmanager
                def capture(previous):
                    if operation=="SYSLOG":
                        yield capture_machine_return_syslog(runtime,site,root,source_id=identity.source_id,generation_id=identity.generation_id,
                            exported_task_ids=previous,runtime_run_evidence=_runtime_run_evidence,read_segment=read_enrolled_syslog_segment)
                    elif operation=="QUICK_PING":
                        yield capture_machine_return_quick_ping(site,root,source_id=identity.source_id,generation_id=identity.generation_id,exported_task_ids=previous)
                    else:
                        with native_machine_return_raw_reader(candidate,root_volume_id=root.volume_id,root_file_id=root.file_id) as read:
                            yield capture_machine_return_facts(site,source_id=identity.source_id,generation_id=identity.generation_id,
                                exported_task_ids=previous,read_raw_pair=read,operations=allowed_operations,require_native_base_projection=operation=="BASE_COLLECTION")
                flag = "include_collection_results" if operation=="BASE_COLLECTION" else "include_optical_results" if operation=="FIT_AP_OPTICAL" else "include_lldp_results" if operation=="SWITCH_LLDP" else "include_ac_mesh_results" if operation=="AC_MESH_LINK" else "include_mr_mesh_results" if operation=="MR_MESH_LINK" else "include_syslog_results" if operation=="SYSLOG" else "include_quick_ping_results" if operation=="QUICK_PING" else "include_heartbeat_results"
                forwarded = {**message,"command":"export-machine-transfer",flag:True}
                buffered = StringIO()
                _machine_export_command(forwarded,destination=destination,site=candidate,site_id=site_id,launch_id=launch_id,
                    source_id=identity.source_id,generation_id=identity.generation_id,output=buffered,
                    capture_heartbeat_return=capture,hold_heartbeat_return=nullcontext,
                    capture_quick_ping_return=capture,hold_quick_ping_return=nullcontext,
                    capture_syslog_return=capture,hold_syslog_return=nullcontext,
                    capture_mr_mesh_return=capture,hold_mr_mesh_return=nullcontext,
                    capture_ac_mesh_return=capture,hold_ac_mesh_return=nullcontext,
                    capture_lldp_return=capture,hold_lldp_return=nullcontext,
                    capture_optical_return=capture,hold_optical_return=nullcontext,
                    capture_return=capture,hold_return=nullcontext,require_facts=True)
                status = json.loads(buffered.getvalue())["status"]
        else:
            path = destination.canonical_root/filename
            # Keep precisely the user selected package pinned while the
            # ordinary enrolled writer owns the exclusive stopped-site guard.
            with ExitStack() as package_held:
                handle,_ = _pin_raw_object(destination,path,package_held)
                destination.api.snapshot_length(handle,16*1024*1024)
                package,manifest,_resources,facts,_raw = _read_package(path)
                source,generation = manifest["source_id"],manifest["generation_id"]
                if manifest["site_id"] != site_id or not facts or any(fact["operation"] not in allowed_operations for fact in facts):
                    raise PermissionError("selected package is not an enrolled peer collection return")
                with runtime.metadata_writer().open(runtime=runtime) as session:
                    candidate=session.site
                    from threading import Event
                    from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
                    proof_site = _ReadOnlySite(candidate.directory,candidate.site_id,Event())
                    with runtime.hold_local_source(proof_site) as identity:
                        if source == identity.source_id or not running():
                            raise PermissionError("selected peer is local or current runtime stopped")
                        with closing(candidate._open("static")) as db:
                            if db.execute("SELECT 1 FROM source_generations WHERE source_id=? AND generation_id=? AND generation_id=(SELECT max(generation_id) FROM source_generations WHERE source_id=?)", (source,generation,source)).fetchone() is None:
                                raise PermissionError("selected peer generation is not currently enrolled")
                        _import_machine_with_checkpoint_evidence(candidate,path,source_id=source,generation_id=generation,
                            allowed_operations=allowed_operations,expected_package_id=package,manifest=manifest,
                            static_stage=lambda operation: session.mutate(operation,managed_transfer=True),
                            require_native_base_projection=operation=="BASE_COLLECTION")
                        imported = True
        _event(output,event,request_id=request_id,status=status if export else "imported")
    except MachineMetadataUpgradeRequired:
        _event(output,event,request_id=request_id,status="metadata_upgrade_required")
    except MachineMetadataConflict:
        _event(output,event,request_id=request_id,status="metadata_conflict")
    except _MachineImportUnconfirmed:
        _event(output,event,request_id=request_id,status="unconfirmed")
    except (OSError,ValueError,RuntimeError,sqlite3.DatabaseError,TypeError,BadZipFile):
        _event(output,event,request_id=request_id,status="unconfirmed" if imported else "failed")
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
            _hold_switch_port_grant if operation == "switch-port-inventory" else
            _hold_mr_grant if operation == "mr-mesh-link" else
            _hold_ac_grant if operation == "ac-mesh-link" else _hold_ac_resource_grant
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
    backend_build: dict[str, str | bool] | None = None,
) -> int:
    """Read private parent input; never select an enrollment through argv or env."""
    failed = "startup-blocked"
    private_credential = None
    prompt_credential = None
    switch_prompt = None
    switch_port_prompt = None
    ac_resource_prompt = None
    mr_mesh_prompt = None
    ac_mesh_prompt = None
    runtime_finite_owners = {}
    runtime_terminal = None
    runtime_terminal_requests = None
    approved_launch = None
    additive_runtime_launch = None
    additive_runtime_selection = None
    verified_primary_anchor = None
    shutdown_confirmed = False
    catalog_successor = None
    catalog_successor_is_runtime = False
    copy_action = None
    copy_request_id = None
    selected_copy_action = None
    selected_copy_prepare_id = None
    config_upgrade_action = None
    config_upgrade_request_id = None
    config_upgrade_prepare_id = None
    config_upgrade_available = False
    config_save_force_upgrade_available = False
    mr_switch_upgrade_available = False
    mr_channel_busy_upgrade_available = False
    mr_radio_statistics_upgrade_available = False
    quick_ping_history_upgrade_available = False
    device_diagnostic_schema_upgrade_available = False
    mr_mesh_link_current_schema_upgrade_available = False
    mr_online_session_schema_upgrade_available = False
    syslog_reporter_role_schema_upgrade_available = False
    vehicle_quality_export_schema_upgrade_available = False
    ac_mesh_link_history_schema_upgrade_available = False
    copy_reader_scope = None
    product_runtime_directory = ExitStack()
    native_writer = ExitStack()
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
                                                     _FIXED_FIELDS | {"copy_reader_digest"}, _FIXED_FIELDS | {"copy_reader_digest","copy_reader_selection"},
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
        token = request["session_token"]
        valid_native_session = (type(token) is str and 32 <= len(token) <= 256
                                and re.fullmatch("[A-Za-z0-9_-]+", token) is not None)
        first_run_receipt = None
        site_choices: list[str] = []
        if is_fixed:
            operator = _path(request["operator_directory"])
            selection = read_fixed_catalog_selection(operator)
            if (product_approval_provider is not None and valid_native_session and not selection.additive
                    and request.keys() in (_FIXED_FIELDS, _FIXED_FIELDS | {"requested_site_id"})
                    and private_credential is None):
                try:
                    candidate = read_approved_catalog_receipt(
                        selection.location, expected_site_id=selection.site_id,
                        expected_site_schema=FIT_AP_SPLIT_SITE_VERSION,
                    )
                except (OSError, ValueError):
                    # Legacy publication recovery must run before its strict
                    # receipt read; a partially published v3 receipt is possible.
                    candidate = None
                if candidate is not None:
                    if "requested_site_id" in request and decode_id(request["requested_site_id"]) != selection.site_id:
                        raise ValueError("split Catalog site is not the protected selection")
                    return _serve_split_catalog(control, output, operator=operator, selection=selection,
                                                receipt=candidate, token=token, launch_id=requested_launch,
                                                bundled_renderer_root=bundled_renderer_root)
            recover_static_publication = (product_approval_provider is not None and valid_native_session
                                          and private_credential is None and "return_origin_binding" not in request)
            if recover_static_publication:
                from netconsole.backend.v2_product_static_publication import recover_pending_publication

                recover_pending_publication(operator, selection)
            site_id = selection.site_id
            receipt = read_approved_catalog_receipt(
                selection.location, expected_site_id=site_id, expected_site_schema=_SCHEMA_VERSION,
                additive=selection.additive,
            )
            if product_approval_provider is not None and not selection.additive:
                first_run_receipt = receipt
            if selection.additive:
                additive_runtime_selection = selection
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
                    if recover_static_publication:
                        recover_pending_publication(operator, ApprovedCatalogSelection(alternative, selected_id, True))
                    candidate = read_approved_catalog_receipt(
                        alternative, expected_site_id=selected_id, expected_site_schema=_SCHEMA_VERSION, additive=True,
                    )
                    if (
                        candidate.primary_site_id != site_id
                        or (candidate.root, candidate.root_volume_id, candidate.root_file_id)
                        != (receipt.root, receipt.root_volume_id, receipt.root_file_id)
                    ):
                        raise ValueError("Catalog choice is not anchored to the approved primary DATA root")
                    if candidate.primary_ready_marker_sha256 != receipt.ready_marker_sha256:
                        from netconsole.backend.v2_product_primary_anchor import verify_primary_anchor_successor

                        verified_primary_anchor = verify_primary_anchor_successor(selection, receipt, candidate)
                    receipt, site_id = candidate, selected_id
                    additive_runtime_selection = ApprovedCatalogSelection(alternative, selected_id, True)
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
        from netconsole.backend.v2_product_primary_anchor import enrollment_for_receipt

        enrollment = enrollment_for_receipt(receipt, verified_primary_anchor=verified_primary_anchor)
        hold_product_runtime = False
        if first_run_receipt is not None:
            from netconsole.backend.v2_product_first_run import (
                provision_committed_first_run_runtime, verify_first_run_completion,
            )
            if valid_native_session:
                hold_product_runtime = provision_committed_first_run_runtime(operator, first_run_receipt)
            else:
                verify_first_run_completion(operator, first_run_receipt)
        if hold_product_runtime:
            from netconsole.storage.v2_persistent_bootstrap import pin_operator_private_windows_profile

            product_runtime_directory.enter_context(pin_operator_private_windows_profile(operator / "catalog-runtime"))
        if fixed_operator_directory is not None and product_approval_provider is not None and valid_native_session:
            from netconsole.services.v2_native_ssh_budget import bind_operator_native_ssh_budget

            product_runtime_directory.enter_context(bind_operator_native_ssh_budget(fixed_operator_directory))
        host_approval: CatalogHostApproval | None = None
        if host_approval_supplier is not None and site_id == selection.site_id:
            host_approval = host_approval_supplier.supply(selection)
        runtime_admission = None
        live_catalog = None
        prior_launch_close_proof_missing = False
        recovered_writer_launch_id = None

        if product_approval_provider is not None and site_id == selection.site_id and not selection.additive:
            renewed_identity = False
            # Do not spend one-use launch authority on a malformed parent
            # session. The ordinary owner still enforces its session contract.
            approved_launch = (
                consume_product_native_launch(selection, receipt, native_writer)
                if valid_native_session else None
            )
            if approved_launch is None and is_fixed and valid_native_session:
                # Explicit normal Product startup of the already protected
                # fixed site can renew only session identity. It does not
                # inherit or create collection authorization. A pending/failed
                # proof leaves the existing read-only fallback unchanged.
                try:
                    renewed = rotate_stopped_product_native_launch(selection, receipt)
                    approved_launch = consume_product_native_launch(selection, receipt, native_writer)
                    if approved_launch != renewed:
                        approved_launch = None
                    else:
                        renewed_identity = True
                except PriorLaunchCloseProofMissing:
                    prior_launch_close_proof_missing = True
                    if private_credential is None:
                        try:
                            approved_launch, recovered_writer_launch_id = rotate_interrupted_product_native_launch(
                                selection, receipt, native_writer,
                            )
                            renewed_identity = True
                            prior_launch_close_proof_missing = False
                        except (OSError, RuntimeError, ValueError, TypeError, sqlite3.DatabaseError):
                            pass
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
            if allow_private_fit_ap_credential and approved_launch is not None and not renewed_identity:
                try:
                    with _hold_mr_grant(selection, receipt, approved_launch) as binding:
                        mr_mesh_prompt = PendingMrMeshCredential(binding)
                    native_providers.update(
                        mr_mesh_credential_provider=mr_mesh_prompt,
                        mr_mesh_budget=ResourceBudget(),
                        mr_mesh_sample=lambda: ResourceSample(disk_usage(receipt.root).free),
                    )
                except (OSError, ValueError, TypeError, RuntimeError):
                    mr_mesh_prompt = None
            if allow_private_fit_ap_credential and approved_launch is not None and not renewed_identity:
                try:
                    with _hold_ac_grant(selection, receipt, approved_launch) as binding:
                        ac_mesh_prompt = PendingAcMeshCredential(binding)
                    native_providers.update(
                        ac_mesh_credential_provider=ac_mesh_prompt,
                        ac_mesh_budget=ResourceBudget(),
                        ac_mesh_sample=lambda: ResourceSample(disk_usage(receipt.root).free),
                    )
                except (OSError, ValueError, TypeError, RuntimeError):
                    ac_mesh_prompt = None
            if native_providers:
                product_approval_provider = ProductCollectorApprovalProvider(**native_providers)
            host_approval, live_catalog = product_approval_provider.bind(
                selection, receipt, request["launch_id"], allow_launch_bound=approved_launch is not None and not renewed_identity,
                allow_catalog_write=approved_launch is not None,
            )
            if approved_launch is not None and is_fixed:
                from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission
                from netconsole.repositories.v2_persistent_catalog import StaticPublicationUnconfirmed

                try:
                    recovery = ({"recovered_writer_launch_id": recovered_writer_launch_id}
                                if recovered_writer_launch_id is not None else {})
                    runtime = ProductRuntimeAdmission(selection, receipt, approved_launch, **recovery)
                    if live_catalog is not None and runtime.live_static_enrollment != live_catalog:
                        raise PermissionError("runtime Static identity conflicts with current owner")
                    runtime_admission = runtime
                    live_catalog = runtime.live_static_enrollment
                except StaticPublicationUnconfirmed:
                    raise
                except (OSError, ValueError, RuntimeError, TypeError, sqlite3.DatabaseError):
                    # Missing native guard or unconfirmed storage is a real
                    # prerequisite, never silently authorize a different site.
                    pass

        additive_handoff = False
        if product_approval_provider is not None and additive_runtime_selection is not None:
            from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission
            from netconsole.repositories.v2_persistent_catalog import StaticPublicationUnconfirmed
            from netconsole.backend.v2_product_launch_rotation import (
                claim_additive_writer_handoff, persist_additive_handoff_ready, stage_first_additive_runtime_launch,
            )

            anchor_options = ({"verified_primary_anchor": verified_primary_anchor}
                              if verified_primary_anchor is not None else {})
            intermediate_writer_launch_ids = ()
            if valid_native_session:
                try:
                    launch = consume_product_native_launch(additive_runtime_selection, receipt, native_writer)
                    if launch is None and private_credential is None:
                        prior_launch_close_proof_missing = True
                        handoff = claim_additive_writer_handoff(
                            additive_runtime_selection, receipt, native_writer, **anchor_options,
                        )
                        prior_launch_close_proof_missing = False
                        if handoff is not None:
                            launch, recovered_writer_launch_id, intermediate_writer_launch_ids = handoff
                            additive_handoff = True
                    if launch is None:
                        try:
                            fresh = rotate_stopped_product_native_launch(additive_runtime_selection, receipt, **anchor_options)
                        except FileNotFoundError:
                            fresh = stage_first_additive_runtime_launch(additive_runtime_selection, receipt, **anchor_options)
                        launch = consume_product_native_launch(additive_runtime_selection, receipt, native_writer)
                        if launch != fresh:
                            raise PermissionError("additive native launch publication differs")
                    if launch is None:
                        raise PermissionError("additive native launch unavailable")
                    additive_runtime_launch = launch
                    request["launch_id"] = launch
                    runtime_admission = ProductRuntimeAdmission(
                        additive_runtime_selection, receipt, launch,
                        intermediate_writer_launch_ids=intermediate_writer_launch_ids,
                        recovered_writer_launch_id=recovered_writer_launch_id, **anchor_options,
                    )
                    live_catalog = runtime_admission.live_static_enrollment
                    prior_launch_close_proof_missing = False
                except PriorLaunchCloseProofMissing:
                    prior_launch_close_proof_missing = True
                except StaticPublicationUnconfirmed:
                    raise
                except (OSError, ValueError, RuntimeError, TypeError, sqlite3.DatabaseError):
                    # Retain read-only registered Catalog if lifecycle or native
                    # identities cannot prove a writable selected-site runtime.
                    pass

        if runtime_admission is not None:
            # Advertise only operations provisioned in the selected site.
            from netconsole.backend.v2_product_runtime_optical import ProductRuntimeOpticalCoordinator
            from netconsole.backend.v2_product_runtime_switch_lldp import ProductRuntimeSwitchLldpCoordinator
            from netconsole.repositories.v2_persistent_switch_lldp import _qualify as qualify_switch_lldp
            from netconsole.repositories.v2_persistent_fit_ap_optical import _qualify as qualify_optical
            for operation, domain, qualify, coordinator in (
                ("FIT_AP_OPTICAL", "dynamic", qualify_optical, ProductRuntimeOpticalCoordinator),
                ("SWITCH_LLDP", "dynamic", qualify_switch_lldp, ProductRuntimeSwitchLldpCoordinator),
            ):
                try:
                    with runtime_admission.hold_site() as (native_site, _, __), native_site.transaction_guard(), closing(native_site._open(domain)) as db:
                        qualify(db, native_site.site_id)
                    runtime_finite_owners[operation] = coordinator(
                        runtime_admission, operation, budget=ResourceBudget(), sample=lambda: ResourceSample(disk_usage(receipt.root).free),
                    )
                except (OSError, ValueError, RuntimeError, TypeError, sqlite3.DatabaseError):
                    # No capability is announced for an unprovisioned operation.
                    pass
            from netconsole.backend.v2_product_runtime_ac_resources import (
                ProductRuntimeAcResourceCoordinator, qualify_runtime_ac_resource,
            )
            try:
                with runtime_admission.hold_site() as (native_site, _, __):
                    qualify_runtime_ac_resource(native_site)
                runtime_finite_owners["AC_FIT_AP_RESOURCES"] = ProductRuntimeAcResourceCoordinator(
                    runtime_admission, "AC_FIT_AP_RESOURCES", budget=ResourceBudget(),
                    sample=lambda: ResourceSample(disk_usage(receipt.root).free),
                )
            except (OSError, ValueError, RuntimeError, TypeError, sqlite3.DatabaseError):
                # Both Dynamic and History schemas are required.
                pass
            from netconsole.backend.v2_product_runtime_switch_ports import (
                ProductRuntimeSwitchPortCoordinator, qualify_runtime_switch_port,
            )
            try:
                with runtime_admission.hold_site() as (native_site, _, __):
                    qualify_runtime_switch_port(native_site)
                runtime_finite_owners["SWITCH_PORT_INVENTORY"] = ProductRuntimeSwitchPortCoordinator(
                    runtime_admission, "SWITCH_PORT_INVENTORY", budget=ResourceBudget(),
                    sample=lambda: ResourceSample(disk_usage(receipt.root).free),
                )
            except (OSError, ValueError, RuntimeError, TypeError, sqlite3.DatabaseError):
                # Both Dynamic and History schemas are required.
                pass

            from netconsole.backend.v2_product_runtime_config_snapshot import ProductRuntimeConfigSnapshotCoordinator
            from netconsole.repositories.v2_config_snapshot_schema import require_config_snapshot_schema
            try:
                with runtime_admission.hold_site() as (native_site, _, __):
                    require_config_snapshot_schema(native_site)
                runtime_finite_owners["CONFIG_SNAPSHOT"] = ProductRuntimeConfigSnapshotCoordinator(
                    runtime_admission, "CONFIG_SNAPSHOT", budget=ResourceBudget(),
                    sample=lambda: ResourceSample(disk_usage(receipt.root).free),
                )
            except (OSError, ValueError, RuntimeError, TypeError, sqlite3.DatabaseError):
                # Existing sites stay operable; only configuration collection awaits explicit stopped upgrade.
                pass

        if runtime_admission is not None:
            from netconsole.backend.v2_product_runtime_config_snapshot import ProductRuntimeConfigSnapshotCoordinator
            from netconsole.repositories.v2_config_snapshot_schema import require_device_diagnostic_schema
            try:
                with runtime_admission.hold_site() as (native_site, _, __):
                    require_device_diagnostic_schema(native_site)
                runtime_finite_owners["DEVICE_DIAGNOSTIC"] = ProductRuntimeConfigSnapshotCoordinator(
                    runtime_admission, "DEVICE_DIAGNOSTIC", budget=ResourceBudget(),
                    sample=lambda: ResourceSample(disk_usage(receipt.root).free),
                )
            except (OSError, ValueError, RuntimeError, TypeError, sqlite3.DatabaseError):
                pass

        if runtime_admission is not None:
            from netconsole.repositories.v2_config_snapshot_schema import require_mr_switch_history_schema
            from netconsole.backend.v2_product_runtime_mesh import ProductRuntimeMeshCoordinator
            from netconsole.backend.v2_product_closed_config_upgrade import config_upgrade_needed
            from netconsole.repositories.v2_persistent_ac_mesh_link import _qualify as qualify_ac_mesh
            from netconsole.repositories.v2_persistent_mr_mesh_link import _qualify as qualify_mr
            for operation, qualify in (("AC_MESH_LINK", qualify_ac_mesh), ("MR_MESH_LINK", qualify_mr)):
                try:
                    with (
                        runtime_admission.hold_site() as (native_site, _, __),
                        native_site.transaction_guard(),
                        closing(native_site._open("history")) as db,
                    ):
                        qualify(db, native_site.site_id)
                    runtime_finite_owners[operation] = ProductRuntimeMeshCoordinator(
                        runtime_admission, operation, budget=ResourceBudget(),
                        sample=lambda: ResourceSample(disk_usage(receipt.root).free),
                    )
                except (OSError, ValueError, RuntimeError, TypeError, sqlite3.DatabaseError):
                    # Only advertise operations provisioned in the selected site.
                    pass
            try:
                ac_mesh_link_history_schema_upgrade_available = config_upgrade_needed(
                    runtime_admission, AC_MESH_LINK_HISTORY_SCHEMA,
                )
            except (OSError, ValueError, RuntimeError, TypeError, sqlite3.DatabaseError):
                pass
            try:
                with runtime_admission.hold_site() as (native_site,_,__):
                    require_mr_switch_history_schema(native_site)
                runtime_finite_owners["MR_MESH_SWITCH_HISTORY"]=ProductRuntimeMeshCoordinator(
                    runtime_admission,"MR_MESH_SWITCH_HISTORY",budget=ResourceBudget(),
                    sample=lambda:ResourceSample(disk_usage(receipt.root).free))
            except (OSError,ValueError,RuntimeError,TypeError,sqlite3.DatabaseError):
                try:
                    mr_switch_upgrade_available=config_upgrade_needed(runtime_admission,"MR_SWITCH_HISTORY_SCHEMA_V1")
                except (OSError,ValueError,RuntimeError,TypeError,sqlite3.DatabaseError):
                    pass
            try:
                from netconsole.repositories.v2_config_snapshot_schema import require_channel_busy_schema
                with runtime_admission.hold_site() as (native_site,_,__):
                    require_channel_busy_schema(native_site)
                runtime_finite_owners["MR_CHANNEL_BUSY"] = ProductRuntimeMeshCoordinator(
                    runtime_admission,"MR_CHANNEL_BUSY",budget=ResourceBudget(),
                    sample=lambda:ResourceSample(disk_usage(receipt.root).free))
            except (OSError,ValueError,RuntimeError,TypeError,sqlite3.DatabaseError):
                try:
                    mr_channel_busy_upgrade_available=config_upgrade_needed(
                        runtime_admission,"MR_CHANNEL_BUSY_SCHEMA_V1",
                    )
                except (OSError,ValueError,RuntimeError,TypeError,sqlite3.DatabaseError):
                    pass
            try:
                from netconsole.repositories.v2_config_snapshot_schema import require_mr_radio_statistics_schema

                with runtime_admission.hold_site() as (native_site, _, __):
                    require_mr_radio_statistics_schema(native_site)
                runtime_finite_owners["MR_RADIO_STATISTICS"] = ProductRuntimeMeshCoordinator(
                    runtime_admission, "MR_RADIO_STATISTICS", budget=ResourceBudget(),
                    sample=lambda: ResourceSample(disk_usage(receipt.root).free),
                )
            except (OSError, ValueError, RuntimeError, TypeError, sqlite3.DatabaseError):
                try:
                    mr_radio_statistics_upgrade_available = config_upgrade_needed(
                        runtime_admission, "MR_RADIO_STATISTICS_SCHEMA_V1",
                    )
                except (OSError, ValueError, RuntimeError, TypeError, sqlite3.DatabaseError):
                    pass
            try:
                quick_ping_history_upgrade_available=config_upgrade_needed(
                    runtime_admission,"QUICK_PING_HISTORY_SCHEMA_V1",
                )
            except (OSError,ValueError,RuntimeError,TypeError,sqlite3.DatabaseError):
                pass
            try:
                device_diagnostic_schema_upgrade_available=config_upgrade_needed(
                    runtime_admission,"DEVICE_DIAGNOSTIC_SCHEMA_V1",
                )
            except (OSError,ValueError,RuntimeError,TypeError,sqlite3.DatabaseError):
                pass
            try:
                mr_mesh_link_current_schema_upgrade_available=config_upgrade_needed(
                    runtime_admission,"MR_MESH_LINK_CURRENT_SCHEMA_V1",
                )
            except (OSError,ValueError,RuntimeError,TypeError,sqlite3.DatabaseError):
                pass
            try:
                mr_online_session_schema_upgrade_available=config_upgrade_needed(
                    runtime_admission,"MR_ONLINE_SESSION_SCHEMA_V1",
                )
            except (OSError,ValueError,RuntimeError,TypeError,sqlite3.DatabaseError):
                pass
            try:
                syslog_reporter_role_schema_upgrade_available=config_upgrade_needed(
                    runtime_admission,"SYSLOG_REPORTER_ROLE_SCHEMA_V1",
                )
            except (OSError,ValueError,RuntimeError,TypeError,sqlite3.DatabaseError):
                pass
            try:
                vehicle_quality_export_schema_upgrade_available = config_upgrade_needed(
                    runtime_admission, "VEHICLE_QUALITY_EXPORT_SCHEMA_V1",
                )
            except (OSError, ValueError, RuntimeError, TypeError, sqlite3.DatabaseError):
                pass

        if runtime_admission is not None and "CONFIG_SNAPSHOT" not in runtime_finite_owners:
            from netconsole.backend.v2_product_closed_config_upgrade import config_upgrade_needed
            try:
                config_upgrade_available = config_upgrade_needed(runtime_admission)
            except (OSError, ValueError, RuntimeError, TypeError, sqlite3.DatabaseError):
                pass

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
        if mr_mesh_prompt is not None and (host_approval is None or host_approval.mr_mesh_owner is None):
            mr_mesh_prompt.discard()
            mr_mesh_prompt = None
        if ac_mesh_prompt is not None and (host_approval is None or host_approval.ac_mesh_owner is None):
            ac_mesh_prompt.discard()
            ac_mesh_prompt = None
        with ExitStack() as held:
            owner_kwargs = {"session_token": request["session_token"], "launch_id": request["launch_id"]}
            if prior_launch_close_proof_missing:
                owner_kwargs["prior_launch_close_proof_missing"] = True
            if runtime_admission is not None:
                from netconsole.backend.v2_product_runtime_terminal import ProductRuntimeTerminal, ProductTerminalPrivateRequests
                runtime_terminal = ProductRuntimeTerminal(
                    runtime_admission, budget=ResourceBudget(), sample=lambda: ResourceSample(disk_usage(receipt.root).free),
                )
                runtime_terminal_requests = ProductTerminalPrivateRequests(runtime_terminal)
                owner_kwargs["runtime_terminal"] = runtime_terminal
            if live_catalog is not None:
                owner_kwargs["live_static_enrollment"] = live_catalog
            if runtime_admission is not None:
                owner_kwargs["runtime_admission"] = runtime_admission
                if runtime_finite_owners:
                    owner_kwargs["runtime_finite_owners"] = runtime_finite_owners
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
                if host_approval.mr_mesh_owner is not None:
                    owner_kwargs["mr_mesh_owner"] = host_approval.mr_mesh_owner
                if host_approval.ac_mesh_owner is not None:
                    owner_kwargs["ac_mesh_owner"] = host_approval.ac_mesh_owner
                # The normal enrolled product owns metadata through its
                # runtime admission. A previously staged grant must not
                # hold a second, long-lived Static writer or block startup.
                # The independently approved machine-transfer command below
                # still opens that grant only for its exact private action.
                if host_approval.catalog_write_owner is not None and runtime_admission is None:
                    owner_kwargs["catalog_write_owner"] = host_approval.catalog_write_owner
            try:
                app = held.enter_context(app_owner(enrollment, **owner_kwargs))
            except (PersistentCatalogSidecarsPresent, sqlite3.OperationalError) as exc:
                # Diagnostics only. The gate must still refuse to open the
                # site and must never use SQLite to examine or recover a sidecar.
                if product_approval_provider is not None:
                    if isinstance(exc, PersistentCatalogSidecarsPresent):
                        _event(output, failed, reason="DATABASE_SIDECARS_REQUIRE_REVIEW")
                        return 1
                    code = getattr(exc, "sqlite_errorcode", None)
                    if type(code) is int and (code & 0xff) == sqlite3.SQLITE_BUSY:
                        _event(output, failed, reason="DATABASE_BUSY")
                        return 1
                raise
            if product_approval_provider is not None:
                product_log_path = _product_log_path(enrollment)
                held.enter_context(app_logger.use_log_path(lambda: product_log_path))
            export_destination = import_approval = import_preview = None
            config_save_force_owner = _install_config_save_force_owner(app, runtime_admission)
            if (runtime_admission is not None and config_save_force_owner is None
                    and callable(getattr(app.state, "install_config_save_force", None))):
                from netconsole.backend.v2_product_closed_config_upgrade import config_upgrade_needed
                try:
                    config_save_force_upgrade_available = config_upgrade_needed(
                        runtime_admission, "CONFIG_SAVE_FORCE_SCHEMA_V1",
                    )
                except (OSError, ValueError, RuntimeError, TypeError, sqlite3.DatabaseError):
                    pass
            if is_fixed:
                if not hold_product_runtime:
                    from netconsole.storage.v2_persistent_bootstrap import pin_operator_private_windows_profile

                    held.enter_context(pin_operator_private_windows_profile(operator / "catalog-runtime"))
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
                        import_preview = {key:value for key,value in asdict(verified).items() if value is not None} | {"site_id": str(verified.site_id)}
                        import_approval = approved_import
                except (OSError, ValueError, RuntimeError, TypeError):
                    # No independent approval does not affect read-only operation.
                    pass
            # Product disables ASGI lifespan. Settle the prior Trackside
            # owners while the new writer is held and before serving requests.
            recover_trackside_parents = getattr(app.state, "recover_trackside_parents", None)
            if callable(recover_trackside_parents):
                recover_trackside_parents()
            if additive_handoff and runtime_admission is not None:
                persist_additive_handoff_ready(additive_runtime_selection, receipt, additive_runtime_launch)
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

            selected_static = None
            if is_fixed and product_approval_provider is not None:
                def verify_selected_static_owner():
                    if not server.started or server.should_exit:
                        return False
                    current_selection = read_fixed_catalog_selection(operator)
                    if current_selection != selection:
                        return False
                    if receipt.site_id == selection.site_id:
                        location = selection.location
                    else:
                        location = read_fixed_catalog_roster(operator, selection.site_id).get(receipt.site_id)
                        if location != roster.get(receipt.site_id):
                            return False
                    if location is None:
                        return False
                    current = read_approved_catalog_receipt(
                        location, expected_site_id=receipt.site_id, expected_site_schema=_SCHEMA_VERSION,
                        additive=receipt.primary_site_id is not None,
                    )
                    expected = runtime_admission.static_receipt if runtime_admission is not None else receipt
                    if current != expected:
                        return False
                    if selected_static.receipt != current:
                        selected_static.preview = None
                        selected_static.receipt = current
                    return True

                optical = runtime_finite_owners.get("FIT_AP_OPTICAL")
                selected_static = _SelectedStaticActions(
                    operator=operator, receipt=receipt, capture=capture, verify_owner=verify_selected_static_owner, runtime=runtime_admission,
                    fit_ap_reassignment_guard=optical.hold_fit_ap_reassignment if optical is not None else None,
                )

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

            machine_site = None
            machine_source_id = machine_generation_id = None
            machine_write_owner = host_approval.catalog_write_owner if host_approval is not None else None
            if export_destination is not None:
                try:
                    scope = _machine_transfer_scope(runtime_admission, enrollment, site_id)
                    if scope is not None:
                        machine_site, machine_source_id, machine_generation_id = scope
                except (OSError, ValueError, RuntimeError, sqlite3.DatabaseError):
                    machine_site = None
                    machine_source_id = machine_generation_id = None

            can_return_collection_results = False
            can_return_lldp_results = False
            can_return_optical_results = False
            if machine_site is not None and approved_launch is not None and product_approval_provider is not None:
                try:
                    with hold_machine_return_approval(
                        operator, export_destination, enrollment,
                        source_id=machine_source_id, generation_id=machine_generation_id,
                    ):
                        can_return_collection_results = True
                except (OSError, ValueError, RuntimeError, TypeError):
                    pass
                try:
                    with hold_machine_return_approval(
                        operator, export_destination, enrollment,
                        source_id=machine_source_id, generation_id=machine_generation_id, lldp=True,
                    ):
                        can_return_lldp_results = True
                except (OSError, ValueError, RuntimeError, TypeError):
                    pass
                try:
                    with hold_machine_return_approval(
                        operator, export_destination, enrollment,
                        source_id=machine_source_id, generation_id=machine_generation_id, optical=True,
                    ):
                        can_return_optical_results = True
                except (OSError, ValueError, RuntimeError, TypeError):
                    pass

            @contextmanager
            def hold_machine_results(*, lldp=False, optical=False):
                if not (can_return_optical_results if optical else can_return_lldp_results if lldp else can_return_collection_results) or not server.started or server.should_exit:
                    raise ValueError("approved machine collection return is not available")
                with hold_machine_return_approval(
                    operator, export_destination, enrollment,
                    source_id=machine_source_id, generation_id=machine_generation_id, lldp=lldp, optical=optical,
                ):
                    yield

            @contextmanager
            def capture_machine_results(previous_tasks, *, lldp=False, optical=False, mesh_operation=None):
                with hold_machine_results(lldp=lldp, optical=optical), native_machine_return_raw_reader(
                    machine_site, root_volume_id=enrollment.approved_root_volume_id,
                    root_file_id=enrollment.approved_root_file_id,
                ) as read_raw:
                    operations = (
                        frozenset({mesh_operation}) if mesh_operation in {"MR_MESH_LINK", "AC_MESH_LINK"}
                        else frozenset({"FIT_AP_OPTICAL"}) if optical
                        else frozenset({"SWITCH_LLDP"}) if lldp
                        else frozenset({"AC_FIT_AP_RESOURCES", "SWITCH_PORT_INVENTORY"})
                    )
                    yield capture_machine_return_facts(
                        machine_site, source_id=machine_source_id, generation_id=machine_generation_id,
                        exported_task_ids=previous_tasks, read_raw_pair=read_raw,
                        operations=operations,
                    )

            if approved_launch is not None and product_approval_provider is not None:
                try:
                    copy_action = preview_stopped_product_copy(selection, receipt, approved_launch)
                except (OSError, RuntimeError, ValueError, TypeError):
                    pass

            local_ssh = ProductSshCredentialStore(runtime_admission) if runtime_admission is not None else None

            def stop() -> None:
                nonlocal copy_request_id, copy_action, config_upgrade_action, config_upgrade_request_id, config_upgrade_prepare_id, selected_copy_action, selected_copy_prepare_id
                recovery_preview=None
                try:
                    while True:
                        command = _read_control(control)
                        if type(command) is dict and command.get("command") in {"preview-copy-recovery","apply-copy-recovery"}:
                            from netconsole.backend.v2_product_verified_copy_recovery import preview_copy_recovery,recover_verified_copy
                            mode=command["command"]
                            event="copy-recovery-preview" if mode=="preview-copy-recovery" else "copy-recovery-apply"
                            req=command.get("request_id")
                            previous=recovery_preview
                            recovery_preview=None
                            status = "failed"
                            fields = {}
                            if _hex(req,32):
                                try:
                                    common={"command","request_id","site_id","launch_id"}
                                    expected={"directory","manifest_path","destination_parent"} if mode=="preview-copy-recovery" else {"preview_id"}
                                    if (runtime_admission is None or not server.started or server.should_exit or command.keys()!=common|expected
                                        or command["site_id"]!=str(site_id) or command["launch_id"]!=request["launch_id"]):
                                        raise PermissionError("verified recovery scope differs")
                                    if mode=="preview-copy-recovery":
                                        if not all(type(command[k]) is str and 1<=len(command[k])<=2048 and "\0" not in command[k] for k in expected):
                                            raise ValueError("invalid recovery selected paths")
                                        recovery_selection=preview_copy_recovery(runtime_admission,operator,command["directory"],command["manifest_path"],command["destination_parent"])
                                        recovery_preview=(req,recovery_selection)
                                        fields={"preview":{"site_id":str(recovery_selection.site_id),"target":str(recovery_selection.target),
                                            "manifest_sha256":recovery_selection.manifest_sha256}}
                                        status="prepared"
                                    elif previous is not None and previous[0]==command["preview_id"]:
                                        status="unconfirmed"
                                        recover_verified_copy(runtime_admission,operator,previous[1])
                                        status="saved"
                                except FileExistsError:
                                    if status != "unconfirmed":
                                        status = "exists"
                                except (OSError,ValueError,RuntimeError,TypeError,KeyError,sqlite3.DatabaseError):
                                    pass
                                _event(output,event,request_id=req,status=status,**fields)
                            continue
                        if type(command) is dict and command.get("command") == "prepare-config-schema-upgrade":
                            config_upgrade_action = None
                            config_upgrade_prepare_id = None
                            req=command.get("request_id")
                            status="failed"
                            if _hex(req,32):
                                try:
                                    capability=command.get("capability","CONFIG_SNAPSHOT_SCHEMA_V1")
                                    available={"CONFIG_SNAPSHOT_SCHEMA_V1":config_upgrade_available,
                                               "CONFIG_SAVE_FORCE_SCHEMA_V1":config_save_force_upgrade_available,
                                               "MR_SWITCH_HISTORY_SCHEMA_V1":mr_switch_upgrade_available,
                                               "QUICK_PING_HISTORY_SCHEMA_V1":quick_ping_history_upgrade_available,
                                               "MR_CHANNEL_BUSY_SCHEMA_V1":mr_channel_busy_upgrade_available,
                                               "MR_RADIO_STATISTICS_SCHEMA_V1":mr_radio_statistics_upgrade_available,
                                               "DEVICE_DIAGNOSTIC_SCHEMA_V1":device_diagnostic_schema_upgrade_available,
                                               "MR_MESH_LINK_CURRENT_SCHEMA_V1":mr_mesh_link_current_schema_upgrade_available,
                                               "MR_ONLINE_SESSION_SCHEMA_V1":mr_online_session_schema_upgrade_available,
                                               "SYSLOG_REPORTER_ROLE_SCHEMA_V1":syslog_reporter_role_schema_upgrade_available,
                                               "VEHICLE_QUALITY_EXPORT_SCHEMA_V1":vehicle_quality_export_schema_upgrade_available,
                                               AC_MESH_LINK_HISTORY_SCHEMA:ac_mesh_link_history_schema_upgrade_available}.get(capability,False)
                                    fields={"command","request_id","site_id","launch_id","backup_parent"}
                                    if (not available or not server.started or server.should_exit
                                            or command.keys() not in (fields, fields|{"capability"})
                                            or command["site_id"]!=str(site_id) or command["launch_id"]!=request["launch_id"]):
                                        raise PermissionError("configuration maintenance selection differs")
                                    from netconsole.backend.v2_product_closed_config_upgrade import prepare_selected_config_upgrade
                                    config_upgrade_action=prepare_selected_config_upgrade(runtime_admission,command["backup_parent"],capability=capability)
                                    config_upgrade_prepare_id=req
                                    status="prepared"
                                except (OSError,ValueError,RuntimeError,TypeError,sqlite3.DatabaseError):
                                    pass
                                _event(output,"config-schema-prepare",request_id=req,status=status,
                                    **({"target":config_upgrade_action.target} if config_upgrade_action is not None else {}))
                            continue
                        if type(command) is dict and command.get("command") == "stop-and-upgrade-config-schema":
                            config_upgrade_request_id=command.get("request_id") if _hex(command.get("request_id"),32) else None
                            if (command.keys()!={"command","request_id","prepare_id","site_id","launch_id"}
                                    or config_upgrade_request_id is None or config_upgrade_action is None
                                    or command.get("prepare_id")!=config_upgrade_prepare_id
                                    or command.get("site_id")!=str(site_id) or command.get("launch_id")!=request["launch_id"]):
                                config_upgrade_action=None
                            break
                        if type(command) is dict and command.get("command") == "preview-selected-copy-reader":
                            req=command.get("request_id")
                            if _hex(req,32):
                                preview=None
                                try:
                                    if (runtime_admission is None or not server.started or server.should_exit
                                            or command.keys()!={"command","request_id","site_id","launch_id","directory","manifest_path"}
                                            or command["site_id"]!=str(site_id) or command["launch_id"]!=request["launch_id"]
                                            or not all(type(command[key]) is str and 1<=len(command[key])<=2048 and "\0" not in command[key] for key in ("directory","manifest_path"))):
                                        raise PermissionError("selected copy reader scope differs")
                                    from netconsole.backend.v2_product_copy_reader import preview_selected_copy_reader
                                    preview=preview_selected_copy_reader(runtime_admission,operator,command["directory"],command["manifest_path"])
                                except (OSError,ValueError,RuntimeError,TypeError,KeyError,sqlite3.DatabaseError):
                                    pass
                                _event(output,"selected-copy-reader-preview",request_id=req,status="prepared" if preview else "failed",
                                    **({"preview":preview} if preview else {}))
                            continue
                        if type(command) is dict and command.get("command") == "prepare-selected-stopped-copy":
                            selected_copy_action=None
                            selected_copy_prepare_id=None
                            req=command.get("request_id")
                            status="failed"
                            if _hex(req,32):
                                try:
                                    if (runtime_admission is None or not server.started or server.should_exit
                                            or command.keys()!={"command","request_id","site_id","launch_id","backup_parent"}
                                            or command["site_id"]!=str(site_id) or command["launch_id"]!=request["launch_id"]):
                                        raise PermissionError("selected stopped copy scope differs")
                                    from netconsole.backend.v2_product_closed_site_copy import prepare_selected_stopped_copy
                                    selected_copy_action=prepare_selected_stopped_copy(runtime_admission,command["backup_parent"])
                                    selected_copy_prepare_id=req
                                    status="prepared"
                                except (OSError,ValueError,RuntimeError,TypeError,sqlite3.DatabaseError):
                                    pass
                                _event(output,"selected-stopped-copy-prepare",request_id=req,status=status,
                                    **({"target":selected_copy_action.target} if selected_copy_action is not None else {}))
                            continue
                        if type(command) is dict and command.get("command") == "stop-and-copy-selected-site":
                            copy_action=None
                            copy_request_id=command.get("request_id") if _hex(command.get("request_id"),32) else None
                            if (copy_request_id is None or selected_copy_action is None
                                    or command.keys()!={"command","request_id","prepare_id","site_id","launch_id"}
                                    or command["prepare_id"]!=selected_copy_prepare_id or command["site_id"]!=str(site_id)
                                    or command["launch_id"]!=request["launch_id"]):
                                selected_copy_action=None
                            break
                        if type(command) is dict and command.get("command") == "stop-and-copy-site":
                            selected_copy_action=None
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
                            or local_ssh_private_command(command,store=local_ssh,coordinators=runtime_finite_owners,site_id=site_id,
                                launch_id=request["launch_id"],running=lambda: server.started and not server.should_exit,output=output)
                            or (runtime_terminal_requests is not None and runtime_terminal_private_command(
                                command, requests=runtime_terminal_requests, site_id=site_id, ssh_store=local_ssh,
                                launch_id=request["launch_id"], running=lambda: server.started and not server.should_exit,
                                output=output,
                            ))
                            or optical_batch_private_command(command,coordinator=runtime_finite_owners.get("FIT_AP_OPTICAL"),
                                site_id=site_id, launch_id=request["launch_id"], running=lambda: server.started and not server.should_exit,output=output)
                            or ac_resource_batch_private_command(command,coordinator=runtime_finite_owners.get("AC_FIT_AP_RESOURCES"),
                                site_id=site_id, launch_id=request["launch_id"], running=lambda: server.started and not server.should_exit,output=output)
                            or runtime_mesh_cycle_private_command(command,coordinators=runtime_finite_owners,
                                site_id=site_id,launch_id=request["launch_id"],running=lambda: server.started and not server.should_exit,output=output)
                            or runtime_config_batch_private_command(command,owner=runtime_finite_owners.get("CONFIG_SNAPSHOT"),
                                site_id=site_id,launch_id=request["launch_id"],running=lambda: server.started and not server.should_exit,output=output)
                            or config_save_force_private_command(
                                command, owner=config_save_force_owner, store=local_ssh, site_id=site_id,
                                launch_id=request["launch_id"], running=lambda: server.started and not server.should_exit,
                                emit=lambda event, **fields: _event(output, event, **fields),
                            )
                            or _runtime_finite_command(
                                command, coordinators=runtime_finite_owners, site_id=site_id,
                                launch_id=request["launch_id"], running=lambda: server.started and not server.should_exit,
                                output=output,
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
                            or _fit_ap_credential_command(
                                command, pending=mr_mesh_prompt,
                                owner=host_approval.mr_mesh_owner if host_approval else None,
                                selection=selection if is_fixed else None, receipt=receipt,
                                launch_id=request["launch_id"], running=lambda: server.started and not server.should_exit,
                                output=output, operation="mr-mesh-link",
                            )
                            or _fit_ap_credential_command(
                                command, pending=ac_mesh_prompt,
                                owner=host_approval.ac_mesh_owner if host_approval else None,
                                selection=selection if is_fixed else None, receipt=receipt,
                                launch_id=request["launch_id"], running=lambda: server.started and not server.should_exit,
                                output=output, operation="ac-mesh-link",
                            )
                            or (selected_static is not None and selected_static.command(
                                command, site_id=site_id, launch_id=request["launch_id"], output=output,
                            ))
                            or _import_command(
                                command, approval=import_approval, site_id=site_id,
                                launch_id=request["launch_id"], apply=apply_import, output=output,
                            )
                            or _runtime_collection_transfer_command(
                                command,runtime=runtime_admission,destination=export_destination,site_id=site_id,
                                launch_id=request["launch_id"],running=lambda:server.started and not server.should_exit,output=output,
                            )
                            or _machine_export_command(
                                command, destination=export_destination, site=machine_site,
                                site_id=site_id, launch_id=request["launch_id"],
                                source_id=machine_source_id, generation_id=machine_generation_id, output=output,
                                capture_return=capture_machine_results if can_return_collection_results else None,
                                hold_return=hold_machine_results if can_return_collection_results else None,
                                capture_optical_return=(lambda previous: capture_machine_results(previous, optical=True)) if can_return_optical_results else None,
                                capture_lldp_return=(lambda previous: capture_machine_results(previous, lldp=True)) if can_return_lldp_results else None,
                                hold_optical_return=(lambda: hold_machine_results(optical=True)) if can_return_optical_results else None,
                                hold_lldp_return=(lambda: hold_machine_results(lldp=True)) if can_return_lldp_results else None,
                                capture_mr_mesh_return=(lambda previous: capture_machine_results(previous, mesh_operation="MR_MESH_LINK")) if can_return_collection_results else None,
                                capture_ac_mesh_return=(lambda previous: capture_machine_results(previous, mesh_operation="AC_MESH_LINK")) if can_return_collection_results else None,
                                hold_mr_mesh_return=(lambda: hold_machine_results()) if can_return_collection_results else None,
                                hold_ac_mesh_return=(lambda: hold_machine_results()) if can_return_collection_results else None,
                            )
                            or _machine_import_command(
                                command, destination=export_destination, write_owner=machine_write_owner,
                                site_id=site_id, launch_id=request["launch_id"],
                                source_id=machine_source_id, generation_id=machine_generation_id, output=output,
                                hold_return=(lambda: hold_machine_results()) if can_return_collection_results else None,
                                hold_optical_return=(lambda: hold_machine_results(optical=True)) if can_return_optical_results else None,
                                hold_lldp_return=(lambda: hold_machine_results(lldp=True)) if can_return_lldp_results else None,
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

            site_labels={}
            if runtime_admission is not None:
                from netconsole.backend.v2_product_site_create import verified_product_site_labels
                try:
                    site_labels={key:value for key,value in verified_product_site_labels(runtime_admission).items() if key in site_choices}
                except (OSError,ValueError,RuntimeError,sqlite3.DatabaseError):
                    pass
                def publish_site_label(name):
                    _event(output,"site-label-updated",site_id=str(site_id),launch_id=request["launch_id"],name=name)
                app.state.publish_site_label=publish_site_label

            _event(output, "listening", port=listener.getsockname()[1], **(
                {"site_id": str(site_id), "site_choices": site_choices,**({"site_labels":site_labels} if runtime_admission is not None else {})} if is_fixed else {}
            ), **(
                {"launch_id": request["launch_id"], "requested_launch_id": requested_launch}
                if product_approval_provider is not None else {}
            ), **(
                {"backend_build": backend_build}
                if backend_build is not None and product_approval_provider is not None else {}
            ), **(
                {"export_directory": str(export_destination.canonical_root)} if export_destination is not None else {}
            ), **(
                {"trackside_ap_export": True} if can_export_trackside_ap else {}
            ), **(
                {"import_site_id": str(import_approval.target_site_id), "import_preview": import_preview}
                if import_approval is not None and import_preview is not None else {}
            ), **({"selected_static_export": True,
                    **({"selected_static_import": True} if selected_static.can_import else {}),
                    **({"selected_static_upgrade":True} if runtime_admission is not None else {})}
                   if selected_static is not None else {}),
                **({"copy_reader_scope": copy_reader_scope} if copy_reader_scope is not None else {}),
                **({"machine_runtime_heartbeat_return": True, "machine_runtime_quick_ping_return": True, "machine_runtime_syslog_return": True, "machine_runtime_mr_mesh_return": True, "machine_runtime_ac_mesh_return": True, "machine_runtime_lldp_return": True, "machine_runtime_optical_return": True, "machine_runtime_base_return": True} if runtime_admission is not None and export_destination is not None else {}),
                **({"machine_transfer_source_id": str(machine_source_id),
                   "machine_transfer_generation_id": str(machine_generation_id),
                   **({"machine_return_collection_results": True} if can_return_collection_results else {}),
                   **({"machine_return_lldp_results": True} if can_return_lldp_results else {}),
                   **({"machine_return_optical_results": True} if can_return_optical_results else {})}
                   if machine_source_id is not None and machine_generation_id is not None
                   and machine_write_owner is not None else {}),
                **({"stopped_site_copy_target": copy_action.target} if copy_action is not None else {}),
                **({"selected_stopped_copy":True} if runtime_admission is not None else {}),
                **({"config_schema_upgrade":True} if config_upgrade_available else {}),
                **({"config_save_force_schema_upgrade": True} if config_save_force_upgrade_available else {}),
                **({"mr_switch_history_schema_upgrade":True} if mr_switch_upgrade_available else {}),
                **({"mr_channel_busy_schema_upgrade":True} if mr_channel_busy_upgrade_available else {}),
                **({"mr_radio_statistics_schema_upgrade":True} if mr_radio_statistics_upgrade_available else {}),
                **({"quick_ping_history_schema_upgrade":True} if quick_ping_history_upgrade_available else {}),
                **({"device_diagnostic_schema_upgrade":True} if device_diagnostic_schema_upgrade_available else {}),
                **({"mr_mesh_link_current_schema_upgrade":True} if mr_mesh_link_current_schema_upgrade_available else {}),
                **({"mr_online_session_schema_upgrade":True} if mr_online_session_schema_upgrade_available else {}),
                **({"syslog_reporter_role_schema_upgrade":True} if syslog_reporter_role_schema_upgrade_available else {}),
                **({"vehicle_quality_export_schema_upgrade": True} if vehicle_quality_export_schema_upgrade_available else {}),
                **({"ac_mesh_link_history_schema_upgrade": True} if ac_mesh_link_history_schema_upgrade_available else {}),
                **({"fit_ap_credential_scope": prompt_credential.scope} if prompt_credential is not None else {}),
                **({"switch_lldp_credential_scope": switch_prompt.scope} if switch_prompt is not None else {}),
                **({"switch_port_inventory_credential_scope": switch_port_prompt.scope} if switch_port_prompt is not None else {}),
                **({"ac_fit_ap_resources_credential_scope": ac_resource_prompt.scope} if ac_resource_prompt is not None else {}),
                **({"mr_mesh_link_credential_scope": mr_mesh_prompt.scope} if mr_mesh_prompt is not None else {}),
                **({"ac_mesh_link_credential_scope": ac_mesh_prompt.scope} if ac_mesh_prompt is not None else {}),
                **({"local_ssh_configuration": True} if local_ssh is not None else {}),
                **({"runtime_terminal_enabled": True} if runtime_terminal is not None else {}),
                **({"config_save_force_enabled": True} if config_save_force_owner is not None else {}),
                **({"runtime_mesh_cycle": True} if local_ssh is not None and any(
                    getattr(runtime_finite_owners.get(operation),"cycle",None) is not None
                    for operation in ("MR_MESH_LINK", "AC_MESH_LINK", "MR_CHANNEL_BUSY", "MR_RADIO_STATISTICS")
                ) else {}),
                **({"runtime_collection_operations": [
                    name for operation, name in (("AC_MESH_LINK", "ac-mesh-link"), ("MR_MESH_LINK", "mr-mesh-link"), ("MR_MESH_SWITCH_HISTORY", "mr-mesh-switch-history"), ("MR_CHANNEL_BUSY", "mr-channel-busy"), ("MR_RADIO_STATISTICS", "mr-radio-statistics"), ("FIT_AP_OPTICAL", "fit-ap"), ("AC_FIT_AP_RESOURCES", "ac-fit-ap-resources"), ("SWITCH_LLDP", "switch-lldp"), ("SWITCH_PORT_INVENTORY", "switch-port-inventory"), ("CONFIG_SNAPSHOT", "config-snapshot"), ("DEVICE_DIAGNOSTIC", "device-diagnostic"))
                    if operation in runtime_finite_owners
                ]} if runtime_finite_owners else {}))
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
                    if shutdown_confirmed and (approved_launch is not None or additive_runtime_launch is not None) and callable(capture):
                        catalog_successor = capture()
                        catalog_successor_is_runtime = bool(getattr(app.state, "catalog_successor_is_runtime", False))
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
                        **({"runtime_successor": True} if catalog_successor_is_runtime else {}),
                    )
                else:
                    persist_product_native_launch_closed(selection, receipt, approved_launch)
                close_proof_saved = True
            except (OSError, RuntimeError, ValueError, TypeError):
                pass
        if additive_runtime_launch is not None and shutdown_confirmed:
            try:
                persist_product_native_launch_closed(additive_runtime_selection, receipt, additive_runtime_launch,
                    **({"catalog_successor":catalog_successor,"runtime_successor":True} if catalog_successor is not None and catalog_successor_is_runtime else {}))
                close_proof_saved = True
            except (OSError, RuntimeError, ValueError, TypeError):
                pass
        if config_upgrade_request_id is not None:
            status="failed"
            if config_upgrade_action is not None and close_proof_saved:
                try:
                    from netconsole.backend.v2_product_closed_config_upgrade import upgrade_closed_product_config_schema
                    status=upgrade_closed_product_config_schema(
                        additive_runtime_selection or selection,receipt,additive_runtime_launch or approved_launch,
                        config_upgrade_action,catalog_successor=catalog_successor,runtime_successor=catalog_successor_is_runtime,
                    )
                except (OSError,RuntimeError,ValueError,TypeError,sqlite3.DatabaseError):
                    status="unconfirmed"
            _event(output,"config-schema-upgrade",request_id=config_upgrade_request_id,status=status)
        if copy_request_id is not None:
            status = "failed"
            if (copy_action is not None or selected_copy_action is not None) and close_proof_saved:
                try:
                    if selected_copy_action is not None:
                        from netconsole.backend.v2_product_closed_site_copy import copy_selected_closed_product_site
                        copy_selected_closed_product_site(additive_runtime_selection or selection,receipt,additive_runtime_launch or approved_launch,selected_copy_action,
                            catalog_successor=catalog_successor,runtime_successor=catalog_successor_is_runtime)
                    else:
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
        if mr_mesh_prompt is not None:
            mr_mesh_prompt.discard()
        if ac_mesh_prompt is not None:
            ac_mesh_prompt.discard()
        if runtime_terminal_requests is not None:
            runtime_terminal_requests.discard()
        if runtime_terminal is not None:
            runtime_terminal.request_shutdown()
        for owner in runtime_finite_owners.values():
            owner.request_shutdown()
        product_runtime_directory.close()
        native_writer.close()


@contextmanager
def _hold_split_publication_guard(operator, selection, receipt):
    """Check the original protected CONTROL inside the split DATA lease."""
    from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object
    from netconsole.backend.v2_product_static_publication import require_no_pending_publication
    from netconsole.storage.v2_catalog_operator_receipt import _RECEIPT, _protected_profile

    with ExitStack() as held:
        authority = held.enter_context(_protected_profile(operator))
        _pin_raw_object(authority, authority.canonical_root / "catalog-selection.json", held)
        if read_fixed_catalog_selection(operator) != selection:
            raise PermissionError("split Catalog selection changed")
        location = selection.location
        control = held.enter_context(_protected_profile(location.directory))
        if (control.volume_id, control.file_id) != (location.volume_id, location.file_id):
            raise PermissionError("split Catalog CONTROL identity changed")
        _pin_raw_object(control, control.canonical_root / _RECEIPT, held)
        if read_approved_catalog_receipt(
            location, expected_site_id=selection.site_id, expected_site_schema=receipt.site_schema,
        ) != receipt:
            raise PermissionError("split Catalog receipt changed")
        require_no_pending_publication(control.canonical_root)
        yield


def _serve_split_catalog(control, output, *, operator, selection, receipt, token, launch_id, bundled_renderer_root):
    from fastapi import FastAPI, HTTPException
    from starlette.responses import JSONResponse

    from netconsole.backend.v2_product_first_run import verify_first_run_completion
    from netconsole.core.v2_integer_identity import encode_id
    from netconsole.repositories.v2_persistent_catalog import TrustedV2CatalogEnrollment, open_pinned_catalog_scope
    from netconsole.backend.v2_persistent_catalog import DesktopSessionMiddleware, _install_catalog_ordinary_device_reads
    from netconsole.repositories.v2_integer_catalog import IntegerCatalog

    verify_first_run_completion(operator, receipt)
    enrollment = TrustedV2CatalogEnrollment(
        receipt.root, receipt.site_id, receipt.ready_marker_sha256,
        receipt.root_volume_id, receipt.root_file_id, receipt.static_snapshot_sha256,
        site_schema=receipt.site_schema,
    )
    with (
        open_pinned_catalog_scope(enrollment) as site,
        _hold_split_publication_guard(operator, selection, receipt),
        socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener,
    ):
        app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, redirect_slashes=False)
        @app.middleware("http")
        async def require_ordinary_scope(request, call_next):
            if request.url.path in {"/api/v2/integer/catalog/devices", "/api/v2/integer/catalog/device-archive/export"}:
                headers = {"Cache-Control": "no-store"}
                if getattr(request.state, "desktop_session_authenticated", False) is not True:
                    return JSONResponse({"detail": "desktop session required"}, status_code=401, headers=headers)
                launches = request.query_params.getlist("requested_launch_id")
                sites = request.query_params.getlist("site_id")
                if (launches and launches != [launch_id]) or (sites and sites != [str(site.site_id)]):
                    return JSONResponse({"detail": "ordinary device scope changed"}, status_code=409, headers=headers)
            return await call_next(request)

        app.add_middleware(DesktopSessionMiddleware, token=token)

        def ordinary_scope(site_id, response):
            headers = {"Cache-Control": "no-store"}
            response.headers.update(headers)
            if site_id != str(site.site_id) or not site.active():
                raise HTTPException(409, "ordinary device scope changed", headers=headers)
            return IntegerCatalog(site)

        _install_catalog_ordinary_device_reads(app, ordinary_scope,
                                               {"site_id": encode_id(site.site_id), "launch_id": launch_id})

        try:
            from netconsole.backend.v2_persistent_fit_ap_catalog import install_persistent_fit_ap_catalog_routes
        except ModuleNotFoundError as exc:
            # A standalone startup candidate has no C194 routes to expose.
            if exc.name != "netconsole.backend.v2_persistent_fit_ap_catalog":
                raise
        else:
            install_persistent_fit_ap_catalog_routes(app, site, launch_id)

        @app.get("/api/v2/integer/ready")
        def ready():
            return JSONResponse({"model": "netconsole-v2-integer", "schema_version": 1, "profile": _PROFILE,
                                 "status": "ready", "site_id": encode_id(site.site_id), "launch_id": launch_id,
                                 "site_schema": receipt.site_schema, "write_enabled": False, "metadata_edit_enabled": False},
                                headers={"Cache-Control": "no-store"})

        _mount_fixed_renderer(app, bundled_root=bundled_renderer_root)
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        server = uvicorn.Server(uvicorn.Config(app, log_config=None, access_log=False, proxy_headers=False))

        def stop():
            try:
                _read_control(control)
            except (OSError, ValueError):
                pass
            finally:
                server.should_exit = True

        _event(output, "listening", port=listener.getsockname()[1], site_id=str(site.site_id),
               site_choices=[str(site.site_id)], launch_id=launch_id, requested_launch_id=launch_id)
        Thread(target=stop, name="v2-split-catalog-owned-control", daemon=True).start()
        server.run(sockets=[listener])
        if not server.started:
            return 1
    _event(output, "closed")
    return 0


def main() -> int:
    if sys.platform != "win32" or len(sys.argv) != 1:
        _event(sys.stdout, "startup-blocked")
        return 1
    return serve_from_parent(sys.stdin, sys.stdout)


if __name__ == "__main__":
    raise SystemExit(main())
