"""Room-floor-heating climate entity; does not assume a room-temperature sensor."""
from __future__ import annotations

import time

from homeassistant.components.climate import ClimateEntity, ClimateEntityFeature, HVACMode
from homeassistant.const import ATTR_TEMPERATURE, MAJOR_VERSION, MINOR_VERSION, UnitOfTemperature
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity import DeviceInfo

from .const import DOMAIN, MANUFACTURER


class DsAirRoomHeating(ClimateEntity):
    _attr_has_entity_name = True
    _attr_name = None
    _attr_should_poll = True  # Refresh cached availability even if there are no events.
    _attr_hvac_modes = [HVACMode.OFF, HVACMode.HEAT]
    _attr_min_temp = 15.0
    _attr_max_temp = 25.0
    _attr_target_temperature_step = 0.5
    _attr_temperature_unit = UnitOfTemperature.CELSIUS
    _attr_supported_features = ClimateEntityFeature.TARGET_TEMPERATURE
    if (MAJOR_VERSION, MINOR_VERSION) >= (2024, 2):
        _attr_supported_features |= ClimateEntityFeature.TURN_ON | ClimateEntityFeature.TURN_OFF
    _enable_turn_on_off_backwards_compatibility = False

    def __init__(self, service, gateway_id, panel, room_name):
        self._service = service
        self._mac = panel.mac
        self._attr_unique_id = f"daikin_{gateway_id}_rc_{panel.mac.lower()}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, self.unique_id)},
            name=f"{room_name} 地暖",
            manufacturer=MANUFACTURER,
            via_device=(DOMAIN, gateway_id),
            model="RC",
        )

    @property
    def available(self):
        state = self._service.rc.state(self._mac)
        max_age = max(180, (self._service.get_scan_interval() + 1) * 120)
        return self._service.is_ready() and state is not None and time.monotonic() - state.updated < max_age

    @property
    def target_temperature(self):
        state = self._service.rc.state(self._mac)
        return state.target_temperature if state else None

    @property
    def current_temperature(self):
        # RC 0x08 is the setpoint, NOT measured room temperature.
        return None

    @property
    def hvac_mode(self):
        state = self._service.rc.state(self._mac)
        if state is None:
            return None
        return HVACMode.HEAT if state.enabled else HVACMode.OFF

    async def async_added_to_hass(self):
        self.async_on_remove(self._service.rc.subscribe(self.schedule_update_ha_state))

    async def async_update(self):
        # All network I/O stays on the existing DS-AIR service.
        return

    async def _control(self, **kwargs):
        try:
            # Existing socket interface is blocking, never use it on HA's event loop.
            await self.hass.async_add_executor_job(lambda: self._service.rc.control(self._mac, **kwargs))
        except (OSError, RuntimeError, ValueError) as exc:
            raise HomeAssistantError(f"Room heating control failed: {exc}") from exc
        self.async_write_ha_state()

    async def async_set_temperature(self, **kwargs):
        if ATTR_TEMPERATURE in kwargs:
            await self._control(temperature=kwargs[ATTR_TEMPERATURE])

    async def async_set_hvac_mode(self, hvac_mode):
        if hvac_mode not in (HVACMode.HEAT, HVACMode.OFF):
            raise HomeAssistantError("Unsupported room-heating HVAC mode")
        await self._control(enabled=hvac_mode == HVACMode.HEAT)

    async def async_turn_on(self):
        await self.async_set_hvac_mode(HVACMode.HEAT)

    async def async_turn_off(self):
        await self.async_set_hvac_mode(HVACMode.OFF)
