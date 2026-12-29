"""Selected read-only CONFIG_SNAPSHOT group; orchestration only, same finite owner/scheduler."""
from dataclasses import dataclass,asdict
from ipaddress import ip_address
import json
import re
from secrets import token_hex
from threading import Event,RLock,Thread
from sqlite3 import DatabaseError
from fastapi import HTTPException

from netconsole.backend.v2_persistent_collection_admission import catalog_collection_job_id
from netconsole.backend.v2_product_ssh_credentials import ProductSshCredentialStore
from netconsole.core.v2_integer_identity import require_id

MAX_CONFIG_GROUP=64


@dataclass(frozen=True,slots=True)
class ConfigBatchTarget:
    device_id:str
    address_id:str
    role:str
    address:str


def parse_config_batch_targets(items):
    if type(items) is not list or not 1<=len(items)<=MAX_CONFIG_GROUP:
        raise ValueError("invalid configuration group size")
    result=[]
    for item in items:
        if type(item) is not dict or set(item)!={"device_id","address_id","role","address"}:
            raise ValueError("invalid configuration group target")
        for key in ("device_id","address_id"):
            value=item[key]
            if type(value) is not str or not re.fullmatch("[1-9][0-9]{0,18}",value):
                raise ValueError("canonical configuration group target required")
            require_id(int(value))
        if (type(item["role"]) is not str or item["role"] not in {"PRIMARY","BACKUP"} or type(item["address"]) is not str
                or str(ip_address(item["address"]))!=item["address"]):
            raise ValueError("exact configuration group address required")
        result.append(ConfigBatchTarget(**item))
    # Distinct addresses on one device enter the same exclusive owner serially.
    if len({(item.device_id,item.address_id) for item in result})!=len(result):
        raise ValueError("duplicate configuration group target")
    return tuple(result)


class ProductConfigBatch:
    """One bounded orchestration thread; every actual capture uses shared scheduler."""
    def __init__(self,coordinator,scheduler,lease_active):
        self.coordinator,self.scheduler,self.lease_active=coordinator,scheduler,lease_active
        self.runtime=coordinator._admission
        self._lock=RLock();self._stop=Event();self._active=False
        self._seen=set();self._group=None;self._status="idle";self._rows=[]
        self._current=None;self._parked=None

    @property
    def busy(self):
        with self._lock:return self._active

    def accepts_individual(self):
        with self._lock:return not self._active and self._parked is None

    def snapshot(self,group=None):
        with self._lock:
            if group is not None and group!=self._group:raise PermissionError("configuration group scope changed")
            current=self._current
            rows=[row.copy() for row in self._rows]
            if current is not None:
                index,target,_,_=current
                state=self.scheduler.job_state(catalog_collection_job_id("CONFIG_SNAPSHOT",self.runtime.enrollment.site_id,int(target.device_id)))
                if state in {"QUEUED","RUNNING"} and self.scheduler.owns_job(catalog_collection_job_id("CONFIG_SNAPSHOT",self.runtime.enrollment.site_id,int(target.device_id)),current[3]):rows[index]["state"]=state.lower()
            return {"batch_id":self._group,"status":self._status,"items":rows}

    def start(self,group,targets):
        if type(group) is not str or not re.fullmatch("[a-f0-9]{32}",group):
            raise ValueError("invalid private configuration group")
        with self._lock:
            if self._active or self._parked is not None or group in self._seen or len(self._seen)>=10000 or not self.lease_active():
                raise PermissionError("configuration group unavailable")
            self._seen.add(group);self._group=group;self._active=True;self._status="preflight"
            self._stop.clear();self._rows=[asdict(row)|{"name":None,"state":"waiting","reason":None,
                "task_id":None,"session_id":None,"fact_count":None,"raw_receipt_sha256":None} for row in targets]
        try:
            Thread(target=self._run,args=(targets,),name="v2-config-batch",daemon=False).start()
        except BaseException:
            with self._lock:self._active=False;self._status="failed"
            raise

    def stop(self,group=None):
        with self._lock:
            if group is not None and group!=self._group:raise PermissionError("configuration group scope changed")
            self._stop.set();current=self._current
        if current:
            _,target,dispatch,owner=current
            self.scheduler.cancel_owned(catalog_collection_job_id("CONFIG_SNAPSHOT",
                self.runtime.enrollment.site_id,int(target.device_id)),owner)
            try:self.coordinator.cancel(dispatch)
            except (OSError,RuntimeError,ValueError,DatabaseError):pass

    def _change(self,index,**fields):
        with self._lock:self._rows[index].update(fields)

    def _credential(self,store,target):
        device,address=int(target.device_id),int(target.address_id)
        current=self.runtime.preview_target(device,address)
        if current.kind not in {"switch","ac"} or (current.role,current.address)!=(target.role,target.address):
            raise PermissionError("configuration group target changed")
        status=store.status(device,address)
        if (status["configured"],status["unreadable"],status["role"],status["address"])!=(True,False,target.role,target.address):
            raise PermissionError("configuration group saved credential unavailable")
        return status["scope_key"], current

    def _running(self):
        return not self._stop.is_set() and self.lease_active()

    def _run(self,targets):
        keys=[]
        try:
            store=ProductSshCredentialStore(self.runtime)
            # Complete preflight for all selections before any device command.
            for index,target in enumerate(targets):
                if not self._running():return
                try:
                    key, _ = self._credential(store, target)
                    keys.append(key)
                    self._change(index,state="ready")
                except (OSError,RuntimeError,ValueError,DatabaseError):
                    keys.append(None);self._change(index,state="blocked",reason="target_or_saved_credential_unavailable")
            if any(key is None for key in keys):return
            with self._lock:self._status="running"
            for index,(target,key) in enumerate(zip(targets,keys,strict=True)):
                if not self._running():break
                device,address=int(target.device_id),int(target.address_id)
                dispatch=token_hex(16);owner=None
                try:
                    self._change(index,state="preparing")
                    current_key, expected_target = self._credential(store, target)
                    if current_key != key:
                        raise PermissionError("configuration group saved credential changed")
                    scope, owner = self.coordinator.prepare_batch_target(
                        device, address, dispatch, expected_target=expected_target,
                    )
                    a=owner._runtime_binding.admission
                    self._change(index,task_id=str(a.task_id),session_id=str(a.session_id))
                    with self._lock:self._current=(index,target,dispatch,owner)
                    if not self._running():
                        if not self.coordinator.cancel(dispatch):raise RuntimeError("configuration pre-dispatch cancellation unconfirmed")
                        task=owner.task_snapshot()
                        if task["status"]!="READ" or len(task["tasks"])!=1 or task["tasks"][0]["state"]!="CANCELLED":raise RuntimeError("configuration cancellation not durable")
                        self._change(index,state="cancelled",reason="stopped_before_dispatch")
                        break
                    if (scope["role"],scope["address"])!=(target.role,target.address):
                        raise PermissionError("configuration prepared target changed")
                    credentials=store.resolve(device,address,expected_scope=key)
                    if credentials is None:
                        raise PermissionError("configuration credential no longer available")
                    self.coordinator.provide(dispatch,scope,credentials.port,credentials.username,credentials.password)
                    del credentials
                    self._change(index,state="queued")
                    result=self.coordinator.run_scheduled(self.scheduler,device,address,dispatch,
                        lease_active=self._running)
                    state=result["outcome"].lower()
                    if state in {"observed","raw_only"}:
                        evidence=owner.read_collection_evidence(a.task_id)
                        if (evidence.item.task_id,evidence.item.session_id,evidence.item.outcome,
                            evidence.item.fact_count,evidence.item.raw_receipt_sha256)!=(
                                a.task_id,a.session_id,result["outcome"],result["fact_count"],result["raw_receipt_sha256"]):
                            raise RuntimeError("configuration group committed evidence differs")
                    else:
                        snapshot=owner.task_snapshot()
                        if snapshot["status"]!="READ" or len(snapshot["tasks"])!=1 or snapshot["tasks"][0]["outcome"]!=result["outcome"]:
                            raise RuntimeError("configuration group terminal state not confirmed")
                    self._change(index,state=state,fact_count=result["fact_count"],raw_receipt_sha256=result["raw_receipt_sha256"])
                    if state=="drain_unconfirmed":
                        with self._lock:self._parked=(index,owner)
                        break
                except (OSError,RuntimeError,ValueError,DatabaseError,HTTPException):
                    if owner is None:
                        self._change(index,state="prepare_unconfirmed",reason="configuration_prepare_failed")
                        break
                    else:
                        try:self.coordinator.cancel(dispatch)
                        except (OSError,RuntimeError,ValueError,DatabaseError):pass
                        try:snapshot=owner.task_snapshot()
                        except (OSError,RuntimeError,ValueError,DatabaseError):snapshot={"status":"UNAVAILABLE","tasks":[]}
                        task=snapshot["tasks"][0] if snapshot["status"]=="READ" and len(snapshot["tasks"])==1 else None
                        if task and task["state"] in {"FAILED","CANCELLED"} and owner.unattended_state not in {"BUSY","DRAIN_UNCONFIRMED"}:
                            self._change(index,state=task["state"].lower(),reason="configuration_not_completed")
                        else:
                            self._change(index,state="drain_unconfirmed",reason="configuration_owner_exit_unconfirmed")
                            with self._lock:self._parked=(index,owner)
                            break
                finally:
                    with self._lock:self._current=None
        finally:
            with self._lock:
                for row in self._rows:
                    if row["state"] in {"waiting","ready","queued"}:
                        row.update(state="not_submitted",reason="stopped_before_admission" if self._stop.is_set() else "group_not_admitted")
                    elif row["state"]=="preparing":
                        row.update(state="prepare_unconfirmed",reason="group_execution_unconfirmed")
                if self._parked is not None:self._status="drain_unconfirmed"
                elif all(row["state"]=="observed" for row in self._rows):self._status="completed"
                elif self._stop.is_set():self._status="cancelled"
                else:self._status="partial"
                self._active=False

    def observe_recovery(self):
        """Only observe the original native owner's confirmed terminal state."""
        with self._lock:parked=self._parked
        if parked is None:return True
        index,owner=parked
        try:
            if owner.unattended_state=="DRAIN_UNCONFIRMED" and not owner.recover_drain():return False
            snapshot=owner.task_snapshot()
            if (owner.unattended_state in {"BUSY","DRAIN_UNCONFIRMED"} or snapshot["status"]!="READ"
                    or len(snapshot["tasks"])!=1 or snapshot["tasks"][0]["state"] not in {"FAILED","CANCELLED"}):
                return False
            row=self._rows[index];key=f'{self.runtime.enrollment.site_id}:{row["device_id"]}'
            if self.scheduler.owns_parked_device(key,owner):return False
        except (OSError,RuntimeError,ValueError,DatabaseError):
            return False
        with self._lock:
            if self._parked==parked:
                self._parked=None;self._status="partial"
                self._rows[index].update(state=snapshot["tasks"][0]["state"].lower(),reason="prior_native_exit_confirmed")
        return True


def runtime_config_batch_private_command(message,*,owner,site_id,launch_id,running,output):
    if type(message) is not dict or message.get("command")!="start-config-batch":return False
    group=message.get("request_id")
    if type(group) is not str or not re.fullmatch("[a-f0-9]{32}",group):return False
    result={"event":"config-batch-start","request_id":group,"status":"failed"}
    try:
        if (owner is None or not running() or message.keys()!={"command","request_id","site_id","launch_id","targets"}
                or (message["site_id"],message["launch_id"])!=(str(site_id),launch_id)):
            raise PermissionError("configuration group launch differs")
        targets=parse_config_batch_targets(message["targets"])
        owner.start_batch(group,targets)
        result["status"]="accepted"
    except (OSError,RuntimeError,ValueError,TypeError,DatabaseError):pass
    finally:message.clear()
    output.write(json.dumps(result,separators=(",",":"))+"\n");output.flush()
    return True
