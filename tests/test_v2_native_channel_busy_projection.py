from __future__ import annotations

import pytest

from netconsole.services.online_mr.v2_native_channel_busy_projection import parse_native_channel_busy_rows


def _response(*, radio: int = 2, rows: str = "01 03:05:07 81 2 77 -") -> bytes:
    return (
        f"<MR>display ar5drv {radio} channelbusy\n"
        "ChannelBusy information\n"
        "Date/Month/Year: 07/07/2026\n"
        "Ctl Channel: 149 Channel Band: 80M\n"
        "Record Interval(s): 9\n"
        "Time(h/m/s): CtlBusy(%) TxBusy(%) RxBusy(%) ExtBusy(%)\n"
        f"{rows}\n"
        "<MR>\n"
    ).encode("utf-8")


def test_native_channel_busy_parses_complete_radio_scoped_table() -> None:
    rows = parse_native_channel_busy_rows(_response(), radio=2)

    assert len(rows) == 1
    assert rows[0].radio == 2
    assert rows[0].row_index == 1
    assert rows[0].device_time == "03:05:07"
    assert (rows[0].ctl_busy, rows[0].tx_busy, rows[0].rx_busy, rows[0].ext_busy) == (81, 2, 77, None)
    assert (rows[0].ctl_channel, rows[0].channel_band, rows[0].bandwidth_mhz) == (149, "80M", 80)
    assert rows[0].record_interval_seconds == 9


@pytest.mark.parametrize(
    "payload,radio",
    [
        (_response(radio=1), 2),
        (_response().removesuffix(b"<MR>\n"), 2),
        (_response(rows="01 03:05:07 81 2 77 -\n02 03:04:58 82 3 78 -\nUnexpected data"), 2),
        (b"TxBusy: 11 RxBusy: 22", 2),
        (_response(rows="01 03:05:07 101 2 77 -"), 2),
        (_response(rows="01 03:05:07 81 2 77 -\n01 03:04:58 82 3 78 -"), 2),
    ],
)
def test_native_channel_busy_rejects_unscoped_or_incomplete_response(payload: bytes, radio: int) -> None:
    with pytest.raises(ValueError):
        parse_native_channel_busy_rows(payload, radio=radio)
