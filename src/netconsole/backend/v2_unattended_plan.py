"""Canonical saved Ground plan; a configuration, never collection authority."""
from dataclasses import dataclass
from hashlib import sha256
import json
import re

from netconsole.backend.v2_product_quick_ping_batch import QuickPingBatchTarget, parse_quick_ping_batch
from netconsole.core.v2_integer_identity import require_id


@dataclass(frozen=True, slots=True)
class SavedUnattendedPlan:
    quick_ping_targets: tuple[QuickPingBatchTarget, ...]
    heartbeat_targets: tuple[QuickPingBatchTarget, ...]
    syslog: bool
    period_seconds: int | None

    def payload(self) -> dict:
        def targets(rows):
            return [{"device_id": str(row.device_id), "address_id": str(row.address_id)} for row in rows]
        return {"quick_ping_targets": targets(self.quick_ping_targets),
                "heartbeat_targets": targets(self.heartbeat_targets),
                "syslog": self.syslog, "period_seconds": self.period_seconds}

    def repository_payload(self, site_id: int) -> dict:
        def targets(rows):
            return [{"device_id": row.device_id, "address_id": row.address_id} for row in rows]
        return {"site_id": require_id(site_id), "syslog_enabled": self.syslog,
                "period_seconds": self.period_seconds, "quick_ping": targets(self.quick_ping_targets),
                "heartbeat": targets(self.heartbeat_targets)}

    def revision(self, site_id: int) -> str:
        return sha256(json.dumps(self.repository_payload(site_id), ensure_ascii=False,
                                 sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def parse_saved_unattended_plan(payload: object) -> SavedUnattendedPlan:
    """Same bounded integer target parser as the actual native start contract."""
    if type(payload) is not dict or set(payload) != {
        "quick_ping_targets", "heartbeat_targets", "syslog", "period_seconds"
    }:
        raise ValueError("exact saved unattended configuration required")
    def targets(key):
        rows = payload[key]
        if type(rows) is not list:
            raise ValueError("invalid saved target list")
        return parse_quick_ping_batch({"targets": rows}) if rows else ()
    quick_ping, heartbeat = targets("quick_ping_targets"), targets("heartbeat_targets")
    syslog, period = payload["syslog"], payload["period_seconds"]
    if type(syslog) is not bool or not (quick_ping or heartbeat or syslog):
        raise ValueError("at least one saved source required")
    if period is not None and (type(period) is not int or not 1 <= period <= 3600
                               or not (quick_ping or heartbeat)):
        raise ValueError("bounded finite round period required")
    return SavedUnattendedPlan(quick_ping, heartbeat, syslog, period)


def parse_saved_unattended_write(payload: object) -> tuple[SavedUnattendedPlan, str | None, str | None]:
    """CAS revision and fresh Syslog config proof are not saved plan fields."""
    if type(payload) is not dict or set(payload) != {"plan", "expected_revision", "syslog_revision"}:
        raise ValueError("exact saved unattended write required")
    plan = parse_saved_unattended_plan(payload["plan"])
    expected, syslog_revision = payload["expected_revision"], payload["syslog_revision"]
    def valid(value):
        return type(value) is str and re.fullmatch("[a-f0-9]{64}", value) is not None
    if expected is not None and not valid(expected):
        raise ValueError("invalid saved plan revision")
    if (plan.syslog and not valid(syslog_revision)) or (not plan.syslog and syslog_revision is not None):
        raise ValueError("current saved Syslog settings revision required")
    return plan, expected, syslog_revision
