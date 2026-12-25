"""Previewed native integer device table creation; never overwrite an identity."""
import csv,json
from contextlib import closing
from hashlib import sha256
from io import StringIO
from ipaddress import ip_address
from netconsole.core.v2_integer_identity import require_id,encode_id
from netconsole.repositories.v2_integer_foundation import _name,_management_address,_validate_managed_device_target
from netconsole.repositories.v2_persistent_device_batch import _validate_destination,_id,BatchScopeChanged
_HEADER=["名称","类型","主地址","备用地址"]
_KIND={"交换机":"switch","AC":"ac","无线控制器":"ac","FIT-AP":"fit_ap","MR":"mr","其他":"other","switch":"switch","ac":"ac","fit_ap":"fit_ap","mr":"mr","other":"other"}
class DeviceImportRejected(ValueError):
    def __init__(self,errors):
        super().__init__("device import preview or input invalid");self.errors=errors
def parse_import_scope(payload,*,commit=False):
    if type(payload) is not dict or set(payload)!=({"text","destination","preview_digest"} if commit else {"text","destination"}):raise ValueError("explicit table and destination required")
    text=payload["text"];d=payload["destination"];digest=payload.get("preview_digest")
    if type(text) is not str or len(text.encode("utf-8"))>65536:raise ValueError("device table exceeds 64 KiB")
    if d is not None:
        if type(d) is not dict or set(d)!={"org_id","name","kind","parent_org_id"} or type(d["name"]) is not str or not 1<=len(d["name"])<=255 or d["kind"] not in ("line","station","depot","parking_yard","other"):raise ValueError("exact destination organization required")
        d=(_id(d["org_id"]),d["name"],d["kind"],_id(d["parent_org_id"],True))
    if commit and (type(digest) is not str or len(digest)!=64 or any(c not in "0123456789abcdef" for c in digest)):raise ValueError("exact preview digest required")
    return text,d,digest
def _destination_path(db, org):
    path = []
    seen = set()
    while org is not None:
        if org in seen:
            raise BatchScopeChanged("destination organization hierarchy changed")
        seen.add(org)
        row = db.execute(
            "SELECT org_id,name,kind,parent_org_id FROM organizations WHERE org_id=?", (org,),
        ).fetchone()
        if row is None:
            raise BatchScopeChanged("destination organization hierarchy changed")
        path.append(row)
        org = row[3]
    return path

def _preview(db,text,d):
    org=_validate_destination(db,d);rows=[];errors=[];seen=set();count=0
    reader=csv.reader(StringIO(text.lstrip("\ufeff")),delimiter="\t",strict=True)
    try:
        if next(reader,None)!=_HEADER:return [],[{"line":1,"message":"表头必须为名称、类型、主地址、备用地址（Tab分隔）"}],None
        for cells in reader:
            line=reader.line_num
            if not cells or all(not c.strip() for c in cells):continue
            count+=1
            if count>100:errors.append({"line":line,"message":"每批最多100条"});break
            field = None
            try:
                if len(cells)!=4 or any(any(ord(ch)<32 or ord(ch)==127 for ch in c) for c in cells):raise ValueError("必须为4列，禁止控制字符")
                field = "name"
                name = _name(cells[0])
                field = "kind"
                kind = _KIND.get(cells[1].strip())
                if not kind:
                    raise ValueError("未知设备类型")
                field = "primary_address"
                primary = _management_address(cells[2])
                if primary is None:
                    raise ValueError("主管理地址必填")
                field = "backup_address"
                backup = _management_address(cells[3])
                field = None  # Identity conflicts describe the row, not an individual cell.
                _validate_managed_device_target(db,name,kind,org,primary,backup)
                key=(name,kind,primary)
                if key in seen:raise ValueError("批内重复设备身份")
                seen.add(key);rows.append({"line":line,"name":name,"kind":kind,"primary_address":primary,"backup_address":backup})
            except ValueError as exc:
                message=str(exc)
                if message == "ordinary device creation requires usable management addresses":
                    for candidate, address in (("primary_address", primary), ("backup_address", backup)):
                        if address is not None:
                            ip = ip_address(address)
                            if ip.is_unspecified or ip.is_multicast or address == "255.255.255.255":
                                field = candidate
                                break
                values={"invalid resource name":"设备名称无效","expected a concrete IP address":"管理地址必须为合法单个IP",
                    "ordinary device creation requires a primary management address":"主管理地址必填",
                    "ordinary device creation requires usable management addresses":"禁止未指定/组播/广播地址",
                    "ordinary device identity already exists; reconcile before new allocation":"相同名称、类型、组织及主地址已存在（包括退役）"}
                error = {"line": line, "message": values.get(message, message)}
                if field is not None:
                    error["field"] = field
                errors.append(error)
    except csv.Error:errors.append({"line":reader.line_num,"message":"表格格式无法解析"})
    if not count:errors.append({"line":2,"message":"没有设备记录"})
    digest=sha256(json.dumps({"rows":rows,"destination":d,"destination_path":_destination_path(db,org)},ensure_ascii=False,separators=(",",":"),sort_keys=True).encode()).hexdigest() if not errors else None
    return rows,errors,digest
def preview_device_import(site,text,d):
    with closing(site._open("static")) as db:
        db.execute("PRAGMA query_only=ON");db.execute("BEGIN");rows,errors,digest=_preview(db,text,d)
    return {"rows":rows,"errors":errors,"preview_digest":digest}
def create_device_import(site,text,d,digest):
    with closing(site._open("static",writable=True)) as db,db:
        db.execute("BEGIN IMMEDIATE");rows,errors,actual=_preview(db,text,d)
        if errors or digest!=actual:raise DeviceImportRejected(errors or [{"line":0,"message":"预览范围变化，请重新预览"}])
        org=None if d is None else d[0];results=[]
        for r in rows:
            i=require_id(db.execute("INSERT INTO devices(name,kind,org_id) VALUES (?,?,?)",(r["name"],r["kind"],org)).lastrowid)
            for role,value in (("PRIMARY",r["primary_address"]),("BACKUP",r["backup_address"])):
                if value is not None:db.execute("INSERT INTO management_addresses(device_id,role,address) VALUES(?,?,?)",(i,role,value))
            results.append({**r,"device_id":i})
        return results
def readback_device_import(site,d,results):
    with closing(site._open("static")) as db:
        db.execute("PRAGMA query_only=ON");db.execute("BEGIN");org=_validate_destination(db,d)
        for r in results:
            i=r["device_id"]
            if db.execute("SELECT name,kind,org_id,retired FROM devices WHERE device_id=?",(i,)).fetchone()!=(r["name"],r["kind"],org,0):raise BatchScopeChanged("device import readback mismatch")
            values=db.execute("SELECT role,address FROM management_addresses WHERE device_id=?",(i,)).fetchall()
            expected={(role,r[key]) for role,key in (("PRIMARY","primary_address"),("BACKUP","backup_address")) if r[key] is not None}
            if len(values)!=len(expected) or set(values)!=expected:raise BatchScopeChanged("device import address readback mismatch")
    return [{**r,"device_id":encode_id(r["device_id"])} for r in results]
