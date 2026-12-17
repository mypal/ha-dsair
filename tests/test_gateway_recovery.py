import select  # noqa: F401 - preload stdlib before ds_air/select.py
import socket
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "custom_components/ds_air"))
from ds_air_service import service as ds  # noqa: E402
from ds_air_service.ctrl_enum import EnumDevice  # noqa: E402


class GatewayRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.service = ds.Service()
        self.sock = Mock()
        with patch.object(ds.socket, "socket", return_value=self.sock), patch.object(
            ds.RecvThread, "start"
        ):
            self.client = ds.SocketClient("localhost", 8008, self.service, ds.Config())

    def test_connect_sets_keepalive_and_recv_timeout(self):
        self.assertTrue(self.service.is_connected)
        self.sock.settimeout.assert_any_call(ds.SOCKET_TIMEOUT_SECONDS)
        self.sock.settimeout.assert_called_with(ds.RECV_TIMEOUT_SECONDS)
        self.sock.setsockopt.assert_any_call(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)

    def test_failed_connect_closes_only_private_candidate(self):
        candidate = Mock()

        def fail(_address):
            self.client.destroy()
            raise OSError("unreachable")

        candidate.connect.side_effect = fail
        with patch.object(ds.socket, "socket", return_value=candidate):
            self.assertFalse(self.client.do_connect(reconnecting=True))
        candidate.close.assert_called_once()
        self.assertIsNone(self.client._s)
        self.assertFalse(self.service.is_connected)

    def test_sender_wakes_receiver_without_opening_another_socket(self):
        self.sock.sendall.side_effect = BrokenPipeError()
        with patch.object(ds.socket, "socket") as factory:
            with self.assertRaises(BrokenPipeError):
                self.client.send(ds.HeartbeatParam())
            factory.assert_not_called()
        self.sock.shutdown.assert_called_once_with(socket.SHUT_RDWR)

    def test_reconnect_handshakes_before_publishing_and_notifies_hooks(self):
        events = []
        self.service.register_connection_hook(events.append)
        candidate = Mock()
        candidate.sendall.side_effect = lambda _data: self.assertIsNone(self.client._s)
        with patch.object(ds.socket, "socket", return_value=candidate):
            self.client._reconnect("test")
        candidate.sendall.assert_called_once()
        self.assertIs(self.client._s, candidate)
        self.assertEqual(events, [False, True])
        self.assertTrue(self.service.is_connected)

    def test_recv_reconnects_on_eof_and_timeout(self):
        heartbeat_packet = b"\x02\x00\x00\x03"
        first_reconnect = Mock()
        first_reconnect.recv.side_effect = TimeoutError("timed out")
        second_reconnect = Mock()
        second_reconnect.recv.return_value = heartbeat_packet
        self.sock.recv.return_value = b""

        with patch.object(
            ds.socket, "socket", side_effect=[first_reconnect, second_reconnect]
        ), patch.object(ds.time, "sleep"):
            results = self.client.recv()

        self.assertEqual(len(results), 1)
        first_reconnect.sendall.assert_called_once()
        second_reconnect.sendall.assert_called_once()
        self.assertIs(self.client._s, second_reconnect)

    def test_poll_status_queries_both_legacy_and_new_aircons(self):
        legacy = Mock(room_id=1, unit_id=0)
        new = Mock(room_id=2, unit_id=0)
        self.service._aircons = [legacy]
        self.service._new_aircons = [new]
        sent = []
        with patch.object(self.service, "send_msg", side_effect=sent.append):
            self.service.poll_status()
        targets = [
            (p.target, getattr(p, "device", None))
            for p in sent
            if isinstance(p, ds.AirConQueryStatusParam)
        ]
        self.assertIn((EnumDevice.AIRCON, legacy), targets)
        self.assertIn((EnumDevice.NEWAIRCON, new), targets)

    def test_watchdog_detects_silent_gateway_and_stopped_threads(self):
        service = self.service
        service._ready = True
        service._socket_client = self.client
        self.client._recv_thread = Mock()
        service._heartbeat_thread = Mock()
        service._scan_interval = 5
        service.last_recv = 0.0

        self.assertIsNone(service.recovery_reason(899.0))
        self.assertEqual(
            service.recovery_reason(900.0), "gateway silent beyond heartbeat timeout"
        )

        service.last_recv = 900.0
        self.assertIsNone(service.recovery_reason(901.0))

        service._heartbeat_thread.is_alive.return_value = False
        self.assertEqual(service.recovery_reason(901.0), "heartbeat thread stopped")

        service._heartbeat_thread.is_alive.return_value = True
        self.client._recv_thread.is_alive.return_value = False
        self.assertEqual(service.recovery_reason(901.0), "receiver thread stopped")


if __name__ == "__main__":
    unittest.main()
