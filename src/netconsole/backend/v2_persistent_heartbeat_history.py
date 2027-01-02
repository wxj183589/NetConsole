"""Read only independently approved native Heartbeat slots from a previous launch."""

from collections.abc import Callable
from contextlib import AbstractContextManager, ExitStack
from dataclasses import dataclass, field
import json
import re
from sqlite3 import DatabaseError

from fastapi import FastAPI, HTTPException, Query, Request, Response

from netconsole.application.rail_transit.v2_persistent_heartbeat import (
    HeartbeatNativeSeal, TrustedHeartbeatNativeRead, TrustedHeartbeatNativeSlot,
    read_heartbeat_native_slot_raw, read_heartbeat_native_slots,
)
from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object
from netconsole.core.v2_integer_identity import encode_id, require_id
from netconsole.repositories.v2_persistent_catalog import TrustedV2CatalogEnrollment
from netconsole.storage.v2_catalog_operator_receipt import TrustedCatalogReceiptLocation, _hex, _protected_profile

_PATH = "/api/v2/integer/heartbeat/history"
_SCOPE_PATH = f"{_PATH}/scope"
_NO_STORE = {"Cache-Control": "no-store"}
_MAX_SLOTS = 32
_PROOF_LIMIT = 2048


@dataclass(frozen=True, slots=True)
class TrustedProductHeartbeatHistoryApproval:
    """Exact historical read selection, separate from any execution grant."""

    audience_launch_id: str
    capture_launch_id: str
    capture_grant_sha256: str
    capture_slot_count: int
    slots: tuple[TrustedHeartbeatNativeSlot, ...]
    location: TrustedCatalogReceiptLocation
    catalog_location: TrustedCatalogReceiptLocation

    def __post_init__(self) -> None:
        if (
            not _hex(self.audience_launch_id, 32) or not _hex(self.capture_launch_id, 32)
            or self.audience_launch_id == self.capture_launch_id or not _hex(self.capture_grant_sha256, 64)
            or type(self.capture_slot_count) is not int or not 1 <= self.capture_slot_count <= _MAX_SLOTS
            or type(self.slots) is not tuple or not 1 <= len(self.slots) <= self.capture_slot_count
            or any(type(slot) is not TrustedHeartbeatNativeSlot for slot in self.slots)
            or type(self.location) is not TrustedCatalogReceiptLocation
            or type(self.catalog_location) is not TrustedCatalogReceiptLocation
        ):
            raise ValueError("independent bounded prior Heartbeat read approval required")
        sequences = self.sequences
        first = self.slots[0]
        keys = (
            "reservation", "run_id", "source_id", "generation_id", "device_id", "address_id", "role", "target",
            "static_file_id", "history_file_id", "raw_layer_id", "directory_id",
        )
        if (
            sequences != tuple(sorted(set(sequences))) or sequences[-1] > self.capture_slot_count
            or any(getattr(slot, key) != getattr(first, key) for slot in self.slots for key in keys)
            or self.location.directory != self.catalog_location.directory / "heartbeat-evidence"
            or self.location.directory.is_relative_to(self.enrollment.root)
            or self.enrollment.root.is_relative_to(self.catalog_location.directory)
        ):
            raise ValueError("Heartbeat History approval must pin one ordered prior-run selection")
        ids = (
            self.catalog_location.file_id, self.location.file_id, self.enrollment.approved_root_file_id,
            first.reservation.guard_file_id, first.static_file_id, first.history_file_id,
            first.raw_layer_id, first.directory_id,
            *(identity for slot in self.slots for identity in (slot.raw_file_id, slot.receipt_file_id)),
        )
        if len(set(ids)) != len(ids):
            raise ValueError("Heartbeat History approval aliases independently pinned objects")

    @property
    def enrollment(self) -> TrustedV2CatalogEnrollment:
        return self.slots[0].reservation.enrollment

    @property
    def run_id(self) -> int:
        return self.slots[0].run_id

    @property
    def sequences(self) -> tuple[int, ...]:
        return tuple(slot.sequence for slot in self.slots)

    def forbidden_proof_identities(self) -> set[str]:
        first = self.slots[0]
        return {
            self.catalog_location.file_id, self.location.file_id, self.enrollment.approved_root_file_id,
            first.reservation.guard_file_id, first.static_file_id, first.history_file_id,
            first.raw_layer_id, first.directory_id,
            *(identity for slot in self.slots for identity in (slot.raw_file_id, slot.receipt_file_id)),
        }


def _canonical(value: dict) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _base(approval, kind: str) -> dict:
    return {
        "kind": kind, "schema": 1, "launch_id": approval.capture_launch_id,
        "grant_sha256": approval.capture_grant_sha256,
        "site_id": str(approval.enrollment.site_id), "run_id": str(approval.run_id),
    }


def _proof(profile, path, held, identities):
    handle, identity = _pin_raw_object(profile, path, held)
    if identity in identities:
        raise ValueError("Heartbeat History proof aliases an approved object")
    identities.add(identity)
    data = profile.api.read_snapshot(handle, profile.api.snapshot_length(handle, _PROOF_LIMIT))
    value = json.loads(data)
    if type(value) is not dict:
        raise ValueError("invalid independently retained Heartbeat proof")
    return data, value


def _wire_fact(row: tuple, slot: TrustedHeartbeatNativeSlot) -> dict:
    if type(row) is not tuple or len(row) != 15 or row[:9] != slot.scope():
        raise ValueError("Heartbeat History row differs from its approved slot")
    return {
        **{key: encode_id(value) for key, value in zip((
            "run_id", "sequence", "site_id", "source_id", "generation_id", "device_id", "address_id",
        ), row[:7], strict=True)},
        "role": row[7], "received_at": row[9], "probe_sequence": encode_id(row[10]) if row[10] != 0 else 0,
        "outcome": row[11], "rtt_ms": row[12], "timeout_ms": row[13],
    }


@dataclass(frozen=True, slots=True)
class TrustedProductHeartbeatHistoryReader:
    """Cold-verify every selected slot before exposing any page of Facts."""

    approval: TrustedProductHeartbeatHistoryApproval
    hold_approval: Callable[[], AbstractContextManager[TrustedProductHeartbeatHistoryApproval]] = field(repr=False)

    def __post_init__(self) -> None:
        if type(self.approval) is not TrustedProductHeartbeatHistoryApproval or not callable(self.hold_approval):
            raise TypeError("Heartbeat History requires independently supplied read evidence")

    def read(self) -> tuple[dict, ...]:
        a = self.approval
        location = a.location
        identities = a.forbidden_proof_identities()
        with self.hold_approval() as current, _protected_profile(location.directory) as evidence, ExitStack() as held:
            if current != a or (evidence.volume_id, evidence.file_id) != (location.volume_id, location.file_id):
                raise PermissionError("operator Heartbeat History approval changed")
            name = f"heartbeat-site-{a.enrollment.site_id}-run-{a.run_id}-consumed.proof"
            data, _ = _proof(evidence, location.directory / name, held, identities)
            if data != _canonical({
                **_base(a, "netconsole-v2-product-heartbeat-consumed-proof"), "slots": a.capture_slot_count,
            }):
                raise ValueError("Heartbeat consumed proof differs from the independently selected prior run")
            approvals = []
            for slot in a.slots:
                name = f"heartbeat-{a.capture_launch_id}-{a.run_id}-{slot.sequence}.proof"
                data, value = _proof(evidence, location.directory / name, held, identities)
                seal = HeartbeatNativeSeal(value.get("raw_sha256"), value.get("receipt_sha256"))
                approval = TrustedHeartbeatNativeRead(slot, seal)
                if data != _canonical({
                    **_base(a, "netconsole-v2-product-heartbeat-slot-proof"),
                    "sequence": str(slot.sequence), "raw_file_id": slot.raw_file_id,
                    "receipt_file_id": slot.receipt_file_id,
                    "raw_sha256": seal.raw_sha256, "receipt_sha256": seal.receipt_sha256,
                }):
                    raise ValueError("Heartbeat retained seal differs from its independently approved slot")
                approvals.append(approval)
            selected = read_heartbeat_native_slots(tuple(approvals))
            if type(selected) is not tuple or len(selected) != len(a.slots):
                raise ValueError("Heartbeat History differs from approved slot selection")
            items = []
            for slot, rows in zip(a.slots, selected, strict=True):
                if type(rows) is not tuple or len(rows) > 1:
                    raise ValueError("Heartbeat History contains unexpected rows for one slot")
                items.append({
                    "sequence": encode_id(slot.sequence),
                    "projection": "FACT" if rows else "RAW_ONLY",
                    "fact": _wire_fact(rows[0], slot) if rows else None,
                })
            return tuple(items)

    def read_raw(self, sequence: int) -> tuple[bytes, HeartbeatNativeSeal]:
        """Cold-verify and return one exact approved Raw-only slot."""
        if type(sequence) is not int:
            raise ValueError("exact Heartbeat sequence required")
        a = self.approval
        selected = tuple(slot for slot in a.slots if slot.sequence == sequence)
        if len(selected) != 1:
            raise PermissionError("Heartbeat Raw sequence is outside the approved selection")
        identities = a.forbidden_proof_identities()
        with self.hold_approval() as current, _protected_profile(a.location.directory) as evidence, ExitStack() as held:
            if current != a or (evidence.volume_id, evidence.file_id) != (a.location.volume_id, a.location.file_id):
                raise PermissionError("operator Heartbeat History approval changed")
            consumed_name = f"heartbeat-site-{a.enrollment.site_id}-run-{a.run_id}-consumed.proof"
            consumed_data, _ = _proof(evidence, a.location.directory / consumed_name, held, identities)
            if consumed_data != _canonical({
                **_base(a, "netconsole-v2-product-heartbeat-consumed-proof"),
                "slots": a.capture_slot_count,
            }):
                raise ValueError("Heartbeat consumed proof differs from the approved prior run")
            approvals = []
            for approved_slot in a.slots:
                proof_name = f"heartbeat-{a.capture_launch_id}-{a.run_id}-{approved_slot.sequence}.proof"
                proof_data, value = _proof(evidence, a.location.directory / proof_name, held, identities)
                seal = HeartbeatNativeSeal(value.get("raw_sha256"), value.get("receipt_sha256"))
                approved = TrustedHeartbeatNativeRead(approved_slot, seal)
                if proof_data != _canonical({
                    **_base(a, "netconsole-v2-product-heartbeat-slot-proof"),
                    "sequence": str(approved_slot.sequence), "raw_file_id": approved_slot.raw_file_id,
                    "receipt_file_id": approved_slot.receipt_file_id,
                    "raw_sha256": seal.raw_sha256, "receipt_sha256": seal.receipt_sha256,
                }):
                    raise ValueError("Heartbeat retained seal differs from the approved slot")
                approvals.append(approved)
            selected_approval = next(item for item in approvals if item.slot.sequence == sequence)
            return read_heartbeat_native_slot_raw(selected_approval, tuple(approvals)), selected_approval.seal

    def scope(self) -> tuple[str, int]:
        """Return the currently revalidated prior-run scope for UI discovery."""
        with self.hold_approval() as current:
            if current != self.approval:
                raise PermissionError("operator Heartbeat History approval changed")
            return current.capture_launch_id, current.run_id


def _id(value: str) -> int:
    try:
        if re.fullmatch("[1-9][0-9]{0,18}", value) is None:
            raise ValueError
        return require_id(int(value))
    except ValueError:
        raise HTTPException(400, "invalid integer Heartbeat History scope", headers=_NO_STORE) from None


def install_persistent_heartbeat_history_route(
    app: FastAPI, enrollment: TrustedV2CatalogEnrollment, launch_id: str, *,
    lease_active: Callable[[], bool], reader: TrustedProductHeartbeatHistoryReader | None = None,
) -> None:
    """Exact read-only endpoint; missing authority leaves normal Catalog available."""
    if (
        type(enrollment) is not TrustedV2CatalogEnrollment or not _hex(launch_id, 32) or not callable(lease_active)
        or (reader is not None and (
            type(reader) is not TrustedProductHeartbeatHistoryReader
            or (reader.approval.enrollment, reader.approval.audience_launch_id) != (enrollment, launch_id)
        ))
    ):
        raise ValueError("Heartbeat History reader does not match the authenticated Catalog lease")
    audience_launch_id = launch_id

    @app.get(_SCOPE_PATH)
    def history_scope(
        request: Request, response: Response, site_id: str, launch_id: str,
    ) -> dict:
        if getattr(request.state, "desktop_session_authenticated", False) is not True:
            raise HTTPException(401, "desktop session required", headers=_NO_STORE)
        keys = [key for key, _ in request.query_params.multi_items()]
        if len(keys) != len(set(keys)) or set(keys) != {"site_id", "launch_id"}:
            raise HTTPException(400, "invalid integer Heartbeat History scope query", headers=_NO_STORE)
        if (site_id, launch_id) != (str(enrollment.site_id), audience_launch_id):
            raise HTTPException(409, "persistent V2 Heartbeat History scope changed", headers=_NO_STORE)
        if not lease_active():
            raise HTTPException(503, "persistent V2 lease ended", headers=_NO_STORE)
        payload: dict[str, object] = {}
        if reader is not None:
            try:
                prior_launch_id, run_id = reader.scope()
            except (OSError, PermissionError, RuntimeError, TypeError, ValueError, DatabaseError):
                # Revoked read authority is an empty discovery result; it must not
                # expose the retired run or look like collection approval.
                pass
            else:
                payload.update({
                    "site_id": encode_id(enrollment.site_id), "launch_id": audience_launch_id,
                    "prior_launch_id": prior_launch_id, "run_id": encode_id(run_id),
                })
        if not lease_active():
            raise HTTPException(503, "persistent V2 lease ended", headers=_NO_STORE)
        response.headers.update(_NO_STORE)
        return payload

    @app.get(_PATH, response_model=None)
    def history(
        request: Request, response: Response, site_id: str, launch_id: str, prior_launch_id: str,
        run_id: str, after_sequence: str | None = None, sequence: str | None = None,
        limit: int = Query(default=16, ge=1, le=_MAX_SLOTS),
    ) -> dict | Response:
        if getattr(request.state, "desktop_session_authenticated", False) is not True:
            raise HTTPException(401, "desktop session required", headers=_NO_STORE)
        if (site_id, launch_id) != (str(enrollment.site_id), audience_launch_id):
            raise HTTPException(409, "persistent V2 Heartbeat History scope changed", headers=_NO_STORE)
        keys = [key for key, _ in request.query_params.multi_items()]
        if len(keys) != len(set(keys)) or set(keys) - {
            "site_id", "launch_id", "prior_launch_id", "run_id", "after_sequence", "sequence", "limit",
        }:
            raise HTTPException(400, "invalid integer Heartbeat History query", headers=_NO_STORE)
        if reader is None:
            raise HTTPException(403, "operator Heartbeat History approval required", headers=_NO_STORE)
        approved = reader.approval
        if (prior_launch_id, _id(run_id)) != (approved.capture_launch_id, approved.run_id):
            raise HTTPException(403, "operator Heartbeat History approval required", headers=_NO_STORE)
        if sequence is not None:
            if set(keys) != {"site_id", "launch_id", "prior_launch_id", "run_id", "sequence"}:
                raise HTTPException(400, "invalid exact Heartbeat Raw query", headers=_NO_STORE)
            exact_sequence = _id(sequence)
            if exact_sequence not in approved.sequences:
                raise HTTPException(403, "operator Heartbeat History approval required", headers=_NO_STORE)
            if not lease_active():
                raise HTTPException(503, "persistent V2 lease ended", headers=_NO_STORE)
            try:
                payload, seal = reader.read_raw(exact_sequence)
            except PermissionError:
                raise HTTPException(403, "operator Heartbeat History approval required", headers=_NO_STORE) from None
            except (OSError, RuntimeError, TypeError, ValueError, DatabaseError):
                raise HTTPException(503, "persistent V2 Heartbeat Raw unavailable", headers=_NO_STORE) from None
            if not lease_active():
                raise HTTPException(503, "persistent V2 lease ended", headers=_NO_STORE)
            response.headers.update(_NO_STORE)
            return Response(payload, media_type="application/octet-stream", headers={
                **_NO_STORE,
                "X-NetConsole-Raw-Receipt-SHA256": seal.receipt_sha256,
                "X-NetConsole-Raw-Payload-SHA256": seal.raw_sha256,
            })
        after = _id(after_sequence) if after_sequence is not None else 0
        if after != 0 and after not in approved.sequences:
            raise HTTPException(400, "Heartbeat History cursor is outside approved slots", headers=_NO_STORE)
        if not lease_active():
            raise HTTPException(503, "persistent V2 lease ended", headers=_NO_STORE)
        try:
            verified = reader.read()
            remaining = tuple(item for sequence, item in zip(approved.sequences, verified, strict=True) if sequence > after)
            page = remaining[:limit]
        except PermissionError:
            raise HTTPException(403, "operator Heartbeat History approval required", headers=_NO_STORE) from None
        except (OSError, RuntimeError, TypeError, ValueError, DatabaseError):
            raise HTTPException(503, "persistent V2 Heartbeat History unavailable", headers=_NO_STORE) from None
        if not lease_active():
            raise HTTPException(503, "persistent V2 lease ended", headers=_NO_STORE)
        response.headers.update(_NO_STORE)
        return {
            "model": "netconsole-v2-integer", "schema_version": 1, "site_id": encode_id(enrollment.site_id),
            "launch_id": audience_launch_id, "prior_launch_id": approved.capture_launch_id,
            "run_id": encode_id(approved.run_id), "items": list(page), "count": len(page),
            "has_more": len(remaining) > limit,
            "next_cursor": page[-1]["sequence"] if len(remaining) > limit else None,
        }
