"""Only the released 9d2b35103 sender/receiver is an upgrade starting point."""
from contextlib import ExitStack, closing, contextmanager
from hashlib import sha256
from pathlib import Path
import socket
import subprocess
from threading import Event
from types import FunctionType, SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from netconsole.application.rail_transit import v2_machine_transfer as transfer
from netconsole.repositories import v2_integer_foundation as foundation
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.repositories.v2_persistent_collection_tasks import read_collection_raw_evidence
from test_v2_machine_transfer import _resource
from test_v2_product_runtime_heartbeat import enrolled  # noqa: F401
from test_v2_product_runtime_syslog import (
    SyslogListenerConfig, _port, _wait, catalog, evidence, history, pair, raw, runtime_site_fixture, segment,
)
from netconsole.backend import v2_product_runtime_syslog_history as replay
from netconsole.services.local_network_services import protocols, syslog_facts_parser
from netconsole.repositories import v2_persistent_syslog_facts

_RELEASE = "9d2b3510358de1e63dd688dca97a763170a42bbb"


@contextmanager
def released_functions(monkeypatch):
    """Execute exact Git baseline functions, including receiver normalization."""
    with monkeypatch.context() as patch:
        for module in (protocols, syslog_facts_parser, v2_persistent_syslog_facts, history, transfer):
            path = Path(module.__file__).resolve().relative_to(Path(__file__).resolve().parents[1]).as_posix()
            source = subprocess.run(["git", "show", f"{_RELEASE}:{path}"], check=True,
                                    cwd=Path(__file__).resolve().parents[1], stdout=subprocess.PIPE).stdout
            namespace = {"__name__": module.__name__, "__file__": module.__file__}
            exec(compile(source, f"released:{path}", "exec"), namespace)
            functions = {name: value for name, value in namespace.items()
                         if isinstance(value, FunctionType) and (
                             value.__module__ == module.__name__ or getattr(value, "__wrapped__", None) is not None
                             and value.__wrapped__.__module__ == module.__name__)}
            # Retain fixture pins and runtime capability classes; only code is
            # selected from the release. Decorator wrappers keep their globals.
            for name, value in module.__dict__.items():
                if name not in functions and (not isinstance(value, FunctionType)
                        or name in {"pin_persistent_windows_root", "_protected_profile"}):
                    namespace[name] = value
            for name, value in functions.items():
                patch.setattr(module, name, value)
        yield


@pytest.mark.parametrize("scenario", ["released-import-upgrade", "released-package-first-import", "candidate-package"])
def test_released_h3c_transfer_upgrade_only(monkeypatch, tmp_path, enrolled, scenario):  # noqa: F811
    sender, _, _, pin, protected = runtime_site_fixture(monkeypatch, tmp_path, enrolled, writable_receipt=True)
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "desktop")
    for module in (raw, history, segment):
        monkeypatch.setattr(module, "pin_persistent_windows_root", pin)
    for module in (raw, evidence):
        monkeypatch.setattr(module, "_write_marker_handle", lambda path, data: path.write_bytes(data))
    for module in (evidence, replay):
        monkeypatch.setattr(module, "_protected_profile", protected)
    monkeypatch.setattr(segment, "_publish_approved_empty_pair", lambda *a, **kw: pair._publish_approved_empty_pair(
        *a, **kw, write_and_flush=lambda path, data: path.write_bytes(data)))
    sender.register_local_source(11, 22)
    target = sender.resolve_target(11, 22)
    host_root = tmp_path / "receiver"
    host_root.mkdir()
    host = foundation.PersistentIntegerSite(host_root, sender.enrollment.site_id)
    host.directory.mkdir()
    foundation._build_integer_site(host.directory, host.site_id, include_formal_syslog=True)
    peer = host.register_source("released sender")
    generation = host.enroll_source_generation(peer)
    resource = _resource(11, "sender", "switch", "192.0.2.1")
    resource["backup_address"] = "127.0.0.1"
    payload = b"<189>Dec 21 17:18:50 2026 DOT-HOST %%10WMESH/5/MESH_LINKUP: ready   "
    package = tmp_path / "return.zip"
    with ExitStack() as baseline:
        if scenario != "candidate-package":
            baseline.enter_context(released_functions(monkeypatch))
        params = {"site_id": str(sender.enrollment.site_id), "launch_id": sender.launch_id}
        headers = {"x-netconsole-session": "a" * 32}
        with catalog.open_v2_persistent_catalog(sender.enrollment, session_token="a" * 32, launch_id=sender.launch_id,
                runtime_admission=sender, live_static_enrollment=sender.live_static_enrollment) as app, TestClient(app) as client:
            url = "/api/v2/integer/syslog"
            status = client.get(url + "/config", params=params, headers=headers).json()["saved_listener"]
            config = SyslogListenerConfig("127.0.0.1", _port(), False, True)
            assert client.put(url + "/config", params=params, headers=headers, json={
                **config.as_settings(), "expected_revision": status["revision"]}).status_code == 200
            assert client.post(url + "/reopen", params=params, headers=headers).status_code == 200
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
                udp.sendto(payload, (config.address, config.port))
            _wait(lambda: client.get(url + "/status", params=params, headers=headers).json()["storage"]["sealed_records"] == 1)
            assert client.post(url + "/stop", params=params, headers=headers).status_code == 200
        with sender.hold_site(exclusive=True) as (site, root, _):
            facts, bodies, _ = transfer.capture_machine_return_syslog(sender, site, root,
                source_id=target.source_id, generation_id=target.generation_id, exported_task_ids=[],
                runtime_run_evidence=replay._runtime_run_evidence, read_segment=replay.read_enrolled_syslog_segment)
        transfer.export_machine_return(package, site_id=host.site_id, source_id=peer, generation_id=generation,
            base_revision=0, revision=1, resources=[resource], facts=facts, raw=bodies)
        imported = None
        if scenario == "released-import-upgrade":
            imported = transfer.import_machine_return(host, package, source_id=peer, generation_id=generation,
                                                       allowed_operations=frozenset({"SYSLOG"}))
            with closing(host._open("history")) as db:
                released_rows = tuple(db.execute("SELECT * FROM syslog_facts ORDER BY sequence"))
            assert released_rows[0][17] == "Dec 21 17:18:50" and released_rows[0][16] == "ready"
    package_hash = sha256(package.read_bytes()).hexdigest()
    if imported is None:
        imported = transfer.import_machine_return(host, package, source_id=peer, generation_id=generation,
                                                   allowed_operations=frozenset({"SYSLOG"}))
    view = _ReadOnlySite(host.directory, host.site_id, Event())
    task = imported.task_bindings[0][1]
    bound, original_raw, original_receipt = read_collection_raw_evidence(view, task)
    with closing(host._open("history")) as db:
        saved = tuple(db.execute("SELECT * FROM syslog_facts ORDER BY sequence"))
    assert saved and saved[0][17] == ("Dec 21 17:18:50 2026" if scenario == "candidate-package" else "Dec 21 17:18:50")
    assert saved[0][16] == ("ready   " if scenario == "candidate-package" else "ready")
    assert original_raw == bodies[facts[0]["raw_member"]]
    if scenario == "released-import-upgrade":
        assert saved == released_rows
    snapshot = {p: sha256(p.read_bytes()).hexdigest() for p in host.directory.rglob("*") if p.is_file()}
    with pin(sender.enrollment.root) as source_root, ExitStack() as held:
        receiver_root = SimpleNamespace(api=source_root.api, acl=source_root.acl, volume_id=source_root.volume_id, file_id="e" * 32)
        _, rows, container, receipt = transfer.read_imported_syslog_segment(view, receiver_root, held,
            run_id=bound.session_id, session_id=bound.session_id, stream_id=bound.session_id, segment_id=1)
        assert rows == saved and (container, receipt) == (original_raw, original_receipt)
    duplicate = transfer.import_machine_return(host, package, source_id=peer, generation_id=generation,
                                               allowed_operations=frozenset({"SYSLOG"}))
    assert not duplicate.imported and duplicate.task_bindings == imported.task_bindings
    assert sha256(package.read_bytes()).hexdigest() == package_hash
    assert {p: sha256(p.read_bytes()).hexdigest() for p in snapshot} == snapshot
    wrong = dict(facts[0], raw_sha256="0" * 64)
    with pytest.raises(ValueError):
        transfer._verified_return_syslog(wrong, bodies[facts[0]["raw_member"]], site_id=host.site_id,
                                        source_id=peer, generation_id=generation)
    assert {p: sha256(p.read_bytes()).hexdigest() for p in snapshot} == snapshot
    print(scenario, "package", package_hash, "raw", sha256(original_raw).hexdigest(),
          "receipt", sha256(original_receipt).hexdigest(), "facts", sha256(repr(saved).encode()).hexdigest())
