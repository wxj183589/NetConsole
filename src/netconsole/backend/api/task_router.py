from __future__ import annotations

import asyncio
import collections
import queue

from anyio import CancelScope
from fastapi import APIRouter, HTTPException, Query, Request, WebSocket, WebSocketDisconnect, status

from netconsole.models.api.task import TaskCancelResponse, TaskDTO, TaskEventDTO
from netconsole.models.task_snapshot import TaskSnapshot
from netconsole.models.task_state import TaskState
from netconsole.services.job_center.task_application_service import TaskApplicationService
from netconsole.services.job_center.web_export_event_safety import sanitize_web_export_snapshot


router = APIRouter(tags=["tasks"])
ws_router = APIRouter(tags=["tasks"])


def task_service(request: Request) -> TaskApplicationService:
    return request.app.state.task_service


def task_dto(snapshot: TaskSnapshot) -> TaskDTO:
    snapshot = sanitize_web_export_snapshot(snapshot)
    return TaskDTO(
        id=snapshot.task_id,
        type=snapshot.task_type,
        name=snapshot.task_name,
        status=snapshot.status,
        progress=snapshot.progress,
        stage=snapshot.stage,
        current=snapshot.current,
        total=snapshot.total,
        message=snapshot.message,
        created_time=snapshot.created_time,
        started_time=snapshot.started_time,
        finished_time=snapshot.finished_time,
        updated_time=snapshot.updated_time,
        owner=snapshot.owner,
        device=snapshot.device,
        agent=snapshot.agent,
        result_path=snapshot.result_path,
        error_message=snapshot.error_message,
        result=snapshot.result,
        result_id=snapshot.result_id,
        result_hash=snapshot.result_hash,
        result_summary=snapshot.result_summary,
        source=snapshot.source,
        trigger_source=snapshot.trigger_source,
        parent_task_id=snapshot.parent_task_id,
        retry_of_task_id=snapshot.retry_of_task_id,
        recovery_source=snapshot.recovery_source,
        cancellable=snapshot.source == "local"
        and snapshot.status
        in {
            TaskState.PENDING,
            TaskState.STARTING,
            TaskState.RUNNING,
            TaskState.STOPPING,
        },
    )


@router.get("/tasks", response_model=list[TaskDTO])
def list_tasks(
    request: Request,
    task_status: list[TaskState] | None = Query(default=None, alias="status"),
    limit: int = Query(default=200, ge=1, le=1000),
) -> list[TaskDTO]:
    snapshots = task_service(request).list_tasks(statuses=set(task_status or ()), limit=limit)
    return [task_dto(snapshot) for snapshot in snapshots]


@router.get("/tasks/{task_id}", response_model=TaskDTO)
def get_task(task_id: str, request: Request) -> TaskDTO:
    snapshot = task_service(request).get_task(task_id)
    if snapshot is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="任务不存在")
    return task_dto(snapshot)


@router.get("/tasks/{task_id}/events", response_model=list[TaskEventDTO])
def get_task_events(
    task_id: str,
    request: Request,
    after_sequence: int = Query(default=0, ge=0),
    limit: int = Query(default=500, ge=1, le=2000),
) -> list[TaskEventDTO]:
    service = task_service(request)
    if service.get_task(task_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="任务不存在")
    return [TaskEventDTO.model_validate(event) for event in service.list_events(task_id, after_sequence=after_sequence, limit=limit)]


@router.post("/tasks/{task_id}/cancel", response_model=TaskCancelResponse)
def cancel_task(task_id: str, request: Request) -> TaskCancelResponse:
    service = task_service(request)
    snapshot = service.get_task(task_id)
    if snapshot is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="任务不存在")
    if not service.cancel_task(task_id):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="任务当前不可停止")
    return TaskCancelResponse(id=task_id, status=TaskState.STOPPING, message="已请求停止任务")


@ws_router.websocket("/ws/tasks")
async def task_events_socket(websocket: WebSocket) -> None:
    await websocket.accept()
    service: TaskApplicationService = websocket.app.state.task_service
    subscription = service.events.open_stream()
    metadata_only = websocket.query_params.getlist("snapshot") == ["metadata-v1"]

    def initial_snapshot() -> tuple[int, dict]:
        sequence = service.last_event_sequence()
        # The opt-in client refreshes the scoped list independently. Do not hydrate
        # every historical result merely to notify it that the stream is ready.
        tasks = [] if metadata_only else [task_dto(item).model_dump(mode="json") for item in service.list_tasks(limit=200)]
        return sequence, {
            "type": "snapshot",
            "time": "",
            "payload": {
                "tasks": tasks,
                "unicode_probe": "宁波地铁1号线 · 任务已完成",
                **({"snapshot_mode": "metadata-v1"} if metadata_only else {}),
            },
        }

    async def send_events() -> None:
        last_sequence, snapshot = await asyncio.to_thread(initial_snapshot)
        await websocket.send_json(snapshot)
        heartbeat = 0
        # Realtime envelopes carry no DB sequence, so cross-path dedupe must
        # key on event id across poll rounds: an event delivered by the DB
        # poll can still sit in the subscription queue and would otherwise be
        # replayed on a later round (and vice versa). The stream queue holds
        # at most 1000 undelivered events, so remembering the last 4096 ids
        # is more than enough to cover every replay window.
        sent_ids: set[str] = set()
        sent_order: collections.deque[str] = collections.deque()

        def remember(event_id: str) -> None:
            if not event_id or event_id in sent_ids:
                return
            sent_ids.add(event_id)
            sent_order.append(event_id)
            while len(sent_order) > 4096:
                sent_ids.discard(sent_order.popleft())

        while True:
            try:
                event = await asyncio.to_thread(subscription.get, 0.5)
                event_id = str(event.get("id") or "")
                if event_id not in sent_ids:
                    remember(event_id)
                    await websocket.send_json(event)
            except queue.Empty:
                pass
            events = await asyncio.to_thread(service.list_all_events, after_sequence=last_sequence, limit=500)
            for event in events:
                last_sequence = max(last_sequence, int(event["sequence"]))
                event_id = str(event.get("id") or "")
                if event_id in sent_ids:
                    continue
                remember(event_id)
                await websocket.send_json(event)
            heartbeat += 1
            if heartbeat >= 4:
                heartbeat = 0
                await websocket.send_json({"type": "heartbeat"})
    async def wait_for_disconnect() -> None:
        while (await websocket.receive())["type"] != "websocket.disconnect":
            pass

    sender = asyncio.create_task(send_events())
    receiver = asyncio.create_task(wait_for_disconnect())
    try:
        done, _ = await asyncio.wait({sender, receiver}, return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            task.result()
    except (WebSocketDisconnect, RuntimeError, asyncio.CancelledError):
        return
    finally:
        sender.cancel()
        receiver.cancel()
        subscription.close()
        with CancelScope(shield=True):
            await asyncio.gather(sender, receiver, return_exceptions=True)
