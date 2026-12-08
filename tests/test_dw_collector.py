from pathlib import Path
import select  # noqa: F401 — preload stdlib select before ds_air/select.py
import struct
import sys
import unittest


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "custom_components" / "ds_air"))

from ds_air_service import service as service_module  # noqa: E402
from ds_air_service.config import Config  # noqa: E402
from ds_air_service.dao import Room  # noqa: E402
from ds_air_service.decoder import decoder  # noqa: E402
from ds_air_service.dw import (  # noqa: E402
    DWControlParam,
    DWQueryParam,
    DWResult,
    DWSettingResult,
)
from ds_air_service.service import Service  # noqa: E402

# 真实网关（DTA117D611，固件 03.21.00）返回的分集水器 INFO 子报文，设备 MAC 已替换为假值。
# 房间 2/3/4/6 支持分集水器（全部关闭，设定 34 / 35 / 34.5 / 25.5 °C），房间 5 不支持。
INFO_SUBBODY = bytes.fromhex(
    "05020106020000000001020101060101070100080254010c"
    "01000d010100030106020000000002020101060101070100"
    "08025e010c01000d01010004010602000000000302010106"
    "0101070100080259010c01000d0101000501060200000000"
    "040201010601000006010602000000000502010106010107"
    "01000802ff000c01000d010100"
)


def frame(dev_type: int, dev_id: int, cmd: int, subbody: bytes, ver: int = 0) -> bytes:
    body = struct.pack("<BBBBIBIBH", 13, 0, ver, 0, 7, dev_type, dev_id, 1, cmd) + subbody
    return struct.pack("<BH", 2, len(body)) + body + b"\x03"


def make_config() -> Config:
    config = Config()
    config.gateway_id = "gw"
    return config


def make_rooms() -> list[Room]:
    rooms = []
    for room_id, alias in ((2, "小房间"), (3, "次卧"), (4, "主卧"), (5, "客厅左"), (6, "客厅右")):
        room = Room()
        room.id = room_id
        room.alias = alias
        rooms.append(room)
    return rooms


class DWProtocolTests(unittest.TestCase):
    def test_info_response_is_decoded(self):
        result, rest = decoder(frame(10, 52, 3, INFO_SUBBODY), make_config())

        self.assertIsInstance(result, DWResult)
        self.assertEqual(rest, b"")
        self.assertEqual([item["room"] for item in result.items], [2, 3, 4, 5, 6])
        self.assertEqual(
            result.items[0],
            {
                "room": 2,
                "mac": "020000000001",
                "online": 1,
                "manifold": 1,
                "switch": 0,
                "temperature": 34.0,
            },
        )
        self.assertEqual(result.items[2]["temperature"], 34.5)
        self.assertEqual(result.items[3], {"room": 5, "mac": "020000000004", "online": 1, "manifold": 0})
        self.assertEqual(result.items[4]["temperature"], 25.5)

    def test_query_frame(self):
        data = DWQueryParam().to_string(make_config())

        self.assertEqual(data[0], 2)
        self.assertEqual(data[-1], 3)
        self.assertEqual(struct.unpack("<H", data[1:3])[0], len(data) - 4)
        self.assertEqual(data[5], 0)  # subbody version
        self.assertEqual(data[11], 10)
        self.assertEqual(struct.unpack("<I", data[12:16])[0], 52)
        self.assertEqual(struct.unpack("<H", data[17:19])[0], 3)
        self.assertEqual(data[19:-1], struct.pack("<I", 255))

    def test_control_frames(self):
        config = make_config()

        on = DWControlParam(6, switch=1).to_string(config)
        self.assertEqual(struct.unpack("<H", on[17:19])[0], 2)
        self.assertEqual(on[19:-1], bytes([6, 7, 1, 1, 0]))

        temp = DWControlParam(4, temperature=22.5).to_string(config)
        self.assertEqual(temp[19:-1], bytes([4, 8, 2]) + struct.pack("<H", 225) + b"\x00")

        both = DWControlParam(3, switch=0, temperature=20).to_string(config)
        self.assertEqual(both[19:-1], bytes([3, 7, 1, 0, 8, 2]) + struct.pack("<H", 200) + b"\x00")

    def test_setting_result_and_unknown_command(self):
        result, _ = decoder(frame(10, 52, 2, b"\x00"), make_config())
        self.assertIsInstance(result, DWSettingResult)
        self.assertEqual(result.result, 0)

        result, _ = decoder(frame(10, 52, 9, b"\x01"), make_config())
        self.assertEqual(type(result).__name__, "UnknownResult")


class DWServiceTests(unittest.TestCase):
    def setUp(self):
        self.config = make_config()
        self.service = Service()
        self.service._config = self.config
        self.service._rooms = make_rooms()
        self.sent = []

        def fake_send(param):
            self.sent.append(param)
            if isinstance(param, DWQueryParam):
                result, _ = decoder(frame(10, 52, 3, INFO_SUBBODY), self.config)
                result.do(self.service)

        self.service.send_msg = fake_send

    def test_init_creates_only_rooms_with_manifold(self):
        self.service._init_dws(None)

        self.assertEqual(
            [(dw.room_id, dw.alias, dw.unique_id) for dw in self.service.get_dws()],
            [
                (2, "小房间", "daikin_gw_dw_2"),
                (3, "次卧", "daikin_gw_dw_3"),
                (4, "主卧", "daikin_gw_dw_4"),
                (6, "客厅右", "daikin_gw_dw_6"),
            ],
        )

    def test_status_push_updates_room_and_calls_hook(self):
        self.service._init_dws(None)
        self.service._ready = True
        dw = self.service.get_dws()[3]
        calls = []
        self.service.register_dw_hook(dw, lambda: calls.append(dw.room_id))

        push = bytes([6, 7, 1, 1, 8, 2]) + struct.pack("<h", 220) + b"\x00"
        result, _ = decoder(frame(10, 52, 1, push), self.config)
        result.do(self.service)

        self.assertEqual((dw.switch, dw.temperature), (1, 22.0))
        self.assertEqual(calls, [6])
        self.assertEqual(self.service.get_dws()[0].switch, 0)

    def test_control_sends_room_of_wired_controller(self):
        self.service._init_dws(None)
        original_timer = service_module.Timer

        class NoTimer:
            daemon = False

            def __init__(self, *args):
                pass

            def start(self):
                pass

        service_module.Timer = NoTimer
        try:
            self.service.dw_control(self.service.get_dws()[1], switch=1)
        finally:
            service_module.Timer = original_timer

        self.assertIsInstance(self.sent[-1], DWControlParam)
        self.assertEqual((self.sent[-1].room, self.sent[-1].switch), (3, 1))

    def test_gateway_without_dw_support(self):
        service = Service()
        service._config = self.config
        service._rooms = make_rooms()
        service.send_msg = lambda param: None

        service._init_dws(service_module.time.monotonic() + 0.3)

        self.assertEqual(service.get_dws(), [])


if __name__ == "__main__":
    unittest.main()
