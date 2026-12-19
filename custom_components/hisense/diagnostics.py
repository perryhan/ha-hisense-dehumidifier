"""Diagnostics support for the Hisense dehumidifier integration."""

from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .const import DOMAIN

# 凭据、账号与可识别账号的信息不进入公开 issue。
# 保留 device_id / device_code / device_type_name / raw_status 供新型号适配分析。
TO_REDACT = {
    "refresh_token",
    "access_token",
    "token",
    "password",
    "username",
    "wifi_id",
}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for a config entry, safe to attach to a public issue."""
    entry_devices = entry.data.get("devices", [])
    runtime = hass.data.get(DOMAIN, {}).get(entry.entry_id, {})
    device_diag: dict[str, Any] = {}
    for device in entry_devices:
        device_id = device.get("device_id", "unknown")
        coordinator = runtime.get(device_id)
        status = coordinator.data if coordinator is not None else None
        device_diag[device_id] = {
            "device_info": async_redact_data(device, TO_REDACT),
            "status": async_redact_data(status or {}, TO_REDACT),
        }
    return {
        "entry_data": async_redact_data(dict(entry.data), TO_REDACT),
        "devices": device_diag,
    }
