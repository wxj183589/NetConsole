"""The Windows Ground stop must leave independent same-site History readable."""

from concurrent.futures import ThreadPoolExecutor, TimeoutError
from contextlib import closing, contextmanager
import json
from queue import Queue
import socket
import subprocess
import sys
from threading import Thread

import pytest

from netconsole.backend.v2_product_runtime_syslog import syslog_listener_revision
from netconsole.services.local_network_services.syslog_listener_config import SyslogListenerConfig
from netconsole.storage.v2_catalog_operator_receipt import read_fixed_catalog_selection
from test_v2_product_cross_source_managed_drain import (
    _API, _GROUND, _HTTP_HEADERS, _LLDP, _PAYLOAD, _PORTS, _SWITCH_ID,
    _await, _port, _request, _running, _seed, _serve,
    control_temp, route_runtime, windows_control,  # noqa: F401
)


def _serve_paused_archive(operator, renderer, resources):
    from netconsole.application.rail_transit import v2_persistent_syslog_history as history

    read = history._read_held_segment_evidence
    entered = operator.parent / "archive-read-entered"
    resume = operator.parent / "archive-read-resume"

    def pause_first(root, run, held, slot, witness):
        if slot.segment_id == 1 and not entered.exists():
            entered.touch(exist_ok=False)
            _await(resume.is_file, timeout=4)
        return read(root, run, held, slot, witness)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(history, "_read_held_segment_evidence", pause_first)
        return _serve(operator, renderer, resources, None)


@contextmanager
def _paused_archive_backend(operator, renderer, env, resources):
    entry = (
        "from pathlib import Path; import sys; "
        "from test_v2_product_syslog_archive_gate import _serve_paused_archive; "
        f"raise SystemExit(_serve_paused_archive(Path(sys.argv[1]), Path(sys.argv[2]), {resources!r}))"
    )
    events = Queue()
    stderr = operator.parent / "paused-archive.log"
    with stderr.open("w", encoding="utf-8") as log, subprocess.Popen(
        [sys.executable, "-B", "-c", entry, str(operator), str(renderer)], env=env,
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log, text=True, encoding="utf-8",
    ) as child:
        def pump():
            for line in child.stdout:
                events.put(json.loads(line))
            events.put(None)

        reader = Thread(target=pump, daemon=True)
        reader.start()
        try:
            wire = {"schema": 1, "profile": "persistent-readonly", "operator_directory": str(operator),
                    "session_token": _HTTP_HEADERS["x-netconsole-session"], "launch_id": "b" * 32}
            child.stdin.write(json.dumps(wire) + "\n")
            child.stdin.flush()
            event = events.get(timeout=25)
            assert event and event["event"] == "listening", event
            yield event
            child.stdin.close()
            assert child.wait(timeout=15) == 0
            assert events.get(timeout=5) == {"event": "closed"}
        except Exception as exc:
            exc.add_note(stderr.read_text(encoding="utf-8"))
            raise
        finally:
            if child.poll() is None:
                child.kill()
                child.wait(timeout=10)
            reader.join(timeout=2)


@windows_control
def test_retired_syslog_archive_keeps_same_site_quick_ping_history_readable(control_temp, route_runtime):  # noqa: F811
    source, _ = route_runtime
    site_id = str(source.site_id)
    with closing(source._open("static")) as db:
        switch_address, = db.execute(
            "SELECT address_id FROM management_addresses WHERE device_id=? AND role='PRIMARY'", (_SWITCH_ID,),
        ).fetchone()
    ping_device = source.register_device("Synthetic Quick Ping", kind="mr")
    ping_address = source.register_management_address(ping_device, "PRIMARY", "192.0.2.12")
    ping = {"device_id": str(ping_device), "address_id": str(ping_address)}
    config = SyslogListenerConfig("127.0.0.1", _port(), False, True)
    source.set_syslog_settings(bind_address=config.address, port=config.port, tcp_enabled=False, udp_enabled=True)
    operator, renderer, env, site = _seed(control_temp, source)
    control = read_fixed_catalog_selection(operator).location.directory
    resources = ((_SWITCH_ID, switch_address),)
    switch = {"device_id": str(_SWITCH_ID), "address_id": str(switch_address),
              "role": "PRIMARY", "address": "192.0.2.33"}
    plan = {"quick_ping_targets": [], "heartbeat_targets": [], "mr_mesh_targets": [], "syslog": True,
            "period_seconds": 3600, "switch_targets": [switch | {"operation": op} for op in (_LLDP, _PORTS)]}
    revision = {"syslog_revision": syslog_listener_revision(source.site_id, config)}

    def query(event, method, path, body=None, *, params=None):
        return _request(event, method, path, {"site_id": site_id, "launch_id": event["launch_id"]} | (params or {}),
                        body, _HTTP_HEADERS)

    def journal():
        return [json.loads(path.read_bytes()) for path in sorted(control.glob("unattended-resident-plan-*.json"))
                if ".stage-" not in path.name]

    def history(event):
        status, page = _request(event, "GET", _API + "/tasks/history", {
            "site_id": site_id, "requested_launch_id": event["launch_id"],
            "operation": "QUICK_PING", "role": "PRIMARY", **ping,
        }, headers=_HTTP_HEADERS, expect_no_store=True)
        assert status == 200, page
        item, = page["items"]
        assert (item["state"], item["outcome"], item["fact_count"]) == ("COMPLETED", "OBSERVED", 3), item
        return item

    pending = ["START_PENDING", "ACTIVE", "STOP_REQUESTED"]
    with _running(operator, renderer, env, resources, "during-drain") as (child, _, first):
        assert query(first, "PUT", _GROUND + "/plan", {"plan": plan, "expected_revision": None} | revision)[0] == 200
        assert query(first, "POST", _GROUND + "/start", plan | revision)[0] == 202
        _await((control_temp / "switch-boundary").is_file)
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
            for seq in range(65):
                sender.sendto(_PAYLOAD + f" {seq}".encode(), (config.address, config.port))
        _await(lambda: query(first, "GET", _API + "/syslog/status")[1]["traffic"]["UDP"]["raw_confirmed_records"] == 65)
        run = str(journal()[-1]["switch_syslog_run_id"])
        status, stopped = query(first, "POST", f"{_GROUND}/syslog-runs/{run}/stop", params={"session_id": run})
        assert status == 200 and stopped["archive_confirmed"], stopped
        assert query(first, "POST", _API + "/quick-ping/start", ping)[0] == 200
        (control_temp / "release-switch").touch()
        _await((control_temp / "switch-dispatched").is_file)
        child.kill()
        assert child.wait(timeout=10) != 0

    assert [record["action"] for record in journal()] == pending
    close = site / "raw" / "syslog" / f"run-{run}-session-{run}-stream-{run}" / "run.closed"
    with close.open("r+b") as unpinned:
        assert int(json.load(unpinned)["segments"]) >= 2
    close_proof = control / f"syslog-runtime-site-{site_id}-run-{run}-{first['launch_id']}-closed.proof"
    assert close_proof.is_file()
    with _paused_archive_backend(operator, renderer, env, resources) as cold:
        assert cold["launch_id"] != first["launch_id"]
        baseline = history(cold)
        with ThreadPoolExecutor(max_workers=2) as pool:
            stop = pool.submit(query, cold, "POST", _GROUND + "/stop")
            try:
                _await((control_temp / "archive-read-entered").is_file)
                assert len(list(control.glob("resident-switch-syslog-retired-*.proof"))) == 1
                for path in (close, close_proof):
                    with pytest.raises(PermissionError), path.open("r+b"):
                        pass
                read = pool.submit(history, cold)
                try:
                    assert read.result(timeout=2.5) == baseline
                except TimeoutError as exc:
                    raise AssertionError("Quick Ping History waited for the paused Syslog Raw read") from exc
                assert not stop.done()
                assert [record["action"] for record in journal()] == pending
            finally:
                (control_temp / "archive-read-resume").touch()
            status, response = stop.result(timeout=7)
        assert (status, response["state"]) == (200, "DRAINED"), response
        assert history(cold) == baseline
    assert [record["action"] for record in journal()] == [*pending, "REVOKED"]
