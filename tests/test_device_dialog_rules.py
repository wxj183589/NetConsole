from netconsole.models.device_credentials import format_auth_user


def test_auth_user_display_rules():
    assert format_auth_user("ssh", "") == "SSH:ssh / Telnet:-"
    assert format_auth_user("", "telnet") == "SSH:- / Telnet:telnet"
    assert format_auth_user("", "") == "SSH:- / Telnet:-"
