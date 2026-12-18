"""Loopback Telnet fixtures with stable device identity for local Electron acceptance."""

from __future__ import annotations

import argparse
import json
import socketserver
import threading
from datetime import datetime, timezone
from pathlib import Path


class Handler(socketserver.StreamRequestHandler):
    def handle(self) -> None:
        server = self.server
        assert isinstance(server, StableServer)
        server.record("connected", self.client_address)
        self.wfile.write(b"Username: ")
        self.wfile.flush()
        username = self.rfile.readline()
        if not username:
            server.record("disconnected", self.client_address)
            return
        server.record("username", self.client_address, username.decode("utf-8", "replace").strip())
        self.wfile.write(b"Password: ")
        self.wfile.flush()
        password = self.rfile.readline()
        if not password:
            server.record("disconnected", self.client_address)
            return
        server.record("password", self.client_address, "<redacted>")
        self.wfile.write(f"\r\n[{server.device_id}] READY> ".encode())
        self.wfile.flush()
        while True:
            line = self.rfile.readline()
            if not line:
                break
            text = line.decode("utf-8", "replace").replace("\r", "").replace("\n", "")
            if not text:
                continue
            server.record("received", self.client_address, text)
            self.wfile.write(f"\r\n[{server.device_id}] RECEIVED {text}\r\n[{server.device_id}] READY> ".encode())
            self.wfile.flush()
        server.record("disconnected", self.client_address)


class StableServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, address: tuple[str, int], device_id: str, output: Path) -> None:
        super().__init__(address, Handler)
        self.device_id = device_id
        self.output = output
        self._lock = threading.Lock()
        self._generation = 0

    def record(self, event: str, peer: tuple[str, int], text: str = "") -> None:
        with self._lock:
            if event == "connected":
                self._generation += 1
            payload = {
                "time": datetime.now(timezone.utc).isoformat(),
                "device_id": self.device_id,
                "port": self.server_address[1],
                "session_generation": self._generation,
                "event": event,
                "peer": f"{peer[0]}:{peer[1]}",
                "text": text,
            }
            with self.output.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(payload, ensure_ascii=False) + "\n")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--base-port", type=int, default=23231)
    args = parser.parse_args()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    servers = [
        StableServer(("127.0.0.1", args.base_port + index), f"SIM-{index + 1}", args.output)
        for index in range(5)
    ]
    threads = [threading.Thread(target=server.serve_forever, daemon=True) for server in servers]
    for thread in threads:
        thread.start()
    print(json.dumps({"status": "ready", "devices": [server.device_id for server in servers], "ports": [server.server_address[1] for server in servers]}), flush=True)
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        pass
    finally:
        for server in servers:
            server.shutdown()
            server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
