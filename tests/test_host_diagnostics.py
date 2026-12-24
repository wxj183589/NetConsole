from types import SimpleNamespace

import pytest

from netconsole.services.network_tools import host_diagnostics


@pytest.mark.parametrize(
    ("kind", "target", "program", "args"),
    [
        ("traceroute", "127.0.0.1", "tracert.exe", ["-d", "-h", "12", "-w", "500", "127.0.0.1"]),
        ("dns", "localhost", "nslookup.exe", ["-timeout=2", "-retry=1", "localhost."]),
        ("single_ping", "127.0.0.1", "ping.exe", ["-4", "-n", "1", "-w", "1000", "127.0.0.1"]),
        ("single_ping", "::1", "ping.exe", ["-6", "-n", "1", "-w", "1000", "::1"]),
        ("interfaces", "local", "ipconfig.exe", ["/all"]),
        ("wireless_scan", "local", "netsh.exe", ["wlan","show","networks","mode=bssid"]),
    ],
)
def test_diagnostic_uses_fixed_system_program(monkeypatch, kind, target, program, args):
    monkeypatch.setattr(host_diagnostics, "os", SimpleNamespace(name="nt", environ={}))
    monkeypatch.setattr(host_diagnostics.Path, "is_file", lambda _: True)

    def run(argv, **options):
        assert argv[0].endswith(program)
        assert argv[1:] == args
        assert options["timeout"] == 25
        return SimpleNamespace(stdout=b"fixture output")

    monkeypatch.setattr(host_diagnostics.subprocess, "run", run)
    assert host_diagnostics.run_host_diagnostic(kind, target) == "fixture output"


@pytest.mark.parametrize(("kind", "target"), [("interfaces", "remote"), ("wireless_scan", "remote"), ("traceroute", "127.0.0.0/24"), ("dns", "-option"), ("dns", "a.example b.example")])
def test_diagnostic_rejects_extra_targets_and_options(kind, target):
    with pytest.raises(ValueError):
        host_diagnostics.run_host_diagnostic(kind, target)

def test_iperf_client_uses_only_bundled_tool_and_fixed_bounded_arguments(monkeypatch,tmp_path):
    from netconsole.core import runtime_environment
    monkeypatch.setattr(runtime_environment,"app_root",lambda:tmp_path)
    monkeypatch.setattr(host_diagnostics,"os",SimpleNamespace(name="nt",environ={}))
    target="127.0.0.1:5201"
    with pytest.raises(ValueError,match="缺少"):
        host_diagnostics.host_diagnostic_command("iperf_client",target)
    binary=tmp_path/"resources/tools/windows-x64/iperf3/iperf3.exe"
    binary.parent.mkdir(parents=True)
    binary.touch()
    assert host_diagnostics.host_diagnostic_command("iperf_client",target)==[
        str(binary),"-c","127.0.0.1","-p","5201","-i","1","-t","3","--forceflush","-P","1","-b","1M","-l","16K",
    ]
    for invalid in ("localhost:5201","0.0.0.0:5201","224.0.0.1:5201","255.255.255.255:5201","127.0.0.1:0","127.0.0.1:65536","127.0.0.1:5201 -t 999","127.0.0.1:5201:1"):
        with pytest.raises(ValueError):
            host_diagnostics.host_diagnostic_command("iperf_client",invalid)


def test_repeat_ping_uses_fixed_single_target_and_bounded_count(monkeypatch):
    monkeypatch.setattr(host_diagnostics, "os", SimpleNamespace(name="nt", environ={}))
    monkeypatch.setattr(host_diagnostics.Path, "is_file", lambda _: True)
    assert host_diagnostics.host_diagnostic_command("repeat_ping","::1",count=10)[1:]==["-6","-n","10","-w","1000","::1"]
    assert host_diagnostics.host_diagnostic_command("repeat_ping","127.0.0.1",count=2)[1:]==["-4","-n","2","-w","1000","127.0.0.1"]
    for count in (None,True,1,11,2.5,"4"):
        with pytest.raises(ValueError):
            host_diagnostics.host_diagnostic_command("repeat_ping","127.0.0.1",count=count)
    for target in ("127.0.0.0/24","127.0.0.1 -n 9","255.255.255.255","224.0.0.1","::","fe80::1%1"):
        with pytest.raises(ValueError):
            host_diagnostics.host_diagnostic_command("repeat_ping",target,count=4)
