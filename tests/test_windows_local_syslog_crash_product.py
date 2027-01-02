"""Auth and scope through the real app; native handles are covered by the NTFS fixture."""
import os
from contextlib import nullcontext
from uuid import UUID, uuid5

import pytest
from fastapi.testclient import TestClient

from netconsole.application.rail_transit import v2_windows_local_syslog_crash as binding
from netconsole.backend.api.main import create_app
from netconsole.core.paths import PathResolver
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.v2_identity_contract import StreamKey
from netconsole.storage.v2_syslog_crash_verifier import VerifiedWindowsTestCrash

_URL = "/api/v2/test/syslog/crash-evidence"
_TOKEN = "X" * 48
_HEADERS = {"x-netconsole-session": _TOKEN}


def _fixture(tmp_path, monkeypatch):
    root = tmp_path / "v2-capture"
    root.mkdir()
    original = root / "original-only"
    original.write_bytes(b"isolated proof placeholder; no native claims")
    active = tmp_path / "active"
    active.mkdir()
    paths = PathResolver(tmp_path / "app", active)
    for name, value in {
        "NETCONSOLE_RUNTIME_MODE": "test", "NETCONSOLE_STORAGE_MODE": "isolated_test",
        "NETCONSOLE_COLLECTION_MODE": "disabled", "NETCONSOLE_ALLOW_PRODUCTION_WRITE": "0",
        "NETCONSOLE_DATA_ROOT": str(active),
    }.items():
        monkeypatch.setenv(name, value)
    for name in ("NETCONSOLE_DEV_REAL_DATA", "NETCONSOLE_V2_REPOSITORY_ROOT", "NETCONSOLE_V2_SITE_UUID",
                 "NETCONSOLE_V2_REPOSITORY_PROFILE", "NETCONSOLE_SITE_DATA_MODE"):
        monkeypatch.delenv(name, raising=False)
    site, run = UUID(int=1), "test-native-receipt"
    session = str(uuid5(site, "netconsole.ground-syslog.session.v1:" + run))
    stream = StreamKey(str(site), str(UUID(int=2)), session, str(UUID(int=3)))
    owner = binding.WindowsLocalSyslogCrashOwner(binding.LocalTestSyslogCrashRegistration(root, "demo", run, "a" * 64, stream))
    return paths, owner, original


def test_local_crash_evidence_route_is_authenticated_fixed_and_read_only(tmp_path, monkeypatch):
    paths, owner, original = _fixture(tmp_path, monkeypatch)
    # Substitute native boundary only; real app/bootstrap/middleware/lifespan.
    monkeypatch.setattr(binding, "require_windows_test_capture_scope", lambda *_: None)
    probe = object()
    monkeypatch.setattr(binding, "probe_private_windows_capture", lambda *_, **__: nullcontext(probe))
    monkeypatch.setattr(binding, "read_windows_test_active_app_config", lambda *_: paths.app_config_path.read_bytes())
    calls, fail = [], False

    def native(*args):
        calls.append(args)
        if fail:
            raise ValueError("private capture path and internal error must not leak")
        return VerifiedWindowsTestCrash(1, 17, 6, None)

    monkeypatch.setattr(binding, "verify_windows_test_crash_receipts", native)
    app = create_app(RuntimeMode.TEST, paths=paths, desktop_session_token=_TOKEN, local_test_syslog_crash_owner=owner)
    before = original.read_bytes()
    with TestClient(app) as client:
        assert client.get(_URL).status_code == 401
        assert client.get(_URL, headers={"x-netconsole-session": "wrong"}).status_code == 401
        assert client.get(_URL, headers=_HEADERS, params={"path": "other"}).status_code == 422
        assert calls == []
        result = client.get(_URL, headers=_HEADERS)
        assert result.status_code == 200 and result.json() == {
            "confirmed_count": 1, "confirmed_bytes": 17, "unconfirmed_raw_bytes": 6, "sealed_count": None,
        }
        assert result.headers["Cache-Control"] == "no-store"
        fail = True
        result = client.get(_URL, headers=_HEADERS)
        assert result.status_code == 503 and result.json() == {"detail": "Syslog crash evidence unavailable"}
        assert len(calls) == 2
    with pytest.raises(ValueError, match="scope changed"):
        owner.read()
    assert original.read_bytes() == before
    assert list(original.parent.iterdir()) == [original]
    ordinary = create_app(RuntimeMode.TEST, paths=paths, desktop_session_token=_TOKEN)
    with TestClient(ordinary) as client:
        assert client.get(_URL, headers=_HEADERS).status_code == 404


@pytest.mark.skipif(os.name == "nt", reason="actual Windows owner is covered by the NTFS fixture")
def test_actual_local_crash_owner_rejects_non_windows_before_io(tmp_path, monkeypatch):
    paths, owner, _ = _fixture(tmp_path, monkeypatch)
    with pytest.raises(ValueError, match="isolated Windows TEST"):
        create_app(RuntimeMode.TEST, paths=paths, desktop_session_token=_TOKEN, local_test_syslog_crash_owner=owner)
