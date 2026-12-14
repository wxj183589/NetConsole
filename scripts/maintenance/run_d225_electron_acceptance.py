"""Run a read-only Electron acceptance probe against an isolated candidate.

The script owns the dev:codex process and its CDP bridge. It does not use
Production, D1211, or any source DataRoot. Site switching is explicitly
ephemeral/read-only and the evidence is written beside the candidate.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import secrets
import socket
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
TEST_ROOT = (REPO_ROOT.parent / "test-data" / "NetConsole").resolve()
CDP_HELPER = REPO_ROOT / "scripts" / "dev" / "d225_cdp.mjs"


class ElectronAcceptanceError(RuntimeError):
    """Raised when the owned Electron probe cannot complete safely."""


def _guard(path: Path, *, must_exist: bool = False) -> Path:
    resolved = path.resolve(strict=must_exist)
    if not resolved.is_relative_to(TEST_ROOT):
        raise ElectronAcceptanceError(f"path is outside isolated test root: {resolved}")
    if any(part.casefold() == "netconsoledata-1211" for part in resolved.parts):
        raise ElectronAcceptanceError("D1211 is outside Electron acceptance scope")
    if resolved == Path("D:/NetConsoleData").resolve() or resolved == Path("D:/NetConsoleData-dev").resolve():
        raise ElectronAcceptanceError("protected DataRoot is outside Electron acceptance scope")
    return resolved


def _port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _stop_owned_tree(process: subprocess.Popen[str]) -> None:
    if process.poll() is not None:
        return
    # The dev supervisor owns Vite, Electron and Backend descendants.  A
    # process-tree stop is scoped to this exact PID; stopping only the parent
    # leaves Electron's single-instance Tray process alive on Windows.
    subprocess.run(
        ["taskkill", "/PID", str(process.pid), "/T", "/F"],
        check=False,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


def _wait_cdp(
    port: int,
    process: subprocess.Popen[str],
    renderer_port: int,
    target_report: Path | None = None,
    timeout: float = 90.0,
) -> None:
    deadline = time.monotonic() + timeout
    last_error = ""
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise ElectronAcceptanceError(f"Electron dev process exited with {process.returncode}: {last_error}")
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=2) as response:
                targets = json.load(response)
            renderer_prefix = f"http://127.0.0.1:{renderer_port}/"
            if any(
                item.get("type") == "page" and str(item.get("url", "")).startswith(renderer_prefix)
                for item in targets
            ):
                if target_report is not None:
                    target_report.write_text(json.dumps(targets, ensure_ascii=False, indent=2), encoding="utf-8")
                return
        except (OSError, urllib.error.URLError, json.JSONDecodeError) as exc:
            last_error = str(exc)
        time.sleep(0.5)
    raise ElectronAcceptanceError(f"Electron CDP did not become ready: {last_error}")


def _cdp(bridge: subprocess.Popen[str], *, port: int, expression: str = "", method: str = "", params: dict[str, Any] | None = None) -> Any:
    request = {"port": port}
    if method:
        request.update({"method": method, "params": params or {}})
    else:
        request["expression"] = expression
    assert bridge.stdin is not None and bridge.stdout is not None
    bridge.stdin.write(json.dumps(request, ensure_ascii=False) + "\n")
    bridge.stdin.flush()
    line = bridge.stdout.readline()
    if not line:
        raise ElectronAcceptanceError("CDP bridge exited without a response")
    response = json.loads(line)
    if not response.get("ok"):
        raise ElectronAcceptanceError(str(response.get("error") or response))
    result = response.get("result") or {}
    if method:
        return result.get("result", result)
    return (result.get("result") or {}).get("value")


def _probe(
    bridge: subprocess.Popen[str],
    cdp_port: int,
    site_id: str,
    evidence: Path,
    switch_sites: list[str] | None = None,
) -> dict[str, Any]:
    runtime = _cdp(bridge, port=cdp_port, expression="(async()=>await window.netconsoleDesktop.getRuntimeConfig())()")
    if not isinstance(runtime, dict) or not runtime.get("apiBaseUrl") or not runtime.get("apiToken"):
        raise ElectronAcceptanceError(f"Electron runtime bridge is incomplete: {runtime}")

    api_base = str(runtime["apiBaseUrl"])
    token = str(runtime["apiToken"])
    api_expression = """(async (base, token, site) => {
      const paths = [
        '/api/health',
        '/api/v1/sites/active',
        '/api/v1/sites',
        '/api/tasks?limit=50',
        '/api/device-management/devices?page=1&page_size=1',
        '/api/rail-transit/ground-unattended/history?page=1&page_size=10',
        '/api/ac-management/mesh-links/summary',
        '/api/rail-transit/mesh-analysis/profiles',
        '/api/rail-transit/ground-unattended/history-v2/archive/metadata'
      ];
      const result = {};
      for (const path of paths) {
        const response = await fetch(base + path, { headers: { 'X-NetConsole-Session': token } });
        const text = await response.text();
        let body;
        try { body = JSON.parse(text); } catch { body = { text: text.slice(0, 200) }; }
        result[path] = { status: response.status, body };
      }
      const list = result['/api/device-management/devices?page=1&page_size=1'];
      const listBody = list?.body || {};
      const listRows = Array.isArray(listBody?.items)
        ? listBody.items
        : Array.isArray(listBody?.devices)
          ? listBody.devices
          : Array.isArray(listBody?.data)
            ? listBody.data
            : Array.isArray(listBody?.data?.items)
              ? listBody.data.items
              : [];
      const first = listRows[0] || {};
      const firstUuid = first.device_uuid || first.uuid || first.id || '';
      const safeFields = ['device_uuid', 'uuid', 'id', 'name', 'system_name', 'primary_address', 'mac_address', 'device_type', 'device_vendor', 'serial_number'];
      const safeDevice = Object.fromEntries(safeFields.filter(key => first[key] !== undefined).map(key => [key, first[key]]));
      const credentialKeys = ['ssh_enabled', 'ssh_port', 'ssh_username', 'ssh_password', 'username', 'password'];
      const requestJson = async path => {
        const response = await fetch(base + path, { headers: { 'X-NetConsole-Session': token } });
        const body = await response.json().catch(() => null);
        return { status: response.status, body };
      };
      const sectionSummary = value => {
        const body = value?.body || {};
        const rows = Array.isArray(body?.items) ? body.items : Array.isArray(body?.data) ? body.data : [];
        const detail = typeof body?.detail === 'string' ? body.detail.slice(0, 160) : null;
        return { status: value?.status, total: body?.total ?? rows.length, item_count: rows.length, keys: Object.keys(body || {}), error: value?.status >= 400 ? detail : null };
      };
      const detail = firstUuid ? await requestJson('/api/device-management/devices/' + encodeURIComponent(firstUuid)) : { status: null, body: null };
      const overview = firstUuid ? await requestJson('/api/device-management/devices/' + encodeURIComponent(firstUuid) + '/overview') : { status: null, body: null };
      const interfaces = firstUuid ? await requestJson('/api/device-management/devices/' + encodeURIComponent(firstUuid) + '/interfaces?page=1&page_size=5') : { status: null, body: null };
      const optical = firstUuid ? await requestJson('/api/device-management/devices/' + encodeURIComponent(firstUuid) + '/transceivers?page=1&page_size=5') : { status: null, body: null };
      const lldp = firstUuid ? await requestJson('/api/device-management/devices/' + encodeURIComponent(firstUuid) + '/lldp?page=1&page_size=5') : { status: null, body: null };
      const business = firstUuid ? await requestJson('/api/device-management/devices/' + encodeURIComponent(firstUuid) + '/business-associations?page=1&page_size=5') : { status: null, body: null };
      const detailObjects = [detail.body, overview.body].filter(Boolean);
      const exposedCredentialKeys = [...new Set(detailObjects.flatMap(value => credentialKeys.filter(key => Object.prototype.hasOwnProperty.call(value, key) || Object.prototype.hasOwnProperty.call(value?.device || {}, key))))];
      result.device_business_probe = {
        list_status: list?.status,
        total: listBody?.total ?? listRows.length,
        first_device: safeDevice,
        detail_status: detail.status,
        overview_status: overview.status,
        exposed_credential_keys: exposedCredentialKeys,
        interfaces: sectionSummary(interfaces),
        optical: sectionSummary(optical),
        lldp: sectionSummary(lldp),
        business: sectionSummary(business),
      };
      const relay = await requestJson('/api/v1/sites/' + encodeURIComponent(site) + '/ssh-relay');
      const relayBody = relay.body || {};
      result.site_ssh_relay = {
        status: relay.status,
        keys: Object.keys(relayBody),
        enabled: relayBody.enabled ?? relayBody.ssh_relay_enabled ?? null,
        host_present: Boolean(relayBody.host || relayBody.ssh_relay_host),
        port_present: Boolean(relayBody.port || relayBody.ssh_relay_port),
        username_present: Boolean(relayBody.username || relayBody.ssh_relay_username),
        secret_values_recorded: false,
      };
      return result;
    })(%s, %s, %s)""" % (json.dumps(api_base), json.dumps(token), json.dumps(site_id))
    api = _cdp(bridge, port=cdp_port, expression=api_expression)
    if not isinstance(api, dict):
        raise ElectronAcceptanceError(f"Electron API probe returned invalid payload: {api}")

    def active_site() -> str:
        body = api.get("/api/v1/sites/active", {}).get("body", {})
        return str(
            body.get("site_id")
            or body.get("active_site_id")
            or body.get("id")
            or body.get("directory_name")
            or ""
        )

    initial_site = active_site()
    if initial_site != site_id:
        active_result = api.get("/api/v1/sites/active", {})
        raise ElectronAcceptanceError(
            f"active site mismatch: expected {site_id}, got {initial_site}; response={active_result}"
        )

    switches: list[dict[str, Any]] = []
    selected_switch_sites = switch_sites if switch_sites is not None else ["ningbo12", "hzl10"]
    for target in selected_switch_sites:
        switch_expression = """(async (base, token, target) => {
          const response = await fetch(base + '/api/v1/sites/' + encodeURIComponent(target) + '/activate', {
            method: 'POST', headers: { 'Content-Type': 'application/json', 'X-NetConsole-Session': token },
            body: JSON.stringify({ confirmed: true })
          });
          return { status: response.status, body: await response.json().catch(() => null) };
        })(%s, %s, %s)""" % (json.dumps(api_base), json.dumps(token), json.dumps(target))
        switches.append({"target": target, "result": _cdp(bridge, port=cdp_port, expression=switch_expression)})
        readback = _cdp(bridge, port=cdp_port, expression="(async (base, token) => { const r=await fetch(base+'/api/v1/sites/active',{headers:{'X-NetConsole-Session':token}}); return {status:r.status,body:await r.json()}; })(%s,%s)" % (json.dumps(api_base), json.dumps(token)))
        switches[-1]["readback"] = readback
        readback_body = readback.get("body", {}) if isinstance(readback, dict) else {}
        readback_site = str(
            readback_body.get("site_id")
            or readback_body.get("active_site_id")
            or readback_body.get("id")
            or readback_body.get("directory_name")
            or ""
        )
        switches[-1]["site_match"] = readback_site == target
        probe_expression = """(async (base, token) => {
          const r = await fetch(base + '/api/device-management/devices?page=1&page_size=1&work_scope_status=all', {
            headers: { 'X-NetConsole-Session': token }
          });
          const body = await r.json().catch(() => ({}));
          const first = Array.isArray(body?.items) ? body.items[0] || {} : {};
          return {
            status: r.status,
            site_name: body?.site_name || '',
            total: body?.total ?? 0,
            first_device_uuid: first.device_uuid || first.uuid || first.id || ''
          };
        })(%s,%s)""" % (json.dumps(api_base), json.dumps(token))
        switches[-1]["device_probe"] = _cdp(
            bridge, port=cdp_port, expression=probe_expression
        )

    routes = [
        "/tasks",
        "/network/devices",
        "/rail-transit/infrastructure",
        "/ac-management",
        "/rail-transit/ap-design",
        "/rail-transit/ground-unattended",
        "/rail-transit/ground-unattended-replay",
        "/rail-transit/syslog",
        "/rail-transit/mesh-analysis",
        "/rail-transit/online-mr-analysis",
        "/rail-transit/history-v2",
    ]
    route_results: list[dict[str, Any]] = []
    for route in routes:
        expression = """(async (target) => {
          history.pushState({}, '', target); window.dispatchEvent(new PopStateEvent('popstate'));
          await new Promise(resolve => setTimeout(resolve, 2000));
          const body = document.body?.innerText || '';
          return { path: location.pathname, title: document.title, app: !!document.querySelector('#app'), body_preview: body.slice(0, 240) };
        })(%s)""" % json.dumps(route)
        route_results.append({"requested": route, "result": _cdp(bridge, port=cdp_port, expression=expression)})

    resolutions: list[dict[str, Any]] = []
    for width, height in ((1920, 1080), (2560, 1440)):
        _cdp(bridge, port=cdp_port, method="Emulation.setDeviceMetricsOverride", params={"width": width, "height": height, "deviceScaleFactor": 1, "mobile": False})
        screenshot = _cdp(bridge, port=cdp_port, method="Page.captureScreenshot", params={"format": "png", "fromSurface": True})
        encoded = screenshot.get("data") if isinstance(screenshot, dict) else None
        screenshot_path = evidence / f"electron-{width}x{height}.png"
        if encoded:
            screenshot_path.write_bytes(base64.b64decode(encoded))
        resolutions.append({"width": width, "height": height, "content_viewport_probe": True, "screenshot": str(screenshot_path)})

    switch_failures = [
        item
        for item in switches
        if not item.get("site_match")
        or int((item.get("result") or {}).get("status") or 0) != 200
        or int((item.get("device_probe") or {}).get("status") or 0) != 200
    ]
    return {
        "status": "FAIL" if switch_failures else "PASS_PARTIAL",
        "site_id": site_id,
        "runtime": {"api_base_url": api_base, "api_token_present": bool(token)},
        "initial_api": api,
        "site_switches": switches,
        "site_switch_sequence": [site_id, *selected_switch_sites],
        "site_switch_failures": switch_failures,
        "routes": route_results,
        "resolutions": resolutions,
        "page_level_scope": "route-mounted-and-screenshot-probed; business actions requiring live devices not exercised",
    }


def run(
    data_root: Path,
    site_id: str,
    evidence: Path,
    switch_sites: list[str] | None = None,
) -> dict[str, Any]:
    data_root = _guard(data_root, must_exist=True)
    evidence = _guard(evidence)
    if evidence.exists():
        raise ElectronAcceptanceError(f"evidence directory already exists: {evidence}")
    if not (data_root / "config" / "application.json").is_file():
        raise ElectronAcceptanceError("candidate application.json is missing")
    evidence.mkdir(parents=True)
    node = os.environ.get("NODE", "node")
    cdp_port = _port()
    dev_port = _port()
    backend_port = _port()
    session_token = secrets.token_urlsafe(32)
    environment = os.environ.copy()
    environment.update(
        {
            "NETCONSOLE_DATA_ROOT": str(data_root),
            "NETCONSOLE_GROUND_ARCHIVE_ROOT": str(data_root),
            "NETCONSOLE_RUNTIME_MODE": "test",
            "NETCONSOLE_STORAGE_MODE": "isolated_test",
            "NETCONSOLE_DEV_MODE": "1",
            "NETCONSOLE_ACTIVE_SITE_ID": site_id,
            "NETCONSOLE_ACTIVE_SITE_MODE": "bootstrap",
            "NETCONSOLE_COLLECTION_MODE": "disabled",
            "NETCONSOLE_PLAYBACK_MODE": "enabled",
            "NETCONSOLE_SITE_DATA_MODE": "read_only",
            "NETCONSOLE_SITE_SWITCH_MODE": "ephemeral_read_only",
            "NETCONSOLE_DEV_REAL_DATA": "1",
            "NETCONSOLE_DEV_PORT": str(dev_port),
            "NETCONSOLE_DEV_BACKEND_PORT": str(backend_port),
            "NETCONSOLE_DEVTOOLS_PORT": str(cdp_port),
            "NETCONSOLE_DEV_SESSION_TOKEN": session_token,
            "NETCONSOLE_PYTHON": str(REPO_ROOT / ".venv" / "Scripts" / "python.exe"),
        }
    )
    environment.pop("NETCONSOLE_DEV_REAL_DATA_ROOT", None)
    environment.pop("NETCONSOLE_DEV_REAL_SITE_ID", None)
    for name in (
        "NETCONSOLE_ELECTRON_SMOKE_TEST",
        "NETCONSOLE_ELECTRON_TASK_CENTER_SMOKE",
        "NETCONSOLE_ELECTRON_WORKSPACE_TRAY_SMOKE",
    ):
        environment.pop(name, None)
    log_path = evidence / "electron-dev.log"
    with log_path.open("w", encoding="utf-8") as log:
        process = subprocess.Popen(
            [node, "scripts/dev.mjs", "--codex", "--isolated-test-data", str(data_root)],
            cwd=REPO_ROOT / "apps" / "desktop_electron",
            env=environment,
            stdout=log,
            stderr=subprocess.STDOUT,
            text=True,
            creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
        )
        bridge: subprocess.Popen[str] | None = None
        try:
            _wait_cdp(cdp_port, process, dev_port, evidence / "cdp-targets.json")
            bridge = subprocess.Popen(
                [node, str(CDP_HELPER)],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            result = _probe(bridge, cdp_port, site_id, evidence, switch_sites=switch_sites)
            result.update({"candidate_root": str(data_root), "evidence_root": str(evidence), "ports": {"cdp": cdp_port, "vite": dev_port, "backend": backend_port}, "source_mutation": "NONE"})
            (evidence / "acceptance.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
            return result
        finally:
            if bridge is not None and bridge.poll() is None:
                bridge.terminate()
                try:
                    bridge.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    bridge.kill()
            _stop_owned_tree(process)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--site-id", required=True)
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument(
        "--switch-site",
        action="append",
        default=None,
        help="explicit read-only site switch target; repeat to exercise A->B->A",
    )
    args = parser.parse_args(argv)
    try:
        result = run(args.data_root, args.site_id, args.evidence, switch_sites=args.switch_site)
    except (ElectronAcceptanceError, OSError, subprocess.SubprocessError) as exc:
        print(json.dumps({"status": "BLOCKED", "reason": str(exc)}, ensure_ascii=False))
        return 2
    print(json.dumps({"status": result["status"], "site_id": result["site_id"], "routes": len(result["routes"]), "resolutions": len(result["resolutions"])}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
