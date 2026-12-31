"""W299 Product-level FIT-AP identity and address-reuse candidates."""

from __future__ import annotations

from contextlib import closing
import sqlite3

from test_v2_product_fit_ap_discovery import discovered  # noqa: F401


def _stores(site):
    snapshots = {}
    for domain in ("static", "dynamic", "tasks", "history"):
        with closing(site._open(domain)) as database:
            snapshots[domain] = tuple(database.iterdump())
    return snapshots


def _new_physical_ap(outputs, *, address: str) -> dict[str, str]:
    return {
        command: value.replace("AP-01", "AP-02")
        .replace("SN-01", "SN-02")
        .replace("0011-2233-4455", "0011-2233-4466")
        .replace("001122334455", "001122334466")
        .replace("192.0.2.41", address)
        for command, value in outputs.items()
    }


def test_product_registration_rejects_second_fit_ap_on_active_ip_without_merging(
    discovered,
):  # noqa: F811
    fixture = discovered
    _, first_observation = fixture.collect("a" * 32)
    first = fixture.register(first_observation)
    assert first.status_code == 200, first.text
    first_device = int(first.json()["device_id"])

    fixture.outputs.update(_new_physical_ap(fixture.outputs, address="192.0.2.41"))
    _, second_observation = fixture.collect("b" * 32)
    after_second_capture = _stores(fixture.site)

    rejected = fixture.register(second_observation)

    assert rejected.status_code == 409, rejected.text
    assert _stores(fixture.site) == after_second_capture
    with fixture.admission().hold_site() as (site, _, __), closing(site._open("static")) as database:
        assert database.execute(
            "SELECT COUNT(*) FROM devices WHERE kind='fit_ap' AND retired=0",
        ).fetchone() == (1,)
        assert database.execute(
            "SELECT COUNT(*) FROM devices WHERE device_id=? AND retired=0", (first_device,),
        ).fetchone() == (1,)
        assert database.execute("SELECT COUNT(*) FROM device_replacements").fetchone() == (0,)


def test_product_replacement_with_missing_predecessor_evidence_is_not_committed(
    discovered,
):  # noqa: F811
    fixture = discovered
    _, first_observation = fixture.collect("c" * 32)
    first = fixture.register(first_observation)
    assert first.status_code == 200, first.text
    old_device = int(first.json()["device_id"])

    fixture.outputs.update(_new_physical_ap(fixture.outputs, address="192.0.2.42"))
    _, replacement_observation = fixture.collect("d" * 32)
    before_confirmation = _stores(fixture.site)

    pending = fixture.register(replacement_observation | {"retired_device_id": str(old_device)})

    assert pending.status_code == 200, pending.text
    assert pending.json()["status"] == "replacement_confirmation_required", pending.text
    assert _stores(fixture.site) == before_confirmation
    with fixture.admission().hold_site() as (site, _, __), closing(site._open("static")) as database:
        assert database.execute(
            "SELECT retired FROM devices WHERE device_id=?", (old_device,),
        ).fetchone() == (0,)
        assert database.execute("SELECT COUNT(*) FROM device_replacements").fetchone() == (0,)
