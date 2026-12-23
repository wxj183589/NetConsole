"""Bounded native configuration snapshot facts metadata and exact body proof."""
from contextlib import closing
from hashlib import sha256
import json

from netconsole.repositories.v2_config_snapshot_schema import require_config_snapshot_schema
from netconsole.repositories.v2_persistent_collection_tasks import (
    read_collection_history_task, read_collection_raw_evidence, read_collection_task,
)


def list_config_snapshot_tasks(site, device_id, address_id):
    require_config_snapshot_schema(site)
    with site.transaction_guard(),closing(site._open("history")) as db:
        rows=db.execute(
            """SELECT task_id,session_id,observed_at_ns,outcome,fact_count
               FROM collection_history_index WHERE site_id=? AND operation='CONFIG_SNAPSHOT'
               AND device_id=? AND address_id=? ORDER BY observed_at_ns DESC,task_id DESC LIMIT 100""",
            (site.site_id,device_id,address_id),
        ).fetchall()
    return [{"task_id":str(row[0]),"session_id":str(row[1]), "observed_at_ns":str(row[2]),
             "outcome":row[3],"fact_count":row[4]} for row in rows]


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
