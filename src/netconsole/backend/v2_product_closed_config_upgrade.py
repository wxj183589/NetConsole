"""Ordinary user-selected backup + once-only CONFIG_SNAPSHOT maintenance after clean native close."""
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, replace
from hashlib import sha256
import json
from pathlib import Path
from sqlite3 import DatabaseError
from threading import Event

from netconsole.application.rail_transit.v2_integer_persistent_collector_lease import ApprovedV2CollectorReservation
from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object
from netconsole.application.rail_transit.v2_stopped_site_copy import (
    TrustedNewSiteCopyDestination, _child_scope, _copy_site_from_held_plan,
)
from netconsole.backend import v2_product_native_launch as native_launch
from netconsole.backend.v2_product_stopped_site_copy import build_stopped_site_copy_source
from netconsole.repositories.v2_config_snapshot_schema import (
    AC_MESH_LINK_HISTORY_SCHEMA, ac_mesh_link_history_schema_upgrade_needed,
    _base_admission_sql, _digest, require_config_snapshot_schema, require_device_diagnostic_schema, require_mr_switch_history_schema,
    require_quick_ping_history_schema, require_channel_busy_schema, require_mr_mesh_current_schema,
    require_online_mr_session_schema, upgrade_stopped_config_schema, config_save_force_schema_upgrade_needed,
    online_mr_session_schema_upgrade_needed, require_config_save_force_schema,
    syslog_reporter_role_schema_upgrade_needed,
)
from netconsole.repositories.v2_integer_site_copy_read import (
    _MAX_MANIFEST_BYTES, _manifest_entries, _verify_copied_payload,
)
from netconsole.repositories.v2_integer_site_copy_source import (
    _GUARD, _pin_stopped_copy_source, _plan_with_held_source,
)
from netconsole.repositories.v2_persistent_catalog import (
    _ReadOnlySite, _MAX_MARKER, _ready_marker, _ADDITIVE_MARKER,
)
from netconsole.storage.v2_catalog_operator_receipt import (
    _hex, read_approved_catalog_receipt,
)
from netconsole.storage.v2_persistent_bootstrap import pin_selected_windows_directory

_PREFIX="product-config-schema-"


@dataclass(frozen=True, slots=True)
class SelectedConfigUpgrade:
    site_id:int
    launch_id:str
    receipt:object
    enrollment:object
    destination:TrustedNewSiteCopyDestination
    guard_file_id:str
    static_file_id:str
    dynamic_file_id:str
    tasks_file_id:str
    history_file_id:str
    capability:str="CONFIG_SNAPSHOT_SCHEMA_V1"

    @property
    def target(self):
        return str(self.destination.parent / self.destination.name)


def config_upgrade_needed(runtime, capability="CONFIG_SNAPSHOT_SCHEMA_V1") -> bool:
    if capability == AC_MESH_LINK_HISTORY_SCHEMA:
        with runtime.hold_site() as (site, _, __):
            return ac_mesh_link_history_schema_upgrade_needed(site)
    if capability == "VEHICLE_QUALITY_EXPORT_SCHEMA_V1":
        from netconsole.repositories.v2_product_export_tasks import vehicle_quality_export_schema_ready

        with runtime.hold_site() as (site, _, __):
            return not vehicle_quality_export_schema_ready(site)
    if capability == "SYSLOG_REPORTER_ROLE_SCHEMA_V1":
        with runtime.hold_site() as (site, _, __):
            return syslog_reporter_role_schema_upgrade_needed(site)
    if capability == "CONFIG_SAVE_FORCE_SCHEMA_V1":
        with runtime.hold_site() as (site, _, __):
            return config_save_force_schema_upgrade_needed(site)
    if capability == "MR_ONLINE_SESSION_SCHEMA_V1":
        with runtime.hold_site() as (site, _, __):
            return online_mr_session_schema_upgrade_needed(site)
    if capability not in {"CONFIG_SNAPSHOT_SCHEMA_V1","MR_SWITCH_HISTORY_SCHEMA_V1",
                          "QUICK_PING_HISTORY_SCHEMA_V1","MR_CHANNEL_BUSY_SCHEMA_V1",
                          "DEVICE_DIAGNOSTIC_SCHEMA_V1","MR_MESH_LINK_CURRENT_SCHEMA_V1"}:
        raise ValueError("unrecognized native maintenance capability")
    switch=capability=="MR_SWITCH_HISTORY_SCHEMA_V1"
    quick_ping=capability=="QUICK_PING_HISTORY_SCHEMA_V1"
    channel_busy=capability=="MR_CHANNEL_BUSY_SCHEMA_V1"
    device_diagnostic=capability=="DEVICE_DIAGNOSTIC_SCHEMA_V1"
    mr_mesh_current=capability=="MR_MESH_LINK_CURRENT_SCHEMA_V1"
    require_schema=(require_quick_ping_history_schema if quick_ping else
                    require_mr_switch_history_schema if switch else
                    require_channel_busy_schema if channel_busy else
                    require_device_diagnostic_schema if device_diagnostic else
                    require_mr_mesh_current_schema if mr_mesh_current else require_config_snapshot_schema)
    with runtime.hold_site() as (site,_,__):
        try:
            require_schema(site)
        except ValueError:
            from contextlib import closing
            from netconsole.repositories import v2_integer_foundation as f
            if mr_mesh_current:
                require_config_snapshot_schema(site)
                with site.transaction_guard(),ExitStack() as held:
                    with closing(site._open("history")) as history:
                        table=history.execute("SELECT sql FROM sqlite_schema WHERE type='table' AND name='mr_mesh_link_observations'").fetchone()
                        index=history.execute("SELECT sql FROM sqlite_schema WHERE type='index' AND name='mr_mesh_link_history_range'").fetchone()
                    with closing(site._open("dynamic")) as dynamic:
                        meta=dynamic.execute("SELECT site_id,domain,version FROM site_meta LIMIT 2").fetchall()
                        current=dynamic.execute("SELECT sql FROM sqlite_schema WHERE type='table' AND name='mr_mesh_link_current'").fetchone()
                        current_objects=dynamic.execute(
                            "SELECT type,name FROM sqlite_schema WHERE name='mr_mesh_link_current' OR tbl_name='mr_mesh_link_current'",
                        ).fetchall()
                    if meta!=[(site.site_id,"dynamic",f._SCHEMA_VERSION)]:
                        raise ValueError("prior MR Mesh-Link Dynamic identity unavailable")
                    if table is not None and " ".join(table[0].split())!=" ".join(f._MR_MESH_LINK_DDL.split()):
                        raise ValueError("prior MR Mesh-Link History schema differs")
                    if index is not None and " ".join(index[0].split())!=" ".join(f._MR_MESH_HISTORY_RANGE_DDL.split()):
                        raise ValueError("prior MR Mesh-Link History index differs")
                    if table is None and index is not None:
                        raise ValueError("partial MR Mesh-Link History schema")
                    if current is not None or current_objects:
                        raise ValueError("partial MR Mesh-Link Dynamic Current schema")
                return True
            if channel_busy:
                with site.transaction_guard(), closing(site._open("tasks")) as db:
                    row = db.execute("SELECT sql FROM sqlite_schema WHERE type='table' AND name='collection_admissions'").fetchone()
                prior_sql, retain_save_force = _base_admission_sql(None if row is None else " ".join(row[0].split()))
                contracts = {
                    "config": (f._COLLECTION_ADMISSION_DDL, f._COLLECTION_HISTORY_INDEX_DDL),
                    "mr-switch": (f._MR_SWITCH_HISTORY_ADMISSION_DDL, f._MR_SWITCH_HISTORY_INDEX_DDL),
                    "quick-ping": (f._QUICK_PING_ADMISSION_DDL, f._QUICK_PING_HISTORY_INDEX_DDL),
                    "mr-switch-quick-ping": (f._MR_SWITCH_QUICK_PING_ADMISSION_DDL, f._MR_SWITCH_QUICK_PING_HISTORY_INDEX_DDL),
                }
                prior_kind = next((kind for kind, pair in contracts.items()
                                   if prior_sql == " ".join(pair[0].split())), None)
                if prior_kind is None:
                    raise ValueError("prior Channel Busy collection schema unavailable")
                with site.transaction_guard(), closing(site._open("history")) as db:
                    f._verify_exact_table(db, "collection_history_index", retain_save_force(contracts[prior_kind][1]),
                                          "prior Channel Busy History scope")
                    f._verify_exact_table(db, "config_snapshot_facts", f._CONFIG_SNAPSHOT_FACTS_DDL,
                                          "prior Channel Busy configuration Facts")
                    if prior_kind in {"mr-switch", "mr-switch-quick-ping"}:
                        f._verify_exact_table(db, "mr_mesh_switch_history_facts", f._MR_SWITCH_HISTORY_FACTS_DDL,
                                              "prior Channel Busy MR switch-history Facts")
                    if db.execute("SELECT 1 FROM sqlite_schema WHERE name IN ('mr_channel_busy_facts','mr_channel_busy_history_range')").fetchone():
                        raise ValueError("partially upgraded Channel Busy schema")
                return True
            with site.transaction_guard():
                with closing(site._open("tasks")) as db:
                    prior=db.execute("SELECT sql FROM sqlite_schema WHERE name='collection_admissions'").fetchone()
                    prior_sql, retain_save_force = _base_admission_sql(None if prior is None else " ".join(prior[0].split()))
                    preconfig = prior_sql == " ".join(f._PRE_CONFIG_ADMISSION_DDL.split())
                if device_diagnostic:
                    if preconfig:
                        contracts={"preconfig":(f._PRE_CONFIG_ADMISSION_DDL,f._PRE_CONFIG_HISTORY_DDL)}
                    else:
                        contracts={f"variant-{index}":(admission, f._COLLECTION_HISTORY_VARIANTS[index])
                                   for index,admission in enumerate(f._COLLECTION_ADMISSION_VARIANTS)}
                        contracts.update({f"diagnostic-{index}":(admission,f._DEVICE_DIAGNOSTIC_HISTORY_VARIANTS[index])
                                          for index,admission in enumerate(f._DEVICE_DIAGNOSTIC_ADMISSION_VARIANTS)})
                    prior_kind=next((kind for kind,pair in contracts.items()
                                     if prior_sql==" ".join(pair[0].split())),None)
                    if prior_kind is None:
                        raise ValueError("prior device diagnostic collection schema unavailable")
                    admission_ddl,history_ddl=contracts[prior_kind]
                    for domain,table,ddl in (("tasks","collection_admissions",admission_ddl),
                                             ("history","collection_history_index",history_ddl)):
                        with closing(site._open(domain)) as db:
                            f._verify_exact_table(db,table,retain_save_force(ddl),"prior device diagnostic upgrade scope")
                    if not preconfig:
                        with closing(site._open("history")) as db:
                            f._verify_exact_table(db,"config_snapshot_facts",f._CONFIG_SNAPSHOT_FACTS_DDL,"configuration Facts")
                            index=next((index for index,ddl in enumerate(f._COLLECTION_ADMISSION_VARIANTS)
                                       if " ".join(ddl.split())==prior_sql),None)
                            if index is None:
                                index=next(index for index,ddl in enumerate(f._DEVICE_DIAGNOSTIC_ADMISSION_VARIANTS)
                                           if " ".join(ddl.split())==prior_sql)
                            if index in {2,3,5,7}:
                                f._verify_exact_table(db,"mr_mesh_switch_history_facts",f._MR_SWITCH_HISTORY_FACTS_DDL,"MR switch-history Facts")
                            if index in {1,3,6,7}:
                                f._verify_exact_table(db,"mr_channel_busy_facts",f._MR_CHANNEL_BUSY_FACTS_DDL,"Channel Busy Facts")
                    if not preconfig and prior_sql in {" ".join(ddl.split()) for ddl in f._DEVICE_DIAGNOSTIC_ADMISSION_VARIANTS}:
                        from contextlib import closing
                        projection_objects=[]
                        for domain,table,ddl in (("history","device_software_version_facts",f._DEVICE_SOFTWARE_VERSION_FACTS_DDL),
                                                 ("dynamic","device_software_version_current",f._DEVICE_SOFTWARE_VERSION_CURRENT_DDL)):
                            with closing(site._open(domain)) as db:
                                row=db.execute("SELECT sql FROM sqlite_schema WHERE type='table' AND name=?",(table,)).fetchone()
                            projection_objects.append(row)
                            if row is not None and row!=(ddl,):
                                raise ValueError("partial device software version projection schema")
                        if (projection_objects[0] is None) != (projection_objects[1] is None):
                            raise ValueError("Device Diagnostic projection schema mismatch")
                        with closing(site._open("dynamic")) as db:
                            heartbeat=db.execute("SELECT sql FROM sqlite_schema WHERE type='table' AND name='heartbeat_current'").fetchone()
                            optical=db.execute("SELECT sql FROM sqlite_schema WHERE type='table' AND name='fit_ap_optical_current'").fetchone()
                        if heartbeat is not None and " ".join(heartbeat[0].split()) != " ".join(f._HEARTBEAT_CURRENT_DDL.split()):
                            raise ValueError("Heartbeat Current projection schema mismatch")
                        if optical is not None and " ".join(optical[0].split()) not in {
                            " ".join(f._FIT_AP_OPTICAL_DDL.split()),
                            " ".join(f._FIT_AP_OPTICAL_CURRENT_V1_DDL.split()),
                        }:
                            raise ValueError("FIT-AP optical Current projection schema mismatch")
                    return True
                if not preconfig and not switch and not quick_ping:
                    raise ValueError("prior configuration schema unavailable")
                if quick_ping:
                    contracts={
                        "preconfig":(f._PRE_CONFIG_ADMISSION_DDL,f._PRE_CONFIG_HISTORY_DDL),
                        "config":(f._COLLECTION_ADMISSION_DDL,f._COLLECTION_HISTORY_INDEX_DDL),
                        "mr-switch":(f._MR_SWITCH_HISTORY_ADMISSION_DDL,f._MR_SWITCH_HISTORY_INDEX_DDL),
                    }
                    prior_kind=next((kind for kind,pair in contracts.items()
                                     if prior_sql==" ".join(pair[0].split())),None)
                    if prior_kind is None:
                        raise ValueError("prior Quick Ping collection schema unavailable")
                else:
                    prior_kind="preconfig" if preconfig else "config"
                    contracts={
                        "preconfig":(f._PRE_CONFIG_ADMISSION_DDL,f._PRE_CONFIG_HISTORY_DDL),
                        "config":(f._COLLECTION_ADMISSION_DDL,f._COLLECTION_HISTORY_INDEX_DDL),
                    }
                for domain,table,ddl in (
                    ("tasks","collection_admissions",contracts[prior_kind][0]),
                    ("history","collection_history_index",contracts[prior_kind][1]),
                ):
                    with closing(site._open(domain)) as db:
                        f._verify_exact_table(db,table,retain_save_force(ddl),"prior native upgrade scope")
                        if domain=="history":
                            if preconfig and db.execute("SELECT 1 FROM sqlite_schema WHERE name='config_snapshot_facts'").fetchone():
                                raise ValueError("partially upgraded configuration schema")
                            if not preconfig:
                                f._verify_exact_table(db,"config_snapshot_facts",f._CONFIG_SNAPSHOT_FACTS_DDL,"configuration Facts")
                            if prior_kind=="mr-switch":
                                f._verify_exact_table(db,"mr_mesh_switch_history_facts",f._MR_SWITCH_HISTORY_FACTS_DDL,"MR switch-history Facts")
                            if switch and db.execute("SELECT 1 FROM sqlite_schema WHERE name IN ('mr_mesh_switch_history_facts','mr_mesh_switch_history_range')").fetchone():
                                raise ValueError("partially upgraded MR switch-history schema")
            return True
    return False


def prepare_selected_config_upgrade(runtime, parent_path:str, *, capability="CONFIG_SNAPSHOT_SCHEMA_V1") -> SelectedConfigUpgrade:
    """Private Main-selected destination and explicit native capability. No mutation."""
    if type(parent_path) is not str or not 1<=len(parent_path)<=2048 or "\0" in parent_path:
        raise ValueError("invalid configuration backup location")
    runtime.require_current()
    if not config_upgrade_needed(runtime,capability):
        raise ValueError("configuration schema is already ready")
    receipt=runtime._receipt
    selection=runtime._selection
    parent=Path(parent_path)
    if not parent.is_absolute() or ".." in parent.parts or any(
        parent.is_relative_to(path) or path.is_relative_to(parent)
        for path in (receipt.root,selection.location.directory.parent)
    ):
        raise PermissionError("configuration backup must be outside DATA and CONTROL")
    with pin_selected_windows_directory(parent) as held:
        label=("config-save-force" if capability=="CONFIG_SAVE_FORCE_SCHEMA_V1" else
               "device-diagnostic" if capability=="DEVICE_DIAGNOSTIC_SCHEMA_V1" else
               "online-mr-session" if capability=="MR_ONLINE_SESSION_SCHEMA_V1" else
               "syslog-reporter-role" if capability=="SYSLOG_REPORTER_ROLE_SCHEMA_V1" else
               "vehicle-quality-export" if capability=="VEHICLE_QUALITY_EXPORT_SCHEMA_V1" else
               "ac-mesh-history" if capability==AC_MESH_LINK_HISTORY_SCHEMA else
               "mr-mesh-current" if capability=="MR_MESH_LINK_CURRENT_SCHEMA_V1" else
               "mr-switch-history" if capability=="MR_SWITCH_HISTORY_SCHEMA_V1" else
               "quick-ping-history" if capability=="QUICK_PING_HISTORY_SCHEMA_V1" else
               "channel-busy" if capability=="MR_CHANNEL_BUSY_SCHEMA_V1" else "config")
        name=f"NetConsole-V2-{label}-backup-{receipt.site_id}-{runtime.launch_id[:16]}"
        destination=TrustedNewSiteCopyDestination(held.canonical_root,name,held.volume_id,held.file_id)
        from netconsole.application.rail_transit.v2_integer_persistent_bootstrap import _require_absent
        _require_absent(destination.parent/destination.name)
    p=runtime.pins
    return SelectedConfigUpgrade(receipt.site_id,runtime.launch_id,receipt,runtime.enrollment,destination,p.reservation.guard_file_id,
                                 p.static_file_id,p.dynamic_file_id,p.tasks_file_id,p.history_file_id,capability)


def _persist(control,path,data,forbidden,limit):
    if not 1<=len(data)<=limit:
        raise ValueError("configuration maintenance proof exceeds bound")
    with ExitStack() as held:
        handle,identity=native_launch._create_file(control,path,held,forbidden)
        native_launch._write_marker_handle(handle,data)
    with ExitStack() as readers:
        handle,reopened=_pin_raw_object(control,path,readers)
        if identity!=reopened or control.api.read_snapshot(handle,control.api.snapshot_length(handle,limit))!=data:
            raise RuntimeError("configuration maintenance proof readback failed")
    forbidden.add(identity)


def _control_payload(control,path,held,limit):
    handle,identity=_pin_raw_object(control,path,held)
    raw=control.api.read_snapshot(handle,control.api.snapshot_length(handle,limit))
    value=json.loads(raw)
    if native_launch._canonical(value)!=raw or type(value) is not dict:
        raise PermissionError("configuration maintenance proof is invalid")
    return raw,value,identity


def _verify_pending_config_proofs(control,receipt,held):
    """Use already-authenticated CONTROL; never trust an unpinned marker."""
    for path in control.canonical_root.glob(_PREFIX+"*-pending.proof"):
        launch=path.name.removeprefix(_PREFIX).removesuffix("-pending.proof")
        if not _hex(launch,32):
            raise PermissionError("invalid configuration maintenance pending name")
        raw,pending,pending_id=_control_payload(control,path,held,8192)
        if (pending.get("kind"),pending.get("site_id"),pending.get("root_file_id"),pending.get("launch_id"))!=(
                "config-schema-pending",str(receipt.site_id),receipt.root_file_id,launch):
            raise PermissionError("configuration maintenance pending scope differs")
        result_path=control.canonical_root/f"{_PREFIX}{launch}-result.proof"
        _,result,result_id=_control_payload(control,result_path,held,8192)
        allowed={"kind":"config-schema-result","pending_sha256":sha256(raw).hexdigest(),"status":result.get("status")}
        if "current_backfill" in result:
            backfill=result["current_backfill"]
            if (type(backfill) is not dict or set(backfill)!={"verified","unavailable","bounded"}
                    or any(type(backfill[key]) is not int or backfill[key]<0 for key in ("verified","unavailable"))
                    or type(backfill["bounded"]) is not bool):
                raise PermissionError("configuration MR Mesh-Link backfill proof is invalid")
            allowed["current_backfill"]=backfill
        if (result_id==pending_id or result!=allowed or result.get("status") not in {"upgraded","rolled_back"}):
            raise PermissionError("configuration maintenance has not reached confirmed terminal state")


def ensure_no_unconfirmed_config_upgrade(selection,receipt):
    """No writable launch may resume over an unresolved native schema mutation."""
    from netconsole.storage import v2_catalog_operator_receipt as controls
    with controls._protected_profile(selection.location.directory) as control, ExitStack() as held:
        if (control.volume_id,control.file_id)!=(selection.location.volume_id,selection.location.file_id):
            raise PermissionError("configuration maintenance CONTROL changed")
        _verify_pending_config_proofs(control,receipt,held)


def upgrade_closed_product_config_schema(selection, original, launch_id, action, *, catalog_successor=None,
                                         runtime_successor=False):
    """Only the exact positively closed native child invokes this function.

    The user selects the backup parent; live preparation pins its identity.
    On close, the native existing guard remains write-reserved continuously
    through stopped copy, backup verification, atomic DDL and cold readback.
    """
    current=catalog_successor or original
    if type(action) is not SelectedConfigUpgrade or action.capability not in {"CONFIG_SNAPSHOT_SCHEMA_V1","CONFIG_SAVE_FORCE_SCHEMA_V1","MR_SWITCH_HISTORY_SCHEMA_V1",
                                                                               "QUICK_PING_HISTORY_SCHEMA_V1","MR_CHANNEL_BUSY_SCHEMA_V1",
                                                                               "DEVICE_DIAGNOSTIC_SCHEMA_V1","MR_MESH_LINK_CURRENT_SCHEMA_V1",
                                                                               "MR_ONLINE_SESSION_SCHEMA_V1","SYSLOG_REPORTER_ROLE_SCHEMA_V1",
                                                                               "VEHICLE_QUALITY_EXPORT_SCHEMA_V1",
                                                                               AC_MESH_LINK_HISTORY_SCHEMA} or (action.site_id,action.launch_id,action.receipt)!=(current.site_id,launch_id,current):
        raise PermissionError("configuration maintenance selection changed after confirmation")
    with native_launch._hold_launch_record(selection,original,**({"current_receipt":current} if selection.additive else {})) as (record,control), ExitStack() as readers:
        if record["launch_id"]!=launch_id or read_approved_catalog_receipt(selection.location,expected_site_id=current.site_id,
                expected_site_schema=current.site_schema,additive=selection.additive)!=current:
            raise PermissionError("configuration current closed launch differs")
        def pinned(path):
            handle,file_id=_pin_raw_object(control,path,readers)
            return control.api.read_snapshot(handle,control.api.snapshot_length(handle,native_launch._LIMIT)),file_id
        consumed,consumed_id=pinned(control.canonical_root/f"product-native-launch-{launch_id}-consumed.proof")
        closed,closed_id=pinned(control.canonical_root/f"product-native-launch-{launch_id}-closed.proof")
        expected=(native_launch._closed_bytes(original,launch_id,record,consumed) if catalog_successor is None else
                  native_launch._catalog_successor_closed_bytes(original,launch_id,record,consumed,current,runtime_successor=runtime_successor))
        if consumed_id==closed_id or consumed!=native_launch._consumed_bytes(original,launch_id,record) or closed!=expected:
            raise PermissionError("configuration maintenance requires actual persisted clean close")
        if catalog_successor is not None:
            native_launch._hold_catalog_successor(control,selection,current,readers,runtime_successor=runtime_successor)
        from netconsole.repositories.v2_persistent_catalog import TrustedV2CatalogEnrollment
        enrollment=TrustedV2CatalogEnrollment(current.root,current.site_id,current.ready_marker_sha256,
            current.root_volume_id,current.root_file_id,current.static_snapshot_sha256,current.primary_site_id,current.primary_ready_marker_sha256)
        approved_anchor=action.enrollment
        if type(approved_anchor) is not TrustedV2CatalogEnrollment or replace(approved_anchor,approved_primary_current_marker_sha256=None)!=enrollment:
            raise PermissionError("configuration prepared native root/primary anchor differs")
        reservation=ApprovedV2CollectorReservation(enrollment,action.guard_file_id)
        source=build_stopped_site_copy_source(current,reservation)
        enrollment=approved_anchor
        with _pin_stopped_copy_source(source) as root, ExitStack() as guard_held:
            guard,guard_id=_pin_raw_object(root,source.directory/_GUARD,guard_held,write=True)
            if guard_id!=action.guard_file_id or root.api.snapshot_length(guard,0)!=0:
                raise PermissionError("configuration stopped source guard changed")
            root_marker,_=_pin_raw_object(root,current.root/".netconsole-v2-persistent",guard_held)
            _ready_marker(enrollment,root.api.read_snapshot(root_marker,root.api.snapshot_length(root_marker,_MAX_MARKER)),
                          root.volume_id,current.root_file_id,primary=selection.additive)
            if selection.additive:
                marker,_=_pin_raw_object(root,source.directory/_ADDITIVE_MARKER,guard_held)
                _ready_marker(enrollment,root.api.read_snapshot(marker,root.api.snapshot_length(marker,_MAX_MARKER)),
                              root.volume_id,current.root_file_id)
            # Pin already verified Static identity and retain it across the
            # backup and schema mutation. SQLite History/Tasks remain read-
            # pinned only during copy; later exact writer pins deny replacement.
            _,static_id=_pin_raw_object(root,source.directory/"static.sqlite3",guard_held)
            if static_id!=action.static_file_id:
                raise PermissionError("configuration source Static identity changed")

            @contextmanager
            def prepare():
                with ExitStack() as copy_held:
                    yield from _plan_with_held_source(source,replace(root,held=copy_held))

            result=_copy_site_from_held_plan(source,action.destination,prepare,pin_destination=pin_selected_windows_directory)
            entries=_manifest_entries(json.loads(result.manifest)["entries"])
            if sha256(result.manifest).hexdigest()!=result.manifest_sha256:
                raise ValueError("configuration backup manifest differs")
            forbidden={control.file_id,current.root_file_id,root.file_id,guard_id,static_id,consumed_id,closed_id}
            # Manifest and location are durable independently of the source mutation.
            manifest_path=control.canonical_root/f"{_PREFIX}{launch_id}.manifest.json"
            _persist(control,manifest_path,result.manifest,forbidden,_MAX_MANIFEST_BYTES)
            with pin_selected_windows_directory(action.destination.parent) as parent, ExitStack() as copy_held, ExitStack() as writes:
                if (parent.volume_id,parent.file_id)!=(action.destination.approved_parent_volume_id,action.destination.approved_parent_file_id):
                    raise PermissionError("configuration backup parent identity changed")
                copied=_child_scope(parent,result.directory,copy_held)
                if (copied.volume_id,copied.file_id)!=(result.destination_volume_id,result.destination_file_id):
                    raise PermissionError("configuration backup identity changed")
                _verify_copied_payload(copied,entries,current.site_id)
                # Pinned verified backup is not the mutable source. The
                # native source guard has never been released since copying.
                for domain,file_id in (("dynamic",action.dynamic_file_id),("tasks",action.tasks_file_id),
                                       ("history",action.history_file_id)):
                    path=source.directory/(domain+".sqlite3")
                    handle,identity=root.api.open_checked(path,writes,directory=False,read_control=True,pinned_index=True)
                    root.acl.check(handle,protected=False)
                    if (f"{int(identity.volume):016x}",bytes(identity.file_id).hex())!=(root.volume_id,file_id):
                        raise PermissionError("configuration source SQLite identity changed")
                pending=native_launch._canonical({"kind":"config-schema-pending","site_id":str(current.site_id),
                    "root_file_id":current.root_file_id,"launch_id":launch_id,"backup":str(result.directory),
                    "backup_volume_id":result.destination_volume_id,"backup_file_id":result.destination_file_id,
                    "manifest_sha256":result.manifest_sha256,"capability":action.capability})
                pending_path=control.canonical_root/f"{_PREFIX}{launch_id}-pending.proof"
                _persist(control,pending_path,pending,forbidden,8192)
                closed_event = Event()
                writes.callback(closed_event.set)
                site=_ReadOnlySite(source.directory,current.site_id,closed_event)
                def recheck():
                    return (site.active() and root.api.snapshot_length(guard,0)==0 and
                        read_approved_catalog_receipt(selection.location,expected_site_id=current.site_id,
                            expected_site_schema=current.site_schema,additive=selection.additive)==current)
                status="upgraded"
                try:
                    if action.capability=="CONFIG_SAVE_FORCE_SCHEMA_V1":
                        upgrade_stopped_config_schema(site,backup_root=result.directory,recheck_stopped=recheck,capability=action.capability)
                        require_config_save_force_schema(site)
                    elif action.capability=="MR_SWITCH_HISTORY_SCHEMA_V1":
                        upgrade_stopped_config_schema(site,backup_root=result.directory,recheck_stopped=recheck,capability=action.capability)
                        require_mr_switch_history_schema(site)
                    elif action.capability=="QUICK_PING_HISTORY_SCHEMA_V1":
                        upgrade_stopped_config_schema(site,backup_root=result.directory,recheck_stopped=recheck,capability=action.capability)
                    elif action.capability=="MR_CHANNEL_BUSY_SCHEMA_V1":
                        upgrade_stopped_config_schema(site,backup_root=result.directory,recheck_stopped=recheck,capability=action.capability)
                        require_quick_ping_history_schema(site)
                    elif action.capability=="DEVICE_DIAGNOSTIC_SCHEMA_V1":
                        upgrade_stopped_config_schema(site,backup_root=result.directory,recheck_stopped=recheck,capability=action.capability)
                        require_device_diagnostic_schema(site)
                    elif action.capability=="MR_ONLINE_SESSION_SCHEMA_V1":
                        upgrade_stopped_config_schema(site,backup_root=result.directory,recheck_stopped=recheck,capability=action.capability)
                        require_online_mr_session_schema(site)
                    elif action.capability in {"SYSLOG_REPORTER_ROLE_SCHEMA_V1", AC_MESH_LINK_HISTORY_SCHEMA}:
                        upgrade_stopped_config_schema(site,backup_root=result.directory,recheck_stopped=recheck,capability=action.capability)
                    elif action.capability=="VEHICLE_QUALITY_EXPORT_SCHEMA_V1":
                        from netconsole.repositories.v2_product_export_tasks import upgrade_stopped_vehicle_quality_export_schema

                        upgrade_stopped_vehicle_quality_export_schema(site, backup_root=result.directory, recheck_stopped=recheck)
                    elif action.capability=="MR_MESH_LINK_CURRENT_SCHEMA_V1":
                        upgrade_stopped_config_schema(site,backup_root=result.directory,recheck_stopped=recheck,capability=action.capability)
                        require_mr_mesh_current_schema(site)
                        from netconsole.backend.v2_product_runtime_mr_history import _verified_command
                        from netconsole.repositories.v2_persistent_mr_mesh_link import (
                            backfill_mr_mesh_current_from_verified_command, read_mr_mesh_current_backfill_candidates,
                        )
                        candidates, bounded = read_mr_mesh_current_backfill_candidates(site)
                        verified = unavailable = 0
                        for item in candidates:
                            try:
                                command = _verified_command(site, root, item)
                                observations = tuple((
                                    row.get("peer_name"), row.get("peer_mac"), row.get("bssid"), row.get("interface"),
                                    row.get("reported_link_state"), row.get("rssi"), row.get("radio_mode"),
                                    row.get("reported_online_time"),
                                ) for row in command["observations"])
                                backfill_mr_mesh_current_from_verified_command(site, item, observations)
                                verified += 1
                            except (PermissionError, ValueError, TypeError, LookupError, OSError, RuntimeError, DatabaseError):
                                unavailable += 1
                        current_backfill={"verified":verified,"unavailable":unavailable,"bounded":bounded}
                    else:
                        upgrade_stopped_config_schema(site,backup_root=result.directory,recheck_stopped=recheck)
                        require_config_snapshot_schema(site)
                except BaseException:
                    # Confirm exact prior bytes before declaring a safe abort.
                    rollback_files=("history.sqlite3","dynamic.sqlite3") if action.capability=="MR_MESH_LINK_CURRENT_SCHEMA_V1" else ("tasks.sqlite3","history.sqlite3","dynamic.sqlite3") if action.capability=="DEVICE_DIAGNOSTIC_SCHEMA_V1" else ("tasks.sqlite3","history.sqlite3")
                    if action.capability in {"MR_ONLINE_SESSION_SCHEMA_V1", "VEHICLE_QUALITY_EXPORT_SCHEMA_V1"}:
                        rollback_files=("tasks.sqlite3",)
                    elif action.capability in {"SYSLOG_REPORTER_ROLE_SCHEMA_V1", AC_MESH_LINK_HISTORY_SCHEMA}:
                        rollback_files=("history.sqlite3",)
                    if not all(_digest(source.directory/name)==_digest(result.directory/name) for name in rollback_files):
                        raise
                    status="rolled_back"
                result_fields={"kind":"config-schema-result","pending_sha256":sha256(pending).hexdigest(),"status":status}
                if action.capability=="MR_MESH_LINK_CURRENT_SCHEMA_V1" and status=="upgraded":
                    result_fields["current_backfill"]=current_backfill
                proof=native_launch._canonical(result_fields)
                _persist(control,control.canonical_root/f"{_PREFIX}{launch_id}-result.proof",proof,forbidden,8192)
                return status
