from threading import Event

import pytest

from netconsole.application.rail_transit import v2_persistent_fit_ap_resources as capture
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample


def test_native_ac_resource_capture_returns_bounded_raw_and_rows(monkeypatch):
    monkeypatch.setattr(capture, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    outputs = {
        "display wlan ap all": (
            "AP name APID State Model Serial ID Group name Online time\n"
            "AP-01 1 R/M WA6624X SN-01 default 1:00:00\n"
        ),
        "display wlan ap all address": "AP name IP address MAC address\nAP-01 192.0.2.41 0011-2233-4455\n",
        "display wlan ap all radio": (
            "AP name RID State Channel BW Usage TxPower Clients\n"
            "AP-01 1 Up 149 40 27 17 0\n"
        ),
    }
    class Session:
        host = "192.0.2.10"

        def __init__(self):
            self.commands = []

        def send_command_timing(self, command, **kwargs):
            self.commands.append((command, kwargs))
            return outputs[command]

    session = Session()
    result = capture.capture_native_ac_fit_ap_resources(
        capture.IntegerAcResourceCapture(8, 2, 3, 4, 5, "PRIMARY", session.host),
        session=session, budget=ResourceBudget(),
        sample=lambda: ResourceSample(ResourceBudget().disk_soft_bytes + 1), stop=Event(),
    )
    assert result.raw_sha256 and result.raw_payload.startswith(b'{')
    assert result.resources[0]["ap_name"] == "AP-01"
    assert [command for command, _ in session.commands] == list(capture.FIT_AP_RESOURCE_COMMANDS)


@pytest.mark.parametrize("bad_host", ["192.0.2.11"])
def test_native_ac_resource_capture_rejects_scope_before_io(monkeypatch, bad_host):
    monkeypatch.setattr(capture, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    class Session:
        host = "192.0.2.10"

        def send_command_timing(self, *_args, **_kwargs):
            raise AssertionError("scope rejection must happen before command I/O")

    with pytest.raises(PermissionError, match="approved"):
        capture.capture_native_ac_fit_ap_resources(
            capture.IntegerAcResourceCapture(8, 2, 3, 4, 5, "PRIMARY", bad_host),
            session=Session(), budget=ResourceBudget(), sample=lambda: ResourceSample(ResourceBudget().disk_soft_bytes + 1),
            stop=Event(),
        )


def test_ac_resource_rejection_and_partial_stop_persist_returned_originals_before_analysis(monkeypatch):
    import json
    monkeypatch.setattr(capture,"runtime_mode",lambda:RuntimeMode.DESKTOP)
    stop=Event(); writes=[]
    class Session:
        host="192.0.2.10"
        calls=[]
        def send_command_timing(self,command,**kwargs):
            self.calls.append(command)
            if len(self.calls)==1: stop.set()
            return "% Unrecognized command"
    session=Session()
    config=capture.IntegerAcResourceCapture(8,2,3,4,5,"PRIMARY",session.host)
    budget=ResourceBudget()
    with pytest.raises(InterruptedError):
        capture.capture_native_ac_fit_ap_resources(config,session=session,budget=budget,
            sample=lambda:ResourceSample(budget.disk_soft_bytes+1),stop=stop,
            persist_raw=lambda payload,stamp:writes.append((payload,stamp)))
    assert len(writes)==1 and json.loads(writes[0][0])=={capture.FIT_AP_RESOURCE_COMMANDS[0]:"% Unrecognized command"}
    stop.clear();writes.clear()
    class Complete(Session):
        calls=[]
        def send_command_timing(self,command,**kwargs):
            self.calls.append(command)
            return "% Unrecognized command"
    session=Complete()
    with pytest.raises(ValueError,match="command rejection"):
        capture.capture_native_ac_fit_ap_resources(config,session=session,budget=budget,
            sample=lambda:ResourceSample(budget.disk_soft_bytes+1),stop=stop,
            persist_raw=lambda payload,stamp:writes.append((payload,stamp)))
    assert len(writes)==1 and set(json.loads(writes[0][0]))==set(capture.FIT_AP_RESOURCE_COMMANDS)
