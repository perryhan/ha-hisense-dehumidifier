import asyncio
import time

from homeassistant.components.select import SelectEntity, SelectEntityDescription
from homeassistant.exceptions import HomeAssistantError

from .const import DOMAIN
from .entity import HisenseEntity

# 指令保持窗口：用户下发指令后，UI 在该时间内保持指令值，
# 避免设备状态回读噪声（或设备仅单向响应）导致界面瞬时被回滚。
COMMAND_HOLD_SECONDS = 60

import logging
_LOGGER = logging.getLogger(__name__)

WORK_MODE_OPTIONS = ["智能", "速冷"]
VARIATION_MODE_OPTIONS = ["母婴", "0℃养鲜", "原鲜"]

WORK_MODE_MAP = {
    "智能": 64,
    "速冷": 65,
}

VARIATION_MODE_MAP = {
    "母婴": 64,
    "0℃养鲜": 32,
    "原鲜": 16,
}

FRIDGE_SELECT_DESCRIPTIONS: tuple[SelectEntityDescription, ...] = (
    SelectEntityDescription(
        key="work_mode_select",
        translation_key="work_mode_select",
        options=WORK_MODE_OPTIONS,
        icon="mdi:format-list-bulleted",
    ),
    SelectEntityDescription(
        key="variation_mode_select",
        translation_key="variation_mode_select",
        options=VARIATION_MODE_OPTIONS,
        icon="mdi:format-list-bulleted",
    ),
)

# 除湿机模式 / 风速选项（中文显示，内部映射到 API 英文值）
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
    fridge_coordinators = [
        c for c in coordinators.values() if c.device_type == "冰箱"
    ]
    dehumidifier_coordinators = [
        c for c in coordinators.values() if c.device_type == "除湿机"
    ]

    entities = [
        HisenseFridgeModeSelect(coordinator, desc)
        for coordinator in fridge_coordinators
        for desc in FRIDGE_SELECT_DESCRIPTIONS
    ]

    dehumidifier_entities = [
        HisenseDehumidifierSelect(coordinator, desc)
        for coordinator in dehumidifier_coordinators
        for desc in DEHUMIDIFIER_SELECT_DESCRIPTIONS
    ]

    async_add_entities(entities + dehumidifier_entities)


class HisenseFridgeModeSelect(HisenseEntity, SelectEntity):
    entity_description: SelectEntityDescription

    def __init__(self, coordinator, description: SelectEntityDescription):
        super().__init__(coordinator, description.key, description.key, description.icon)
        self.entity_description = description

    @property
    def available(self) -> bool:
        return True

    @property
    def options(self) -> list[str]:
        if self.entity_description.key == "work_mode_select":
            current_mode = self.status.get("work_mode")
            if current_mode == "自定义" and current_mode not in WORK_MODE_OPTIONS:
                return WORK_MODE_OPTIONS + ["自定义"]
        return self.entity_description.options

    @property
    def current_option(self) -> str | None:
        if self.entity_description.key == "work_mode_select":
            return self.status.get("work_mode")
        return self.status.get("variation_mode")

    async def async_select_option(self, option: str) -> None:
        if self.entity_description.key == "work_mode_select":
            mode_id = WORK_MODE_MAP.get(option)
            if mode_id is None:
                raise HomeAssistantError(f"无效的工作模式选项: {option}")
            success = await self.coordinator.client.set_fridge_mode(mode_id)
            if not success:
                raise HomeAssistantError("Failed to set Hisense refrigerator work mode")

            self.coordinator.data["work_mode"] = option
            self.coordinator.data["work_mode_id"] = mode_id

            if option == "智能":
                self.coordinator.data["refrigerator_set_temperature"] = 5
                self.coordinator.data["freeze_set_temperature"] = -18
            elif option == "速冷":
                self.coordinator.data["refrigerator_set_temperature"] = 2
                self.coordinator.data["freeze_set_temperature"] = -16
        else:
            mode_id = VARIATION_MODE_MAP.get(option)
            if mode_id is None:
                raise HomeAssistantError(f"无效的变温模式选项: {option}")
            success = await self.coordinator.client.set_variation_mode(mode_id)
            if not success:
                raise HomeAssistantError(
                    "Failed to set Hisense refrigerator variation mode"
                )

            self.coordinator.data["variation_mode"] = option
            self.coordinator.data["variation_mode_id"] = mode_id

        self.coordinator.async_set_updated_data(self.coordinator.data)

        await asyncio.sleep(5)
        await self.coordinator.async_request_refresh()


class HisenseDehumidifierSelect(HisenseEntity, SelectEntity):
    """除湿机模式 / 风速选择实体。"""

    entity_description: SelectEntityDescription

    def __init__(self, coordinator, description: SelectEntityDescription):
        super().__init__(coordinator, description.key, description.key, description.icon)
        self.entity_description = description
        # 指令保持：记录用户最近一次下发的选项与时刻
        self._commanded_option = None
        self._commanded_at = 0.0

    @property
    def available(self) -> bool:
        # 关机或水箱已满时设备本身不接受指令，实体置为不可用
        if self.status.get("water_tank_full", False):
            return False
        return self.status.get("power_on", False)

    @property
    def current_option(self) -> str | None:
        # 不再使用「指令保持」遮罩：选项一律以云端回读为准，
        # 这样手机 APP 改模式/风速后 HA 能立刻反映真实状态。
        if self.entity_description.key == "dehumidifier_mode_select":
            api_mode = self.status.get("mode")
            if api_mode is None:
                return None
            return DEHUMIDIFIER_MODE_FROM_API.get(api_mode)
        elif self.entity_description.key == "dehumidifier_fan_speed_select":
            api_fan = self.status.get("fan_mode")
            if api_fan is None:
                return None
            return DEHUMIDIFIER_FAN_FROM_API.get(api_fan)
        return None

    async def async_select_option(self, option: str) -> None:
        if self.entity_description.key == "dehumidifier_mode_select":
            api_mode = DEHUMIDIFIER_MODE_TO_API.get(option)
            if api_mode is None:
                raise HomeAssistantError(f"无效的模式选项: {option}")
            success = await self.coordinator.client.set_mode(api_mode)
            if not success:
                raise HomeAssistantError("Failed to set dehumidifier mode")
            self.coordinator.data["mode"] = api_mode
            self.coordinator.data["mode_id"] = self.coordinator.client.mode_reverse.get(api_mode)
        elif self.entity_description.key == "dehumidifier_fan_speed_select":
            api_fan = DEHUMIDIFIER_FAN_TO_API.get(option)
            if api_fan is None:
                raise HomeAssistantError(f"无效的风速选项: {option}")
            success = await self.coordinator.client.set_fan_speed(api_fan)
            if not success:
                raise HomeAssistantError("Failed to set dehumidifier fan speed")
            self.coordinator.data["fan_mode"] = api_fan
            self.coordinator.data["fan_mode_id"] = self.coordinator.client.fan_reverse.get(api_fan)

        # 记录用户指令以便 UI 保持，随后立即刷新确认设备实际状态
        self._commanded_option = option
        self._commanded_at = time.time()
        self.coordinator.async_set_updated_data(self.coordinator.data)
        await asyncio.sleep(3)
        await self.coordinator.async_request_refresh()
