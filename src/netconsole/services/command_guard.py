from __future__ import annotations

import re

from netconsole.core import app_logger


SAFE_DEVICE_COMMANDS = {
    "screen-length d",
    "screen-length disable",
    "display current-configuration | include sysname",
    "display version",
    "display device",
    "display device manuinfo",
    "display boot-loader",
    "display interface",
    "display interface brief",
    "display transceiver interface",
    "display transceiver manuinfo interface",
    "display transceiver diagnosis interface",
    "display lldp neighbor-information list",
    "display lldp neighbor-information verbose",
}

DEVICE_INVENTORY_COLLECT_COMMAND_SEQUENCE = (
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
DEVICE_INVENTORY_MOBILE_ROUTER_COMMAND_SEQUENCE = (
    "screen-length disable",
    "display current-configuration | include sysname",
    "display version",
    "display device",
    "display device manuinfo",
    "display boot-loader",
    "display interface",
)
DEVICE_INVENTORY_ZTE_SWITCH_COMMAND_SEQUENCE = (
    "show version",
    "show interface brief",
    "show running-config switchvlan",
    "show vlan",
    "show opticalinfo brief",
    "show lldp neighbor brief",
    "show lldp entry",
)
SAFE_DEVICE_INVENTORY_COLLECT_COMMANDS = frozenset(
    DEVICE_INVENTORY_COLLECT_COMMAND_SEQUENCE
    + DEVICE_INVENTORY_MOBILE_ROUTER_COMMAND_SEQUENCE
    + DEVICE_INVENTORY_ZTE_SWITCH_COMMAND_SEQUENCE
)

SAFE_AC_COMMANDS = SAFE_DEVICE_COMMANDS | {
    "display clock",
    "display wlan mesh-link ap",
    "display wlan mesh-link ap all",
    "display wlan mesh-link switch-history",
    "display wlan ap all",
    "display wlan ap all address",
    "display wlan ap all radio",
    "display wlan ap all radio verbose filter bbssid",
    "display wlan ap all connection-record",
    "display wlan ap all radio type",
    "display wlan ap unauthenticated",
    "display wlan ap all lldp",
    "display wlan ap all verbose",
    "display cpu-usage",
    "display memory",
    "display ip https | include port",
    "display ip https",
}

SAFE_AC_FIT_AP_RESOURCE_COLLECT_COMMANDS = {
    "screen-length disable",
    "display wlan ap all",
    "display wlan ap all address",
    "display wlan ap all radio",
    "display wlan ap all radio verbose filter bbssid",
    "display wlan ap all connection-record",
    "display wlan ap all radio type",
    "display wlan ap unauthenticated",
    "display wlan ap all lldp",
    "display wlan ap-group",
    "display wlan ap-model",
}

SAFE_AC_FIT_AP_DETAIL_COLLECT_COMMANDS = {
    "screen-length disable",
    "display wlan ap all verbose",
    # Compatibility fallback for older AC firmware that returns an empty
    # response to the single-AP verbose command.
    "display wlan ap all radio verbose filter bbssid",
}
SAFE_AC_FIT_AP_VERBOSE_ALL_COLLECT_COMMANDS = SAFE_AC_FIT_AP_DETAIL_COLLECT_COMMANDS
SAFE_AC_FIT_AP_VERBOSE_SELECTED_COLLECT_COMMANDS = {"screen-length disable"}

SAFE_AC_INFO_COLLECT_COMMANDS = {
    "screen-length disable",
    "display cpu-usage",
    "display memory",
    "display version",
    "display device",
    "display device manuinfo",
    "display ip https",
    "display ip https | include port",
}

SAFE_FIT_AP_COMMANDS = {
    "screen-length d",
    "screen-length disable",
    "display lldp neighbor-information list",
    "display transceiver interface",
    "display transceiver manuinfo interface",
    "display transceiver diagnosis interface",
    "display interface brief",
}

SAFE_FIT_AP_OPTICAL_COMMANDS = {
    "screen-length disable",
    "display lldp neighbor-information list",
    "display transceiver diagnosis interface",
}

SAFE_OPTICAL_REFRESH_COMMANDS = {
    "screen-length d",
    "screen-length disable",
    "display lldp neighbor-information list",
    "display transceiver diagnosis interface",
    "display interface",
    "display interface brief",
}

SAFE_TRACKSIDE_SWITCH_COLLECT_COMMANDS = {
    "screen-length disable",
    "display lldp neighbor-information list",
    "display transceiver diagnosis interface",
    "display interface brief",
    "show version",
    "show interface brief",
    "show running-config switchvlan",
    "show vlan",
    "show opticalinfo brief",
    "show lldp neighbor brief",
    "show lldp entry",
}

SAFE_SWITCH_VENDOR_SAMPLE_COMMANDS = {
    "show version",
    "show interface brief",
    "show running-config switchvlan",
    "show vlan",
    "show opticalinfo brief",
    "show lldp neighbor brief",
    "show lldp entry",
}

SAFE_CONFIG_LIFECYCLE_COMMANDS = {
    "screen-length d",
    "screen-length disable",
    "save force",
    "display current-configuration",
    "display saved-configuration",
}

SAFE_DIAGNOSTIC_DOWNLOAD_COMMANDS = {
    "screen-length d",
    "screen-length disable",
    "display diagnostic-information",
    "n",
}

SAFE_FILE_MANAGEMENT_COMMANDS = {
    "dir flash:/",
    "dir flash:/diagfile/",
}

SAFE_SFTP_ENABLE_COMMANDS = {
    "system-view",
    "sftp server enable",
    "return",
    "quit",
}

SAFE_GROUND_UNATTENDED_SYSLOG_READ_COMMANDS = {
    "screen-length disable",
    "display clock",
    "display version",
    "display info-center",
    "display current-configuration | include info-center",
    "display current-configuration",
}

SAFE_ENABLE_AP_CONSOLE_COMMANDS = {
    "screen-length disable",
    "system-view",
    "probe",
    "wlan ap-execute all exec-console enable",
    "return",
    "quit",
}

SAFE_PERSIST_AUTO_AP_COMMANDS = {
    "system-view",
    "wlan auto-ap persistent all",
    "save force",
    "return",
    "quit",
}

CONTEXT_COMMANDS = {
    "device.inventory.collect": SAFE_DEVICE_INVENTORY_COLLECT_COMMANDS,
    "device_collect": SAFE_DEVICE_COMMANDS,
    "ac_collect": SAFE_AC_COMMANDS,
    "ac_fit_ap_resource_collect": SAFE_AC_FIT_AP_RESOURCE_COLLECT_COMMANDS,
    "ac_fit_ap_detail_collect": SAFE_AC_FIT_AP_DETAIL_COLLECT_COMMANDS,
    "ac_fit_ap_verbose_all_collect": SAFE_AC_FIT_AP_VERBOSE_ALL_COLLECT_COMMANDS,
    "ac_fit_ap_verbose_selected_collect": SAFE_AC_FIT_AP_VERBOSE_SELECTED_COLLECT_COMMANDS,
    "ac_info_collect": SAFE_AC_INFO_COLLECT_COMMANDS,
    "fit_ap_collect": SAFE_FIT_AP_COMMANDS,
    "fit_ap_optical_collect": SAFE_FIT_AP_OPTICAL_COMMANDS,
    "optical_refresh": SAFE_OPTICAL_REFRESH_COMMANDS,
    "trackside_switch_collect": SAFE_TRACKSIDE_SWITCH_COLLECT_COMMANDS,
    "switch_vendor_sample_collect": SAFE_SWITCH_VENDOR_SAMPLE_COMMANDS,
    "config_lifecycle": SAFE_CONFIG_LIFECYCLE_COMMANDS,
    "diagnostic_download": SAFE_DIAGNOSTIC_DOWNLOAD_COMMANDS,
    "file_management": SAFE_FILE_MANAGEMENT_COMMANDS,
    "device.sftp.enable": SAFE_SFTP_ENABLE_COMMANDS,
    "ground_unattended_syslog_read": SAFE_GROUND_UNATTENDED_SYSLOG_READ_COMMANDS,
    "ac_enable_ap_console": SAFE_ENABLE_AP_CONSOLE_COMMANDS,
    "ac_persist_auto_ap": SAFE_PERSIST_AUTO_AP_COMMANDS,
    "ac_enable_ap_remote_login": SAFE_ENABLE_AP_CONSOLE_COMMANDS,
}

PROFILE_MANAGED_OPERATIONS = {
    "device_collect": "device.inventory.collect",
    "sftp_enable": "device.sftp.enable",
}
PROFILE_OPERATION_COMMAND_SEQUENCES = {
    "device.inventory.collect": (
        DEVICE_INVENTORY_COLLECT_COMMAND_SEQUENCE,
        DEVICE_INVENTORY_MOBILE_ROUTER_COMMAND_SEQUENCE,
        DEVICE_INVENTORY_ZTE_SWITCH_COMMAND_SEQUENCE,
    ),
}

DANGEROUS_PATTERNS = (
    r"\bundo\b",
    r"\breboot\b",
    r"\bno\s+shutdown\b",
    r"\bshutdown\b",
    r"\bsave\b",
    r"\breset\b",
    r"\bdelete\b",
    r"\bformat\b",
    r"\berase\b",
    r"\bcopy\b",
    r"\bmove\b",
    r"\brename\b",
    r"\brestore\b",
    r"\binstall\b",
    r"\bupgrade\b",
    r"\bboot-loader\b",
    r"\bstartup\b",
    r"\blicense\b",
    r"\bpatch\b",
    r"\blocal-user\b",
    r"\bpassword\b",
    r"\bacl\b",
    r"\bvlan\b",
    r"\binterface\b",
    r"\bip\s+route-static\b",
    r"\bftp\b",
    r"\btftp\b",
    r"\bpublic-key\b",
)

PIPE_ALLOWLIST = {
    "display current-configuration | include sysname",
    "display ip https | include port",
    "display wlan ap all radio verbose filter bbssid",
    "display current-configuration | include info-center",
}
DANGEROUS_ALLOWLIST_EXCEPTIONS = {
    "display boot-loader",
    "display interface",
    "display interface brief",
    "display transceiver interface",
    "display transceiver manuinfo interface",
    "display transceiver diagnosis interface",
    "save force",
    "show interface",
    "show interface brief",
    "show running-config switchvlan",
    "show vlan",
}
READ_ONLY_DYNAMIC_PATTERNS = {
    "ac_fit_ap_detail_collect": (
        re.compile(r"display wlan ap all verbose"),
        re.compile(r"display wlan ap name [a-z0-9][a-z0-9_.:-]{0,63} verbose"),
    ),
    "ac_fit_ap_verbose_all_collect": (
        re.compile(r"display wlan ap all verbose"),
    ),
    "ac_fit_ap_verbose_selected_collect": (
        re.compile(r"display wlan ap name [a-z0-9][a-z0-9_.:-]{0,63} verbose"),
    ),
    "device.inventory.collect": (
        re.compile(r"show opticalinfo [a-z][a-z0-9./:_-]{0,79}"),
    ),
    "trackside_switch_collect": tuple(
        re.compile(pattern)
        for pattern in (
            r"show interface [a-z][a-z0-9./:_-]{0,79}",
            r"show opticalinfo [a-z][a-z0-9./:_-]{0,79}",
        )
    ),
    "switch_vendor_sample_collect": tuple(
        re.compile(pattern)
        for pattern in (
            r"show interface [a-z][a-z0-9./:_-]{0,79}",
            r"show opticalinfo [a-z][a-z0-9./:_-]{0,79}",
        )
    ),
}


class CommandRejected(ValueError):
    pass


def normalize_command(command: str) -> str:
    return " ".join(str(command or "").strip().split()).casefold()


def command_reject_reason(command: str, context: str) -> str | None:
    normalized = normalize_command(command)
    if not normalized:
        return "empty command"
    if ";" in normalized:
        return "semicolon is not allowed"
    if "|" in normalized and normalized not in PIPE_ALLOWLIST:
        return "pipe is not allowed for this command"
    dynamic_allowed = any(
        pattern.fullmatch(normalized)
        for pattern in READ_ONLY_DYNAMIC_PATTERNS.get(context, ())
    )
    if normalized not in DANGEROUS_ALLOWLIST_EXCEPTIONS and not dynamic_allowed:
        for pattern in DANGEROUS_PATTERNS:
            if re.search(pattern, normalized):
                return f"dangerous command keyword matched: {pattern}"
    allowed = CONTEXT_COMMANDS.get(context)
    if allowed is None:
        return f"unknown command context: {context}"
    if context == "device.sftp.enable" and normalized.startswith("ssh user "):
        return None
    if normalized not in allowed and not dynamic_allowed:
        return f"command is not in whitelist for context: {context}"
    return None


def is_command_allowed(command: str, context: str) -> bool:
    return command_reject_reason(command, context) is None


def validate_command_list(commands: list[str] | tuple[str, ...], context: str) -> None:
    for command in commands:
        reason = command_reject_reason(command, context)
        if reason:
            log_command_rejected(command, context, reason)
            raise CommandRejected(f"{command}: {reason}")
        app_logger.log_info("COMMAND_ALLOWED", f"context={context}, command={normalize_command(command)}")


def validate_operation_commands(
    commands: list[str] | tuple[str, ...],
    *,
    context: str,
    operation_id: str,
) -> None:
    expected_operation = PROFILE_MANAGED_OPERATIONS.get(context)
    if expected_operation is None:
        raise CommandRejected(f"command context is not profile-managed: {context}")
    normalized_operation = str(operation_id or "").strip().casefold()
    if normalized_operation != expected_operation:
        raise CommandRejected(
            f"operation does not match command context: operation={normalized_operation or 'empty'}, context={context}"
        )
    normalized_commands = tuple(normalize_command(command) for command in commands)
    expected_sequences = PROFILE_OPERATION_COMMAND_SEQUENCES.get(normalized_operation)
    if expected_sequences is None or normalized_commands not in expected_sequences:
        raise CommandRejected(
            f"command sequence does not match operation profile: {normalized_operation}"
        )
    validate_command_list(commands, normalized_operation)


def log_command_rejected(command: str, context: str, reason: str) -> None:
    app_logger.log_error("COMMAND_REJECTED", f"context={context}, command={normalize_command(command)}, reason={reason}")
