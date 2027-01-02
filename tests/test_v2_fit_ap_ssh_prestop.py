"""Synthetic first-dial cancellation tests; never open a socket."""

from threading import Event
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from netconsole.application.rail_transit import v2_fit_ap_host_session as host

_ADDRESS = "192.0.2.1"
_FINGERPRINT = "SHA256:" + "A" * 43


def _relay():
    return host.SiteSshRelayRoute(
        host.SiteSshRelayConfiguration("192.0.2.2", 2222, _FINGERPRINT, "synthetic", "synthetic"),
        host.SiteSshTargetKey(_ADDRESS, 22, _FINGERPRINT),
    )


class TestFitApSshPrestop(TestCase):
    def test_preexisting_stop_skips_direct_and_relay_dial(self):
        for relay in (None, _relay()):
            with self.subTest(relayed=relay is not None):
                stop = Event()
                stop.set()
                connector = Mock()
                with (
                    patch.object(host.socket, "create_connection", side_effect=OSError("synthetic dial")) as dial,
                    patch.object(host, "SiteSshRelayTransport") as transport,
                    self.assertRaises(InterruptedError),
                ):
                    host._establish_target_ssh(_ADDRESS, 22, stop, {"conn_timeout": 3}, connector, relay)
                dial.assert_not_called()
                transport.assert_not_called()
                connector.assert_not_called()

    def test_unstopped_dial_preserves_endpoint_timeout_and_relay_host_key(self):
        for relay in (None, _relay()):
            with self.subTest(relayed=relay is not None):
                stop = Event()
                tcp = object()
                session = Mock(host=_ADDRESS, protocol="ssh", RETURN="\n")
                connector = Mock(return_value=session)
                with (
                    patch.object(host.socket, "create_connection", return_value=tcp) as dial,
                    patch.object(host, "SiteSshRelayTransport") as transport,
                ):
                    session.establish_connection.side_effect = lambda: self.assertEqual(
                        session.key_policy, relay.target,
                    ) if relay is not None else None
                    result, owned = host._establish_target_ssh(
                        _ADDRESS, 22, stop, {"conn_timeout": 3}, connector, relay,
                    )
                self.assertIs(result, session)
                session.establish_connection.assert_called_once_with()
                session.write_channel.assert_called_once_with(session.RETURN)
                session.session_preparation.assert_called_once_with()
                kwargs = connector.call_args.kwargs
                self.assertIs(kwargs["auto_connect"], False)
                self.assertEqual(kwargs["conn_timeout"], 3)
                if relay is None:
                    dial.assert_called_once_with((_ADDRESS, 22), timeout=3)
                    transport.assert_not_called()
                    self.assertIs(owned, tcp)
                    self.assertIs(kwargs["sock"], tcp)
                else:
                    dial.assert_called_once_with((relay.jump.host, relay.jump.port), timeout=3)
                    transport.assert_called_once_with(tcp)
                    self.assertIs(owned, transport.return_value)
                    owned.open_target.assert_called_once()
                    self.assertEqual(owned.open_target.call_args.args, (relay.jump, _ADDRESS, 22))
                    self.assertIs(owned.open_target.call_args.kwargs["stop"], stop)
                    self.assertIs(kwargs["sock"], owned.open_target.return_value)
                    self.assertIs(kwargs["ssh_strict"], True)
                    self.assertIs(kwargs["system_host_keys"], False)
                    self.assertIs(kwargs["alt_host_keys"], False)

    def test_stop_after_capacity_transfer_releases_slot_without_dial(self):
        for relay in (None, _relay()):
            with self.subTest(relayed=relay is not None):
                stop = Event()
                release = Mock()
                credential = SimpleNamespace(port=22, username="synthetic", password="synthetic")

                def transfer(token):
                    self.assertIs(token, stop)
                    stop.set()
                    return release

                with (
                    patch.object(host, "take_native_ssh_dispatch_slot", side_effect=transfer) as take,
                    patch.object(host, "reserve_native_ssh_slot") as reserve,
                    patch.object(host.socket, "create_connection", side_effect=OSError("synthetic dial")) as dial,
                    self.assertRaises(InterruptedError),
                ):
                    host._open_target_ssh(_ADDRESS, credential, stop, connector=Mock(), relay=relay)
                take.assert_called_once_with(stop)
                reserve.assert_not_called()
                release.assert_called_once_with()
                dial.assert_not_called()
