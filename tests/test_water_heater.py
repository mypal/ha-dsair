"""HD（地暖主机）water_heater 实体：推送回调的线程安全与设定温度。"""

import importlib
from pathlib import Path
import sys
import threading
import types
import unittest
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
PKG = "_ds_air_water_heater_under_test"


def _module(name, **attrs):
    mod = types.ModuleType(name)
    mod.__path__ = []
    for key, value in attrs.items():
        setattr(mod, key, value)
    # 未列出的名字统一返回 MagicMock（PEP 562 模块级 __getattr__）
    mod.__getattr__ = lambda attr: MagicMock(name=f"{name}.{attr}")
    return mod


class MockWaterHeaterEntity:
    """只保留本测试需要的部分；current_temperature 默认为 None。"""

    hass = None

    @property
    def unique_id(self):
        return getattr(self, "_attr_unique_id", None)

    @property
    def current_temperature(self):
        return None

    @property
    def target_temperature(self):
        return None

    def async_write_ha_state(self):
        pass

    def schedule_update_ha_state(self, force_refresh=False):
        pass


class MockWaterHeaterEntityFeature:
    TARGET_TEMPERATURE = 1
    OPERATION_MODE = 2


def _load_water_heater():
    """以独立包名加载 water_heater.py，不执行 ds_air/__init__.py。"""
    ha_modules = {
        "homeassistant": _module("homeassistant"),
        "homeassistant.components": _module("homeassistant.components"),
        "homeassistant.components.water_heater": _module(
            "homeassistant.components.water_heater",
            WaterHeaterEntity=MockWaterHeaterEntity,
            WaterHeaterEntityFeature=MockWaterHeaterEntityFeature,
            STATE_HEAT_PUMP="heat_pump",
            STATE_OFF="off",
        ),
        "homeassistant.components.climate": _module("homeassistant.components.climate"),
        "homeassistant.components.sensor": _module("homeassistant.components.sensor"),
        "homeassistant.config_entries": _module("homeassistant.config_entries"),
        "homeassistant.const": _module(
            "homeassistant.const", ATTR_TEMPERATURE="temperature", PRECISION_TENTHS=0.1
        ),
        "homeassistant.core": _module("homeassistant.core"),
        "homeassistant.helpers": _module("homeassistant.helpers"),
        "homeassistant.helpers.entity": _module("homeassistant.helpers.entity"),
        "homeassistant.helpers.entity_platform": _module(
            "homeassistant.helpers.entity_platform"
        ),
    }
    pkg = types.ModuleType(PKG)
    pkg.__path__ = [str(ROOT / "custom_components" / "ds_air")]
    with patch.dict(sys.modules, {**ha_modules, PKG: pkg}):
        water_heater = importlib.import_module(f"{PKG}.water_heater")
        dao = importlib.import_module(f"{PKG}.ds_air_service.dao")
    return water_heater, dao


water_heater, dao = _load_water_heater()


def _make_entity():
    service = MagicMock()
    hd = types.SimpleNamespace(unique_id="hd_1_0", alias="地暖主机", status=dao.HDStatus())
    entity = water_heater.DsWaterHeater(service, hd)
    service.register_hd_hook.assert_called_once()
    hook = service.register_hd_hook.call_args.args[1]
    entity.async_write_ha_state = MagicMock(
        side_effect=AssertionError("async_write_ha_state 不能在接收线程中调用")
    )
    entity.schedule_update_ha_state = MagicMock()
    return entity, hook


class WaterHeaterTests(unittest.TestCase):
    def test_push_from_receiver_thread_uses_thread_safe_update(self):
        entity, hook = _make_entity()
        entity.hass = MagicMock()
        errors = []

        def receiver():
            try:
                hook(status=dao.HDStatus(warm_temperature=35))
            except Exception as err:  # noqa: BLE001
                errors.append(err)

        thread = threading.Thread(target=receiver)
        thread.start()
        thread.join()

        self.assertEqual(errors, [])
        entity.async_write_ha_state.assert_not_called()
        entity.schedule_update_ha_state.assert_called_once()

    def test_push_before_added_to_hass_is_ignored(self):
        entity, hook = _make_entity()
        entity.hass = None
        hook(status=dao.HDStatus(warm_temperature=30))
        entity.schedule_update_ha_state.assert_not_called()
        # 状态仍然被记录，加入 HA 后会写入
        self.assertEqual(entity.target_temperature, 30)

    def test_warm_temperature_is_target_not_current(self):
        entity, hook = _make_entity()
        entity.hass = MagicMock()
        self.assertIsNone(entity.target_temperature)
        hook(status=dao.HDStatus(warm_temperature=35))
        self.assertEqual(entity.target_temperature, 35)
        self.assertIsNone(entity.current_temperature)


if __name__ == "__main__":
    unittest.main()
