"""Ordinary enrolled primary adds one independently protected empty integer site.

No input path, caller-chosen ID, collection grant or replacement of an existing
site. The held primary runtime collector guard serializes legitimate creation.
Unknown or incomplete namespace/pending evidence remains a fail-closed blocker.
"""
from contextlib import ExitStack, contextmanager
from hashlib import sha256
import json
import re
import sqlite3

from netconsole.application.rail_transit.v2_integer_persistent_bootstrap import (
    IntegerPersistentAddSiteOperator, IntegerPersistentAddSitePin,
    IntegerPersistentBootstrapPin, _write_marker_handle,
)
from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object
from netconsole.application.rail_transit.v2_persistent_syslog_raw_run import _create_file
from netconsole.backend.v2_product_primary_anchor import primary_dependent_ids, validate_primary_dependents
from netconsole.core.v2_integer_identity import decode_id, encode_id, require_id
from netconsole.core.v2_static_snapshot_validation import preflight_static_snapshot
from netconsole.storage.v2_catalog_operator_receipt import (
    TrustedCatalogReceiptLocation, _protected_profile, read_approved_catalog_receipt,
    read_fixed_catalog_roster,
)
from netconsole.storage.v2_operator_evidence_profile import _create_native_directory

_LIMIT=16*1024


class ProductSiteImportUnconfirmed(RuntimeError):
    """The selected import may have changed protected site data or evidence."""


@contextmanager
def _confirm_site_import_publication():
    try:
        yield
    except (OSError, ValueError, RuntimeError, TypeError, sqlite3.DatabaseError) as exc:
        raise ProductSiteImportUnconfirmed("selected Static import publication not confirmed") from exc


def _canonical(value):
    return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode()


def _snapshot(site_id,name):
    records={key:[] for key in ("organizations","devices","management_addresses","ports","fit_ap_ac",
                                "rail_segments","fit_ap_segments","site_profile","vehicles","syslog_settings",
                                "vehicle_device_address_assignments")}
    records["organizations"]=[{"org_id":1,"name":name,"kind":"line","parent_org_id":None}]
    records["site_profile"]=[{"site_id":encode_id(site_id),"display_name":name,"line_org_id":1}]
    records["syslog_settings"]=[{"site_id":encode_id(site_id),"bind_address":"0.0.0.0","port":514,
                                 "tcp_enabled":True,"udp_enabled":True}]
    raw=_canonical({"kind":"netconsole-v2-static-snapshot","schema":9,"site_id":encode_id(site_id),"records":records})
    preflight_static_snapshot(raw,expected_site_id=site_id)
    return raw


def _write_verified(owner,path,data,forbidden,*,existing=None):
    with ExitStack() as stack:
        if existing is None:
            handle,identity=_create_file(owner,path,stack,forbidden|{owner.file_id})
        else:
            handle,identity=_pin_raw_object(owner,path,stack,write=True)
            if identity in forbidden or identity!=existing[0] or owner.api.read_snapshot(handle,owner.api.snapshot_length(handle,_LIMIT))!=existing[1]:
                raise PermissionError("site creation authority changed")
        _write_marker_handle(handle,data)
        owner.api.rewind(handle)
        if owner.api.read_snapshot(handle,owner.api.snapshot_length(handle,_LIMIT))!=data:
            raise PermissionError("site creation protected publication unconfirmed")
    with ExitStack() as stack:
        handle,read_id=_pin_raw_object(owner,path,stack)
        if read_id!=identity or owner.api.read_snapshot(handle,owner.api.snapshot_length(handle,_LIMIT))!=data:
            raise PermissionError("site creation exact protected readback differs")
    return identity


def _read_optional(owner,path):
    with ExitStack() as stack:
        try:
            handle,identity=_pin_raw_object(owner,path,stack)
        except FileNotFoundError:
            return None
        return identity,owner.api.read_snapshot(handle,owner.api.snapshot_length(handle,_LIMIT))


def _replace_roster_file(staging,target):
    """Same-directory NTFS atomic replace with Windows write-through."""
    import ctypes
    import os
    if os.name!="nt":
        raise PermissionError("native roster atomic replacement requires Windows")
    from ctypes import wintypes
    kernel=ctypes.WinDLL("kernel32",use_last_error=True)
    move=kernel.MoveFileExW
    move.argtypes=(wintypes.LPCWSTR,wintypes.LPCWSTR,wintypes.DWORD)
    move.restype=wintypes.BOOL
    if not move(str(staging),str(target),0x1|0x8):
        raise ctypes.WinError(ctypes.get_last_error())


def _publish_roster(authority,path,value,forbidden,prior,site_id):
    if prior is None:
        return _write_verified(authority,path,value,forbidden)
    staging=path.with_name(f"site-create-roster-{site_id}.part")
    stage_id=_write_verified(authority,staging,value,forbidden|{prior[0]})
    # Preserve the old roster until a complete new image has been verified.
    # Release native no-delete pins only for the final atomic replace, under
    # the exclusive primary guard. Recovery never retries over uncertain state.
    if _read_optional(authority,path)!=prior or _read_optional(authority,staging)!=(stage_id,value):
        raise PermissionError("site roster changed before atomic publication")
    _replace_roster_file(staging,path)
    if _read_optional(authority,path)!=(stage_id,value):
        raise PermissionError("site roster atomic readback unconfirmed")
    return stage_id


def _recover_pending_site_creations(authority, primary, operator):
    """Complete only an exact site publication interrupted after roster replace.

    A pending marker is never treated as an import grant. Recovery requires the
    already-created additive DATA/CONTROL/READY objects and an exact roster image
    before it writes the final COMMITTED marker.
    """
    from netconsole.repositories.v2_integer_foundation import PersistentIntegerSite
    from netconsole.repositories.v2_persistent_catalog import _no_live_journals
    from netconsole.backend.v2_persistent_catalog_writer import _static_snapshot
    roster_path = operator / "catalog-site-roster.json"
    pending_entries = [
        (entry, re.fullmatch(r"site-create-pending-([1-9][0-9]{0,18})\.json", entry.name))
        for entry in sorted(operator.iterdir(), key=lambda item: item.name)
    ]
    pending_entries = [(entry, match) for entry, match in pending_entries if match is not None]
    if not pending_entries:
        return
    prior = _read_optional(authority, roster_path)
    if prior is None:
        raise PermissionError("pending site creation requires the protected Catalog roster")
    current = read_fixed_catalog_roster(operator, primary.site_id)
    for entry, match in pending_entries:
        pending_id, pending = _read_optional(authority, entry) or (None, None)
        if pending_id is None or pending is None:
            raise PermissionError("pending site creation evidence disappeared")
        value = json.loads(pending)
        if (type(value) is dict and value.get("kind") == "netconsole-v2-site-create-pending"
                and value.get("schema") == 1 and value.get("state") == "COMMITTED"):
            continue
        if (type(value) is not dict or value.get("kind") != "netconsole-v2-site-create-pending"
                or value.get("schema") != 1 or value.get("state") != "PENDING"
                or decode_id(value.get("site_id")) != require_id(int(match[1]))
                or value.get("root_volume_id") != primary.root_volume_id
                or value.get("root_file_id") != primary.root_file_id
                or not re.fullmatch(r"[0-9a-f]{64}", str(value.get("static_snapshot_sha256")))
                or not re.fullmatch(r"[0-9a-f]{64}", str(value.get("primary_ready_marker_sha256")))
                or _canonical(value) != pending):
            raise PermissionError("pending site creation evidence is invalid")
        site_id = require_id(int(match[1]))
        folder = operator / f"catalog-control-{site_id}"
        with _protected_profile(folder) as control:
            location = TrustedCatalogReceiptLocation(folder, control.volume_id, control.file_id)
            receipt = read_approved_catalog_receipt(
                location, expected_site_id=site_id, expected_site_schema=3, additive=True,
            )
            if (receipt.root != primary.root or receipt.root_volume_id != primary.root_volume_id
                    or receipt.root_file_id != primary.root_file_id
                    or receipt.primary_site_id != primary.site_id
                    or receipt.static_snapshot_sha256 != value["static_snapshot_sha256"]
                    or receipt.primary_ready_marker_sha256 != value["primary_ready_marker_sha256"]):
                raise PermissionError("pending site creation receipt differs")
        site_dir = primary.root / str(site_id)
        if not site_dir.is_dir() or site_dir.is_symlink():
            raise PermissionError("pending site creation DATA directory is missing")
        for domain in ("static", "dynamic", "tasks", "history"):
            path = site_dir / f"{domain}.sqlite3"
            if not path.is_file() or path.is_symlink():
                raise PermissionError("pending site creation database set is incomplete")
            _no_live_journals(path)
        if sha256(_static_snapshot(PersistentIntegerSite(primary.root, site_id))).hexdigest() != value["static_snapshot_sha256"]:
            raise PermissionError("pending site creation Static digest differs")
        ready = site_dir / ".netconsole-v2-site-ready"
        if not ready.is_file() or sha256(ready.read_bytes()).hexdigest() != receipt.ready_marker_sha256:
            raise PermissionError("pending site creation READY marker differs")
        expected = dict(current)
        existing = expected.get(site_id)
        if existing is not None and existing != location:
            raise PermissionError("pending site creation roster identity conflicts")
        expected[site_id] = location
        roster_value = {"kind":"netconsole-v2-catalog-site-roster","schema":1,
                        "primary_site_id":encode_id(primary.site_id),
                        "sites":[{"site_id":encode_id(key),"volume_id":loc.volume_id,"file_id":loc.file_id}
                                 for key,loc in sorted(expected.items())]}
        roster_bytes = _canonical(roster_value)
        part = operator / f"site-create-roster-{site_id}.part"
        part_read = _read_optional(authority, part)
        if current.get(site_id) != location:
            if part_read is not None:
                if part_read[1] != roster_bytes:
                    raise PermissionError("pending site creation roster staging differs")
                _replace_roster_file(part, roster_path)
            else:
                _publish_roster(authority, roster_path, roster_bytes,
                                {authority.file_id, primary.root_file_id, location.file_id}, prior, site_id)
            if read_fixed_catalog_roster(operator, primary.site_id) != expected:
                raise PermissionError("pending site creation roster recovery readback differs")
        committed = _canonical({**value, "state": "COMMITTED"})
        _write_verified(authority, entry, committed,
                        {authority.file_id, primary.root_file_id, location.file_id},
                        existing=(pending_id, pending))
        current = expected
        prior = _read_optional(authority, roster_path)


@contextmanager
def hold_other_site_labels(runtime,name):
    """Hold other registered native READY/Static pins while changing a label."""
    from netconsole.backend import v2_persistent_catalog_writer as writer
    from netconsole.storage.v2_catalog_operator_receipt import read_fixed_catalog_selection,read_fixed_catalog_roster,read_approved_catalog_receipt
    from netconsole.repositories.v2_integer_foundation import PersistentIntegerSite
    from netconsole.repositories.v2_persistent_catalog import _MAX_MARKER,_no_live_journals,_rollback_header
    from netconsole.repositories.v2_integer_catalog import IntegerCatalog
    selected=runtime.static_receipt
    primary_id=selected.primary_site_id or selected.site_id
    operator=runtime._selection.location.directory.parent
    ids=primary_dependent_ids(selected.root,primary_id)
    if not ids:
        if selected.site_id!=primary_id:
            raise PermissionError("selected secondary namespace missing")
        yield {}
        return
    roster=read_fixed_catalog_roster(operator,primary_id)
    if set(roster)!=set(ids) or selected.site_id!=primary_id and roster.get(selected.site_id)!=runtime._selection.location:
        raise PermissionError("site label roster changed")
    labels={}
    with writer.pin_persistent_windows_root(selected.root) as root,ExitStack() as held:
        if (root.volume_id,root.file_id)!=(selected.root_volume_id,selected.root_file_id):
            raise PermissionError("site label root changed")
        for site_id in sorted({primary_id,*ids}-{selected.site_id}):
            if site_id==primary_id:
                primary=read_fixed_catalog_selection(operator)
                if primary.additive or primary.site_id!=primary_id:
                    raise PermissionError("site label primary selection changed")
                location=primary.location
            else:
                location=roster[site_id]
            receipt=read_approved_catalog_receipt(location,expected_site_id=site_id,expected_site_schema=selected.site_schema,
                                                   additive=site_id!=primary_id)
            if (receipt.root,receipt.root_volume_id,receipt.root_file_id,receipt.primary_site_id)!=(
                selected.root,root.volume_id,root.file_id,None if site_id==primary_id else primary_id):
                raise PermissionError("site label sibling receipt mismatch")
            directory=selected.root/str(site_id)
            _pin_raw_object(root,directory,held,directory=True)
            marker_path=selected.root/".netconsole-v2-persistent" if site_id==primary_id else directory/".netconsole-v2-site-ready"
            marker,_=_pin_raw_object(root,marker_path,held)
            if sha256(root.api.read_snapshot(marker,root.api.snapshot_length(marker,_MAX_MARKER))).hexdigest()!=receipt.ready_marker_sha256:
                raise PermissionError("site label sibling READY changed")
            ready,_=_pin_raw_object(root,directory/"ready",held)
            if root.api.snapshot_length(ready,0)!=0:
                raise PermissionError("site label sibling not ready")
            static_path=directory/"static.sqlite3"
            native_static,_=_pin_raw_object(root,static_path,held)
            _no_live_journals(static_path)
            _rollback_header(next(root.api.snapshot_chunks(native_static,root.api.snapshot_length(native_static,1<<50)),b""))
            site=PersistentIntegerSite(selected.root,site_id)
            if sha256(writer._static_snapshot(site)).hexdigest()!=receipt.static_snapshot_sha256:
                raise PermissionError("site label sibling logical Static changed")
            profile=IntegerCatalog(site).get_site_profile()
            if profile is None:
                raise PermissionError("registered site profile missing")
            if profile.display_name==name:
                raise ValueError("a site with this name already exists")
            labels[str(site_id)]=profile.display_name
        yield labels


def verified_product_site_labels(runtime):
    """Only authoritative current/registered native labels, not path matching."""
    from netconsole.repositories.v2_integer_catalog import IntegerCatalog
    from netconsole.repositories.v2_integer_foundation import PersistentIntegerSite
    from netconsole.backend.v2_persistent_catalog_writer import _static_snapshot
    with runtime.hold_site() as (site,_,__),site.transaction_guard():
        selected=runtime.static_receipt
        if sha256(_static_snapshot(PersistentIntegerSite(selected.root,selected.site_id))).hexdigest()!=selected.static_snapshot_sha256:
            raise PermissionError("current site label does not match native receipt")
        profile=IntegerCatalog(site).get_site_profile()
        if profile is None:
            raise PermissionError("registered current site profile missing")
        labels={str(site.site_id):profile.display_name}
    try:
        with hold_other_site_labels(runtime,None) as siblings:
            labels.update(siblings)
    except (OSError,ValueError,RuntimeError):
        # An uncertain sibling does not stop the current product or tell a
        # user that a guessed folder name is authoritative.
        pass
    return {key:value for key,value in labels.items() if isinstance(value,str) and value.strip() and len(value)<=255
            and all(ord(c)>=32 and ord(c)!=127 for c in value)}


def rename_product_site(runtime,site,*,name,expected_name):
    if (type(name) is not str or type(expected_name) is not str or name!=name.strip() or
            not 1<=len(name)<=255 or any(ord(c)<32 or ord(c)==127 for c in name)):
        raise ValueError("valid confirmed site display name required")
    if site.site_id!=runtime.static_receipt.site_id or site.root!=runtime.static_receipt.root:
        raise PermissionError("current site label identity changed")
    with hold_other_site_labels(runtime,name):
        return site.rename_site_profile(name,expected_name=expected_name)

def create_empty_product_site(runtime,name):
    return _create_product_site(runtime,name)


def _prepare_product_import_snapshot(raw, snapshot):
    # Existing formal construction always initializes Syslog listener
    # settings. For a legal schema-3 package, bind the installed digest to
    # the explicitly materialized default config, not to absent source rows.
    if "syslog_settings" not in snapshot.records:
        body=json.loads(raw)
        if snapshot.base_schema != 3:
            raise ValueError("new site import requires complete supported Static profile")
        body["schema" if snapshot.schema == 3 else "base_schema"] = 4
        body["records"]["syslog_settings"]=[{"site_id":encode_id(snapshot.site_id),"bind_address":"0.0.0.0",
            "port":514,"tcp_enabled":True,"udp_enabled":True}]
        raw=_canonical(body)
        preflight_static_snapshot(raw, expected_site_id=snapshot.site_id)
    return raw


def import_new_product_site(runtime, *, raw, site_id):
    site_id=require_id(site_id)
    snapshot=preflight_static_snapshot(raw,expected_site_id=site_id)
    profiles=snapshot.records.get("site_profile")
    if not profiles:
        raise ValueError("new site import requires complete Static profile")
    original_digest=sha256(raw).hexdigest()
    raw = _prepare_product_import_snapshot(raw, snapshot)
    return _create_product_site(runtime,profiles[0]["display_name"],incoming=(site_id,raw,original_digest))


def _create_product_site(runtime,name,*,incoming=None):
    from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission
    if (type(runtime) is not ProductRuntimeAdmission or type(name) is not str or
        name!=name.strip() or not 1<=len(name)<=255 or any(ord(c)<32 or ord(c)==127 for c in name)):
        raise ValueError("valid explicitly confirmed V2 site name required")
    selection,primary=runtime._selection,runtime.static_receipt
    if selection.additive or primary.primary_site_id is not None:
        raise PermissionError("new sites are created from the enrolled primary")
    operator=selection.location.directory.parent
    if operator.name!="NetConsole-V2-Operator":
        raise PermissionError("fixed protected operator required")
    with runtime.hold_site(exclusive=True) as (_recovery_site,_root,_held), _protected_profile(operator) as authority:
        _recover_pending_site_creations(authority, primary, operator)
    with (ExitStack() as publication, runtime.hold_site(exclusive=True) as (_site,_root,_held),
          _protected_profile(operator) as authority, hold_other_site_labels(runtime,name)):
        from contextlib import closing
        with closing(_site._open("static")) as db:
            if db.execute("SELECT display_name FROM site_profile").fetchone()==(name,):
                raise ValueError("a site with this name already exists")
        ids=validate_primary_dependents(selection,primary)
        if len(ids)>=8:
            raise ValueError("protected site roster limit reached")
        roster_path=operator/"catalog-site-roster.json"
        prior_roster=_read_optional(authority,roster_path)
        roster=(read_fixed_catalog_roster(operator,primary.site_id) if prior_roster else {})
        if set(roster)!=set(ids):
            raise PermissionError("site namespace and roster differ")
        # Existing retained CONTROL directories, retired sites and all ID
        # reservations count; partial/unknown paths are preserved, not adopted.
        reserved={primary.site_id,*ids}
        for entry in operator.iterdir():
            match=re.fullmatch(r"catalog-control-([1-9][0-9]{0,18})",entry.name)
            if match:
                key=require_id(int(match[1])); reserved.add(key)
                if key not in roster:
                    raise PermissionError("unregistered site CONTROL requires independent recovery")
            if entry.name.startswith("site-create-pending-"):
                match=re.fullmatch(r"site-create-pending-([1-9][0-9]{0,18})\.json",entry.name)
                if match is None:
                    raise PermissionError("unknown site creation evidence")
                key=require_id(int(match[1])); reserved.add(key)
                evidence=_read_optional(authority,entry)
                value=None if evidence is None else json.loads(evidence[1])
                if (type(value) is not dict or set(value) not in ({"kind","schema","root_volume_id","root_file_id","site_id","display_name","static_snapshot_sha256","primary_ready_marker_sha256","state"},{"kind","schema","root_volume_id","root_file_id","site_id","display_name","static_snapshot_sha256","primary_ready_marker_sha256","state","source_snapshot_sha256"})
                    or value["kind"]!="netconsole-v2-site-create-pending" or type(value["schema"]) is not int or value["schema"]!=1
                    or type(value["display_name"]) is not str or not re.fullmatch(r"[0-9a-f]{64}",str(value["static_snapshot_sha256"]))
                    or not re.fullmatch(r"[0-9a-f]{64}",str(value["primary_ready_marker_sha256"]))
                    or "source_snapshot_sha256" in value and not re.fullmatch(r"[0-9a-f]{64}",str(value["source_snapshot_sha256"]))
                    or value.get("state")!="COMMITTED" or key not in roster
                    or decode_id(value.get("site_id"))!=key or value.get("root_volume_id")!=primary.root_volume_id
                    or value.get("root_file_id")!=primary.root_file_id or _canonical(value)!=evidence[1]):
                    raise PermissionError("previous site creation requires independent recovery")
                if value.get("display_name")==name:
                    raise ValueError("a site with this name was already created")
        high_path=operator/"site-create-highwater.json"
        prior_high=_read_optional(authority,high_path)
        if prior_high:
            value=json.loads(prior_high[1])
            if (type(value) is not dict or set(value)!={"kind","schema","root_volume_id","root_file_id","last_site_id"}
                or value["kind"]!="netconsole-v2-site-create-highwater" or type(value["schema"]) is not int or value["schema"]!=1
                or value["root_volume_id"]!=primary.root_volume_id or value["root_file_id"]!=primary.root_file_id
                or _canonical(value)!=prior_high[1]):
                raise PermissionError("site allocation highwater identity differs")
            reserved.add(decode_id(value["last_site_id"]))
        if incoming is None:
            site_id=require_id(max(reserved)+1)
            raw=_snapshot(site_id,name)
        else:
            site_id,raw,source_digest=incoming
            if site_id in reserved or site_id <= max(reserved):
                raise FileExistsError("incoming site identity conflicts with existing or reserved allocation; no overwrite")
            preflight_static_snapshot(raw,expected_site_id=site_id)

        scope={"root_volume_id":primary.root_volume_id,"root_file_id":primary.root_file_id}
        forbidden={authority.file_id,primary.root_file_id,selection.location.file_id}
        # Persist monotonic allocation before DATA or CONTROL creation, then
        # keep a per-site intent until the exact roster and receipt read back.
        # Treat failure from the first protected write through owner release as
        # uncertain for imports. Keep preflight conflicts and the create API unchanged.
        if incoming is not None:
            publication.enter_context(_confirm_site_import_publication())
        _write_verified(authority,high_path,_canonical({"kind":"netconsole-v2-site-create-highwater",
            "schema":1,**scope,"last_site_id":encode_id(site_id)}),forbidden,existing=prior_high)
        pending=operator/f"site-create-pending-{site_id}.json"
        intent=_canonical({"kind":"netconsole-v2-site-create-pending","schema":1,**scope,
            "site_id":encode_id(site_id),"display_name":name,"static_snapshot_sha256":sha256(raw).hexdigest(),
            "primary_ready_marker_sha256":primary.ready_marker_sha256,"state":"PENDING",
            **({"source_snapshot_sha256":source_digest} if incoming is not None else {})})
        pending_id=_write_verified(authority,pending,intent,forbidden)
        if primary_dependent_ids(primary.root,primary.site_id)!=ids or runtime.static_receipt!=primary:
            raise PermissionError("primary namespace changed during site creation")
        digest=sha256(raw).hexdigest()
        plan=IntegerPersistentAddSitePin(
            IntegerPersistentBootstrapPin(primary.root_volume_id,primary.root_file_id,encode_id(primary.site_id),primary.static_snapshot_sha256),
            IntegerPersistentBootstrapPin(primary.root_volume_id,primary.root_file_id,encode_id(site_id),digest),
            primary.ready_marker_sha256)
        result=IntegerPersistentAddSiteOperator(primary.root,plan,raw).construct()
        folder=operator/f"catalog-control-{site_id}"
        _create_native_directory(folder,authority.acl._owner)
        with _protected_profile(folder) as control:
            if control.canonical_root!=folder or control.volume_id!=authority.volume_id or control.file_id in forbidden:
                raise PermissionError("new site CONTROL identity unconfirmed")
            location=TrustedCatalogReceiptLocation(folder,control.volume_id,control.file_id)
            receipt=_canonical({"kind":"netconsole-v2-catalog-enrollment","schema":2,
                "site_id":encode_id(site_id),"state":"READY","root":str(primary.root),
                "site_schema":result.site_schema,**scope,"static_snapshot_sha256":digest,
                "ready_marker_sha256":result.ready_marker_sha256,
                "primary_site_id":encode_id(primary.site_id),"primary_ready_marker_sha256":primary.ready_marker_sha256})
            _write_verified(control,folder/"catalog-enrollment.json",receipt,forbidden|{control.file_id})
            enrolled=read_approved_catalog_receipt(location,expected_site_id=site_id,expected_site_schema=result.site_schema,additive=True)
            if enrolled.ready_marker_sha256!=result.ready_marker_sha256:
                raise PermissionError("new site receipt differs")
        roster[site_id]=location
        value={"kind":"netconsole-v2-catalog-site-roster","schema":1,"primary_site_id":encode_id(primary.site_id),
               "sites":[{"site_id":encode_id(key),"volume_id":loc.volume_id,"file_id":loc.file_id} for key,loc in sorted(roster.items())]}
        _publish_roster(authority,roster_path,_canonical(value),forbidden,prior_roster,site_id)
        if validate_primary_dependents(selection,primary)!=frozenset(roster):
            raise PermissionError("created site roster verification failed")
        if _read_optional(authority,pending)!=(pending_id,intent):
            raise PermissionError("site creation pending intent changed")
        _write_verified(authority,pending,_canonical({**json.loads(intent),"state":"COMMITTED"}),forbidden,existing=(pending_id,intent))
        return site_id
