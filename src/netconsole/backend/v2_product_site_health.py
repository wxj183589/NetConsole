"""Explicit stopped native site health; no mutation, collection stop or repair."""
from contextlib import ExitStack
from datetime import datetime,timezone
from shutil import disk_usage
from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object
from netconsole.repositories.v2_persistent_site_health import _DOMAINS,require_quiescent_task_rows,inspect_site_database_health


def check_stopped_database_health(runtime, idle):
    if not callable(idle) or idle() is not True or not runtime.collector_guard_drained:
        raise PermissionError("stop and drain collection before database health check")
    # Real native guard rejects any active owner, even if UI status is stale.
    with runtime.hold_site(exclusive=True) as (site,root,_),ExitStack() as held:
        if idle() is not True:
            raise PermissionError("collection state changed before database health check")
        sizes={}
        for domain in _DOMAINS:
            handle,identity=_pin_raw_object(root,site.directory/f"{domain}.sqlite3",held)
            if identity!=getattr(runtime.pins,f"{domain}_file_id"):
                raise PermissionError("database identity changed")
            sizes[domain]=root.api.snapshot_length(handle,1<<50)
        require_quiescent_task_rows(site)
        databases=inspect_site_database_health(site,sizes)
        # Whole-volume capacity is a cheap observation of the held native
        # DATA location, not an estimate of this site's tree. No Raw/Archive
        # traversal, database allocation or maintenance write.
        volume=None
        try:
            total,_,free=disk_usage(root.canonical_root)
            if 0<=free<=total<=2**53-1 and total>0:
                volume={"total_bytes":total,"free_bytes":free}
        except OSError:
            pass
        return {"databases":databases,"volume":volume,
                "checked_at":datetime.now(timezone.utc).isoformat(timespec="seconds")}
