"""Authenticated, single-target registration from locally captured H3C evidence."""

from base64 import urlsafe_b64encode
from contextlib import ExitStack
from hashlib import sha256
import json
import re
import sqlite3
from threading import Event

from fastapi import Body, HTTPException, Request, Response

from netconsole.application.rail_transit.v2_fit_ap_snapshot_events import _apid
from netconsole.application.rail_transit.v2_persistent_ac_resources import (
    _current_ac_history_item, _verified_native_current_ac_payload,
)
from netconsole.backend.v2_persistent_catalog_writer import PersistentCatalogWriteBlocked
from netconsole.core.ap_identity.normalizers import normalize_mac_key
from netconsole.core.fit_ap_serial_identity import clean_fit_ap_serial, fit_ap_serial_identity_key
from netconsole.core.v2_fit_ap_mac_period import require_fit_ap_mac
from netconsole.core.v2_integer_identity import encode_id
from netconsole.parsers.h3c.ac.wlan_ap_address_parser import parse_wlan_ap_addresses
from netconsole.parsers.h3c.ac.wlan_ap_parser import parse_wlan_ap_list
from netconsole.repositories.v2_integer_foundation import _management_address, _name
from netconsole.repositories.v2_persistent_device_batch import BatchScopeChanged, _id
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.repositories.v2_persistent_fit_ap_discovery import (
    RetiredFitApInstallation, read_discovered_fit_ap_registration, read_fit_ap_discovery_replacement,
    register_discovered_fit_ap,
)
from netconsole.repositories.v2_persistent_fit_ap_resources import read_fit_ap_resource_current
from netconsole.repositories.v2_product_runtime_targets import preview_runtime_target


_FIELDS = {"ac_id", "address_id", "role", "address", "source_id", "generation_id", "observed_at_ns",
           "evidence", "ap_name", "ap_ip", "ap_mac", "serial_number"}
_REPLACEMENT_FIELDS = {"retired_device_id", "retired_address_id", "retired_mac", "retired_serial_number"}
_REPLACEMENT_PREVIEW_FIELDS = {"retired_device_id"}


def _registration_result(status, registered):
    device, address = registered
    return {"status": status, "device_id": encode_id(device), "address_id": encode_id(address)}


def _require_unique_h3c_identity(outputs, name, ip, mac, serial):
    inventory = parse_wlan_ap_list(outputs["display wlan ap all"])
    by_name = [item for item in inventory if item.get("ap_name") == name]
    by_serial = [item for item in inventory if fit_ap_serial_identity_key(item.get("serial_number")) == serial]
    if len(by_name) != 1 or by_name != by_serial:
        raise BatchScopeChanged("AC 原始盘点中没有唯一匹配的 FIT-AP 名称和序列号")
    verified_serial = clean_fit_ap_serial(by_name[0].get("serial_number"))
    apid = _apid(by_name[0].get("apid"))
    if apid is None or sum(_apid(item.get("apid")) == apid for item in inventory) != 1:
        raise BatchScopeChanged("AC 原始盘点中没有唯一匹配的 FIT-AP APID")
    addresses = [item for line in outputs["display wlan ap all address"].splitlines()
                 for item in parse_wlan_ap_addresses(line).values()]
    by_name = [item for item in addresses if item.get("ap_name") == name]
    by_mac = [item for item in addresses if normalize_mac_key(item.get("ap_mac")) == mac]
    by_ip = [item for item in addresses if item.get("ap_ip") == ip]
    if len(by_name) != 1 or by_name != by_mac or by_name != by_ip:
        raise BatchScopeChanged("AC 原始地址报告中没有唯一匹配的 FIT-AP 管理地址与 MAC")
    return verified_serial


def _register(runtime, selection):
    ac, endpoint, source, generation, stamp = (_id(selection[key]) for key in (
        "ac_id", "address_id", "source_id", "generation_id", "observed_at_ns",
    ))
    evidence = selection["evidence"]
    predecessor = _id(selection["retired_device_id"]) if "retired_device_id" in selection else None
    replaces = None
    if "retired_address_id" in selection:
        replaces = RetiredFitApInstallation(
            predecessor, _id(selection["retired_address_id"]),
            selection["retired_mac"], selection["retired_serial_number"],
        )
    role, address = selection["role"], selection["address"]
    name, ip = _name(selection["ap_name"]), _management_address(selection["ap_ip"])
    mac = require_fit_ap_mac("AP_CHASSIS_MAC", selection["ap_mac"])
    serial = fit_ap_serial_identity_key(selection["serial_number"])
    if not serial or not ip or role not in ("PRIMARY", "BACKUP") or not re.fullmatch(r"[a-f0-9]{64}", evidence):
        raise ValueError("需要完整的 AC 观测、FIT-AP 管理地址、AC 报告的物理 MAC 和序列号")

    with runtime.metadata_writer().open(runtime=runtime) as writer, ExitStack() as held:
        # The writer pins the four indexes and holds the exclusive native
        # collector guard. Recheck Current and retain the original Raw handles
        # within that same lease through confirmation of the Static write.
        site = _ReadOnlySite(writer.site.directory, writer.site.site_id, Event())
        held.callback(site.closed.set)
        root = writer.root
        target = preview_runtime_target(site, ac, endpoint)
        if (target.kind, target.role, target.address) != ("ac", role, address):
            raise BatchScopeChanged("所选 AC 管理地址已变更")
        current = read_fit_ap_resource_current(site, ac_id=ac, address_id=endpoint)
        if (current.get("status"), current.get("source_id"), current.get("generation_id"),
                current.get("observed_at_ns"), current.get("evidence")) != ("observed", source, generation, stamp, evidence):
            raise BatchScopeChanged("AC 当前快照已变更，请刷新后选择一条 AP")
        local = held.enter_context(runtime.hold_local_source(site))
        if (local.source_id, local.generation_id) != (source, generation):
            raise BatchScopeChanged("只能从当前主机原生 AC 采集登记 FIT-AP")
        item = _current_ac_history_item(site, current, role=role)
        if item is None or item.role != role:
            raise BatchScopeChanged("缺少本次 AC 采集原始证据")
        payload = _verified_native_current_ac_payload(site, root, held, current, item, role=role, address=address)
        verified_serial = _require_unique_h3c_identity(json.loads(payload), name, ip, mac, serial)
        arguments = {"ac_id": ac, "ip": ip, "mac": mac, "serial": verified_serial}
        reference = f"AC_FIT_AP_RESOURCES task={item.task_id} session={item.session_id} receipt={item.raw_receipt_sha256}"
        if replaces is not None:
            identity = json.dumps((replaces.mac, replaces.serial)).encode("ascii")
            proof = urlsafe_b64encode(sha256(identity).digest()).decode("ascii").rstrip("=")
            reference += f" replaces={replaces.device_id}/{replaces.address_id}/{proof}"
        registered = read_discovered_fit_ap_registration(site, **arguments,
                                                          expected_reference=reference if replaces else None,
                                                          expected_predecessor=predecessor, allow_legacy_replay=True)
        if registered is not None:
            return _registration_result("already_registered", registered)

        if predecessor is not None:
            replacement = read_fit_ap_discovery_replacement(site, **arguments, observed_at_ns=stamp,
                                                            retired_device_id=predecessor)
            if replaces is None:
                return {"status": "replacement_confirmation_required", "retired_device_id": encode_id(replacement.device_id),
                        "retired_address_id": encode_id(replacement.address_id), "retired_mac": replacement.mac,
                        "retired_serial_number": replacement.serial}
            if replaces != replacement:
                raise BatchScopeChanged("退役 FIT-AP 或管理地址已变更，请重新核对后确认")
        created = writer.mutate(
            lambda site, **options: register_discovered_fit_ap(site, **arguments, name=name, evidence_reference=reference,
                                                               observed_at_ns=stamp, replacement=replaces, **options),
            fit_ap_controller_history=True, fit_ap_mac_periods=True, device_metadata=True,
            fit_ap_discovery_replacement=replaces is not None,
        )

    with runtime.hold_site() as (site, _, __):
        registered = read_discovered_fit_ap_registration(site, **arguments, expected_reference=reference,
                                                          expected_predecessor=predecessor)
    if registered is None or registered[0] != created:
        raise BatchScopeChanged("FIT-AP 登记结果尚未确认，请刷新设备档案核对")
    return _registration_result("registered", registered)


def install_fit_ap_discovery_registration(app, *, runtime, active):
    @app.post("/api/v2/integer/catalog/ac-fit-ap-resources/register")
    def register(request: Request, response: Response, site_id: str, requested_launch_id: str,
                 payload: object = Body(...)):
        response.headers["Cache-Control"] = "no-store"
        headers = {"Cache-Control": "no-store"}
        if getattr(request.state, "desktop_session_authenticated", False) is not True:
            raise HTTPException(401, "desktop session required", headers=headers)
        if (not active() or (site_id, requested_launch_id) != (str(runtime.enrollment.site_id), runtime.launch_id)
                or sorted(key for key, _ in request.query_params.multi_items()) != ["requested_launch_id", "site_id"]):
            raise HTTPException(409, "AC FIT-AP 登记范围已变更", headers=headers)
        if type(payload) is not dict or set(payload) not in (
            _FIELDS, _FIELDS | _REPLACEMENT_PREVIEW_FIELDS, _FIELDS | _REPLACEMENT_FIELDS,
        ) or any(
            type(value) is not str or not value.strip() or len(value) > 255 for value in payload.values()
        ):
            raise HTTPException(422, "请选择本次 AC 原始观测中的一条完整 FIT-AP", headers=headers)
        try:
            result = _register(runtime, payload)
        except BatchScopeChanged as exc:
            raise HTTPException(409, str(exc), headers=headers) from exc
        except (PersistentCatalogWriteBlocked, OSError, sqlite3.DatabaseError) as exc:
            raise HTTPException(409, "无法确认登记，请刷新设备档案并核对最新采集证据", headers=headers) from exc
        except ValueError as exc:
            raise HTTPException(400, "AC 采集证据或 FIT-AP 身份无效，请重新核对", headers=headers) from exc
        return {"site_id": site_id, "launch_id": requested_launch_id, **result}
