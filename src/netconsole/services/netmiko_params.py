"""Netmiko driver names and connection options without transport ownership."""

from netconsole.models.connection_target import ConnectionTarget, H3C_DEFAULT_ENCODING


H3C_NETMIKO_DEVICE_TYPE = "hp_comware"
H3C_TELNET_NETMIKO_DEVICE_TYPE = "hp_comware_telnet"
ZTE_NETMIKO_DEVICE_TYPE = "zte_zxros"
ZTE_TELNET_NETMIKO_DEVICE_TYPE = "zte_zxros_telnet"
VENDOR_ENCODING_POLICY = {
    "H3C": H3C_DEFAULT_ENCODING,
    "Huawei": "utf-8",
    "ZTE": "utf-8",
}


def encoding_for_vendor(vendor: str | None) -> str:
    return VENDOR_ENCODING_POLICY.get(str(vendor or "H3C"), "utf-8")


def build_netmiko_params(target: ConnectionTarget) -> dict[str, object]:
    params: dict[str, object] = {
        "_netconsole_protocol": target.protocol,
        "device_type": target.device_type,
        "host": target.host,
        "username": target.username,
        "password": target.password,
        "port": target.port,
        "timeout": 10,
        "conn_timeout": 5,
        "auth_timeout": 8,
        "banner_timeout": 8,
        "encoding": target.encoding,
        "session_log": None,
        "global_delay_factor": 1,
        "fast_cli": False,
    }
    if target.host_key_host:
        params["_netconsole_host_key_host"] = target.host_key_host
        params["_netconsole_host_key_port"] = target.host_key_port
    return params
