from __future__ import annotations

from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]

MAIN_H3C_CLI_MODULES = (
    "src/netconsole/services/h3c_ac_collect_service.py",
    "src/netconsole/services/h3c_collect_service.py",
    "src/netconsole/services/h3c_optical_refresh_service.py",
    "src/netconsole/services/online_mr_collector.py",
    "src/netconsole/services/file_transfer_service.py",
    "src/netconsole/services/rail_transit/trackside_optical_collection.py",
    "src/netconsole/services/rail_transit/switch_vendor_sample_job.py",
)


def test_h3c_cli_collectors_use_the_shared_compatibility_entrypoint() -> None:
    for relative_path in MAIN_H3C_CLI_MODULES:
        source = (ROOT / relative_path).read_text(encoding="utf-8")
        assert "netmiko_connection.ConnectHandler" in source, relative_path
    assert "SSHClient(" not in source, relative_path


def test_car_network_cli_compatibility_wrapper_delegates_to_shared_factory() -> None:
    source = (
        ROOT / "src" / "netconsole" / "services" / "rail_transit"
        / "car_network_diagnostic.py"
    ).read_text(encoding="utf-8")

    assert "from netconsole.services.netmiko_connection import" in source
    assert "ssh_connection_context(" in source
    assert "return connect_handler(**kwargs)" in source
    assert "paramiko.SSHClient(" not in source


def test_direct_paramiko_clients_are_limited_to_infrastructure_and_interactive_terminal() -> None:
    direct_clients = sorted(
        path.relative_to(ROOT).as_posix()
        for path in ROOT.joinpath("src", "netconsole").rglob("*.py")
        if "paramiko.SSHClient(" in path.read_text(encoding="utf-8")
    )

    assert direct_clients == [
        "src/netconsole/services/external_terminal.py",
        "src/netconsole/services/file_transfer_service.py",
        "src/netconsole/services/site_ssh_relay.py",
        "src/netconsole/services/ssh_tunnel.py",
        "src/netconsole/services/terminal_transport_io.py",
        "src/netconsole/services/terminal_transports.py",
    ]

    terminal_directory = ROOT / "src" / "netconsole" / "services"
    terminal_io = (terminal_directory / "terminal_transport_io.py").read_text(encoding="utf-8")
    terminal_source = (terminal_directory / "terminal_transports.py").read_text(encoding="utf-8")
    assert ".invoke_shell(" in terminal_io
    for source in (terminal_io, terminal_source):
        assert "paramiko.SSHClient()" in source
        assert "send_command" not in source
        assert "RESTRICTED_READONLY" not in source
