from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from netconsole.backend.api import mesh_analysis_router
from netconsole.models.api.mesh_analysis import MeshLinkDetailDTO, MeshPairingRequestDTO
from netconsole.services.rail_transit.mesh_pairing import pair_mesh_links


def test_mesh_pairing_keeps_only_unique_exact_identity_matches():
    def sample(mr: str, record: int, offset: str, **overrides):
        fields = dict(
            record_id=record, timestamp=f"2026-12-02 09:00:{offset}", mr_name=mr,
            link_role="ACTIVE", link_status="ACTIVE", link_count=1, source_file=f"{mr}.log",
            source_line_number=record, peer_ap_mac="0200-0000-0001", peer_radio_mac="0200-0000-0011",
            rssi=45,
        )
        return MeshLinkDetailDTO(**(fields | overrides))

    left = [
        sample("CT", 1, "00.000"),
        sample("CT", 2, "02.000", link_role="STANDBY"),
        sample("CT", 3, "03.000", peer_radio_mac=None),
        sample("CT", 4, "04.000"),
        sample("CT", 5, "06.000"),
    ]
    right = [
        sample("CW", 1, "00.100"),
        sample("CW", 2, "02.050", rssi=30),
        sample("CW", 3, "03.000"),
        sample("CW", 4, "04.000"),
        sample("CW", 5, "04.000"),
        sample("CW", 6, "06.000", peer_ap_mac="0200-0000-0002"),
        sample("CW", 7, "08.000"),
    ]

    result = pair_mesh_links(left, right, 200)
    matched = [row for row in result if row.status == "matched"]
    assert [(row.a.record_id, row.b.record_id, row.delta_ms) for row in matched] == [(1, 1, 100), (2, 2, 50)]
    assert matched[1].a.link_role == "STANDBY"
    assert matched[1].b.rssi == 30
    assert (matched[0].a.source_file, matched[0].b.source_file) == ("CT.log", "CW.log")
    assert len(result) == len(left) + len(right) - len(matched)


@pytest.mark.parametrize("duplicate_log", [False, True])
def test_pairing_rejects_nonindependent_sources(monkeypatch, duplicate_log):
    contexts = {
        name: SimpleNamespace(
            mr_id=name if duplicate_log else "same-mr",
            linked_device_uuid="", linked_device_id=None,
            detail_db=name, detail_source_id=1,
            source={"content_sha256": "same-log" if duplicate_log else name},
        )
        for name in ("a", "b")
    }
    service = SimpleNamespace(_context=lambda _site, source: contexts[source])
    monkeypatch.setattr(mesh_analysis_router, "_service", lambda _request: service)
    monkeypatch.setattr(mesh_analysis_router, "_current_site_id", lambda _request: "demo")
    payload = MeshPairingRequestDTO(
        source_a="a", source_b="b", time_from="2026-12-02 09:00:00",
        time_to="2026-12-02 09:00:01", tolerance_ms=200,
    )

    with pytest.raises(HTTPException) as error:
        mesh_analysis_router.pair_sources(None, payload)
    assert error.value.status_code == 422
