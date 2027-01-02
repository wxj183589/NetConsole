import os
import subprocess
import sys
from hashlib import sha256
from pathlib import Path
from uuid import UUID

import pytest
from fastapi.testclient import TestClient

from netconsole.backend.api.main import create_app
from netconsole.backend.api.v2_isolated_repository import create_isolated_v2_app
from netconsole.core.paths import PathResolver
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.v2_identity_contract import (
    CaptureFormat,
    ObservationEnvelope,
    ObservationKey,
    RawObject,
    StreamKey,
    TargetRole,
)
from netconsole.repositories.v2_shadow import Shadow
from netconsole.services.v2_product_repository import RepositoryUnavailable


def uid(n):
    return str(UUID(int=n))


@pytest.fixture
def settings(tmp_path, monkeypatch):
    for key in ("ROOT", "PROFILE"):
        monkeypatch.delenv("NETCONSOLE_V2_REPOSITORY_" + key, raising=False)
    monkeypatch.delenv("NETCONSOLE_V2_SITE_UUID", raising=False)
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    active = tmp_path / "product-active"
    monkeypatch.setenv("NETCONSOLE_DATA_ROOT", str(active))
    paths = PathResolver(data_root=active)
    shadow = Shadow(tmp_path / "v2-shadow", uid(1))
    return paths, shadow


def enable(monkeypatch, shadow):
    monkeypatch.setenv("NETCONSOLE_V2_REPOSITORY_ROOT", str(shadow.root))
    monkeypatch.setenv("NETCONSOLE_V2_SITE_UUID", shadow.site)


def test_real_app_default_does_not_register_or_touch_v2(settings, tmp_path):
    paths, shadow = settings
    app = create_app(RuntimeMode.TEST, paths=paths, frontend_dist=tmp_path / "no-dist")
    assert not hasattr(app.state, "v2_repository_reader")
    assert (
        TestClient(app).get(f"/api/v2/sites/{shadow.site}/repository").status_code
        == 404
    )
    assert not shadow.root.exists()
    with pytest.raises(ValueError, match="pinned repository"):
        create_isolated_v2_app()


def test_product_reads_site_pinned_catalog_and_domains_without_mutating(
    settings, monkeypatch, tmp_path
):
    paths, shadow = settings
    shadow.create()
    key = ObservationKey(StreamKey(*(uid(n) for n in range(1, 5))), 1)
    payload = b'{"rtt":null}'
    envelope = ObservationEnvelope(
        key,
        RawObject.from_bytes(shadow.site, payload),
        CaptureFormat.HISTORICAL_JSON,
        "legacy.quickping",
        TargetRole.BACKUP,
        "a" * 64,
    )
    shadow.record(envelope)

    def digests():
        return {
            p.name: sha256(p.read_bytes()).hexdigest() for p in shadow.root.iterdir()
        }

    before = digests()
    enable(monkeypatch, shadow)
    app = create_isolated_v2_app()
    url = f"/api/v2/sites/{shadow.site}"
    with TestClient(app) as client:
        status = client.get(url + "/repository")
        assert status.status_code == 200
        assert status.json() == {
            "site_id": shadow.site,
            "access": "isolated_read_only",
            "domains": {"static": 1, "dynamic": 1, "tasks": 1, "history": 1},
        }
        path = "/observations/" + "/".join(uid(n) for n in (2, 3, 4))
        result = client.get(url + path + "/1")
        assert result.status_code == 200
        assert result.json() == {
            "site_id": uid(1),
            "source_id": uid(2),
            "session_id": uid(3),
            "generation_id": uid(4),
            "sequence": 1,
            "raw_sha256": sha256(payload).hexdigest(),
            "byte_length": len(payload),
            "capture_format": "historical_json",
            "source_profile": "legacy.quickping",
            "target_role": "BACKUP",
        }
        assert client.get(url + path + "/0").status_code == 422
        assert client.get(url + path + "/2").status_code == 404
        assert client.get(f"/api/v2/sites/{uid(7)}" + path + "/1").status_code == 404
        assert client.post(url + "/repository").status_code == 405
        monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "1")
        assert client.get(url + "/repository").status_code == 503
        monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    assert digests() == before
    assert not paths.data_root.exists()


def test_isolated_factory_excludes_ordinary_backend_in_fresh_process(settings, monkeypatch):
    paths, shadow = settings
    shadow.create()
    enable(monkeypatch, shadow)
    script = """
import os
import sys

sys.path.insert(0, sys.argv[1])
from fastapi.testclient import TestClient
from uvicorn.importer import import_from_string

factory = import_from_string("netconsole.backend.api.v2_isolated_repository:create_isolated_v2_app")
with TestClient(factory()) as client:
    assert client.get(f"/api/v2/sites/{os.environ['NETCONSOLE_V2_SITE_UUID']}/repository").status_code == 200
    assert client.get("/api/rail-transit/ground-unattended/profile").status_code == 404
    assert client.post("/api/rail-transit/trackside-ap-business/update", json={}).status_code == 404

for retired in (
    "netconsole.backend.api.main",
    "netconsole.backend.api.router",
    "netconsole.backend.electron_runtime",
    "netconsole.core.database",
    "netconsole.core.legacy_startup_environment",
    "netconsole.repositories.task_repository",
):
    assert retired not in sys.modules, retired
"""
    source_root = Path(__file__).resolve().parents[1] / "src"
    result = subprocess.run(
        [sys.executable, "-I", "-B", "-c", script, str(source_root)],
        capture_output=True, text=True, timeout=30,
    )
    assert result.returncode == 0, result.stderr
    assert not paths.data_root.exists()


def test_partial_binding_refused_before_startup(settings, monkeypatch):
    paths, shadow = settings
    monkeypatch.setenv("NETCONSOLE_V2_REPOSITORY_ROOT", str(shadow.root))
    with pytest.raises(ValueError, match="isolated TEST configuration"):
        create_app(RuntimeMode.TEST, paths=paths)
    assert not paths.data_root.exists()


def test_wrong_site_profile_or_runtime_refused_before_startup(settings, monkeypatch):
    paths, shadow = settings
    shadow.create()
    enable(monkeypatch, shadow)
    with pytest.raises(ValueError, match="isolated TEST configuration"):
        create_app(RuntimeMode.SERVER, paths=paths)
    with monkeypatch.context() as production:
        production.setenv("NETCONSOLE_RUNTIME_MODE", "server")
        with pytest.raises(ValueError, match="isolated TEST configuration"):
            create_isolated_v2_app()
    monkeypatch.setenv("NETCONSOLE_V2_SITE_UUID", uid(2))
    with pytest.raises(RepositoryUnavailable):
        create_app(RuntimeMode.TEST, paths=paths)
    monkeypatch.setenv("NETCONSOLE_V2_SITE_UUID", shadow.site)
    monkeypatch.setenv("NETCONSOLE_V2_REPOSITORY_PROFILE", "foundation")
    with pytest.raises(RepositoryUnavailable):
        create_app(RuntimeMode.TEST, paths=paths)
    assert not paths.data_root.exists()


def test_product_and_active_roots_must_agree_and_not_overlap(settings, monkeypatch):
    paths, shadow = settings
    enable(monkeypatch, shadow)
    monkeypatch.setenv("NETCONSOLE_DATA_ROOT", str(shadow.root))
    with pytest.raises(ValueError, match="isolated active TEST DataRoot"):
        create_app(RuntimeMode.TEST, paths=paths)
    with pytest.raises(RepositoryUnavailable):
        create_app(RuntimeMode.TEST, paths=PathResolver(data_root=shadow.root))
    assert not paths.data_root.exists()
    assert not shadow.root.exists()


def test_real_app_typed_business_reads_are_exact_and_site_scoped(settings, monkeypatch):
    from netconsole.core.v2_identity_contract import (
        BatchKey,
        DeviceKey,
        LocalDeviceBinding,
    )
    from netconsole.repositories.v2_shadow import FactKind

    _, shadow = settings
    shadow.create()
    stream = StreamKey(*(uid(n) for n in range(1, 5)))
    key = ObservationKey(stream, 17)
    binding = LocalDeviceBinding(
        uid(7), 50, DeviceKey(uid(1), uid(9)), uid(8), "static"
    )
    shadow.register_binding(binding)
    envelope = ObservationEnvelope(
        key,
        RawObject.from_bytes(shadow.site, b"{}"),
        CaptureFormat.HISTORICAL_JSON,
        "legacy.quickping",
        TargetRole.PRIMARY,
        "a" * 64,
    )
    shadow.record(envelope)
    shadow.receipt(BatchKey(stream, 17, 19), "persisted", "b" * 64)
    shadow.fact(key, FactKind.STATE, uid(9), "state.v1", {"state": None, "value": 0})
    shadow.rebuild_current()
    enable(monkeypatch, shadow)
    with TestClient(create_isolated_v2_app()) as client:
        url = f"/api/v2/sites/{shadow.site}"
        streams = f"/streams/{uid(2)}/{uid(3)}/{uid(4)}"
        b = f"/bindings/{uid(7)}/{uid(8)}/static/50"
        assert client.get(url + b).json()["device_id"] == uid(9)
        assert client.get(url + b.replace(uid(8), uid(88))).status_code == 404
        assert (
            client.get(url + f"/bindings/{uid(7)}/{uid(8)}/static/0").status_code == 422
        )
        receipt = streams + "/batches/17/19/receipts"
        assert client.get(url + receipt).json()["receipts"] == {"persisted": "b" * 64}
        assert client.get(url + receipt.replace("17/19", "17/18")).status_code == 404
        assert client.get(url + receipt.replace("17/19", "19/17")).status_code == 422
        cur = streams + f"/current/state/{uid(9)}/state.v1"
        result = client.get(url + cur).json()
        assert result["observed_sequence"] == 17 and result["fields"] == {
            "state": None,
            "value": 0,
        }
        assert client.get(url + cur.replace("state.v1", "state.v2")).status_code == 404
        for path in (b, receipt, cur):
            assert client.get(f"/api/v2/sites/{uid(88)}" + path).status_code == 404


def test_product_command_evidence_rehashes_persisted_text_not_network_frames(
    settings, monkeypatch
):
    import os
    from pathlib import Path
    from tempfile import TemporaryDirectory
    from netconsole.core.command_observation import CommandObservation
    from netconsole.services.h3c_command_journal import IsolatedH3CJournal

    if os.name != "posix":
        pytest.skip("POSIX isolated journal profile")
    _, shadow = settings
    shadow.create()
    enable(monkeypatch, shadow)
    with TemporaryDirectory(prefix="nc-c00-product-c02-", dir="/tmp") as temp:
        root = Path(temp)
        monkeypatch.setenv("NETCONSOLE_V2_H3C_SITE_KEY", "rail-demo")
        monkeypatch.setenv("NETCONSOLE_V2_H3C_CAPTURE_ROOT", temp)
        url = (
            f"/api/v2/product-sites/rail-demo/command-evidence/sample-session/{uid(11)}"
        )
        with TestClient(create_isolated_v2_app()) as client:
            assert client.get(url + "/1").status_code == 404
            assert list(root.iterdir()) == []  # raw read cannot bootstrap the store
            journal = IsolatedH3CJournal(root)
            write = journal.bind("rail-demo", "sample-session", uid(11))
            text = "设备结果：\r\n样例"
            for n, message in enumerate((text, "", None), 1):
                write(
                    CommandObservation(
                        n,
                        "test",
                        "synthetic-metadata",
                        "2026-12-01T00:00:00+00:00",
                        message,
                        0 if message is not None else None,
                        None if message is not None else "EOFError",
                    )
                )
            paths = sorted(journal.root.iterdir())

            def snapshot():
                return [
                    (p.name, p.stat().st_mtime_ns, sha256(p.read_bytes()).hexdigest())
                    for p in paths
                ]

            before = snapshot()
            for n, message in enumerate((text, "", None), 1):
                response = client.get(url + f"/{n}")
                assert response.status_code == 200
                data = message.encode() if message is not None else None
                item = response.json()
                assert (
                    item["identity_scope"] == "product_site_session_device"
                    and item["artifact_verified"]
                )
                assert item["has_response"] == (data is not None)
                assert item["response_sha256"] == (
                    sha256(data).hexdigest() if data is not None else None
                )
                assert item["byte_length"] == (len(data) if data is not None else None)
                assert not item["transport_bytes_verified"]
                assert not {"text", "command", "path", "site_uuid"}.intersection(item)
            assert (
                client.get(url.replace("rail-demo", shadow.site) + "/1").status_code
                == 404
            )
            assert (
                client.get(
                    url.replace("sample-session", "other-session") + "/1"
                ).status_code
                == 404
            )
            assert snapshot() == before
            target = next(p for p in paths if p.name.endswith("-1.response"))
            b = target.read_bytes()
            target.write_bytes(b[:-1] + bytes([b[-1] ^ 1]))
            assert client.get(url + "/1").status_code == 503


def test_real_isolated_uvicorn_starts_on_loopback_and_shuts_down(
    settings, monkeypatch, tmp_path
):
    """Separate OS process, real lifespan/HTTP framing, no remote interfaces or devices."""
    import http.client
    import json
    import os
    import socket
    import time

    if os.name != "posix":
        pytest.skip(
            "cloud FD-passing smoke only; Windows smoke uses the desktop harness"
        )
    _, shadow = settings
    shadow.create()
    enable(monkeypatch, shadow)
    log_path = tmp_path / "uvicorn-smoke.log"
    with (
        socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock,
        log_path.open("wb") as log,
    ):
        sock.bind(("127.0.0.1", 0))
        host, port = sock.getsockname()
        # Keep the single allocated loopback socket throughout to avoid free-port races.
        sock.listen(16)
        process = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "netconsole.backend.api.v2_isolated_repository:create_isolated_v2_app",
                "--factory",
                "--fd",
                str(sock.fileno()),
                "--no-access-log",
            ],
            pass_fds=(sock.fileno(),),
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
        )
        try:
            deadline = time.monotonic() + 45
            while time.monotonic() < deadline:
                if process.poll() is not None:
                    pytest.fail(
                        f"isolated backend exited before readiness: {process.returncode}"
                    )
                conn = http.client.HTTPConnection(host, port, timeout=0.8)
                try:
                    conn.request("GET", f"/api/v2/sites/{shadow.site}/repository")
                    response = conn.getresponse()
                    assert response.status == 200
                    body = json.loads(response.read())
                    assert body["site_id"] == shadow.site and set(body["domains"]) == {
                        "static",
                        "dynamic",
                        "tasks",
                        "history",
                    }
                    break
                except (TimeoutError, ConnectionError):
                    time.sleep(0.05)
                finally:
                    conn.close()
            else:
                pytest.fail(
                    "isolated backend did not answer the loopback readiness request"
                )
        finally:
            process.terminate()
            try:
                process.wait(timeout=20)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
                pytest.fail("isolated backend did not honor termination")
    log_text = log_path.read_text(encoding="utf-8", errors="replace")
    assert (
        "Application startup complete." in log_text
        and "Application shutdown complete." in log_text
    )


def test_pinned_ordinary_app_disables_manual_legacy_ground_collection(settings, monkeypatch):
    paths, shadow = settings
    shadow.create()
    enable(monkeypatch, shadow)
    monkeypatch.delenv("NETCONSOLE_COLLECTION_MODE", raising=False)

    def unexpected_collection(*args, **kwargs):
        pytest.fail("isolated repository process reached a legacy collection worker")

    from netconsole.services.ground_unattended.quick_ping import QuickPingService
    from netconsole.services.ground_unattended.supervisor import (
        GroundUnattendedSupervisor,
    )

    monkeypatch.setattr(GroundUnattendedSupervisor, "request", unexpected_collection)
    monkeypatch.setattr(GroundUnattendedSupervisor, "request_arp_refresh", unexpected_collection)
    monkeypatch.setattr(QuickPingService, "start", unexpected_collection)
    ground = "/api/rail-transit/ground-unattended"
    with TestClient(create_app(RuntimeMode.TEST, paths=paths)) as client:
        caps = client.get(ground + "/execution-modes")
        assert caps.status_code == 200
        assert {mode["mode"]: mode["available"] for mode in caps.json()["modes"]} == {
            "STANDARD": False, "COLLECT_ONLY": False, "OFFLINE_REPLAY": False,
        }
        for response in (
            client.post(ground + "/start"),
            client.post(ground + "/start", json={"mode": "STANDARD"}),
            client.post(ground + "/quick-ping", json={"targets": [{"target_ip": "192.0.2.1", "mr_id": "SYNTHETIC-MR"}]}),
            client.post(ground + "/arp/refresh"),
        ):
            assert response.status_code == 409, response.text
            assert response.json()["detail"]["code"] == "GROUND_COLLECTION_DISABLED"
        assert client.get(ground + "/profile").status_code == 200
    assert "NETCONSOLE_COLLECTION_MODE" not in os.environ


@pytest.mark.parametrize("pinned", [True, False])
def test_trackside_update_cannot_dispatch_legacy_worker_from_pinned_ordinary_app(settings, monkeypatch, pinned):
    from tests.support.job_process_test_support import FakeLocalProcessAdapter
    from tests.test_trackside_ap_business_export_web import _enable_feature

    paths, shadow = settings
    if pinned:
        shadow.create()
        enable(monkeypatch, shadow)
        # The binding itself must protect command admission, not just an env switch.
        monkeypatch.delenv("NETCONSOLE_COLLECTION_MODE", raising=False)
    app = create_app(RuntimeMode.TEST, paths=paths)
    adapter = FakeLocalProcessAdapter(app.state.task_service)
    # Preserve the startup composition and HTTP route; the substitute never
    # starts a real worker, allocates a connector, or makes a device request.
    app.state.rail_transit_web_application_service.process_adapter = adapter
    for feature in ("module.trackside_ap", "capability.trackside_ap.update", "capability.rail_transit.task_control"):
        _enable_feature(app, feature)

    trackside = "/api/rail-transit/trackside-ap-business"
    with TestClient(app) as client:
        response = client.post(trackside + "/update", json={})
        if pinned:
            assert not adapter.jobs, "pinned V2 startup attempted to dispatch legacy trackside collection"
            assert response.status_code == 409, response.text
            assert response.json()["detail"]["code"] == "TRACKSIDE_AP_COLLECTION_DISABLED"
            assert client.get(trackside + "/rows").status_code == 200
        else:
            assert response.status_code == 202, response.text
            task = response.json()
            assert adapter.jobs[task["task_id"]].task_type == "trackside_ap_optical_update"
            adapter.cancel_job(task["task_id"])


@pytest.mark.parametrize("isolated", [False, True])
def test_opt_in_wal_header_is_rejected_before_sqlite_or_active_startup(settings, monkeypatch, isolated):
    from netconsole.repositories import v2_shadow

    paths, shadow = settings
    shadow.create()
    enable(monkeypatch, shadow)
    path = shadow.root / shadow.registered_files()[0]
    with path.open("r+b") as fixture:
        fixture.seek(18)
        fixture.write(b"\x02\x02")  # WAL format, without including sidecars.
    before = {file.name: sha256(file.read_bytes()).digest() for file in shadow.root.iterdir()}

    def sqlite_open(*_args, **_kwargs):
        pytest.fail("V2 startup entered SQLite before rejecting a WAL header")

    monkeypatch.setattr(v2_shadow.sqlite3, "connect", sqlite_open)
    with pytest.raises(RepositoryUnavailable, match="V2 repository is unavailable"):
        if isolated:
            create_isolated_v2_app()
        else:
            create_app(RuntimeMode.TEST, paths=paths)
    assert not paths.data_root.exists()
    assert {file.name: sha256(file.read_bytes()).digest() for file in shadow.root.iterdir()} == before


def test_delete_mode_startup_keeps_incomplete_legacy_import_recoverable(settings, monkeypatch):
    from dataclasses import replace

    from netconsole.repositories.v2_shadow import LegacyCatalogReceipt

    _, base = settings
    shadow = replace(base, legacy_history=True)
    shadow.create()
    receipt = LegacyCatalogReceipt(StreamKey(*(uid(n) for n in range(1, 5))), "a" * 64, 1, 1, "b" * 64)
    assert shadow.prepare_legacy_ingress(receipt) is False
    enable(monkeypatch, shadow)
    monkeypatch.setenv("NETCONSOLE_V2_REPOSITORY_PROFILE", "legacy_history")
    before = {file.name: sha256(file.read_bytes()).digest() for file in shadow.root.iterdir()}

    # Metadata admission must not impose the closed export's completeness fence.
    with pytest.raises(ValueError, match="incomplete legacy History"):
        shadow.validated_files()
    with TestClient(create_isolated_v2_app()) as client:
        response = client.get(f"/api/v2/sites/{shadow.site}/repository")
        assert response.status_code == 200
    assert {file.name: sha256(file.read_bytes()).digest() for file in shadow.root.iterdir()} == before
