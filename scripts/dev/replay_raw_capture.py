"""Read-only local replay helper for a NetConsole raw-capture ZIP.

This tool never opens a network connection.  It only feeds captured command output
to the selected parser and prints the result for development comparison.
"""

from __future__ import annotations

import argparse
import json
import sys
import zipfile
from pathlib import Path

from netconsole.parsers.h3c.ac.fit_ap_optical_parser import parse_fit_ap_optical


def _read_capture(path: Path) -> tuple[dict[str, object], list[dict[str, object]]]:
    with zipfile.ZipFile(path) as archive:
        names = set(archive.namelist())
        if "manifest.json" not in names or "commands.jsonl" not in names:
            raise ValueError("回放包缺少 manifest.json 或 commands.jsonl")
        manifest = json.loads(archive.read("manifest.json"))
        commands = [json.loads(line) for line in archive.read("commands.jsonl").decode("utf-8").splitlines() if line.strip()]
    if not isinstance(manifest, dict) or not isinstance(commands, list):
        raise ValueError("回放包内容格式无效")
    return manifest, commands


def replay_fit_ap(path: Path) -> dict[str, object]:
    manifest, commands = _read_capture(path)
    output_by_command = {
        str(item.get("command") or ""): str(item.get("cleaned_output") or item.get("raw_output") or "")
        for item in commands
    }
    parsed = parse_fit_ap_optical(
        output_by_command.get("display lldp neighbor-information list", ""),
        output_by_command.get("display transceiver diagnosis interface", ""),
        "",
        "",
    )
    return {
        "capture_id": manifest.get("capture_id", ""),
        "status": manifest.get("status", ""),
        "capture_layer": manifest.get("capture_layer", ""),
        "command_count": len(commands),
        "parser": "h3c.fit_ap_optical",
        "parsed": parsed,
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
