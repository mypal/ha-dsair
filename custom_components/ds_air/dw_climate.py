"""Per-room floor heating (分集水器 on the wired controller) as climate entities.

Only on/off and the room setpoint are available; the gateway does not report a
current room temperature for these, so current_temperature stays empty.
"""

from __future__ import annotations

import logging

from homeassistant.components.climate import (
    ClimateEntity,
    ClimateEntityFeature,
    HVACMode,
)
from homeassistant.const import ATTR_TEMPERATURE, PRECISION_TENTHS, UnitOfTemperature
from homeassistant.helpers.entity import DeviceInfo

from .const import DOMAIN, MANUFACTURER
from .ds_air_service import Service
from .ds_air_service.dw import DW_MAX_TEMP, DW_MIN_TEMP, DWCollector

_LOGGER = logging.getLogger(__name__)


class DsFloorHeating(ClimateEntity):
    """One room's floor-heating manifold."""

    _attr_has_entity_name = True
    _attr_name = None
    _attr_should_poll = False
    _attr_hvac_modes = [HVACMode.OFF, HVACMode.HEAT]
    _attr_supported_features = (
        ClimateEntityFeature.TARGET_TEMPERATURE
        | ClimateEntityFeature.TURN_ON
        | ClimateEntityFeature.TURN_OFF
    )
    _attr_native_temperature_unit = UnitOfTemperature.CELSIUS
    _attr_precision = PRECISION_TENTHS
    _attr_target_temperature_step = 0.5
    _attr_min_temp = DW_MIN_TEMP
    _attr_max_temp = DW_MAX_TEMP
    _enable_turn_on_off_backwards_compatibility = False

    def __init__(self, service: Service, dw: DWCollector):
        self.service = service
        self._dw = dw
        self._attr_unique_id = dw.unique_id
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, dw.unique_id)},
            name=f"{dw.alias}地暖",
            manufacturer=MANUFACTURER,
            model="分集水器",
        )
        service.register_dw_hook(dw, self._status_change_hook)

    def _status_change_hook(self) -> None:
        # Called from the socket receiver thread.
        if self.hass is not None:
            self.schedule_update_ha_state()

    @property
    def available(self) -> bool:
        return self._dw.online != 0

    @property
    def hvac_mode(self) -> HVACMode | None:
        if self._dw.switch is None:
            return None
        return HVACMode.HEAT if self._dw.switch == 1 else HVACMode.OFF

    @property
    def native_target_temperature(self) -> float | None:
        return self._dw.temperature

    @property
    def extra_state_attributes(self) -> dict:
        return {"room_id": self._dw.room_id}

    async def _send(self, switch: int | None = None, temperature: float | None = None):
        await self.hass.async_add_executor_job(
            self.service.dw_control, self._dw, switch, temperature
        )

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        if hvac_mode == HVACMode.HEAT:
            switch = 1
        elif hvac_mode == HVACMode.OFF:
            switch = 0
        else:
            _LOGGER.warning("Unsupported floor heating mode: %s", hvac_mode)
            return
        await self._send(switch=switch)
        self._dw.switch = switch
        self.async_write_ha_state()

    async def async_turn_on(self) -> None:
        await self.async_set_hvac_mode(HVACMode.HEAT)

    async def async_turn_off(self) -> None:
        await self.async_set_hvac_mode(HVACMode.OFF)

    async def async_set_temperature(self, **kwargs) -> None:
        temperature = kwargs.get(ATTR_TEMPERATURE)
        hvac_mode = kwargs.get("hvac_mode")
        if hvac_mode is not None:
            await self.async_set_hvac_mode(hvac_mode)
        if temperature is None:
            return
        temperature = max(DW_MIN_TEMP, min(DW_MAX_TEMP, float(temperature)))
        await self._send(temperature=temperature)
        self._dw.temperature = temperature
        self.async_write_ha_state()
