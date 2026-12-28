"""Read-only product projection of an independently verified Syslog History segment."""

import re
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from sqlite3 import DatabaseError

from fastapi import FastAPI, HTTPException, Query, Request, Response

from netconsole.application.rail_transit.v2_persistent_syslog_history import (
    PublishedSyslogFact, TrustedPersistentSyslogHistory,
)
from netconsole.application.rail_transit.v2_persistent_syslog_raw_run import (
    TrustedPersistentSyslogRawRun,
)
from netconsole.backend.v2_product_syslog_evidence import (
    ProtectedSyslogSegmentEvidence,
    verify_native_syslog_enrollment,
)
from netconsole.core.v2_integer_identity import encode_id, require_id
from netconsole.repositories.v2_persistent_catalog import TrustedV2CatalogEnrollment
from netconsole.storage.v2_catalog_operator_receipt import ApprovedCatalogReceipt

_NO_STORE = {"Cache-Control": "no-store"}
_MAX_SEGMENT = 64
_PATH = "/api/v2/integer/syslog/history"
_SCOPE_PATH = f"{_PATH}/scope"


def _hex(value: object, length: int) -> bool:
    return type(value) is str and len(value) == length and re.fullmatch("[a-f0-9]+", value) is not None


@dataclass(frozen=True, slots=True)
class TrustedProductSyslogHistoryApproval:
    """Exact protected History grant; a capture approval is not read authority."""

    enrollment: TrustedV2CatalogEnrollment
    audience_launch_id: str
    capture_launch_id: str
    run_id: int
    session_id: int
    raw_stream_id: int
    segment_id: int
    first_sequence: int
    count: int
    static_file_id: str
    history_file_id: str

    def __post_init__(self) -> None:
        if (
            type(self.enrollment) is not TrustedV2CatalogEnrollment
            or self.enrollment.primary_site_id is not None
            or not self.enrollment.approved_root_file_id or not self.enrollment.approved_root_volume_id
            or not self.enrollment.approved_snapshot_sha256
            or not _hex(self.audience_launch_id, 32) or not _hex(self.capture_launch_id, 32)
            or not _hex(self.static_file_id, 32) or not _hex(self.history_file_id, 32)
            or len({self.static_file_id, self.history_file_id, self.enrollment.approved_root_file_id}) != 3
            or type(self.count) is not int or not 1 <= self.count <= _MAX_SEGMENT
        ):
            raise ValueError("an independently approved Syslog History segment is required")
        for value in (*self.ids(), self.first_sequence, self.first_sequence + self.count - 1):
            require_id(value)

    def ids(self) -> tuple[int, int, int, int]:
        return self.run_id, self.session_id, self.raw_stream_id, self.segment_id


@dataclass(frozen=True, slots=True)
class TrustedProductSyslogHistoryReader:
    """Bind a separately approved query to one Host-retained closed segment.

    Every read verifies only that exact bounded Raw segment and existing Facts;
    it does not publish, start a listener, scan the run or replay other segments.
    """

    approval: TrustedProductSyslogHistoryApproval
    revalidate: Callable[[], TrustedProductSyslogHistoryApproval | None] = field(repr=False)
    raw: TrustedPersistentSyslogRawRun = field(repr=False)
    receipt: ApprovedCatalogReceipt = field(repr=False)
    evidence: ProtectedSyslogSegmentEvidence = field(repr=False)

    def __post_init__(self) -> None:
        if (
            type(self.approval) is not TrustedProductSyslogHistoryApproval
            or not callable(self.revalidate) or type(self.raw) is not TrustedPersistentSyslogRawRun
            or type(self.receipt) is not ApprovedCatalogReceipt or type(self.evidence) is not ProtectedSyslogSegmentEvidence
        ):
            raise TypeError("Syslog History requires separate Host approval and exact native evidence")
        verify_native_syslog_enrollment(self.raw, self.receipt)
        scope = self.raw.scope
        a = self.approval
        if (
            self.raw.reservation.enrollment != a.enrollment
            or (scope.run_id, scope.session_id, scope.raw_stream_id) != a.ids()[:3]
        ):
            raise ValueError("Syslog History grant differs from its exact native run")

    def _validated_approval(self) -> TrustedProductSyslogHistoryApproval:
        approval = self.approval
        current = self.revalidate()
        if type(current) is not TrustedProductSyslogHistoryApproval or current != approval:
            raise PermissionError("operator Syslog History approval changed")
        return approval

    def scope(self) -> tuple[str, int, int, int, int]:
        """Return only the revalidated audience and exact bounded scope IDs."""
        approval = self._validated_approval()
        self.evidence.verify_binding(self.raw, approval.capture_launch_id)
        return approval.capture_launch_id, *approval.ids()

    def read(self) -> tuple[PublishedSyslogFact, ...]:
        approval = self._validated_approval()
        self.evidence.verify_binding(self.raw, approval.capture_launch_id)
        rows = self.evidence.closed_history_segment(
            self.receipt, approval.segment_id,
            static_file_id=approval.static_file_id, history_file_id=approval.history_file_id, publish=False,
        )
        if (
            type(rows) is not tuple or len(rows) != approval.count
            or any(type(row) is not PublishedSyslogFact for row in rows)
            or any(type(row.sequence) is not int or row.sequence != approval.first_sequence + i
                   for i, row in enumerate(rows))
        ):
            raise ValueError("Syslog Facts differ from the exact approved segment")
        return rows

    def raw_receipt_sha256(self) -> str:
        approval = self._validated_approval()
        self.evidence.verify_binding(self.raw, approval.capture_launch_id)
        segment = self.evidence.read(approval.segment_id)
        close = self.evidence.read_close(
            static_file_id=approval.static_file_id, history_file_id=approval.history_file_id,
        )
        TrustedPersistentSyslogHistory(
            segment.slot, segment.seal, close, approval.static_file_id, approval.history_file_id,
        )
        return segment.seal.raw_sha256

    def read_raw(self) -> tuple[bytes, str]:
        approval = self._validated_approval()
        self.evidence.verify_binding(self.raw, approval.capture_launch_id)
        return self.evidence.closed_history_raw_segment(
            self.receipt, approval.segment_id,
            static_file_id=approval.static_file_id, history_file_id=approval.history_file_id,
        )


def _id(value: str) -> int:
    try:
        if re.fullmatch("[1-9][0-9]{0,18}", value) is None:
            raise ValueError
        return require_id(int(value))
    except ValueError:
        raise HTTPException(400, "invalid integer Syslog History scope", headers=_NO_STORE) from None


def _wire_fact(row: PublishedSyslogFact) -> dict:
    # Digests and Raw storage locators are never exposed to the renderer.
    return {
        "sequence": encode_id(row.sequence), "transport": row.transport, "source_ip": row.source_ip,
        "source_port": row.source_port, "received_ns": str(row.received_ns),
        "device_id": None if row.device_id is None else encode_id(row.device_id),
        "address_id": None if row.address_id is None else encode_id(row.address_id),
        "mapping_state": row.mapping_state, "parse_state": row.parse_state, "format": row.format,
        "priority": row.priority, "message": row.message, "reported_time_text": row.reported_time_text,
        "device_time_with_offset": row.device_time_with_offset,
        "radio_event": asdict(row.radio_event),
    }


def _wire_scope(reader: TrustedProductSyslogHistoryReader) -> dict[str, str | int]:
    capture_launch_id, run_id, session_id, raw_stream_id, segment_id = reader.scope()
    return {
        "capture_launch_id": capture_launch_id,
        "run_id": encode_id(run_id),
        "session_id": encode_id(session_id),
        "raw_stream_id": encode_id(raw_stream_id),
        "segment_id": encode_id(segment_id),
        "raw_sha256": reader.raw_receipt_sha256(),
    }


def install_persistent_syslog_history_route(
    app: FastAPI, enrollment: TrustedV2CatalogEnrollment, launch_id: str, *,
    lease_active: Callable[[], bool], reader: TrustedProductSyslogHistoryReader | None = None,
) -> None:
    """Install under existing Desktop-session middleware and the exact Catalog lease."""
    if (
        type(enrollment) is not TrustedV2CatalogEnrollment or not _hex(launch_id, 32) or not callable(lease_active)
        or (reader is not None and (
            type(reader) is not TrustedProductSyslogHistoryReader
            or (reader.approval.enrollment, reader.approval.audience_launch_id) != (enrollment, launch_id)
        ))
    ):
        raise ValueError("Syslog History reader does not match the authenticated Catalog lease")

    @app.get(_SCOPE_PATH)
    def history_scope(
        request: Request, response: Response,
        site_id: str, requested_launch_id: str,
    ) -> dict:
        if getattr(request.state, "desktop_session_authenticated", False) is not True:
            raise HTTPException(401, "desktop session required", headers=_NO_STORE)
        if site_id != str(enrollment.site_id) or requested_launch_id != launch_id:
            raise HTTPException(409, "persistent V2 Syslog History scope changed", headers=_NO_STORE)
        if not lease_active():
            raise HTTPException(503, "persistent V2 lease ended", headers=_NO_STORE)
        payload: dict[str, object] = {}
        if reader is not None:
            try:
                payload.update(_wire_scope(reader))
            except (OSError, PermissionError, RuntimeError, TypeError, ValueError, DatabaseError):
                # Missing or revoked read authority is an empty discovery result;
                # it must not look like collection approval or leak its details.
                pass
            else:
                payload.update({"site_id": encode_id(enrollment.site_id), "launch_id": launch_id})
        if not lease_active():
            raise HTTPException(503, "persistent V2 lease ended", headers=_NO_STORE)
        response.headers.update(_NO_STORE)
        return payload

    @app.get(_PATH)
    def history(
        request: Request, response: Response,
        site_id: str, requested_launch_id: str, capture_launch_id: str,
        run_id: str, session_id: str, raw_stream_id: str, segment_id: str,
        after_sequence: str | None = None, limit: int = Query(default=32, ge=1, le=_MAX_SEGMENT),
    ) -> dict:
        if getattr(request.state, "desktop_session_authenticated", False) is not True:
            raise HTTPException(401, "desktop session required", headers=_NO_STORE)
        if site_id != str(enrollment.site_id) or requested_launch_id != launch_id:
            raise HTTPException(409, "persistent V2 Syslog History scope changed", headers=_NO_STORE)
        if reader is None:
            raise HTTPException(403, "operator Syslog History approval required", headers=_NO_STORE)
        approved = reader.approval
        requested = tuple(_id(value) for value in (run_id, session_id, raw_stream_id, segment_id))
        if (capture_launch_id, requested) != (approved.capture_launch_id, approved.ids()):
            raise HTTPException(403, "operator Syslog History approval required", headers=_NO_STORE)
        after = _id(after_sequence) if after_sequence is not None else approved.first_sequence - 1
        if not approved.first_sequence - 1 <= after <= approved.first_sequence + approved.count - 1:
            raise HTTPException(400, "Syslog History cursor is outside its approved segment", headers=_NO_STORE)
        if not lease_active():
            raise HTTPException(503, "persistent V2 lease ended", headers=_NO_STORE)
        try:
            remaining = tuple(row for row in reader.read() if row.sequence > after)
            rows = remaining[:limit]
            items = [_wire_fact(row) for row in rows]
        except PermissionError:
            raise HTTPException(403, "operator Syslog History approval required", headers=_NO_STORE) from None
        except (OSError, RuntimeError, TypeError, ValueError, DatabaseError):
            raise HTTPException(503, "persistent V2 Syslog History unavailable", headers=_NO_STORE) from None
        if not lease_active():
            raise HTTPException(503, "persistent V2 lease ended", headers=_NO_STORE)
        response.headers.update(_NO_STORE)
        return {
            "site_id": encode_id(enrollment.site_id), "launch_id": launch_id, "capture_launch_id": capture_launch_id,
            "run_id": encode_id(approved.run_id), "session_id": encode_id(approved.session_id),
            "raw_stream_id": encode_id(approved.raw_stream_id), "segment_id": encode_id(approved.segment_id),
            "items": items, "has_more": len(remaining) > limit,
            "next_cursor": encode_id(rows[-1].sequence) if len(remaining) > limit else None,
        }

    @app.get(f"{_PATH}/raw")
    def history_raw(
        request: Request, response: Response,
        site_id: str, requested_launch_id: str, capture_launch_id: str,
        run_id: str, session_id: str, raw_stream_id: str, segment_id: str, raw_sha256: str,
    ) -> Response:
        if getattr(request.state, "desktop_session_authenticated", False) is not True:
            raise HTTPException(401, "desktop session required", headers=_NO_STORE)
        query_keys = [key for key, _value in request.query_params.multi_items()]
        if len(query_keys) != len(set(query_keys)) or set(query_keys) != {
            "site_id", "requested_launch_id", "capture_launch_id", "run_id",
            "session_id", "raw_stream_id", "segment_id", "raw_sha256",
        }:
            raise HTTPException(400, "invalid exact Syslog Raw query", headers=_NO_STORE)
        if site_id != str(enrollment.site_id) or requested_launch_id != launch_id:
            raise HTTPException(409, "persistent V2 Syslog History scope changed", headers=_NO_STORE)
        if reader is None:
            raise HTTPException(403, "operator Syslog History approval required", headers=_NO_STORE)
        approved = reader.approval
        requested = tuple(_id(value) for value in (run_id, session_id, raw_stream_id, segment_id))
        if (capture_launch_id, requested) != (approved.capture_launch_id, approved.ids()):
            raise HTTPException(403, "operator Syslog History approval required", headers=_NO_STORE)
        if re.fullmatch(r"[a-f0-9]{64}", raw_sha256) is None:
            raise HTTPException(400, "invalid Syslog Raw digest", headers=_NO_STORE)
        if not lease_active():
            raise HTTPException(503, "persistent V2 lease ended", headers=_NO_STORE)
        try:
            payload, verified_digest = reader.read_raw()
            if raw_sha256 != verified_digest:
                raise PermissionError("Syslog Raw digest differs from the approved segment")
        except PermissionError:
            raise HTTPException(403, "operator Syslog History approval required", headers=_NO_STORE) from None
        except (OSError, RuntimeError, TypeError, ValueError, DatabaseError):
            raise HTTPException(503, "persistent V2 Syslog Raw unavailable", headers=_NO_STORE) from None
        if not lease_active():
            raise HTTPException(503, "persistent V2 lease ended", headers=_NO_STORE)
        response.headers.update(_NO_STORE)
        return Response(payload, media_type="application/octet-stream", headers={
            **_NO_STORE, "X-NetConsole-Raw-Payload-SHA256": verified_digest,
        })
