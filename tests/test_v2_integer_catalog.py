from __future__ import annotations

from pathlib import Path

import pytest

from netconsole.repositories import v2_integer_catalog as catalog
from netconsole.repositories import v2_integer_foundation as foundation


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    run = tmp_path / "_runs" / "integer-catalog" / "fixture"
    run.mkdir(parents=True)
    monkeypatch.setattr(foundation, "test_data_root_base", lambda: tmp_path)
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "test")
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    monkeypatch.delenv("NETCONSOLE_DEV_REAL_DATA", raising=False)
    return run


def _seed(site: foundation.IntegerSite) -> None:
    line = site.register_organization("line", "line")
    station = site.register_organization("station", "station", line)
    for index in range(4):
        site.register_device(f"device-{index}", kind="switch", org_id=station)


def test_catalog_is_site_local_and_returns_exact_integer_keys(isolated):
    first = foundation.initialize_integer_site(isolated, 1)
    second = foundation.initialize_integer_site(isolated, 2)
    _seed(first)
    _seed(second)

    first_page = catalog.IntegerCatalog(first).list_devices(limit=2)
    second_page = catalog.IntegerCatalog(second).list_organizations()

    assert [item.device_id for item in first_page.items] == [1, 2]
    assert all(type(item.device_id) is int for item in first_page.items)
    assert all(item.org_id == 2 for item in first_page.items)
    assert [item.org_id for item in second_page.items] == [1, 2]
    assert second_page.items[1].parent_org_id == 1
    assert all(type(item.org_id) is int for item in second_page.items)


def test_catalog_uses_bounded_keyset_pages_and_keeps_retired_rows(isolated):
    site = foundation.initialize_integer_site(isolated, 7)
    _seed(site)
    site.retire_device(2)
    reader = catalog.IntegerCatalog(site)

    first = reader.list_devices(limit=2)
    second = reader.list_devices(after_id=first.next_cursor, limit=2)
    final = reader.list_devices(after_id=4, limit=2)

    assert first.has_more and first.next_cursor == 2
    assert [item.device_id for item in second.items] == [3, 4]
    assert second.items[0].retired is False
    assert not final.has_more and final.next_cursor is None and final.items == []


def test_catalog_is_read_only_and_rejects_unbounded_or_nonpositive_cursors(isolated):
    site = foundation.initialize_integer_site(isolated, 8)
    _seed(site)
    path = Path(site.directory) / "static.sqlite3"
    before = path.read_bytes()
    reader = catalog.IntegerCatalog(site)

    assert reader.list_devices(limit=catalog.MAX_PAGE_SIZE).items
    assert path.read_bytes() == before
    with pytest.raises(ValueError, match="positive SQLite integer"):
        reader.list_devices(after_id=0)
    with pytest.raises(ValueError, match="positive SQLite integer"):
        reader.list_devices(after_id=True)
    with pytest.raises(ValueError, match="page size"):
        reader.list_devices(limit=catalog.MAX_PAGE_SIZE + 1)
    with pytest.raises(ValueError, match="page size"):
        reader.list_organizations(limit=True)
