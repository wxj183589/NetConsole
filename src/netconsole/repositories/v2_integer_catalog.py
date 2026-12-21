"""Read-only catalog queries for one site-local integer V2 foundation."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from typing import Generic, TypeVar

from netconsole.core.v2_integer_identity import require_id

from .v2_integer_foundation import IntegerSite

MAX_PAGE_SIZE = 500


@dataclass(frozen=True, slots=True)
class DeviceCatalogEntry:
    device_id: int
    name: str
    kind: str
    org_id: int | None
    retired: bool


@dataclass(frozen=True, slots=True)
class OrganizationCatalogEntry:
    org_id: int
    parent_org_id: int | None
    kind: str
    name: str


_CatalogEntry = TypeVar("_CatalogEntry")


@dataclass(frozen=True, slots=True)
class IntegerCatalogPage(Generic[_CatalogEntry]):
    items: list[_CatalogEntry]
    next_cursor: int | None
    has_more: bool


def _cursor(value: int | None) -> int | None:
    return None if value is None else require_id(value)


def _limit(value: int) -> int:
    if type(value) is not int or not 1 <= value <= MAX_PAGE_SIZE:
        raise ValueError(f"page size must be an integer between 1 and {MAX_PAGE_SIZE}")
    return value


def _read_page(
    site: IntegerSite,
    *,
    table: str,
    key_column: str,
    columns: str,
    after_id: int | None,
    limit: int,
    convert: Callable[[tuple[object, ...]], _CatalogEntry],
) -> IntegerCatalogPage[_CatalogEntry]:
    after_id = _cursor(after_id)
    limit = _limit(limit)
    predicate = "" if after_id is None else f"WHERE {key_column} > ?"
    params = () if after_id is None else (after_id,)
    with closing(site._open("static")) as connection:
        # Make the read-only contract explicit at the connection level.
        connection.execute("PRAGMA query_only = ON").close()
        with closing(
            connection.execute(
                f"SELECT {columns} FROM {table} {predicate} "
                f"ORDER BY {key_column} ASC LIMIT ?",
                (*params, limit + 1),
            )
        ) as cursor:
            rows = cursor.fetchall()
    has_more = len(rows) > limit
    rows = rows[:limit]
    return IntegerCatalogPage(
        items=[convert(row) for row in rows],
        next_cursor=require_id(rows[-1][0]) if has_more else None,
        has_more=has_more,
    )


@dataclass(frozen=True, slots=True)
class IntegerCatalog:
    """Read-only access to the static catalog of one ``IntegerSite``."""

    site: IntegerSite

    def list_devices(
        self, *, after_id: int | None = None, limit: int = 100
    ) -> IntegerCatalogPage[DeviceCatalogEntry]:
        return _read_page(
            self.site,
            table="devices",
            key_column="device_id",
            columns="device_id, name, kind, org_id, retired",
            after_id=after_id,
            limit=limit,
            convert=lambda row: DeviceCatalogEntry(
                device_id=require_id(row[0]),
                name=str(row[1]),
                kind=str(row[2]),
                org_id=None if row[3] is None else require_id(row[3]),
                retired=bool(row[4]),
            ),
        )

    def list_organizations(
        self, *, after_id: int | None = None, limit: int = 100
    ) -> IntegerCatalogPage[OrganizationCatalogEntry]:
        return _read_page(
            self.site,
            table="organizations",
            key_column="org_id",
            columns="org_id, parent_org_id, kind, name",
            after_id=after_id,
            limit=limit,
            convert=lambda row: OrganizationCatalogEntry(
                org_id=require_id(row[0]),
                parent_org_id=None if row[1] is None else require_id(row[1]),
                kind=str(row[2]),
                name=str(row[3]),
            ),
        )


__all__ = [
    "DeviceCatalogEntry",
    "IntegerCatalog",
    "IntegerCatalogPage",
    "MAX_PAGE_SIZE",
    "OrganizationCatalogEntry",
]
