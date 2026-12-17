"""Read-only local replay helper for a NetConsole raw-capture ZIP.

This tool never opens a network connection.  It only feeds captured command output
to the selected parser and prints the result for development comparison.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import zipfile
from pathlib import Path

from netconsole.parsers.h3c.ac.fit_ap_optical_parser import parse_fit_ap_optical

MAX_REPLAY_UNCOMPRESSED_BYTES = 256 * 1024 * 1024


def _read_capture(path: Path) -> tuple[dict[str, object], list[dict[str, object]]]:
    with zipfile.ZipFile(path) as archive:
        infos = archive.infolist()
        names = [info.filename for info in infos]
        if "manifest.json" not in names or "commands.jsonl" not in names:
            raise ValueError("回放包缺少 manifest.json 或 commands.jsonl")
        if len(names) != len(set(names)) or set(names) != {"manifest.json", "commands.jsonl"}:
            raise ValueError("回放包结构或 CRC 校验无效")
        if sum(info.file_size for info in infos) > MAX_REPLAY_UNCOMPRESSED_BYTES:
            raise ValueError("回放包超过未压缩大小限制")
        if archive.testzip() is not None:
            raise ValueError("回放包结构或 CRC 校验无效")
        manifest = json.loads(archive.read("manifest.json"))
        content = archive.read("commands.jsonl")
        commands = [json.loads(line) for line in content.decode("utf-8").splitlines() if line.strip()]
    if not isinstance(manifest, dict) or not isinstance(commands, list):
        raise ValueError("回放包内容格式无效")
    raw_schema_version = manifest.get("schema_version")
    if isinstance(raw_schema_version, bool) or not isinstance(raw_schema_version, int):
        raise ValueError("回放包 schema_version 必须是整数 0 或 1")
    schema_version = int(raw_schema_version)
    if schema_version not in {0, 1}:
        raise ValueError(f"不支持的回放包 schema_version: {schema_version}")
    legacy = schema_version == 0
    if not legacy:
        required = {"schema_version", "capture_id", "site_id", "session_id", "command_count", "content_sha256", "capture_layer", "parser"}
        missing = sorted(key for key in required if key not in manifest)
        if missing:
            raise ValueError(f"回放包缺少新格式字段: {', '.join(missing)}")
        if any(not manifest.get(key) for key in ("capture_id", "site_id", "session_id", "content_sha256", "capture_layer", "parser")):
            raise ValueError("回放包新格式必要字段不能为空")
    capture_id = str(manifest.get("capture_id") or "")
    if not capture_id:
        raise ValueError("回放包缺少 capture_id")
    expected_count = manifest.get("command_count")
    if not legacy and (isinstance(expected_count, bool) or not isinstance(expected_count, int) or expected_count < 0):
        raise ValueError("回放包 command_count 无效")
    if (not legacy and expected_count is None) or (expected_count is not None and int(expected_count) != len(commands)):
        raise ValueError("回放包 command_count 与内容不一致")
    expected_hash = str(manifest.get("content_sha256") or "")
    if not legacy and (not expected_hash or expected_hash != hashlib.sha256(content).hexdigest()):
        raise ValueError("回放包 commands.jsonl 摘要不匹配")
    sequences = [int(item.get("sequence")) for item in commands if isinstance(item, dict) and item.get("sequence") is not None]
    if not legacy and (len(sequences) != len(commands) or sequences != list(range(1, len(commands) + 1))):
        raise ValueError("回放包命令顺序或 sequence 无效")
    manifest_site = str(manifest.get("site_id") or "")
    manifest_session = str(manifest.get("session_id") or "")
    for item in commands:
        if not isinstance(item, dict):
            raise ValueError("回放包命令记录格式无效")
        if manifest_site and item.get("site_id") and str(item["site_id"]) != manifest_site:
            raise ValueError("回放包包含跨局点命令记录")
        if manifest_session and item.get("session_id") and str(item["session_id"]) != manifest_session:
            raise ValueError("回放包包含跨会话命令记录")
    return manifest, commands


def _target_key(item: dict[str, object]) -> tuple[str, str]:
    identity = item.get("ap_identity")
    if not isinstance(identity, dict):
        return ("legacy", "")
    for key in ("ap_uuid", "ap_mac"):
        value = str(identity.get(key) or "").strip().lower()
        if value:
            return (f"stable:{key}", value)
    return ("unresolved", "")


def _execution_key(item: dict[str, object], index: int) -> str:
    execution_id = str(item.get("execution_id") or "").strip()
    return execution_id or f"legacy-record-{index}"


def _record_time(item: dict[str, object], index: int) -> tuple[str, int]:
    return (str(item.get("ended_at") or item.get("started_at") or ""), index)


def _select_execution_records(records: list[dict[str, object]]) -> tuple[dict[str, str], bool]:
    by_command: dict[str, list[dict[str, object]]] = {}
    successful_commands: set[str] = set()
    for item in records:
        command = str(item.get("command") or "")
        if command:
            by_command.setdefault(command, []).append(item)
    selected: dict[str, str] = {}
    for command, candidates in by_command.items():
        successful = [item for item in candidates if bool(item.get("success")) and str(item.get("cleaned_output") or item.get("raw_output") or "")]
        chosen = successful[-1] if successful else candidates[-1]
        selected[command] = str(chosen.get("cleaned_output") or chosen.get("raw_output") or "")
        if successful:
            successful_commands.add(command)
    required = {"display lldp neighbor-information list", "display transceiver diagnosis interface"}
    complete = required.issubset(successful_commands) and all(selected[command] for command in required)
    return selected, complete


def replay_fit_ap(path: Path) -> dict[str, object]:
    manifest, commands = _read_capture(path)
    groups: dict[tuple[str, str], dict[str, list[dict[str, object]]]] = {}
    uuid_to_macs: dict[str, set[str]] = {}
    mac_to_uuids: dict[str, set[str]] = {}
    for index, item in enumerate(commands):
        target = _target_key(item)
        execution = _execution_key(item, index)
        groups.setdefault(target, {}).setdefault(execution, []).append(item)
        identity = item.get("ap_identity")
        if isinstance(identity, dict):
            ap_uuid = str(identity.get("ap_uuid") or "").strip().lower()
            ap_mac = str(identity.get("ap_mac") or "").strip().lower()
            if ap_uuid and ap_mac:
                uuid_to_macs.setdefault(ap_uuid, set()).add(ap_mac)
                mac_to_uuids.setdefault(ap_mac, set()).add(ap_uuid)
    if len(groups) > 1 and ("unresolved", "") in groups:
        raise ValueError("回放包存在多个目标但部分命令缺少 AP 稳定身份，拒绝猜测归属")
    if any(len(values) > 1 for values in uuid_to_macs.values()) or any(len(values) > 1 for values in mac_to_uuids.values()):
        raise ValueError("回放包存在冲突的 AP UUID/MAC 稳定身份，拒绝猜测归属")
    stable_kinds = {key[0] for key in groups if key[0].startswith("stable:")}
    if len(groups) > 1 and len(stable_kinds) > 1:
        raise ValueError("回放包同时使用无法互相证明的 UUID/MAC 身份，拒绝猜测归属")
    parsed_targets: list[dict[str, object]] = []
    for identity_key, executions in groups.items():
        identities = [
            item.get("ap_identity")
            for records in executions.values()
            for item in records
            if isinstance(item.get("ap_identity"), dict)
        ]
        identity_uuids = {str(item.get("ap_uuid") or "").strip().lower() for item in identities if item.get("ap_uuid")}
        identity_macs = {str(item.get("ap_mac") or "").strip().lower() for item in identities if item.get("ap_mac")}
        if len(identity_uuids) > 1 or len(identity_macs) > 1:
            raise ValueError("回放包单一目标包含冲突的稳定 AP 身份，拒绝猜测归属")
        execution_results: list[dict[str, object]] = []
        for execution_id, records in executions.items():
            output_by_command, complete = _select_execution_records(records)
            execution_results.append({
                "execution_id": execution_id,
                "complete": complete,
                "record_count": len(records),
                "records": records,
                "outputs": output_by_command,
                "latest": max((_record_time(item, index) for index, item in enumerate(records)), default=("", 0)),
            })
        complete = [item for item in execution_results if item["complete"]]
        chosen = max(complete or execution_results, key=lambda item: item["latest"])
        first_identity = next(
            (item.get("ap_identity") for records in executions.values() for item in records if isinstance(item.get("ap_identity"), dict)),
            {},
        )
        identity_values = {
            key: str(value)
            for key, value in first_identity.items()
            if key in {"ap_uuid", "ap_mac"} and value
        }
        target_records = [item for records in executions.values() for item in records]
        observed = sorted({
            json.dumps(item.get("ap_identity"), ensure_ascii=False, sort_keys=True)
            for item in target_records
            if isinstance(item.get("ap_identity"), dict)
        })
        stable_identity = identity_key[0].startswith("stable:")
        selected_complete = bool(chosen["complete"]) and stable_identity
        parsed_targets.append({
            "identity": identity_values,
            "identity_scope": "stable" if identity_key[0].startswith("stable:") else "unresolved",
            "observed_identities": [json.loads(item) for item in observed],
            "execution_ids": sorted(executions),
            "executions": execution_results,
            "selected_execution_id": chosen["execution_id"],
            "selected_execution_complete": selected_complete,
            "identity_resolution": "STABLE" if stable_identity else "UNRESOLVED",
            "parsed": parse_fit_ap_optical(
                chosen["outputs"].get("display lldp neighbor-information list", ""),
                chosen["outputs"].get("display transceiver diagnosis interface", ""),
                "",
                "",
            ) if selected_complete else {},
        })
    return {
        "capture_id": manifest.get("capture_id", ""),
        "status": manifest.get("status", ""),
        "capture_layer": manifest.get("capture_layer", ""),
        "integrity_verified": not (int(manifest.get("schema_version") or 0) == 0),
        "command_count": len(commands),
        "target_count": len(parsed_targets),
        "parser": "h3c.fit_ap_optical",
        "parsed": parsed_targets,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="NetConsole 本地原始采集回放（只读，不连接真实设备）")
    parser.add_argument("archive", type=Path)
    parser.add_argument("--parser", choices=("fit-ap-optical", "manifest"), default="fit-ap-optical")
    args = parser.parse_args(argv)
    try:
        if args.parser == "manifest":
            result = {"manifest": _read_capture(args.archive)[0]}
        else:
            result = replay_fit_ap(args.archive)
    except (OSError, ValueError, zipfile.BadZipFile, json.JSONDecodeError) as exc:
        print(f"回放失败：{exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
