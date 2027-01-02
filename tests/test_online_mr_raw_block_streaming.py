from __future__ import annotations

from pathlib import Path

from netconsole.services.rail_transit.online_mr_diagnosis_parser import OnlineMrRawBlockSplitter


def test_streaming_standard_blocks_preserves_offsets_and_encoding(tmp_path: Path) -> None:
    path = tmp_path / "mesh_link_raw.log"
    path.write_bytes(
        (
            "2026-11-01 10:00:04 >>> display clock ; display wlan mesh-link\r\n"
            "09:59:59 UTC Sun 11/01/2026\r\n"
            "车地原始数据\r\n"
            "2026-11-01 10:00:07 >>> display wlan mesh-link\n"
            "第二次采样\n"
        ).encode("gb18030")
    )

    blocks = list(OnlineMrRawBlockSplitter().iter_blocks(path))

    assert [block.command for block in blocks] == [
        "display clock ; display wlan mesh-link",
        "display wlan mesh-link",
    ]
    assert blocks[0].text == "09:59:59 UTC Sun 11/01/2026\n车地原始数据"
    assert blocks[1].text == "第二次采样"
    assert blocks[0].offset_start == 0
    assert blocks[0].offset_end == blocks[1].offset_start
    assert blocks[-1].offset_end == len(path.read_bytes().decode("gb18030").replace("\r\n", "\n"))


def test_streaming_rx_blocks_keeps_fallback_block_boundaries(tmp_path: Path) -> None:
    path = tmp_path / "mesh_link_raw.log"
    path.write_text(
        "2026-11-01 10:00:01 [collector=repeat] RX display clock\n"
        "2026-11-01 10:00:01 [collector=repeat] RX display wlan mesh-link\n"
        "2026-11-01 10:00:02 [collector=repeat] RX display wlan mesh-link\n",
        encoding="utf-8",
    )

    blocks = list(OnlineMrRawBlockSplitter().iter_blocks(path))

    assert [block.command for block in blocks] == [
        "display clock\ndisplay wlan mesh-link",
        "display wlan mesh-link",
    ]
    assert [block.text for block in blocks] == [
        "display clock\ndisplay wlan mesh-link",
        "display wlan mesh-link",
    ]
    assert blocks[0].clock_collected_at is not None
    assert blocks[0].offset_end == blocks[1].offset_start


def test_split_keeps_materialized_compatibility(tmp_path: Path) -> None:
    path = tmp_path / "mesh_link_raw.log"
    path.write_text(
        "2026-11-01 10:00:01 >>> display wlan mesh-link\n"
        "sample\n",
        encoding="utf-8",
    )

    blocks = OnlineMrRawBlockSplitter().split(path)

    assert isinstance(blocks, list)
    assert len(blocks) == 1
    assert blocks[0].text == "sample"
