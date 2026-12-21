"""TEST and Desktop entries for the integer Syslog runtime session.

The normal Ground Syslog receiver remains the production default.  This entry
owns exactly one integer-scoped ingress and uses the already-admitted Raw/Facts
boundary supplied by its caller. The Desktop entry never creates a storage
owner; the formal four-store adapter remains an explicit caller dependency.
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
    validate_integer_syslog_desktop_config,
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


def _require_desktop_runtime() -> None:
    if runtime_mode() is not RuntimeMode.DESKTOP:
        raise PermissionError("integer Syslog Desktop runtime requires RuntimeMode.DESKTOP")


class IntegerSyslogRuntimeSession:
    """One managed integer-scoped session over an admitted Raw/Facts owner."""

    def __init__(
        self,
        *,
        site_id: int,
        run_id: int,
        durable: IntegerSyslogFactsRawApi,
        mode: RuntimeMode = RuntimeMode.TEST,
    ) -> None:
        if mode is RuntimeMode.TEST:
            _require_isolated_test_runtime()
        elif mode is RuntimeMode.DESKTOP:
            _require_desktop_runtime()
        else:
            raise ValueError("integer Syslog runtime supports TEST or DESKTOP only")
        if not all(
            callable(getattr(durable, name, None))
            for name in ("admit", "persist", "project", "replay_facts", "read_facts")
        ):
            raise TypeError("integer Syslog runtime requires one D7 Raw/Facts owner")
        self._mode = mode
        self._validate_config = (
            validate_integer_syslog_test_config
            if mode is RuntimeMode.TEST else validate_integer_syslog_desktop_config
        )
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
        """Recover missing Facts, then bind the approved listener settings."""
        if config is not None:
            self._validate_config(config)
            if port != 0:
                raise ValueError("integer Syslog start accepts one listener configuration")
        elif self._mode is RuntimeMode.DESKTOP:
            raise ValueError("integer Syslog Desktop start requires explicit listener settings")
        with self._lock:
            if self.state in {IntegerSyslogIngressState.RUNNING, IntegerSyslogIngressState.PARTIAL}:
                raise RuntimeError("integer Syslog runtime session is already running")
            self._durable.replay_facts()
            if config is not None:
                return (
                    self._ingress.start_configured(config)
                    if self._mode is RuntimeMode.TEST
                    else self._ingress.start_desktop_configured(config)
                )
            return self._ingress.start(host="127.0.0.1", port=port)

    def reconfigure(self, config: SyslogListenerConfig, *, timeout: float = 2.0) -> tuple[str, int]:
        """Validate before disturbing a live session; rebind only after confirmed drain."""
        self._validate_config(config)
        with self._lock:
            if not self._ingress.stop(timeout=timeout):
                raise RuntimeError("integer Syslog runtime session drain is unconfirmed")
            self._durable.replay_facts()
            return (
                self._ingress.start_configured(config)
                if self._mode is RuntimeMode.TEST
                else self._ingress.start_desktop_configured(config)
            )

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


class IntegerSyslogDesktopRuntimeSession(IntegerSyslogRuntimeSession):
    """Formal Desktop ingress over a caller-owned integer Raw/Facts adapter."""

    def __init__(self, *, site_id: int, run_id: int, durable: IntegerSyslogFactsRawApi) -> None:
        super().__init__(site_id=site_id, run_id=run_id, durable=durable, mode=RuntimeMode.DESKTOP)


__all__ = [
    "IntegerSyslogFactsRawApi", "IntegerSyslogRuntimeSession", "IntegerSyslogDesktopRuntimeSession",
]
