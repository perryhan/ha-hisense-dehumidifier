import asyncio
import time

from homeassistant.components.number import NumberEntity, NumberEntityDescription, NumberMode
from homeassistant.const import UnitOfTemperature, PERCENTAGE
from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.dispatcher import async_dispatcher_connect, async_dispatcher_send
from homeassistant.helpers.entity import EntityCategory

from .const import DOMAIN, climate_limits_signal
from .entity import HisenseEntity

# 与 select 一致的指令保持窗口
COMMAND_HOLD_SECONDS = 60

# 除湿机目标湿度设置后的短保持窗口：设备云端 index[5] 同步有延迟，
# 指令成功后立即回读可能拿到旧值，短时间内以命令值显示，避免"设置后回弹"。
DEHUMIDIFIER_COMMAND_HOLD_SECONDS = 12

CLIMATE_LIMIT_DESCRIPTIONS: tuple[NumberEntityDescription, ...] = (
    NumberEntityDescription(
        key="climate_min_temp",
        translation_key="climate_min_temp",
        entity_category=EntityCategory.CONFIG,
        native_min_value=0,
        native_max_value=100,
        native_step=1,
        mode=NumberMode.SLIDER,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
    ),
    NumberEntityDescription(
        key="climate_max_temp",
        translation_key="climate_max_temp",
        entity_category=EntityCategory.CONFIG,
        native_min_value=0,
        native_max_value=100,
        native_step=1,
        mode=NumberMode.SLIDER,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
    ),
)


FRIDGE_TEMP_DESCRIPTIONS: tuple[NumberEntityDescription, ...] = (
    NumberEntityDescription(
        key="refrigerator_temp_control",
        translation_key="refrigerator_temp_control",
        native_min_value=2,
        native_max_value=8,
        native_step=1,
        mode=NumberMode.SLIDER,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        icon="mdi:thermometer",
    ),
    NumberEntityDescription(
        key="freeze_temp_control",
        translation_key="freeze_temp_control",
        native_min_value=-25,
        native_max_value=-15,
        native_step=1,
        mode=NumberMode.SLIDER,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        icon="mdi:snowflake-thermometer",
    ),
)


DEHUMIDIFIER_HUMIDITY_DESCRIPTIONS: tuple[NumberEntityDescription, ...] = (
    NumberEntityDescription(
        key="dehumidifier_target_humidity",
        translation_key="dehumidifier_target_humidity",
        native_min_value=30,
        native_max_value=80,
        native_step=1,
        mode=NumberMode.SLIDER,
        native_unit_of_measurement=PERCENTAGE,
        icon="mdi:water-percent",
    ),
)


async def async_setup_entry(hass, config_entry, async_add_entities):
    coordinators = hass.data[DOMAIN][config_entry.entry_id]
    ac_coordinators = [
        c for c in coordinators.values() if c.device_type == "空调"
    ]
    fridge_coordinators = [
        c for c in coordinators.values() if c.device_type == "冰箱"
    ]
    dehumidifier_coordinators = [
        c for c in coordinators.values() if c.device_type == "除湿机"
    ]

    entities = [
        HisenseClimateLimitNumber(coordinator, desc, desc.key == "climate_min_temp")
        for coordinator in ac_coordinators
        for desc in CLIMATE_LIMIT_DESCRIPTIONS
    ]

    fridge_entities = [
        HisenseFridgeTemperatureNumber(coordinator, desc)
        for coordinator in fridge_coordinators
        for desc in FRIDGE_TEMP_DESCRIPTIONS
    ]

    dehumidifier_entities = [
        HisenseDehumidifierHumidityNumber(coordinator, desc)
        for coordinator in dehumidifier_coordinators
        for desc in DEHUMIDIFIER_HUMIDITY_DESCRIPTIONS
    ]

    async_add_entities(entities + fridge_entities + dehumidifier_entities)


class HisenseClimateLimitNumber(HisenseEntity, NumberEntity):
    """Configuration slider for climate min or max temperature bound (0–100 °C)."""

    entity_description: NumberEntityDescription

    def __init__(self, coordinator, description: NumberEntityDescription, is_min: bool):
        super().__init__(coordinator, description.key, description.key)
        self.entity_description = description
        self._is_min = is_min

    @property
    def native_value(self) -> float | None:
        if self._is_min:
            return float(self.client.climate_min_temp)
        return float(self.client.climate_max_temp)

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                climate_limits_signal(self.client.device_id),
                self._handle_limits_updated,
            )
        )

    @callback
    def _handle_limits_updated(self, *_args):
        self.async_write_ha_state()

    async def async_set_native_value(self, value: float) -> None:
        v = int(max(0, min(100, round(value))))
        if self._is_min:
            self.client.climate_min_temp = v
            if self.client.climate_min_temp > self.client.climate_max_temp:
                self.client.climate_max_temp = self.client.climate_min_temp
        else:
            self.client.climate_max_temp = v
            if self.client.climate_max_temp < self.client.climate_min_temp:
                self.client.climate_min_temp = self.client.climate_max_temp
        async_dispatcher_send(self.hass, climate_limits_signal(self.client.device_id))
        self.async_write_ha_state()


class HisenseFridgeTemperatureNumber(HisenseEntity, NumberEntity):
    entity_description: NumberEntityDescription

    def __init__(self, coordinator, description: NumberEntityDescription):
        super().__init__(coordinator, description.key, description.key, description.icon)
        self.entity_description = description

    @property
    def native_value(self) -> float | None:
        work_mode = self.status.get("work_mode", "自定义")

        if self.entity_description.key == "refrigerator_temp_control":
            if work_mode == "智能":
                return 5.0
            if work_mode == "速冷":
                return 2.0
            return float(self.status.get("refrigerator_set_temperature", 5))

        if work_mode == "智能":
            return -18.0
        if work_mode == "速冷":
            return -16.0
        return float(self.status.get("freeze_set_temperature", -18))

    async def async_set_native_value(self, value: float) -> None:
        v = round(value)

        if self.entity_description.key == "refrigerator_temp_control":
            success = await self.client.set_refrigerator_temperature(v)
            label = "refrigerator"
            data_key = "refrigerator_set_temperature"
        else:
            success = await self.client.set_freeze_temperature(v)
            label = "freezer"
            data_key = "freeze_set_temperature"
        if not success:
            raise HomeAssistantError(f"Failed to set Hisense {label} temperature")

        self.coordinator.data[data_key] = v

        work_mode = self.status.get("work_mode", "自定义")
        if work_mode == "智能" or work_mode == "速冷":
            self.coordinator.data["work_mode"] = "自定义"
            self.coordinator.data["work_mode_id"] = 0

            if self.entity_description.key == "refrigerator_temp_control":
                if work_mode == "智能":
                    self.coordinator.data["freeze_set_temperature"] = -18
                else:
                    self.coordinator.data["freeze_set_temperature"] = -16
            else:
                if work_mode == "智能":
                    self.coordinator.data["refrigerator_set_temperature"] = 5
                else:
                    self.coordinator.data["refrigerator_set_temperature"] = 2

        self.coordinator.async_set_updated_data(self.coordinator.data)

        await asyncio.sleep(5)
        await self.coordinator.async_request_refresh()


class HisenseDehumidifierHumidityNumber(HisenseEntity, NumberEntity):
    """除湿机目标湿度调节 (30-80%)。"""

    entity_description: NumberEntityDescription

    def __init__(self, coordinator, description: NumberEntityDescription):
        super().__init__(coordinator, description.key, description.key, description.icon)
        self.entity_description = description
        self._commanded_value = None
        self._commanded_at = 0.0

    @property
    def available(self) -> bool:
        # 关机、水箱已满或模式不是「正常」时设备不接受目标湿度指令，实体置为不可用
        if self.status.get("water_tank_full", False):
            return False
        if not self.status.get("power_on", False):
            return False
        return self.status.get("mode") == "normal"

    @property
    def extra_state_attributes(self) -> dict[str, str]:
        """说明实体为何不可用，便于前端定位。"""
        mode = self.status.get("mode")
        if self.status.get("water_tank_full", False):
            return {"reason": "水箱已满"}
        if not self.status.get("power_on", False):
            return {"reason": "设备未开机"}
        if mode != "normal":
            mode_name = {"dry": "干衣", "smart": "智能"}.get(mode, str(mode))
            return {"reason": f"当前是「{mode_name}」模式，请先切换到「正常」模式才能设置目标湿度"}
        return {}

    @property
    def native_value(self) -> float | None:
        # 设置后短窗口内显示命令值，规避云端 index[5] 同步延迟导致的回弹。
        if (
            self._commanded_value is not None
            and (time.monotonic() - self._commanded_at) < DEHUMIDIFIER_COMMAND_HOLD_SECONDS
        ):
            return float(self._commanded_value)
        val = self.status.get("target_humidity")
        if val is not None:
            return float(val)
        return None

    async def async_set_native_value(self, value: float) -> None:
        v = int(max(30, min(80, round(value))))
        # 先校验当前电源状态：设备关机/离线时不接受任何指令。
        if not self.status.get("power_on", False):
            raise HomeAssistantError("设备未开机或离线，无法设置目标湿度")
        # 实测（2026-12-09 云端直连取证）：目标湿度 cmdId=7 只在「正常」模式被接受，
        # 干衣模式返回 resultCode=1、智能模式返回 resultCode=3，设备会拒绝且不改值。
        # 因此这里先给出明确提示，避免用户以为是 HA 坏了。
        mode = self.status.get("mode")
        if mode != "normal":
            mode_name = {"dry": "干衣", "smart": "智能"}.get(mode, str(mode))
            raise HomeAssistantError(
                f"当前是「{mode_name}」模式，设备不接受目标湿度设置，请先切换到「正常」模式"
            )
        success = await self.client.set_target_humidity(v)
        if not success:
            raise HomeAssistantError("Failed to set dehumidifier target humidity")

        # 记录命令值与时间，短保持窗口内以命令值显示，等云端同步后再切回真实回读
        self._commanded_value = v
        self._commanded_at = time.monotonic()
        self.coordinator.async_update_from_client()
        await self.coordinator.async_request_refresh()
