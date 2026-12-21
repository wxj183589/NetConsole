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
from netconsole.repositories.v2_persistent_catalog import TrustedV2CatalogEnrollment

_MAX_LINE = 8192
_PROFILE = "persistent-readonly"
_FIELDS = {"schema", "profile", "root", "site_id", "marker_sha256", "session_token", "launch_id"}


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
            or not isinstance(request["root"], str) or not 1 <= len(request["root"]) <= 2048
            or not isinstance(request["marker_sha256"], str)
        ):
            raise ValueError("invalid approved Catalog handoff")
        enrollment = TrustedV2CatalogEnrollment(
            Path(request["root"]), decode_id(request["site_id"]), request["marker_sha256"],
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
