from contextlib import contextmanager
from queue import Queue
import socket
from threading import Event, Thread
import unittest

from netconsole.services.local_network_services.syslog_tcp_transport import open_integer_syslog_tcp


@contextmanager
def running_listener(submit, report, **options):
    stopping = Event()
    with open_integer_syslog_tcp(
        ("127.0.0.1", 0), stop_requested=stopping, submit=submit,
        report_rejection=report, **options,
    ) as server:
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
        thread.start()
        try:
            yield server.server_address
        finally:
            stopping.set()
            server.shutdown()
            thread.join(timeout=2)
            if thread.is_alive():
                raise AssertionError("TCP listener did not stop")


class IntegerSyslogTcpTransportTest(unittest.TestCase):
    def test_same_port_mixed_frames_preserve_original_payloads(self):
        received, rejected = Queue(), Queue()

        def submit(payload, peer, transport):
            received.put((payload, transport))
            return True

        with running_listener(submit, lambda *args: rejected.put(args)) as address:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
                udp.bind(address)
                with socket.create_connection(address, timeout=2) as first:
                    payload = b"<13>raw\nembedded\xff\r"
                    count = str(len(payload)).encode()
                    first.sendall(count[:1])
                    first.sendall(count[1:] + b" " + payload[:4])
                    first.sendall(payload[4:] + b"<34>line\r\n<14>next\n")
                    self.assertEqual(received.get(timeout=2), (payload, "TCP"))
                    self.assertEqual(received.get(timeout=2), (b"<34>line", "TCP"))
                    self.assertEqual(received.get(timeout=2), (b"<14>next", "TCP"))
                with socket.create_connection(address, timeout=2) as second:
                    second.sendall(b"<13>after reconnect\n")
                    self.assertEqual(received.get(timeout=2), (b"<13>after reconnect", "TCP"))
        self.assertTrue(rejected.empty())

    def test_ingress_admission_pauses_reads_and_refusal_closes_connection(self):
        seen, rejected = Queue(), Queue()
        release = Event()

        def submit(payload, peer, transport):
            seen.put(payload)
            if payload == b"<13>first":
                release.wait(timeout=2)
                return True
            return False

        with running_listener(submit, lambda peer, reason: rejected.put(reason)) as address:
            with socket.create_connection(address, timeout=2) as client:
                client.sendall(b"<13>first\n<13>refused\n<13>not delivered\n")
                try:
                    self.assertEqual(seen.get(timeout=1), b"<13>first")
                    self.assertTrue(seen.empty())
                finally:
                    release.set()
                self.assertEqual(seen.get(timeout=1), b"<13>refused")
                self.assertEqual(rejected.get(timeout=1), "ingress_not_admitted")
                self.assertEqual(client.recv(1), b"")
                self.assertTrue(seen.empty())

    def test_truncated_or_oversized_is_never_delivered(self):
        received, rejected = Queue(), Queue()

        def submit(*args):
            received.put(args)
            return True

        with running_listener(submit, lambda peer, reason: rejected.put(reason), max_payload=12) as address:
            for content, evidence in ((b"10 abc", "truncated"), (b"13 ", "invalid")):
                with socket.create_connection(address, timeout=2) as client:
                    client.sendall(content)
                    client.shutdown(socket.SHUT_WR)
                    self.assertIn(evidence, rejected.get(timeout=2))
                    self.assertEqual(client.recv(1), b"")
        self.assertTrue(received.empty())
