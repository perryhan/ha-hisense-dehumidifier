import aiohttp
from aiohttp.resolver import ThreadedResolver
from homeassistant import config_entries, core

from .const import DOMAIN
from .coordinator import HisenseDataUpdateCoordinator
from .pyhisenseapi import HiSenseAC, HiSenseFridge, HiSenseDehumidifier


async def async_setup_entry(hass: core.HomeAssistant, entry: config_entries.ConfigEntry):
    hass.data.setdefault(DOMAIN, {})
    hass.data[DOMAIN].setdefault("_sessions", {})
    hass.data[DOMAIN][entry.entry_id] = {}
    # Windows 环境下 aiohttp 默认异步 DNS 解析器超时，使用 ThreadedResolver 绕过
    session = aiohttp.ClientSession(
        connector=aiohttp.TCPConnector(resolver=ThreadedResolver())
    )
    hass.data[DOMAIN]["_sessions"][entry.entry_id] = session
    for device_info in entry.data["devices"]:
        device_id = device_info["device_id"]
        wifi_id = device_info["wifi_id"]
        refresh_token = device_info["refresh_token"]
        device_type = device_info.get("device_type", "空调")
        device_type_name = device_info.get("device_type_name", "")
        device_name = device_info.get("device_name", "")
        device_code = device_info.get("device_code", "")

        friendly_name = f"{device_type_name}_{device_name}" if device_type_name and device_name else device_id
        entity_name = device_code if device_code else device_id

        if device_type == "冰箱":
            client = HiSenseFridge(
                wifi_id=wifi_id,
                device_id=device_id,
                refresh_token=refresh_token,
                session=session,
                device_name=friendly_name,
                entity_name=entity_name
            )
        elif device_type == "除湿机":
            client = HiSenseDehumidifier(
                wifi_id=wifi_id,
                device_id=device_id,
                refresh_token=refresh_token,
                session=session,
                device_name=friendly_name,
                entity_name=entity_name
            )
        else:
            client = HiSenseAC(
                wifi_id=wifi_id,
                device_id=device_id,
                refresh_token=refresh_token,
                session=session,
                device_name=friendly_name,
                entity_name=entity_name
            )

        coordinator = HisenseDataUpdateCoordinator(hass, client, device_type, config_entry=entry)
        await coordinator.async_config_entry_first_refresh()
        hass.data[DOMAIN][entry.entry_id][device_id] = coordinator

    await hass.config_entries.async_forward_entry_setups(
        entry,
        ["climate", "switch", "button", "number", "sensor", "select"],
    )
    return True


async def async_unload_entry(hass: core.HomeAssistant, entry: config_entries.ConfigEntry):
    unload_ok = await hass.config_entries.async_unload_platforms(
        entry,
        ["climate", "switch", "button", "number", "sensor", "select"],
    )
    if unload_ok:
        hass.data[DOMAIN].pop(entry.entry_id, None)
        session = hass.data[DOMAIN].get("_sessions", {}).pop(entry.entry_id, None)
        if session:
            await session.close()
    return unload_ok
