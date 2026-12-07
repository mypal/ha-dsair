from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import (
    MAJOR_VERSION,
    PERCENTAGE,
    UnitOfDensity,
    UnitOfRatio,
    UnitOfTemperature,
)

FROZEN = MAJOR_VERSION >= 2024


@dataclass(frozen=FROZEN, kw_only=True)
class DsSensorEntityDescription(SensorEntityDescription):
    has_entity_name: bool = True
    state_class: SensorStateClass | None = SensorStateClass.MEASUREMENT
    value_fn: Callable[[Any], Any] | None = lambda x: x


VOC_OPTIONS = ["优", "低", "中", "高"]


SENSOR_DESCRIPTORS = {
    "temp": DsSensorEntityDescription(
        key="temp",
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        device_class=SensorDeviceClass.TEMPERATURE,
        value_fn=lambda x: x / 10,
    ),
    "humidity": DsSensorEntityDescription(
        key="humidity",
        native_unit_of_measurement=PERCENTAGE,
        device_class=SensorDeviceClass.HUMIDITY,
        value_fn=lambda x: x / 10,
    ),
    "pm25": DsSensorEntityDescription(
        key="pm25",
        native_unit_of_measurement=UnitOfDensity.MICROGRAMS_PER_CUBIC_METER,
        device_class=SensorDeviceClass.PM25,
    ),
    "co2": DsSensorEntityDescription(
        key="co2",
        native_unit_of_measurement=UnitOfRatio.PARTS_PER_MILLION,
        device_class=SensorDeviceClass.CO2,
    ),
    "tvoc": DsSensorEntityDescription(
        key="tvoc",
        name="TVOC",
        native_unit_of_measurement=UnitOfDensity.MICROGRAMS_PER_CUBIC_METER,
        device_class=SensorDeviceClass.VOLATILE_ORGANIC_COMPOUNDS,
        suggested_display_precision=0,
        value_fn=lambda x: x * 10,
    ),
    "voc": DsSensorEntityDescription(
        key="voc",
        device_class=SensorDeviceClass.ENUM,
        state_class=None,
        options=VOC_OPTIONS,
        # EnumSensor.Voc，不可用/未知等级映射为 None
        value_fn=lambda x: s if (s := str(x)) in VOC_OPTIONS else None,
    ),
    "hcho": DsSensorEntityDescription(
        key="hcho",
        translation_key="hcho",
        native_unit_of_measurement=UnitOfDensity.MILLIGRAMS_PER_CUBIC_METER,
        value_fn=lambda x: x / 100,
    ),
}


# 阈值（告警上下限）只读传感器描述符
# 换算系数 scale：0.1 = 原始值/10（温度、湿度），1 = 原值（PM2.5、CO2、VOC），
#                 10 = 原始值*10（TVOC），0.01 = 原始值/100（甲醛）
# 32767 表示该阈值未在设备端设置
def _threshold_fn(scale: float):
    def fn(x):
        if x == 32767:
            return None
        return x * scale

    return fn


SENSOR_THRESHOLD_DESCRIPTORS = {
    "temp_upper": DsSensorEntityDescription(
        key="temp_upper",
        translation_key="temp_upper",
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=None,
        value_fn=_threshold_fn(0.1),
    ),
    "temp_lower": DsSensorEntityDescription(
        key="temp_lower",
        translation_key="temp_lower",
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=None,
        value_fn=_threshold_fn(0.1),
    ),
    "humidity_upper": DsSensorEntityDescription(
        key="humidity_upper",
        translation_key="humidity_upper",
        native_unit_of_measurement=PERCENTAGE,
        device_class=SensorDeviceClass.HUMIDITY,
        state_class=None,
        value_fn=_threshold_fn(0.1),
    ),
    "humidity_lower": DsSensorEntityDescription(
        key="humidity_lower",
        translation_key="humidity_lower",
        native_unit_of_measurement=PERCENTAGE,
        device_class=SensorDeviceClass.HUMIDITY,
        state_class=None,
        value_fn=_threshold_fn(0.1),
    ),
    "pm25_upper": DsSensorEntityDescription(
        key="pm25_upper",
        translation_key="pm25_upper",
        native_unit_of_measurement=UnitOfDensity.MICROGRAMS_PER_CUBIC_METER,
        device_class=SensorDeviceClass.PM25,
        state_class=None,
        value_fn=_threshold_fn(1),
    ),
    "pm25_lower": DsSensorEntityDescription(
        key="pm25_lower",
        translation_key="pm25_lower",
        native_unit_of_measurement=UnitOfDensity.MICROGRAMS_PER_CUBIC_METER,
        device_class=SensorDeviceClass.PM25,
        state_class=None,
        value_fn=_threshold_fn(1),
    ),
    "co2_upper": DsSensorEntityDescription(
        key="co2_upper",
        translation_key="co2_upper",
        native_unit_of_measurement=UnitOfRatio.PARTS_PER_MILLION,
        device_class=SensorDeviceClass.CO2,
        state_class=None,
        value_fn=_threshold_fn(1),
    ),
    "co2_lower": DsSensorEntityDescription(
        key="co2_lower",
        translation_key="co2_lower",
        native_unit_of_measurement=UnitOfRatio.PARTS_PER_MILLION,
        device_class=SensorDeviceClass.CO2,
        state_class=None,
        value_fn=_threshold_fn(1),
    ),
}
