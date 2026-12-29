"""Connection endpoint and options shared by SSH, Telnet and collection."""

from dataclasses import dataclass


H3C_DEFAULT_ENCODING = "gb2312"


@dataclass(frozen=True)
class ConnectionTarget:
    protocol: str
    device_type: str
    host: str
    port: int
    username: str
    password: str
    encoding: str = H3C_DEFAULT_ENCODING
    method: str = "primary_direct"
    via_tunnel: bool = False
    tunnel: object | None = None
    target_role: str = "primary"
    tunnel_label: str = ""
    host_key_host: str = ""
    host_key_port: int = 0
    host_key_fingerprint_sha256: str = ""
