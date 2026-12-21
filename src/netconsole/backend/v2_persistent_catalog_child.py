"""Managed loopback child for the optional persistent V2 Catalog."""
from __future__ import annotations

from contextlib import closing
import json
from pathlib import Path
import socket
import sys
from threading import Thread
from typing import TextIO

import uvicorn

from netconsole.backend.v2_persistent_catalog import open_v2_persistent_catalog
from netconsole.core.v2_integer_identity import decode_id
from netconsole.repositories.v2_integer_foundation import _SCHEMA_VERSION
from netconsole.repositories.v2_persistent_catalog import TrustedV2CatalogEnrollment
from netconsole.storage.v2_catalog_operator_receipt import (
    TrustedCatalogReceiptLocation, read_approved_catalog_receipt,
)

_MAX_LINE = 8192
_PROFILE = "persistent-readonly"
_FIELDS = {
    "schema", "profile", "control_directory", "control_volume_id", "control_file_id",
    "site_id", "session_token", "launch_id",
}


def _read_control(stream):
    def unique(pairs):
        fields = {}
        for key, value in pairs:
            if key in fields:
                raise ValueError("duplicate Catalog control field")
            fields[key] = value
        return fields

    line = stream.readline(_MAX_LINE + 1)
    if not line or len(line) > _MAX_LINE or not line.endswith("\n"):
        raise ValueError("invalid managed Catalog control line")
    return json.loads(line, object_pairs_hook=unique)


def _event(output, event, **fields):
    print(json.dumps({"event": event, **fields}, separators=(",", ":")), file=output, flush=True)


def serve_from_parent(control: TextIO, output: TextIO, *, app_owner=open_v2_persistent_catalog) -> int:
    """Read private parent input; never select an enrollment through argv or env."""
    failed = "startup-blocked"
    try:
        request = _read_control(control)
        if (
            type(request) is not dict or request.keys() != _FIELDS
            or type(request["schema"]) is not int or request["schema"] != 1
            or request["profile"] != _PROFILE
            or not isinstance(request["control_directory"], str)
            or not 1 <= len(request["control_directory"]) <= 2048
        ):
            raise ValueError("invalid approved Catalog handoff")
        control_directory = Path(request["control_directory"])
        if str(control_directory) != request["control_directory"]:
            raise ValueError("operator control path spelling must be canonical")
        receipt = read_approved_catalog_receipt(
            TrustedCatalogReceiptLocation(control_directory, request["control_volume_id"], request["control_file_id"]),
            expected_site_id=decode_id(request["site_id"]), expected_site_schema=_SCHEMA_VERSION,
        )
        enrollment = TrustedV2CatalogEnrollment(
            receipt.root, receipt.site_id, receipt.ready_marker_sha256,
            receipt.root_volume_id, receipt.root_file_id, receipt.static_snapshot_sha256,
        )
        with app_owner(
            enrollment, session_token=request["session_token"], launch_id=request["launch_id"],
        ) as app, closing(socket.socket(socket.AF_INET, socket.SOCK_STREAM)) as listener:
            listener.bind(("127.0.0.1", 0))
            server = uvicorn.Server(uvicorn.Config(
                app, access_log=False, log_config=None, proxy_headers=False, lifespan="off",
                timeout_keep_alive=3, timeout_graceful_shutdown=5, limit_concurrency=16,
            ))

            def stop() -> None:
                # This child recognizes only a stop. EOF, malformed input or
                # unexpected messages also stop it; nothing opens a new scope.
                try:
                    _read_control(control)
                except (OSError, ValueError):
                    pass
                server.should_exit = True

            Thread(target=stop, name="v2-catalog-owned-control", daemon=True).start()
            _event(output, "listening", port=listener.getsockname()[1])
            failed = "shutdown-unconfirmed"
            server.run(sockets=[listener])
            if not server.started:
                _event(output, failed)
                return 1
        _event(output, "closed")
        return 0
    except Exception:
        # Only fixed stages leave this process, no root/path/token strings.
        _event(output, failed)
        return 1


def main() -> int:
    if sys.platform != "win32" or len(sys.argv) != 1:
        _event(sys.stdout, "startup-blocked")
        return 1
    return serve_from_parent(sys.stdin, sys.stdout)


if __name__ == "__main__":
    raise SystemExit(main())
