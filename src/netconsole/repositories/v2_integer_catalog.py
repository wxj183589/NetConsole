"""Read-only catalog queries for one site-local integer V2 foundation."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from sqlite3 import Connection
from typing import Generic, Protocol, TypeVar

from netconsole.core.v2_integer_identity import require_id
from netconsole.repositories.v2_integer_foundation import read_fit_ap_assignment_periods
from netconsole.repositories.v2_persistent_device_replacement import read_device_replacement_ids
from netconsole.repositories.v2_persistent_management_address import active_management_address_filter

class CatalogReadScope(Protocol):
    def _open(self, store: str) -> Connection: ...


MAX_PAGE_SIZE = 500


@dataclass(frozen=True, slots=True)
class DeviceCatalogEntry:
    device_id: int
    name: str
    kind: str
    org_id: int | None
    retired: bool


@dataclass(frozen=True, slots=True)
class DeviceInventoryEntry(DeviceCatalogEntry):
    primary_address: str | None
    backup_address: str | None


@dataclass(frozen=True, slots=True)
class EngineeringInventoryEntry(DeviceInventoryEntry):
    project_phase: str
    debugging_status: str
    work_scope_status: str
    work_scope_reason: str | None
    engineering_updated_at_ns: int | None


@dataclass(frozen=True, slots=True)
class OrganizationCatalogEntry:
    org_id: int
    parent_org_id: int | None
    kind: str
    name: str
    retired: bool | None = None


@dataclass(frozen=True, slots=True)
class OrganizationCatalogDetail:
    organization: OrganizationCatalogEntry
    parent: OrganizationCatalogEntry | None
    children: IntegerCatalogPage[OrganizationCatalogEntry]
    devices: IntegerCatalogPage[DeviceCatalogEntry]


@dataclass(frozen=True, slots=True)
class ManagementAddressCatalogEntry:
    address_id: int
    role: str
    address: str


@dataclass(frozen=True, slots=True)
class PortCatalogEntry:
    port_id: int
    name: str


_CatalogEntry = TypeVar("_CatalogEntry")


@dataclass(frozen=True, slots=True)
class IntegerCatalogPage(Generic[_CatalogEntry]):
    items: list[_CatalogEntry]
    next_cursor: int | None
    has_more: bool


@dataclass(frozen=True, slots=True)
class DeviceCatalogDetail:
    device: DeviceCatalogEntry
    controller_id: int | None
    addresses: IntegerCatalogPage[ManagementAddressCatalogEntry]
    ports: IntegerCatalogPage[PortCatalogEntry]


@dataclass(frozen=True, slots=True)
class DeviceInventoryDetail(DeviceCatalogDetail):
    controller_name: str | None
    fit_aps: IntegerCatalogPage[DeviceInventoryEntry]
    fit_ap_summary: dict[str, int]
    replacement_ids: tuple[int | None, int | None] | None = None
    controller_assignment_period: int | None = None


@dataclass(frozen=True, slots=True)
class SiteProfileCatalogEntry:
    site_id: int
    display_name: str
    line_org_id: int


def _cursor(value: int | None) -> int | None:
    return None if value is None else require_id(value)


def _limit(value: int) -> int:
    if type(value) is not int or not 1 <= value <= MAX_PAGE_SIZE:
        raise ValueError(f"page size must be an integer between 1 and {MAX_PAGE_SIZE}")
    return value


def _read_page(
    site: CatalogReadScope,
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
    return _page(rows, limit, convert)


def _page(
    rows: list[tuple[object, ...]],
    limit: int,
    convert: Callable[[tuple[object, ...]], _CatalogEntry],
) -> IntegerCatalogPage[_CatalogEntry]:
    has_more = len(rows) > limit
    rows = rows[:limit]
    return IntegerCatalogPage(
        items=[convert(row) for row in rows],
        next_cursor=require_id(rows[-1][0]) if has_more else None,
        has_more=has_more,
    )


def _device(row: tuple[object, ...]) -> DeviceCatalogEntry:
    return DeviceCatalogEntry(
        device_id=require_id(row[0]),
        name=str(row[1]),
        kind=str(row[2]),
        org_id=None if row[3] is None else require_id(row[3]),
        retired=bool(row[4]),
    )


def _inventory_device(row: tuple[object, ...]) -> DeviceInventoryEntry:
    device = _device(row)
    return DeviceInventoryEntry(
        device.device_id, device.name, device.kind, device.org_id, device.retired,
        None if row[5] is None else str(row[5]), None if row[6] is None else str(row[6]),
    )


def _engineering_inventory_device(row: tuple[object, ...]) -> EngineeringInventoryEntry:
    device = _inventory_device(row)
    from netconsole.repositories.v2_persistent_device_engineering import validate_device_engineering_fields
    work_scope_reason = row[11] or None
    values = {"project_phase": row[7], "debugging_status": row[8], "work_scope_status": row[9],
              "work_scope_reason": work_scope_reason}
    if len(validate_device_engineering_fields(values)) != len(values):
        raise ValueError("invalid persisted device engineering attributes")
    return EngineeringInventoryEntry(
        device.device_id, device.name, device.kind, device.org_id, device.retired,
        device.primary_address, device.backup_address, str(row[7]), str(row[8]), str(row[9]),
        work_scope_reason, None if row[10] is None else require_id(row[10]),
    )


def _inventory_device_columns(active: str = "") -> str:
    addresses = ", ".join(
        "(SELECT a.address FROM management_addresses a WHERE a.device_id=d.device_id "
        f"AND a.role='{role}'{active} ORDER BY a.address_id LIMIT 1)"
        for role in ("PRIMARY", "BACKUP")
    )
    return "d.device_id, d.name, d.kind, d.org_id, d.retired, " + addresses


def _organization(row: tuple[object, ...]) -> OrganizationCatalogEntry:
    return OrganizationCatalogEntry(
        org_id=require_id(row[0]),
        parent_org_id=None if row[1] is None else require_id(row[1]),
        kind=str(row[2]),
        name=str(row[3]),
        retired=None if len(row)==4 else bool(row[4]),
    )


def _child_rows(
    connection: Connection,
    *,
    table: str,
    key: str,
    columns: str,
    device_id: int,
    after_id: int | None,
    limit: int,
) -> list[tuple[object, ...]]:
    predicate = "" if after_id is None else f" AND {key} > ?"
    params = () if after_id is None else (after_id,)
    with closing(connection.execute(
        f"SELECT {columns} FROM {table} WHERE device_id = ?{predicate} ORDER BY {key} LIMIT ?",
        (device_id, *params, limit + 1),
    )) as cursor:
        return cursor.fetchall()


def _relation_page(
    connection: Connection,
    *,
    table: str,
    key_column: str,
    columns: str,
    where: str,
    params: tuple[object, ...],
    after_id: int | None,
    limit: int,
    convert: Callable[[tuple[object, ...]], _CatalogEntry],
) -> IntegerCatalogPage[_CatalogEntry]:
    after_id, limit = _cursor(after_id), _limit(limit)
    cursor = "" if after_id is None else f" AND {key_column} > ?"
    with closing(connection.execute(
        f"SELECT {columns} FROM {table} WHERE {where}{cursor} "
        f"ORDER BY {key_column} ASC LIMIT ?",
        (*params, *(() if after_id is None else (after_id,)), limit + 1),
    )) as result:
        rows = result.fetchall()
    return _page(rows, limit, convert)


def _inventory_filter(*, search: str | None, organization_id: int | None,
                      unassigned: bool, kind: str | None, after_id: int | None, active: str) -> tuple[str, str, list]:
    if type(unassigned) is not bool or (organization_id is not None and unassigned):
        raise ValueError("invalid organization filter")
    if kind is not None and kind not in {"switch", "ac", "fit_ap", "mr", "other"}:
        raise ValueError("invalid device kind")
    if kind == "fit_ap":
        raise ValueError("FIT-AP is an AC child resource; use AC FIT-AP resources")
    if search is not None and (
        not isinstance(search, str) or search != search.strip()
        or not 1 <= len(search) <= 100 or any(ord(c) < 32 for c in search)
    ):
        raise ValueError("invalid inventory search")
    criteria = ["d.device_id > ?"]
    params = [after_id or 0]
    if kind is None:
        criteria.append("d.kind <> 'fit_ap'")
    cte = ""
    if organization_id is not None:
        # UNION (not UNION ALL) also bounds a corrupt organization's cycle.
        cte = ("WITH RECURSIVE subtree(org_id) AS (SELECT org_id FROM organizations WHERE org_id = ? "
               "UNION SELECT o.org_id FROM organizations o JOIN subtree s ON o.parent_org_id=s.org_id) ")
        params.insert(0, require_id(organization_id))
        criteria.append("d.org_id IN (SELECT org_id FROM subtree)")
    elif unassigned:
        criteria.append("d.org_id IS NULL")
    if kind is not None:
        criteria.append("d.kind = ?")
        params.append(kind)
    if search is not None:
        criteria.append(
            "(instr(lower(d.name), lower(?)) > 0 OR EXISTS (SELECT 1 FROM management_addresses a "
            f"WHERE a.device_id=d.device_id AND instr(lower(a.address), lower(?)) > 0{active}))"
        )
        params.extend((search, search))
    return cte, " AND ".join(criteria), params


def _fit_ap_scope(ac_id,org_id=None,unassigned=False,search=None):
    """Shared exact native AC resource filter for pages and workbook."""
    criteria=["r.ac_id=?","d.kind='fit_ap'"];params=[require_id(ac_id)]
    if type(unassigned) is not bool or (org_id is not None and unassigned):raise ValueError("invalid FIT-AP organization scope")
    if org_id is not None:criteria.append("d.org_id=?");params.append(require_id(org_id))
    elif unassigned:criteria.append("d.org_id IS NULL")
    if search is not None:
        if not isinstance(search,str) or search!=search.strip() or not 1<=len(search)<=100 or any(ord(c)<32 for c in search):
            raise ValueError("invalid FIT-AP search")
        criteria.append("(instr(lower(d.name), lower(?)) > 0 OR EXISTS (SELECT 1 FROM management_addresses m "
            "WHERE m.device_id=d.device_id AND instr(lower(m.address), lower(?)) > 0))")
        params.extend((search,search))
    return criteria,params


@dataclass(frozen=True, slots=True)
class IntegerCatalog:
    """Read-only access to the static catalog of one ``IntegerSite``."""

    site: CatalogReadScope

    def get_site_profile(self) -> SiteProfileCatalogEntry | None:
        with closing(self.site._open("static")) as connection:
            connection.execute("PRAGMA query_only = ON").close()
            with closing(connection.execute(
                "SELECT site_id, display_name, line_org_id FROM site_profile WHERE site_id = ?",
                (self.site.site_id,),
            )) as cursor:
                row = cursor.fetchone()
        if row is None:
            return None
        return SiteProfileCatalogEntry(
            site_id=require_id(row[0]), display_name=str(row[1]), line_org_id=require_id(row[2]),
        )

    def list_devices(
        self, *, after_id: int | None = None, limit: int = 100, kind: str | None = None,
    ) -> IntegerCatalogPage[DeviceCatalogEntry]:
        if kind is not None:
            return self.find_devices(after_id=after_id, limit=limit, kind=kind)
        return _read_page(
            self.site,
            table="devices",
            key_column="device_id",
            columns="device_id, name, kind, org_id, retired",
            after_id=after_id,
            limit=limit,
            convert=_device,
        )

    def find_devices(
        self, *, name_contains: str | None = None, exact_device_id: int | None = None,
        after_id: int | None = None, limit: int = 100, kind: str | None = None,
    ) -> IntegerCatalogPage[DeviceCatalogEntry]:
        """Find rows in the selected Static store before applying the page limit."""
        after_id, limit = _cursor(after_id), _limit(limit)
        if kind is not None and kind not in {"switch", "ac", "fit_ap", "mr", "other"}:
            raise ValueError("invalid device kind")
        if exact_device_id is not None and name_contains is None:
            value = require_id(exact_device_id)
            if after_id is not None and after_id >= value:
                return IntegerCatalogPage(items=[], next_cursor=None, has_more=False)
            predicate = "device_id = ?"
        elif exact_device_id is None and (
            isinstance(name_contains, str) and name_contains == name_contains.strip()
            and 1 <= len(name_contains) <= 100 and not any(ord(c) < 32 for c in name_contains)
        ):
            # Literal search, not a LIKE pattern. SQLite lower() folds ASCII
            # device-name prefixes while retaining exact non-ASCII text.
            predicate, value = "instr(lower(name), lower(?)) > 0", name_contains
        elif exact_device_id is None and name_contains is None and kind is not None:
            predicate, value = "1 = ?", 1
        else:
            raise ValueError("use one valid Catalog device search field")
        kind_predicate = "" if kind is None else " AND kind = ?"
        kind_params = () if kind is None else (kind,)
        with closing(self.site._open("static")) as connection:
            connection.execute("PRAGMA query_only = ON").close()
            with closing(connection.execute(
                "SELECT device_id, name, kind, org_id, retired FROM devices "
                f"WHERE {predicate}{kind_predicate} AND device_id > ? ORDER BY device_id LIMIT ?",
                (value, *kind_params, after_id or 0, limit + 1),
            )) as cursor:
                rows = cursor.fetchall()
        return _page(rows, limit, _device)

    def list_inventory_devices(
        self, *, search: str | None = None, organization_id: int | None = None,
        unassigned: bool = False, kind: str | None = None, after_id: int | None = None, limit: int = 100,
    ) -> IntegerCatalogPage[EngineeringInventoryEntry]:
        """Mature inventory page: filter before paging, never fetch all device details."""
        after_id, limit = _cursor(after_id), _limit(limit)
        with closing(self.site._open("static")) as connection:
            connection.execute("PRAGMA query_only = ON").close()
            connection.execute("BEGIN").close()
            active = active_management_address_filter(connection)
            cte, where, params = _inventory_filter(search=search, organization_id=organization_id,
                unassigned=unassigned, kind=kind, after_id=after_id, active=active)
            params.append(limit + 1)
            from netconsole.repositories.v2_persistent_device_engineering import _table
            from netconsole.repositories.v2_persistent_device_engineering import _table_reason
            engineering_present = _table(connection)
            reason_present = _table_reason(connection)
            if engineering_present:
                engineering_columns = (
                    "COALESCE(e.project_phase,'unspecified'),COALESCE(e.debugging_status,'unspecified'),"
                    "COALESCE(e.work_scope_status,'included'),COALESCE(e.updated_at_ns,r.updated_at_ns),r.work_scope_reason"
                )
                engineering_join = " LEFT JOIN device_engineering_attributes e ON e.device_id=d.device_id "
            else:
                engineering_columns = "'unspecified','unspecified','included',r.updated_at_ns,r.work_scope_reason" if reason_present else "'unspecified','unspecified','included',NULL,NULL"
                engineering_join = " "
            if reason_present:
                engineering_join += " LEFT JOIN device_engineering_reasons r ON r.device_id=d.device_id "
            elif engineering_present:
                engineering_join += " LEFT JOIN (SELECT NULL AS device_id,NULL AS work_scope_reason,NULL AS updated_at_ns) r ON 0 "
            with closing(connection.execute(
                cte + "SELECT " + _inventory_device_columns(active) + "," + engineering_columns + " FROM devices d" + engineering_join + " WHERE "
                + where + " ORDER BY d.device_id LIMIT ?",
                params,
            )) as cursor:
                rows = cursor.fetchall()
        return _page(rows, limit, _engineering_inventory_device)

    def export_archive_inventory(self, *, search: str | None = None, organization_id: int | None = None,
                                 unassigned: bool = False, kind: str | None = None, selected: tuple[int, ...] = ()) -> list[tuple]:
        """A single pinned Static read, including the actual direct organization label."""
        if type(selected) is not tuple or len(selected) > 100 or len(set(selected)) != len(selected):
            raise ValueError("invalid selected archive scope")
        for device_id in selected:
            require_id(device_id)
        if selected and (search is not None or organization_id is not None or unassigned or kind is not None):
            raise ValueError("selected archive cannot mix filters")
        from netconsole.repositories.v2_persistent_device_engineering import (
            _table as engineering_table,
            _table_reason as engineering_reason_table,
        )
        from netconsole.repositories.v2_persistent_device_metadata import (
            _table as metadata_table,
        )
        from netconsole.repositories.v2_persistent_device_metadata import _text
        with closing(self.site._open("static")) as connection:
            connection.execute("PRAGMA query_only = ON").close()
            connection.execute("BEGIN").close()
            active = active_management_address_filter(connection)
            # The workbook describes the current archive. The full Static snapshot retains former address identities.
            address_columns = ", ".join(
                "(SELECT group_concat(address, char(10)) FROM (SELECT a.address FROM management_addresses a "
                f"WHERE a.device_id=d.device_id AND a.role='{role}'{active} ORDER BY a.address_id))"
                for role in ("PRIMARY", "BACKUP")
            )
            export_columns = "d.device_id, d.name, d.kind, d.org_id, d.retired, " + address_columns
            cte, where, params = _inventory_filter(search=search, organization_id=organization_id,
                unassigned=unassigned, kind=kind, after_id=None, active=active)
            if selected:
                where += " AND d.device_id IN (" + ",".join("?" for _ in selected) + ")"
                params.extend(selected)
            metadata = metadata_table(connection)
            fields = ", m.vendor, m.model, m.serial, m.source, m.updated_at_ns" if metadata else ", NULL,NULL,NULL,NULL,NULL"
            join = " LEFT JOIN device_metadata m ON m.device_id=d.device_id " if metadata else " "
            engineering = engineering_table(connection)
            has_engineering_reason = engineering_reason_table(connection)
            engineering_fields = (
                ", COALESCE(e.project_phase,'unspecified'),COALESCE(e.debugging_status,'unspecified'),"
                "COALESCE(e.work_scope_status,'included')"
                if engineering else ", 'unspecified','unspecified','included'"
            )
            engineering_join = " LEFT JOIN device_engineering_attributes e ON e.device_id=d.device_id " if engineering else " "
            reason_field = ", NULLIF(r.work_scope_reason, '')" if has_engineering_reason else ", NULL"
            reason_join = " LEFT JOIN device_engineering_reasons r ON r.device_id=d.device_id " if has_engineering_reason else " "
            with closing(connection.execute(
                cte + "SELECT " + export_columns + ", o.name, (SELECT display_name FROM site_profile WHERE site_id = ?)"
                + fields + engineering_fields + reason_field + " FROM devices d "
                "LEFT JOIN organizations o ON o.org_id=d.org_id" + join + engineering_join + reason_join + "WHERE " + where
                + " ORDER BY d.device_id LIMIT ?", (*params[:1], self.site.site_id, *params[1:], 5001) if cte else (self.site.site_id, *params, 5001),
            )) as cursor:
                rows=cursor.fetchall()
                if selected and (len(rows) != len(selected) or {row[0] for row in rows} != set(selected)):
                    raise LookupError("selected archive identities are not fully present in this site")
                for row in rows:
                    if row[12] is None:
                        if any(value is not None for value in (*row[9:12],row[13])):
                            raise ValueError("archive metadata source missing")
                    else:
                        if row[12]!="USER_CONFIRMED":
                            raise ValueError("archive metadata source not verified")
                        require_id(row[13])
                        for value in row[9:12]:
                            _text(value)
                return rows

    def export_fit_ap_inventory(self,ac_id,*,search=None,org_id=None,unassigned=False,selected=()):
        """One read transaction, provenance from actual Static rows, no remote collection."""
        criteria,params=_fit_ap_scope(ac_id,org_id,unassigned,search)
        if type(selected) is not tuple or len(selected)>64 or len(set(selected))!=len(selected):
            raise ValueError("invalid selected FIT-AP scope")
        if selected:
            for identity in selected:require_id(identity)
            criteria.append("d.device_id IN ("+",".join("?" for _ in selected)+")");params.extend(selected)
        with closing(self.site._open("static")) as connection:
            connection.execute("PRAGMA query_only = ON").close()
            connection.execute("BEGIN").close()
            controller=connection.execute("SELECT name FROM devices WHERE device_id=? AND kind='ac' AND retired=0",(ac_id,)).fetchone()
            profile=connection.execute("SELECT display_name FROM site_profile WHERE site_id=?",(self.site.site_id,)).fetchone()
            if controller is None or profile is None:raise PermissionError("AC or site no longer available")
            from netconsole.repositories.v2_persistent_device_metadata import _table,_text
            has_metadata=_table(connection)
            fields=",m.model,m.source" if has_metadata else ",NULL,NULL"
            join=" LEFT JOIN device_metadata m ON m.device_id=d.device_id " if has_metadata else " "
            rows=connection.execute("SELECT "+_inventory_device_columns()+", o.name"+fields+" FROM fit_ap_ac r JOIN devices d ON d.device_id=r.fit_ap_id "
                "LEFT JOIN organizations o ON o.org_id=d.org_id"+join+"WHERE "+" AND ".join(criteria)+" ORDER BY d.device_id LIMIT 5001",params).fetchall()
            if any((row[9] not in {None,"USER_CONFIRMED"}) or (row[9] is None and row[8] is not None) for row in rows):
                raise ValueError("unverified AP model metadata")
            for row in rows:
                if row[8] is not None:_text(row[8])
            if selected and set(row[0] for row in rows)!=set(selected):
                raise PermissionError("selected FIT-AP scope changed")
            return profile[0],controller[0],rows

    def get_device(
        self,
        device_id: int,
        *,
        after_address_id: int | None = None,
        after_port_id: int | None = None,
        after_fit_ap_id: int | None = None,
        fit_ap_org_id: int | None = None,
        fit_ap_unassigned: bool = False,
        fit_ap_search: str | None = None,
        inventory: bool = False,
        include_replacements: bool = False,
        limit: int = 100,
    ) -> DeviceCatalogDetail | None:
        """Read a single local device and bounded child pages from one Static snapshot."""
        device_id = require_id(device_id)
        after_address_id, after_port_id = _cursor(after_address_id), _cursor(after_port_id)
        after_fit_ap_id = _cursor(after_fit_ap_id)
        fit_ap_org_id = _cursor(fit_ap_org_id)
        if type(fit_ap_unassigned) is not bool or (fit_ap_unassigned and fit_ap_org_id is not None):
            raise ValueError("invalid FIT-AP organization scope")
        if fit_ap_search is not None and (
            not isinstance(fit_ap_search, str) or fit_ap_search != fit_ap_search.strip()
            or not 1 <= len(fit_ap_search) <= 100 or any(ord(c) < 32 for c in fit_ap_search)
        ):
            raise ValueError("invalid FIT-AP search")
        if not inventory and (after_fit_ap_id is not None or fit_ap_org_id is not None or fit_ap_unassigned or fit_ap_search is not None):
            raise ValueError("FIT-AP filters require inventory detail")
        if include_replacements and not inventory:
            raise ValueError("device replacements require inventory detail")
        limit = _limit(limit)
        with closing(self.site._open("static")) as connection, connection:
            connection.execute("PRAGMA query_only = ON").close()
            connection.execute("BEGIN").close()
            with closing(connection.execute(
                "SELECT d.device_id, d.name, d.kind, d.org_id, d.retired, r.ac_id "
                "FROM devices d LEFT JOIN fit_ap_ac r ON r.fit_ap_id = d.device_id "
                "WHERE d.device_id = ?",
                (device_id,),
            )) as cursor:
                row = cursor.fetchone()
            if row is None:
                return None
            active = active_management_address_filter(connection)
            addresses = connection.execute(
                f"""SELECT a.address_id,a.role,a.address FROM management_addresses a
                    WHERE a.device_id=? AND a.address_id>?{active} ORDER BY a.address_id LIMIT ?""",
                (device_id, after_address_id or 0, limit + 1),
            ).fetchall()
            ports = _child_rows(
                connection, table="ports", key="port_id", columns="port_id, name",
                device_id=device_id, after_id=after_port_id, limit=limit,
            )
            if inventory:
                replacement_ids = read_device_replacement_ids(connection, device_id) if include_replacements else None
                with closing(connection.execute(
                    "SELECT name FROM devices WHERE device_id=?", (row[5],),
                )) as cursor:
                    controller = cursor.fetchone()
                controller_assignment_period = (
                    read_fit_ap_assignment_periods(connection, (device_id,)).get(device_id, 0)
                    if row[2] == "fit_ap" and row[5] is not None else None
                )
                # Exact organization identity, not a name or inferred AC group.
                # Compute counts before paging from the same Static snapshot.
                criteria,params=_fit_ap_scope(device_id,fit_ap_org_id,fit_ap_unassigned,fit_ap_search)
                clause = " FROM fit_ap_ac r JOIN devices d ON d.device_id=r.fit_ap_id WHERE " + " AND ".join(criteria)
                with closing(connection.execute(
                    "SELECT " + _inventory_device_columns() + clause
                    + " AND d.device_id>? ORDER BY d.device_id LIMIT ?",
                    (*params, after_fit_ap_id or 0, limit + 1),
                )) as cursor:
                    fit_aps = cursor.fetchall()
                if row[2] == "ac":
                    with closing(connection.execute(
                        "SELECT COUNT(*), COUNT(CASE WHEN d.retired=1 THEN 1 END), "
                        "COUNT(CASE WHEN d.org_id IS NULL THEN 1 END), "
                        "COUNT(CASE WHEN NOT EXISTS (SELECT 1 FROM fit_ap_segments s "
                        "WHERE s.fit_ap_id=d.device_id) THEN 1 END)" + clause,
                        params,
                    )) as cursor:
                        total, retired, unassigned, unplanned = cursor.fetchone()
                else:
                    total = retired = unassigned = unplanned = 0
                fit_ap_summary = {"total": total, "retired": retired, "unassigned": unassigned, "segment_unrecorded": unplanned}
        detail = DeviceCatalogDetail(
            device=_device(row),
            controller_id=None if row[5] is None else require_id(row[5]),
            addresses=_page(addresses, limit, lambda a: ManagementAddressCatalogEntry(
                require_id(a[0]), str(a[1]), str(a[2]),
            )),
            ports=_page(ports, limit, lambda p: PortCatalogEntry(require_id(p[0]), str(p[1]))),
        )
        if inventory:
            return DeviceInventoryDetail(
                detail.device, detail.controller_id, detail.addresses, detail.ports,
                None if controller is None else str(controller[0]), _page(fit_aps, limit, _inventory_device), fit_ap_summary,
                replacement_ids=replacement_ids, controller_assignment_period=controller_assignment_period,
            )
        return detail

    def get_organization(
        self,
        org_id: int,
        *,
        after_child_id: int | None = None,
        after_device_id: int | None = None,
        limit: int = 100,
    ) -> OrganizationCatalogDetail | None:
        """Read one organization and its bounded relations from one Static snapshot."""
        org_id = require_id(org_id)
        after_child_id, after_device_id = _cursor(after_child_id), _cursor(after_device_id)
        limit = _limit(limit)
        with closing(self.site._open("static")) as connection, connection:
            connection.execute("PRAGMA query_only = ON").close()
            connection.execute("BEGIN").close()
            retirement_enabled=bool(connection.execute("PRAGMA table_list('organization_retirements')").fetchall())
            if retirement_enabled:
                from netconsole.repositories.v2_integer_foundation import _verify_org_retirement_schema
                _verify_org_retirement_schema(connection)
            extra = (", EXISTS(SELECT 1 FROM organization_retirements r WHERE r.org_id=o.org_id), "
                     "EXISTS(SELECT 1 FROM organization_retirements r WHERE r.org_id=p.org_id) "
                     if retirement_enabled else " ")
            with closing(connection.execute(
                "SELECT o.org_id, o.parent_org_id, o.kind, o.name, "
                 "p.org_id, p.parent_org_id, p.kind, p.name" + extra +
                "FROM organizations AS o "
                "LEFT JOIN organizations AS p ON p.org_id = o.parent_org_id "
                "WHERE o.org_id = ?",
                (org_id,),
            )) as cursor:
                row = cursor.fetchone()
            if row is None:
                return None
            organization = _organization((*row[:4],row[8]) if retirement_enabled else row[:4])
            if organization.parent_org_id is not None and row[4] is None:
                raise ValueError("Catalog organization parent is missing")
            parent = None if row[4] is None else _organization((*row[4:8],row[9]) if retirement_enabled else row[4:8])
            children = _relation_page(
                connection,
                table="organizations",
                key_column="org_id",
                columns="org_id, parent_org_id, kind, name" + (
                    ", EXISTS(SELECT 1 FROM organization_retirements r WHERE r.org_id=organizations.org_id)" if retirement_enabled else ""
                ),
                where="parent_org_id = ?",
                params=(org_id,),
                after_id=after_child_id,
                limit=limit,
                convert=_organization,
            )
            devices = _relation_page(
                connection,
                table="devices",
                key_column="device_id",
                columns="device_id, name, kind, org_id, retired",
                where="org_id = ?",
                params=(org_id,),
                after_id=after_device_id,
                limit=limit,
                convert=_device,
            )
        return OrganizationCatalogDetail(organization, parent, children, devices)

    def list_organizations(
        self, *, after_id: int | None = None, limit: int = 100,
    ) -> IntegerCatalogPage[OrganizationCatalogEntry]:
        with closing(self.site._open("static")) as connection, connection:
            connection.execute("PRAGMA query_only=ON")
            connection.execute("BEGIN")
            columns="org_id, parent_org_id, kind, name"
            if connection.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='organization_retirements'").fetchone():
                from netconsole.repositories.v2_integer_foundation import _verify_org_retirement_schema
                _verify_org_retirement_schema(connection)
                columns += ", EXISTS(SELECT 1 FROM organization_retirements r WHERE r.org_id=organizations.org_id)"
            return _relation_page(connection,table="organizations",key_column="org_id",columns=columns,
                where="1=1",params=(),after_id=after_id,limit=limit,convert=_organization)


__all__ = [
    "DeviceCatalogDetail",
    "DeviceCatalogEntry",
    "IntegerCatalog",
    "IntegerCatalogPage",
    "MAX_PAGE_SIZE",
    "ManagementAddressCatalogEntry",
    "OrganizationCatalogDetail",
    "OrganizationCatalogEntry",
    "PortCatalogEntry",
    "SiteProfileCatalogEntry",
]
