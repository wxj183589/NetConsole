"""Formal Desktop owner for the integer V2 Syslog TCP/UDP ingress."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from threading import RLock

from netconsole.core.runtime_environment import runtime_mode
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.v2_integer_identity import require_id
from netconsole.services.ground_unattended.integer_syslog_ingress import (
    IntegerSyslogDurableReceipt,
    IntegerSyslogEnvelope,
    IntegerSyslogIngress,
)
from netconsole.services.ground_unattended.integer_syslog_runtime import IntegerSyslogFactsRawApi
from netconsole.services.local_network_services.syslog_listener_config import SyslogListenerConfig

_REVISION_LENGTH = 64


def syslog_listener_revision(site_id: int, config: SyslogListenerConfig) -> str:
    """Return the revision used by the saved Static Syslog settings."""
    if type(config) is not SyslogListenerConfig:
        raise TypeError("saved Syslog settings must use SyslogListenerConfig")
    return hashlib.sha256(
        json.dumps(
            [str(require_id(site_id)), config.as_settings()],
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
    ).hexdigest()


@dataclass(frozen=True, slots=True)
class TrustedIntegerSyslogDesktopApproval:
    """Host-created approval; no renderer request or filesystem path is accepted."""

    site_id: int
    run_id: int
    saved_listener: SyslogListenerConfig
    saved_revision: str
    durable: IntegerSyslogFactsRawApi

    def __post_init__(self) -> None:
        site_id = require_id(self.site_id)
        require_id(self.run_id)
        if type(self.saved_listener) is not SyslogListenerConfig:
            raise ValueError("explicit saved Syslog listener settings are required")
        if (
            type(self.saved_revision) is not str
            or len(self.saved_revision) != _REVISION_LENGTH
            or any(char not in "0123456789abcdef" for char in self.saved_revision)
            or self.saved_revision != syslog_listener_revision(site_id, self.saved_listener)
        ):
            raise ValueError("Syslog settings revision is not the saved host approval")
        if not all(
            callable(getattr(self.durable, name, None))
            for name in ("admit", "persist", "project", "replay_facts", "read_facts")
        ):
            raise TypeError("Desktop Syslog requires one approved Raw/Facts owner")


class IntegerSyslogDesktopRuntime:
    """Bounded TCP/UDP runtime over one approved Raw/Facts owner.

    The shared ingress intentionally keeps its configured bind method private
    to TEST validation. This adapter supplies the Desktop approval boundary
    without widening the TEST service API.
    """

    def __init__(self, approval: TrustedIntegerSyslogDesktopApproval) -> None:
        if runtime_mode() is not RuntimeMode.DESKTOP:
            raise ValueError("formal integer Syslog requires RuntimeMode.DESKTOP")
        if type(approval) is not TrustedIntegerSyslogDesktopApproval:
            raise ValueError("formal integer Syslog host approval is required")
        self._approval = approval
        self._lock = RLock()
        self._ingress = IntegerSyslogIngress(
            site_id=approval.site_id,
            run_id=approval.run_id,
            durable=approval.durable,
            publish=self._project_fact,
        )

    @property
    def state(self):
        return self._ingress.state

    @property
    def address(self):
        return self._ingress.address

    @property
    def tcp_address(self):
        return self._ingress.tcp_address

    @property
    def udp_address(self):
        return self._ingress.udp_address

    @property
    def loss_snapshot(self) -> dict[str, int | str]:
        return self._ingress.loss_snapshot()

    def start(self) -> tuple[str, int]:
        with self._lock:
            self._approval.durable.replay_facts()
            # shortcut: reuse the shared bounded ingress until it exposes a
            # public Desktop-configured start; the approval remains the only
            # source of listener settings.
            return self._ingress._start_listeners(self._approval.saved_listener)

    def stop(self, *, timeout: float = 2.0) -> bool:
        with self._lock:
            return self._ingress.stop(timeout=timeout)

    def request_shutdown(self) -> None:
        self._ingress.request_shutdown()

    def reopen(self) -> tuple[str, int]:
        with self._lock:
            if not self._ingress.stop():
                raise RuntimeError("integer Syslog Desktop drain is unconfirmed")
            return self.start()

    def readback(self) -> tuple[dict[str, object], ...]:
        with self._lock:
            return tuple(dict(item) for item in self._approval.durable.read_facts())

    def _project_fact(
        self,
        envelope: IntegerSyslogEnvelope,
        receipt: IntegerSyslogDurableReceipt,
    ) -> None:
        self._approval.durable.project(envelope, receipt)


__all__ = [
    "IntegerSyslogDesktopRuntime",
    "TrustedIntegerSyslogDesktopApproval",
    "syslog_listener_revision",
]
