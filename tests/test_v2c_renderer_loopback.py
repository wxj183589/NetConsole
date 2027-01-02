"""Opt-in, same-origin checks against the built renderer and actual TEST Backend.

Set NETCONSOLE_C16_RENDERER_DIST to an isolated Vite dist. The optional browser
check also requires NETCONSOLE_C16_CHROMIUM and installed renderer Node modules.
No package install, device transport, outbound interface, screenshots or login.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import socket
import subprocess
import tempfile
import time
from http.client import HTTPConnection
from pathlib import Path
from threading import Thread
from uuid import UUID

import pytest
import uvicorn

from netconsole.application.rail_transit.v2_ground_wiring import CapturePorts, GroundV2Wiring
from netconsole.backend.api.main import create_app
from netconsole.core.paths import PathResolver
from netconsole.core.runtime_environment import repository_workspace_root
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.site_identity import DEFAULT_SITE
from netconsole.core.test_storage import safe_path
from netconsole.core.v2_collection_engine import Capture, CollectionEngine
from netconsole.core.v2_identity_contract import (
    CaptureFormat,
    ObservationEnvelope,
    ObservationKey,
    StreamKey,
    TargetRole,
    immutable_metadata_digest,
)
from netconsole.repositories.v2_shadow import Shadow
from netconsole.services.v2_ground_run_registry import GroundRunRegistry
from netconsole.storage.v2_collection_file_raw import FileReceiptSink

GROUND = "/api/rail-transit/ground-unattended"
VIEW = "/rail-transit/ground-unattended?tab=execution"
FIXTURE = b'{"resp":{"host":"192.0.2.11","seq":1,"rtt":2.5}}\r\n'


def request(port, path, body=None):
    client = HTTPConnection("127.0.0.1", port, timeout=6)
    try:
        client.request("GET" if body is None else "POST", path, json.dumps(body) if body is not None else None,
                       {"Content-Type": "application/json"} if body is not None else {})
        response = client.getresponse()
        return response.status, response.read()
    finally:
        client.close()


@pytest.fixture
def server(monkeypatch):
    configured = os.environ.get("NETCONSOLE_C16_RENDERER_DIST")
    if not configured or os.name != "posix":
        pytest.skip("no built isolated renderer configured for POSIX HTTP smoke")
    dist = Path(configured)
    if not dist.is_absolute():
        pytest.fail("configured renderer dist is not absolute")
    dist = safe_path(dist)
    approved = safe_path(repository_workspace_root() / "test-data" / "NetConsole" / "_runs")
    assert dist != approved and dist.is_relative_to(approved)
    assert (dist / "index.html").is_file() and (dist / "assets").is_dir()
    task_root = approved / "c16-loopback-fixture"
    task_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="run-", dir=task_root) as fixture:
        yield from _serve(Path(fixture), dist, monkeypatch)


def _serve(tmp_path, dist, monkeypatch):
    active = tmp_path / "active"
    ledger = tmp_path / "job-ledger"
    ledger.mkdir(mode=0o700)
    for key in ("NETCONSOLE_ACTIVE_SITE_ID", "NETCONSOLE_SITE_DATA_MODE", "NETCONSOLE_V2_REPOSITORY_PROFILE"):
        monkeypatch.delenv(key, raising=False)
    for key, value in {
        "NETCONSOLE_RUNTIME_MODE": "test", "NETCONSOLE_ALLOW_PRODUCTION_WRITE": "0",
        "NETCONSOLE_COLLECTION_MODE": "disabled", "NETCONSOLE_DATA_ROOT": str(active),
    }.items():
        monkeypatch.setenv(key, value)

    stream = StreamKey(*(str(UUID(int=n)) for n in (1, 2, 3, 4)))
    shadow = Shadow(tmp_path / "v2-shadow", stream.site_id)
    shadow.create()
    monkeypatch.setenv("NETCONSOLE_V2_REPOSITORY_ROOT", str(shadow.root))
    monkeypatch.setenv("NETCONSOLE_V2_SITE_UUID", shadow.site)
    sink = FileReceiptSink(tmp_path / "v2-capture", stream)
    captured = []

    def read(selector, _timeout, _stop):
        assert selector == "fixture_probe"
        captured.append(selector)
        return Capture(FIXTURE, CaptureFormat.PROCESS_OUTPUT_BYTES, TargetRole.PRIMARY)

    def confirm(response):
        receipt = sink.commit(response)
        shadow.record(ObservationEnvelope(
            response.key, receipt.raw, response.capture.format, "c16.test-fping", response.capture.role,
            immutable_metadata_digest({"selector": response.selector}),
        ))
        return receipt

    runs = GroundRunRegistry(ledger, active_data_root=active)
    wiring = GroundV2Wiring(
        DEFAULT_SITE, stream.site_id, CollectionEngine(),
        capture=lambda: CapturePorts(stream, ("fixture_probe",), read, confirm, segment=sink),
        runs=runs,
    )
    app = create_app(RuntimeMode.TEST, paths=PathResolver(data_root=active), frontend_dist=dist, ground_v2_wiring=wiring)
    service = app.state.ground_unattended_application_service

    def no_legacy(*_args, **_kwargs):
        pytest.fail("isolated mode attempted to dispatch a legacy device worker")

    monkeypatch.setattr(service.supervisor, "request", no_legacy)
    monkeypatch.setattr(service.supervisor, "start", no_legacy)
    monkeypatch.setattr(service.supervisor.heartbeat, "start", no_legacy)
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(16)
        port = listener.getsockname()[1]
        api = uvicorn.Server(uvicorn.Config(app, access_log=False, log_level="warning", lifespan="on"))
        thread = Thread(target=api.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 20
            while not api.started and thread.is_alive() and time.monotonic() < deadline:
                time.sleep(.02)
            assert api.started, "FastAPI lifespan did not start"
            yield port, shadow, sink, stream, captured
        finally:
            api.should_exit = True
            thread.join(12)
            assert not thread.is_alive(), "FastAPI lifespan did not stop"
            assert runs.close()


def _assert_raw(server_tuple):
    port, shadow, sink, stream, captured = server_tuple
    assert captured == ["fixture_probe"]
    fixture = sink.replay(ObservationKey(stream, 1)).received.capture.payload
    assert fixture == FIXTURE
    assert sink.verify_seal().confirmed_count == 1
    catalog_path = "/api/v2/sites/" + shadow.site + "/observations/" + "/".join(
        (stream.source_id, stream.session_id, stream.generation_id)
    ) + "/1"
    status, data = request(port, catalog_path)
    assert status == 200
    assert json.loads(data)["byte_length"] == len(FIXTURE)
    assert json.loads(data)["raw_sha256"] == hashlib.sha256(FIXTURE).hexdigest()


def test_built_renderer_and_capture_api_share_real_loopback(server):
    """Verifies asset/API delivery and actual Raw; does not execute JavaScript."""
    port, *_ = server
    status, html = request(port, VIEW)
    assert status == 200
    assets = re.findall(rb'(?:src|href)="(/assets/[^"]+)"', html)
    assert any(path.endswith(b".js") for path in assets)
    for item in assets:
        code, content = request(port, item.decode("ascii"))
        assert code == 200 and content

    status, encoded = request(port, GROUND + "/execution-modes")
    assert status == 200
    capabilities = json.loads(encoded)
    available = {row["mode"]: row for row in capabilities["modes"]}
    assert capabilities["site_id"] == DEFAULT_SITE
    assert not available["STANDARD"]["available"] and available["COLLECT_ONLY"]["can_status"]
    assert not available["OFFLINE_REPLAY"]["available"]
    status, encoded = request(port, GROUND + "/start", {"mode": "COLLECT_ONLY", "expected_site_id": DEFAULT_SITE})
    assert status == 202
    run_id = json.loads(encoded)["run_id"]
    path = GROUND + "/execution-runs/" + run_id + "?mode=COLLECT_ONLY&expected_site_id=" + DEFAULT_SITE
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        code, content = request(port, path)
        assert code == 200
        job = json.loads(content)
        if job["state"] in {"FAILED", "CANCELLED", "COMPLETED"}:
            break
        time.sleep(.02)
    assert job["state"] == "COMPLETED" and job["progress"]["persisted"] == 1
    assert job["progress"]["parsed"] == job["progress"]["projected"] == 0
    _assert_raw(server)


@pytest.fixture
def installed_chromium():
    executable = os.environ.get("NETCONSOLE_C16_CHROMIUM")
    if not executable:
        pytest.skip("no installed Chromium executable selected; no browser was run")
    probe = subprocess.run([executable, "--version"], capture_output=True, timeout=10, check=False)
    if probe.returncode:
        pytest.skip("configured Chromium launcher cannot run its backing executable")
    return executable


def test_optional_actual_browser_clicks_capture(installed_chromium, server):
    node = shutil.which("node")
    renderer = Path(__file__).resolve().parents[1] / "apps" / "desktop_renderer"
    assert node and (renderer / "node_modules" / "@playwright" / "test").exists()
    code = r"""
const { chromium, expect } = require('@playwright/test');
(async () => {
  const browser = await chromium.launch({executablePath: process.argv[1], headless: true,
    args: ['--disable-background-networking', '--disable-component-update', '--disable-sync']});
  try {
    const origin = process.argv[2];
    const ctx = await browser.newContext({serviceWorkers: 'block'});
    await ctx.route('**/*', route => new URL(route.request().url()).origin === origin
      ? route.continue() : route.abort());
    const page = await ctx.newPage();
    const base = '/api/rail-transit/ground-unattended';
    const discovery = page.waitForResponse(r => new URL(r.url()).pathname === base + '/execution-modes' && r.status() === 200);
    await page.goto(origin + '/rail-transit/ground-unattended?tab=execution');
    expect((await (await discovery).json()).site_id).toBe(process.argv[3]);
    await expect(page.getByRole('heading', {name: '地面无人值守 · 执行模式'})).toBeVisible();
    expect(await page.locator('.ground-page').count()).toBe(0);
    await page.getByLabel('运行模式').selectOption('COLLECT_ONLY');
    const status = page.waitForResponse(r => new URL(r.url()).pathname.startsWith(base + '/execution-runs/v2run_')
      && r.status() === 200);
    await page.getByRole('button', {name: '执行所选模式'}).click();
    await status;
    await expect(page.getByRole('status').filter({hasText: 'COMPLETED'})).toBeVisible();
    await expect(page.locator('dt').filter({hasText: /^已确认持久化$/})
      .locator('xpath=following-sibling::dd[1]')).toHaveText('1');
  } finally { await browser.close(); }
})().catch(e => { console.error(e); process.exitCode = 1; });
"""
    subprocess.run(
        [node, "-e", code, installed_chromium, "http://127.0.0.1:" + str(server[0]), DEFAULT_SITE],
        cwd=renderer, check=True, timeout=45,
    )
    _assert_raw(server)
