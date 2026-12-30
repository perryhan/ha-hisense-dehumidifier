"""Data update coordinator for Hisense devices."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from homeassistant.components import persistent_notification
from homeassistant.core import HomeAssistant
from homeassistant.config_entries import ConfigEntry
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import (
    CONF_MOBILE_NOTIFY_ENABLED,
    CONF_MOBILE_NOTIFY_TARGETS,
    DEFAULT_MOBILE_NOTIFY_ENABLED,
    DOMAIN,
)
from .pyhisenseapi import HiSenseDehumidifier

import logging

_LOGGER = logging.getLogger(__name__)


class HisenseDataUpdateCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Coordinator for a single verified Hisense dehumidifier."""

    def __init__(
        self,
        hass: HomeAssistant,
        client: HiSenseDehumidifier,
        config_entry: ConfigEntry | None = None,
    ) -> None:
        """Initialize the coordinator."""
        self.client = client
        super().__init__(
            hass,
            _LOGGER,
            config_entry=config_entry,
            name=f"{DOMAIN}_{client.device_id}",
            update_interval=timedelta(seconds=10),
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
            raise UpdateFailed("Failed to fetch Hisense dehumidifier status") from err
        if not status:
            raise UpdateFailed("Failed to fetch Hisense dehumidifier status")
        await self._async_handle_water_tank_alert(status)
        return status

    async def _async_handle_water_tank_alert(self, status: dict[str, Any]) -> None:
        """水箱满/倒空时告警（只在状态翻转时发一次，不重复刷屏）。

        两路通知：
        1. HA 内部持久通知（始终开启，倒水后自动消失）
        2. 手机推送（默认通知全部 notify.mobile_app_* 服务；可在集成选项中
           关闭，或只选择部分手机/平板接收）
        """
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
            # 保持原来的全家提醒默认行为；可用选项关闭，或限定到部分目标。
            options = self.config_entry.options if self.config_entry else {}
            if options.get(
                CONF_MOBILE_NOTIFY_ENABLED, DEFAULT_MOBILE_NOTIFY_ENABLED
            ):
                services = self.hass.services.async_services().get("notify", {})
                raw_targets = options.get(CONF_MOBILE_NOTIFY_TARGETS, [])
                if raw_targets is None:
                    raw_targets = []
                if not isinstance(raw_targets, (list, tuple)):
                    raw_targets = [raw_targets]
                if raw_targets:
                    targets = raw_targets
                else:
                    # No explicit restriction: preserve the original behaviour
                    # and alert every mobile_app notify service that HA exposes.
                    targets = sorted(
                        name
                        for name in services
                        if isinstance(name, str) and name.startswith("mobile_app_")
                    )
                seen = set()
                for service_name in targets:
                    if not isinstance(service_name, str):
                        _LOGGER.warning("Skipping invalid water tank notify target")
                        continue
                    if not service_name:
                        _LOGGER.warning("Skipping invalid water tank notify target")
                        continue
                    if service_name in seen:
                        continue
                    seen.add(service_name)
                    if (
                        not service_name.startswith("mobile_app_")
                        or service_name not in services
                    ):
                        _LOGGER.warning(
                            "Skipping unavailable water tank notify target: %s",
                            service_name,
                        )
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
                        _LOGGER.warning(
                            "Water tank push failed via %s (%s)",
                            service_name,
                            type(err).__name__,
                        )
        else:
            persistent_notification.async_dismiss(self.hass, notification_id)

    def async_update_from_client(self) -> None:
        """Push the client's cached status into Home Assistant listeners."""
        self.async_set_updated_data(self.client.get_status())
