"""One-use ordinary Static file choices from the trusted Electron Main owner.

The active enrolled session, native file chooser and explicit confirmation
supply the operation authority. No external per-action grant or Raw/History
capability is created. Native DATA and CONTROL enrollment remain independent.
"""
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path

from netconsole.application.rail_transit.v2_integer_persistent_bootstrap import (
    IntegerPersistentAddSiteOperator, IntegerPersistentAddSitePin, IntegerPersistentBootstrapOperator,
    IntegerPersistentBootstrapPin,
)
from netconsole.application.rail_transit.v2_static_catalog_import import (
    StaticCatalogImportPreview, _snapshot_preview, validate_static_snapshot_filename,
)
from netconsole.application.rail_transit.v2_static_catalog_publish import (
    StaticExportPublicationUnconfirmed, publish_static_catalog_export,
)
from netconsole.core.v2_integer_identity import decode_id, encode_id
from netconsole.core.v2_static_snapshot_validation import MAX_SNAPSHOT_BYTES, preflight_static_snapshot
from netconsole.storage.v2_persistent_bootstrap import pin_selected_windows_directory


@contextmanager
def _selected_parent(path: Path, *, operator: Path, data_root: Path):
    if not isinstance(path, Path) or not path.is_absolute() or ".." in path.parts:
        raise ValueError("Static file requires a fully qualified local path")
    filename = validate_static_snapshot_filename(path.name)
    with pin_selected_windows_directory(path.parent) as parent:
        if any(parent.canonical_root.is_relative_to(root) or root.is_relative_to(parent.canonical_root)
               for root in (operator, data_root)):
            raise ValueError("Static selected file overlaps CONTROL or DATA")
        if parent.canonical_root / filename != path:
            raise ValueError("Static selected path is not canonical")
        yield parent, filename


def export_selected_static(path: Path, *, operator: Path, data_root: Path, site_id: int, capture,
                           expected_digest: str, verify_current):
    published = False
    try:
        with _selected_parent(path, operator=operator, data_root=data_root) as (parent, filename):
            raw=capture()
            # A syntactically valid same-site snapshot is not proof of the
            # enrolled revision. Verify the actual bytes and re-read the protected
            # owner after capture, before creating any stage or output file.
            if (sha256(raw).hexdigest()!=expected_digest or not verify_current()):
                raise PermissionError("selected Static export revision is no longer independently confirmed")
            publish_static_catalog_export(parent, filename, raw, site_id=site_id)
            published = True
    except (OSError, ValueError, RuntimeError, TypeError) as exc:
        if published:
            raise StaticExportPublicationUnconfirmed("published Static export parent release not confirmed") from exc
        raise


@dataclass(frozen=True, slots=True)
class SelectedStaticImport:
    path: Path
    directory_volume_id: str
    directory_file_id: str
    file_id: str
    preview: StaticCatalogImportPreview


@contextmanager
def _read_selected(path: Path, *, operator: Path, data_root: Path):
    IntegerPersistentBootstrapOperator._reject_test_promotion()
    with _selected_parent(path, operator=operator, data_root=data_root) as (parent, filename), ExitStack() as files:
        handle, identity = parent.api.open_checked(
            parent.canonical_root / filename, files, directory=False, read_control=True, snapshot_reader=True,
        )
        parent.acl.check(handle, protected=False)
        if f"{int(identity.volume):016x}" != parent.volume_id:
            raise ValueError("Static selected file crossed native volume")
        raw = parent.api.read_snapshot(handle, parent.api.snapshot_length(handle, MAX_SNAPSHOT_BYTES))
        try:
            body = json.loads(raw)
            candidate = decode_id(body["site_id"])
        except (KeyError, TypeError, ValueError, RecursionError):
            raise ValueError("selected file is not a V2 Static snapshot") from None
        snapshot = preflight_static_snapshot(raw, expected_site_id=candidate)
        if not snapshot.records.get("site_profile"):
            raise ValueError("Static import requires complete V2 site profile")
        selection = SelectedStaticImport(
            path, parent.volume_id, parent.file_id, bytes(identity.file_id).hex(),
            _snapshot_preview(raw, snapshot, filename),
        )
        yield selection, raw


def preview_selected_static(path: Path, *, operator: Path, primary) -> SelectedStaticImport:
    if primary.primary_site_id is not None:
        raise PermissionError("only an enrolled primary may add a distinct site")
    with _read_selected(path, operator=operator, data_root=primary.root) as (selected, _):
        if selected.preview.site_id == primary.site_id or (primary.root / str(selected.preview.site_id)).exists():
            raise FileExistsError("Static import target exists")
        return selected


def apply_selected_static(selected: SelectedStaticImport, *, operator: Path, primary, runtime=None, import_product_site=None):
    """Reopen the same native file identity, reverify digest, create new site only."""
    if type(selected) is not SelectedStaticImport or primary.primary_site_id is not None:
        raise PermissionError("only an enrolled primary may add a distinct site")
    with _read_selected(selected.path, operator=operator, data_root=primary.root) as (confirmed, raw):
        if confirmed != selected or sha256(raw).hexdigest() != selected.preview.snapshot_sha256:
            raise ValueError("Static selected snapshot changed after review")
        if runtime is not None:
            if not callable(import_product_site):
                raise PermissionError("selected Static product owner is not installed")
            if runtime.static_receipt != primary or runtime._selection.location.directory.parent != operator:
                raise PermissionError("selected Static import runtime enrollment changed")
            return import_product_site(runtime,raw=raw,site_id=selected.preview.site_id)
        plan = IntegerPersistentAddSitePin(
            IntegerPersistentBootstrapPin(primary.root_volume_id, primary.root_file_id,
                                          encode_id(primary.site_id), primary.static_snapshot_sha256),
            IntegerPersistentBootstrapPin(primary.root_volume_id, primary.root_file_id,
                                          encode_id(selected.preview.site_id), selected.preview.snapshot_sha256),
            primary.ready_marker_sha256,
        )
        return IntegerPersistentAddSiteOperator(primary.root, plan, raw).construct()


class StaticUpgradeAlreadyCurrent(ValueError):
    """The selected package target is exactly the enrolled current Static."""


@dataclass(frozen=True,slots=True)
class SelectedStaticUpgrade:
    path: Path
    directory_volume_id: str
    directory_file_id: str
    file_id: str
    package_sha256: str
    site_id: int
    base_snapshot_sha256: str
    target_snapshot_sha256: str
    counts: tuple[tuple[str,int],...]
    review: tuple[tuple[str,str,str],...] = ()
    new_site_label: str | None = None
    replaces_fit_ap: bool = False


@contextmanager
def _read_selected_upgrade(path,*,operator,runtime,capture):
    from netconsole.application.rail_transit.v2_static_catalog_upgrade import (
        FIT_AP_CONTROLLER_REASSIGNMENTS,MAX_UPGRADE_BYTES,read_static_upgrade,compare_static_upgrade,static_upgrade_counts,
    )
    with _selected_parent(path,operator=operator,data_root=runtime.enrollment.root) as (parent,filename),ExitStack() as held:
        handle,identity=parent.api.open_checked(parent.canonical_root/filename,held,directory=False,read_control=True,snapshot_reader=True)
        parent.acl.check(handle,protected=False)
        if f"{int(identity.volume):016x}"!=parent.volume_id:
            raise PermissionError("selected upgrade crossed native volume")
        raw=parent.api.read_snapshot(handle,parent.api.snapshot_length(handle,MAX_UPGRADE_BYTES))
        site_id=runtime.enrollment.site_id
        base_digest,target_digest,target=read_static_upgrade(raw,site_id=site_id)
        base=capture()
        current_digest=sha256(base).hexdigest()
        enrolled_digest=runtime.static_receipt.static_snapshot_sha256
        if base_digest!=target_digest and current_digest==target_digest==enrolled_digest and base==target:
            # No upgrade is needed; do not issue a preview or a write grant.
            # Exact contents do not establish which earlier file was applied.
            raise StaticUpgradeAlreadyCurrent("selected upgrade target is already current")
        if current_digest!=base_digest or enrolled_digest!=base_digest:
            raise ValueError("selected upgrade base does not match the current exact enrolled Static")
        from netconsole.core.v2_static_snapshot_validation import (
            AC_UNATTENDED_SNAPSHOT_SCHEMA, DEDICATED_UNATTENDED_SNAPSHOT_SCHEMA, SWITCH_UNATTENDED_SNAPSHOT_SCHEMA,
            MR_RADIO_UNATTENDED_SNAPSHOT_SCHEMA,
        )
        from netconsole.core.v2_unattended_plan_contract import DEDICATED_PLAN_TABLE, MR_RADIO_PLAN_TABLE
        previous,following,delta=compare_static_upgrade(base,target,site_id=site_id,
            allow_existing=json.loads(raw)["schema"] in (2,9,12,AC_UNATTENDED_SNAPSHOT_SCHEMA,
                                                        SWITCH_UNATTENDED_SNAPSHOT_SCHEMA,DEDICATED_UNATTENDED_SNAPSHOT_SCHEMA,
                                                        MR_RADIO_UNATTENDED_SNAPSHOT_SCHEMA))
        old_orgs={row["org_id"]:row for row in previous.records["organizations"]}
        old_devices={row["device_id"]:row for row in previous.records["devices"]}
        old_archives={row["device_id"]:row for row in previous.records.get("device_metadata",())}
        current_devices={row["device_id"]:row for row in following.records["devices"]}
        current_orgs={row["org_id"]:row for row in following.records["organizations"]}
        segments={row["segment_id"]:row for row in following.records.get("rail_segments",())}
        review=[]
        def plan_summary(snapshot,devices):
            options=snapshot.records.get("unattended_plan_options",())
            if not options:
                return "未设置方案"
            opt=options[0]
            targets=snapshot.records["unattended_plan_targets"]
            ac_targets = snapshot.records.get("unattended_plan_ac_targets", ())
            switch_targets = snapshot.records.get("unattended_plan_switch_targets", ())
            dedicated_targets = snapshot.records.get(DEDICATED_PLAN_TABLE, ())
            addresses={row["address_id"]:row for row in snapshot.records["management_addresses"]}
            counts={operation:sum(row["operation"]==operation for row in targets) for operation in ("QUICK_PING","HEARTBEAT")}
            summary=(f"Quick Ping {counts['QUICK_PING']}，Heartbeat {counts['HEARTBEAT']}，Syslog {'开' if opt['syslog_enabled'] else '关'}，"
                     + (f"周期 {opt['period_seconds']} 秒" if opt['period_seconds'] is not None else "不重复"))
            if switch_targets:
                summary += f"；交换机采集 {len(switch_targets)} 项"
                for row in switch_targets[:2]:
                    operation = "LLDP" if row["operation"] == "SWITCH_LLDP" else "端口库存"
                    summary += f"；{operation} {devices[row['device_id']]['name'][:24]} {row['role']} {row['address']}"
            for row in targets[:2]:
                target=devices[row["device_id"]]
                address=addresses[row["address_id"]]
                summary+=f"；{row['operation']} {target['name'][:24]} {address['role']} {address['address']}"
            if len(targets)>2:
                summary+=f"；另 {len(targets)-2} 个已核验目标"
            if ac_targets:
                summary += f"；AC 资源 {len(ac_targets)} 个"
                for row in ac_targets[:2]:
                    summary += f"；{devices[row['device_id']]['name'][:24]} {row['role']} {row['address']}"
            if dedicated_targets:
                source = "轨旁 FIT-AP 光衰" if dedicated_targets[0]["operation"] == "FIT_AP_OPTICAL" else "AC Mesh-Link"
                summary += f"；{source} {len(dedicated_targets)} 个"
                for row in dedicated_targets[:2]:
                    summary += f"；{devices[row['device_id']]['name'][:24]} {row['role']} {row['address']}"
            for row in snapshot.records.get(MR_RADIO_PLAN_TABLE, ()):
                summary += f"；MR 射频 {row['radio']} {devices[row['device_id']]['name'][:24]} {row['role']} {row['address']}"
            return summary if len(summary)<=255 else summary[:254]+"…"
        for key in ("device_replacements",FIT_AP_CONTROLLER_REASSIGNMENTS,"unattended_plan_changes","site_renames","fit_ap_ac_confirmations","fit_ap_segment_confirmations","device_metadata_confirmations","device_metadata_updates","organization_renames","device_renames","device_retirements","organization_retirements"):
            for after in delta.get(key,()):
                if len(review)>=8:break
                if key == "device_replacements":
                    item = (key, str(after["old_device_id"]), str(after["new_device_id"]))
                elif key == FIT_AP_CONTROLLER_REASSIGNMENTS:
                    ap = old_devices[after["fit_ap_id"]]["name"]
                    previous_ac = old_devices[after["previous_ac_id"]]["name"]
                    item = (key, f"{ap[:120]} / {previous_ac[:120]}", current_devices[after["ac_id"]]["name"])
                elif key=="unattended_plan_changes":
                    item=(key,plan_summary(previous,old_devices),plan_summary(following,current_devices))
                elif key=="site_renames":
                    item=(key,previous.records["site_profile"][0]["display_name"],after["display_name"])
                elif key=="fit_ap_ac_confirmations":
                    item=(key,old_devices[after["fit_ap_id"]]["name"],current_devices[after["ac_id"]]["name"])
                elif key=="fit_ap_segment_confirmations":
                    segment=segments[after["segment_id"]]
                    label=(current_orgs[segment["from_org_id"]]["name"]+" → "+current_orgs[segment["to_org_id"]]["name"]+" "+segment["direction"])
                    item=(key,old_devices[after["fit_ap_id"]]["name"],label[:254]+("…" if len(label)>254 else ""))
                elif key.startswith("device_metadata_"):
                    existing=old_archives.get(after["device_id"],{})
                    def sample(value):
                        if value is None:return "未填写"
                        return value[:26]+("…" if len(value)>26 else "")
                    changes=[f"{label}: {sample(existing.get(field))} → {sample(after[field])}"
                        for field,label in (("vendor","厂商"),("model","型号"),("serial","序列号"))
                        if existing.get(field)!=after[field]]
                    item=(key,old_devices[after["device_id"]]["name"],"；".join(changes) or "重新确认已有字段")
                else:
                    before=old_orgs[after["org_id"]] if key.startswith("organization") else old_devices[after["device_id"]]
                    item=(key,before["name"],after.get("name",before["name"]))
                if len(json.dumps([*review,item],ensure_ascii=False))<=3000:
                    review.append(item)
        preview=SelectedStaticUpgrade(path,parent.volume_id,parent.file_id,bytes(identity.file_id).hex(),
            sha256(raw).hexdigest(),site_id,base_digest,target_digest,tuple(sorted(static_upgrade_counts(delta).items())),
            tuple(review),delta["site_renames"][0]["display_name"] if delta.get("site_renames") else None,
            replaces_fit_ap=bool(delta.get("fit_ap_mac_periods")))
        yield preview,raw


def preview_selected_upgrade(path,*,operator,runtime,capture):
    with _read_selected_upgrade(path,operator=operator,runtime=runtime,capture=capture) as (preview,_):
        return preview


def apply_selected_upgrade(preview,*,operator,runtime,capture,site_label_guard=None,fit_ap_reassignment_guard=None):
    from netconsole.application.rail_transit.v2_static_catalog_upgrade import FIT_AP_CONTROLLER_REASSIGNMENTS, apply_static_upgrade
    from netconsole.core.v2_unattended_plan_contract import DEDICATED_PLAN_TABLE, MR_RADIO_PLAN_TABLE
    if type(preview) is not SelectedStaticUpgrade:
        raise PermissionError("exact confirmed Static upgrade preview required")
    with _read_selected_upgrade(preview.path,operator=operator,runtime=runtime,capture=capture) as (confirmed,raw):
        if confirmed!=preview:
            raise PermissionError("selected upgrade file or base changed after confirmation")
        plan_changed = any(key == "unattended_plan_changes" for key, _ in preview.counts)
        reassigns_fit_ap = any(key == FIT_AP_CONTROLLER_REASSIGNMENTS for key, _ in preview.counts)
        records = json.loads(raw)["target"]["records"]
        with ExitStack() as held:
            if reassigns_fit_ap and fit_ap_reassignment_guard is not None:
                held.enter_context(fit_ap_reassignment_guard())
            session = held.enter_context(runtime.metadata_writer().open(runtime=runtime))
            return session.mutate(lambda site, **options:apply_static_upgrade(site,raw,expected_base=preview.base_snapshot_sha256,
                site_label_guard=site_label_guard, **options),managed_transfer=True,
                unattended_plan=plan_changed,
                fit_ap_controller_history=reassigns_fit_ap or preview.replaces_fit_ap,
                fit_ap_mac_periods=preview.replaces_fit_ap,
                device_metadata=preview.replaces_fit_ap,
                fit_ap_discovery_replacement=preview.replaces_fit_ap,
                **({"unattended_ac_plan": True} if plan_changed and "unattended_plan_ac_targets" in records else {}),
                **({"unattended_switch_plan": True} if plan_changed and "unattended_plan_switch_targets" in records else {}),
                **({"unattended_dedicated_plan": True} if plan_changed and DEDICATED_PLAN_TABLE in records else {}),
                **({"unattended_radio_plan": True} if plan_changed and MR_RADIO_PLAN_TABLE in records else {}),
                device_replacement=not preview.replaces_fit_ap and any(key == "device_replacements" for key, _ in preview.counts))


def export_selected_upgrade(base_path,path,*,operator,runtime,capture):
    from netconsole.application.rail_transit.v2_static_catalog_upgrade import create_static_upgrade,read_static_upgrade
    from netconsole.application.rail_transit.v2_static_catalog_publish import _publish_approved_export_bytes,verify_published_static_export
    if path==base_path:
        raise FileExistsError("upgrade output cannot overwrite its base")
    published = False
    try:
        with _read_selected(base_path,operator=operator,data_root=runtime.enrollment.root) as (selected,base):
            if selected.preview.site_id!=runtime.enrollment.site_id:
                raise ValueError("upgrade base belongs to a different site")
            target=capture()
            if sha256(target).hexdigest()!=runtime.static_receipt.static_snapshot_sha256:
                raise PermissionError("upgrade target is not current enrolled Static")
            raw=create_static_upgrade(base,target,site_id=runtime.enrollment.site_id)
            read_static_upgrade(raw,site_id=runtime.enrollment.site_id)
            with _selected_parent(path,operator=operator,data_root=runtime.enrollment.root) as (folder,filename):
                _publish_approved_export_bytes(folder,filename,raw,site_id=runtime.enrollment.site_id)
                verify_published_static_export(folder,filename,raw)
                published = True
    except (OSError, ValueError, RuntimeError, TypeError) as exc:
        if published:
            raise StaticExportPublicationUnconfirmed("published Static upgrade selection release not confirmed") from exc
        raise
