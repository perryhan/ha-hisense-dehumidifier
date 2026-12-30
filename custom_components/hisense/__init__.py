"""Set up the Hisense dehumidifier integration."""

from homeassistant import config_entries, core
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers.aiohttp_client import async_create_clientsession

from .const import DOMAIN
from .coordinator import HisenseDataUpdateCoordinator
from .profiles import supported_commands
from .pyhisenseapi import HiSenseDehumidifier

PLATFORMS = ["switch", "button", "number", "sensor", "select"]


def _detach_session(session) -> None:
    """Release this entry's HA session hook without closing the shared connector."""
    if session is not None and not getattr(session, "closed", False):
        session.detach()


async def async_setup_entry(hass: core.HomeAssistant, entry: config_entries.ConfigEntry) -> bool:
    """Set up one Hisense account with an isolated HA-managed HTTP session."""
    domain_data = hass.data.setdefault(DOMAIN, {})
    sessions = domain_data.setdefault("_sessions", {})

    # Clean up a possible previous runtime from a forced or duplicate setup.
    domain_data.pop(entry.entry_id, None)
    previous_session = sessions.pop(entry.entry_id, None)
    _detach_session(previous_session)

    # One independent cookie jar/client handle per config entry. HA owns the
    # connector lifecycle; we release this entry's cleanup hook after unload or
    # a failed setup instead of closing the shared connector.
    session = async_create_clientsession(hass)
    sessions[entry.entry_id] = session
    coordinators = {}
    domain_data[entry.entry_id] = coordinators
    try:
        devices = entry.data.get("devices", [])
        for device_info in devices:
            if device_info.get("device_type") != "除湿机":
                continue
            device_id = device_info.get("device_id", "")
            if not device_id:
                continue
            commands = supported_commands(device_info)
            client = HiSenseDehumidifier(
                wifi_id=device_info["wifi_id"],
                device_id=device_id,
                refresh_token=device_info["refresh_token"],
                session=session,
                device_name=device_info.get("device_name", ""),
                entity_name=device_info.get("device_code", "") or device_id,
                supported_commands=commands,
            )
            coordinator = HisenseDataUpdateCoordinator(hass, client, config_entry=entry)
            await coordinator.async_config_entry_first_refresh()
            coordinators[device_id] = coordinator

        if not coordinators:
            raise ConfigEntryNotReady("No supported Hisense dehumidifiers configured")

        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
        entry.async_on_unload(entry.add_update_listener(_async_reload_entry))
    except BaseException:
        domain_data.pop(entry.entry_id, None)
        sessions.pop(entry.entry_id, None)
        _detach_session(session)
        raise
    return True


async def _async_reload_entry(
    hass: core.HomeAssistant, entry: config_entries.ConfigEntry
) -> None:
    """Reload the entry so updated notification options take effect."""
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: core.HomeAssistant, entry: config_entries.ConfigEntry) -> bool:
    """Unload platforms and detach this entry's HA-managed HTTP session."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        domain_data = hass.data.get(DOMAIN, {})
        domain_data.pop(entry.entry_id, None)
        session = domain_data.get("_sessions", {}).pop(entry.entry_id, None)
        _detach_session(session)
    return unload_ok
