"""Local room-floor-heating panels (REMOTE_CONTROL 0x0a/0x34)."""
from __future__ import annotations

from dataclasses import dataclass, replace
from threading import Event, Lock
import logging
import math
import struct
import time

from .ctrl_enum import EnumCmdType, EnumDevice
from .param import Param

_LOGGER = logging.getLogger(__name__)
RC_CHANGE = 1
RC_CONTROL = 2
RC_INFO = 3


@dataclass(frozen=True)
class RcState:
    room_id: int
    mac: str | None = None
    target_temperature: float | None = None
    enabled: bool | None = None
    updated: float = 0.0


def decode_rc(payload: bytes, *, change: bool = False) -> list[RcState]:
    if not payload:
        raise ValueError("Empty RC payload")
    count = 1 if change else payload[0]
    pos = 0 if change else 1
    result = []
    for _ in range(count):
        if pos >= len(payload):
            raise ValueError("Missing RC room ID")
        room_id = payload[pos]
        pos += 1
        fields = {}
        while True:
            if pos >= len(payload):
                raise ValueError("Missing RC TLV terminator")
            tag = payload[pos]
            pos += 1
            if not tag:
                break
            if pos >= len(payload):
                raise ValueError("Missing RC TLV length")
            size = payload[pos]
            pos += 1
            if pos + size > len(payload):
                raise ValueError("Truncated RC TLV")
            if tag in fields:
                raise ValueError("Duplicate RC TLV")
            fields[tag] = payload[pos:pos + size]
            pos += size
        mac = fields.get(1)
        temp = fields.get(8)
        enabled = fields.get(7)
        result.append(RcState(
            room_id,
            mac.hex().upper() if mac is not None and len(mac) == 6 else None,
            struct.unpack("<h", temp)[0] / 10 if temp is not None and len(temp) == 2 else None,
            bool(enabled[0]) if enabled in (b"\x00", b"\x01") else None,
            time.monotonic(),
        ))
    if pos != len(payload):
        raise ValueError("Unexpected trailing RC bytes")
    return result


class RcInfoParam(Param):
    def __init__(self):
        super().__init__(EnumDevice.REMOTE_CONTROL, EnumCmdType.QUERY_STATUS, True)
        self.subbody_ver = 0

    def generate_subbody(self, s, config):
        s.write4(255)


class RcControlParam(Param):
    def __init__(self, room_id, *, temperature=None, enabled=None):
        if not 1 <= room_id <= 254 or (temperature is None) == (enabled is None):
            raise ValueError("Specify exactly one RC control field")
        super().__init__(EnumDevice.REMOTE_CONTROL, EnumCmdType.STATUS_CHANGED, True)
        self.subbody_ver = 0
        self._payload = bytes([room_id])
        if temperature is not None:
            # Conservative range until the full firmware capability is confirmed.
            temperature = float(temperature)
            if not math.isfinite(temperature) or not 15 <= temperature <= 25 or temperature * 2 != round(temperature * 2):
                raise ValueError("RC temperature must be 15–25 °C, in 0.5 °C steps")
            self._payload += b"\x08\x02" + struct.pack("<h", round(temperature * 10))
        else:
            if not isinstance(enabled, bool):
                raise ValueError("RC enable must be bool")
            self._payload += bytes([7, 1, int(enabled)])
        self._payload += b"\0"

    def generate_subbody(self, s, config):
        s.writes(self._payload)


class RcManager:
    """Manage confirmed local snapshots and correlate business responses."""

    def __init__(self, send):
        self._send = send
        self._lock = Lock()
        self._operation = Lock()
        self._states = {}
        self._pending = {}
        self._listeners = set()
        self._closed = False

    def states(self):
        with self._lock:
            return list(self._states.values())

    def state(self, mac):
        with self._lock:
            return self._states.get(mac)

    def subscribe(self, callback):
        with self._lock:
            self._listeners.add(callback)
        def remove():
            with self._lock:
                self._listeners.discard(callback)
        return remove

    def close(self):
        with self._lock:
            self._closed = True
            self._states.clear()
            self._listeners.clear()
            for event, _ in self._pending.values():
                event.set()

    def receive(self, sequence, command, payload):
        """Called on the existing DS-AIR receive thread."""
        states = None
        if command in (RC_INFO, RC_CHANGE):
            states = decode_rc(payload, change=(command == RC_CHANGE))
        with self._lock:
            if self._closed:
                return
            if command == RC_INFO:
                # A full snapshot is the authority for identity and availability.
                self._states = {
                    s.mac: s for s in states
                    if s.mac is not None and s.target_temperature is not None and s.enabled is not None
                }
            elif command == RC_CHANGE:
                for new in states:
                    # Match by known room and, when present, physical MAC.
                    matches = [s for s in self._states.values()
                               if s.room_id == new.room_id and (new.mac is None or s.mac == new.mac)]
                    if len(matches) != 1:
                        continue
                    old = matches[0]
                    self._states[old.mac] = replace(
                        old,
                        target_temperature=old.target_temperature if new.target_temperature is None else new.target_temperature,
                        enabled=old.enabled if new.enabled is None else new.enabled,
                        updated=new.updated,
                    )
            pending = self._pending.get((sequence, command))
            if pending is not None:
                event, _ = pending
                self._pending[(sequence, command)] = (event, payload)
                event.set()
            listeners = tuple(self._listeners) if states is not None else ()
        for callback in listeners:
            try:
                callback()
            except Exception:
                _LOGGER.exception("RC state listener failed")

    def _request(self, param, command, timeout):
        event = Event()
        key = (param.cmd_id, command)
        deadline = time.monotonic() + timeout
        with self._lock:
            if self._closed:
                raise RuntimeError("RC gateway closed")
            self._pending[key] = (event, None)
        try:
            self._send(param, deadline)
            if not event.wait(max(0.0, deadline - time.monotonic())):
                raise TimeoutError("RC business response timed out")
            with self._lock:
                _, response = self._pending[key]
            if response is None:
                raise RuntimeError("RC gateway closed before response")
            return response
        finally:
            with self._lock:
                self._pending.pop(key, None)

    def discover(self, timeout=3):
        with self._operation:
            self._request(RcInfoParam(), RC_INFO, timeout)
        return self.states()

    def poll(self):
        # Unsupported gateways do not receive periodic RC requests.
        if self.states():
            self._send(RcInfoParam(), time.monotonic() + 5)

    def control(self, mac, *, temperature=None, enabled=None):
        """Verify identity, send one idempotent write, verify via a fresh snapshot."""
        with self._operation:
            self._request(RcInfoParam(), RC_INFO, 5)
            state = self.state(mac)
            if state is None:
                raise RuntimeError("RC panel no longer discovered")
            if sum(s.room_id == state.room_id for s in self.states()) != 1:
                raise RuntimeError("Multiple RC panels share the same room ID; refusing ambiguous control")
            param = RcControlParam(state.room_id, temperature=temperature, enabled=enabled)
            response = self._request(param, RC_CONTROL, 6)
            if response != b"\0":
                raise RuntimeError(f"RC control rejected: {response.hex()}")
            for _ in range(3):
                time.sleep(1)
                self._request(RcInfoParam(), RC_INFO, 5)
                state = self.state(mac)
                if state and (temperature is None or state.target_temperature == float(temperature)) and (enabled is None or state.enabled == enabled):
                    return
            raise RuntimeError("RC control could not be verified; check the panel")
