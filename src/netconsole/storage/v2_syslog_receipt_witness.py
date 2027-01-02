"""Bounded Windows TEST Syslog receipt metadata, not historical publication."""
from dataclasses import asdict, dataclass
from datetime import datetime
import json
import re
from uuid import UUID, uuid5

from netconsole.core.v2_identity_contract import ObservationKey, RawObject

_BASE_FIELDS = {"selector", "attempt", "received_at"}
_SELECTOR = "syslog_udp_application"
_TIME = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}[+-][0-9]{2}:[0-9]{2}")
_LABEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}")


@dataclass(frozen=True, slots=True)
class WindowsTestSyslogScopeWitness:
    site_alias: str
    run_id: str
    transport: str
    peer_ip: str
    peer_port: int
    peer_receive_sequence: int
    receive_time: str

    def encode_fields(self, key: ObservationKey, raw: RawObject) -> dict:
        stream = key.stream
        if (
            type(self.site_alias) is not str or not _LABEL.fullmatch(self.site_alias)
            or type(self.run_id) is not str or not _LABEL.fullmatch(self.run_id)
            or self.transport != "UDP" or self.peer_ip != "127.0.0.1"
            or type(self.peer_port) is not int or not 1 <= self.peer_port <= 65535
            or type(self.peer_receive_sequence) is not int or self.peer_receive_sequence != key.sequence
            or type(self.receive_time) is not str or not _TIME.fullmatch(self.receive_time)
            or self.receive_time.endswith("-00:00")
            or raw.site_id != stream.site_id
        ):
            raise ValueError("invalid Windows TEST Syslog scope witness")
        zone = self.receive_time[-5:]
        if int(zone[:2]) > 23 or int(zone[-2:]) > 59 or datetime.fromisoformat(self.receive_time).utcoffset() is None:
            raise ValueError("explicit Windows TEST Syslog receipt offset required")
        expected_session = uuid5(UUID(stream.site_id), "netconsole.ground-syslog.session.v1:" + self.run_id)
        expected_source = uuid5(UUID(stream.site_id), json.dumps(
            ["netconsole.syslog.peer.application.v1", self.transport, self.peer_ip, self.peer_port], separators=(",", ":"),
        ))
        if (str(expected_source), str(expected_session)) != (stream.source_id, stream.session_id):
            raise ValueError("Syslog scope witness does not match enrolled peer and run")
        return {"version": 2, **asdict(self), "stream": asdict(stream), "raw_sha256": raw.sha256, "raw_size": raw.byte_length}


def decode_syslog_receipt_witness(encoded: str, key: ObservationKey, raw: RawObject) -> dict:
    if type(encoded) is not str or not 0 < len(encoded) <= 1024:
        raise ValueError("invalid bounded TEST Syslog receipt witness")
    try:
        witness = json.loads(encoded)
    except (ValueError, RecursionError) as exc:
        raise ValueError("invalid TEST Syslog receipt witness JSON") from exc
    if (
        type(witness) is not dict or set(witness) not in (_BASE_FIELDS, _BASE_FIELDS | {"scope"})
        or witness.get("selector") != _SELECTOR or type(witness.get("attempt")) is not int or witness["attempt"] != 1
        or type(witness.get("received_at")) is not int or not 0 <= witness["received_at"] < (1 << 63)
        or encoded != json.dumps(witness, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    ):
        raise ValueError("invalid canonical TEST Syslog receipt witness")
    if "scope" in witness:
        scope = witness["scope"]
        names = WindowsTestSyslogScopeWitness.__dataclass_fields__.keys()
        if (
            type(scope) is not dict or set(scope) != names | {"version", "stream", "raw_sha256", "raw_size"}
            or type(scope["version"]) is not int or scope["version"] != 2
            or type(scope["raw_size"]) is not int
        ):
            raise ValueError("unknown TEST Syslog scope witness version or fields")
        expected = WindowsTestSyslogScopeWitness(**{key: scope[key] for key in names}).encode_fields(key, raw)
        if expected != scope:
            raise ValueError("Syslog receipt witness differs from confirmed stream or Raw")
    return witness
