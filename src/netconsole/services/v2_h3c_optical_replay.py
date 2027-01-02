"""Read a pinned product H3C command journal; project one explicitly bound optical port.

Only decoded CLI evidence is available. No network/collector or identity generation.
The configuration is supplied by a trusted local controller, not from URL/body data.
"""
from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from threading import Event

from netconsole.core.v2_collection_engine import (
    Capture, CollectionEngine, CollectionIssue, CollectionMode, CollectionProgress, DurableReceipt, Limits,
    Received, VerifiedReplay,
)
from netconsole.core.v2_identity_contract import (
    CaptureFormat, LocalDeviceBinding, ObservationEnvelope, ObservationKey, RawObject,
    StreamKey, TargetRole, _uuid, immutable_metadata_digest,
)
from netconsole.core.v2_projection_dispatch import DispatchStats, ProjectionDispatcher, Ticket
from netconsole.parsers.h3c.transceiver_parser import parse_transceiver_diagnosis
from netconsole.repositories.v2_shadow import FactKind, Shadow
from netconsole.services.h3c_command_journal import PROFILE, IsolatedH3CJournal

PARSER = "h3c.optical.v1"
_PARSER_VERSION = "v1"
_LOG = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class OpticalReplayPin:
    # Local controller must have positively established these two scope bindings.
    product_site: str
    product_session: str
    binding: LocalDeviceBinding
    stream: StreamKey
    interface_name: str
    port_subject_id: str
    expected_sha256: str

    def __post_init__(self):
        from netconsole.core.v2_identity_contract import _hash

        if (type(self.binding) is not LocalDeviceBinding or type(self.stream) is not StreamKey
                or self.binding.device.site_id != self.stream.site_id):
            raise ValueError("site-scoped V2 device and source binding required")
        for k in (self.product_site, self.product_session, self.interface_name):
            if type(k) is not str or not k.strip() or len(k) > 256:
                raise ValueError("invalid product binding")
        _uuid(self.port_subject_id)
        _hash(self.expected_sha256)


class H3COpticalReplay:
    """Opt-in offline entry. All files and shadow databases retain their isolation guards."""

    def __init__(self, journal: IsolatedH3CJournal, shadow: Shadow, pin: OpticalReplayPin):
        if type(journal) is not IsolatedH3CJournal or type(shadow) is not Shadow or type(pin) is not OpticalReplayPin:
            raise ValueError("explicit product journal, isolated History and trusted pin required")
        self._journal, self._shadow, self._pin = journal, shadow, pin

    @property
    def scope(self) -> tuple[str, str]:
        return self._pin.product_site, self._pin.stream.site_id

    def _read(self) -> tuple[VerifiedReplay, ObservationEnvelope]:
        p = self._pin
        b = p.binding
        if (self._shadow.site != p.stream.site_id
                or self._shadow.device_id_for_binding(b.authority_id, b.incarnation_id, b.domain,
                                                      b.local_id) != b.device.device_id):
            raise ValueError("V2 Static does not confirm the configured device")
        # The product command scope includes its actual device, not just an IP/label.
        e = self._journal.read(p.product_site, p.product_session, b.device.device_id, 3)
        if (e.selector != "optical" or e.command != "display transceiver diagnosis interface"
                or e.capture_format != CaptureFormat.CLI_RESPONSE_TEXT.value or e.failure_type is not None
                or e.text is None):
            raise ValueError("no completed optical response")
        observed = datetime.fromisoformat(e.observed_at_utc)
        if observed.utcoffset() != timedelta(0):
            raise ValueError("explicit UTC host receipt required")
        delta = observed - datetime(1970, 1, 1, tzinfo=timezone.utc)
        received_ns = (delta.days * 86400 + delta.seconds) * 10**9 + delta.microseconds * 1000
        key = ObservationKey(p.stream, e.sequence)
        item = Received(key, e.selector, e.attempt, Capture(e.text.encode("utf-8"), CaptureFormat.CLI_RESPONSE_TEXT,
                                                            TargetRole.UNKNOWN), received_ns)
        raw = RawObject.from_bytes(p.stream.site_id, item.capture.payload)
        if raw.sha256 != p.expected_sha256:
            raise ValueError("optical text differs from pinned digest")
        metadata = immutable_metadata_digest(dict(
            product_site=p.product_site, product_session=p.product_session,
            product_device=b.device.device_id, command=e.command, profile=PROFILE, selector=e.selector,
            observed_at_utc=e.observed_at_utc, page_count=e.page_count, attempt=e.attempt,
            transport=e.transport, device_time=e.device_time))
        return (VerifiedReplay(item, DurableReceipt(key, raw, True)),
                ObservationEnvelope(key, raw, item.capture.format, PROFILE, item.capture.role, metadata))

    @property
    def _parser_id(self) -> str:
        return "h3c.optical." + self._pin.port_subject_id

    def failure_receipts(self) -> dict[str, str]:
        """Query historical failure evidence for this trusted replay scope."""
        return self._shadow.parser_failure_receipts(
            ObservationKey(self._pin.stream, 3), parser=self._parser_id, version=_PARSER_VERSION
        )

    def run(self, *, record_failure: Callable[[Ticket, str], None] | None = None, stop: Event | None = None):
        """Await this single offline projection. No rebuild of the global Dynamic table."""
        stop = Event() if stop is None else stop
        if stop.is_set():
            return CollectionProgress(last_issue=CollectionIssue.CANCELLED), DispatchStats(0, 0, 0, 0, 0, None)
        v, envelope = self._read()
        self._shadow.record(envelope)  # locator only; bytes remain in the C02 journal.
        p = self._pin
        evidence_sha256 = immutable_metadata_digest(dict(
            raw_sha256=envelope.raw.sha256, byte_length=envelope.raw.byte_length,
            catalog_metadata_sha256=envelope.metadata_sha256, interface_name=p.interface_name,
        ))
        if any(prior != evidence_sha256 for prior in self.failure_receipts().values()):
            raise ValueError("optical parser receipt does not match the configured evidence")

        def load(_ticket):
            current, evidence = self._read()
            if evidence != envelope:
                raise ValueError("command journal metadata changed")
            return current.received

        def completed(ticket):
            prior = self._shadow.find_fact(ticket.observation, FactKind.OPTICAL, p.port_subject_id, PARSER)
            if prior is None:
                return False
            if prior.get("interface_name") != p.interface_name or prior.get("raw_sha256") != ticket.raw.sha256:
                raise ValueError("existing optical fact disagrees with pinned identity")
            return True

        def parse(item):
            rows = parse_transceiver_diagnosis(item.capture.payload.decode("utf-8", errors="strict"))
            matches = [row for row in rows if row.get("interface_name") == p.interface_name]
            if len(matches) != 1 or len(matches[0]) < 2:
                raise ValueError("one unambiguous optical port with observed fields required")
            return dict(matches[0], raw_sha256=p.expected_sha256)

        def project(ticket, fields):
            # Immutable versioned row IS the completion marker (same DB transaction).
            self._shadow.fact(ticket.observation, FactKind.OPTICAL, p.port_subject_id, PARSER, fields)

        def persist_failure(ticket, reason):
            self._shadow.record_parser_failure(
                envelope, parser=ticket.parser, version=ticket.version, reason=reason,
                evidence_sha256=evidence_sha256,
            )
            if record_failure is not None:
                try:
                    record_failure(ticket, reason)
                except Exception:
                    # A diagnostic observer is not the Tasks authority.
                    _LOG.warning("Optical replay failure observer unavailable")

        worker = ProjectionDispatcher(
            parser=self._parser_id, version=_PARSER_VERSION, capacity=1,
            max_bytes=4 * 1024 * 1024, load=load, completed=completed, parse=parse, project=project,
            record_failure=persist_failure)
        try:
            accepted = CollectionEngine(Limits(max_response_bytes=4 * 1024 * 1024)).execute(CollectionMode.OFFLINE_REPLAY, stream=p.stream, stop=stop,
                                                   timeout_s=30, replay=(v,), dispatch=worker.submit)
        finally:
            if not worker.stop(30):
                raise TimeoutError("optical projection pending; Raw is durable")
        return accepted, worker.stats()
