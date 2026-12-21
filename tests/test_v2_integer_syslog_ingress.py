from __future__ import annotations

import hashlib
import socket
from threading import Event
from time import monotonic, sleep

import pytest

from netconsole.services.ground_unattended.integer_syslog_ingress import (
    IntegerSyslogDurableReceipt,
    IntegerSyslogEnvelope,
    IntegerSyslogIngress,
    IntegerSyslogIngressState,
    IntegerSyslogIngressUnavailable,
    IntegerSyslogRawAdmission,
)


SITE_ID = 17
RUN_ID = 23


class MemoryIntegerRaw:
    def __init__(self, *, admit: bool = True, receipt: bool = True) -> None:
        self.admit_enabled = admit
        self.receipt_enabled = receipt
        self.admissions: list[tuple[int, int]] = []
        self.envelopes: list[IntegerSyslogEnvelope] = []

    def admit(self, *, site_id: int, run_id: int) -> IntegerSyslogRawAdmission | None:
        self.admissions.append((site_id, run_id))
        if not self.admit_enabled:
            return None
        return IntegerSyslogRawAdmission(site_id, run_id, 101, 202)

    def persist(self, envelope: IntegerSyslogEnvelope) -> IntegerSyslogDurableReceipt | None:
        self.envelopes.append(envelope)
        if not self.receipt_enabled:
            return None
        return IntegerSyslogDurableReceipt(
            envelope.site_id,
            envelope.run_id,
            envelope.session_id,
            envelope.raw_stream_id,
            envelope.sequence,
            hashlib.sha256(envelope.payload).hexdigest(),
            len(envelope.payload),
        )


def _wait_for(predicate, timeout: float = 2.0) -> None:
    deadline = monotonic() + timeout
    while monotonic() < deadline:
        if predicate():
            return
        sleep(0.01)
    assert predicate()


def test_loopback_preserves_exact_bytes_and_publishes_after_real_receipt() -> None:
    durable = MemoryIntegerRaw()
    published: list[tuple[IntegerSyslogEnvelope, IntegerSyslogDurableReceipt]] = []
    ingress = IntegerSyslogIngress(
        site_id=SITE_ID,
        run_id=RUN_ID,
        durable=durable,
        publish=lambda envelope, receipt: published.append((envelope, receipt)),
    )
    payload = b"\x00<189>H3C\xff\x01\r\n\x80"

    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
        sender.bind(("127.0.0.1", 0))
        address = ingress.start()
        assert address[0] == "127.0.0.1" and address[1] > 0
        assert sender.sendto(payload, address) == len(payload)
        _wait_for(lambda: len(published) == 1)

    assert ingress.stop()
    assert ingress.state is IntegerSyslogIngressState.STOPPED
    assert durable.admissions == [(SITE_ID, RUN_ID)]
    assert len(durable.envelopes) == 1
    envelope, receipt = published[0]
    assert envelope.payload == payload
    assert durable.envelopes[0] == envelope
    assert receipt.raw_sha256 == hashlib.sha256(payload).hexdigest()
    assert receipt.raw_byte_length == len(payload)


def test_missing_admitted_session_fails_closed_before_binding_or_publication() -> None:
    durable = MemoryIntegerRaw(admit=False)
    published: list[object] = []
    ingress = IntegerSyslogIngress(
        site_id=SITE_ID,
        run_id=RUN_ID,
        durable=durable,
        publish=lambda envelope, receipt: published.append((envelope, receipt)),
    )

    with pytest.raises(IntegerSyslogIngressUnavailable, match="ADMISSION_UNAVAILABLE"):
        ingress.start()

    assert ingress.state is IntegerSyslogIngressState.UNAVAILABLE
    assert ingress.address is None
    assert published == []
    assert durable.envelopes == []


def test_missing_or_invalid_receipt_never_publishes_received_bytes() -> None:
    durable = MemoryIntegerRaw(receipt=False)
    published: list[object] = []
    ingress = IntegerSyslogIngress(
        site_id=SITE_ID,
        run_id=RUN_ID,
        durable=durable,
        publish=lambda envelope, receipt: published.append((envelope, receipt)),
    )
    payload = b"synthetic integer syslog"

    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
        sender.bind(("127.0.0.1", 0))
        address = ingress.start()
        sender.sendto(payload, address)
        _wait_for(lambda: ingress.state is IntegerSyslogIngressState.UNAVAILABLE)

    assert ingress.stop()
    assert published == []
    assert [item.payload for item in durable.envelopes] == [payload]
    assert "DURABILITY_UNCONFIRMED" in (ingress.last_error or "")


def test_uuid_only_or_invalid_integer_scope_is_not_accepted() -> None:
    with pytest.raises(ValueError):
        IntegerSyslogIngress(site_id=0, run_id=RUN_ID, durable=None, publish=lambda *_: None)
    with pytest.raises(ValueError):
        IntegerSyslogRawAdmission(site_id=SITE_ID, run_id=True, session_id=1, raw_stream_id=1)

    ingress = IntegerSyslogIngress(
        site_id=SITE_ID, run_id=RUN_ID, durable=None, publish=lambda *_: None
    )
    with pytest.raises(IntegerSyslogIngressUnavailable, match="UUID-only Raw primitive"):
        ingress.start()
    assert ingress.state is IntegerSyslogIngressState.UNAVAILABLE
