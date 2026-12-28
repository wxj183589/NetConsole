from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path

import pytest

from netconsole.core.paths import PathResolver
from netconsole.models.device import DEVICE_TYPES, Device
from netconsole.models.device_detail import (
    identify_device_platform,
    normalize_device_role,
)
from netconsole.services import device_command_profile_service
from netconsole.services.device_command_profile_service import (
    DEVICE_CONFIG_SAVE_FORCE_CAPABILITY_ID,
    DEVICE_INVENTORY_OPERATION_ID,
    DEVICE_SFTP_ENABLE_OPERATION_ID,
    DeviceCommandProfileError,
    DeviceCommandProfileNotFound,
    build_cli_ping_command,
    build_interface_transceiver_command,
    device_cli_output_is_unsupported,
    device_command_profile_path,
    default_device_inventory_profile,
    load_device_command_profiles,
    resolve_device_command_profile,
    bind_device_sftp_enable_commands,
    resolve_device_inventory_profile,
    resolve_device_operation_profile,
    resolve_device_sftp_enable_profile,
    resolve_device_capability_commands,
    resolve_device_controlled_write_capability,
    resolve_h3c_capability,
)
from scripts.maintenance.audit_commands import (
    load_device_profile_commands,
    matches_profile_command,
)


RESOURCE_PATH = Path(__file__).parents[1] / "resources" / "device_command_profiles.json"
EXPECTED_COMMANDS = (
    "screen-length disable",
    "display current-configuration | include sysname",
    "display version",
    "display device",
    "display device manuinfo",
    "display boot-loader",
    "display interface",
    "display transceiver interface",
    "display transceiver manuinfo interface",
    "display transceiver diagnosis interface",
    "display lldp neighbor-information list",
    "display lldp neighbor-information verbose",
)
EXPECTED_MR_COMMANDS = (
    "screen-length disable",
    "display current-configuration | include sysname",
    "display version",
    "display device",
    "display device manuinfo",
    "display boot-loader",
    "display interface",
)


def test_device_inventory_profile_preserves_verified_command_order() -> None:
    profile = default_device_inventory_profile()

    assert profile.operation_id == DEVICE_INVENTORY_OPERATION_ID
    assert profile.profile_id == "h3c.comware.switch.generic.device-inventory.v1"
    assert profile.profile_version == 1
    assert profile.compatibility == "generic_read_only"
    assert profile.risk == "read_only"
    assert profile.fixture_versions == ("7.1.070",)
    assert profile.real_device_status == "real_device_pending"
    assert profile.commands == EXPECTED_COMMANDS
    assert [step.order for step in profile.steps] == list(range(10, 121, 10))
    assert len({step.step_id for step in profile.steps}) == len(profile.steps)
    assert len({step.selector for step in profile.steps}) == len(profile.steps)
    assert all(
        step.parser_contract
        and step.dto_contract
        and step.risk == "read_only"
        and step.guard_context == DEVICE_INVENTORY_OPERATION_ID
        and step.verification_evidence
        for step in profile.steps
    )


@pytest.mark.parametrize(
    ("vendor", "role", "platform"),
        (
            ("Huawei", "switch", "vrp"),
            ("H3C", "router", "comware"),
        ("H3C", "switch", "unknown"),
        ("", "switch", "comware"),
    ),
)
def test_profile_resolution_fails_closed_without_h3c_fallback(
    vendor: str,
    role: str,
    platform: str,
) -> None:
    with pytest.raises(DeviceCommandProfileNotFound):
        resolve_device_command_profile(
            operation_id=DEVICE_INVENTORY_OPERATION_ID,
            vendor=vendor,
            role=role,
            platform=platform,
        )


def test_unknown_comware_version_uses_only_explicit_generic_read_only_profile() -> None:
    profile = resolve_device_command_profile(
        operation_id=DEVICE_INVENTORY_OPERATION_ID,
        vendor="H3C",
        role="switch",
        platform="comware",
        software_version="Comware V9",
    )

    assert profile.selector.software_version == "*"
    assert profile.compatibility == "generic_read_only"
    assert "v9" not in profile.profile_id


def test_command_audit_recognizes_profiles_by_exact_command_only() -> None:
    commands = load_device_profile_commands()

    assert matches_profile_command("display interface", commands)
    assert not matches_profile_command(
        "display interface GigabitEthernet1/0/1",
        commands,
    )


def test_device_types_keep_cloud_ap_and_mobile_router_roles_distinct() -> None:
    assert "MR" in DEVICE_TYPES
    assert normalize_device_role("MR") == "mobile_router"
    assert normalize_device_role("Cloud-AP") == "access_point"
    assert normalize_device_role("FAT-AP") == "access_point"


def test_device_resolution_accepts_h3c_and_zte_supported_roles() -> None:
    h3c_switch = Device(name="SW", device_vendor="H3C", device_type="SW")
    assert resolve_device_inventory_profile(h3c_switch).selector.platform == "comware"
    h3c_ac = Device(
        name="251-无线控制器-主",
        device_vendor="H3C",
        device_type="AC",
    )
    ac_profile = resolve_device_inventory_profile(h3c_ac)
    ac_facts = identify_device_platform(
        vendor=h3c_ac.device_vendor,
        device_type=h3c_ac.device_type,
    )
    assert ac_facts.platform == "comware"
    assert ac_facts.source == "verified_command_profile_selector"
    assert ac_profile.selector.role == "wireless_controller"
    assert (
        ac_profile.profile_id
        == "h3c.comware.wireless_controller.generic.device-inventory.v1"
    )
    assert ac_profile.commands == EXPECTED_COMMANDS
    h3c_mr = Device(name="MR", device_vendor="H3C", device_type="MR")
    mr_profile = resolve_device_inventory_profile(h3c_mr)
    assert mr_profile.selector.role == "mobile_router"
    assert mr_profile.profile_id == "h3c.comware.mobile_router.generic.device-inventory.v1"
    zte_profile = resolve_device_inventory_profile(
        Device(name="ZTE-SW", device_vendor="ZTE", device_type="SW")
    )
    assert zte_profile.selector.platform == "zxr10"
    assert zte_profile.selector.role == "switch"

    with pytest.raises(DeviceCommandProfileNotFound, match="仅支持 H3C"):
        resolve_device_inventory_profile(
            Device(name="HW", device_vendor="Huawei", device_type="SW")
        )
    with pytest.raises(DeviceCommandProfileNotFound, match="不支持当前设备角色"):
        resolve_device_inventory_profile(
            Device(name="AP", device_vendor="H3C", device_type="Cloud-AP")
        )
    conflicting_facts = identify_device_platform(
        vendor="H3C",
        device_type="SW",
        software_version="Huawei Versatile Routing Platform VRP V8",
    )
    with pytest.raises(DeviceCommandProfileNotFound, match="Comware"):
        resolve_device_inventory_profile(
            h3c_switch, platform_facts=conflicting_facts
        )


@pytest.mark.parametrize("release", ("R1608P01", "R2619P08", "R9999P99"))
def test_h3c_comware_v7_releases_share_the_same_family_profile(release: str) -> None:
    device = Device(name="AC", device_vendor="H3C", device_type="AC")
    version = f"H3C Comware Software, Version 7.1.064, Release {release}"

    facts = identify_device_platform(
        vendor=device.device_vendor,
        device_type=device.device_type,
        software_version=version,
    )
    profile = resolve_device_inventory_profile(device, platform_facts=facts)
    capability = resolve_h3c_capability(
        device,
        "wlan_ap_all",
        software_version=version,
    )

    assert facts.software_major == "V7"
    assert facts.software_release == release
    assert profile.profile_id == "h3c.comware.wireless_controller.generic.device-inventory.v1"
    assert capability.family_id == "h3c_comware_v7_wireless_controller"


@pytest.mark.parametrize(
    "alias",
    ("wireless_controller", "wireless_ac", "wlan_controller", "controller", "ac"),
)
def test_h3c_wireless_controller_role_aliases_are_centralized(alias: str) -> None:
    device = Device(name="AC", device_vendor="H3C", device_type=alias)
    software_version = "H3C Comware Software, Version 7.1.070, Release R7756P20"

    assert normalize_device_role(alias, vendor="H3C", platform="Comware") == "wireless_controller"
    assert resolve_device_inventory_profile(device).selector.role == "wireless_controller"
    assert resolve_h3c_capability(
        device,
        "wlan_ap_radio",
        software_version=software_version,
    ).role == "wireless_controller"


def test_command_profile_resolver_normalizes_h3c_role_alias_with_identity_context() -> None:
    profile = resolve_device_command_profile(
        operation_id=DEVICE_INVENTORY_OPERATION_ID,
        vendor="H3C",
        role="wireless_ac",
        platform="Comware",
        software_version="Version 7.1.064, Release R2619P08",
    )

    assert profile.selector.role == "wireless_controller"


@pytest.mark.parametrize("vendor", ("Huawei", "ZTE"))
def test_ambiguous_controller_alias_is_not_global(vendor: str) -> None:
    assert normalize_device_role("controller", vendor=vendor, platform="unknown") == "unknown"


def test_h3c_controller_alias_requires_h3c_comware_context() -> None:
    assert normalize_device_role("controller") == "unknown"
    assert normalize_device_role("controller", vendor="H3C", platform="Comware") == "wireless_controller"


def test_release_override_precedes_h3c_comware_v7_family_fallback(tmp_path: Path) -> None:
    payload = json.loads(RESOURCE_PATH.read_text(encoding="utf-8"))
    generic = next(
        profile
        for profile in payload["profiles"]
        if profile["profile_id"] == "h3c.comware.wireless_controller.generic.device-inventory.v1"
    )
    override = deepcopy(generic)
    override["profile_id"] = "h3c.comware.wireless_controller.r1608p01.device-inventory.v2"
    override["profile_version"] = 2
    override["selector"]["software_version"] = "R1608P01"
    override["compatibility"] = "fixture_verified"
    override["verification"]["fixture_versions"] = [
        "Version 7.1.064, Release 1608P01"
    ]
    payload["profiles"].append(override)
    resources = tmp_path / "resources"
    resources.mkdir()
    (resources / RESOURCE_PATH.name).write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    paths = PathResolver(app_root=tmp_path, data_root=tmp_path / "runtime")
    device = Device(name="AC", device_vendor="H3C", device_type="wireless_controller")

    exact = resolve_device_inventory_profile(
        device,
        software_version="Version 7.1.064, Release 1608P01",
        paths=paths,
    )
    family = resolve_device_inventory_profile(
        device,
        software_version="Version 7.1.064, Release 2619P08",
        paths=paths,
    )

    assert exact.selector.software_version == "R1608P01"
    assert exact.profile_id.endswith("r1608p01.device-inventory.v2")
    assert family.selector.software_version == "*"
    assert family.profile_id == "h3c.comware.wireless_controller.generic.device-inventory.v1"


def test_h3c_comware_v7_unknown_release_resolves_family_sftp_and_binds_commands() -> None:
    device = Device(name="AC", device_vendor="H3C", device_type="wireless_ac")
    profile = resolve_device_sftp_enable_profile(
        device,
        software_version="Version 7.1.064, Release R9999P99",
    )

    assert profile.selector.software_version == "V7"
    assert bind_device_sftp_enable_commands(profile, username="netconsole-admin")[1] == "sftp server enable"


def test_h3c_comware_v9_actual_release_resolves_wireless_capability() -> None:
    device = Device(name="AC", device_vendor="H3C", device_type="AC")
    version = "H3C Comware Software, Version 9.1.081, Release 1615P01"

    facts = identify_device_platform(
        vendor=device.device_vendor,
        device_type=device.device_type,
        software_version=version,
    )
    capability = resolve_h3c_capability(
        device,
        "wlan_ap_all",
        software_version=version,
    )

    assert facts.platform == "comware"
    assert facts.software_major == "V9"
    assert facts.software_release == "R1615P01"
    assert capability.family_id == "h3c_comware_v9_wireless_controller"
    assert capability.commands == ("display wlan ap all",)


@pytest.mark.parametrize(
    ("device_type", "version", "expected_role", "expected_profile"),
    (
        (
            "AC",
            "H3C Comware Software, Version 7.1.070, Release R7756P20",
            "wireless_controller",
            "h3c.comware.v7.wireless_controller.config-save-force.v1",
        ),
        (
            "AC",
            "H3C Comware Software, Version 9.1.081, Release 1615P01",
            "wireless_controller",
            "h3c.comware.v9.wireless_controller.config-save-force.v1",
        ),
        (
            "SW",
            "H3C Comware Software, Version 7.1.070, Release R7756P20",
            "switch",
            "h3c.comware.v7.switch.config-save-force.v1",
        ),
        (
            "SW",
            "H3C Comware Software, Version 9.1.081, Release 1615P01",
            "switch",
            "h3c.comware.v9.switch.config-save-force.v1",
        ),
        (
            "MR",
            "H3C Comware Software, Version 7.1.070, Release R7756P20",
            "mobile_router",
            "h3c.comware.v7.mobile_router.config-save-force.v1",
        ),
        (
            "MR",
            "H3C Comware Software, Version 9.1.081, Release 1615P01",
            "mobile_router",
            "h3c.comware.v9.mobile_router.config-save-force.v1",
        ),
    ),
)
def test_save_force_controlled_write_profile_is_explicit_for_supported_h3c_roles(
    device_type: str,
    version: str,
    expected_role: str,
    expected_profile: str,
) -> None:
    profile = resolve_device_controlled_write_capability(
        Device(name="AC", device_vendor="H3C", device_type=device_type),
        DEVICE_CONFIG_SAVE_FORCE_CAPABILITY_ID,
        software_version=version,
    )

    assert profile.profile_id == expected_profile
    assert profile.capability_id == DEVICE_CONFIG_SAVE_FORCE_CAPABILITY_ID
    assert profile.vendor == "H3C"
    assert profile.role == expected_role
    assert profile.platform == "comware"
    assert profile.commands == ("save force",)
    assert profile.risk == "controlled_write"


@pytest.mark.parametrize(
    ("vendor", "device_type", "version"),
    (
        ("H3C", "AC", "H3C Comware Software, Version 5.2.1"),
        ("H3C", "AC", None),
        ("H3C", "Cloud-AP", "H3C Comware Software, Version 7.1.070"),
        ("H3C", "Other", "H3C Comware Software, Version 7.1.070"),
        ("ZTE", "SW", "ZTE Version 7.1.070"),
    ),
)
def test_save_force_controlled_write_profile_fails_closed_for_unregistered_devices(
    vendor: str,
    device_type: str,
    version: str | None,
) -> None:
    with pytest.raises(DeviceCommandProfileNotFound, match="未注册受控写入"):
        resolve_device_controlled_write_capability(
            Device(name="device", device_vendor=vendor, device_type=device_type),
            DEVICE_CONFIG_SAVE_FORCE_CAPABILITY_ID,
            software_version=version,
        )


def test_save_force_controlled_write_profile_rejects_unregistered_capability() -> None:
    with pytest.raises(DeviceCommandProfileNotFound, match="未注册受控写入"):
        resolve_device_controlled_write_capability(
            Device(name="AC", device_vendor="H3C", device_type="AC"),
            "config.unknown_write",
            software_version="H3C Comware Software, Version 7.1.070",
        )


def test_h3c_capability_without_software_fact_does_not_default_to_v7() -> None:
    with pytest.raises(DeviceCommandProfileNotFound, match="H3C_COMWARE_MAJOR_UNRESOLVED"):
        resolve_h3c_capability(
            Device(name="AC", device_vendor="H3C", device_type="AC"),
            "wlan_ap_all",
        )


def test_h3c_comware_v5_resolves_only_wireless_controller_read_only_capabilities() -> None:
    device = Device(name="AC", device_vendor="H3C", device_type="AC")
    version = "H3C Comware Software, Version 5.2.1, Release R0001P01"

    required = resolve_h3c_capability(device, "wlan_ap_all", software_version=version)
    optional = resolve_h3c_capability(device, "wlan_ap_unauthenticated", software_version=version)

    assert required.family_id == "h3c_comware_v5_wireless_controller"
    assert required.commands == ("display wlan ap all",)
    assert required.optional is False
    assert optional.optional is True
    with pytest.raises(DeviceCommandProfileNotFound, match="Comware V5 未登记"):
        resolve_h3c_capability(device, "cpu_usage", software_version=version)
    with pytest.raises(DeviceCommandProfileNotFound, match="仅接入无线控制器"):
        resolve_h3c_capability(
            Device(name="Switch", device_vendor="H3C", device_type="switch"),
            "wlan_ap_all",
            software_version=version,
        )


def test_h3c_comware_v7_unknown_role_does_not_fallback_to_switch() -> None:
    device = Device(name="unknown", device_vendor="H3C", device_type="controller-unknown")

    with pytest.raises(DeviceCommandProfileNotFound, match="supported role"):
        resolve_h3c_capability(
            device,
            "wlan_ap_all",
            software_version="H3C Comware Software, Version 7.1.064, Release R2619P08",
        )


def test_h3c_sftp_enable_uses_provisional_family_when_cli_version_is_missing() -> None:
    device = Device(name="AC", device_vendor="H3C", device_type="wireless_controller")

    profile = resolve_device_sftp_enable_profile(device)
    assert profile.profile_id == "h3c.comware.wireless_controller.family.sftp-enable.v1"
    assert profile.compatibility == "family_compatible"


@pytest.mark.parametrize("vendor", ("Huawei", "ZTE"))
def test_non_h3c_vendor_cannot_use_h3c_sftp_family(vendor: str) -> None:
    with pytest.raises(DeviceCommandProfileNotFound, match="仅支持 H3C"):
        resolve_device_sftp_enable_profile(
            Device(name="device", device_vendor=vendor, device_type="SW"),
            software_version="Version 7.1.064, Release R9999P99",
        )


def test_zte_switch_command_profile_uses_show_commands_and_candidates() -> None:
    device = Device(name="ZTE-SW", device_vendor="中兴", device_type="SW")
    profile = resolve_device_inventory_profile(device)
    assert profile.profile_id == "zte.zxr10.switch.generic.device-inventory.v3"
    assert profile.commands == (
        "show version",
        "show interface brief",
        "show running-config switchvlan",
        "show vlan",
        "show opticalinfo brief",
        "show lldp neighbor brief",
        "show lldp entry",
    )
    assert resolve_device_capability_commands(device, "version") == ("show version",)
    assert resolve_device_capability_commands(device, "interface_brief") == (
        "show interface brief",
    )
    assert resolve_device_capability_commands(device, "switchvlan_config") == (
        "show running-config switchvlan",
    )
    assert resolve_device_capability_commands(device, "vlan_table") == (
        "show vlan",
    )
    assert resolve_device_capability_commands(device, "optical_brief") == (
        "show opticalinfo brief",
    )
    assert resolve_device_capability_commands(device, "lldp_summary") == (
        "show lldp neighbor brief",
    )
    assert resolve_device_capability_commands(device, "lldp_detail") == (
        "show lldp entry",
    )
    assert profile.real_device_status == "real_device_verified"
    assert {
        step.step_id: step.verification_status for step in profile.steps
    } == {
        "device.version.collect": "field_verified",
        "device.interface-brief.collect": "field_verified",
        "device.switchvlan-config.collect": "field_verified",
        "device.vlan-table.collect": "field_verified",
        "device.optical-brief.collect": "field_verified",
        "device.lldp-summary.collect": "field_verified",
        "device.lldp-detail.collect": "field_verified",
    }
    for capability in (
        "session_prepare",
        "hardware",
        "serial_number",
        "running_config",
        "startup_config",
        "flash_root",
    ):
        with pytest.raises(DeviceCommandProfileNotFound):
            resolve_device_capability_commands(device, capability)

    assert (
        build_interface_transceiver_command(device, "xgei-0/1/1/2")
        == "show opticalinfo xgei-0/1/1/2"
    )
    with pytest.raises(DeviceCommandProfileNotFound, match="不接入通用 CLI Ping"):
        build_cli_ping_command(device, "192.0.2.1")


@pytest.mark.parametrize(
    "output",
    (
        "Unrecognized command",
        "% Invalid input detected at '^' marker.",
        "Invalid command",
    ),
)
def test_zte_cli_error_patterns_fail_closed(output: str) -> None:
    device = Device(name="ZTE-SW", device_vendor="ZTE", device_type="SW")

    assert device_cli_output_is_unsupported(device, output) is True


def test_mobile_router_inventory_profile_uses_core_read_only_contract() -> None:
    profile = resolve_device_command_profile(
        operation_id=DEVICE_INVENTORY_OPERATION_ID,
        vendor="H3C",
        role="mobile_router",
        platform="comware",
    )

    assert profile.profile_id == "h3c.comware.mobile_router.generic.device-inventory.v1"
    assert profile.selector.software_version == "*"
    assert profile.compatibility == "generic_read_only"
    assert profile.risk == "read_only"
    assert profile.commands == EXPECTED_MR_COMMANDS
    assert [step.order for step in profile.steps] == list(range(10, 71, 10))
    assert all(step.guard_context == DEVICE_INVENTORY_OPERATION_ID for step in profile.steps)


def test_h3c_mobile_router_platform_inference_is_scoped() -> None:
    h3c_mr = identify_device_platform(vendor="H3C", device_type="MR")
    huawei_mr = identify_device_platform(vendor="Huawei", device_type="MR")
    cloud_ap = identify_device_platform(vendor="H3C", device_type="Cloud-AP")

    assert h3c_mr.role == "mobile_router"
    assert h3c_mr.platform == "comware"
    assert h3c_mr.confidence == "medium"
    assert huawei_mr.role == "mobile_router"
    assert huawei_mr.platform == "unknown"
    assert cloud_ap.role == "access_point"
    assert cloud_ap.platform == "unknown"


def test_unified_loader_exposes_v7_and_family_sftp_profiles_for_supported_roles() -> None:
    profiles = load_device_command_profiles()
    sftp = [profile for profile in profiles if profile.operation_id == DEVICE_SFTP_ENABLE_OPERATION_ID]

    v7 = [profile for profile in sftp if profile.selector.software_version == "V7"]
    family = [profile for profile in sftp if profile.selector.software_version == "*"]

    assert len(sftp) == 6
    assert {profile.selector.role for profile in sftp} == {"switch", "wireless_controller", "mobile_router"}
    assert len(v7) == 3
    assert len(family) == 3
    assert all(profile.risk == "controlled_write" for profile in sftp)
    assert all(profile.compatibility == "fixture_verified" for profile in v7)
    assert all(profile.compatibility == "family_compatible" for profile in family)
    assert all(profile.real_device_status == "real_device_pending" for profile in sftp)
    assert all(profile.commands[2] == "ssh user {username} service-type all authentication-type any" for profile in sftp)


@pytest.mark.parametrize("device_type", ("SW", "AC", "MR"))
def test_sftp_operation_resolves_supported_h3c_roles_only(device_type: str) -> None:
    device = Device(name="device", device_vendor="H3C", device_type=device_type)
    profile = resolve_device_sftp_enable_profile(device, software_version="Comware V7")
    dispatched = resolve_device_operation_profile(
        device,
        DEVICE_SFTP_ENABLE_OPERATION_ID,
        software_version="Comware V7",
    )

    assert profile.operation_id == DEVICE_SFTP_ENABLE_OPERATION_ID
    assert profile.selector.software_version == "V7"
    assert profile.risk == "controlled_write"
    assert dispatched.profile_id == profile.profile_id


@pytest.mark.parametrize("device_type", ("wireless_controller", "wireless_ac", "wlan_controller", "controller"))
@pytest.mark.parametrize("software_version", (None, "Comware 7.1.070", "R8860P01", "Version 7"))
def test_h3c_wireless_controller_sftp_profile_accepts_field_aliases_and_version_formats(
    device_type: str,
    software_version: str | None,
) -> None:
    profile = resolve_device_sftp_enable_profile(
        Device(name="AC", device_vendor="H3C", device_type=device_type),
        software_version=software_version,
    )

    if software_version is None:
        assert profile.profile_id == "h3c.comware.wireless_controller.family.sftp-enable.v1"
        assert profile.selector.software_version == "*"
    else:
        assert profile.profile_id == "h3c.comware.wireless_controller.v7.sftp-enable.v1"
        assert profile.selector.software_version == "V7"


def test_sftp_profile_never_crosses_vendor_boundary() -> None:
    with pytest.raises(DeviceCommandProfileNotFound, match="仅支持 H3C"):
        resolve_device_sftp_enable_profile(
            Device(name="Huawei AC", device_vendor="Huawei", device_type="AC"),
            software_version="Comware V7",
        )


def test_sftp_binding_is_strict_and_rechecks_command_guard() -> None:
    profile = resolve_device_sftp_enable_profile(
        Device(name="SW", device_vendor="H3C", device_type="SW"),
        software_version="V7",
    )

    assert bind_device_sftp_enable_commands(profile, username="netconsole-admin") == (
        "system-view",
        "sftp server enable",
        "ssh user netconsole-admin service-type all authentication-type any",
        "return",
        "quit",
    )
    for username in ("", "admin root", "admin;save", "admin\nuser", "admin{user}", "用户名"):
        with pytest.raises(DeviceCommandProfileError, match="用户名"):
            bind_device_sftp_enable_commands(profile, username=username)


def test_sftp_binding_revalidates_the_rendered_sequence(monkeypatch) -> None:
    profile = resolve_device_sftp_enable_profile(
        Device(name="SW", device_vendor="H3C", device_type="SW"),
        software_version="V7",
    )
    calls: list[tuple[tuple[str, ...], str]] = []

    monkeypatch.setattr(
        device_command_profile_service.command_guard,
        "validate_command_list",
        lambda commands, context: calls.append((tuple(commands), context)),
    )

    commands = bind_device_sftp_enable_commands(profile, username="admin")

    assert calls == [(commands, DEVICE_SFTP_ENABLE_OPERATION_ID)]


def test_sftp_resolution_uses_family_compatible_profile_for_v9() -> None:
    profile = resolve_device_sftp_enable_profile(
        Device(name="SW", device_vendor="H3C", device_type="SW"),
        software_version="Comware V9",
    )

    assert profile.profile_id == "h3c.comware.switch.family.sftp-enable.v1"
    assert profile.selector.software_version == "*"
    assert profile.compatibility == "family_compatible"
    assert bind_device_sftp_enable_commands(profile, username="admin")[1] == "sftp server enable"


@pytest.mark.parametrize(
    ("software_version", "expected_profile"),
    (
        ("Version 7.1.070, Release R2619P08", "h3c.comware.switch.v7.sftp-enable.v1"),
        ("Version 9.1.081, Release R1615P01", "h3c.comware.switch.family.sftp-enable.v1"),
    ),
)
def test_sftp_resolution_rejects_unsupported_comware_major_and_selects_supported_profile(
    software_version: str,
    expected_profile: str,
) -> None:
    profile = resolve_device_sftp_enable_profile(
        Device(name="SW", device_vendor="H3C", device_type="SW"),
        software_version=software_version,
    )
    assert profile.profile_id == expected_profile

    with pytest.raises(DeviceCommandProfileNotFound, match="V7 或 V9"):
        resolve_device_sftp_enable_profile(
            Device(name="SW", device_vendor="H3C", device_type="SW"),
            software_version="Version 5.2.1, Release R0001P01",
        )


def test_controlled_write_profile_rejects_wildcard_and_template_drift(tmp_path: Path) -> None:
    payload = json.loads(RESOURCE_PATH.read_text(encoding="utf-8"))
    sftp = next(
        profile
        for profile in payload["profiles"]
        if profile["operation_id"] == DEVICE_SFTP_ENABLE_OPERATION_ID
    )
    sftp["selector"]["software_version"] = "*"
    resources = tmp_path / "resources"
    resources.mkdir()
    target = resources / RESOURCE_PATH.name
    target.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    paths = PathResolver(app_root=tmp_path, data_root=tmp_path / "runtime")

    with pytest.raises(DeviceCommandProfileError, match="controlled_write Profile 不允许通配版本"):
        load_device_command_profiles(paths)

    sftp["selector"]["software_version"] = "V7"
    sftp["steps"][2]["command"] = "ssh user {username} service-type sftp authentication-type any"
    target.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    with pytest.raises(DeviceCommandProfileError, match="step 契约不完整"):
        load_device_command_profiles(paths)


def test_device_remark_cannot_select_an_exact_software_profile(tmp_path: Path) -> None:
    payload = json.loads(RESOURCE_PATH.read_text(encoding="utf-8"))
    exact = deepcopy(payload["profiles"][0])
    exact["profile_id"] = "h3c.comware.switch.v9.device-inventory.v1"
    exact["selector"]["software_version"] = "V9"
    exact["compatibility"] = "fixture_verified"
    exact["verification"]["fixture_versions"] = ["9.1.001"]
    payload["profiles"].append(exact)
    resources = tmp_path / "resources"
    resources.mkdir()
    (resources / "device_command_profiles.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    paths = PathResolver(app_root=tmp_path, data_root=tmp_path / "runtime")
    device = Device(
        name="SW",
        device_vendor="H3C",
        device_type="SW",
        remark="Comware V9",
    )

    generic = resolve_device_inventory_profile(device, paths=paths)
    exact_match = resolve_device_inventory_profile(
        device,
        software_version="Comware V9",
        paths=paths,
    )

    assert generic.selector.software_version == "*"
    assert exact_match.selector.software_version == "V9"


def test_medium_comware_inference_only_enables_generic_read_only_profile(
    tmp_path: Path,
) -> None:
    payload = json.loads(RESOURCE_PATH.read_text(encoding="utf-8"))
    exact = deepcopy(payload["profiles"][0])
    exact["profile_id"] = "h3c.comware.switch.v9.device-inventory.v1"
    exact["selector"]["software_version"] = "V9"
    exact["compatibility"] = "fixture_verified"
    exact["verification"]["fixture_versions"] = ["9.1.001"]
    payload["profiles"].append(exact)
    resources = tmp_path / "resources"
    resources.mkdir()
    (resources / "device_command_profiles.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    paths = PathResolver(app_root=tmp_path, data_root=tmp_path / "runtime")
    device = Device(name="SW", device_vendor="H3C", device_type="SW")
    platform = identify_device_platform(
        vendor=device.device_vendor,
        device_type=device.device_type,
    )

    profile = resolve_device_operation_profile(
        device,
        DEVICE_INVENTORY_OPERATION_ID,
        software_version=platform.software_version,
        paths=paths,
    )

    assert platform.platform == "comware"
    assert platform.confidence == "medium"
    assert platform.software_version is None
    assert profile.selector.software_version == "*"
    assert profile.compatibility == "generic_read_only"
    assert profile.risk == "read_only"
    assert all(step.risk == "read_only" for step in profile.steps)
    with pytest.raises(DeviceCommandProfileNotFound, match="未注册稳定命令 Profile"):
        resolve_device_operation_profile(device, "device.config.write", paths=paths)


@pytest.mark.parametrize(
    "mutation",
    (
        "schema",
        "duplicate_profile",
        "duplicate_step",
        "step_order",
        "dangerous_command",
        "illegal_step_selector",
        "illegal_profile_selector",
        "missing_contract",
        "extra_profile_key",
        "extra_step_key",
        "empty_fixture_versions",
        "duplicate_fixture_version",
        "wrong_required_selector",
        "mismatched_exact_fixture",
    ),
)
def test_invalid_profile_catalog_is_rejected(tmp_path: Path, mutation: str) -> None:
    payload = json.loads(RESOURCE_PATH.read_text(encoding="utf-8"))
    profile = payload["profiles"][0]
    if mutation == "schema":
        payload["schema_version"] = "unsupported"
    elif mutation == "duplicate_profile":
        payload["profiles"].append(deepcopy(profile))
    elif mutation == "duplicate_step":
        profile["steps"].append(deepcopy(profile["steps"][0]))
    elif mutation == "step_order":
        profile["steps"][0]["order"] = 25
    elif mutation == "dangerous_command":
        profile["steps"][0]["command"] = "save force"
    elif mutation == "illegal_step_selector":
        profile["steps"][0]["selector"] = "../session"
    elif mutation == "illegal_profile_selector":
        profile["selector"]["fallback_vendor"] = "H3C"
    elif mutation == "missing_contract":
        profile["steps"][0]["dto_contract"] = ""
    elif mutation == "extra_profile_key":
        profile["fallback"] = True
    elif mutation == "extra_step_key":
        profile["steps"][0]["shell"] = True
    elif mutation == "empty_fixture_versions":
        profile["verification"]["fixture_versions"] = []
    elif mutation == "duplicate_fixture_version":
        profile["verification"]["fixture_versions"].append("7.1.070")
    elif mutation == "wrong_required_selector":
        profile["steps"][5]["selector"] = "inventory.bootloader"
    else:
        profile["profile_id"] = "h3c.comware.switch.v9.device-inventory.v1"
        profile["selector"]["software_version"] = "V9"
        profile["compatibility"] = "fixture_verified"
    resources = tmp_path / "resources"
    resources.mkdir()
    (resources / "device_command_profiles.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    with pytest.raises(DeviceCommandProfileError):
        load_device_command_profiles(
            PathResolver(app_root=tmp_path, data_root=tmp_path / "runtime")
        )


def test_duplicate_json_key_is_rejected(tmp_path: Path) -> None:
    resources = tmp_path / "resources"
    resources.mkdir()
    (resources / "device_command_profiles.json").write_text(
        '{"schema_version":"2026.07.device-command-profiles.v1",'
        '"schema_version":"2026.07.device-command-profiles.v1","profiles":[]}',
        encoding="utf-8",
    )

    with pytest.raises(DeviceCommandProfileError, match="重复键"):
        load_device_command_profiles(
            PathResolver(app_root=tmp_path, data_root=tmp_path / "runtime")
        )


def test_packaged_profile_fallback_is_used_when_source_resource_is_absent(
    monkeypatch,
    tmp_path: Path,
) -> None:
    packaged = tmp_path / "_internal" / "netconsole" / "assets" / RESOURCE_PATH.name
    packaged.parent.mkdir(parents=True)
    packaged.write_text(RESOURCE_PATH.read_text(encoding="utf-8"), encoding="utf-8")
    monkeypatch.setattr(
        device_command_profile_service,
        "package_resource_path",
        lambda *_parts: packaged,
    )
    paths = PathResolver(
        app_root=tmp_path / "packaged-app",
        data_root=tmp_path / "runtime",
    )

    assert device_command_profile_path(paths) == packaged
    assert load_device_command_profiles(paths)[0].operation_id == DEVICE_INVENTORY_OPERATION_ID
