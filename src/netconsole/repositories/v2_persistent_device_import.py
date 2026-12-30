"""Preview and atomically apply V2 native device imports."""

import csv
import json
import time
from contextlib import ExitStack, closing
from hashlib import sha256
from io import StringIO
from ipaddress import ip_address

from netconsole.core.v2_integer_identity import encode_id, require_id
from netconsole.repositories.v2_integer_foundation import (
    _DEVICE_ENGINEERING_REASON_DDL,
    _installation_identity_role_filter,
    _management_address,
    _name,
    _require_empty_address_evidence_layers,
    _require_unused_address_correction,
    _validate_managed_device_target,
)
from netconsole.repositories.v2_persistent_device_batch import (
    BatchScopeChanged,
    _id,
    _validate_destination,
)
from netconsole.repositories.v2_persistent_device_engineering import _DEFAULTS, _project, _record, _table_reason
from netconsole.repositories.v2_persistent_management_address import active_management_address_filter

_HEADER = ("名称", "类型", "主地址", "备用地址")
_V1_HEADER = _HEADER + ("设备ID", "原主用地址", "建设阶段", "当前工作状态", "投运状态")
_V1_REASON_HEADER = _V1_HEADER + ("当前工作状态说明", "投运状态说明")
_KIND = {
    "交换机": "switch", "AC": "ac", "无线控制器": "ac", "FIT-AP": "fit_ap",
    "MR": "mr", "其他": "other", "switch": "switch", "ac": "ac",
    "fit_ap": "fit_ap", "mr": "mr", "other": "other",
}
_MATCH_STRATEGIES = {"SITE_PRIMARY_IP", "DEVICE_NAME"}
_WRITE_MODES = {"CREATE_ONLY", "UPDATE_ONLY", "UPSERT"}
_CLEAR = "__CLEAR__"
_ADDRESS_FIELDS = (("PRIMARY", "primary_address"), ("BACKUP", "backup_address"))
_INSTALLATION_IDENTITY_CONFLICT = "相同名称、类型、组织及主地址已存在（包括退役）"
_BACKUP_INSTALLATION_IDENTITY_CONFLICT = "相同名称、类型、组织及仅备用地址的设备身份冲突（包括退役）"


class DeviceImportRejected(ValueError):
    def __init__(self, errors):
        super().__init__("device import preview or input invalid")
        self.errors = errors


def parse_import_scope(payload, *, commit=False):
    required = {"text", "destination", "preview_digest"} if commit else {"text", "destination"}
    allowed = required | {"match_strategy", "write_mode"}
    if type(payload) is not dict or not required <= set(payload) or set(payload) - allowed:
        raise ValueError("explicit table and destination required")
    text = payload["text"]
    destination = payload["destination"]
    digest = payload.get("preview_digest")
    match_strategy = str(payload.get("match_strategy", "SITE_PRIMARY_IP")).strip().upper()
    write_mode = str(payload.get("write_mode", "CREATE_ONLY")).strip().upper()
    if type(text) is not str or len(text.encode("utf-8")) > 65536:
        raise ValueError("device table exceeds 64 KiB")
    if match_strategy not in _MATCH_STRATEGIES or write_mode not in _WRITE_MODES:
        raise ValueError("unsupported device import match strategy or write mode")
    if destination is not None:
        if (type(destination) is not dict or set(destination) != {"org_id", "name", "kind", "parent_org_id"}
                or type(destination["name"]) is not str or not 1 <= len(destination["name"]) <= 255
                or destination["kind"] not in ("line", "station", "depot", "parking_yard", "other")):
            raise ValueError("exact destination organization required")
        destination = (_id(destination["org_id"]), destination["name"], destination["kind"],
                       _id(destination["parent_org_id"], True))
    if commit and (type(digest) is not str or len(digest) != 64
                   or any(char not in "0123456789abcdef" for char in digest)):
        raise ValueError("exact preview digest required")
    return text, destination, digest, match_strategy, write_mode


def _destination_path(db, org):
    path = []
    seen = set()
    while org is not None:
        if org in seen:
            raise BatchScopeChanged("destination organization hierarchy changed")
        seen.add(org)
        row = db.execute(
            "SELECT org_id,name,kind,parent_org_id FROM organizations WHERE org_id=?", (org,),
        ).fetchone()
        if row is None:
            raise BatchScopeChanged("destination organization hierarchy changed")
        path.append(row)
        org = row[3]
    return path


def _engineering_table_present(db):
    return db.execute(
        "SELECT 1 FROM sqlite_schema WHERE type='table' AND name='device_engineering_attributes'",
    ).fetchone() is not None


def _normalize_work_scope(value):
    aliases = {
        "included": "included", "excluded": "excluded", "参与当前调试": "included",
        "参与当前工作": "included", "暂不参与": "excluded", "暂不参与当前工作": "excluded",
    }
    result = aliases.get(value.strip().casefold())
    if result is None:
        raise ValueError("当前工作状态不受支持")
    return result


def _normalize_operation_status(value):
    aliases = {
        "in_service": "included", "在用": "included",
        "not_integrated": "excluded", "未并网": "excluded",
        "commissioning": "excluded", "调试中": "excluded",
        "suspended": "excluded", "暂停使用": "excluded",
        "retired": "excluded", "已退役": "excluded",
    }
    result = aliases.get(value.strip().casefold())
    if result is None:
        raise ValueError("旧投运状态不受支持")
    return result


def _engineering_values(source, existing=None):
    values = dict(_DEFAULTS)
    if existing:
        values.update(existing)
    phase = source.get("建设阶段", "").strip()
    if phase:
        aliases = {"一期": "phase_1", "二期": "phase_2", "三期": "phase_3", "其他": "other", "未指定": "unspecified"}
        normalized = aliases.get(phase.casefold(), phase.casefold())
        if normalized not in {"phase_1", "phase_2", "phase_3", "other", "unspecified"}:
            raise ValueError("建设阶段不受支持")
        values["project_phase"] = normalized
    scope = source.get("当前工作状态", "").strip()
    operation = source.get("投运状态", "").strip()
    if scope and operation:
        normalized_scope = _normalize_work_scope(scope)
        if normalized_scope != _normalize_operation_status(operation):
            raise ValueError("当前工作状态与投运状态冲突")
        values["work_scope_status"] = normalized_scope
    elif scope:
        values["work_scope_status"] = _normalize_work_scope(scope)
    elif operation:
        values["work_scope_status"] = _normalize_operation_status(operation)
    current_reason = source.get("当前工作状态说明", "").strip()
    legacy_reason = source.get("投运状态说明", "").strip()
    reason = current_reason or legacy_reason
    if reason:
        if reason == _CLEAR:
            values["work_scope_reason"] = None
        elif len(reason) > 2000 or "\0" in reason:
            raise ValueError("当前工作状态说明超出字段限制")
        else:
            values["work_scope_reason"] = reason
    return values


def _read_rows(text):
    reader = csv.reader(StringIO(text.lstrip("\ufeff")), delimiter="\t", strict=True)
    header = next(reader, None)
    if header not in (list(_HEADER), list(_V1_HEADER), list(_V1_REASON_HEADER)):
        return None, [], [{"line": 1, "message": "表头不受支持"}]
    mapped = []
    errors = []
    for cells in reader:
        line = reader.line_num
        if not cells or all(not cell.strip() for cell in cells):
            continue
        if len(cells) != len(header):
            errors.append({"line": line, "message": "列数与表头不一致"})
            continue
        if any(any(ord(char) < 32 or ord(char) == 127 for char in cell) for cell in cells):
            errors.append({"line": line, "message": "字段包含控制字符"})
            continue
        mapped.append((line, dict(zip(header, cells, strict=True))))
        if len(mapped) > 100:
            errors.append({"line": line, "message": "每批最多100条"})
            break
    if not mapped and not errors:
        errors.append({"line": 2, "message": "没有设备记录"})
    return header, mapped[:100], errors


def _find_target(db, source, match_strategy):
    match_id = source.get("设备ID", "").strip()
    if match_id:
        raise ValueError("V1 CSV 设备ID不属于V2整数身份域，必须清空后按当前主地址或唯一名称匹配")
    if match_strategy == "DEVICE_NAME":
        name = source.get("名称", "").strip()
        if not name:
            raise ValueError("按设备名称匹配时名称必填")
        matches = db.execute(
            "SELECT device_id,name,kind,org_id,retired FROM devices WHERE retired=0 AND name=? COLLATE NOCASE ORDER BY device_id",
            (name,),
        ).fetchall()
        if len(matches) > 1:
            raise ValueError("当前局点内设备名称匹配多条，无法安全更新")
        return (matches[0] if matches else None), f"设备名称 {name}"
    raw_address = source.get("原主用地址", "").strip() or source.get("主地址", "").strip()
    address = _management_address(raw_address)
    if address is None:
        raise ValueError("按主地址匹配时原主用地址或主地址必填")
    active = active_management_address_filter(db)
    if active and db.execute(
        """SELECT 1 FROM management_address_periods p JOIN management_addresses a USING(address_id)
           WHERE a.role='PRIMARY' AND a.address=? AND p.closed_at_ns IS NOT NULL LIMIT 1""",
        (address,),
    ).fetchone():
        raise ValueError("主地址存在已关闭的历史身份，请按设备名称核对后匹配")
    matches = db.execute(
        "SELECT d.device_id,d.name,d.kind,d.org_id,d.retired FROM devices d JOIN management_addresses a USING(device_id) "
        f"WHERE d.retired=0 AND a.role='PRIMARY' AND a.address=?{active} ORDER BY d.device_id", (address,),
    ).fetchall()
    if len(matches) > 1:
        raise ValueError("当前局点主地址匹配多条设备")
    basis = "原主用地址" if source.get("原主用地址", "").strip() else "当前主用地址"
    return (matches[0] if matches else None), f"{basis} {address}"


def _current_addresses(db, device_id):
    addresses = {role: [] for role, _ in _ADDRESS_FIELDS}
    active = active_management_address_filter(db)
    for role, address_id, address in db.execute(
        f"SELECT role,address_id,address FROM management_addresses a WHERE device_id=?{active} ORDER BY address_id",
        (device_id,),
    ):
        addresses[role].append((address_id, address))
    return addresses


def _prepare_row(db, line, source, org, match_strategy, write_mode, engineering_present):
    if source.get("设备ID", "").strip():
        raise ValueError("V1 CSV 设备ID不属于V2整数身份域，必须清空后按当前主地址或唯一名称匹配")
    target, match_basis = _find_target(db, source, match_strategy) if write_mode != "CREATE_ONLY" else (None, "")
    if target is not None and (target[3] != org or target[4]):
        raise ValueError("匹配设备不属于当前目标组织或已退役")
    if target is None and write_mode == "UPDATE_ONLY":
        raise ValueError(f"未匹配到设备：{match_basis}")
    current = _current_addresses(db, target[0]) if target is not None else {}
    current_addresses = {role: rows[0][1] for role, rows in current.items() if len(rows) == 1}
    preserved = {role: rows for role, rows in current.items() if len(rows) > 1}
    name_text = source.get("名称", "").strip()
    kind_text = source.get("类型", "").strip()
    if (target is not None and target[2] == "fit_ap") or (target is None and _KIND.get(kind_text) == "fit_ap"):
        raise ValueError("FIT-AP devices are managed through AC discovery and cannot be written by ordinary imports")
    primary_text = source.get("主地址", "").strip()
    backup_text = source.get("备用地址", "").strip()
    if target is None:
        name = _name(name_text)
        kind = _KIND.get(kind_text)
        if kind is None:
            raise ValueError("未知设备类型")
        primary = None if primary_text == _CLEAR else _management_address(primary_text)
        backup = None if backup_text == _CLEAR else _management_address(backup_text)
        if primary is None:
            raise ValueError("主管理地址必填")
    else:
        name = target[1] if not name_text else _name(name_text)
        kind = target[2] if not kind_text else _KIND.get(kind_text)
        if kind is None or kind != target[2]:
            raise ValueError("V2 设备类型是稳定身份字段，导入不能修改")
        addresses = {}
        for role, label, value in (("PRIMARY", "主地址", primary_text), ("BACKUP", "备用地址", backup_text)):
            requested = current_addresses.get(role) if not value else (
                None if value == _CLEAR else _management_address(value)
            )
            if role in preserved:
                if value and all(address != requested for _, address in preserved[role]):
                    raise ValueError(f"设备包含多条{label}，无法确定要改写或清空的地址")
                requested = None
            addresses[role] = requested
        primary, backup = addresses["PRIMARY"], addresses["BACKUP"]
    if primary is None and backup is None and not preserved:
        raise ValueError("主地址和备用地址不能同时为空")
    for address in (primary, backup):
        if address is not None:
            ip = ip_address(address)
            if ip.is_unspecified or ip.is_multicast or address == "255.255.255.255":
                raise ValueError("管理地址必须为可用单播地址")
    if target is None:
            try:
                _validate_managed_device_target(db, name, kind, org, primary, backup)
            except ValueError as exc:
                if str(exc) == "ordinary device identity already exists; reconcile before new allocation":
                    raise ValueError(_INSTALLATION_IDENTITY_CONFLICT) from exc
                raise
    elif name != target[1] or primary != current_addresses.get("PRIMARY"):
        # The ordinary editor reserves the full installation identity, including retired peers.
        primary_addresses = {address for _, address in preserved.get("PRIMARY", ())}
        if primary is not None:
            primary_addresses.add(primary)
        if primary_addresses and any(address in primary_addresses for address, in db.execute(
            "SELECT a.address FROM devices d JOIN management_addresses a USING(device_id) "
            "WHERE d.device_id<>? AND d.name=? AND d.kind=? AND d.org_id IS ? AND a.role='PRIMARY'",
            (target[0], name, kind, org),
        )):
            raise ValueError(_INSTALLATION_IDENTITY_CONFLICT)
    attributes = None
    expected_engineering_revision = None
    engineering_fields_present = []
    if any(source.get(field, "").strip() for field in ("建设阶段", "当前工作状态", "投运状态", "当前工作状态说明", "投运状态说明")):
        if not engineering_present:
            raise ValueError("当前 Static 库未发布工程资料表，不能导入工程字段")
        prior = None
        if target is not None:
            prior_row = db.execute(
                "SELECT project_phase,debugging_status,work_scope_status,updated_at_ns "
                "FROM device_engineering_attributes WHERE device_id=?",
                (target[0],),
            ).fetchone()
            if prior_row is not None:
                prior = dict(zip(_DEFAULTS, prior_row[:3], strict=True))
            reason_row = None
            if db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='device_engineering_reasons'").fetchone():
                reason_row = db.execute(
                    "SELECT work_scope_reason,updated_at_ns FROM device_engineering_reasons WHERE device_id=?",
                    (target[0],),
                ).fetchone()
                if reason_row is not None:
                    prior = {**(prior or {}), "work_scope_reason": reason_row[0] or None}
            # Imported values can conceal a change to the stored values they replace.
            expected_engineering_revision = (
                None if prior_row is None else prior_row[-1],
                None if reason_row is None else reason_row[-1],
            )
        attributes = _engineering_values(source, prior)
        engineering_fields_present = [
            key for key, source_field in (
                ("project_phase", "建设阶段"), ("work_scope_status", "当前工作状态"),
            ) if source.get(source_field, "").strip()
        ]
        if source.get("投运状态", "").strip() and "work_scope_status" not in engineering_fields_present:
            engineering_fields_present.append("work_scope_status")
    action = "CREATE" if target is None else "UPDATE"
    if target is not None and name == target[1] and primary == current_addresses.get("PRIMARY") and backup == current_addresses.get("BACKUP") and attributes is None:
        action = "UNCHANGED"
    plan = {
        "line": line, "action": action, "match_strategy": match_strategy, "match_basis": match_basis,
        "device_id": None if target is None else target[0], "name": name, "kind": kind,
        "org_id": org, "primary_address": primary, "backup_address": backup,
        "engineering_attributes": attributes,
        "engineering_fields_present": engineering_fields_present,
    }
    if target is not None:
        plan["_expected_name"] = target[1]
        plan["_expected_addresses"] = {role: rows[0] for role, rows in current.items() if len(rows) == 1}
    if expected_engineering_revision is not None:
        plan["_expected_engineering_revision"] = expected_engineering_revision
    if preserved:
        plan["_preserved_addresses"] = preserved
    changes = [
        (target[0], *current[role][0], role) for role, field in _ADDRESS_FIELDS
        if role in current_addresses and plan[field] != current_addresses[role]
    ]
    return plan, changes


def _new_backup_installation_addresses(db, row):
    preserved = row.get("_preserved_addresses", {})
    if row["primary_address"] is not None or "PRIMARY" in preserved:
        return set()

    expected = row["_expected_addresses"]
    removed_primary_id, _ = expected.get("PRIMARY", (None, None))
    # A closed PRIMARY still reserves the registered installation identity.
    if db.execute(
        "SELECT 1 FROM management_addresses WHERE device_id=? AND role='PRIMARY' AND address_id IS NOT ? LIMIT 1",
        (row["device_id"], removed_primary_id),
    ).fetchone():
        return set()

    if "BACKUP" in preserved:
        requested = {address for _, address in preserved["BACKUP"]}
        previous = requested
    else:
        requested = {row["backup_address"]}
        previous = {expected.get("BACKUP", (None, None))[1]}
    if removed_primary_id is None and row["name"] == row["_expected_name"]:
        return requested - previous
    return requested


def _backup_installation_conflicts(db, rows):
    proposed = {}
    conflicting_lines = set()
    for row in rows:
        line = row["line"]
        for address in _new_backup_installation_addresses(db, row):
            key = (row["name"], row["kind"], row["org_id"], address)
            earlier = proposed.setdefault(key, line)
            if earlier != line:
                conflicting_lines.update((earlier, line))
            if db.execute(
                "SELECT 1 FROM devices d JOIN management_addresses a USING(device_id) "
                "WHERE d.device_id<>? AND d.name=? AND d.kind=? AND d.org_id IS ? "
                f"AND a.address=? AND a.role='BACKUP' AND {_installation_identity_role_filter('a')} LIMIT 1",
                (row["device_id"], *key),
            ).fetchone():
                conflicting_lines.add(line)
    return [{"line": line, "message": _BACKUP_INSTALLATION_IDENTITY_CONFLICT} for line in sorted(conflicting_lines)]


def _preview(site, db, evidence, text, destination, match_strategy, write_mode):
    org = _validate_destination(db, destination)
    header, source_rows, errors = _read_rows(text)
    if header is None:
        return [], errors, None, False
    engineering_present = _engineering_table_present(db)
    rows = []
    address_changes = []
    create_keys = set()
    targeted = set()
    for line, source in source_rows:
        try:
            plan, changes = _prepare_row(db, line, source, org, match_strategy, write_mode, engineering_present)
            if plan["action"] == "CREATE":
                key = (plan["name"].casefold(), plan["kind"], plan["primary_address"])
                if key in create_keys:
                    raise ValueError("批内重复设备身份")
                create_keys.add(key)
            if plan["device_id"] is not None:
                if plan["device_id"] in targeted:
                    raise ValueError("批内多行匹配到同一设备")
                targeted.add(plan["device_id"])
            rows.append(plan)
            address_changes.extend(changes)
        except (TypeError, ValueError) as exc:
            message = str(exc)
            field = None
            if message == "expected a concrete IP address":
                try:
                    _management_address(source.get("主地址", "").strip())
                except ValueError:
                    field = "primary_address"
                else:
                    field = "backup_address"
                message = "管理地址必须为合法单个IP"
            elif message == "ordinary device creation requires usable management addresses" or message == "管理地址必须为可用单播地址":
                primary = source.get("主地址", "").strip()
                try:
                    parsed_primary = ip_address(primary)
                except ValueError:
                    parsed_primary = None
                field = "primary_address" if parsed_primary is not None and (parsed_primary.is_unspecified or parsed_primary.is_multicast or primary == "255.255.255.255") else "backup_address"
                message = "禁止未指定/组播/广播地址"
            error = {"line": line, "message": message}
            if field is not None:
                error["field"] = field
            errors.append(error)
    if errors:
        return rows, errors, None, False
    errors.extend(_backup_installation_conflicts(db, rows))
    final_primary = {}
    active = active_management_address_filter(db)
    for device_id, address in db.execute(
            "SELECT a.device_id,a.address FROM management_addresses a JOIN devices d USING(device_id) "
            f"WHERE a.role='PRIMARY' AND d.retired=0{active}",
    ):
        final_primary.setdefault(device_id, set()).add(address)
    assigned_primary = set()
    for row in rows:
        if "PRIMARY" in row.get("_preserved_addresses", {}):
            continue
        key = row["device_id"] if row["device_id"] is not None else f"line:{row['line']}"
        address = row["primary_address"]
        if address is None:
            final_primary.pop(key, None)
        else:
            if address not in final_primary.get(key, ()):
                assigned_primary.add(address)
            final_primary[key] = {address}
    conflicts = dict.fromkeys(assigned_primary, 0)
    for addresses in final_primary.values():
        for address in addresses.intersection(assigned_primary):
            conflicts[address] += 1
    for address in sorted(conflicts):
        if conflicts[address] > 1:
            errors.append({"line": 0, "message": f"变更后的主地址 {address} 与当前设备冲突"})
    if address_changes and not errors:
        try:
            _require_unused_address_correction(
                site, db, tuple((device_id, address_id) for device_id, address_id, _, _ in address_changes), evidence,
            )
        except ValueError as exc:
            errors.append({"line": 0, "message": str(exc)})
    if errors:
        return rows, errors, None, False
    receipt = {
        "rows": rows, "destination": destination,
        "destination_path": _destination_path(db, org),
        "match_strategy": match_strategy, "write_mode": write_mode,
    }
    digest = sha256(json.dumps(receipt, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode()).hexdigest()
    return rows, errors, digest, bool(address_changes)


def _public_row(row):
    public = {key: value for key, value in row.items() if not key.startswith("_")}
    if public["device_id"] is not None:
        public["device_id"] = encode_id(public["device_id"])
    return public


def preview_device_import(site, text, destination, match_strategy="SITE_PRIMARY_IP", write_mode="CREATE_ONLY"):
    with closing(site._open("static")) as db, ExitStack() as evidence:
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        rows, errors, digest, _ = _preview(site, db, evidence, text, destination, match_strategy, write_mode)
    return {"rows": [_public_row(row) for row in rows], "errors": errors, "preview_digest": digest}


def _write_engineering(db, device_id, attributes, enum_fields_present):
    prior = db.execute(
        "SELECT project_phase,debugging_status,work_scope_status,updated_at_ns "
        "FROM device_engineering_attributes WHERE device_id=?", (device_id,),
    ).fetchone()
    has_reason_table = _table_reason(db)
    prior_reason = db.execute(
        "SELECT work_scope_reason,updated_at_ns FROM device_engineering_reasons WHERE device_id=?", (device_id,),
    ).fetchone() if has_reason_table else None
    values = tuple(attributes[key] for key in _DEFAULTS)
    enums_changed = bool(enum_fields_present) and values != (
        tuple(_DEFAULTS.values()) if prior is None else prior[:3]
    )
    reason = attributes.get("work_scope_reason")
    reason_changed = reason != (None if prior_reason is None else prior_reason[0] or None)
    revisions = {record[-1] for record in (prior, prior_reason) if record is not None}
    if enums_changed or reason_changed:
        revision = require_id(max(time.time_ns(), max(revisions, default=0) + 1))
    elif len(revisions) > 1:
        # Earlier imports could leave unequal stamps for the same device.
        revision = max(revisions)
    else:
        return
    if prior is not None or enums_changed:
        db.execute(
            "INSERT INTO device_engineering_attributes(device_id,project_phase,debugging_status,work_scope_status,updated_at_ns) "
            "VALUES (?,?,?,?,?) ON CONFLICT(device_id) DO UPDATE SET project_phase=excluded.project_phase, "
            "debugging_status=excluded.debugging_status,work_scope_status=excluded.work_scope_status,updated_at_ns=excluded.updated_at_ns",
            (device_id, *values, revision),
        )
    if prior_reason is not None or reason is not None:
        if not has_reason_table:
            db.execute(_DEVICE_ENGINEERING_REASON_DDL)
        # Keep the revision on a cleared reason-only device for compare-and-swap.
        db.execute(
            "INSERT INTO device_engineering_reasons(device_id,work_scope_reason,updated_at_ns) VALUES (?,?,?) "
            "ON CONFLICT(device_id) DO UPDATE SET work_scope_reason=excluded.work_scope_reason, "
            "updated_at_ns=excluded.updated_at_ns",
            (device_id, reason or "", revision),
        )


def _write_device(db, row):
    if row["device_id"] is None:
        device_id = require_id(db.execute(
            "INSERT INTO devices(name,kind,org_id) VALUES (?,?,?)", (row["name"], row["kind"], row["org_id"]),
        ).lastrowid)
    else:
        device_id = row["device_id"]
        db.execute("UPDATE devices SET name=? WHERE device_id=?", (row["name"], device_id))
    active = active_management_address_filter(db)
    for role, key in _ADDRESS_FIELDS:
        if role in row.get("_preserved_addresses", {}):
            continue
        address = row[key]
        current = db.execute(
            f"SELECT address_id,address FROM management_addresses a WHERE device_id=? AND role=?{active}",
            (device_id, role),
        ).fetchone()
        if address is None:
            if current is not None:
                db.execute("DELETE FROM management_addresses WHERE address_id=?", (current[0],))
        elif current is None:
            db.execute("INSERT INTO management_addresses(device_id,role,address) VALUES (?,?,?)", (device_id, role, address))
        elif current[1] != address:
            db.execute("UPDATE management_addresses SET address=? WHERE address_id=?", (address, current[0]))
    attributes = row["engineering_attributes"]
    if attributes is not None:
        _write_engineering(db, device_id, attributes, row["engineering_fields_present"])
    return device_id


def create_device_import(site, text, destination, digest, match_strategy="SITE_PRIMARY_IP", write_mode="CREATE_ONLY",
                         *, allow_organization_period_schema=None):
    from netconsole.repositories.v2_persistent_device_organization_periods import record_device_organization_periods
    with closing(site._open("static", writable=True)) as db, ExitStack() as evidence, db:
        db.execute("BEGIN IMMEDIATE")
        rows, errors, actual, changes_addresses = _preview(site, db, evidence, text, destination, match_strategy, write_mode)
        if errors or digest != actual:
            raise DeviceImportRejected(errors or [{"line": 0, "message": "预览范围变化，请重新预览"}])
        results = [{**row, "device_id": _write_device(db, row)} for row in rows]
        if changes_addresses:
            try:
                _require_empty_address_evidence_layers(site.directory)
            except ValueError as exc:
                raise DeviceImportRejected([{"line": 0, "message": str(exc)}]) from exc
        created = tuple(result["device_id"] for row, result in zip(rows, results, strict=True) if row["device_id"] is None)
        periods_changed = record_device_organization_periods(
            site, db, device_ids=created, allow_schema=allow_organization_period_schema,
        )
        if not periods_changed:
            site._export_complete_static_snapshot(connection=db)
        return results


def readback_device_import(site, destination, results):
    with closing(site._open("static")) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        _validate_destination(db, destination)
        readback = []
        for expected in results:
            identity = expected["device_id"]
            device = db.execute("SELECT name,kind,org_id,retired FROM devices WHERE device_id=?", (identity,)).fetchone()
            if (device is None or device[0] != expected["name"] or device[1] != expected["kind"]
                    or device[2] != expected["org_id"] or device[3]):
                raise BatchScopeChanged("device import readback mismatch")
            addresses = _current_addresses(db, identity)
            preserved = expected.get("_preserved_addresses", {})
            for role, key in _ADDRESS_FIELDS:
                if role in preserved:
                    matches = addresses[role] == preserved[role]
                else:
                    literal = expected[key]
                    matches = [value for _, value in addresses[role]] == ([] if literal is None else [literal])
                if not matches:
                    raise BatchScopeChanged("device import address readback mismatch")
            attributes = expected["engineering_attributes"]
            if attributes is not None:
                try:
                    actual = _project(_record(db, identity))
                except ValueError as exc:
                    raise BatchScopeChanged("device import engineering readback mismatch") from exc
                if any(getattr(actual, key) != attributes.get(key) for key in (*_DEFAULTS, "work_scope_reason")):
                    raise BatchScopeChanged("device import engineering readback mismatch")
            readback.append(_public_row(expected))
    return readback
