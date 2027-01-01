"""Fixed Windows product first-run import, before any enrolled runtime exists.

Only a genuinely new operator profile plus a user-selected private local DATA
parent and complete V2 file are allowed. Two-step request/confirmation remains
on the private owned Main child pipe; no arbitrary root, ID or collector grant.
"""
from contextlib import ExitStack, contextmanager, closing
from hashlib import sha256
import json
import os
import sqlite3
from pathlib import Path
import sys
from secrets import token_hex

from netconsole.application.rail_transit.v2_integer_persistent_bootstrap import (
    IntegerPersistentBootstrapOperator,IntegerPersistentBootstrapPin,
)
from netconsole.application.rail_transit.v2_static_catalog_selected import _read_selected
from netconsole.backend.v2_product_site_create import _canonical, _prepare_product_import_snapshot, _write_verified
from netconsole.backend.v2_product_native_launch_prepare import stage_fixed_product_native_launch
from netconsole.core.v2_integer_identity import encode_id
from netconsole.core.v2_static_snapshot_validation import preflight_static_snapshot
from netconsole.storage.v2_persistent_bootstrap import _V2_MARKER,pin_selected_windows_directory,pin_persistent_windows_root
from netconsole.storage.v2_catalog_operator_receipt import _protected_profile,read_fixed_catalog_selection,read_approved_catalog_receipt
from netconsole.storage.v2_operator_evidence_profile import _create_native_directory
from netconsole.repositories.v2_integer_foundation import PersistentIntegerSite
from netconsole.backend.v2_persistent_catalog_writer import _static_snapshot


def _absent(path):
    try:
        path.lstat()
    except FileNotFoundError:
        return
    raise FileExistsError("existing or incomplete first-run path; do not overwrite")


def _create_catalog_runtime(authority):
    directory=authority.canonical_root/"catalog-runtime"
    try:
        _create_native_directory(directory,authority.acl._owner)
    except FileExistsError:
        # Another startup can create the same protected child first.
        pass
    with _protected_profile(directory) as runtime:
        if (runtime.canonical_root!=directory or runtime.volume_id!=authority.volume_id
                or runtime.file_id==authority.file_id):
            raise PermissionError("Catalog runtime directory identity differs")


def _line(control):
    value=control.readline(8193)
    if not value.endswith("\n") or len(value)>8192:
        raise ValueError("bounded first-run request required")
    return json.loads(value)


def _event(output,event,**values):
    output.write(json.dumps({"event":event,**values},ensure_ascii=False,separators=(",",":"))+"\n")
    output.flush()


@contextmanager
def first_import_preview(operator:Path,parent:Path,package:Path):
    if operator.name!="NetConsole-V2-Operator" or not operator.is_absolute():
        raise PermissionError("fixed Windows operator profile required")
    if not parent.is_absolute() or not package.is_absolute():
        raise ValueError("local first-run choices required")
    target=parent/"NetConsoleData-v2"
    if any(a.is_relative_to(b) or b.is_relative_to(a) for a,b in ((target,operator),(target,package.parent))):
        raise PermissionError("first DATA, operator and source package must be independent")
    _absent(operator); _absent(target)
    with pin_selected_windows_directory(operator.parent) as op_parent, pin_selected_windows_directory(parent) as data_parent:
        if (op_parent.canonical_root!=operator.parent or data_parent.canonical_root!=parent
            or op_parent.acl._owner!=data_parent.acl._owner):
            raise PermissionError("local first-run parents or owner changed")
        with _read_selected(package,operator=operator,data_root=target) as (selected,source):
            site_id = selected.preview.site_id
            snapshot = preflight_static_snapshot(source, expected_site_id=site_id)
            raw = _prepare_product_import_snapshot(source, snapshot) if snapshot.base_schema == 3 else source
            offer={"display_name":selected.preview.display_name,"site_id":encode_id(site_id),
                   "devices":selected.preview.devices,"organizations":selected.preview.organizations,
                   "source_snapshot_sha256":selected.preview.snapshot_sha256,
                   "installed_snapshot_sha256":sha256(raw).hexdigest(),"target":str(target)}
            # Keep the true selected file and parent pins throughout approval.
            yield offer, selected, raw, op_parent, data_parent, target


@contextmanager
def first_empty_preview(operator:Path,parent:Path,name:str, *, split_fit_ap=False):
    from netconsole.backend.v2_product_site_create import _snapshot
    if (operator.name!="NetConsole-V2-Operator" or not operator.is_absolute() or not parent.is_absolute()
        or type(name) is not str or name!=name.strip() or not 1<=len(name)<=255
        or any(ord(c)<32 or ord(c)==127 for c in name)):
        raise ValueError("explicit valid first site name and local parent required")
    target=parent/"NetConsoleData-v2"
    if target.is_relative_to(operator) or operator.is_relative_to(target):
        raise PermissionError("first DATA and operator must be independent")
    _absent(operator); _absent(target)
    with pin_selected_windows_directory(operator.parent) as op_parent, pin_selected_windows_directory(parent) as data_parent:
        if (op_parent.canonical_root!=operator.parent or data_parent.canonical_root!=parent
            or op_parent.acl._owner!=data_parent.acl._owner):
            raise PermissionError("local first-run parents or owner changed")
        if split_fit_ap:
            from netconsole.repositories import v2_integer_foundation as foundation
            from netconsole.repositories.v2_fit_ap_static_schema import split_fit_ap_static_schema

            with closing(sqlite3.connect(":memory:")) as db, db:
                db.execute("PRAGMA foreign_keys=ON")
                db.executescript(split_fit_ap_static_schema(foundation._STORES["static"]))
                db.execute("INSERT INTO organizations(org_id,kind,name) VALUES (1,'line',?)", (name,))
                db.execute("INSERT INTO site_profile VALUES (1,?,1)", (name,))
                raw = foundation._split_static_bytes(db, 1)
        else:
            raw=_snapshot(1,name)
        digest=sha256(raw).hexdigest()
        offer={"display_name":name,"site_id":1,"devices":0,"organizations":1,
               "source_snapshot_sha256":None,"installed_snapshot_sha256":digest,"target":str(target)}
        yield offer,None,raw,op_parent,data_parent,target


def _construct_first(operator,offer,raw,op_parent,data_parent,target, *, split_fit_ap=False):
    _absent(operator); _absent(target)
    _create_native_directory(operator,op_parent.acl._owner)
    with _protected_profile(operator) as authority:
        if authority.canonical_root!=operator or authority.volume_id!=op_parent.volume_id or authority.file_id==op_parent.file_id:
            raise PermissionError("first operator native identity differs")
        scope={"kind":"netconsole-v2-first-run-pending","schema":1,**offer,"state":"PENDING"}
        pending=operator/"first-run-pending.json"
        forbidden={authority.file_id,op_parent.file_id}
        pending_id=_write_verified(authority,pending,_canonical(scope),forbidden)
        _create_native_directory(target,data_parent.acl._owner)
        with pin_persistent_windows_root(target) as root:
            if root.canonical_root!=target or root.volume_id!=data_parent.volume_id or root.file_id==data_parent.file_id:
                raise PermissionError("first DATA native identity differs")
            site_id=int(offer["site_id"]); digest=sha256(raw).hexdigest()
            pin = IntegerPersistentBootstrapPin(root.volume_id, root.file_id, encode_id(site_id), digest)
            if split_fit_ap:
                result = IntegerPersistentBootstrapOperator(target, pin, raw, split_fit_ap=True).construct()
            else:
                result = IntegerPersistentBootstrapOperator(target, pin, raw).construct()
                if sha256(_static_snapshot(PersistentIntegerSite(target,site_id))).hexdigest()!=digest:
                    raise PermissionError("first persisted Static readback differs")
        folder=operator/"catalog-control"
        _create_native_directory(folder,authority.acl._owner)
        with _protected_profile(folder) as control:
            if control.canonical_root!=folder or control.volume_id!=authority.volume_id or control.file_id in forbidden:
                raise PermissionError("first CONTROL identity differs")
            receipt=_canonical({"kind":"netconsole-v2-catalog-enrollment","schema":1,"site_id":encode_id(site_id),
                "state":"READY","root":str(target),"site_schema":result.site_schema,
                "root_volume_id":result.root_volume_id,"root_file_id":result.root_file_id,
                "static_snapshot_sha256":digest,"ready_marker_sha256":result.ready_marker_sha256})
            _write_verified(control,folder/"catalog-enrollment.json",receipt,forbidden|{control.file_id,result.root_file_id})
            selection_value={"kind":"netconsole-v2-catalog-selection","schema":1,"site_id":encode_id(site_id),
                "volume_id":control.volume_id,"file_id":control.file_id}
        _write_verified(authority,operator/"catalog-selection.json",_canonical(selection_value),forbidden)
        selection=read_fixed_catalog_selection(operator)
        approved=read_approved_catalog_receipt(selection.location,expected_site_id=site_id,expected_site_schema=result.site_schema)
        if approved.ready_marker_sha256!=result.ready_marker_sha256 or approved.static_snapshot_sha256!=digest:
            raise PermissionError("first enrollment readback differs")
        _write_verified(authority,operator/"site-create-highwater.json",_canonical({
            "kind":"netconsole-v2-site-create-highwater","schema":1,
            "root_volume_id":result.root_volume_id,"root_file_id":result.root_file_id,
            "last_site_id":encode_id(site_id)}),forbidden)
        _create_catalog_runtime(authority)
        # The user explicitly confirmed creating and opening this first new
        # product. Only the ordinary single native launch ticket is staged.
        if not split_fit_ap:
            stage_fixed_product_native_launch(operator,review=lambda *_:None,confirm=lambda:True)
        _write_verified(authority,pending,_canonical({**scope,"state":"COMMITTED"}),forbidden,
                        existing=(pending_id,_canonical(scope)))


@contextmanager
def _verified_first_run_completion(operator,receipt):
    from netconsole.backend.v2_product_site_create import _read_optional
    pending_path=operator/"first-run-pending.json"
    try: pending_path.lstat()
    except FileNotFoundError:
        from netconsole.repositories.v2_fit_ap_static_schema import FIT_AP_SPLIT_SITE_VERSION

        if getattr(receipt, "site_schema", None) == FIT_AP_SPLIT_SITE_VERSION:
            raise PermissionError("split Catalog first-run completion evidence is missing") from None
        yield None  # Existing pre-first-run enrollments.
        return
    with _protected_profile(operator) as authority:
        pending=_read_optional(authority,pending_path)
        if pending is None:
            raise PermissionError("first-run completion evidence changed")
        value=json.loads(pending[1])
        keys={"kind","schema","state","display_name","site_id","devices","organizations",
              "source_snapshot_sha256","installed_snapshot_sha256","target"}
        if (type(value) is not dict or set(value)!=keys or value["kind"]!="netconsole-v2-first-run-pending"
            or type(value["schema"]) is not int or value["schema"]!=1 or value["state"]!="COMMITTED"
            or value["target"]!=str(receipt.root) or int(value["site_id"])!=receipt.site_id
            or value["source_snapshot_sha256"] is None and (receipt.site_id!=1 or value["devices"]!=0 or value["organizations"]!=1)
            or _canonical(value)!=pending[1]):
            raise PermissionError("first-run completion was not confirmed; preserve existing evidence")
        yield authority


def verify_first_run_completion(operator,receipt):
    """An independently present incomplete first run never admits normal product."""
    with _verified_first_run_completion(operator,receipt):
        pass


def provision_committed_first_run_runtime(operator,receipt) -> bool:
    """Supply a missing Chromium profile and report confirmed first-run authority."""
    from netconsole.backend.v2_product_site_create import _read_optional
    with _verified_first_run_completion(operator,receipt) as authority:
        if authority is None:
            return False
        try:
            (operator/"catalog-runtime").lstat()
        except FileNotFoundError:
            with pin_persistent_windows_root(receipt.root) as root:
                if (root.canonical_root!=receipt.root
                        or (root.volume_id,root.file_id)!=(receipt.root_volume_id,receipt.root_file_id)):
                    raise PermissionError("Catalog runtime recovery requires the enrolled DATA root identity")
                ready=_read_optional(root,receipt.root/_V2_MARKER)
                if ready is None or sha256(ready[1]).hexdigest()!=receipt.ready_marker_sha256:
                    raise PermissionError("Catalog runtime recovery requires the enrolled READY DATA root")
                _create_catalog_runtime(authority)
        return True


def serve_first_run(control,output,*,operator):
    try:
        request=_line(control)
        if type(request) is not dict:
            raise ValueError("exact first-run preview request required")
        command=request.get("command")
        split_fit_ap = command == "preview-first-empty-fit-ap-split"
        if command=="preview-first-import" and set(request)=={"command","data_parent","package"} and all(type(request[k]) is str for k in ("data_parent","package")):
            context=first_import_preview(operator,Path(request["data_parent"]),Path(request["package"]))
        elif (split_fit_ap or command=="preview-first-empty") and set(request)=={"command","data_parent","display_name"} and all(type(request[k]) is str for k in ("data_parent","display_name")):
            context=first_empty_preview(operator,Path(request["data_parent"]),request["display_name"], split_fit_ap=split_fit_ap)
        else:
            raise ValueError("exact mutually exclusive first-run preview required")
        with context as (offer,selected,raw,op_parent,data_parent,target):
            preview=token_hex(16)
            _event(output,"preview",preview_id=preview,preview=offer)
            follow=_line(control)
            if follow=={"command":"cancel-first-import","preview_id":preview}:
                _event(output,"cancelled")
                return 0
            if follow!={"command":"confirm-first-import","preview_id":preview}:
                raise PermissionError("one-use first import confirmation required")
            _construct_first(operator,offer,raw,op_parent,data_parent,target,split_fit_ap=split_fit_ap)
        _event(output,"created")
        return 0
    except (OSError,RuntimeError,ValueError,TypeError,KeyError):
        _event(output,"failed")
        return 1


def main(*,packaged=False):
    modes=(None,"","desktop-packaged") if packaged else (None,"","desktop-development")
    if (sys.platform!="win32" or sys.stdin is None or sys.stdout is None or
        os.environ.get("NETCONSOLE_RUNTIME_MODE") not in modes or
        os.environ.get("NETCONSOLE_STORAGE_MODE")=="isolated_test" or os.environ.get("NETCONSOLE_DEV_REAL_DATA")=="1" or
        os.environ.get("NETCONSOLE_ALLOW_PRODUCTION_WRITE") not in (None,"","0")):
        return 1
    if packaged:
        from netconsole.backend.v2_persistent_product_child import _packaged_renderer_root
        try: _packaged_renderer_root()
        except (OSError,ValueError,RuntimeError): return 1
    from netconsole.backend.v2_product_quick_ping_prepare import _windows_operator_directory
    try: operator=_windows_operator_directory()
    except (OSError,ValueError,RuntimeError): return 1
    return serve_first_run(sys.stdin,sys.stdout,operator=operator)


if __name__=="__main__":
    raise SystemExit(main())
