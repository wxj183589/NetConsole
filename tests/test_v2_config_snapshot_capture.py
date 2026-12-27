"""Synthetic read-only configuration reply capture; no device operations."""
import json
from threading import Event

import pytest

from netconsole.application.rail_transit import v2_config_snapshot_capture as module
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.v2_collection_resources import ResourceBudget,ResourceSample

_TARGET=module.IntegerConfigSnapshotTarget(1,2,3,4,5,6,"BACKUP","192.0.2.1")
_RUNNING="<FIXTURE>display current-configuration\r\n#\r\nsysname SYNTHETIC\r\nreturn\r\n<FIXTURE>"
_SAVED="<FIXTURE>display saved-configuration\r\n#\r\nsysname SAVED\r\nreturn\r\n<FIXTURE>"


@pytest.mark.parametrize("saved,stop_after", [(_SAVED,False),("% Unrecognized command",False),(_SAVED,True)])
def test_config_snapshot_raw_before_parser_retains_complete_received_outputs(saved,stop_after,monkeypatch):
    monkeypatch.setattr(module,"runtime_mode",lambda:RuntimeMode.DESKTOP)
    budget=ResourceBudget();stop=Event();raw=[];calls=[]
    original=module.project_config_snapshots
    def project(*args):
        assert raw and args[2]==raw[0][0]
        return original(*args)
    monkeypatch.setattr(module,"project_config_snapshots",project)
    class Session:
        host=_TARGET.address
        def send_command_timing(self,command,**kwargs):
            calls.append(command)
            if stop_after:stop.set()
            return _RUNNING if command==module.CONFIG_COMMANDS[0][1] else saved
    def run():
        return module.capture_config_snapshots(_TARGET,session=Session(),budget=budget,
            sample=lambda:ResourceSample(budget.disk_soft_bytes+1),stop=stop,persist_raw=lambda payload,stamp:raw.append((payload,stamp)))
    if saved==_SAVED and not stop_after:
        stamp,payload,facts,texts=run()
        assert len(facts)==2 and texts["running"]=="#\nsysname SYNTHETIC\nreturn"
        assert texts["saved"]=="#\nsysname SAVED\nreturn" and raw==[(payload,stamp)]
    else:
        with pytest.raises((InterruptedError,ValueError)):run()
        assert len(raw)==1
    commands=json.loads(raw[0][0])["commands"]
    assert commands[0]["output"]==_RUNNING
    assert len(commands)==(1 if stop_after else 2)
    if not stop_after:assert commands[1]["output"]==saved
    assert calls==[command for _,command in module.CONFIG_COMMANDS][:len(commands)]


@pytest.mark.parametrize("description", [
    "ERROR: uplink lost", "unknown command counter", "unrecognized command alarm",
    "command not found investigation", "invalid input sensor", "% error alarm",
])
def test_config_snapshot_keeps_diagnostic_words_in_configuration_values(description,monkeypatch):
    monkeypatch.setattr(module,"runtime_mode",lambda:RuntimeMode.DESKTOP)
    outputs=[reply.replace("return",f"#\r\ninterface GigabitEthernet1/0/1\r\n description {description}\r\n#\r\nreturn")
             for reply in (_RUNNING,_SAVED)]
    raw=[]
    calls=[]
    budget=ResourceBudget()
    class Session:
        host=_TARGET.address
        def send_command_timing(self,command,**kwargs):
            calls.append(command)
            return outputs[len(calls)-1]
    stamp,payload,facts,texts=module.capture_config_snapshots(_TARGET,session=Session(),budget=budget,
        sample=lambda:ResourceSample(budget.disk_soft_bytes+1),stop=Event(),
        persist_raw=lambda payload,stamp:raw.append((payload,stamp)))
    assert raw==[(payload,stamp)] and len(facts)==2
    assert [record["output"] for record in json.loads(payload)["commands"]]==outputs
    assert all(f" description {description}\n" in text for text in texts.values())
    assert module.project_config_snapshots(_TARGET,stamp,payload)==(facts,texts)
    assert calls==[command for _,command in module.CONFIG_COMMANDS]


@pytest.mark.parametrize("diagnostic", [
    "% Unrecognized command found at '^' position.", "  Invalid input detected",
    "\tUNKNOWN COMMAND", "command not found", "Error: command failed",
    " % Error while reading configuration", " -- More -- ",
    "\x1b[31m% Unrecognized command found at '^' position.\x1b[0m",
    "\ufeff% Unrecognized command found at '^' position.",
])
@pytest.mark.parametrize("failed_index", [0,1])
def test_config_snapshot_still_rejects_diagnostic_lines_after_complete_body(diagnostic,failed_index,monkeypatch):
    monkeypatch.setattr(module,"runtime_mode",lambda:RuntimeMode.DESKTOP)
    outputs=[_RUNNING,_SAVED]
    outputs[failed_index]+="\r\n"+diagnostic
    raw=[]
    calls=[]
    budget=ResourceBudget()
    class Session:
        host=_TARGET.address
        def send_command_timing(self,command,**kwargs):
            calls.append(command)
            return outputs[len(calls)-1]
    with pytest.raises(ValueError,match="command rejected or paginated"):
        module.capture_config_snapshots(_TARGET,session=Session(),budget=budget,
            sample=lambda:ResourceSample(budget.disk_soft_bytes+1),stop=Event(),
            persist_raw=lambda payload,stamp:raw.append((payload,stamp)))
    assert len(raw)==1
    assert [record["output"] for record in json.loads(raw[0][0])["commands"]]==outputs[:failed_index+1]
    assert calls==[command for _,command in module.CONFIG_COMMANDS][:failed_index+1]
    payload=module._wire(_TARGET,1,dict(zip((command for _,command in module.CONFIG_COMMANDS),outputs)))
    with pytest.raises(ValueError,match="command rejected or paginated"):
        module.project_config_snapshots(_TARGET,1,payload)
