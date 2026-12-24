"""Read bounded mapped peer Mesh command observations by original receipt time."""
from contextlib import closing

from netconsole.repositories.v2_persistent_collection_tasks import CollectionHistoryItem, _verify_collection_schema
from netconsole.repositories.v2_persistent_mr_mesh_link import _qualify as qualify_mr
from netconsole.repositories.v2_persistent_ac_mesh_link import _qualify as qualify_ac


def read_imported_mesh_timeline(site, *, operation, device_id, address_id, role, start, before, after=None, limit=4, source=None):
    if operation not in {"MR_MESH_LINK","MR_MESH_SWITCH_HISTORY","AC_MESH_LINK"} or role not in {"PRIMARY","BACKUP"} or not site.active() or not 1<=limit<=4 or not 0<start<before:
        raise ValueError("invalid imported Mesh-Link timeline")
    ac=operation=="AC_MESH_LINK"
    table="ac_mesh_link_observations" if ac else "mr_mesh_switch_history_facts" if operation=="MR_MESH_SWITCH_HISTORY" else "mr_mesh_link_observations"
    target="ac_id" if ac else "device_id"
    source_digest="evidence" if ac else "receipt_sha256"
    # One first observation per original command, then verify all ordinals
    # and terminal evidence outside this bounded index read. Never substitute
    # terminal time for the original reported reception clock.
    join=(f" FROM {table} o JOIN collection_history_index h ON h.session_id=o.session_id "
          f"AND h.device_id=o.{target} AND h.address_id=o.address_id "
          f"AND h.source_id=o.source_id AND h.generation_id=o.generation_id "
          f"AND h.raw_receipt_sha256=o.{source_digest}")
    where=(" WHERE h.site_id=? AND h.operation=? AND h.device_id=? AND h.address_id=? AND h.role=? "
           "AND h.outcome='OBSERVED' AND h.raw_locator LIKE 'machine-transfer/%' "
           "AND o.ordinal=1 AND o.received_ns>=? AND o.received_ns<?")
    args=(site.site_id,operation,device_id,address_id,role,start,before)
    if source is not None:
        from netconsole.core.v2_integer_identity import require_id
        if type(source) is not tuple or len(source)!=2:
            raise ValueError("complete peer source and generation required")
        source_id,generation_id=map(require_id,source)
        where+=" AND h.source_id=? AND h.generation_id=?"
        args+=(source_id,generation_id)
    with site.transaction_guard(),closing(site._open("history")) as db:
        _verify_collection_schema(db,"history")
        (qualify_ac if ac else qualify_mr)(db,site.site_id,**({} if ac else {"operation":operation}))
        remaining=1000
        def budget():
            nonlocal remaining
            remaining-=1
            return remaining<=0
        db.set_progress_handler(budget,1000)
        if after is not None:
            if db.execute("SELECT h.task_id"+join+where+" AND (o.received_ns,h.task_id)=(?,?) LIMIT 2",(*args,*after)).fetchall()!=[(after[1],)]:
                raise ValueError("peer Mesh-Link cursor outside selected receipt window")
            where+=" AND (o.received_ns,h.task_id)>(?,?)"
            args+=after
        rows=db.execute(
            "SELECT h.task_id,h.session_id,h.site_id,h.operation,h.source_id,h.generation_id,h.device_id,h.address_id,h.role,"
            "h.observed_at_ns,h.outcome,h.fact_count,h.raw_receipt_sha256,h.raw_file_id,h.receipt_file_id,h.raw_locator,o.received_ns"
            +join+where+" ORDER BY o.received_ns,h.task_id LIMIT ?",(*args,limit+1),
        ).fetchall()
    if not site.active() or len({row[0] for row in rows})!=len(rows):
        raise PermissionError("peer Mesh-Link timeline lease or command identity invalid")
    return tuple((CollectionHistoryItem(*row[:-1]),row[-1]) for row in rows[:limit]),len(rows)>limit
