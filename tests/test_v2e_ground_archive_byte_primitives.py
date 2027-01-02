"""Same bytes/exceptions across Ground archive helpers and actual read APIs."""

from __future__ import annotations

import json
import zipfile
from datetime import datetime, timezone
from hashlib import sha256
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from netconsole.backend.api.main import create_app
from netconsole.core.paths import PathResolver
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.repositories import ground_unattended_repository as storage
from netconsole.services.ground_unattended import (
    archive_reader,
    archive_service,
    boot_config,
    fleet_ping,
    quick_ping,
    raw_lifecycle,
    raw_query,
    syslog_runtime,
)
from netconsole.services.rail_transit.trackside_ap_business_snapshot import (
    content_sha256,
)
from tests.test_trackside_ap_plan_endpoint_stability import _NoopAsyncService

ROOT = "/api/rail-transit/ground-unattended"
START, END = "2026-12-01T08:00:00+00:00", "2026-12-01T22:00:00+00:00"
ENTRY = "realtime/syslog/合成.ndjson"
EMPTY = "realtime/syslog/空.ndjson"
PAYLOAD = (
    '{"receive_time":"2026-12-01T10:00:00+00:00","message":"合成"}\r\n'.encode() * 40000
)


class _Clock(datetime):
    @classmethod
    def now(cls, tz=None):
        instant = datetime.fromisoformat(END).astimezone(timezone.utc)
        return (
            instant.astimezone(tz) if tz else instant.astimezone().replace(tzinfo=None)
        )


def _archive_fixture(paths, repo, name, variant="good"):
    path = paths.ground_unattended_archives_dir(repo.site_id) / f"{name}.zip"
    path.parent.mkdir(parents=True, exist_ok=True)
    digest = sha256(PAYLOAD).hexdigest()
    manifest = json.dumps(
        {
            "run_id": name,
            "files": [
                {
                    "path": ENTRY,
                    "sha256": ("f" * 64 if variant == "member" else digest),
                    "size_bytes": len(PAYLOAD),
                    "record_count": 40000,
                },
                {
                    "path": EMPTY,
                    "sha256": sha256(b"").hexdigest(),
                    "size_bytes": 0,
                    "record_count": 0,
                },
            ],
        },
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode()
    with zipfile.ZipFile(path, "w") as archive:
        files = [(ENTRY, PAYLOAD), (EMPTY, b"")]
        if variant != "legacy":
            files += [("manifest.json", manifest)]
        for relative, data in files:
            info = zipfile.ZipInfo(relative, (2026, 12, 1, 8, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, data)
    digest = sha256(path.read_bytes()).hexdigest()
    repo.upsert_archive(
        {
            "archive_id": name,
            "run_id": name,
            "site_id": repo.site_id,
            "run_date": START[:10],
            "relative_path": path.relative_to(repo.db_path.parent).as_posix(),
            "archive_status": "READY",
            "archive_size_bytes": path.stat().st_size
            if variant != "size"
            else path.stat().st_size + 1,
            "sha256": digest if variant != "whole" else "a" * 64,
            "manifest_sha256": ""
            if variant == "legacy"
            else ("b" * 64 if variant == "manifest" else sha256(manifest).hexdigest()),
            "retention_until": "2099-12-01",
            "message": "synthetic",
            "created_at": START,
            "updated_at": END,
            "summary_json": json.dumps({"probe": "synthetic", "unavailable": None}),
        }
    )
    if variant == "missing":
        path.unlink()
    return path, digest


def test_product_ground_detail_and_download_are_byte_exact(tmp_path, monkeypatch):
    paths = PathResolver(app_root=tmp_path / "app", data_root=tmp_path / "data")
    for key, value in (
        ("RUNTIME_MODE", "test"),
        ("DATA_ROOT", str(paths.data_root)),
        ("COLLECTION_MODE", "disabled"),
        ("ALLOW_PRODUCTION_WRITE", "0"),
    ):
        monkeypatch.setenv(f"NETCONSOLE_{key}", value)
    monkeypatch.setattr(storage, "_now", lambda: START)
    monkeypatch.setattr(archive_reader, "datetime", _Clock)
    app = create_app(
        RuntimeMode.TEST,
        paths=paths,
        agent_service=_NoopAsyncService(),
        traffic_service=_NoopAsyncService(),
        frontend_dist=tmp_path / "missing",
    )
    repo = app.state.ground_unattended_repository
    archives = {
        variant: _archive_fixture(paths, repo, variant, variant)
        for variant in (
            "good",
            "legacy",
            "member",
            "manifest",
            "whole",
            "size",
            "missing",
        )
    }
    pin = {name: value for name, (p, value) in archives.items() if p.is_file()}
    observed = {}
    with TestClient(app) as client:

        def request(case, method, route, *, expected=200, headers=None):
            res = client.request(
                method,
                f"{ROOT}/{route}",
                headers={"X-Request-ID": "e15-fixture", **(headers or {})},
            )
            assert res.status_code == expected, res.text[:300]
            if res.headers.get("content-type", "").startswith("application/json"):
                body = res.json()
            else:
                body = {
                    "byte_count": len(res.content),
                    "sha256": sha256(res.content).hexdigest(),
                    "disposition": res.headers.get("Content-Disposition"),
                    "content_sha256": res.headers.get("X-Content-SHA256"),
                    "range": res.headers.get("Content-Range"),
                }
            observed[case] = content_sha256({"status": res.status_code, "body": body})
            return res, body

        for variant in ("good", "legacy"):
            path, digest = archives[variant]
            _, detail = request(
                f"{variant}_detail", "GET", f"archives/{variant}/detail"
            )
            _, recalc = request(
                f"{variant}_verify", "POST", f"archives/{variant}/verify"
            )
            assert detail == recalc
            assert detail["validation"]["archive_sha256"] == digest
            assert detail["validation"]["legacy_manifest"] == (variant == "legacy")
            assert {item["path"] for item in detail["files"]} >= {ENTRY, EMPTY}
            response, _ = request(
                f"{variant}_download", "GET", f"artifacts/{variant}/download"
            )
            assert response.content == path.read_bytes()
            assert response.headers["X-Content-SHA256"] == digest
            assert int(response.headers["Content-Length"]) == len(response.content)
            partial, _ = request(
                f"{variant}_range",
                "GET",
                f"artifacts/{variant}/download",
                expected=206,
                headers={"Range": "bytes=0-31"},
            )
            assert (
                partial.content == response.content[:32]
                and partial.headers["X-Content-SHA256"] == digest
            )
        _, plain_missing = request(
            "missing_registration", "GET", "archives/not-registered", expected=404
        )
        assert plain_missing["detail"]["code"] == "ARCHIVE_NOT_FOUND"
        for variant, message in {
            "member": "成员 SHA-256",
            "manifest": "manifest SHA-256",
            "whole": "文件 SHA-256",
            "size": "大小",
            "missing": "普通 ZIP 文件",
        }.items():
            for method, route in (
                ("GET", f"archives/{variant}/detail"),
                ("POST", f"archives/{variant}/verify"),
                ("GET", f"artifacts/{variant}/download"),
            ):
                _, conflict = request(
                    f"{variant}:{method}:{route}", method, route, expected=409
                )
                assert conflict["detail"]["code"] == "ARCHIVE_INTEGRITY_FAILED"
                assert message in conflict["detail"]["message"]
    assert {
        name: sha256(path.read_bytes()).hexdigest()
        for name, (path, _) in archives.items()
        if path.is_file()
    } == pin
    print(
        "E15",
        json.dumps(
            {"http": observed, "file_sha256": pin}, ensure_ascii=False, sort_keys=True
        ),
    )


FILE_DIGESTS = (
    archive_reader._sha256,
    archive_service._sha256,
    boot_config._sha256,
    fleet_ping._sha256,
    quick_ping._file_sha256,
    raw_lifecycle._sha256_file,
    syslog_runtime._sha256,
)


@pytest.mark.parametrize("read_digest", FILE_DIGESTS)
def test_file_digest_opens_once_preserves_chunk_and_close_errors(tmp_path, read_digest):
    path = tmp_path / "synthetic.raw"
    path.write_bytes(PAYLOAD)
    expected = sha256(PAYLOAD).hexdigest()
    assert read_digest(path) == expected
    assert path.read_bytes() == PAYLOAD

    class FaultyStream:
        def __init__(self):
            self.requested_bytes = []
            self.finished = False

        def __enter__(self):
            return self

        def __exit__(self, *_):
            self.finished = True

        def read(self, chunk_bytes):
            self.requested_bytes.append(chunk_bytes)
            if len(self.requested_bytes) == 1:
                return PAYLOAD[:chunk_bytes]
            raise OSError("synthetic read failure")

    stream = FaultyStream()
    modes = []

    def open_once(mode):
        modes.append(mode)
        return stream

    with pytest.raises(OSError, match="synthetic read failure"):
        read_digest(SimpleNamespace(open=open_once))
    assert modes == ["rb"]
    assert stream.finished and stream.requested_bytes == [1048576, 1048576]
    with pytest.raises(FileNotFoundError):
        read_digest(tmp_path / "missing")


@pytest.mark.parametrize(
    "zip_digest",
    [archive_reader._zip_member_sha256, archive_service._zip_member_sha256],
)
def test_zip_members_hash_uncompressed_bytes_and_leave_archive_owned_by_caller(
    tmp_path, zip_digest
):
    path = tmp_path / "synthetic.zip"
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(ENTRY, PAYLOAD)
        archive.writestr(EMPTY, b"")
    original = path.read_bytes()
    with zipfile.ZipFile(path) as archive:
        assert zip_digest(archive, ENTRY) == sha256(PAYLOAD).hexdigest()
        assert zip_digest(archive, EMPTY) == sha256(b"").hexdigest()
        with pytest.raises(KeyError):
            zip_digest(archive, "missing.ndjson")
        assert archive.testzip() is None
    assert path.read_bytes() == original


@pytest.mark.parametrize(
    "check",
    [
        archive_reader._is_junction,
        archive_service._is_junction,
        raw_lifecycle._is_junction,
        raw_query._is_junction,
    ],
)
def test_junction_predicate_preserves_legacy_unsupported_and_fail_closed_cases(check):
    assert not check(object())
    assert not check(SimpleNamespace(is_junction="not callable"))
    assert not check(SimpleNamespace(is_junction=lambda: False))
    assert check(SimpleNamespace(is_junction=lambda: True))

    def inaccessible():
        raise PermissionError("synthetic")

    assert check(SimpleNamespace(is_junction=inaccessible))
    with pytest.raises(PermissionError):
        syslog_runtime._is_junction(SimpleNamespace(is_junction=inaccessible))
