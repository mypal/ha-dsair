"""Per-room floor heating: the 分集水器 (DiverterWaterCollector, "DW") on a wired controller.

Protocol taken from the 金制空气 Android app 4.14.0
(communication/socket/dto/remotecontrol/dwcollector/DWCollector{Query,Setting,Change}DTO):

* device REMOTE_CONTROL = (10, 52), subbody version 0
* INFO (3): request = uint32 room (255 = all rooms);
  response = count, then per room: room byte + TLV list ended by 0
* STATUS_CONTROL (2): request = room byte + [7, 1, switch] and/or [8, 2, setpoint*10] + 0;
  response = result byte
* STATUS_CHANGE (1): gateway push, one room in the same layout as an INFO item

TLV tags: 1 MAC (6 bytes), 2 online, 6 manifold supported, 7 switch, 8 setpoint*10,
12 match code, 13 (bound HD, unused here).

The room byte is the room id of the air conditioner the wired controller belongs to.
"""

from __future__ import annotations

from enum import IntEnum
import logging
import struct

from .base_bean import BaseBean
from .config import Config
from .ctrl_enum import EnumDevice
from .param import Encode, Param

_LOGGER = logging.getLogger(__name__)

ALL_ROOMS = 255
DW_MIN_TEMP = 5.0
DW_MAX_TEMP = 35.0


class EnumDWCmd(IntEnum):
    STATUS_CHANGE = 1
    STATUS_CONTROL = 2
    INFO = 3


class DWCollector:
    """One room's floor-heating manifold."""

    def __init__(self, gateway_id: str, room_id: int):
        self.gateway_id = gateway_id
        self.room_id = room_id
        self.unit_id = 0
        self.alias = ""
        self.mac: str | None = None
        self.online: int | None = None
        self.manifold: int | None = None
        self.switch: int | None = None
        self.temperature: float | None = None

    @property
    def unique_id(self) -> str:
        return f"daikin_{self.gateway_id}_dw_{self.room_id}"

    def apply(self, item: dict) -> None:
        for key in ("mac", "online", "manifold", "switch", "temperature"):
            value = item.get(key)
            if value is not None:
                setattr(self, key, value)


def parse_dw_item(b: bytes, pos: int) -> tuple[dict, int]:
    """Parse one room entry (room byte + TLV list); return (item, next position)."""
    item: dict = {"room": b[pos]}
    pos += 1
    while pos < len(b):
        tag = b[pos]
        pos += 1
        if tag == 0:
            break
        size = b[pos]
        pos += 1
        raw = b[pos : pos + size]
        pos += size
        if tag == 1 and size == 6:
            item["mac"] = raw.hex().upper()
        elif tag == 2 and size == 1:
            item["online"] = raw[0]
        elif tag == 6 and size == 1:
            item["manifold"] = raw[0]
        elif tag == 7 and size == 1:
            item["switch"] = raw[0]
        elif tag == 8 and size == 2:
            item["temperature"] = struct.unpack("<h", raw)[0] / 10
    return item, pos


class DWQueryParam(Param):
    def __init__(self, room: int = ALL_ROOMS):
        Param.__init__(self, EnumDevice.REMOTE_CONTROL, EnumDWCmd.INFO, True)
        self.subbody_ver = 0
        self.room = room

    def generate_subbody(self, s: Encode, config: Config) -> None:
        s.write4(self.room)


class DWControlParam(Param):
    def __init__(
        self, room: int, switch: int | None = None, temperature: float | None = None
    ):
        Param.__init__(self, EnumDevice.REMOTE_CONTROL, EnumDWCmd.STATUS_CONTROL, True)
        self.subbody_ver = 0
        self.room = room
        self.switch = switch
        self.temperature = temperature

    def generate_subbody(self, s: Encode, config: Config) -> None:
        s.write1(self.room)
        if self.switch is not None:
            s.write1(7)
            s.write1(1)
            s.write1(self.switch)
        if self.temperature is not None:
            s.write1(8)
            s.write1(2)
            s.write2(int(round(self.temperature * 10)))
        s.write1(0)


class DWResult(BaseBean):
    """INFO response or STATUS_CHANGE push for the DW collectors."""

    def __init__(self, cmd_id: int, cmd_type: EnumDWCmd):
        BaseBean.__init__(self, cmd_id, EnumDevice.REMOTE_CONTROL, cmd_type)
        self.items: list[dict] = []

    def load_bytes(self, b: bytes, config: Config) -> None:
        if not b:
            return
        if self.cmd_type == EnumDWCmd.INFO:
            count, pos = b[0], 1
        else:
            count, pos = 1, 0
        for _ in range(count):
            if pos >= len(b):
                break
            item, pos = parse_dw_item(b, pos)
            self.items.append(item)

    def do(self, service) -> None:
        service.set_dw_status(self.items, full=self.cmd_type == EnumDWCmd.INFO)


class DWSettingResult(BaseBean):
    def __init__(self, cmd_id: int):
        BaseBean.__init__(
            self, cmd_id, EnumDevice.REMOTE_CONTROL, EnumDWCmd.STATUS_CONTROL
        )
        self.result: int | None = None

    def load_bytes(self, b: bytes, config: Config) -> None:
        if b:
            self.result = b[0]

    def do(self, service) -> None:
        _LOGGER.debug("DW control result: %s", self.result)


def dw_result_factory(cnt: int, cmd_type: int):
    if cmd_type in (EnumDWCmd.INFO, EnumDWCmd.STATUS_CHANGE):
        return DWResult(cnt, EnumDWCmd(cmd_type))
    if cmd_type == EnumDWCmd.STATUS_CONTROL:
        return DWSettingResult(cnt)
    return None
