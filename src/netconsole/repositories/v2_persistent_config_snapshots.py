"""Bounded native configuration snapshot facts metadata and exact body proof."""
import json
from contextlib import closing
from hashlib import sha256
from ipaddress import ip_address

from netconsole.repositories.v2_persistent_management_address import active_management_address_filter
from netconsole.repositories.v2_config_snapshot_schema import (
    require_config_snapshot_schema,
)
from netconsole.repositories.v2_persistent_collection_tasks import (
    read_collection_history_task,
    read_collection_raw_evidence,
    read_collection_task,
)


def list_config_snapshot_page(site, device_id, address_id, *, before=None):
    from netconsole.core.v2_integer_identity import require_id
    require_id(device_id)
    require_id(address_id)
    if before is not None:
        if type(before) is not tuple or len(before) != 2:
            raise ValueError("invalid configuration history cursor")
        for value in before:
            require_id(value)
    require_config_snapshot_schema(site)
    cursor = "" if before is None else " AND (observed_at_ns < ? OR (observed_at_ns = ? AND task_id < ?))"
    params = () if before is None else (before[0], before[0], before[1])
    with site.transaction_guard(),closing(site._open("history")) as db:
        rows=db.execute(
            """SELECT task_id,session_id,observed_at_ns,outcome,fact_count
               FROM collection_history_index WHERE site_id=? AND operation='CONFIG_SNAPSHOT'
               AND device_id=? AND address_id=?""" + cursor + " ORDER BY observed_at_ns DESC,task_id DESC LIMIT 101",
            (site.site_id,device_id,address_id,*params),
        ).fetchall()
    has_more = len(rows) > 100
    items = rows[:100]
    return {"items":[{"task_id":str(row[0]),"session_id":str(row[1]), "observed_at_ns":str(row[2]),
             "outcome":row[3],"fact_count":row[4]} for row in items], "has_more":has_more}


def preview_config_history_target(site, device_id, address_id):
    """Resolve an exact registered address for historical reads, including retired devices."""
    from netconsole.core.v2_integer_identity import require_id
    device_id, address_id = require_id(device_id), require_id(address_id)
    with site.transaction_guard(),closing(site._open("static")) as db:
        row=db.execute(
            """SELECT d.device_id,a.address_id,a.role,a.address,d.kind,d.retired
               FROM management_addresses a JOIN devices d USING(device_id)
               WHERE d.device_id=? AND a.address_id=?""", (device_id,address_id),
        ).fetchone()
    if row is None:
        raise PermissionError("configuration history requires exact registered selected target")
    address=ip_address(row[3])
    if str(address)!=row[3] or address.is_unspecified or address.is_multicast:
        raise PermissionError("configuration history target is not a usable canonical management address")
    return {"device_id":row[0],"address_id":row[1],"role":row[2],"address":row[3],
            "kind":row[4],"retired":bool(row[5])}


def list_config_snapshot_tasks(site, device_id, address_id, *, before=None):
    return list_config_snapshot_page(site, device_id, address_id, before=before)["items"]


def read_config_snapshot_raw(site,task_id,device_id,address_id):
    require_config_snapshot_schema(site)
    item=read_collection_history_task(site,task_id)
    task=read_collection_task(site,task_id)
    if (item is None or task is None or (item.operation,item.device_id,item.address_id,item.site_id,item.outcome,item.fact_count)
            != ("CONFIG_SNAPSHOT",device_id,address_id,site.site_id,"OBSERVED",2)
            or (task.session_id,task.operation,task.state,task.outcome,task.fact_count,task.completed_at_ns)
            != (item.session_id,item.operation,"COMPLETED","OBSERVED",2,item.observed_at_ns)
            or item.raw_locator != f"config_snapshot/session-{item.session_id}/1.raw"):
        raise PermissionError("configuration history requires exact observed selected integer target")
    verified,payload,receipt=read_collection_raw_evidence(site,task_id)
    metadata=json.loads(receipt)
    if verified!=item or metadata != {"kind":"config-snapshot","raw_sha256":sha256(payload).hexdigest(),
            "observed_at_ns":item.observed_at_ns,"task_id":task_id,"session_id":item.session_id}:
        raise ValueError("configuration recorded Raw receipt scope differs")
    return item,payload,receipt,read_config_snapshot_facts(site,task_id)


def read_config_snapshot_facts(site,task_id):
    with site.transaction_guard(),closing(site._open("history")) as db:
        return tuple(db.execute("SELECT * FROM config_snapshot_facts WHERE task_id=? ORDER BY config_type",(task_id,)))


def preview_config_batch_targets(site,device_ids,role):
    """One bounded Static lookup; absent/ambiguous roles are never fabricated."""
    from netconsole.core.v2_integer_identity import require_id
    if (type(device_ids) is not tuple or not 1<=len(device_ids)<=64 or len(set(device_ids))!=len(device_ids)
            or role not in {"PRIMARY","BACKUP"}):
        raise ValueError("invalid selected configuration group")
    for device_id in device_ids:require_id(device_id)
    slots=",".join("?" for _ in device_ids)
    with site.transaction_guard(),closing(site._open("static")) as db:
        db.execute("BEGIN")
        active = active_management_address_filter(db)
        rows=db.execute(
            f"""SELECT d.device_id,d.name,d.kind,d.retired,a.address_id,a.address
                FROM devices d LEFT JOIN management_addresses a ON a.device_id=d.device_id AND a.role=?{active}
                WHERE d.device_id IN ({slots}) ORDER BY d.device_id,a.address_id""",
            (role,*device_ids),
        ).fetchall()
    grouped={key:[] for key in device_ids}
    for row in rows:grouped[row[0]].append(row)
    results=[]
    for device_id,items in grouped.items():
        reason=None
        if not items or items[0][2] not in {"switch","ac"} or items[0][3]:
            reason="device_not_available"
        elif not items[0][4]:
            reason="requested_address_missing"
        elif len(items)!=1:
            reason="address_ambiguous_select_individually"
        results.append({"device_id":str(device_id),"name":items[0][1] if items else None,
            "role":role,"address_id":str(items[0][4]) if reason is None else None,
            "address":items[0][5] if reason is None else None,"eligible":reason is None,"reason":reason})
    return results
