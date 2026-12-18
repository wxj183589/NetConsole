"""Pinned C06 Syslog application bytes to versioned isolated History, no network."""

from __future__ import annotations

import ipaddress
import json
import logging
import os
import re
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from threading import Event
from uuid import UUID, uuid5

from netconsole.core.v2_collection_engine import (
    CollectionEngine, CollectionIssue, CollectionMode, CollectionProgress, Limits, Received, VerifiedReplay,
)
from netconsole.core.v2_identity_contract import (
    CaptureFormat, ObservationEnvelope, ObservationKey, RawObject, TargetRole, _hash, _num, immutable_metadata_digest,
)
from netconsole.core.v2_projection_dispatch import DispatchStats, ProjectionDispatcher, Ticket
from netconsole.models.api.ground_unattended import GroundReplayPreflightDTO
from netconsole.repositories.v2_shadow import FactKind, Shadow
from netconsole.services.ground_unattended.syslog_v2 import SYSLOG_V2_MAX_PAYLOAD, SyslogCaptureScope
from netconsole.services.local_network_services.protocols import parse_syslog_record
from netconsole.storage.v2_collection_file_raw import FileReceiptSink
from netconsole.storage.v2_single_transfer_adoption import inspect_single_published

PROFILE = "ground.syslog.application.v1"
PARSER = "ground.syslog.event.v1"
_PARSER_ID = "ground.syslog.event"
_PARSER_VERSION = "v1"
_PARSER_LIMIT = 2048  # Product parser's source byte limit. This version refuses silent truncation.
_PRI = re.compile(rb"^<([0-9]{1,3})>")
_LOG = logging.getLogger(__name__)
_EVENT_FIELDS = frozenset((
    "format", "message", "priority", "facility", "severity", "reported_hostname", "reported_app_name",
    "reported_time_text", "source_time", "source_timezone", "excluded_terminal_bytes",
))


@dataclass(frozen=True, slots=True)
class SyslogReplayPin:
    """Independent caller-supplied scope and bytes pin, never guessed from the message."""

    observation: ObservationKey
    scope: SyslogCaptureScope
    expected_sha256: str
    expected_length: int
    host_received_ns: int

    def __post_init__(self) -> None:
        if type(self.observation) is not ObservationKey or type(self.scope) is not SyslogCaptureScope:
            raise ValueError("explicit trusted Syslog observation and capture scope required")
        _hash(self.expected_sha256)
        _num(self.expected_length, 0)
        if (
            self.expected_length > SYSLOG_V2_MAX_PAYLOAD
            or type(self.host_received_ns) is not int or not 0 <= self.host_received_ns < (1 << 63)
        ):
            raise ValueError("invalid Syslog length or receipt clock")
        scope = self.scope
        if (
            scope.transport not in ("TCP", "UDP")
            or type(scope.peer_ip) is not str
            or type(scope.peer_port) is not int or not 0 <= scope.peer_port <= 65535
            or type(scope.site_alias) is not str or not scope.site_alias.strip() or len(scope.site_alias) > 256
            or type(scope.run_id) is not str or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}", scope.run_id)
            or type(scope.receive_time) is not str or len(scope.receive_time) > 64
        ):
            raise ValueError("invalid pinned C06 origin")
        _num(scope.peer_receive_sequence)
        if datetime.fromisoformat(scope.receive_time).utcoffset() is None:
            raise ValueError("captured local receipt timestamp requires its recorded offset")
        stream = self.observation.stream
        namespace = UUID(stream.site_id)
        peer = str(ipaddress.ip_address(scope.peer_ip))
        source = uuid5(namespace, json.dumps(
            ["netconsole.syslog.peer.application.v1", scope.transport, peer, scope.peer_port],
            separators=(",", ":"),
        ))
        session = uuid5(namespace, "netconsole.ground-syslog.session.v1:" + scope.run_id)
        if stream.source_id != str(source) or stream.session_id != str(session):
            raise ValueError("pinned peer or capture run does not match C06 stream")


def validate_syslog_observation(p: SyslogReplayPin, item: Received, observed: RawObject) -> RawObject:
    """Validate origin/byte pins before adoption and again on replay."""
    raw = RawObject(p.observation.stream.site_id, p.expected_sha256, p.expected_length)
    if observed != raw or (
        item.key != p.observation or item.capture.format is not CaptureFormat.SYSLOG_APPLICATION_BYTES
        or item.capture.role is not TargetRole.UNKNOWN or item.attempt != 1
        or item.selector != "syslog_" + p.scope.transport.lower() + "_application"
        or item.host_received_ns != p.host_received_ns
    ):
        raise ValueError("Syslog raw digest, typed selector or immutable receipt pin mismatch")
    return raw


def _payload_fields(payload: bytes) -> dict:
    # The product's existing pure parser removes these terminal bytes and
    # contains defensive limits/defaults. Keep Raw untouched; decline an
    # interpretation that would silently exceed its length cap.
    trimmed = payload.rstrip(b"\x00\r\n")
    if not trimmed or len(trimmed) > _PARSER_LIMIT:
        raise ValueError("empty or oversized Syslog parser input")
    literal = trimmed.decode("utf-8", errors="strict")
    match = _PRI.match(trimmed)
    priority = int(match.group(1)) if match is not None else None
    if (trimmed.startswith(b"<") and priority is None) or (priority is not None and priority > 191):
        raise ValueError("invalid reported Syslog priority")
    parsed = parse_syslog_record(payload)
    if parsed["raw"] != literal or parsed["format"] not in ("rfc5424", "rfc3164", "unstructured"):
        raise ValueError("unsupported or rewritten Syslog parser input")
    structured = parsed["format"] != "unstructured"
    if structured:
        # Exactly at the cap the product parser's output cannot distinguish
        # a complete field from a clipped one, so reject rather than guess.
        if any(len(parsed[k]) >= cap for k, cap in (("timestamp", 64), ("hostname", 255),
                                                    ("app_name", 128), ("message", 1500))):
            raise ValueError("ambiguous product parser field truncation")
        message = parsed["message"]
    else:
        # The product's unstructured fallback treats the first token as a
        # hostname. There is no such evidence in an unstructured message.
        message = literal[match.end():] if match is not None else literal
        if len(message) > 1500:
            raise ValueError("unstructured Syslog text exceeds supported interpretation")
    return {
        "format": parsed["format"],
        "message": message,
        "priority": priority,
        "facility": parsed["facility"] if priority is not None else None,
        "severity": parsed["severity"] if priority is not None else None,
        "reported_hostname": parsed["hostname"] if structured and parsed["hostname"] not in ("", "-") else None,
        "reported_app_name": parsed["app_name"] if structured and parsed["app_name"] not in ("", "-") else None,
        "reported_time_text": parsed["timestamp"] if structured and parsed["timestamp"] not in ("", "-") else None,
        # No host-year, device timezone, normalization or inferred device ID.
        "source_time": None,
        "source_timezone": None,
        "excluded_terminal_bytes": len(payload) - len(trimmed),
    }


@dataclass(frozen=True, slots=True)
class PublishedSyslogEvent:
    observation: ObservationKey
    scope: SyslogCaptureScope
    host_received_ns: int
    fact: dict[str, str | int | None]


class SyslogHistoryReplay:
    """One verified C06 observation; owns neither a listener nor a current-status projector."""

    def __init__(self, sink: FileReceiptSink, shadow: Shadow, pin: SyslogReplayPin, *,
                 active_root_pin: Path | None = None, receipt_order_pin: str | None = None) -> None:
        if type(sink) is not FileReceiptSink or type(shadow) is not Shadow or type(pin) is not SyslogReplayPin:
            raise ValueError("explicit isolated Raw, History and external Syslog pin required")
        if sink.stream != pin.observation.stream or shadow.site != sink.stream.site_id:
            raise ValueError("Syslog replay scope mismatch")
        self._sink, self._shadow, self._pin = sink, shadow, pin
        self._active_root_pin = active_root_pin
        if receipt_order_pin is not None:
            _hash(receipt_order_pin)
        self._receipt_order_pin = receipt_order_pin

    def _require_receiver(self) -> None:
        if self._active_root_pin is not None and os.environ.get("NETCONSOLE_DATA_ROOT") != str(self._active_root_pin):
            raise ValueError("Syslog transfer belongs to another active receiver run")

    @property
    def scope(self) -> tuple[str, str]:
        return self._pin.scope.site_alias, self._pin.observation.stream.site_id

    def _read(self, *, inspect_only: bool = False) -> tuple[VerifiedReplay, ObservationEnvelope]:
        self._require_receiver()
        p = self._pin
        if self._receipt_order_pin is not None:
            verified = inspect_single_published(
                self._sink, p.observation, RawObject(p.observation.stream.site_id, p.expected_sha256, p.expected_length),
                self._receipt_order_pin,
            )
        else:
            verified = (self._sink.inspect_receipt(p.observation, max_bytes=p.expected_length)
                        if inspect_only else self._sink.replay(p.observation))
        item = verified.received
        if verified.receipt.key != p.observation:
            raise ValueError("Syslog durable receipt key mismatch")
        raw = validate_syslog_observation(p, item, verified.receipt.raw)
        metadata = immutable_metadata_digest(dict(
            profile=PROFILE, product_site=p.scope.site_alias, product_run=p.scope.run_id,
            transport=p.scope.transport, peer_ip=str(ipaddress.ip_address(p.scope.peer_ip)),
            peer_port=p.scope.peer_port, peer_receive_sequence=p.scope.peer_receive_sequence,
            receive_time=p.scope.receive_time, host_received_ns=str(p.host_received_ns),
        ))
        return verified, ObservationEnvelope(item.key, raw, item.capture.format, PROFILE, item.capture.role, metadata)

    def _provenance(self, envelope: ObservationEnvelope) -> dict[str, str | int]:
        return dict(
            raw_sha256=envelope.raw.sha256, raw_byte_length=envelope.raw.byte_length,
            catalog_metadata_sha256=envelope.metadata_sha256, transport=self._pin.scope.transport,
            host_received_ns=str(self._pin.host_received_ns),
        )

    def _find_verified_fact(self, provenance: dict[str, str | int]) -> dict | None:
        key = self._pin.observation
        fact = self._shadow.find_fact(key, FactKind.SYSLOG_EVENT, key.stream.source_id, PARSER)
        if fact is None:
            return None
        if type(fact) is not dict:
            raise ValueError("invalid Syslog History record")
        fact = dict(fact)
        projection_hash = fact.pop("projection_sha256", None)
        if (fact.keys() != (_EVENT_FIELDS | provenance.keys())
                or any(fact.get(key) != value for key, value in provenance.items())
                or projection_hash != immutable_metadata_digest(fact)):
            raise ValueError("published Syslog event conflicts with the trusted pin")
        return dict(fact, projection_sha256=projection_hash)

    def read_published(self) -> PublishedSyslogEvent:
        """Read exactly one pinned, already materialized event; no parsing or repair."""
        _, envelope = self._read(inspect_only=True)
        raw = envelope.raw
        if self._shadow.locate(envelope.key) != (
            raw.sha256, raw.byte_length, envelope.capture_format.value,
            envelope.source_profile, envelope.role.value, envelope.metadata_sha256,
        ):
            raise ValueError("Syslog History has no matching Catalog evidence")
        result = self._find_verified_fact(self._provenance(envelope))
        if (result is None or type(result.get("message")) is not str
                or result.get("format") not in ("rfc5424", "rfc3164", "unstructured")
                or not all(key in result and result[key] is None for key in ("source_time", "source_timezone"))):
            raise ValueError("no verified Syslog History publication")
        return PublishedSyslogEvent(envelope.key, self._pin.scope, self._pin.host_received_ns, result)

    def failure_receipts(self) -> dict[str, str]:
        self._require_receiver()
        return self._shadow.parser_failure_receipts(self._pin.observation, parser=_PARSER_ID, version=_PARSER_VERSION)

    def preflight(self) -> GroundReplayPreflightDTO:
        """Inspect only a transferred Syslog entry; no dispatch or catalog repair."""
        if self._receipt_order_pin is None:
            raise ValueError("ordered native transfer pin required")
        p = self._pin
        common = dict(site_id=p.scope.site_alias, source="syslog", source_run_id=p.scope.run_id,
                      expected_observations=1, verified_facts=0)
        try:
            verified, envelope = self._read(inspect_only=True)
        except (OSError, ValueError, TypeError, KeyError, RecursionError):
            return GroundReplayPreflightDTO(**common, state="BLOCKED", verified_observations=0, issue="RAW_UNVERIFIED")
        try:
            fields = _payload_fields(verified.received.capture.payload)
        except (ValueError, TypeError, KeyError, RecursionError):
            return GroundReplayPreflightDTO(**common, state="BLOCKED", verified_observations=1, issue="PARSER_REJECTED")
        try:
            provenance = self._provenance(envelope)
            pin = immutable_metadata_digest(provenance)
            if any(value != pin for value in self.failure_receipts().values()):
                raise ValueError("conflicting Syslog failure receipt")
            locator = self._shadow.locate(envelope.key)
            exact = (envelope.raw.sha256, envelope.raw.byte_length, envelope.capture_format.value,
                     envelope.source_profile, envelope.role.value, envelope.metadata_sha256)
            fact = self._find_verified_fact(provenance)
            if (locator is not None and locator != exact
                    or fact is not None and (locator is None or fact != self._pinned_projection(fields, provenance))):
                raise ValueError("published Syslog Catalog/History conflicts with pinned evidence")
            if fact is not None:
                return GroundReplayPreflightDTO(**(common | {"verified_facts": 1}),
                                                state="PUBLISHED", verified_observations=1)
        except (OSError, ValueError, TypeError, KeyError, RecursionError, sqlite3.Error):
            return GroundReplayPreflightDTO(**common, state="BLOCKED", verified_observations=1, issue="HISTORY_UNVERIFIED")
        # The Catalog may already be present in the existing two-stage Syslog path.
        return GroundReplayPreflightDTO(**common, state="NEEDS_REPLAY", verified_observations=1)

    @staticmethod
    def _pinned_projection(fields, provenance):
        fact = {**fields, **provenance}
        return dict(fact, projection_sha256=immutable_metadata_digest(fact))

    def run(
        self, *, record_failure: Callable[[Ticket, str], None] | None = None, stop: Event | None = None,
    ) -> tuple[CollectionProgress, DispatchStats]:
        stop = Event() if stop is None else stop
        if not isinstance(stop, Event):
            raise ValueError("cooperative stop token required")
        if stop.is_set():
            return CollectionProgress(last_issue=CollectionIssue.CANCELLED), DispatchStats(0, 0, 0, 0, 0, None)
        verified, envelope = self._read()
        self._shadow.record(envelope)
        p = self._pin
        subject = p.observation.stream.source_id
        provenance = self._provenance(envelope)
        evidence_hash = immutable_metadata_digest(provenance)
        if any(value != evidence_hash for value in self.failure_receipts().values()):
            raise ValueError("published Syslog failure receipt conflicts with the trusted pin")

        def load(_ticket: Ticket) -> Received:
            current, current_envelope = self._read()
            if current_envelope != envelope:
                raise ValueError("Syslog evidence changed")
            return current.received

        def completed(_ticket: Ticket) -> bool:
            return self._find_verified_fact(provenance) is not None

        def parse(item: Received) -> dict:
            return _payload_fields(item.capture.payload)

        def project(ticket: Ticket, fields: dict) -> None:
            self._shadow.fact(ticket.observation, FactKind.SYSLOG_EVENT, subject, PARSER,
                              self._pinned_projection(fields, provenance))

        def fail(ticket: Ticket, reason: str) -> None:
            self._shadow.record_parser_failure(
                envelope, parser=ticket.parser, version=ticket.version, reason=reason, evidence_sha256=evidence_hash,
            )
            if record_failure is not None:
                try:
                    record_failure(ticket, reason)
                except Exception:
                    _LOG.warning("Syslog replay failure observer unavailable")

        worker = ProjectionDispatcher(
            parser=_PARSER_ID, version=_PARSER_VERSION, capacity=1, max_bytes=SYSLOG_V2_MAX_PAYLOAD,
            load=load, completed=completed, parse=parse, project=project, record_failure=fail,
        )
        try:
            accepted = CollectionEngine(Limits(max_response_bytes=SYSLOG_V2_MAX_PAYLOAD)).execute(
                CollectionMode.OFFLINE_REPLAY, stream=p.observation.stream, stop=stop, timeout_s=30,
                replay=(verified,), dispatch=worker.submit,
            )
        finally:
            if not worker.stop(30):
                raise TimeoutError("Syslog History replay still pending; Raw is durable")
        return accepted, worker.stats()
