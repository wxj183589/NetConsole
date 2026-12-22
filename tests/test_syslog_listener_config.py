import json
import socket
from threading import Event
import unittest

from netconsole.services.local_network_services.syslog_listener_config import (
    SyslogListenerConfig, bind_syslog_listeners,
)


def tcp_on_loopback():
    bound = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
        bound.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    bound.bind(("127.0.0.1", 0))
    bound.listen()
    return bound


def bind(config):
    return bind_syslog_listeners(
        config, stop_requested=Event(), submit=lambda *_: True, report_rejection=lambda *_: None,
    )


class SyslogListenerConfigTests(unittest.TestCase):
    def test_transport_reexports_exact_core_config_type(self):
        from netconsole.core.v2_syslog_listener_config import SyslogListenerConfig as CoreConfig

        self.assertIs(SyslogListenerConfig, CoreConfig)

    def test_default_and_shared_editable_port_round_trip(self):
        self.assertEqual(SyslogListenerConfig().as_settings(), {
            "address": "0.0.0.0", "port": 514, "tcp_enabled": True, "udp_enabled": True,
        })
        adjusted = SyslogListenerConfig("127.0.0.1", 15514, tcp_enabled=False)
        payload = json.loads(json.dumps(adjusted.as_settings()))
        self.assertEqual(SyslogListenerConfig.from_settings(payload), adjusted)
        for invalid in (0, -1, 65536, True, "514"):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                SyslogListenerConfig(port=invalid)
        with self.assertRaises(ValueError):
            SyslogListenerConfig(tcp_enabled=False, udp_enabled=False)
        with self.assertRaises(ValueError):
            SyslogListenerConfig.from_settings({"tcp_port": 514, "udp_port": 515})

    def test_same_port_and_independent_tcp_failure_and_recovery(self):
        with tcp_on_loopback() as owner:
            address = owner.getsockname()
            config = SyslogListenerConfig(*address)
            bound = bind(config)
            try:
                self.assertEqual(bound.availability, "partial")
                self.assertIsNone(bound.tcp)
                self.assertIn("TCP", bound.bind_errors)
                with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
                    sender.sendto(b"still receiving", address)
                    self.assertEqual(bound.udp.recvfrom(128)[0], b"still receiving")
            finally:
                bound.close()

        again = bind(config)
        try:
            self.assertEqual(again.availability, "ready")
            self.assertEqual(again.tcp.server_address, address)
            self.assertEqual(again.udp.getsockname(), address)
            self.assertFalse(again.bind_errors)
        finally:
            again.close()

    def test_udp_conflict_leaves_tcp_available(self):
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as owner:
            if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                owner.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            owner.bind(("127.0.0.1", 0))
            address = owner.getsockname()
            bound = bind(SyslogListenerConfig(*address))
            try:
                self.assertEqual(bound.availability, "partial")
                self.assertIsNone(bound.udp)
                self.assertIn("UDP", bound.bind_errors)
                self.assertEqual(bound.tcp.server_address, address)
                with socket.create_connection(address, timeout=1):
                    pass
            finally:
                bound.close()
