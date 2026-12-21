import json

import pytest

from netconsole.core.v2_integer_identity import SQLITE_MAX_ID
from netconsole.core.v2_integer_light_pack import (
    DeviceChange,
    DeviceLightPack,
    decode_device_light_pack,
    device_light_pack_digest,
    encode_device_light_pack,
)


def _pack():
    return DeviceLightPack(2, 1, 3, 1, 2, (
        DeviceChange(7, 1, None), DeviceChange(SQLITE_MAX_ID, 0, "测试设备"),
    ))


def test_light_pack_uses_clean_scope_and_exact_numeric_wire():
    pack = _pack()
    data = encode_device_light_pack(pack)
    wire = json.loads(data)
    assert wire["changes"][0]["op"] == "retire"
    assert wire["changes"][1]["local_id"] == str(SQLITE_MAX_ID)
    assert decode_device_light_pack(data) == pack
    assert device_light_pack_digest(pack) == device_light_pack_digest(decode_device_light_pack(data))
    assert device_light_pack_digest(pack) != device_light_pack_digest(
        DeviceLightPack(2, 2, 3, 1, 2, pack.changes),
    )


@pytest.mark.parametrize("key,value", [
    ("site_id", "123"), ("source_id", True), ("generation_id", 0),
    ("kind", "old-netconsole"), ("schema", 2), ("schema", True), ("revision", 3),
    ("history", []), ("changes", [{"device_uuid": "old-id"}]),
])
def test_light_pack_rejects_ambiguous_source_and_old_format(key, value):
    data = json.loads(encode_device_light_pack(_pack()))
    data[key] = value
    with pytest.raises(ValueError):
        decode_device_light_pack(json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode())


def test_no_duplicate_conflicting_local_operation_or_ambiguous_bytes():
    with pytest.raises(ValueError, match="ordered"):
        DeviceLightPack(2, 1, 3, 1, 2, (DeviceChange(4, 0, "A"), DeviceChange(4, 0, "B")))
    data = encode_device_light_pack(_pack())
    with pytest.raises(ValueError, match="canonical"):
        decode_device_light_pack(data + b" ")
    with pytest.raises(ValueError):
        decode_device_light_pack(data[:1] + b'"site_id":7,' + data[1:])
    with pytest.raises(ValueError):
        decode_device_light_pack(b"PK\x03\x04")
