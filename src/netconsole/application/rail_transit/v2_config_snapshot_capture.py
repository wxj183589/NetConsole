"""Bounded read-only H3C configuration snapshots; commit original replies before parsing."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict,dataclass
from hashlib import sha256
from ipaddress import ip_address
import json
import re
from threading import Event
from time import time_ns

from netconsole.core.runtime_environment import runtime_mode
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.v2_collection_resources import ResourceBudget,ResourceSample,decide_pressure
from netconsole.core.v2_integer_identity import require_id
from netconsole.services.config_text import extract_h3c_configuration_body,has_confirmed_h3c_config_response

CONFIG_COMMANDS=(("running","display current-configuration"),("saved","display saved-configuration"))
_RAW_LIMIT=4*1024*1024
_COMMAND_LIMIT=1024*1024
# Keep the original terminal reply in Raw while matching diagnostics against
# plain text. ANSI styling can otherwise hide a line-leading rejection.
_ANSI_CONTROL=re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07]*(?:\x07|\x1b\\)|[@-_])")
# Descriptions and other configuration values may contain diagnostic words.
# Command rejections start a response line; pagination can interrupt any line.
_INCOMPLETE=re.compile(
    r"--\s*more\s*--|^[ \t]*(?:%[ \t]*error\b|(?:%[ \t]*)?"
    r"(?:invalid input\b|unrecognized command\b|unknown command\b|command not found\b|error:))",
    re.IGNORECASE|re.MULTILINE,
)


def _has_incomplete_marker(output:str)->bool:
    normalized=_ANSI_CONTROL.sub("",output).replace("\ufeff","")
    return _INCOMPLETE.search(normalized) is not None


@dataclass(frozen=True,slots=True)
class IntegerConfigSnapshotTarget:
    site_id:int
    source_id:int
    generation_id:int
    local_device_id:int
    device_id:int
    address_id:int
    role:str
    address:str

    def __post_init__(self):
        for value in (self.site_id,self.source_id,self.generation_id,self.local_device_id,self.device_id,self.address_id):
            require_id(value)
        if self.role not in {"PRIMARY","BACKUP"} or type(self.address) is not str or "%" in self.address:
            raise ValueError("exact integer configuration target required")
        address=ip_address(self.address)
        if str(address)!=self.address or address.is_unspecified or address.is_multicast or self.address=="255.255.255.255":
            raise ValueError("canonical configuration target required")


@dataclass(frozen=True,slots=True)
class ConfigSnapshotFact:
    kind:str
    body_sha256:str
    body_bytes:int
    body_lines:int


def _wire(target,stamp,outputs):
    commands=[]
    for kind,command in CONFIG_COMMANDS:
        if command not in outputs:continue
        encoded=outputs[command].encode("utf-8",errors="strict")
        commands.append({"kind":kind,"command":command,"size":len(encoded),"sha256":sha256(encoded).hexdigest(),"output":outputs[command]})
    payload=json.dumps({"kind":"config-snapshot","schema":1,"scope":asdict(target),"observed_at_ns":require_id(stamp),"commands":commands},
        ensure_ascii=True,sort_keys=True,separators=(",",":")).encode("ascii")
    if len(payload)>_RAW_LIMIT:raise ValueError("configuration Raw envelope exceeds bounded size")
    return payload


def project_config_snapshots(target:IntegerConfigSnapshotTarget,stamp:int,payload:bytes):
    """Exact Raw reparse; both known complete responses required for published Facts."""
    if type(payload) is not bytes or not 1<=len(payload)<=_RAW_LIMIT:
        raise ValueError("configuration Raw payload outside bound")
    body=json.loads(payload)
    if type(body) is not dict or type(body.get("commands")) is not list or len(body["commands"])!=len(CONFIG_COMMANDS):
        raise ValueError("configuration capture incomplete")
    outputs={}
    for (kind,command),record in zip(CONFIG_COMMANDS,body["commands"],strict=True):
        if type(record) is not dict or (record.get("kind"),record.get("command"))!=(kind,command) or type(record.get("output")) is not str:
            raise ValueError("configuration command scope differs")
        outputs[command]=record["output"]
    if _wire(target,stamp,outputs)!=payload:
        raise ValueError("configuration Raw envelope digest or scope differs")
    facts=[];texts={}
    for kind,command in CONFIG_COMMANDS:
        output=outputs[command]
        if _has_incomplete_marker(output):
            raise ValueError("configuration command rejected or paginated")
        text=extract_h3c_configuration_body(output)
        if not has_confirmed_h3c_config_response(output,text):
            raise ValueError("configuration reply lacks complete confirmed body")
        encoded=text.encode("utf-8")
        if not 1<=len(encoded)<=_COMMAND_LIMIT:
            raise ValueError("configuration body outside bound")
        texts[kind]=text
        facts.append(ConfigSnapshotFact(kind,sha256(encoded).hexdigest(),len(encoded),len(text.splitlines())))
    return tuple(facts),texts


def capture_config_snapshots(target:IntegerConfigSnapshotTarget,*,session,budget:ResourceBudget,
                             sample:Callable[[],ResourceSample],stop:Event,persist_raw):
    if (runtime_mode() is not RuntimeMode.DESKTOP or type(target) is not IntegerConfigSnapshotTarget
            or getattr(session,"host",None)!=target.address or not callable(getattr(session,"send_command_timing",None))):
        raise PermissionError("configuration capture requires exact Desktop Host scope")
    if type(budget) is not ResourceBudget or type(stop) is not Event or not callable(sample) or not callable(persist_raw):
        raise ValueError("configuration capture requires resource and durable Raw evidence")
    outputs={};payload=b"";stamp=0
    try:
        for kind,command in CONFIG_COMMANDS:
            if stop.is_set() or not decide_pressure(sample(),budget).may_start_capture:
                raise InterruptedError("configuration capture cancelled or resource limited")
            output=session.send_command_timing(command,read_timeout=45,last_read=2,strip_prompt=False,strip_command=False)
            if type(output) is not str or not 1<=len(output.encode("utf-8"))<=_COMMAND_LIMIT:
                raise ValueError("configuration response outside bound")
            candidate={**outputs,command:output};current_stamp=require_id(time_ns())
            bounded=_wire(target,current_stamp,candidate)
            outputs,payload,stamp=candidate,bounded,current_stamp
            if _has_incomplete_marker(output):
                raise ValueError("configuration command rejected or paginated")
    except BaseException:
        if payload:persist_raw(payload,stamp)
        raise
    persist_raw(payload,stamp)
    if stop.is_set() or not decide_pressure(sample(),budget).may_start_analysis:
        raise InterruptedError("configuration analysis deferred after durable Raw")
    facts,texts=project_config_snapshots(target,stamp,payload)
    return stamp,payload,facts,texts
