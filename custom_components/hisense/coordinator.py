"""Data update coordinator for Hisense devices."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from homeassistant.components import persistent_notification
from homeassistant.core import HomeAssistant
from homeassistant.config_entries import ConfigEntry
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import DOMAIN
from .pyhisenseapi import HiSenseAC, HiSenseFridge, HiSenseDehumidifier

import logging

_LOGGER = logging.getLogger(__name__)


class HisenseDataUpdateCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Coordinator for a single Hisense device (AC / Fridge / Dehumidifier)."""

    def __init__(
        self,
        hass: HomeAssistant,
        client: HiSenseAC | HiSenseFridge | HiSenseDehumidifier,
        device_type: str = "空调",
        config_entry: ConfigEntry | None = None,
    ) -> None:
        """Initialize the coordinator."""
        self.client = client
        self.device_type = device_type
        # 除湿机状态刷新加快到 10 秒，其它设备维持 30 秒
        interval = timedelta(seconds=10) if device_type == "除湿机" else timedelta(seconds=30)
        super().__init__(
            hass,
            _LOGGER,
            config_entry=config_entry,
            name=f"{DOMAIN}_{client.device_id}",
            update_interval=interval,
        )

    async def _async_setup(self) -> None:
        """Refresh the cloud access token before the first status fetch."""
        try:
            refreshed = await self.client.refresh()
        except Exception as err:
            raise UpdateFailed("Failed to refresh Hisense access token") from err
        if refreshed:
            return
        raise UpdateFailed("Failed to refresh Hisense access token")

    async def _async_update_data(self) -> dict[str, Any]:
        """Fetch fresh state from the Hisense cloud."""
        try:
            status = await self.client.check_status()
        except Exception as err:
            raise UpdateFailed(f"Failed to fetch Hisense {self.device_type} status") from err
        if not status:
            raise UpdateFailed(f"Failed to fetch Hisense {self.device_type} status")
        await self._async_handle_water_tank_alert(status)
        return status

    async def _async_handle_water_tank_alert(self, status: dict[str, Any]) -> None:
        """水箱满/倒空时告警（只在状态翻转时发一次，不重复刷屏）。

        两路通知：
        1. HA 内部持久通知（侧边栏铃铛，倒水后自动消失）
        2. 手机推送（HA Companion App，需已登录并开启通知）
        """
        if self.device_type != "除湿机":
            return
        full_now = bool(status.get("water_tank_full", False))
        full_before = bool((self.data or {}).get("water_tank_full", False))
        if full_now == full_before:
            return

        device_name = getattr(self.client, "device_name", "") or "海信除湿机"
        notification_id = f"hisense_water_tank_{self.client.device_id}"

        if full_now:
            persistent_notification.async_create(
                self.hass,
                f"**{device_name}** 水箱已满，设备已停止运行。\n\n"
                "请倒空水箱后再开机；水满期间电源开关在 HA 中显示为不可用。",
                title="⚠️ 除湿机水箱已满",
                notification_id=notification_id,
            )
            # 手机推送：找出所有 mobile_app_* 通知服务，逐个发
            try:
                services = self.hass.services.async_services().get("notify", {})
            except Exception:  # noqa: BLE001
                services = {}
            for service_name in services:
                if not service_name.startswith("mobile_app_"):
                    continue
                try:
                    await self.hass.services.async_call(
                        "notify",
                        service_name,
                        {
                            "title": "⚠️ 除湿机水箱已满",
                            "message": f"{device_name} 水箱已满，已自动停机。请倒水后再开机。",
                            "data": {"tag": notification_id, "channel": "alarm_stream"},
                        },
                        blocking=False,
                    )
                    _LOGGER.info("Water tank alert pushed via notify.%s", service_name)
                except Exception as err:  # noqa: BLE001
                    _LOGGER.warning("Water tank push failed via %s: %s", service_name, err)
        else:
            persistent_notification.async_dismiss(self.hass, notification_id)

    def async_update_from_client(self) -> None:
        """Push the client's cached status into Home Assistant listeners."""
        self.async_set_updated_data(self.client.get_status())
