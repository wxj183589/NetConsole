"""Portable adapter evidence; no network connection or POSIX Raw store required."""

import pytest

from netconsole.adapters.trackside_switch import H3CTracksideSwitchAdapter
from netconsole.models.device import Device
from tests.test_ac_management import FakeOpticalConnection


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Total neighbors: 0", "CONFIRMED_ZERO"),
        ("<SW>display lldp neighbor-information list\nTotal LLDP neighbors: 0\n<SW>", "CONFIRMED_ZERO"),
        ("", "UNCONFIRMED_EMPTY"),
        ("Total neighbors: 0\n--More--", "UNCONFIRMED_EMPTY"),
        ("<SW>display lldp neighbor-information interface GE1/0/1\nTotal neighbors: 0\n<SW>", "UNCONFIRMED_EMPTY"),
    ],
)
def test_h3c_zero_requires_full_command_and_persisted_portable_artifact(tmp_path, raw, expected):
    class Fixture(FakeOpticalConnection):
        def send_command(self, command, **kwargs):
            if command == "display lldp neighbor-information list":
                return raw
            return super().send_command(command, **kwargs)

        def send_command_timing(self, command, **kwargs):
            return self.send_command(command, **kwargs)

    device = Device(name="TEST switch", primary_address="192.0.2.12", device_vendor="H3C", device_type="SW")
    snapshot = H3CTracksideSwitchAdapter(device).collect(Fixture(), artifact_dir=tmp_path)
    assert snapshot.lldp_status == expected
    assert snapshot.lldp_neighbors == []
    assert (tmp_path / "lldp.txt").read_text(encoding="utf-8") == raw
