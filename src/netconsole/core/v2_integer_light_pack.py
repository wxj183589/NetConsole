"""Fresh V2 light-pack wire format. Reading bytes never applies changes."""

from dataclasses import dataclass
from hashlib import sha256
import json

from netconsole.core.v2_integer_identity import decode_id, encode_id, require_id

MAX_PACK_BYTES = 1024 * 1024
MAX_CHANGES = 2_000
_FIELDS = {"kind", "schema", "site_id", "source_id", "generation_id", "base_revision", "revision", "changes"}


@dataclass(frozen=True, slots=True)
class DeviceChange:
    local_device_id: int
    expected_revision: int
    name: str | None

    def __post_init__(self) -> None:
        require_id(self.local_device_id)
        if type(self.expected_revision) is not int or self.expected_revision < 0:
            raise ValueError("invalid change revision")
        if self.expected_revision:
            require_id(self.expected_revision)
        if self.name is None:
            require_id(self.expected_revision)
        elif (
            type(self.name) is not str or not 1 <= len(self.name) <= 255
            or self.name != self.name.strip() or "\0" in self.name
        ):
            raise ValueError("invalid light-pack device name")


@dataclass(frozen=True, slots=True)
class DeviceLightPack:
    site_id: int
    source_id: int
    generation_id: int
    base_revision: int
    revision: int
    changes: tuple[DeviceChange, ...]

    def __post_init__(self) -> None:
        for value in (self.site_id, self.source_id, self.generation_id, self.revision):
            require_id(value)
        if type(self.base_revision) is not int or self.revision != self.base_revision + 1:
            raise ValueError("light-pack revision must follow its base")
        if (
            type(self.changes) is not tuple or not 0 < len(self.changes) <= MAX_CHANGES
            or any(type(change) is not DeviceChange for change in self.changes)
        ):
            raise ValueError("light-pack changes must be bounded and typed")
        order = [change.local_device_id for change in self.changes]
        if order != sorted(set(order)) or any(change.expected_revision > self.base_revision for change in self.changes):
            raise ValueError("light-pack changes must be uniquely ordered within the base revision")


def _revision(value: object) -> int:
    return 0 if type(value) is int and value == 0 else decode_id(value)


def _encode_revision(value: int) -> int | str:
    return 0 if value == 0 else encode_id(value)


def encode_device_light_pack(pack: DeviceLightPack) -> bytes:
    if type(pack) is not DeviceLightPack:
        raise ValueError("expected a fresh V2 device light-pack")
    body = {
        "kind": "netconsole-v2-light",
        "schema": 1,
        "site_id": encode_id(pack.site_id),
        "source_id": encode_id(pack.source_id),
        "generation_id": encode_id(pack.generation_id),
        "base_revision": _encode_revision(pack.base_revision),
        "revision": encode_id(pack.revision),
        "changes": [
            {
                "entity": "device", "local_id": encode_id(change.local_device_id),
                "expected_revision": _encode_revision(change.expected_revision),
                "op": "retire" if change.name is None else "upsert",
                "fields": {} if change.name is None else {"name": change.name},
            }
            for change in pack.changes
        ],
    }
    encoded = json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    if len(encoded) > MAX_PACK_BYTES:
        raise ValueError("V2 light-pack exceeds its byte limit")
    return encoded


def _unique(pairs: list[tuple[str, object]]) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate V2 light-pack field")
        result[key] = value
    return result


def decode_device_light_pack(data: bytes) -> DeviceLightPack:
    if type(data) is not bytes or not 0 < len(data) <= MAX_PACK_BYTES:
        raise ValueError("V2 light-pack bytes outside the supported limit")
    try:
        body = json.loads(data.decode("utf-8"), object_pairs_hook=_unique)
    except (ValueError, RecursionError) as exc:
        raise ValueError("invalid V2 light-pack bytes") from exc
    if (
        type(body) is not dict or body.keys() != _FIELDS or body["kind"] != "netconsole-v2-light"
        or type(body["schema"]) is not int or body["schema"] != 1
        or type(body["changes"]) is not list or not 0 < len(body["changes"]) <= MAX_CHANGES
    ):
        raise ValueError("unrecognized V2 light-pack contract")
    changes = []
    for change in body["changes"]:
        if (
            type(change) is not dict or change.keys() != {"entity", "local_id", "expected_revision", "op", "fields"}
            or change["entity"] != "device" or type(change["fields"]) is not dict
        ):
            raise ValueError("unknown V2 light-pack operation")
        fields = change["fields"]
        if change["op"] == "upsert" and fields.keys() == {"name"} and type(fields["name"]) is str:
            name = fields["name"]
        elif change["op"] == "retire" and not fields:
            name = None
        else:
            raise ValueError("V2 device operation has incompatible fields")
        changes.append(DeviceChange(decode_id(change["local_id"]), _revision(change["expected_revision"]), name))
    pack = DeviceLightPack(
        decode_id(body["site_id"]), decode_id(body["source_id"]), decode_id(body["generation_id"]),
        _revision(body["base_revision"]), decode_id(body["revision"]), tuple(changes),
    )
    if encode_device_light_pack(pack) != data:
        raise ValueError("V2 light-pack must use canonical bytes")
    return pack


def device_light_pack_digest(pack: DeviceLightPack) -> str:
    """Comparison fingerprint, never evidence of an enrolled sender."""
    return sha256(encode_device_light_pack(pack)).hexdigest()
