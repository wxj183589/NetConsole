"""An explicit isolated TEST entry for the integer Syslog runtime session.

The normal Ground Syslog receiver remains the production default.  This entry
owns exactly one integer-scoped ingress and uses the already-admitted Raw/Facts
boundary supplied by its caller.
"""

from __future__ import annotations

import os
from threading import RLock
from typing import Protocol

from netconsole.core.runtime_environment import runtime_mode
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.services.ground_unattended.integer_syslog_ingress import (
    IntegerSyslogDurableReceipt,
    IntegerSyslogEnvelope,
    IntegerSyslogIngress,
    IntegerSyslogIngressState,
    IntegerSyslogRawHandoff,
    validate_integer_syslog_test_config,
)
from netconsole.services.local_network_services.syslog_listener_config import SyslogListenerConfig


class IntegerSyslogFactsRawApi(IntegerSyslogRawHandoff, Protocol):
    """The D7 durable Raw/Facts surface required by the runtime owner."""

    def project(
        self,
        envelope: IntegerSyslogEnvelope,
        receipt: IntegerSyslogDurableReceipt,
    ) -> bool:
        ...

    def replay_facts(self) -> int:
        ...

    def read_facts(self) -> tuple[dict[str, object], ...]:
        ...


def _require_isolated_test_runtime() -> None:
    if (
        runtime_mode() is not RuntimeMode.TEST
        or os.environ.get("NETCONSOLE_STORAGE_MODE") != "isolated_test"
        or os.environ.get("NETCONSOLE_COLLECTION_MODE") != "disabled"
        or os.environ.get("NETCONSOLE_ALLOW_PRODUCTION_WRITE") != "0"
    ):
        raise PermissionError("isolated TEST only; no product capture authority")


class IntegerSyslogRuntimeSession:
    """One managed loopback session over the admitted integer Raw/Facts owner."""

    def __init__(
        self,
        *,
        site_id: int,
        run_id: int,
        durable: IntegerSyslogFactsRawApi,
    ) -> None:
        _require_isolated_test_runtime()
        if not all(
            callable(getattr(durable, name, None))
            for name in ("admit", "persist", "project", "replay_facts", "read_facts")
        ):
            raise TypeError("integer Syslog runtime requires one D7 Raw/Facts owner")
        self._durable = durable
        self._lock = RLock()
        self._ingress = IntegerSyslogIngress(
            site_id=site_id,
            run_id=run_id,
            durable=durable,
            publish=self._project_fact,
        )

    @property
    def state(self) -> IntegerSyslogIngressState:
        return self._ingress.state

    def loss_snapshot(self) -> dict[str, int | str]:
        return self._ingress.loss_snapshot()

    @property
    def address(self) -> tuple[str, int] | None:
        return self._ingress.address

    @property
    def tcp_address(self) -> tuple[str, int] | None:
        return self._ingress.tcp_address

    @property
    def udp_address(self) -> tuple[str, int] | None:
        return self._ingress.udp_address

    def start(
        self, *, port: int = 0, config: SyslogListenerConfig | None = None,
    ) -> tuple[str, int]:
        """Recover missing Facts, then bind the approved loopback settings."""
        if config is not None:
            validate_integer_syslog_test_config(config)
            if port != 0:
                raise ValueError("integer Syslog start accepts one listener configuration")
        with self._lock:
            if self.state in {IntegerSyslogIngressState.RUNNING, IntegerSyslogIngressState.PARTIAL}:
                raise RuntimeError("integer Syslog runtime session is already running")
            self._durable.replay_facts()
            if config is not None:
                return self._ingress.start_configured(config)
            return self._ingress.start(host="127.0.0.1", port=port)

    def reconfigure(self, config: SyslogListenerConfig, *, timeout: float = 2.0) -> tuple[str, int]:
        """Validate before disturbing a live session; rebind only after confirmed drain."""
        validate_integer_syslog_test_config(config)
        with self._lock:
            if not self._ingress.stop(timeout=timeout):
                raise RuntimeError("integer Syslog runtime session drain is unconfirmed")
            self._durable.replay_facts()
            return self._ingress.start_configured(config)

    def request_shutdown(self) -> None:
        self._ingress.request_shutdown()

    def stop(self, *, timeout: float = 2.0) -> bool:
        with self._lock:
            return self._ingress.stop(timeout=timeout)

    def reopen(self, *, port: int = 0) -> tuple[str, int]:
        """Close the current listeners and reopen the same admitted owner."""
        with self._lock:
            if not self._ingress.stop():
                raise RuntimeError("integer Syslog runtime session drain is unconfirmed")
            return self.start(port=port)

    def readback(self) -> tuple[dict[str, object], ...]:
        with self._lock:
            return tuple(dict(item) for item in self._durable.read_facts())

    def _project_fact(
        self,
        envelope: IntegerSyslogEnvelope,
        receipt: IntegerSyslogDurableReceipt,
    ) -> None:
        self._durable.project(envelope, receipt)


__all__ = ["IntegerSyslogFactsRawApi", "IntegerSyslogRuntimeSession"]
