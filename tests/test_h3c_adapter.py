from __future__ import annotations

from netconsole.adapters.h3c.h3c_command_profile import H3cAcCommandProfile
from netconsole.adapters.h3c.h3c_interface_parser import classify_interface, normalize_interface
from netconsole.adapters.h3c.h3c_parser import H3CParser
from netconsole.models.device import Device
from netconsole.models.device_detail import identify_device_platform
from netconsole.utils.text_encoding import safe_decode


def test_safe_decode_reads_gb2312_chinese_description():
    assert safe_decode("Description: To_广播系统".encode("gb2312")) == "Description: To_广播系统"


def test_normalize_interface_supports_h3c_logical_management_and_aliases():
    assert normalize_interface("M-GigabitEthernet0/0/0") == "M-GigabitEthernet0/0/0"
    assert normalize_interface("InLoopBack0") == "InLoopBack0"
    assert normalize_interface("GE2/0/48") == "GigabitEthernet2/0/48"
    assert classify_interface("InLoopBack0") == "loopback"
    assert classify_interface("M-GigabitEthernet0/0/0") == "physical"


def test_ac_persist_auto_ap_commands_include_save_force_only_in_action_profile():
    device = Device(device_type="AC", device_vendor="H3C")
    facts = identify_device_platform(
        vendor="H3C",
        device_type="AC",
        software_version="H3C Comware Software, Version 9.1.081, Release 1615P01",
    )
    profile = H3cAcCommandProfile(device, platform_facts=facts)

    assert profile.persist_auto_ap_commands == (
        "system-view",
        "wlan auto-ap persistent all",
        "save force",
        "return",
        "quit",
    )
    assert "save force" not in profile.fit_ap_resource_commands
    assert "save force" not in profile.enable_ap_remote_login_commands
    assert "display wlan ap all radio verbose filter bbssid" in profile.fit_ap_resource_commands
    assert profile.fit_ap_resource_commands[5:7] == (
        "display wlan ap all connection-record",
        "display wlan ap all radio type",
    )
    assert profile.fit_ap_detail_commands[4] == "display wlan ap all radio verbose filter bbssid"
    assert "display wlan ap-group" in profile.fit_ap_resource_commands
    assert "display wlan ap-group" not in profile.fit_ap_detail_commands
    assert profile.fit_ap_detail_commands == tuple(
        command
        for command in profile.fit_ap_resource_commands
        if command not in {"display wlan ap unauthenticated", "display wlan ap-group"}
    )


def test_v5_profile_skips_unsupported_ac_overview_without_skipping_ap_inventory():
    device = Device(device_type="AC", device_vendor="H3C")
    facts = identify_device_platform(
        vendor="H3C",
        device_type="AC",
        software_version="H3C Comware Software, Version 5.20, Release R1517",
    )
    profile = H3cAcCommandProfile(device, platform_facts=facts)

    assert profile.fit_ap_resource_commands[:4] == (
        "screen-length disable",
        "display wlan ap all",
        "display wlan ap all address",
        "display wlan ap all radio",
    )
    assert profile.ac_info_commands == ("screen-length disable",)
    assert {"cpu_usage", "memory", "device", "https_port"}.issubset(
        profile.unsupported_capabilities
    )
    assert "display wlan ap-model" in profile.fit_ap_resource_commands


def test_v7_profile_does_not_add_v5_ap_model_command():
    device = Device(device_type="AC", device_vendor="H3C")
    facts = identify_device_platform(
        vendor="H3C",
        device_type="AC",
        software_version="H3C Comware Software, Version 7.1.070, Release 3507P12",
    )
    profile = H3cAcCommandProfile(device, platform_facts=facts)

    assert "display wlan ap-model" not in profile.fit_ap_resource_commands


def test_parser_interfaces_keep_management_ports_and_chinese_descriptions():
    rows = H3CParser().parse_interfaces(
        """
InLoopBack0
Current state: UP
Line protocol state: UP
Description: To_广播系统
M-GigabitEthernet0/0/0
Current state: UP
Line protocol state: UP
"""
    )

    assert [row["interface_name"] for row in rows] == ["InLoopBack0", "M-GigabitEthernet0/0/0"]
    assert rows[0]["description"] == "To_广播系统"


def test_parser_optical_returns_unified_structure():
    rows = H3CParser().parse_optical(
        """
GigabitEthernet1/0/1 transceiver information:
  Serial Number          : OPT-SN-001
  Wavelength(nm)         : 1310
  Status                 : Normal
GigabitEthernet1/0/1 transceiver diagnostic information:
  Current diagnostic parameters:
    Temp.(C)   Voltage(V)  Bias(mA)  RX power(dBm)  TX power(dBm)
    38         3.28        17.50     -7.34          -6.09
"""
    )

    row = rows[0]
    assert row["interface_name"] == "GigabitEthernet1/0/1"
    assert row["serial"] == "OPT-SN-001"
    assert row["rx_power"] == -7.34
    assert row["tx_power"] == -6.09
    assert row["temperature"] == 38.0
    assert row["voltage"] == 3.28
    assert row["bias"] == 17.5
    assert row["alarm_status"] == "normal"


def test_parser_lldp_normalizes_mac_and_interfaces():
    rows = H3CParser().parse_lldp(
        """
Local Interface Chassis ID      Port ID                         System Name
GE0/0/1         bc9c-c501-6684  XGE1/0/49                       CORE
""",
        "",
    )

    assert rows[0]["local_interface"] == "GigabitEthernet0/0/1"
    assert rows[0]["neighbor_interface"] == "Ten-GigabitEthernet1/0/49"
    assert rows[0]["neighbor_mac"] == "bc:9c:c5:01:66:84"
