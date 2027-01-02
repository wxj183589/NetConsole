"""Bounded committed-only live trend on an exact selected native address.

No Raw replay, unknown-as-loss inference, unbounded scan, or per-packet DTO.
"""
from contextlib import closing
from datetime import datetime, timezone, timedelta
from math import isfinite

from netconsole.core.v2_history_index_scope import HistoryIndexSelection, _history_timestamp_parts
from netconsole.core.v2_integer_identity import require_id
from netconsole.repositories.v2_integer_foundation import _HISTORY_RECEIVED_MS
from netconsole.repositories.v2_persistent_history_index import _verify_index, _KINDS

BUCKET_MS = 5_000
WINDOW_SECONDS = (60, 180, 300, 600)
MAX_ROWS = 2048
EVENT_PAGE = 64
MAX_EVENT_PAGE = (MAX_ROWS + EVENT_PAGE - 1) // EVENT_PAGE


def _utc(ms: int) -> str:
    return (datetime(1970,1,1,tzinfo=timezone.utc)+timedelta(milliseconds=ms)).isoformat(timespec="milliseconds").replace("+00:00","Z")


def read_unattended_live_summary(site, *, kind, device_id, address_id, role, source_id, generation_id,
                                 end_ms, window_seconds, event_page):
    if (type(window_seconds) is not int or window_seconds not in WINDOW_SECONDS or type(end_ms) is not int
            or end_ms % BUCKET_MS or end_ms <= window_seconds * 1000 or type(event_page) is not int
            or not 1<=event_page<=MAX_EVENT_PAGE):
        raise ValueError("invalid bounded live trend window")
    source_id,generation_id=require_id(source_id),require_id(generation_id)
    start_ms=end_ms-window_seconds*1000
    selection=HistoryIndexSelection(kind,device_id,address_id,role,_utc(start_ms),_utc(end_ms))
    table,index,_,key,seq,*_= _KINDS[kind]
    args=(device_id,address_id,role,source_id,generation_id)
    source=f"FROM {table} INDEXED BY {index} WHERE device_id=? AND address_id=? AND role=? AND source_id=? AND generation_id=?"
    with site.transaction_guard(), closing(site._open("history")) as db:
        _verify_index(db, selection.kind)
        # Keep actual SQLite work bounded as well as the returned facts in
        # case a heavily populated range contains a different local source.
        remaining=1000
        def progress():
            nonlocal remaining
            remaining-=1
            return remaining<=0
        db.set_progress_handler(progress,1000)
        if db.execute(f"SELECT 1 {source} AND {_HISTORY_RECEIVED_MS} IS NULL LIMIT 1",args).fetchone():
            raise ValueError("selected live facts have unindexable receive timestamps")
        rows=db.execute(
            f"SELECT {key},{seq},site_id,received_at,{_HISTORY_RECEIVED_MS},outcome,rtt_ms {source} "
            f"AND {_HISTORY_RECEIVED_MS}>=? AND {_HISTORY_RECEIVED_MS}<? "
            f"ORDER BY {_HISTORY_RECEIVED_MS},{key},{seq} LIMIT ?",
            (*args,start_ms,end_ms,MAX_ROWS+1),
        ).fetchall()
    if len(rows)>MAX_ROWS:
        raise ValueError("live trend range exceeds sample budget; choose shorter window")
    buckets=[{"start_ms":ms,"observed":0,"lost":0,"rtt_sum":0.0} for ms in range(start_ms,end_ms,BUCKET_MS)]
    events=[]
    current=None
    previous=None
    for key_id,sequence,site_id,stamp,received,outcome,rtt in rows:
        require_id(key_id)
        if (site_id!=site.site_id or type(received) is not int or _history_timestamp_parts(stamp)[0]!=received
            or not start_ms<=received<end_ms or type(sequence) is not int
            or (kind=="QUICK_PING" and not 0<=sequence<=2)
            or (kind=="HEARTBEAT" and sequence<=0)
            or outcome not in {"REPLY","NO_REPLY"}
            or (outcome=="REPLY" and (type(rtt) not in (float,int) or not isfinite(rtt) or not 0<=rtt<=60000))
            or (outcome=="NO_REPLY" and rtt is not None)):
            raise ValueError("committed selected observation differs from live scope")
        contiguous=(previous is not None and previous[0]==key_id and previous[1]+1==sequence
                    and 0<=received-previous[2]<=3000)
        if current is not None and not contiguous:
            events.append(current)
            current=None
        bucket=buckets[(received-start_ms)//BUCKET_MS]
        bucket["observed"]+=1
        if outcome=="NO_REPLY":
            bucket["lost"]+=1
            if current is None:
                current={"first_ms":received,"last_loss_ms":received,"recovered_ms":None,"lost":1}
            else:
                current["last_loss_ms"]=received
                current["lost"]+=1
        else:
            bucket["rtt_sum"]+=rtt
            if current is not None:
                # Only a directly consecutive, same-run actual reply is
                # recovery. Missing/time-gap/new run means unobserved.
                current["recovered_ms"]=received
                events.append(current)
                current=None
        previous=(key_id,sequence,received)
    if current is not None:
        events.append(current)
    for bucket in buckets:
        replied=bucket["observed"]-bucket["lost"]
        total=bucket.pop("rtt_sum")
        bucket["mean_rtt_ms"]=round(total/replied,3) if replied else None
        bucket["loss_percent"]=round(bucket["lost"]*100/bucket["observed"],3) if bucket["observed"] else None
    if not site.active():
        raise PermissionError("live History lease ended")
    events.reverse()
    offset=(event_page-1)*EVENT_PAGE
    return {"coverage":"COMMITTED_LOCAL_SOURCE_FACTS_ONLY","start_ms":start_ms,"end_ms":end_ms,
            "bucket_ms":BUCKET_MS,"buckets":buckets,"observed":len(rows),
            "lost":sum(bucket["lost"] for bucket in buckets),"event_total":len(events),
            "event_page":event_page,"events":events[offset:offset+EVENT_PAGE],"more_events":offset+EVENT_PAGE<len(events)}
