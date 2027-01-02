"""Explicit bulk engineering assignments using already registered AP/segment IDs."""
from collections import defaultdict,Counter
from contextlib import closing
import csv,json
from hashlib import sha256
from io import StringIO
from netconsole.repositories import v2_persistent_rail_placement
from netconsole.repositories.v2_persistent_rail_placement import (
    _MAX, _check_rail_placement_snapshot_capacity, _read_rail_placements_db,
    normalize_rail_direction, open_fit_ap_segment_periods,
)
from netconsole.repositories.v2_persistent_device_batch import BatchScopeChanged
_HEADER=["AP名称","AP组织","AC名称","起点站","终点站","方向"]
class RailImportRejected(ValueError):
    def __init__(self,errors):
        super().__init__("rail placement import rejected");self.errors=errors
def parse_rail_import(payload,*,commit=False):
    if type(payload) is not dict or set(payload)!=({"text","preview_digest"} if commit else {"text"}):raise ValueError("explicit engineering table required")
    text=payload["text"];digest=payload.get("preview_digest")
    if type(text) is not str or len(text.encode("utf-8"))>65536:raise ValueError("engineering table exceeds 64 KiB")
    if commit and (type(digest) is not str or len(digest)!=64 or any(c not in "0123456789abcdef" for c in digest)):raise ValueError("exact engineering preview digest required")
    return text,digest
def _preview(db,text):
    scope=_read_rail_placements_db(db);aps=defaultdict(list);stations=defaultdict(list);segments=defaultdict(list)
    for a in scope["aps"]:aps[a["name"]].append(a)
    for s in scope["stations"]:stations[s["name"]].append(s)
    for s in scope["segments"]:segments[(s["from_org_id"],s["to_org_id"],normalize_rail_direction(s["direction"]))].append(s)
    existing={(p["device_id"],p["segment_id"]) for p in scope["placements"]};counts=Counter(a for a,_ in existing)
    rows=[];errors=[];seen=set();count=0
    reader=csv.reader(StringIO(text.lstrip("\ufeff")),delimiter="\t",strict=True)
    try:
        if next(reader,None)!=_HEADER:return [],[{"line":1,"message":"表头必须为AP名称、AP组织、AC名称、起点站、终点站、方向（Tab分隔）"}],None
        for cells in reader:
            line=reader.line_num
            if not cells or all(not c.strip() for c in cells):continue
            count+=1
            if count>100:errors.append({"line":line,"message":"每批最多100条工程关联"});break
            try:
                if len(cells)!=6 or any(len(c)>255 or any(ord(ch)<32 or ord(ch)==127 for ch in c) for c in cells):raise ValueError("需要6列且无控制字符")
                name,org,ac,start,end,direction=(c.strip() for c in cells)
                if not all((name,start,end,direction)):raise ValueError("AP名称、起点站、终点站、方向必填")
                matches=[a for a in aps.get(name,[]) if (not org or a["organization"]==org) and (not ac or a["controller"]==ac)]
                if len(matches)!=1:raise ValueError("AP不存在、已退役或身份不唯一；请补充准确组织与AC名称")
                starts,ends=stations.get(start,[]),stations.get(end,[])
                if len(starts)!=1 or len(ends)!=1 or starts[0]["org_id"]==ends[0]["org_id"]:raise ValueError("站点不存在、退役、重名或起终点相同")
                choices=segments.get((starts[0]["org_id"],ends[0]["org_id"],normalize_rail_direction(direction)),[])
                if len(choices)!=1:raise ValueError("真实方向区间未登记或存在歧义")
                ap,s=matches[0],choices[0];pair=ap["device_id"],s["segment_id"]
                if pair in existing:raise ValueError("该AP区间关联已存在，不重复导入")
                if pair in seen:raise ValueError("批内重复AP区间关联")
                seen.add(pair);rows.append({"line":line,"device_id":pair[0],"segment_id":pair[1],"ap_name":ap["name"],"organization":ap["organization"],"controller":ap["controller"],"from_station":start,"to_station":end,"direction":s["direction"],"existing_count":counts[pair[0]]})
            except ValueError as exc:errors.append({"line":line,"message":str(exc)})
    except csv.Error:errors.append({"line":reader.line_num,"message":"表格格式无法解析"})
    if not count:errors.append({"line":2,"message":"没有工程关联记录"})
    if len(existing)+len(rows)>_MAX*4:errors.append({"line":0,"message":"工程关联数量超出工作区上限"})
    digest=sha256(json.dumps(rows,ensure_ascii=False,separators=(",",":"),sort_keys=True).encode()).hexdigest() if not errors else None
    return rows,errors,digest
def preview_rail_import(site,text):
    with closing(site._open("static")) as db:
        db.execute("PRAGMA query_only=ON");db.execute("BEGIN");rows,errors,digest=_preview(db,text)
    return {"rows":rows,"errors":errors,"preview_digest":digest}
def create_rail_import(site,text,digest,*,allow_period_schema=False):
    with closing(site._open("static",writable=True)) as db,db:
        db.execute("BEGIN IMMEDIATE");rows,errors,actual=_preview(db,text)
        if errors or actual!=digest:raise RailImportRejected(errors or [{"line":0,"message":"工程关联范围变化，请重新预览"}])
        pairs = tuple((r["device_id"], r["segment_id"]) for r in rows)
        open_fit_ap_segment_periods(db, pairs, v2_persistent_rail_placement._assignment_timestamp(),
                                    allow_period_schema=allow_period_schema)
        db.executemany("INSERT INTO fit_ap_segments VALUES (?,?)", pairs)
        _check_rail_placement_snapshot_capacity(site, db)
        return rows
def readback_rail_import(site,rows):
    with closing(site._open("static")) as db:
        db.execute("PRAGMA query_only=ON");db.execute("BEGIN");data=_read_rail_placements_db(db)
        actual={(r["device_id"],r["segment_id"]) for r in data["placements"]}
        if any((r["device_id"],r["segment_id"]) not in actual for r in rows):raise BatchScopeChanged("engineering import readback mismatch")
    return rows
