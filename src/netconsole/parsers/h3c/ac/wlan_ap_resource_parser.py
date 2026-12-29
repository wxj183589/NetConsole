"""Project FIT-AP resources from H3C AC command responses."""

from __future__ import annotations

import re
from bisect import bisect_left, insort

from netconsole.parsers.h3c.ac.wlan_ap_address_parser import parse_wlan_ap_addresses
from netconsole.parsers.h3c.ac.wlan_ap_connection_record_parser import parse_wlan_ap_connection_records
from netconsole.parsers.h3c.ac.wlan_ap_lldp_parser import parse_wlan_ap_lldp
from netconsole.parsers.h3c.ac.wlan_ap_parser import parse_wlan_ap_list
from netconsole.parsers.h3c.ac.wlan_ap_radio_parser import parse_wlan_ap_radios
from netconsole.parsers.h3c.ac.wlan_ap_radio_type_parser import parse_wlan_ap_radio_types
from netconsole.parsers.h3c.ac.wlan_ap_radio_verbose_parser import parse_wlan_ap_radio_verbose_bbssid


FIT_AP_RESOURCE_REQUIRED_COMMANDS = (
    "display wlan ap all",
    "display wlan ap all address",
    "display wlan ap all radio",
)


def parse_fit_ap_resource_rows(
    outputs: dict[str, str], *, collected_at: str, ac_id: str | int, site_key: str = "",
    include_connection_records: bool = True,
) -> list[dict[str, object | None]]:
    """Join reported resource rows using the original observation clock and AC context."""
    ap_rows = parse_wlan_ap_list(outputs.get("display wlan ap all", ""))
    address_rows = parse_wlan_ap_addresses(outputs.get("display wlan ap all address", ""))
    radio_rows = parse_wlan_ap_radios(outputs.get("display wlan ap all radio", ""))
    ap_ledger = _merge_ap_ledgers(ap_rows, address_rows, radio_rows)
    connection_rows = (
        parse_wlan_ap_connection_records(
            outputs.get("display wlan ap all connection-record", ""),
            collected_at=collected_at,
            ac_id=ac_id,
            site_key=site_key,
        )
        if include_connection_records
        else {}
    )
    radio_type_rows = parse_wlan_ap_radio_types(outputs.get("display wlan ap all radio type", ""))
    bbssid_rows = parse_wlan_ap_radio_verbose_bbssid(outputs.get("display wlan ap all radio verbose filter bbssid", ""))
    lldp_rows = parse_wlan_ap_lldp(outputs.get("display wlan ap all lldp", ""))
    resources: list[dict[str, object | None]] = []
    for row in ap_ledger:
        ap_name = str(row.get("ap_name") or "")
        connection = _connection_record_for_ap(row, connection_rows)
        resource = {
            "site_key": site_key,
            **row,
        }
        # ``connection-record`` identifies ordinary APs by name and therefore
        # carries ``ap_mac=None``. Do not let that empty observation erase the
        # explicit MAC returned by ``display wlan ap all address``.
        if connection.get("ap_mac") or not resource.get("ap_mac"):
            resource.update(connection)
        else:
            resource.update({key: value for key, value in connection.items() if key != "ap_mac"})
        resource.update(
            {
                **radio_type_rows.get(ap_name, {}),
                **bbssid_rows.get(ap_name, {}),
                **lldp_rows.get(ap_name, {}),
            }
        )
        resources.append(resource)
        if connection:
            resources[-1]["connection_record_observed"] = True
    return resources


def _normalize_mac_text(value: object) -> str:
    hex_text = re.sub(r"[^0-9a-fA-F]", "", str(value or ""))
    return hex_text.casefold() if len(hex_text) == 12 else ""


def _merge_ap_ledgers(
    ap_rows: list[dict[str, object | None]],
    address_rows: dict[str, dict[str, object | None]],
    radio_rows: dict[str, dict[str, object | None]],
) -> list[dict[str, object | None]]:
    """Union AP/all, address and radio evidence without inventing identity.

    The V5 address ledger contains offline APs which are absent from some
    ``display wlan ap all`` outputs.  Exact AP-name or equal-MAC matches are
    safe; fuzzy names and cross-station guesses are deliberately rejected.
    """

    merged: list[dict[str, object | None]] = []
    # Indices contain the stable insertion ordinal. Name retains precedence
    # over MAC, and duplicate keys always resolve to the earliest still-live
    # row even when supplemental fields overwrite an earlier identity.
    names: dict[str, list[int]] = {}
    macs: dict[str, list[int]] = {}

    def key_pair(row: dict[str, object | None]) -> tuple[str, str]:
        return str(row.get("ap_name") or "").strip().casefold(), _normalize_mac_text(row.get("ap_mac"))

    def update_index(index: dict[str, list[int]], key: str, ordinal: int, *, add: bool) -> None:
        if not key:
            return
        if add:
            bucket = index.setdefault(key, [])
            if not bucket or ordinal > bucket[-1]:
                bucket.append(ordinal)
            else:
                insort(bucket, ordinal)
        else:
            bucket = index[key]
            bucket.pop(bisect_left(bucket, ordinal))
            if not bucket:
                del index[key]

    def merge_one(row: dict[str, object | None]) -> None:
        name_key, mac_key = key_pair(row)
        bucket = names.get(name_key) or macs.get(mac_key)
        if bucket is None:
            ordinal = len(merged)
            merged.append(dict(row))
            update_index(names, name_key, ordinal, add=True)
            update_index(macs, mac_key, ordinal, add=True)
            return
        ordinal = bucket[0]
        match = merged[ordinal]
        old_name, old_mac = key_pair(match)
        for key, value in row.items():
            if value is not None and value != "":
                match[key] = value
        new_name, new_mac = key_pair(match)
        if old_name != new_name:
            update_index(names, old_name, ordinal, add=False)
            update_index(names, new_name, ordinal, add=True)
        if old_mac != new_mac:
            update_index(macs, old_mac, ordinal, add=False)
            update_index(macs, new_mac, ordinal, add=True)

    for row in ap_rows:
        merge_one(row)
    for row in address_rows.values():
        merge_one(row)
    for row in radio_rows.values():
        merge_one(row)
    return merged


def _connection_record_for_ap(
    resource: dict[str, object | None],
    connection_rows: dict[str, dict[str, object | None]],
) -> dict[str, object | None]:
    name = str(resource.get("ap_name") or "").strip()
    direct = connection_rows.get(name)
    if direct:
        return direct
    resource_mac = _normalize_mac_text(resource.get("ap_mac"))
    if resource_mac:
        for row in connection_rows.values():
            if _normalize_mac_text(row.get("ap_mac")) == resource_mac:
                return row
    return {}
