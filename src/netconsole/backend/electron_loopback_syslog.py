"""One explicit local synthetic Syslog job in the isolated development child."""

from __future__ import annotations

import os
import shutil
import socket
from collections.abc import Callable
from contextlib import asynccontextmanager
from datetime import date
from hashlib import sha256
from pathlib import Path
from queue import Queue
from tempfile import mkdtemp
from threading import Event, Lock
from typing import Literal

from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi import Path as RoutePath

from netconsole.application.rail_transit.v2_ground_wiring import (
    CapturePorts,
    GroundV2Wiring,
)
from netconsole.core.site_identity import DEFAULT_SITE
from netconsole.core.v2_collection_engine import (
    CollectionEngine,
    CollectionMode,
    DurableReceipt,
    Received,
)
from netconsole.core.v2_identity_contract import ObservationKey
from netconsole.models.api.ground_unattended import (
    GROUND_V2_RUN_ID_PATTERN,
    GroundActionResponseDTO,
    GroundManagedRunRequestDTO,
    GroundModeRunStatusDTO,
)
from netconsole.services.ground_unattended.application_service import (
    GroundUnattendedError,
)
from netconsole.services.ground_unattended.syslog_runtime import SyslogUdpReceiver
from netconsole.services.ground_unattended.syslog_v2 import (
    SyslogCaptureScope,
    SyslogV2Capture,
)
from netconsole.services.v2_ground_run_registry import GroundRunRegistry
from netconsole.storage.v2_collection_file_raw import FileReceiptSink

_HOST = "127.0.0.1"
_MODE = CollectionMode.COLLECT_ONLY
_RUN = "electron_synthetic_syslog"
_SELECTOR = "syslog_udp_application"
_SAMPLES = (b"<31>NetConsole synthetic Syslog sample 1\r\n", b"<31>NetConsole synthetic Syslog sample 2\r\n")
_API = "/api/rail-transit/ground-unattended"
_NO_STORE = {"Cache-Control": "no-store"}


class _NoLegacyRepository:
    def __getattr__(self, _name: str):
        raise RuntimeError("synthetic capture has no legacy repository")


def _capture(active: Path, site_uuid: str, site: str = DEFAULT_SITE) -> CapturePorts:
    """The endpoint never receives a target, transport, payload or filesystem path."""
    workspace = Path(mkdtemp(prefix="netconsole-syslog-loopback-", dir="/tmp"))
    sender = None
    receiver = None
    registration = None
    expected_sequence = 0

    def close() -> None:
        drained = False
        try:
            if receiver is not None:
                outcome = receiver.stop(timeout_seconds=1.5)
                if not outcome["success"] or not outcome["udp_port_released"]:
                    raise RuntimeError("synthetic Syslog receiver was not drained")
                drained = True
                if registration is not None and (
                    not outcome["data_complete"] or outcome["received_count"] != expected_sequence
                ):
                    raise RuntimeError("synthetic Syslog drain did not account for confirmed ingress")
            else:
                drained = True
        finally:
            if sender is not None:
                sender.close()
            if drained:
                shutil.rmtree(workspace)

    try:
        sender = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sender.bind((_HOST, 0))
        peer = sender.getsockname()
        responses: Queue[tuple[Received, DurableReceipt]] = Queue(maxsize=1)
        receipt_by_key: dict[ObservationKey, DurableReceipt] = {}

        def persist(scope: SyslogCaptureScope, observation: Received) -> DurableReceipt:
            offset = expected_sequence - 1
            if (
                not 0 <= offset < len(_SAMPLES)
                or (scope.peer_ip, scope.peer_port) != peer
                or scope.transport != "UDP" or scope.run_id != _RUN or scope.site_alias != site
                or scope.peer_receive_sequence != expected_sequence
                or observation.key.sequence != expected_sequence
                or observation.key.stream != sink.stream
                or observation.capture.payload != _SAMPLES[offset]
            ):
                raise ValueError("unregistered synthetic Syslog observation")
            receipt = sink.commit(observation)
            responses.put_nowait((observation, receipt))
            return receipt

        receiver = SyslogUdpReceiver(
            repository=_NoLegacyRepository(),
            site_id=site,
            v2_capture=SyslogV2Capture(site, site_uuid, persist, _MODE),
        )
        registration = receiver.start(
            run_id=_RUN, run_date=date.today().isoformat(), active_dir=workspace,
            listen_host=_HOST, listen_port=0, queue_capacity=4, flush_records=1,
            flush_interval_seconds=0.25, event_batch_size=1, event_batch_interval_seconds=0.25,
            tcp_enabled=False,
        )
        if registration is None or registration.address[0] != _HOST:
            raise RuntimeError("synthetic Syslog IPv4 UDP registration was not confirmed")
        stream = registration.stream_for_peer(peer)
        sink = FileReceiptSink(active.parent / "v2-capture", stream)
        sink.register_source_descriptor({
            "synthetic": True, "site_alias": site, "transport": "UDP", "peer_ip": peer[0], "peer_port": peer[1],
        })

        def read(selector: str, remaining: float, stop: Event) -> Received:
            nonlocal expected_sequence
            if selector != _SELECTOR or expected_sequence >= len(_SAMPLES):
                raise ValueError("unregistered synthetic Syslog selector")
            payload = _SAMPLES[expected_sequence]
            expected_sequence += 1
            if sender.sendto(payload, registration.address) != len(payload):
                raise OSError("synthetic Syslog frame was not sent")
            observation, receipt = responses.get(timeout=min(1.5, remaining))
            receipt_by_key[observation.key] = receipt
            # Permit the owner to request stop between finite samples without
            # invalidating the first already confirmed observation.
            stop.wait(min(0.6, remaining))
            return observation

        def confirm(observation: Received) -> DurableReceipt:
            receipt = receipt_by_key.pop(observation.key)
            stored = sink.replay(observation.key)
            if (stored.received, stored.receipt.raw) != (observation, receipt.raw):
                raise ValueError("synthetic Syslog durable readback differs")
            return receipt

        return CapturePorts(stream, (_SELECTOR,) * len(_SAMPLES), read, confirm, segment=sink, close_source=close)
    except BaseException:
        close()
        raise


def _dispatch(call: Callable):
    try:
        return call()
    except GroundUnattendedError as exc:
        raise HTTPException(exc.status_code, {"code": exc.code, "message": exc.message}, headers=_NO_STORE) from exc


def register_synthetic_syslog(
    app: FastAPI, *, active: Path, authority_site: str, requested_alias: object = None,
) -> None:
    """Install only one scoped writer with a bounded managed lifecycle."""
    enrolled_site = DEFAULT_SITE
    if requested_alias is not None:
        key = f"netconsole-syslog-fixture-v1\0{active}\0{authority_site}".encode()
        enrolled_site = "fixture-" + sha256(key).hexdigest()[:24]
        if type(requested_alias) is not str or requested_alias != enrolled_site:
            raise ValueError("Synthetic Syslog alias does not match the enrolled isolate")
    ledger = active.parent / "ground-run-ledger"
    raw = active.parent / "v2-capture"
    if any(os.path.lexists(path) for path in (ledger, raw)):
        raise ValueError("synthetic Syslog requires fresh independent writer storage")
    accepted = Lock()

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        ledger.mkdir(mode=0o700)
        registry = GroundRunRegistry(ledger, active_data_root=active, max_workers=1, max_history=1)
        wiring = GroundV2Wiring(enrolled_site, authority_site, CollectionEngine(), runs=registry,
                                capture=lambda: _capture(active, authority_site, enrolled_site))
        app.state.synthetic_syslog_ports = wiring.ports(enrolled_site)
        try:
            yield
        finally:
            wiring.close()

    app.router.lifespan_context = lifespan

    def scope(site: str) -> None:
        if site != enrolled_site:
            raise HTTPException(409, "synthetic Syslog is not registered for the requested site", headers=_NO_STORE)

    @app.post(_API + "/start", status_code=202)
    def start(body: GroundManagedRunRequestDTO, request: Request) -> GroundActionResponseDTO:
        scope(body.expected_site_id)
        if body.mode is not _MODE or request.query_params:
            raise HTTPException(422, "only the fixed COLLECT_ONLY job is registered", headers=_NO_STORE)
        if not accepted.acquire(blocking=False):
            raise HTTPException(409, "the single synthetic Syslog job was already requested", headers=_NO_STORE)
        return _dispatch(lambda: app.state.synthetic_syslog_ports.collect_only(enrolled_site))

    @app.get(_API + "/execution-runs/{run_id}")
    def status(
        request: Request, response: Response,
        run_id: str = RoutePath(pattern=GROUND_V2_RUN_ID_PATTERN),
        mode: Literal[CollectionMode.COLLECT_ONLY] = Query(),
        expected_site_id: str = Query(min_length=1, max_length=96),
    ) -> GroundModeRunStatusDTO:
        scope(expected_site_id)
        if sorted(key for key, _ in request.query_params.multi_items()) != ["expected_site_id", "mode"]:
            raise HTTPException(422, "expected one site and mode", headers=_NO_STORE)
        response.headers.update(_NO_STORE)
        return _dispatch(lambda: app.state.synthetic_syslog_ports.status(enrolled_site, mode, run_id))

    @app.post(_API + "/execution-runs/{run_id}/stop")
    def stop(
        body: GroundManagedRunRequestDTO, request: Request,
        run_id: str = RoutePath(pattern=GROUND_V2_RUN_ID_PATTERN),
    ) -> GroundModeRunStatusDTO:
        scope(body.expected_site_id)
        if body.mode is not _MODE or request.query_params:
            raise HTTPException(422, "only the fixed COLLECT_ONLY job is registered", headers=_NO_STORE)
        return _dispatch(lambda: app.state.synthetic_syslog_ports.stop(enrolled_site, _MODE, run_id))
