"""Rebuild a current Online MR session from a legacy agent collection package.

The source ZIP is evidence only.  It is never modified, and the destination
must be a new isolated candidate under the canonical test root.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import sys
import uuid
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any


REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "src"))

from netconsole.services.online_mr.parsed_database_contract import inspect_parsed_database  # noqa: E402
from netconsole.services.rail_transit.online_mr_diagnosis_parser import OnlineMrDiagnosisParser  # noqa: E402


CANONICAL_TEST_ROOT = (REPO_ROOT.parent / "test-data" / "NetConsole").resolve()
_SAFE_PART = re.compile(r"[^0-9A-Za-z._\-\u4e00-\u9fff]+")


class MrArchiveMigrationError(RuntimeError):
    pass


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def safe_folder_name(value: object, fallback: str = "mr") -> str:
    cleaned = _SAFE_PART.sub("_", str(value or "").strip()).strip(" ._")
    return cleaned or fallback


def _member_name(info: zipfile.ZipInfo) -> PurePosixPath:
    name = str(info.filename or "")
    relative = PurePosixPath(name)
    if (
        not name
        or relative.is_absolute()
        or not relative.parts
        or any(part in {"", ".", ".."} for part in relative.parts)
        or (info.external_attr >> 16) & 0o170000 == 0o120000
    ):
        raise MrArchiveMigrationError(f"unsafe archive member: {name!r}")
    return relative


def inspect_archive(source_package: Path) -> dict[str, Any]:
    source_package = source_package.resolve(strict=True)
    if source_package.suffix.casefold() != ".zip":
        raise MrArchiveMigrationError("MR Archive source must be a .zip file")
    try:
        with zipfile.ZipFile(source_package) as archive:
            infos = [info for info in archive.infolist() if not info.is_dir()]
            if not infos:
                raise MrArchiveMigrationError("MR Archive is empty")
            names = [_member_name(info) for info in infos]
            roots = {name.parts[0] for name in names}
            if len(roots) != 1:
                raise MrArchiveMigrationError("MR Archive must contain one session root")
            root = next(iter(roots))
            required = {f"{root}/manifest.json", f"{root}/session_meta.json"}
            if not required.issubset({name.as_posix() for name in names}):
                raise MrArchiveMigrationError("MR Archive lacks manifest.json or session_meta.json")
            manifest = json.loads(archive.read(f"{root}/manifest.json"))
            session_meta = json.loads(archive.read(f"{root}/session_meta.json"))
    except (OSError, zipfile.BadZipFile, KeyError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise MrArchiveMigrationError(f"cannot inspect MR Archive: {exc}") from exc
    if not isinstance(manifest, dict) or not isinstance(session_meta, dict):
        raise MrArchiveMigrationError("MR Archive metadata must be JSON objects")
    if manifest.get("package_type") != "netconsole_agent_collect_package":
        raise MrArchiveMigrationError(f"unsupported package_type: {manifest.get('package_type')!r}")
    session_id = str(session_meta.get("session_id") or "").strip()
    if not session_id or Path(session_id).name != session_id or session_id in {".", ".."}:
        raise MrArchiveMigrationError("session_meta.session_id is not a safe session id")
    return {
        "source_package": str(source_package),
        "source_sha256": _sha256(source_package),
        "source_bytes": source_package.stat().st_size,
        "member_count": len(infos),
        "root": root,
        "manifest": manifest,
        "session_meta": session_meta,
    }


def _extract_session(archive: Path, root: str, destination: Path) -> int:
    written = 0
    destination.mkdir(parents=True, exist_ok=False)
    with zipfile.ZipFile(archive) as source:
        for info in source.infolist():
            if info.is_dir():
                continue
            relative = _member_name(info)
            if relative.parts[0] != root:
                raise MrArchiveMigrationError("archive root changed during extraction")
            target_relative = Path(*relative.parts[1:])
            if not target_relative.parts:
                continue
            target = destination / target_relative
            target.parent.mkdir(parents=True, exist_ok=True)
            with source.open(info) as input_handle, target.open("xb") as output_handle:
                shutil.copyfileobj(input_handle, output_handle, length=1024 * 1024)
            written += 1
    return written


def _normalize_session_meta(path: Path, *, site_id: str, safe_mr_name: str) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise MrArchiveMigrationError("session_meta.json must be an object")
    source_device_id = payload.get("device_id")
    try:
        payload["device_id"] = None if source_device_id in (None, "") else int(source_device_id)
    except (TypeError, ValueError):
        payload["device_id"] = None
        payload["source_device_id"] = str(source_device_id)
    payload["source_site"] = payload.get("site") or ""
    payload["site"] = site_id
    payload["safe_mr_name"] = safe_mr_name
    payload["data_integrity"] = "legacy_agent_package_rebuilt"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return payload


def migrate_archive(
    source_package: Path,
    destination: Path,
    *,
    site_id: str,
    source_site_meta: Path | None = None,
    enforce_test_root: bool = True,
) -> dict[str, Any]:
    source_package = Path(source_package).resolve(strict=True)
    destination = Path(destination).resolve()
    if enforce_test_root and not destination.is_relative_to(CANONICAL_TEST_ROOT):
        raise MrArchiveMigrationError(f"destination outside canonical test root: {destination}")
    if destination.exists():
        raise MrArchiveMigrationError(f"destination already exists; refusing overwrite: {destination}")
    if not site_id or Path(site_id).name != site_id or site_id in {".", ".."}:
        raise MrArchiveMigrationError("site_id is not safe")

    inspection = inspect_archive(source_package)
    meta = inspection["session_meta"]
    safe_mr_name = f"{safe_folder_name(meta.get('mr_name'))}__{safe_folder_name(meta.get('device_id'), 'unknown') }"
    session_id = str(meta["session_id"])
    destination_session = destination / "sites" / site_id / "files" / "rail_transit" / "online_mr" / safe_mr_name / "sessions" / session_id
    staging = destination.with_name(f".{destination.name}.staging-{uuid.uuid4().hex[:10]}")
    staging_session = staging / destination_session.relative_to(destination)
    try:
        staging.mkdir(parents=True, exist_ok=False)
        if source_site_meta is not None:
            source_site_meta = Path(source_site_meta).resolve(strict=True)
            site_meta_target = staging / "sites" / site_id / "site_meta.json"
            site_meta_target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source_site_meta, site_meta_target)
        extracted = _extract_session(source_package, inspection["root"], staging_session)
        _normalize_session_meta(
            staging_session / "session_meta.json",
            site_id=site_id,
            safe_mr_name=safe_mr_name,
        )
        parsed_summary = OnlineMrDiagnosisParser(staging_session).parse(force=True)
        contract = inspect_parsed_database(staging_session / "parsed" / "online_diagnosis.sqlite")
        if not contract.current:
            raise MrArchiveMigrationError(
                "rebuilt MR Archive database is not current: "
                + ", ".join(sorted(contract.missing_capabilities))
            )
        report = {
            "format": "netconsole-d226-mr-archive-migration-v1",
            "status": "PASS_PARTIAL",
            "site_id": site_id,
            "source": {
                "package": inspection["source_package"],
                "sha256": inspection["source_sha256"],
                "bytes": inspection["source_bytes"],
                "member_count": inspection["member_count"],
                "package_type": inspection["manifest"].get("package_type"),
                "task_type": inspection["manifest"].get("task_type"),
            },
            "target": {
                "session_root": str(destination_session),
                "safe_mr_name": safe_mr_name,
                "session_id": session_id,
                "extracted_member_count": extracted,
            },
            "parser": dict(parsed_summary.__dict__),
            "parsed_contract": {
                "schema_version": contract.schema_version,
                "parser_version": contract.parser_version,
                "current": contract.current,
                "tables": sorted(contract.tables),
                "missing_capabilities": sorted(contract.missing_capabilities),
            },
            "restoration_class": "C",
            "unrestored": [
                "package has no trusted device registry or site/organization relation; identity is retained as source metadata only",
                "package has no source raw registry; Raw offsets are retained in the rebuilt parsed database where parser supports them",
            ],
            "safety": {
                "source_modified": False,
                "source_wal_shm_modified": False,
                "production_modified": False,
                "d1211_accessed": False,
            },
        }
        (staging / "migrations").mkdir(parents=True, exist_ok=True)
        (staging / "migrations" / "mr-archive-report.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8"
        )
        staging.replace(destination)
        return report
    except Exception:
        if staging.exists():
            shutil.rmtree(staging)
        raise


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-package", type=Path, required=True)
    parser.add_argument("--source-site-meta", type=Path)
    parser.add_argument("--destination", type=Path, required=True)
    parser.add_argument("--site-id", required=True)
    return parser


def main() -> int:
    args = _parser().parse_args()
    try:
        report = migrate_archive(
            args.source_package,
            args.destination,
            site_id=args.site_id,
            source_site_meta=args.source_site_meta,
        )
    except (MrArchiveMigrationError, OSError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
