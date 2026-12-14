import select  # noqa: F401 - preload stdlib before ds_air/select.py
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "custom_components/ds_air"))
from ds_air_service import service as ds  # noqa: E402


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.service = ds.Service()
        self.sock = Mock()
        with patch.object(ds.socket, "socket", return_value=self.sock), patch.object(
            ds.RecvThread, "start"
        ):
            self.client = ds.SocketClient("localhost", 8008, self.service, ds.Config())

    def test_failed_connect_closes_only_private_candidate(self):
        candidate = Mock()

        def fail(address):
            self.client.destroy()
            raise OSError("unreachable")

        candidate.connect.side_effect = fail
        with patch.object(ds.socket, "socket", return_value=candidate):
            self.assertFalse(self.client.do_connect(reconnecting=True))
        candidate.close.assert_called_once()
        self.assertIsNone(self.client._s)

    def test_sender_wakes_receiver_without_opening_another_socket(self):
        self.sock.sendall.side_effect = BrokenPipeError()
        with patch.object(ds.socket, "socket") as factory:
            with self.assertRaises(BrokenPipeError):
                self.client.send(ds.HeartbeatParam())
            factory.assert_not_called()
        self.sock.shutdown.assert_called_once_with(ds.socket.SHUT_RDWR)

    def test_reconnect_handshakes_before_publishing(self):
        candidate = Mock()
        candidate.sendall.side_effect = lambda data: self.assertIsNone(self.client._s)
        with patch.object(ds.socket, "socket", return_value=candidate):
            self.client._reconnect()
        candidate.sendall.assert_called_once()
        self.assertIs(self.client._s, candidate)

    def test_watchdog_checks_replies_and_both_threads(self):
        service = self.service
        service._ready = True
        service._socket_client = self.client
        self.client._recv_thread = Mock()
        service._heartbeat_thread = Mock()
        service.last_sensor_reply = 0
        self.assertIsNone(service.recovery_reason(901))
        sensor = Mock(unique_id="room")
        service.set_sensors([sensor])
        self.assertEqual(service.recovery_reason(901), "sensor replies overdue")
        with patch.object(ds.time, "monotonic", return_value=901):
            service.set_sensors_status([sensor])
        self.assertIsNone(service.recovery_reason(902))
        service._heartbeat_thread.is_alive.return_value = False
        self.assertEqual(service.recovery_reason(902), "heartbeat stopped")
        self.client._recv_thread.is_alive.return_value = False
        self.assertEqual(service.recovery_reason(902), "receiver stopped")
