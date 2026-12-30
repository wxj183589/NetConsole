"""Small V2 unattended export caller over the existing Tasks/History/Raw contract."""

from __future__ import annotations

import base64
import hashlib
import json
from contextlib import closing
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from ipaddress import ip_address
import re
from types import SimpleNamespace
from typing import Callable

from netconsole.application.rail_transit.v2_persistent_heartbeat import (
    _project as _project_heartbeat, _receipt as _heartbeat_receipt,
)
from netconsole.application.rail_transit.v2_persistent_syslog_history import _base_rows as _syslog_base_rows
from netconsole.application.rail_transit.v2_persistent_syslog_segment import PersistentSyslogSeal, _decode as _decode_syslog
from netconsole.core.v2_history_index_scope import HistoryIndexSelection, history_epoch_nanos
from netconsole.core.v2_integer_identity import encode_id, require_id
from netconsole.repositories.v2_persistent_collection_tasks import (
    read_completed_heartbeat_raw_binding, read_completed_syslog_raw_binding,
)
from netconsole.repositories.v2_persistent_heartbeat_facts import read_native_heartbeat_fact, read_stopped_copy_heartbeat_fact
from netconsole.repositories.v2_persistent_history_index import read_history_index
from netconsole.repositories.v2_persistent_syslog_facts import (
    _read_verified_syslog_facts, read_site_syslog_export_keys, read_syslog_export_segment_keys,
)
from netconsole.services.ground_unattended.integer_syslog_ingress import IntegerSyslogRawAdmission


_MAX_ROWS = 100
_MAX_BYTES = 16 * 1024 * 1024
_OPERATIONS = {"HEARTBEAT", "SYSLOG"}
_ENROLLED_OPERATIONS = _OPERATIONS | {"QUICK_PING", "PROBE_COMBINED", "MR_MESH_LINK", "AC_MESH_LINK", "FIT_AP_OPTICAL"}
_QUICK_PING_FIELDS = (
    "session_id", "probe_sequence", "site_id", "task_id", "source_id", "generation_id",
    "device_id", "address_id", "role", "received_at", "outcome", "rtt_ms",
    "receipt_sha256", "run_sha256", "launch_id",
)
_HEARTBEAT_FIELDS = (
    "run_id", "sequence", "site_id", "source_id", "generation_id", "device_id", "address_id",
    "role", "target", "received_at", "probe_sequence", "outcome", "rtt_ms", "timeout_ms", "receipt_sha256",
)
_SYSLOG_FIELDS = (
    "session_id", "raw_stream_id", "sequence", "run_id", "segment_id", "transport", "source_ip",
    "source_port", "received_ns", "raw_size", "raw_sha256", "receipt_sha256", "parser", "parse_state",
    "format", "priority", "message", "reported_time_text", "device_time_with_offset",
    "device_id", "address_id", "mapping_state",
)


def _receipt_id(value):
    if type(value) is not str or re.fullmatch(r"[1-9][0-9]{0,18}", value) is None:
        raise ValueError("invalid Syslog receipt integer scope")
    return require_id(int(value))


def _committed_facts(site, history, payload, receipt):
    """Independently compare actual persisted Facts to exact Raw projections.

    The caller already checked the committed receipt and Raw digest. Scope
    objects here are only inputs to the existing *pure parsers*, not native
    Host approvals; this read never allocates, publishes or remaps Facts.
    """
    if type(receipt) is not bytes or hashlib.sha256(receipt).hexdigest() != history.raw_receipt_sha256:
        raise ValueError("Raw receipt differs from committed History")
    metadata = json.loads(receipt)
    if type(metadata) is not dict:
        raise ValueError("invalid committed Raw receipt")
    scope = metadata.get("scope")
    if history.operation == "HEARTBEAT":
        if type(scope) is not list or len(scope) != 9 or metadata.get("kind") != "heartbeat-timed-output":
            raise ValueError("invalid Heartbeat receipt scope")
        for value in scope[:7]:
            require_id(value)
        run, sequence = scope[:2]
        if (tuple(scope[2:8]) != (site.site_id, history.source_id, history.generation_id,
                                  history.device_id, history.address_id, history.role)
                or history.raw_locator != f"heartbeat/run-{run}/{sequence}.raw"
                or scope[7] not in {"PRIMARY", "BACKUP"} or type(scope[8]) is not str):
            raise ValueError("Heartbeat receipt differs from its committed History identity")
        address = ip_address(scope[8])
        if str(address) != scope[8] or address.is_unspecified or address.is_multicast:
            raise ValueError("invalid Heartbeat receipt target")
        projection_scope = SimpleNamespace(scope=lambda: tuple(scope), target=scope[8])
        stamp, timeout = metadata.get("received_at"), metadata.get("timeout_ms")
        canonical, seal = _heartbeat_receipt(projection_scope, payload, stamp, timeout)
        if canonical != receipt:
            raise ValueError("Heartbeat receipt differs from the exact committed Raw projection")
        expected = _project_heartbeat(projection_scope, payload, stamp, timeout, seal)
        if expected is None:
            raise ValueError("Heartbeat Raw cannot produce a complete Fact")
        rows = read_native_heartbeat_fact(site, (run, sequence), expected)
        fields = _HEARTBEAT_FIELDS
    elif history.operation == "SYSLOG":
        if type(scope) is not list or len(scope) != 4 or metadata.get("kind") != "integer-syslog-raw-segment":
            raise ValueError("invalid Syslog receipt scope")
        identity = IntegerSyslogRawAdmission(*map(_receipt_id, scope))
        segment, first = map(_receipt_id, (metadata.get("segment"), metadata.get("first")))
        revision = metadata.get("revision")
        if (identity.site_id != site.site_id
                or history.raw_locator != f"syslog/run-{identity.run_id}-session-{identity.session_id}-stream-{identity.raw_stream_id}/{segment}.raw"
                or type(revision) is not str or re.fullmatch(r"[a-f0-9]{64}", revision) is None):
            raise ValueError("Syslog receipt differs from its committed History identity")
        records = metadata.get("records")
        if type(records) is not list:
            raise ValueError("invalid Syslog receipt records")
        seal = PersistentSyslogSeal(len(records), hashlib.sha256(payload).hexdigest(), history.raw_receipt_sha256)
        projection_scope = SimpleNamespace(scope=identity, settings_revision=revision, segment_id=segment, first_sequence=first)
        verified = _decode_syslog(projection_scope, seal, payload, receipt)
        rows = _read_verified_syslog_facts(site, _syslog_base_rows(projection_scope, seal, verified))
        fields = _SYSLOG_FIELDS
    else:
        raise ValueError("unsupported committed Facts scope")
    if len(rows) != history.fact_count:
        raise ValueError("committed Facts count differs from History")
    if not site.active():
        raise ValueError("persistent History lease ended during Facts verification")
    return tuple(dict(zip(fields, row, strict=True)) for row in rows)


def _utc_ns(value: str) -> int:
    try:
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("导出时间范围必须是带时区的 RFC3339 时间") from exc
    if stamp.tzinfo is None:
        raise ValueError("导出时间范围必须包含时区")
    stamp = stamp.astimezone(UTC)
    return (int(stamp.timestamp()) * 1_000_000_000) + stamp.microsecond * 1_000


def _received_millisecond_bound(ns: int) -> str:
    # Heartbeat Facts have millisecond timestamps. For both ends of a
    # half-open window, the first index key at or after the bound is exact.
    millis = (ns + 999_999) // 1_000_000
    try:
        stamp = datetime(1970, 1, 1, tzinfo=UTC) + timedelta(milliseconds=millis)
    except OverflowError as exc:
        raise ValueError("Heartbeat 接收时间超出可查询范围") from exc
    return stamp.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _stopped_copy_heartbeat_history(site, *, start, end, device_id, address_id, run_id, role):
    received_from, received_before = map(_received_millisecond_bound, (start, end))
    if received_from == received_before:
        return ()
    slots = []
    roles = (role,) if role is not None else ("PRIMARY", "BACKUP")
    for selected_role in roles:
        selection = HistoryIndexSelection(
            "HEARTBEAT", device_id, address_id, selected_role, received_from, received_before, run_id,
        )
        page, more = read_history_index(site, selection, limit=_MAX_ROWS - len(slots))
        slots.extend(page)
        if more or len(slots) == _MAX_ROWS:
            raise ValueError("导出范围超过单文件上限，请缩小时间范围")

    rows = []
    for slot in sorted(slots, key=lambda row: (row.received_utc, row.collection_id, row.sequence)):
        identity = dict(run_id=slot.collection_id, sequence=slot.sequence, source_id=slot.source_id,
                        generation_id=slot.generation_id, device_id=slot.device_id, address_id=slot.address_id, role=slot.role)
        fact = read_stopped_copy_heartbeat_fact(site, **identity, received_utc=slot.received_utc)
        rows.append(read_completed_heartbeat_raw_binding(site, **identity, receipt_sha256=fact[-1]))
    return rows


def _stopped_copy_syslog_history(site, *, start, end):
    cursor = None
    seen = set()
    pending = set()
    while True:
        page, more = read_site_syslog_export_keys(site, received_from_ns=start, received_before_ns=end, after=cursor,
                                                  require_collection_index=True)
        for key in page:
            _, session, stream, _, run, segment = key
            segment_key = (run, session, stream, segment)
            if segment_key not in seen:
                if len(seen) + 1 >= _MAX_ROWS:
                    raise ValueError("导出范围超过单文件上限，请缩小时间范围")
                identity = dict(run_id=run, session_id=session, raw_stream_id=stream, segment_id=segment)
                keys, digest = read_syslog_export_segment_keys(site, **identity)
                if any(not start <= row[0] < end for row in keys):
                    raise ValueError("所选时间范围截断 Syslog 原始封段，请扩大至完整封段范围")
                try:
                    history = read_completed_syslog_raw_binding(site, **identity, fact_count=len(keys), receipt_sha256=digest)
                except PermissionError as exc:
                    if not site.active():
                        raise
                    raise ValueError("副本中找不到与 Syslog 事实匹配的原生 Tasks/Raw 封段。回传封段需核验导入凭据。") from exc
                seen.add(segment_key)
                pending.update(keys)
                yield history
            if key not in pending:
                raise ValueError("副本 Syslog 接收时间索引与完整原始封段不一致")
            pending.remove(key)
        if not more:
            break
        cursor = page[-1][:4]
    if pending:
        raise ValueError("所选副本 Syslog 接收时间索引缺少封段事实")


def build_v2_unattended_history_export(
    site,
    *,
    operation: str,
    from_at: str,
    before_at: str,
    device_id: int | None,
    address_id: int | None,
    collection_id: int | None = None,
    read_history: Callable,
    read_task: Callable,
    read_raw: Callable,
    role: str | None = None,
    stopped_copy: bool = False,
) -> bytes:
    """Return one complete JSON file, or fail before returning any bytes.

    The supplied readers are the existing persistent V2 readers. Actual
    immutable Facts are read from History and compared with the projection
    of the validated Raw pair; metadata counts alone are not evidence.
    """
    if operation not in _OPERATIONS:
        raise ValueError("当前 V2 无人值守导出仅支持 Heartbeat 和 Syslog")
    if collection_id is not None:
        require_id(collection_id)
    copy_syslog = stopped_copy and operation == "SYSLOG"
    if copy_syslog:
        try:
            start, end = map(history_epoch_nanos, (from_at, before_at))
        except (ValueError, OverflowError) as exc:
            raise ValueError("请提供带时区的 ISO 时间") from exc
    else:
        start, end = _utc_ns(from_at), _utc_ns(before_at)
    if start is None or end is None or end <= start or end - start > 31 * 86_400 * 1_000_000_000:
        raise ValueError("导出时间范围必须为非空且不超过 31 天的半开区间")
    if collection_id is not None:
        require_id(collection_id)
    if operation == "SYSLOG" and (device_id is not None or address_id is not None or collection_id is not None):
        raise ValueError("Syslog V2 导出仅接受明确的整站范围，不接受设备、地址或运行筛选")
    if operation == "HEARTBEAT" and (device_id is None or address_id is None):
        raise ValueError("Heartbeat V2 导出必须指定整数设备和管理地址")
    if role is not None and (operation != "HEARTBEAT" or role not in {"PRIMARY", "BACKUP"}):
        raise ValueError("所选 Heartbeat 管理地址角色无效")

    copy_heartbeat = stopped_copy and operation == "HEARTBEAT"
    if copy_syslog:
        rows = _stopped_copy_syslog_history(site, start=start, end=end)
    elif copy_heartbeat:
        rows = _stopped_copy_heartbeat_history(
            site, start=start, end=end, device_id=device_id, address_id=address_id, run_id=collection_id, role=role,
        )
    else:
        history_scope = {
            "operation": operation,
            "device_id": device_id,
            "address_id": address_id,
            "after_observed_at_ns": start,
            "before_observed_at_ns": end,
            "limit": _MAX_ROWS,
        }
        if collection_id is not None:
            history_scope["collection_id"] = collection_id
        if role is not None:
            history_scope["role"] = role
        rows = read_history(site, **history_scope)
    if not copy_syslog and not rows:
        raise LookupError("所选接收时段没有已提交的 Heartbeat 事实" if copy_heartbeat else "所选范围没有已提交的 V2 History")
    if not copy_syslog and len(rows) == _MAX_ROWS:
        raise ValueError("导出范围超过单文件上限，请缩小时间范围")

    items = []
    total_bytes = 0
    for history in rows:
        if history.outcome != "OBSERVED" or type(history.fact_count) is not int or history.fact_count < 1:
            raise ValueError(f"任务 {history.task_id} 的 Facts 不完整，拒绝导出")
        task = read_task(site, history.task_id)
        if (task is None or (task.task_id, task.session_id, task.operation, task.completed_at_ns)
                != (history.task_id, history.session_id, history.operation, history.observed_at_ns)
                or task.state != "COMPLETED" or task.outcome != "OBSERVED" or task.fact_count != history.fact_count
                or task.raw_receipt_sha256 != history.raw_receipt_sha256):
            raise ValueError(f"任务 {history.task_id} 的 Tasks/Facts 状态不一致，拒绝导出")
        raw_history, payload, receipt = read_raw(site, history.task_id)
        if raw_history != history or not payload:
            raise ValueError(f"任务 {history.task_id} 的 Raw/History 对账失败，拒绝导出")
        try:
            facts = _committed_facts(site, history, payload, receipt)
        except (TypeError, ValueError, OverflowError, RecursionError) as exc:
            raise ValueError(f"任务 {history.task_id} 的实际 Facts 与 Raw/History 不一致，拒绝导出") from exc
        total_bytes += len(payload) + len(receipt) + len(json.dumps(facts, ensure_ascii=False).encode("utf-8"))
        if total_bytes > _MAX_BYTES:
            raise ValueError("原始证据和 Facts 超过单文件上限，请缩小时间范围")
        items.append({
            "history": asdict(history),
            "task": asdict(task),
            "facts": facts,
            "raw": {
                "sha256": hashlib.sha256(payload).hexdigest(),
                "size_bytes": len(payload),
                "payload_base64": base64.b64encode(payload).decode("ascii"),
                "receipt_base64": base64.b64encode(receipt).decode("ascii"),
            },
        })

    if not items:
        raise LookupError("所选接收时段没有已提交的 Syslog 事实")
    document = {
        "model": "netconsole-v2-unattended-history-export",
        "schema_version": 1,
        "evidence": "V2_TASKS_HISTORY_RAW_FACTS_RECONCILED",
        "site_id": str(site.site_id),
        "operation": operation,
        **({"role": role} if role is not None else {}),
        **({"collection_id": collection_id} if collection_id is not None else {}),
        "interval": {"from": from_at, "before": before_at, "end_inclusive": False},
        "items": items,
    }
    if stopped_copy:
        document["interval"]["time_basis"] = "RECEIVED_AT"
        document["coverage"] = "COMMITTED_FACTS_ONLY_RAW_ONLY_OR_MISSING_NOT_ENUMERATED"
    return json.dumps(document, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


_ENROLLED_MAX_ITEMS = 1024
_ENROLLED_MAX_FACTS = 16384
_ENROLLED_MAX_BYTES = 64 * 1024 * 1024
_ENROLLED_PAGE = 64


def iter_enrolled_export(spool):
    """Stream an already fully verified temporary file; close on completion/disconnect."""
    try:
        while chunk := spool.read(65536):
            yield chunk
    finally:
        spool.close()


def build_enrolled_unattended_history_export(runtime, *, operation, from_at, before_at, device_id=None, address_id=None, collection_id=None, targets=None, role=None):
    """Build an atomic-to-caller receipt-time export in a temporary disk spool.

    Only committed Facts in the exact half-open interval are enumerated. The
    user gets no attachment until the entire selected range is reconciled.
    Raw-only/missing records are not claimed as enumerated; a Syslog segment
    crossing the time boundary is refused rather than widening the selection.
    """
    from tempfile import TemporaryFile
    from contextlib import ExitStack
    from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission
    from netconsole.core.v2_history_index_scope import HistoryIndexSelection, history_utc_millis, history_epoch_millis
    from netconsole.repositories.v2_persistent_history_index import (
        MeshHistoryIndexSelection, read_history_index, read_mesh_history_index,
    )
    from netconsole.repositories.v2_persistent_management_address import (
        management_address_role_at, read_management_address_period, read_management_address_role_revision,
    )
    from netconsole.repositories.v2_persistent_collection_tasks import (
        CollectionHistoryItem, read_collection_history, read_collection_raw_evidence, read_collection_task,
    )
    from netconsole.application.rail_transit.v2_persistent_history_index import read_enrolled_heartbeat_fact
    from netconsole.application.rail_transit.v2_persistent_quick_ping_facts import read_enrolled_quick_ping_completion
    from netconsole.backend.v2_product_runtime_syslog_history import _runtime_run_evidence, read_enrolled_syslog_segment
    from netconsole.storage.v2_catalog_operator_receipt import _protected_profile

    if type(runtime) is not ProductRuntimeAdmission:
        raise PermissionError("exact enrolled runtime export required")
    if operation not in _ENROLLED_OPERATIONS:
        raise ValueError("当前 V2 无人值守导出不支持该 operation")
    if operation == "FIT_AP_OPTICAL" and collection_id is not None:
        raise ValueError("FIT-AP 光衰导出不接受运行或会话筛选")
    start_text, end_text = history_utc_millis(from_at), history_utc_millis(before_at)
    start, end = history_epoch_millis(start_text)*1_000_000, history_epoch_millis(end_text)*1_000_000
    if not 0 <= start < end <= (1<<63)-1 or end-start > 31*86_400*10**9:
        raise ValueError("导出时间范围必须为非空且不超过 31 天的半开区间")
    if collection_id is not None:
        require_id(collection_id)
    if operation == "SYSLOG" and (device_id is not None or address_id is not None or targets is not None or collection_id is not None):
        raise ValueError("Syslog V2 导出仅接受明确的整站范围，不接受设备、地址或运行筛选")
    combined = operation == "PROBE_COMBINED"
    probe_kinds = ("QUICK_PING", "HEARTBEAT") if combined else (operation,)
    if combined and targets is None:
        raise ValueError("联合探测导出必须明确选择管理地址")
    probe = operation in {"HEARTBEAT", "QUICK_PING", "PROBE_COMBINED"}
    if role is not None and ((not probe and operation != "FIT_AP_OPTICAL") or targets is not None or role not in ("PRIMARY", "BACKUP")):
        raise ValueError("V2 探测导出的所选管理地址角色无效")
    expected_roles = {}
    if targets is not None:
        if (not probe or device_id is not None or address_id is not None or collection_id is not None
                or type(targets) is not tuple or not 1 <= len(targets) <= 16
                or any(type(target) is not tuple or len(target) != 3 for target in targets)):
            raise ValueError("完整多目标导出要求 1 至 16 个明确设备、管理地址及角色，不允许混用单目标")
        for selected_device, selected_address, selected_role in targets:
            require_id(selected_device)
            require_id(selected_address)
            if selected_role not in ("PRIMARY", "BACKUP"):
                raise ValueError("V2 探测导出的所选管理地址角色无效")
            pair = (selected_device, selected_address)
            if pair in expected_roles:
                raise ValueError("完整多目标导出不允许重复设备地址")
            expected_roles[pair] = selected_role
        selections_requested = tuple(sorted(expected_roles))
    elif probe or operation in {"MR_MESH_LINK", "AC_MESH_LINK", "FIT_AP_OPTICAL"}:
        require_id(device_id)
        require_id(address_id)
        selections_requested = ((device_id, address_id),)
        if probe:
            if role is None:
                raise ValueError("V2 探测导出缺少所选管理地址角色")
            expected_roles[device_id, address_id] = role
        elif operation == "FIT_AP_OPTICAL":
            if role not in ("PRIMARY", "BACKUP"):
                raise ValueError("FIT-AP 光衰导出必须指定管理地址角色")
            expected_roles[device_id, address_id] = role
    else:
        selections_requested = ()
    if not runtime.collector_guard_drained:
        raise ValueError("当前局点采集或读取仍在进行，完整范围导出需停止采集并等待数据排空后重试")

    spool = TemporaryFile(mode="w+b")  # Never under the user's persistent DATA root.
    items = facts_count = 0
    target_counts={(kind,*pair):0 for kind in probe_kinds for pair in selections_requested}

    def write(fragment):
        if spool.tell()+len(fragment) > _ENROLLED_MAX_BYTES:
            raise ValueError("导出文件超出安全上限，请缩小时间范围")
        spool.write(fragment)

    def emit_item(item, row_count):
        nonlocal items, facts_count
        if items >= _ENROLLED_MAX_ITEMS or facts_count+row_count > _ENROLLED_MAX_FACTS:
            raise ValueError("导出记录超出安全上限，请缩小时间范围")
        if items:
            write(b",")
        write(json.dumps(item,ensure_ascii=False,sort_keys=True,separators=(",",":"),allow_nan=False).encode("utf-8"))
        items += 1
        facts_count += row_count

    def emit(site, bound, rows, payload, receipt, fields):
        task = read_collection_task(site, bound.task_id)
        if (bound.outcome != "OBSERVED" or task is None or task.state != "COMPLETED" or task.outcome != "OBSERVED"
                or task.completed_at_ns != bound.observed_at_ns or task.fact_count != len(rows)
                or task.raw_receipt_sha256 != bound.raw_receipt_sha256
                or bound.fact_count != len(rows) or hashlib.sha256(receipt).hexdigest() != bound.raw_receipt_sha256
                or not site.active()):
            raise ValueError("导出任务、回执与已提交 Facts 不一致")
        item = {
            "history":asdict(bound), "task":asdict(task),
            "facts":[dict(zip(fields,row,strict=True)) for row in rows],
            "raw":{"sha256":hashlib.sha256(payload).hexdigest(), "size_bytes":len(payload),
                   "payload_base64":base64.b64encode(payload).decode("ascii"),
                   "receipt_base64":base64.b64encode(receipt).decode("ascii")},
        }
        if bound.raw_locator.startswith("machine-transfer/"):
            item["origin"] = "MACHINE_RETURN"
            if operation=="SYSLOG": item["raw"]["encoding"]="MACHINE_RETURN_CONTAINER"
        emit_item(item, len(rows))

    def emit_mesh(site, root, bound, *, origin, verifier):
        task = read_collection_task(site, bound.task_id)
        if (bound.outcome != "OBSERVED" or bound.fact_count < 1 or task is None
                or (task.task_id, task.session_id, task.operation, task.state, task.outcome,
                    task.completed_at_ns, task.fact_count, task.raw_receipt_sha256)
                != (bound.task_id, bound.session_id, operation, "COMPLETED", "OBSERVED",
                    bound.observed_at_ns, bound.fact_count, bound.raw_receipt_sha256)
                or not site.active()):
            raise ValueError("Mesh-Link 导出任务、Facts 与 History 不一致")
        indexed, payload, receipt = read_collection_raw_evidence(site, bound.task_id)
        if indexed != bound:
            raise ValueError("Mesh-Link 导出 Raw/History 绑定不一致")
        if origin == "MACHINE_RETURN":
            command, verified_payload, verified_receipt = verifier(
                site, root, bound, bound.observed_at_ns, operation=operation, include_raw=True,
            )
        else:
            command, verified_payload, verified_receipt = verifier(site, root, bound, include_raw=True)
        if (verified_payload != payload or verified_receipt != receipt
                or len(command.get("observations", ())) != bound.fact_count):
            raise ValueError("Mesh-Link 导出事实明细与 Raw 不一致")
        emit_item({
            "history": asdict(bound), "task": asdict(task),
            "facts": command["observations"], "origin": origin,
            "raw": {"sha256": hashlib.sha256(payload).hexdigest(), "size_bytes": len(payload),
                    "payload_base64": base64.b64encode(payload).decode("ascii"),
                    "receipt_base64": base64.b64encode(receipt).decode("ascii")},
        }, bound.fact_count)

    def validate_probe_times(site, static, registration, selection, operation, task_id, session_id, stamps, *, native):
        current_role, revision, period = registration
        opened, closed = period or (None, None)

        def crosses_transition(start_ns, before_ns):
            if any(boundary is not None and start_ns < boundary < before_ns for boundary in (opened, closed)):
                return True
            return revision is not None and start_ns < revision and static.execute(
                """SELECT 1 FROM management_address_role_swaps
                   WHERE device_id=? AND changed_at_ns>? AND changed_at_ns<?
                     AND (primary_address_id=? OR backup_address_id=?) LIMIT 1""",
                (selection.device_id, start_ns, before_ns, selection.address_id, selection.address_id),
            ).fetchone() is not None

        bounds = None
        for stamp in stamps:
            start_ns = history_epoch_millis(stamp) * 1_000_000
            before_ns = start_ns + 1_000_000
            if crosses_transition(start_ns, before_ns):
                # Native admission precedes capture and terminal completion follows it.
                # A machine-return task is a mapped import, not the original admission.
                if bounds is None and native:
                    with closing(site._open("tasks")) as tasks:
                        bounds = tasks.execute(
                            """SELECT a.admitted_at_ns,a.completed_at_ns FROM collection_admissions a
                               JOIN tasks t USING(task_id) JOIN sessions s USING(session_id)
                               WHERE a.task_id=? AND a.session_id=? AND a.operation=? AND a.source_id=?
                                 AND a.generation_id=? AND a.device_id=? AND a.address_id=? AND a.role=?
                                 AND s.task_id=a.task_id AND s.source_id=a.source_id AND s.generation_id=a.generation_id
                                 AND t.state='COMPLETED' AND a.outcome='OBSERVED'""",
                            (task_id, session_id, operation, selection.source_id, selection.generation_id,
                             selection.device_id, selection.address_id, selection.role),
                        ).fetchone()
                if bounds is None or not all(type(stamp_ns) is int and stamp_ns > 0 for stamp_ns in bounds):
                    raise PermissionError("缺少原始任务时间证据，无法确定历史地址在变更毫秒内的状态")
                admitted, completed = bounds
                start_ns, before_ns = max(start_ns, admitted), min(before_ns, completed + 1)
                if start_ns >= before_ns or crosses_transition(start_ns, before_ns):
                    raise PermissionError("原始任务时间无法确定历史地址在变更毫秒内的状态")
            if (opened is not None and start_ns < opened) or (closed is not None and start_ns >= closed):
                raise PermissionError("历史事实的接收时间不在管理地址有效期内")
            historical_role = (
                management_address_role_at(static, selection.address_id, current_role, start_ns)
                if revision is not None and start_ns < revision else current_role
            )
            if historical_role != selection.role:
                raise PermissionError("历史地址角色与事实接收时的登记不一致")

    try:
        with runtime.hold_site(exclusive=True) as (site, root, _held), ExitStack() as indexes:
            header = {
                "model":"netconsole-v2-unattended-history-export","schema_version":1,
                "evidence":"V2_TASKS_HISTORY_RAW_FACTS_RECONCILED","authority":"NATIVE_ENROLLED_RUNTIME",
                "coverage":"COMMITTED_FACTS_ONLY_RAW_ONLY_OR_MISSING_NOT_ENUMERATED",
                "site_id":str(site.site_id),"operation":operation,
                "interval":{"from":start_text,"before":end_text,"end_inclusive":False,"time_basis":"RECEIVED_AT"},
                "device_id":device_id,"address_id":address_id,"collection_id":collection_id,
            }
            selections=[]
            if operation == "FIT_AP_OPTICAL":
                # Match local History even for retired APs. The current role guards
                # against a stale selection, not against a different captured role.
                with site.transaction_guard(), closing(site._open("static")) as db:
                    selected = db.execute(
                        """SELECT a.role FROM management_addresses a JOIN devices d USING(device_id)
                           WHERE d.device_id=? AND a.address_id=? AND d.kind='fit_ap' LIMIT 2""",
                        (device_id, address_id),
                    ).fetchall()
                if len(selected) != 1:
                    raise PermissionError("所选管理地址不属于当前局点的 FIT-AP")
                if selected[0][0] != role:
                    raise ValueError("所选管理地址角色已变化，请刷新回放范围后重试")
                header["interval"]["time_basis"] = "COMPLETED_AT"
            if probe:
                static = indexes.enter_context(closing(site._open("static")))
                static.execute("BEGIN")
                address_history = {}
                for selected_device,selected_address in selections_requested:
                    registration = static.execute(
                        """SELECT a.role FROM management_addresses a JOIN devices d USING(device_id)
                           WHERE d.device_id=? AND a.address_id=?""",
                        (selected_device, selected_address),
                    ).fetchone()
                    if registration is None:
                        raise PermissionError("设备和管理地址不属于当前局点")
                    selected_role = expected_roles[selected_device, selected_address]
                    current_role, = registration
                    revision = read_management_address_role_revision(static, selected_device, selected_address)
                    if current_role != selected_role and revision is None:
                        raise ValueError("所选管理地址角色已变化，请刷新回放范围后重试")
                    period = read_management_address_period(static, selected_address)
                    address_history[selected_device, selected_address] = (current_role, revision, period)
                    for kind in probe_kinds:
                        scope=HistoryIndexSelection(kind,selected_device,selected_address,selected_role,start_text,end_text,
                                                     collection_id)
                        other=HistoryIndexSelection(kind,selected_device,selected_address,"BACKUP" if selected_role=="PRIMARY" else "PRIMARY",start_text,end_text,collection_id)
                        if read_history_index(site,other,limit=1)[0]:
                            raise PermissionError("所选范围含有同一地址的不同历史角色，拒绝不完整导出")
                        selections.append(scope)
                if targets is not None:
                    header["targets"]=[{"device_id":scope.device_id,"address_id":scope.address_id,"role":scope.role,
                                     **({"collection_id":scope.collection_id} if scope.collection_id is not None else {})}
                                       for scope in selections if scope.kind == probe_kinds[0]]
                if combined:
                    header["operations"]=list(probe_kinds)
                    header["coverage_scope"]="EXPLICIT_PROBE_TARGETS_ONLY"
                    header["ordering"]="FIRST_VERIFIED_OBSERVATION_RECEIVED_AT; COMPLETE_QUICK_PING_RUN_GROUPED"
            write(json.dumps(header,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode("utf-8")[:-1]+b',"items":[')
            if operation == "FIT_AP_OPTICAL":
                from netconsole.application.rail_transit.v2_persistent_fit_ap_optical import read_native_fit_ap_optical_history
                from netconsole.repositories.v2_persistent_collection_tasks import read_collection_raw_evidence

                cursor = None
                while True:
                    page = read_native_fit_ap_optical_history(
                        site, root, fit_ap_id=device_id, address_id=address_id, role=role,
                        from_ns=start, before_ns=end,
                        **({"cursor_ns": cursor[0], "cursor_task": cursor[1]} if cursor else {}),
                        limit=8,
                    )
                    for projected in page["items"]:
                        task_id = require_id(int(projected["task_id"]))
                        bound, payload, receipt = read_collection_raw_evidence(site, task_id)
                        task = read_collection_task(site, task_id)
                        if (
                            task is None
                            or bound.operation != "FIT_AP_OPTICAL"
                            or bound.device_id != device_id or bound.address_id != address_id
                            or bound.role != projected["role"] or bound.outcome != "OBSERVED"
                            or bound.task_id != task_id or str(bound.observed_at_ns) != projected["completed_at_ns"]
                            or encode_id(bound.source_id) != projected["source_id"]
                            or encode_id(bound.generation_id) != projected["generation_id"]
                            or bound.raw_receipt_sha256 != projected["raw_receipt_sha256"]
                            or bound.fact_count != len(projected["observations"])
                            or task.state != "COMPLETED" or task.outcome != "OBSERVED"
                            or task.completed_at_ns != bound.observed_at_ns
                            or task.fact_count != bound.fact_count
                        ):
                            raise ValueError("FIT-AP 光衰导出 Tasks/History/Raw 身份不一致")
                        emit_item({
                            "history": asdict(bound), "task": asdict(task),
                            "facts": projected["observations"], "origin": "NATIVE_CAPTURE",
                            "raw": {
                                "sha256": hashlib.sha256(payload).hexdigest(), "size_bytes": len(payload),
                                "payload_base64": base64.b64encode(payload).decode("ascii"),
                                "receipt_base64": base64.b64encode(receipt).decode("ascii"),
                            },
                        }, bound.fact_count)
                    marker = page.get("next_cursor")
                    if marker is None:
                        break
                    cursor = (require_id(int(marker["observed_at_ns"])), require_id(int(marker["task_id"])))
            elif operation in {"HEARTBEAT", "QUICK_PING", "PROBE_COMBINED"}:
                from heapq import merge
                def pages(scope):
                    cursor=None
                    while True:
                        page,more=read_history_index(site,scope,after=cursor,limit=_ENROLLED_PAGE)
                        yield from ((scope.kind,row) for row in page)
                        if not more: break
                        cursor=page[-1].cursor()
                seen=set()
                pending=set()
                for kind,row in merge(*(pages(scope) for scope in selections),
                        key=lambda entry:(entry[1].received_utc,entry[0],entry[1].collection_id,entry[1].sequence,entry[1].device_id,entry[1].address_id)):
                    device_id,address_id,role=row.device_id,row.address_id,row.role
                    registration = address_history[device_id, address_id]
                    if kind == "QUICK_PING":
                        key = (row.task_id,row.collection_id,row.capture_launch_id)
                        observation = (*key,row.sequence,row.source_id,row.generation_id,row.device_id,row.address_id,row.role,row.received_at)
                        if key not in seen:
                            with ExitStack() as pairs:
                                verified,origin = read_enrolled_quick_ping_completion(
                                    site,root,pairs,task_id=row.task_id,session_id=row.collection_id,
                                    capture_launch_id=row.capture_launch_id,include_raw=True,include_origin=True,
                                )
                                target,probes,address,rows,proof,originals=verified
                                if (target.site_id,target.device_id,target.address_id,target.role) != (
                                        site.site_id,device_id,address_id,role):
                                    raise PermissionError("Quick Ping 历史身份与当前选定设备地址不一致")
                                if any(not start_text <= history_utc_millis(stamp) < end_text
                                       for _,stamp,_,_ in originals):
                                    raise ValueError("所选时间范围截断 Quick Ping 原始完整运行，请扩大时间范围")
                                if any(not start_text <= history_utc_millis(fact[9]) < end_text for fact in rows):
                                    raise ValueError("所选时间范围截断 Quick Ping 完整三探针")
                                validate_probe_times(
                                    site, static, registration, row, kind, row.task_id, row.collection_id,
                                    (fact[9] for fact in rows), native=origin == "NATIVE_CAPTURE",
                                )
                                emit_item({
                                    "task":{"task_id":row.task_id,"session_id":row.collection_id,
                                            "state":"COMPLETED","operation":"QUICK_PING",
                                            "source_id":target.source_id,"generation_id":target.generation_id,
                                            "capture_launch_id":row.capture_launch_id},
                                    "target":{**asdict(target),"approved_address":address},
                                    "facts":[dict(zip(_QUICK_PING_FIELDS,fact,strict=True)) for fact in rows],
                                    "origin":origin,
                                    "completion_proof":{"sha256":hashlib.sha256(proof).hexdigest(),
                                                        "payload_base64":base64.b64encode(proof).decode("ascii")},
                                    "raw":[{"sequence":seq,"received_at":stamp,
                                            "sha256":hashlib.sha256(raw).hexdigest(),"size_bytes":len(raw),
                                            "payload_base64":base64.b64encode(raw).decode("ascii"),
                                            "receipt_base64":base64.b64encode(receipt).decode("ascii")}
                                           for seq,stamp,raw,receipt in originals],
                                },len(probes))
                                target_counts[(kind,device_id,address_id)]+=len(probes)
                                pending.update((*key,fact[1],fact[4],fact[5],fact[6],fact[7],fact[8],fact[9]) for fact in rows)
                            seen.add(key)
                        if observation not in pending:
                            raise ValueError("Quick Ping 已提交索引与原始完成证明不一致")
                        pending.remove(observation)
                        continue
                    with ExitStack() as pair:
                        fact,bound,payload,receipt = read_enrolled_heartbeat_fact(
                            site,root,pair,run_id=row.collection_id,sequence=row.sequence,
                            source_id=row.source_id,generation_id=row.generation_id,device_id=device_id,
                            address_id=address_id,role=role,received_utc=row.received_utc,include_raw=True,
                        )
                        if fact[9] != row.received_at:
                            raise ValueError("Heartbeat 原始接收时间与选定索引不一致")
                        validate_probe_times(
                            site, static, registration, row, kind, bound.task_id, bound.session_id,
                            (row.received_utc,), native=not bound.raw_locator.startswith("machine-transfer/"),
                        )
                        emit(site,bound,(fact,),payload,receipt,_HEARTBEAT_FIELDS)
                        target_counts[(kind,device_id,address_id)]+=1
                if pending:
                    raise ValueError("Quick Ping 三探针未全部出现在所选已提交范围")
            elif operation in {"MR_MESH_LINK", "AC_MESH_LINK"}:
                from netconsole.backend.v2_product_runtime_mr_history import _verified_command, verified_peer_command

                # Discover source generations through the existing collection
                # History owner, then enumerate only through the formal Mesh
                # History index. No source or backup address is inferred.
                candidates = []
                history_cursor = None
                while True:
                    page = read_collection_history(
                        site, operation=operation, device_id=device_id, address_id=address_id,
                        after_observed_at_ns=start if history_cursor is None else history_cursor[0],
                        before_observed_at_ns=end, limit=_ENROLLED_PAGE,
                        after_task_id=None if history_cursor is None else history_cursor[1],
                        collection_id=collection_id,
                    )
                    candidates.extend(page)
                    if len(page) < _ENROLLED_PAGE:
                        break
                    history_cursor = (page[-1].observed_at_ns, page[-1].task_id)
                if not candidates:
                    raise LookupError("所选范围没有已提交 Mesh-Link History")
                if any(item.outcome != "OBSERVED" or item.source_id is None or item.generation_id is None
                       or item.role not in {"PRIMARY", "BACKUP"} for item in candidates):
                    raise ValueError("Mesh-Link 已提交 History 不完整，拒绝导出")
                roles = {item.role for item in candidates}
                if len(roles) != 1:
                    raise PermissionError("Mesh-Link 历史地址角色不一致，拒绝混合导出")
                scopes = tuple(sorted({
                    MeshHistoryIndexSelection(
                        operation, device_id, address_id, item.role, item.source_id, item.generation_id,
                        start, end,
                    ) for item in candidates
                }, key=lambda scope: (scope.source_id, scope.generation_id)))
                expected = {item.task_id for item in candidates}
                seen = set()
                for scope in scopes:
                    mesh_cursor = None
                    while True:
                        page, more = read_mesh_history_index(site, scope, after=mesh_cursor, limit=_ENROLLED_PAGE)
                        for indexed in page:
                            bound = CollectionHistoryItem(
                                indexed.task_id, indexed.session_id, indexed.site_id, indexed.operation,
                                indexed.source_id, indexed.generation_id, indexed.device_id, indexed.address_id,
                                indexed.role, indexed.received_ns, "OBSERVED", indexed.fact_count,
                                indexed.raw_receipt_sha256, indexed.raw_file_id, indexed.receipt_file_id,
                                indexed.raw_locator,
                            )
                            if bound.task_id in seen:
                                raise ValueError("Mesh-Link History 索引重复引用任务")
                            peer = bound.raw_locator.startswith("machine-transfer/")
                            verifier = verified_peer_command if peer else _verified_command
                            emit_mesh(site, root, bound, origin="MACHINE_RETURN" if peer else "NATIVE_CAPTURE",
                                      verifier=verifier)
                            seen.add(bound.task_id)
                            target_counts[(operation, device_id, address_id)] += bound.fact_count
                        if not more:
                            break
                        mesh_cursor = page[-1].cursor()
                if seen != expected:
                    raise ValueError("Mesh-Link History 索引与已提交 Tasks 范围不一致")
            else:
                location = runtime._selection.location
                with _protected_profile(location.directory) as control:
                    if (control.volume_id,control.file_id) != (location.volume_id,location.file_id):
                        raise PermissionError("Syslog 原始停止证明位置已改变")
                    cursor = None
                    seen = set()
                    pending = set()
                    while True:
                        page, more = read_site_syslog_export_keys(
                            site,received_from_ns=start,received_before_ns=end,after=cursor,limit=_ENROLLED_PAGE,
                            require_collection_index=True,
                        )
                        for key in page:
                            received, session, stream, sequence, run, segment = key
                            segment_key = (run,session,stream,segment)
                            if segment_key not in seen:
                                # Keep only one native proof and Raw segment in memory.
                                with ExitStack() as proofs:
                                    from netconsole.application.rail_transit.v2_machine_transfer import read_imported_syslog_segment
                                    imported=read_imported_syslog_segment(site,root,proofs,run_id=run,session_id=session,stream_id=stream,segment_id=segment)
                                    if imported is not None:
                                        bound,rows,payload,receipt=imported
                                    else:
                                        evidence,closed = _runtime_run_evidence(runtime,control,proofs,site,run,session,stream)
                                        bound,rows,payload,receipt = read_enrolled_syslog_segment(
                                            runtime,site,root,evidence,closed,run,session,stream,segment,
                                        )
                                    if any(not start <= fact[8] < end for fact in rows):
                                        raise ValueError("所选时间范围截断 Syslog 原始封段，请扩大至完整封段范围")
                                    emit(site,bound,rows,payload,receipt,_SYSLOG_FIELDS)
                                    pending.update((fact[8],fact[0],fact[1],fact[2],fact[3],fact[4]) for fact in rows)
                                seen.add(segment_key)
                            if key not in pending:
                                raise ValueError("Syslog 已提交索引与完整原始封段不一致")
                            pending.remove(key)
                        if not more:
                            break
                        cursor = page[-1][:4]
                    if pending:
                        raise ValueError("Syslog 完整封段事实未全部出现在所选已提交范围")
            if not items:
                raise LookupError("所选范围没有已提交 V2 History")
            if not site.active():
                raise PermissionError("导出期间局点租约已结束")
            summary={"items":items,"facts":facts_count,"complete_committed_range":True}
            if targets is not None:
                summary["targets"]=[{"device_id":device,"address_id":address,"facts":count,
                                     **({"operation":kind} if combined else {})}
                                    for (kind,device,address),count in target_counts.items()]
            write(b'],"summary":'+json.dumps(summary,
                                             separators=(",",":")).encode("ascii")+b"}")
        # hold_site revalidates the native enrollment on exit. A failed
        # verification destroys the spool before opening the HTTP attachment.
        spool.flush()
        spool.seek(0)
        return spool
    except BaseException:
        spool.close()
        raise
