import asyncio
import time

from homeassistant.components.number import NumberEntity, NumberEntityDescription, NumberMode
from homeassistant.const import PERCENTAGE
from homeassistant.exceptions import HomeAssistantError

from .const import DOMAIN
from .entity import HisenseEntity
from .profiles import TARGET_HUMIDITY

# 除湿机目标湿度设置后的短保持窗口：设备云端 index[5] 同步有延迟。
DEHUMIDIFIER_COMMAND_HOLD_SECONDS = 12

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
    async_add_entities(
        HisenseDehumidifierHumidityNumber(coordinator, description)
        for coordinator in coordinators.values()
        for description in DEHUMIDIFIER_HUMIDITY_DESCRIPTIONS
    )


class HisenseDehumidifierHumidityNumber(HisenseEntity, NumberEntity):
    """Verified dehumidifier target humidity control (30-80%)."""

    entity_description: NumberEntityDescription

    def __init__(self, coordinator, description: NumberEntityDescription):
        super().__init__(coordinator, description.key, description.key, description.icon)
        self.entity_description = description
        self._commanded_value = None
        self._commanded_at = 0.0

    @property
    def available(self) -> bool:
        if not super().available or not self.client.supports_command(TARGET_HUMIDITY):
            return False
        if self.status.get("water_tank_full", False):
            return False
        if not self.status.get("power_on", False):
            return False
        return self.status.get("mode") == "normal"

    @property
    def extra_state_attributes(self) -> dict[str, str]:
        if not self.client.supports_command(TARGET_HUMIDITY):
            return {"reason": "该设备身份未经过控制验证，仅支持只读"}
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
        if (
            self._commanded_value is not None
            and (time.monotonic() - self._commanded_at) < DEHUMIDIFIER_COMMAND_HOLD_SECONDS
        ):
            return float(self._commanded_value)
        val = self.status.get("target_humidity")
        return float(val) if val is not None else None

    async def async_set_native_value(self, value: float) -> None:
        if not self.client.supports_command(TARGET_HUMIDITY):
            raise HomeAssistantError(
                "This Hisense dehumidifier identity is read-only until target humidity control is verified"
            )
        if self.status.get("water_tank_full", False):
            raise HomeAssistantError("水箱已满，请先倒水后再设置目标湿度")
        v = int(max(30, min(80, round(value))))
        if not self.status.get("power_on", False):
            raise HomeAssistantError("设备未开机或离线，无法设置目标湿度")
        mode = self.status.get("mode")
        if mode != "normal":
            mode_name = {"dry": "干衣", "smart": "智能"}.get(mode, str(mode))
            raise HomeAssistantError(
                f"当前是「{mode_name}」模式，设备不接受目标湿度设置，请先切换到「正常」模式"
            )
        success = await self.client.set_target_humidity(v)
        if not success:
            raise HomeAssistantError("Failed to set dehumidifier target humidity")
        self._commanded_value = v
        self._commanded_at = time.monotonic()
        self.coordinator.async_update_from_client()
        await self.coordinator.async_request_refresh()
