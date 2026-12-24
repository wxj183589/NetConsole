"""Periodic user-selected MR/AC Mesh-Link observation over the existing finite owner."""
from dataclasses import dataclass, asdict
from ipaddress import ip_address
import json
import re
from secrets import token_hex
from sqlite3 import DatabaseError
from threading import Event, RLock, Thread

from fastapi import FastAPI, HTTPException, Request, Response

from netconsole.backend.v2_persistent_collection_admission import catalog_collection_job_id
from netconsole.backend.v2_product_runtime_ssh_drain import run_native_finite_ssh_collection
from netconsole.backend.v2_product_ssh_credentials import ProductSshCredentialStore
from netconsole.core.v2_integer_identity import require_id

_OPERATIONS={"mr-mesh-link":"MR_MESH_LINK","ac-mesh-link":"AC_MESH_LINK"}
_MAX_ROUNDS=100000
_NO_STORE={"Cache-Control":"no-store"}
_ERRORS=(OSError,RuntimeError,ValueError,TypeError,KeyError,AttributeError,DatabaseError,HTTPException)


@dataclass(frozen=True,slots=True)
class MeshCycleTarget:
    device_id:str
    address_id:str
    role:str
    address:str


def parse_mesh_cycle_target(value):
    if type(value) is not dict or value.keys()!={"device_id","address_id","role","address"}:
        raise ValueError("exact Mesh-Link cycle target required")
    for key in ("device_id","address_id"):
        if type(value[key]) is not str or not re.fullmatch("[1-9][0-9]{0,18}",value[key]):
            raise ValueError("invalid Mesh-Link cycle identity")
        require_id(int(value[key]))
    if value["role"] not in ("PRIMARY","BACKUP") or type(value["address"]) is not str or str(ip_address(value["address"]))!=value["address"]:
        raise ValueError("invalid Mesh-Link cycle address")
    return MeshCycleTarget(**value)


class ProductMeshCycle:
    """No overlapping rounds, missed-period catchup, new capture engine or raw credential storage."""
    def __init__(self,coordinator,scheduler,site):
        self.coordinator,self.scheduler,self.site=coordinator,scheduler,site
        self.runtime=coordinator._admission
        self._lock=RLock()
        self._stop=Event()
        self._active=False
        self._seen=set()
        self._cycle_id=None
        self._token=None
        self._target=None
        self._period=None
        self._state="idle"
        self._started=0
        self._completed=0
        self._lifetime_rounds=0
        self._last=None
        self._current=None
        self._parked=None
        self._failure_reason=None

    @property
    def active(self):
        with self._lock:return self._active

    def snapshot(self):
        with self._lock:
            return {"cycle_id":self._cycle_id,"state":self._state,"active":self._active,
                    "target":asdict(self._target) if self._target else None,"period_seconds":self._period,
                    "rounds_started":self._started,"rounds_completed":self._completed,
                    "failure_reason":self._failure_reason,"last":self._last.copy() if self._last else None}

    def _credential(self,store,target):
        device,address=int(target.device_id),int(target.address_id)
        current=self.runtime.preview_target(device,address)
        kind="mr" if self.coordinator.operation=="MR_MESH_LINK" else "ac"
        if (current.kind,current.role,current.address)!=(kind,target.role,target.address):
            raise PermissionError("Mesh-Link cycle target changed")
        status=store.status(device,address)
        if (status["configured"],status["unreadable"],status["role"],status["address"])!=(True,False,target.role,target.address):
            raise PermissionError("Mesh-Link cycle saved credential unavailable")
        return status["scope_key"]

    def start(self,cycle_id,target,period):
        if (type(cycle_id) is not str or not re.fullmatch("[a-f0-9]{32}",cycle_id)
                or type(target) is not MeshCycleTarget or type(period) is not int or not 5<=period<=3600):
            raise ValueError("invalid Mesh-Link cycle start")
        store=ProductSshCredentialStore(self.runtime)
        key=self._credential(store,target)
        token=object()
        with self._lock:
            if self._active or self._parked is not None or cycle_id in self._seen or len(self._seen)>=1000 or self._lifetime_rounds>=_MAX_ROUNDS or not self.site.active():
                raise PermissionError("Mesh-Link cycle unavailable")
            self.coordinator.reserve_cycle(token,int(target.device_id))
            self._seen.add(cycle_id)
            self._cycle_id,self._target,self._period,self._token=cycle_id,target,period,token
            self._active=True;self._state="starting";self._stop.clear()
            self._started=0;self._completed=0;self._last=None;self._failure_reason=None
        try:
            Thread(target=self._run,args=(target,period,store,key,token),name="v2-mesh-observation-cycle",daemon=False).start()
        except BaseException:
            with self._lock:
                self._active=False;self._state="failed";self._failure_reason="WORKER_START_FAILED"
                self.coordinator.release_cycle(token)
            raise

    def _running(self):
        return not self._stop.is_set() and self.site.active()

    def _cancel(self,current):
        dispatch,owner,target=current
        try:self.coordinator.cancel(dispatch)
        except _ERRORS:pass
        self.scheduler.cancel_owned(catalog_collection_job_id(self.coordinator.operation,self.site.site_id,int(target.device_id)),owner)

    def stop(self,cycle_id=None):
        with self._lock:
            if cycle_id is not None and cycle_id!=self._cycle_id:
                raise PermissionError("Mesh-Link cycle identity changed")
            self._stop.set()
            current=self._current
            if self._active:self._state="stopping"
        if current:self._cancel(current)
        self.observe_recovery()

    def _prove_terminal(self,owner,target):
        admission=owner._drain_admission()
        snap=owner.task_snapshot()
        if snap["status"]!="READ" or len(snap["tasks"])!=1:
            raise RuntimeError("Mesh-Link cycle terminal evidence unavailable")
        task=snap["tasks"][0]
        if (str(task["task_id"]),str(task["session_id"]))!=(str(admission.task_id),str(admission.session_id)):
            raise RuntimeError("Mesh-Link cycle task identity differs")
        raw_state=task["state"]
        if raw_state not in {"COMPLETED","RAW_ONLY","FAILED","CANCELLED"}:
            raise RuntimeError("Mesh-Link cycle durable task not terminal")
        if owner.unattended_state in {"BUSY","DRAIN_UNCONFIRMED","NOT_STARTED"}:
            raise RuntimeError("Mesh-Link cycle native owner not terminal")
        if self.scheduler.owns_job(catalog_collection_job_id(self.coordinator.operation,self.site.site_id,int(target.device_id)),owner):
            raise RuntimeError("Mesh-Link cycle scheduler slot not released")
        result={"task_id":str(admission.task_id),"session_id":str(admission.session_id),"outcome":task["outcome"],"fact_count":task["fact_count"],"raw_receipt_sha256":None,"observed_at_ns":None}
        if task["outcome"] in {"OBSERVED","RAW_ONLY"}:
            evidence=owner.read_collection_evidence(admission.task_id)
            item=evidence.item
            if (item.task_id,item.session_id,item.outcome,item.fact_count)!=(admission.task_id,admission.session_id,task["outcome"],task["fact_count"]):
                raise RuntimeError("Mesh-Link cycle durable evidence differs")
            result["raw_receipt_sha256"]=item.raw_receipt_sha256
            result["observed_at_ns"]=str(item.observed_at_ns)
        return result

    def _run(self,target,period,store,key,token):
        final="stopped"
        failure=None
        device,address=int(target.device_id),int(target.address_id)
        try:
            for _ in range(_MAX_ROUNDS-self._lifetime_rounds):
                if not self._running():break
                dispatch=token_hex(16);owner=None;stage="TARGET_OR_CREDENTIAL_CHANGED"
                try:
                    with self._lock:self._state="preparing"
                    if self._credential(store,target)!=key:raise PermissionError("Mesh-Link cycle credential scope changed")
                    stage="TASK_PREPARATION_FAILED"
                    with self._lock:
                        if not self._running():break
                        scope,owner=self.coordinator.prepare_cycle(token,device,address,dispatch)
                        self._current=(dispatch,owner,target)
                        self._started+=1
                        self._lifetime_rounds+=1
                    if not self._running():raise InterruptedError("Mesh-Link cycle stopped")
                    if (scope["role"],scope["address"])!=(target.role,target.address):raise PermissionError("Mesh-Link cycle prepared address differs")
                    stage="CREDENTIAL_DELIVERY_FAILED"
                    credentials=store.resolve(device,address,expected_scope=key)
                    if credentials is None:raise PermissionError("Mesh-Link cycle credential unavailable")
                    self.coordinator.provide(dispatch,scope,credentials.port,credentials.username,credentials.password)
                    del credentials
                    with self._lock:
                        if not self._running():raise InterruptedError("Mesh-Link cycle stopped")
                        self._state="running"
                    stage="COLLECTION_OR_TERMINAL_CHECK_FAILED"
                    result=run_native_finite_ssh_collection(self.scheduler,site=self.site,operation=self.coordinator.operation,
                        device_id=device,address_id=address,dispatch_id=dispatch,runtime_owner=self.coordinator)
                    evidence=self._prove_terminal(owner,target)
                    if (result["status"],str(result["task_id"]),str(result["session_id"]),result["count"],result["raw_receipt_sha256"])!=(
                        evidence["outcome"].lower(),evidence["task_id"],evidence["session_id"],evidence["fact_count"],evidence["raw_receipt_sha256"]):
                        raise RuntimeError("Mesh-Link cycle returned evidence differs")
                    with self._lock:
                        self._last=evidence;self._completed+=1
                    if evidence["outcome"]!="OBSERVED":
                        final="partial" if self._running() else "stopped"
                        failure="ROUND_NOT_OBSERVED" if final=="partial" else None
                        break
                except Exception:
                    # A worker exception must never present a falsely drained
                    # cycle. Keep its exact owner until terminal evidence.
                    if owner is None:
                        final="failed" if self._running() else "stopped"
                        failure=stage if final=="failed" else None
                    else:
                        try:
                            self._cancel((dispatch,owner,target))
                            evidence=self._prove_terminal(owner,target)
                            with self._lock:self._last=evidence;self._completed+=1
                            final="stopped" if not self._running() else "partial"
                            failure=stage if final=="partial" else None
                        except Exception:
                            with self._lock:self._parked=(owner,target,token)
                            final="drain_unconfirmed"
                            failure="DRAIN_UNCONFIRMED"
                    break
                finally:
                    with self._lock:self._current=None
                with self._lock:
                    if not self._running():break
                    self._state="waiting"
                if self._stop.wait(period):break
            else:
                final="round_limit";failure="ROUND_LIMIT"
        finally:
            with self._lock:
                self._state=final;self._active=False;self._failure_reason=failure
                if self._parked is None:self.coordinator.release_cycle(token)

    def observe_recovery(self):
        with self._lock:parked=self._parked
        if parked is None:return True
        owner,target,token=parked
        try:
            if owner.unattended_state=="DRAIN_UNCONFIRMED" and not owner.recover_drain():return False
            evidence=self._prove_terminal(owner,target)
        except _ERRORS:return False
        with self._lock:
            if self._parked is parked:
                self._last=evidence;self._completed+=1;self._parked=None
                self._state="partial";self._failure_reason="DRAIN_RECOVERED"
                self.coordinator.release_cycle(token)
        return True

    @property
    def shutdown_drained(self):
        return not self.active and self.observe_recovery()


def install_runtime_mesh_cycles(app:FastAPI,site,launch_id,*,scheduler,mr,ac):
    for name,owner in (("mr-mesh-link",mr),("ac-mesh-link",ac)):
        if owner is not None:owner.cycle=ProductMeshCycle(owner,scheduler,site)
    owners={"mr-mesh-link":mr,"ac-mesh-link":ac}
    path="/api/v2/integer/catalog/mesh-cycle/{operation}"
    def check(request,response,operation,site_id,requested_launch_id,keys):
        response.headers.update(_NO_STORE)
        if getattr(request.state,"desktop_session_authenticated",False) is not True:raise HTTPException(401,"desktop session required",headers=_NO_STORE)
        if (site_id,requested_launch_id)!=(str(site.site_id),launch_id):raise HTTPException(409,"Mesh-Link cycle scope changed",headers=_NO_STORE)
        if sorted(k for k,_ in request.query_params.multi_items())!=sorted(keys):raise HTTPException(400,"Mesh-Link cycle accepts exact scope",headers=_NO_STORE)
        owner=owners.get(operation)
        if owner is None or owner.cycle is None:raise HTTPException(403,"Mesh-Link cycle unavailable",headers=_NO_STORE)
        if not site.active():raise HTTPException(503,"Mesh-Link cycle site ended",headers=_NO_STORE)
        return owner.cycle
    @app.get(path)
    def status(request:Request,response:Response,operation:str,site_id:str,requested_launch_id:str):
        cycle=check(request,response,operation,site_id,requested_launch_id,("site_id","requested_launch_id"))
        return {"site_id":site_id,"launch_id":launch_id,**cycle.snapshot()}
    @app.post(path+"/stop")
    def stop(request:Request,response:Response,operation:str,site_id:str,requested_launch_id:str,cycle_id:str):
        cycle=check(request,response,operation,site_id,requested_launch_id,("site_id","requested_launch_id","cycle_id"))
        if request.headers.get("content-length") not in (None,"0") or "transfer-encoding" in request.headers:raise HTTPException(400,"Mesh-Link cycle stop takes no body",headers=_NO_STORE)
        try:cycle.stop(cycle_id)
        except _ERRORS:raise HTTPException(409,"Mesh-Link cycle stop unconfirmed",headers=_NO_STORE) from None
        result=cycle.snapshot()
        if result["active"] or result["state"]=="drain_unconfirmed":response.status_code=202
        return {"site_id":site_id,"launch_id":launch_id,**result}


def runtime_mesh_cycle_private_command(message,*,coordinators,site_id,launch_id,running,output):
    if type(message) is not dict or message.get("command")!="start-mesh-cycle":return False
    cycle=message.get("request_id")
    if type(cycle) is not str or not re.fullmatch("[a-f0-9]{32}",cycle):return False
    result={"event":"mesh-cycle-start","request_id":cycle,"status":"failed"}
    try:
        if (not running() or message.keys()!={"command","request_id","site_id","launch_id","operation","target","period_seconds"}
                or (message["site_id"],message["launch_id"])!=(str(site_id),launch_id)):
            raise PermissionError("Mesh-Link cycle current launch differs")
        owner=coordinators.get(_OPERATIONS[message["operation"]])
        if owner is None or owner.cycle is None:raise PermissionError("Mesh-Link cycle unavailable")
        owner.cycle.start(cycle,parse_mesh_cycle_target(message["target"]),message["period_seconds"])
        result["status"]="accepted"
    except _ERRORS:pass
    finally:message.clear()
    output.write(json.dumps(result,separators=(",",":"))+"\n");output.flush()
    return True
