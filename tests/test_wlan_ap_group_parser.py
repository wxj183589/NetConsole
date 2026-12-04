import pytest
from netmiko.channel import SSHChannel
from types import SimpleNamespace

from netconsole.parsers.h3c.ac.wlan_ap_group_parser import (
    ApGroupMember,
    parse_wlan_ap_groups,
)
from netconsole.models.device import Device
from netconsole.services import netmiko_connection
from netconsole.services.h3c_ac_collect_service import _ap_group_collection_result, _run_command
from netconsole.services.h3c_collect_service import CommandResult
from netconsole.services.ac.ap_group_snapshot import read_ap_groups, save_ap_group_attempt
from netconsole.services.ac.query_service import AcManagementQueryService
from tests.support.ac_management_web_fixture import build_ac_management_fixture


# WX5540H-HCL transcript supplied by the user. HTML indentation is decoded.
WX5540H_HCL = """<AC1>display  wlan ap-group
Total number of AP groups: 2
AP group name      : default-group
Description        : Not configured
AP model           : WA6624X, WA6628X
APs                : 4c48-cb6e-0400

AP group name      : shangxing
Description        : 上行
AP model           : Not configured
AP grouping rules:
  AP name          : ap02, 4c48-d472-0500
  Serial ID        : Not configured
  MAC address      : Not configured
  IPV4 address     : Not configured
  IPV6 address     : Not configured
APs                : ap02 (AP name)
<AC1>
"""


def test_group_models_members_and_rules_from_hcl():
    default, uplink = parse_wlan_ap_groups(WX5540H_HCL)
    assert default.name == "default-group"
    assert default.description is None
    assert default.models == ("WA6624X", "WA6628X")
    assert default.members == (ApGroupMember(mac="4C:48:CB:6E:04:00"),)
    assert uplink.name == "shangxing"
    assert uplink.description == "上行"
    assert uplink.models == ()
    assert uplink.members == (ApGroupMember(name="ap02"),)
    assert uplink.rules == {
        "ap name": ("ap02", "4c48-d472-0500"),
        "serial id": (),
        "mac address": (),
        "ipv4 address": (),
        "ipv6 address": (),
    }


@pytest.mark.parametrize(
    ("member_text", "expected"),
    [
        ("N/A", None),
        ("", ()),
        ("4c48-d472-0500 (AP name)", (ApGroupMember(name="4c48-d472-0500"),)),
        ("ap02,\n  4c48-cb6e-0400", (
            ApGroupMember(name="ap02"), ApGroupMember(mac="4C:48:CB:6E:04:00"),
        )),
    ],
)
def test_group_membership_variants(member_text, expected):
    raw = WX5540H_HCL.replace("<AC1>", "[AC1]").replace(
        "ap02 (AP name)", member_text,
    )
    assert parse_wlan_ap_groups(raw)[1].members == expected


@pytest.mark.parametrize("output", ["", "Unrecognized command", WX5540H_HCL.split("shangxing")[0]])
def test_unknown_or_truncated_report_is_not_empty(output):
    with pytest.raises(ValueError):
        parse_wlan_ap_groups(output)


def test_group_parser_handles_pager_and_wrapped_colon_mac():
    report = WX5540H_HCL.replace(
        "ap02 (AP name)", "ap02 (AP name),\r\n\x1b[7m---- More ----\x1b[0m\r\n  4c:48:cb:6e:04:00"
    )
    assert parse_wlan_ap_groups(report)[1].members == (
        ApGroupMember(name="ap02"), ApGroupMember(mac="4C:48:CB:6E:04:00"),
    )


@pytest.mark.parametrize(
    ("success", "output", "error", "status"),
    [
        (True, WX5540H_HCL, None, "SUCCESS"),
        (True, "Total number of AP groups: 0", None, "EMPTY"),
        (True, "", None, "UNAVAILABLE"),
        (True, "Unrecognized command", None, "FAILED"),
        (False, "", "read timeout", "FAILED"),
    ],
)
def test_optional_group_collection_reports_independent_status(success, output, error, status):
    results = [CommandResult(
        command="display wlan ap-group", success=success, output=output, error_message=error,
    )]
    assert _ap_group_collection_result(results)[0] == status


@pytest.mark.parametrize("encoding", ["utf-8", "gb18030"])
def test_group_channel_keeps_bytes_until_the_complete_report_is_available(monkeypatch, encoding):
    channel = SSHChannel(None, "gbk")
    connection = SimpleNamespace(channel=channel)

    def read_paged(conn, command, **kwargs):
        assert conn.channel.encoding == "latin-1"
        assert command == "display wlan ap-group"
        assert kwargs["command_timeout"] == 15
        return SimpleNamespace(raw_output=WX5540H_HCL.encode(encoding).decode("latin-1"))

    monkeypatch.setattr(netmiko_connection, "safe_send_command_with_paging", read_paged)
    result = _run_command(
        connection, "display wlan ap-group", Device(name="测试 AC"), "run",
        read_timeout=15, context="ac_fit_ap_resource_collect",
    )
    assert result.success
    assert parse_wlan_ap_groups(result.output)[1].description == "上行"
    assert channel.encoding == "gbk"


def test_group_snapshot_isolation_and_stale_attempts(tmp_path):
    paths, _, _ = build_ac_management_fixture(tmp_path)
    report = (
        WX5540H_HCL.replace("4c48-cb6e-0400", "0000-0000-0001")
        .replace("ap02 (AP name)", "ap-online (AP name)")
    )
    save_ap_group_attempt(paths, "demo", "ac-1", "2026-12-04T00:01:00Z", "SUCCESS", "", report)
    save_ap_group_attempt(paths, "demo", "ac-1", "2026-12-04T00:03:00Z", "FAILED", "timeout", None)
    save_ap_group_attempt(paths, "demo", "ac-1", "2026-12-04T00:00:00Z", "EMPTY", "", "Total number of AP groups: 0")
    snapshot, _ = read_ap_groups(paths, "demo", "ac-1")
    assert snapshot.status == "FAILED"
    assert snapshot.collected_at == "2026-12-04T00:01:00Z"
    assert len(snapshot.groups) == 2
    assert read_ap_groups(paths, "demo", "ac-2")[0].status == "UNAVAILABLE"
    query = AcManagementQueryService(paths)
    overview = query.get_summary("demo")
    assert [group.members[0].ap_id for group in overview.acs[0].ap_groups.groups] == ["ap-online", "ap-online"]
    for group in ("default-group", "shangxing"):
        result = query.list_aps("demo", ac_id="ac-1", ap_group=group, page_size=1)
        assert result.total == 1
        assert [ap.id for ap in result.items] == ["ap-online"]
        exported = query.list_ap_details_for_export("demo", ac_id="ac-1", filters={"ap_group": group})
        assert [item.ap.id for item in exported] == ["ap-online"]
    assert query.list_aps("demo", ap_group="shangxing").total == 0
    detail = query.get_ap_detail("demo", "ap-online")
    assert detail is not None
    assert detail.detail["ap_group_name"] == "default-group、shangxing"
