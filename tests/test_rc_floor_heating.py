"""Protocol fixtures use anonymous MACs, no machine or account identifiers."""
from pathlib import Path
import select  # noqa: F401 — preload stdlib select
import sys
import struct
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "custom_components" / "ds_air"))

from ds_air_service.config import Config
from ds_air_service.decoder import decoder, take_protocol_frames
from ds_air_service.rc import (
    RcManager, RcInfoParam, RcControlParam, RC_INFO, RC_CONTROL, RC_CHANGE, decode_rc,
)


def sample(temp=20.0, enabled=True):
    rooms = bytearray([4])
    for room, mac, target, switch in [
        (3, "001122334401", 21.0, False),
        (4, "001122334402", 15.0, True),
        (5, "001122334403", temp, enabled),
        (6, "001122334404", 15.0, True),
    ]:
        rooms.extend(bytes([room, 1, 6]) + bytes.fromhex(mac))
        rooms.extend(bytes([2, 1, 1, 6, 1, 1, 7, 1, int(switch), 8, 2]))
        rooms.extend(struct.pack("<h", round(target * 10)))
        rooms.extend(bytes([12, 1, 0, 13, 1, 8, 0]))
    return bytes(rooms)


def response(seq, command, payload):
    return struct.pack("<BHBBBBIBIBH", 2, 16 + len(payload), 13, 0, 0, 0, seq, 10, 52, 0, command) + payload + b"\x03"


class RCTest(unittest.TestCase):
    def test_exact_frames(self):
        param = RcInfoParam()
        param._cmd_id = 3
        self.assertEqual(param.to_string(Config()).hex(), "0214000d000000030000000a34000000010300ff00000003")
        param = RcControlParam(5, temperature=19.5)
        param._cmd_id = 575
        self.assertEqual(param.to_string(Config()).hex(), "0216000d0000003f0200000a34000000010200050802c3000003")
        # Switch control format established from the APK, not yet field-tested.
        self.assertEqual(RcControlParam(5, enabled=False).to_string(Config())[19:-1], bytes.fromhex("0507010000"))

    def test_snapshot_and_push(self):
        manager = RcManager(lambda *_: None)
        service = type("MockService", (), {"rc": manager})()
        parsed, rest = decoder(response(3, RC_INFO, sample()), Config())
        self.assertFalse(rest)
        parsed.do(service)
        self.assertEqual(len(manager.states()), 4)
        self.assertEqual(manager.state("001122334403").target_temperature, 20.0)
        payload = bytes.fromhex("0501060011223344030802c30000")
        parsed, _ = decoder(response(9, RC_CHANGE, payload), Config())
        parsed.do(service)
        self.assertEqual(manager.state("001122334403").target_temperature, 19.5)
        self.assertTrue(manager.state("001122334403").enabled)
        with self.assertRaises(ValueError):
            decode_rc(sample()[:-1])

    def test_control_business_response_and_read_back(self):
        state = {"temp":20.0, "enabled":True}
        writes = []
        manager = None
        def send(param, deadline):
            wire = param.to_string(Config())
            command = int.from_bytes(wire[17:19], "little")
            if command == RC_INFO:
                manager.receive(param.cmd_id, RC_INFO, sample(state["temp"], state["enabled"]))
            else:
                writes.append(wire[19:-1])
                field = wire[20]
                if field == 8:
                    state["temp"] = struct.unpack_from("<h", wire, 22)[0] / 10
                elif field == 7:
                    state["enabled"] = bool(wire[22])
                manager.receive(param.cmd_id, RC_CONTROL, b"\0")
        manager = RcManager(send)
        with patch("ds_air_service.rc.time.sleep"):
            manager.discover()
            manager.control("001122334403", temperature=19.5)
            self.assertEqual(manager.state("001122334403").target_temperature, 19.5)
            manager.control("001122334403", enabled=False)
            self.assertFalse(manager.state("001122334403").enabled)
        self.assertEqual(len(writes),2)

    def test_fragmented_and_coalesced_tcp_frames(self):
        packet = response(3, RC_INFO, sample())
        buffer = bytearray(packet[:80])
        self.assertEqual(list(take_protocol_frames(buffer)), [])
        buffer.extend(packet[80:] + b"\x02\0\0\x03" + packet[:15])
        self.assertEqual(list(take_protocol_frames(buffer)), [packet, b"\x02\0\0\x03"])
        self.assertEqual(buffer, packet[:15])
        buffer.extend(packet[15:])
        self.assertEqual(list(take_protocol_frames(buffer)), [packet])
        self.assertFalse(buffer)

    def test_unknown_panels_and_invalid_setpoints(self):
        manager = RcManager(lambda *_: None)
        manager.receive(1, RC_INFO, sample())
        manager.receive(2, RC_CHANGE, bytes.fromhex("050106FFFFFFFFFFFF0802c30000"))
        self.assertEqual(manager.state("001122334403").target_temperature, 20.0)
        with self.assertRaises(ValueError):
            RcControlParam(5, temperature=100)
        with self.assertRaises(ValueError):
            RcControlParam(5, temperature=19.1)


if __name__ == "__main__":
    unittest.main()
