"""大金空气传感器运行状态（只读）binary sensor。"""
from __future__ import annotations

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN, MANUFACTURER
from .ds_air_service import Sensor, Service
from .ds_air_service.dao import build_sensor_device_name


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
):
    """Set up the DS-AIR sensor running state binary sensors."""
    service: Service = hass.data[DOMAIN][config_entry.entry_id]
    async_add_entities(
        [DsSensorSwitch(service, device) for device in service.get_sensors()]
    )


class DsSensorSwitch(BinarySensorEntity):
    """Representation of a Daikin air sensor running state (read-only)."""

    _attr_has_entity_name = True
    _attr_translation_key = "switch_on_off"
    _attr_device_class = BinarySensorDeviceClass.RUNNING
    _attr_should_poll = False

    def __init__(self, service: Service, device: Sensor):
        """Initialize the sensor running state binary sensor."""
        self._device = device
        self._attr_unique_id = f"switch_{device.unique_id}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, device.unique_id)},
            name=build_sensor_device_name(device.alias),
            manufacturer=MANUFACTURER,
            via_device=(DOMAIN, device.gateway_id),
        )
        self._parse_data(device)
        service.register_sensor_hook(device.unique_id, self._handle_sensor_hook)

    def _parse_data(self, device: Sensor) -> None:
        """Parse data sent by gateway."""
        self._attr_available = device.connected
        self._attr_is_on = bool(device.switch_on_off)

    def _handle_sensor_hook(self, device: Sensor) -> None:
        """Handle sensor status change."""
        self._parse_data(device)
        self.schedule_update_ha_state()
