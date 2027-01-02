"""Run with the frozen b8ae8de9 package on PYTHONPATH; synthetic file-only check."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import tempfile
from dataclasses import asdict
from pathlib import Path
from uuid import UUID
from zipfile import ZIP_STORED, ZipFile, ZipInfo

def wire(value: dict) -> bytes:
    return json.dumps(value, ensure_ascii=True, separators=(",", ":"), sort_keys=True).encode("ascii")


def sha(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def require_rejection(label, action, reason=None):
    try:
        action()
    except ValueError as exc:
        if reason is not None and reason not in str(exc):
            raise AssertionError(f"{label}: reached an unrelated rejection") from exc
        print(f"REJECT {label}: {type(exc).__name__}")
    else:
        raise AssertionError(f"{label}: Unexpectedly accepted incompatible evidence")


def main(root: Path):
    from netconsole.services.ground_unattended import (
        collection_bundle as frozen,
        collection_heartbeat_bundle as heartbeat,
        collection_legacy_profile as legacy,
        collection_multi_bundle_verify as registry,
    )
    from netconsole.services.ground_unattended.collection_bundle_codec import SYNTHETIC_SITE
    from netconsole.services.ground_unattended.collection_raw_sink import RawCollectionRecord

    site, source, session, generation = (str(UUID(int=index)) for index in range(1, 5))
    process_output = b"synthetic child diagnostic:\xff\r\n"
    # Representative field shape, not a declared portable format or V2 writer.
    metadata = {
        "version": 1, "sequence": 1,
        "stream": {"site_id": site, "source_id": source, "session_id": session, "generation_id": generation},
        "selector": "fping_combined_output", "attempt": 1, "host_received_ns": 171,
        "format": "process_output_bytes", "role": "PRIMARY",
        "raw": {"site_id": site, "sha256": sha(process_output), "byte_length": len(process_output)},
    }
    row = wire({"receipt": metadata, "bytes_b64": base64.b64encode(process_output).decode("ascii")}) + b"\n"
    shown_type = {"schema_version": 2, "profile": "assessment-fixture-not-a-bundle",
                  "stream": metadata["stream"], "record_count": 1, "file_length": len(row), "sha256": sha(row)}
    diagnostic = root / "incompatible-fixture.zip"
    with ZipFile(diagnostic, "x", compression=ZIP_STORED, allowZip64=False) as archive:
        archive.writestr(ZipInfo("records.jsonl"), row)
        archive.writestr(ZipInfo("manifest.json"), wire(shown_type))

    with diagnostic.open("rb") as input_file:
        start = frozen._inspect_eocd(input_file)
        with ZipFile(input_file) as archive:
            frozen._inspect_members(input_file, archive, start)
    print("PASS frozen ZIP structure checks (this does not validate a profile)")
    require_rejection("Ground Ping public verifier", lambda: frozen.verify_bundle(
        diagnostic, expected_site_id=site,
    ), "unexpected manifest fields")
    require_rejection("Heartbeat public verifier", lambda: heartbeat.verify_heartbeat_bundle(
        diagnostic, expected_site_id=site, expected_archive_sha256=sha(diagnostic.read_bytes()),
    ), "unexpected heartbeat Bundle manifest fields")
    require_rejection("public typed registry", lambda: registry.verify_bundle(
        registry.BundleInput("PROCESS_OUTPUT_BYTES", diagnostic, session, sha(diagnostic.read_bytes())),
        incoming_root=root, max_archive_bytes=8192,
    ), "invalid catalog entry")
    # A structurally correct v1 Manifest alone cannot authorize V2 records.
    wrapped = root / "v1-envelope-with-v2-row.zip"
    old_manifest = frozen.BundleManifest(
        1, SYNTHETIC_SITE, session, UUID(generation).hex, "COMPLETED", 1, 0, len(row), sha(row),
    )
    with ZipFile(wrapped, "x", compression=ZIP_STORED, allowZip64=False) as archive:
        archive.writestr(ZipInfo("records.jsonl"), row)
        archive.writestr(ZipInfo("manifest.json"), wire(asdict(old_manifest)))
    require_rejection("v1 envelope with non-v1 record", lambda: frozen.verify_bundle(
        wrapped, expected_site_id=SYNTHETIC_SITE, expected_collection_id=session,
    ))
    require_rejection("Ground Ping record encoder with process output", lambda: frozen.encode_record(
        RawCollectionRecord(
            site_id=site, collection_id=session, stream_id=UUID(generation).hex + ":probe",
            sequence=1, status="SUCCESS", raw_payload=process_output,
            protocol="fping-stdout", payload_encoding="process_output_bytes",
        ),
    ))
    for profile in ("quick_ping", "syslog"):
        require_rejection(f"legacy {profile} source-line validator", lambda profile=profile: legacy.parse_legacy_line(
            profile, site, process_output,
        ))

if __name__ == "__main__":
    from netconsole.core.runtime_environment import test_data_root_base

    os.environ["NETCONSOLE_RUNTIME_MODE"] = "test"
    os.environ["NETCONSOLE_ALLOW_PRODUCTION_WRITE"] = "0"
    os.environ.pop("NETCONSOLE_PROJECT_ROOT", None)
    os.environ.pop("NETCONSOLE_RUNTIME_ROOT", None)
    base = test_data_root_base()
    if not base.is_dir():
        raise ValueError("frozen canonical test-data/NetConsole directory required")
    with tempfile.TemporaryDirectory(prefix="nc-bundle-compat-fixture-", dir=base) as directory:
        root = Path(directory)
        os.environ["NETCONSOLE_DATA_ROOT"] = str(root / "empty-TEST-root")
        main(root)
