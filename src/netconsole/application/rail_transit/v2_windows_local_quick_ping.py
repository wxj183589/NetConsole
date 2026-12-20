"""Explicit one-slot Windows TEST Quick Ping. No default route or Facts writer."""

import json
import os
from pathlib import Path
from threading import Event

from netconsole.core.ping.fping_v5_finite import LOOPBACK, _run_windows_finite_loopback
from netconsole.core.v2_identity_contract import TargetRole
from netconsole.services.ground_unattended.quick_ping_v2 import QuickPingOutputScope, QuickPingV2Output
from netconsole.storage.v2_syslog_test_segment import TimedQuickPingReplay
from netconsole.storage.v2_windows_capture_probe import read_windows_test_active_app_config
from netconsole.storage.v2_windows_quick_ping_test_storage import open_private_windows_test_quick_ping


def capture_preallocated_windows_test_loopback(
    capture_root: Path, slot: str, site_uuid: str, scope: QuickPingOutputScope, stop: Event,
) -> tuple[TimedQuickPingReplay, ...]:
    if type(scope) is not QuickPingOutputScope or scope.target_ip != LOOPBACK or stop.is_set():
        raise ValueError("finite Quick Ping requires one explicit live TEST loopback scope")
    if os.environ.get("NETCONSOLE_DEV_REAL_DATA") not in {None, "0"} or any(
        name in os.environ for name in (
            "NETCONSOLE_V2_REPOSITORY_ROOT", "NETCONSOLE_V2_SITE_UUID",
            "NETCONSOLE_V2_REPOSITORY_PROFILE", "NETCONSOLE_SITE_DATA_MODE",
        )
    ):
        raise ValueError("finite Quick Ping requires isolated TEST metadata")
    role = TargetRole(scope.address_role)

    def unique_pointer(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("ambiguous finite Quick Ping TEST pointer")
            result[key] = value
        return result

    def active_pointer() -> bytes:
        # Native path helper proves TEST authority and opens only pinned private
        # ancestor handles. Do this before any child lookup or launch.
        raw = read_windows_test_active_app_config(capture_root, slot)
        body = json.loads(raw, object_pairs_hook=unique_pointer)
        if (
            type(body) is not dict or body.get("current_site") != scope.site_alias
            or body.get("active_site_id", "") not in ("", scope.site_alias)
        ):
            raise ValueError("finite Quick Ping does not belong to the active TEST site")
        return raw

    def reject_untimed(*_args):
        raise ValueError("finite Quick Ping requires capture-time inputs")

    pointer = active_pointer()
    # The writer is supplied only inside the admitted one-use scope below.
    def persist(_scope, received, stamp, timeout):
        return writer.persist(received, stamp, timeout)

    adapter = QuickPingV2Output(scope.site_alias, site_uuid, reject_untimed, persist_timed=persist)
    stream = adapter.prepare_stream(scope)
    with open_private_windows_test_quick_ping(capture_root, slot, stream, role=role) as writer:
        if active_pointer() != pointer or stop.is_set():
            raise ValueError("finite Quick Ping TEST authority changed before launch")
        bundled = Path(__file__).resolve().parents[4] / "resources/tools/windows-x64/fping/fping.exe"
        count = _run_windows_finite_loopback(
            bundled, adapter.bind(scope, admitted_stream=stream), stop,
        )
        if active_pointer() != pointer or stop.is_set():
            raise ValueError("finite Quick Ping TEST authority changed before sealing")
        writer.seal(count)
        return writer.replay_sealed()
