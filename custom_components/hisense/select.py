import asyncio

from homeassistant.components.select import SelectEntity, SelectEntityDescription
from homeassistant.exceptions import HomeAssistantError

from .const import DOMAIN
from .entity import HisenseEntity
from .profiles import FAN_SPEED, MODE

DEHUMIDIFIER_MODE_OPTIONS = ["智能", "正常", "干衣"]
DEHUMIDIFIER_MODE_TO_API = {"智能": "smart", "正常": "normal", "干衣": "dry"}
DEHUMIDIFIER_MODE_FROM_API = {"smart": "智能", "normal": "正常", "dry": "干衣"}

DEHUMIDIFIER_FAN_OPTIONS = ["自动风", "低风", "高风"]
DEHUMIDIFIER_FAN_TO_API = {"自动风": "auto", "低风": "low", "高风": "high"}
DEHUMIDIFIER_FAN_FROM_API = {"auto": "自动风", "low": "低风", "high": "高风"}

DEHUMIDIFIER_SELECT_DESCRIPTIONS: tuple[SelectEntityDescription, ...] = (
    SelectEntityDescription(
        key="dehumidifier_mode_select",
        translation_key="dehumidifier_mode_select",
        options=DEHUMIDIFIER_MODE_OPTIONS,
        icon="mdi:swap-horizontal",
    ),
    SelectEntityDescription(
        key="dehumidifier_fan_speed_select",
        translation_key="dehumidifier_fan_speed_select",
        options=DEHUMIDIFIER_FAN_OPTIONS,
        icon="mdi:fan",
    ),
)


async def async_setup_entry(hass, config_entry, async_add_entities):
    coordinators = hass.data[DOMAIN][config_entry.entry_id]
    async_add_entities(
        HisenseDehumidifierSelect(coordinator, description)
        for coordinator in coordinators.values()
        for description in DEHUMIDIFIER_SELECT_DESCRIPTIONS
    )


class HisenseDehumidifierSelect(HisenseEntity, SelectEntity):
    """Verified dehumidifier mode or fan-speed selection entity."""

    entity_description: SelectEntityDescription

    def __init__(self, coordinator, description: SelectEntityDescription):
        super().__init__(coordinator, description.key, description.key, description.icon)
        self.entity_description = description
        self._command = (
            MODE
            if description.key == "dehumidifier_mode_select"
            else FAN_SPEED
        )

    @property
    def available(self) -> bool:
        if not super().available or not self.client.supports_command(self._command):
            return False
        if self.status.get("water_tank_full", False):
            return False
        return bool(self.status.get("power_on", False))

    @property
    def current_option(self) -> str | None:
        if self.entity_description.key == "dehumidifier_mode_select":
            api_mode = self.status.get("mode")
            return DEHUMIDIFIER_MODE_FROM_API.get(api_mode) if api_mode is not None else None
        api_fan = self.status.get("fan_mode")
        return DEHUMIDIFIER_FAN_FROM_API.get(api_fan) if api_fan is not None else None

    def _require_command(self) -> None:
        if not self.client.supports_command(self._command):
            raise HomeAssistantError(
                "This Hisense dehumidifier identity is read-only until this control is verified"
            )
        if self.status.get("water_tank_full", False):
            raise HomeAssistantError("水箱已满，请先倒水后再调节")
        if not self.status.get("power_on", False):
            raise HomeAssistantError("设备未开机，请先开机再调节")

    async def async_select_option(self, option: str) -> None:
        self._require_command()
        if self.entity_description.key == "dehumidifier_mode_select":
            api_mode = DEHUMIDIFIER_MODE_TO_API.get(option)
            if api_mode is None:
                raise HomeAssistantError(f"无效的模式选项: {option}")
            success = await self.coordinator.client.set_mode(api_mode)
            if not success:
                raise HomeAssistantError("Failed to set dehumidifier mode")
            self.coordinator.data["mode"] = api_mode
            self.coordinator.data["mode_id"] = self.coordinator.client.mode_reverse.get(api_mode)
        else:
            api_fan = DEHUMIDIFIER_FAN_TO_API.get(option)
            if api_fan is None:
                raise HomeAssistantError(f"无效的风速选项: {option}")
            success = await self.coordinator.client.set_fan_speed(api_fan)
            if not success:
                raise HomeAssistantError("Failed to set dehumidifier fan speed")
            self.coordinator.data["fan_mode"] = api_fan
            self.coordinator.data["fan_mode_id"] = self.coordinator.client.fan_reverse.get(api_fan)
        self.coordinator.async_set_updated_data(self.coordinator.data)
        await asyncio.sleep(3)
        await self.coordinator.async_request_refresh()
