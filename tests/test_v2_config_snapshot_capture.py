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
