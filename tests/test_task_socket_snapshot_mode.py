from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from netconsole.backend.api.task_router import router, ws_router
from netconsole.core.paths import PathResolver
from netconsole.services.background_job import BackgroundJob
from netconsole.services.job_center.job_events import finished_event, log_event
from netconsole.services.job_center.task_application_service import (
    TaskApplicationService,
)
from netconsole.services.job_center.worker_protocol import encode_event


def test_task_socket_opt_in_avoids_snapshot_hydration_and_preserves_stream(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = TaskApplicationService(paths=PathResolver(tmp_path), site_name="demo")
    tasks = {f"fixture-{n}": {"count": n, "sample": (f"{n}中" * 10_000)} for n in range(1, 5)}
    for task_id, result in tasks.items():
        service.prepare(BackgroundJob(job_id=task_id, task_type="demo_task"))
        service.mark_running(task_id)
        service.feed_stdout(task_id, encode_event(finished_event(task_id, result)).encode("utf-8"))
        service.complete(task_id, 0)

    live = "fixture-active"
    service.prepare(BackgroundJob(job_id=live, task_type="demo_task"))
    service.mark_running(live)
    expected_results = {**tasks, live: {}}

    calls = 0
    list_tasks = service.list_tasks

    def record_list(*, limit: int):
        nonlocal calls
        calls += 1
        return list_tasks(limit=limit)

    monkeypatch.setattr(service, "list_tasks", record_list)
    app = FastAPI()
    app.state.task_service = service
    app.include_router(ws_router)
    app.include_router(router, prefix="/api")

    def next_task_message(socket) -> str:
        for _ in range(3):
            frame = socket.receive_json()
            if frame["type"] != "heartbeat":
                return frame["payload"]["message"]
        pytest.fail("expected task event, got only heartbeats")

    with TestClient(app) as client:
        with client.websocket_connect("/ws/tasks") as socket:
            original_text = socket.receive_text()
            rich = json.loads(original_text)
        assert {item["id"]: item["result"] for item in rich["payload"]["tasks"]} == expected_results
        assert "snapshot_mode" not in rich["payload"]
        assert calls == 1

        with client.websocket_connect("/ws/tasks?snapshot=metadata-v1") as socket:
            text = socket.receive_text()
            ready = json.loads(text)
            assert ready == {
                "type": rich["type"],
                "time": rich["time"],
                "payload": {"tasks": [], "unicode_probe": rich["payload"]["unicode_probe"], "snapshot_mode": "metadata-v1"},
            }
            assert len(text.encode()) < 180
            assert len(original_text.encode()) > 100_000
            assert calls == 1
            service.events.publish(log_event(live, "实时日志"), source="test")
            assert next_task_message(socket) == "实时日志"

        # Replay immediately after a fresh watermark: both frames must arrive once,
        # in order, even if the hub and persisted event log can see the same event.
        last_sequence = service.last_event_sequence
        inserted = False

        def insert_after_watermark() -> int:
            nonlocal inserted
            watermark = last_sequence()
            if not inserted:
                inserted = True
                service.events.publish(log_event(live, "切换后第一条"), source="test")
                service.events.publish(log_event(live, "切换后第二条"), source="test")
            return watermark

        monkeypatch.setattr(service, "last_event_sequence", insert_after_watermark)
        with client.websocket_connect("/ws/tasks?snapshot=metadata-v1") as socket:
            assert socket.receive_json() == ready
            assert next_task_message(socket) == "切换后第一条"
            assert next_task_message(socket) == "切换后第二条"
        assert calls == 1

        for query in ("?snapshot=next-version", "?snapshot=metadata-v1&snapshot=metadata-v1"):
            with client.websocket_connect("/ws/tasks" + query) as socket:
                fallback = json.loads(socket.receive_text())
                assert fallback["type"] == rich["type"]
                assert fallback["payload"]["unicode_probe"] == rich["payload"]["unicode_probe"]
                assert "snapshot_mode" not in fallback["payload"]
                assert {item["id"]: item["result"] for item in fallback["payload"]["tasks"]} == expected_results
        assert calls == 3
        assert client.get("/api/tasks/fixture-1").json()["result"] == tasks["fixture-1"]
