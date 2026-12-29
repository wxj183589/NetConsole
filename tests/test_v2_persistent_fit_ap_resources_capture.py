import json
import subprocess
import sys
from pathlib import Path
from threading import Event

import pytest

from netconsole.application.rail_transit import v2_persistent_fit_ap_resources as capture
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample


@pytest.mark.parametrize("entrypoint", [
    "netconsole.application.rail_transit.v2_persistent_fit_ap_resources",
    "netconsole.application.rail_transit.v2_persistent_ac_resources",
])
def test_native_ac_resources_import_does_not_load_legacy_collector(entrypoint):
    src = Path(__file__).resolve().parents[1] / "src"
    check = """
import importlib
import sys

sys.path.insert(0, sys.argv[1])
importlib.import_module(sys.argv[2])
legacy = {
    'netconsole.services.h3c_ac_collect_service',
    'netconsole.core.database',
    'netconsole.repositories.ac_repository',
    'netconsole.repositories.device_repository',
}
assert not legacy.intersection(sys.modules), sorted(legacy.intersection(sys.modules))
"""
    child = subprocess.run(
        [sys.executable, "-I", "-B", "-c", check, str(src), entrypoint],
        capture_output=True, text=True, timeout=15,
    )
    assert child.returncode == 0, child.stdout + child.stderr


def test_native_ac_resource_projection_preserves_historical_h3c_fixture():
    fixture_dir = Path(__file__).parent / "fixtures" / "h3c" / "ac"
    outputs = {
        command: (fixture_dir / name).read_text(encoding="utf-8")
        for command, name in zip(capture.FIT_AP_RESOURCE_COMMANDS, (
            "real_display_wlan_ap_all.txt",
            "real_display_wlan_ap_all_address.txt",
            "real_display_wlan_ap_all_radio.txt",
        ), strict=True)
    }
    observed_at_ns = 1_767_225_600_000_000_000
    payload = capture._raw_payload(outputs)
    historical_outputs = json.loads(payload)
    assert capture.complete_ac_resource_envelope(historical_outputs)
    assert historical_outputs == outputs

    rows = capture._resource_rows(historical_outputs, 4, observed_at_ns)
    assert len(rows) == 599
    row = next(row for row in rows if row["ap_name"] == "AP-CLD_01")
    assert row["serial_number"] == "219801A4588249E00063"
    assert row["group_name"] == "cld-tcc-dcc"
    assert row["online_time"] == "27:02:49:39"
    assert row["ap_ip"] == "10.62.113.177"
    assert row["ap_mac"] == "10b6-5e92-d3e0"
    assert row["rid1_channel"] == "149"
    assert row["rid1_status"] == "Up"
    assert row["collected_at"] == row["updated_at"] == "2026-01-01T00:00:00+00:00"
    assert "connection_record_status" not in row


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
        "display wlan ap all connection-record": (
            "AP name IP address State Time\nAP-01 192.0.2.41 Run 12-24 10:00:00\n"
        ),
        "display wlan ap unauthenticated": "% Unrecognized command",
        capture.BBSSID_COMMAND: (
            "AP name RID bbssid\nAP-01 1 0011-2233-4466\nAP-01 1 0011-2233-4477\n"
            "AP-01 2 0011-2233-4488\nAP-01 2 0011-2233-4488\n"
            "AP-01 3 0011-2233-4499\nAP-other 1 0011-2233-4499\n"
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
    assert result.raw_payload.endswith(b'}')
    assert b'% Unrecognized command' in result.raw_payload
    assert result.resources[0]["connection_record_status"] == "observed"
    assert result.resources[0]["connection_record_observed"] is True
    assert result.resources[0]["ap_mac"] == "0011-2233-4455"
    assert result.resources[0]["connection_state"] == "Run"
    assert result.resources[0]["connection_ip"] == "192.0.2.41"
    assert result.resources[0]["connection_time"] == "12-24 10:00:00"
    assert result.resources[0]["resolved_time"].endswith("12-24 10:00:00")
    assert result.resources[0]["bbssid_observations"] == [
        {"radio_id": 1, "status": "ambiguous", "reported_macs": ["001122334466", "001122334477"]},
        {"radio_id": 2, "status": "observed", "reported_macs": ["001122334488"]},
        {"radio_id": 3, "status": "ambiguous", "reported_macs": ["001122334499"]},
    ]
    assert "rid1_bbssid" not in result.resources[0]
    assert json.loads(result.raw_payload)[capture.BBSSID_COMMAND] == outputs[capture.BBSSID_COMMAND]
    assert [command for command, _ in session.commands] == list(capture.AC_RESOURCE_CAPTURE_COMMANDS)

    outputs[capture.CONNECTION_RECORD_COMMAND] = ""
    empty_session = Session()
    empty_result = capture.capture_native_ac_fit_ap_resources(
        capture.IntegerAcResourceCapture(8, 2, 3, 4, 5, "PRIMARY", empty_session.host),
        session=empty_session, budget=ResourceBudget(),
        sample=lambda: ResourceSample(ResourceBudget().disk_soft_bytes + 1), stop=Event(),
    )
    assert empty_result.resources[0]["connection_record_status"] == "unparseable"
    assert json.loads(empty_result.raw_payload)[capture.CONNECTION_RECORD_COMMAND] == ""

    del outputs[capture.BBSSID_COMMAND]
    from netmiko.exceptions import ReadTimeout

    class OptionalTimeout(Session):
        def send_command_timing(self, command, **kwargs):
            if command == capture.BBSSID_COMMAND:
                self.commands.append((command, kwargs))
                raise ReadTimeout("optional BBSSID read timed out")
            return super().send_command_timing(command, **kwargs)

    timed_out = OptionalTimeout()
    result = capture.capture_native_ac_fit_ap_resources(
        capture.IntegerAcResourceCapture(8, 2, 3, 4, 5, "PRIMARY", timed_out.host),
        session=timed_out, budget=ResourceBudget(),
        sample=lambda: ResourceSample(ResourceBudget().disk_soft_bytes + 1), stop=Event(),
        switch_over_supported=True,
    )
    assert json.loads(result.raw_payload) == outputs
    assert "bbssid_observations" not in result.resources[0]
    assert [command for command, _ in timed_out.commands] == list(capture.AC_RESOURCE_CAPTURE_COMMANDS)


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
    assert len(writes)==1 and set(json.loads(writes[0][0]))==set(capture.AC_RESOURCE_CAPTURE_COMMANDS)


def test_native_unauthenticated_command_projection_keeps_three_command_history_and_rejects_other_commands():
    import json
    from netconsole.application.rail_transit.v2_machine_transfer import _verify_native_base_return_projection
    required={
        "display wlan ap all":"AP name APID State Model Serial ID Group name Online time\nAP-01 1 R/M WA6624X SN-01 default 1:00:00\n",
        "display wlan ap all address":"AP name IP address MAC address\nAP-01 192.0.2.41 0011-2233-4455\n",
        "display wlan ap all radio":"AP name RID State Channel BW Usage TxPower Clients\nAP-01 1 Up 149 40 27 17 0\n",
    }
    stamp=100
    fact={"operation":"AC_FIT_AP_RESOURCES","device_local_id":4,"observed_at_ns":stamp,
          "items":list(capture._resource_rows(required,4,stamp))}
    options={"site_id":8,"source_id":2,"generation_id":3,"required":True}
    previous=capture._raw_payload(required)
    assert capture.derive_unauthenticated_ap_report(previous)=={"status":"unknown","reason":"not_captured","items":[]}
    assert _verify_native_base_return_projection(fact,previous,**options)
    report=("Total number of connected auto APs: 1\nAP information\n"
            "AP name APID State Model Serial ID Dev-type Work-mode\n"
            "0011-2233-4466 7 J WA6624X SN-07 Common Normal\n")
    current=capture._raw_payload({**required,capture.UNAUTHENTICATED_AP_COMMAND:report})
    result=capture.derive_unauthenticated_ap_report(current)
    assert result["status"]=="observed" and result["items"][0]["apid"]=="7"
    assert result["items"][0]["ap_name"]=="0011-2233-4466"
    assert _verify_native_base_return_projection(fact,current,**options)
    for value,reason in [("% Unrecognized command","unsupported_or_rejected"),("","unparseable"),
                         ("<AC>","unparseable"),("Total AP licenses: 0","unparseable"),
                         (report.replace("auto APs: 1","auto APs: 2"),"count_mismatch")]:
        payload=capture._raw_payload({**required,capture.UNAUTHENTICATED_AP_COMMAND:value})
        assert capture.derive_unauthenticated_ap_report(payload)=={"status":"unknown","reason":reason,"items":[]}
        assert _verify_native_base_return_projection(fact,payload,**options)
    empty=capture._raw_payload({**required,capture.UNAUTHENTICATED_AP_COMMAND:"Total number of connected auto APs: 0\n"})
    assert capture.derive_unauthenticated_ap_report(empty)=={"status":"observed","reason":None,"items":[]}
    foreign=json.dumps({**required,"display unauthorized":"unexpected"},sort_keys=True,separators=(",",":")).encode()
    with pytest.raises(ValueError):
        _verify_native_base_return_projection(fact,foreign,**options)


@pytest.mark.parametrize("failure", ["timeout", "cancelled_during_timeout", "internal_error"])
def test_optional_connection_record_failure_preserves_exact_prefix(monkeypatch, failure):
    from netmiko.exceptions import ReadTimeout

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
    stop = Event()

    class Session:
        host = "192.0.2.10"

        def __init__(self):
            self.commands = []

        def send_command_timing(self, command, **kwargs):
            self.commands.append(command)
            if command == capture.CONNECTION_RECORD_COMMAND:
                if failure == "internal_error":
                    raise RuntimeError("synthetic session error")
                if failure == "cancelled_during_timeout":
                    stop.set()
                raise ReadTimeout("synthetic connection-record timeout")
            return outputs[command]

    session = Session()
    writes = []
    def collect():
        return capture.capture_native_ac_fit_ap_resources(
            capture.IntegerAcResourceCapture(8, 2, 3, 4, 5, "PRIMARY", session.host),
            session=session, budget=ResourceBudget(),
            sample=lambda: ResourceSample(ResourceBudget().disk_soft_bytes + 1), stop=stop,
            persist_raw=lambda payload, stamp: writes.append((payload, stamp)),
        )

    if failure == "cancelled_during_timeout":
        with pytest.raises(InterruptedError, match="cancelled"):
            collect()
    elif failure == "internal_error":
        with pytest.raises(RuntimeError, match="synthetic session error"):
            collect()
    else:
        result = collect()
        assert len(result.resources) == 1
        assert result.resources[0]["ap_name"] == "AP-01"
        assert "connection_record_status" not in result.resources[0]

    assert session.commands == [*capture.FIT_AP_RESOURCE_COMMANDS, capture.CONNECTION_RECORD_COMMAND]
    assert len(writes) == 1
    assert json.loads(writes[0][0]) == outputs


def test_required_command_timeout_still_aborts_capture(monkeypatch):
    from netmiko.exceptions import ReadTimeout

    monkeypatch.setattr(capture, "runtime_mode", lambda: RuntimeMode.DESKTOP)

    class Session:
        host = "192.0.2.10"

        def send_command_timing(self, command, **kwargs):
            raise ReadTimeout(f"synthetic required timeout: {command}")

    with pytest.raises(ReadTimeout, match="synthetic required timeout"):
        capture.capture_native_ac_fit_ap_resources(
            capture.IntegerAcResourceCapture(8, 2, 3, 4, 5, "PRIMARY", Session.host),
            session=Session(), budget=ResourceBudget(),
            sample=lambda: ResourceSample(ResourceBudget().disk_soft_bytes + 1), stop=Event(),
        )


def test_connection_record_envelopes_keep_legacy_raw_compatible_and_classify_optional_output():
    import json
    from datetime import datetime, timezone

    required = {
        "display wlan ap all": "AP name APID State Model Serial ID Group name Online time\nAP-01 1 R/M WA6624X SN-01 default 1:00:00\n",
        "display wlan ap all address": "AP name IP address MAC address\nAP-01 192.0.2.41 0011-2233-4455\n",
        "display wlan ap all radio": "AP name RID State Channel BW Usage TxPower Clients\nAP-01 1 Up 149 40 27 17 0\n",
    }
    stamp = int(datetime(2026, 12, 24, 10, 5, tzinfo=timezone.utc).timestamp() * 1_000_000_000)
    old_payload = capture._raw_payload(required)
    assert capture.complete_ac_resource_envelope(json.loads(old_payload))
    old_rows = capture._resource_rows(required, 4, stamp)
    assert "connection_record_status" not in old_rows[0]
    assert capture.derive_unauthenticated_ap_report(old_payload)["reason"] == "not_captured"

    command = capture.CONNECTION_RECORD_COMMAND
    observed = {**required, command: "AP name IP address State Time\nAP-01 192.0.2.41 Run 12-24 10:00:00\n"}
    observed_rows = capture._resource_rows(observed, 4, stamp)
    assert observed_rows[0]["connection_record_status"] == "observed"
    assert observed_rows[0]["resolved_time"] == "2026-12-24 10:00:00"
    for output, status in (("% Unrecognized command", "unsupported_or_rejected"), ("prompt only", "unparseable")):
        rows = capture._resource_rows({**required, command: output}, 4, stamp)
        assert rows[0]["connection_record_status"] == status
        assert "connection_state" not in rows[0]
