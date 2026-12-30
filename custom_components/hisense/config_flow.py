import logging
import voluptuous as vol
from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import selector
from .const import (
    CONF_MOBILE_NOTIFY_ENABLED,
    CONF_MOBILE_NOTIFY_TARGETS,
    CONF_PASSWORD,
    CONF_USERNAME,
    DEFAULT_MOBILE_NOTIFY_ENABLED,
    DOMAIN,
)
from .pyhisenseapi import HiSenseLogin

_LOGGER = logging.getLogger(__name__)


def _notification_targets(value):
    """Return normalized notify service names from stored or flow input."""
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, (list, tuple)):
        return []
    return list(dict.fromkeys(name for name in value if isinstance(name, str)))


class HisenseConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1
    CONNECTION_CLASS = config_entries.CONN_CLASS_CLOUD_POLL

    def __init__(self):
        self._home_options = None
        self._access_token = None
        self._refresh_token = None
        self._device_info = None

    async def async_step_user(self, user_input=None):
        """Start directly with username/password login.

        Hisense SMS code redemption (/mobile/se/loginByAuthCode) is broken
        server-side for third-party clients, so no SMS menu is offered.
        """
        return await self.async_step_password(user_input)

    async def _async_after_login(self, client, token_pair):
        """Continue to home selection once a token pair has been obtained."""
        access_token, refresh_token = token_pair
        try:
            home_options = await client.get_home_select_options(access_token)
        except Exception:
            self._after_login_error = "cannot_connect"
            return False
        if home_options is None:
            self._after_login_error = "cannot_connect"
            return False
        if not home_options:
            self._after_login_error = "no_homes"
            return False
        self._home_options = home_options
        self._access_token = access_token
        self._refresh_token = refresh_token
        return True

    async def async_step_password(self, user_input=None):
        errors = {}
        if user_input is not None:
            session = async_get_clientsession(self.hass)
            hisense_login = HiSenseLogin(session=session)
            try:
                token_pair = await hisense_login.login(
                    user_input[CONF_USERNAME], user_input[CONF_PASSWORD]
                )
            except Exception as exc:
                # Login exceptions can include request URLs or cloud payloads.
                _LOGGER.warning("Hisense password login failed (%s)", type(exc).__name__)
                token_pair = None
            if not token_pair:
                errors["base"] = "invalid_auth"
            elif await self._async_after_login(hisense_login, token_pair):
                return await self.async_step_home()
            else:
                errors["base"] = getattr(self, "_after_login_error", "cannot_connect")

        return self.async_show_form(
            step_id="password",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_USERNAME): str,
                    vol.Required(CONF_PASSWORD): selector.TextSelector(
                        selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
                    ),
                }
            ),
            errors=errors,
        )

    async def async_step_home(self, user_input=None):
        errors = {}

        if user_input is not None:
            home_id = user_input["home_id"]
            session = async_get_clientsession(self.hass)
            hisense_login = HiSenseLogin(session=session)
            try:
                self._device_info = await hisense_login.get_all_devices(
                    self._access_token, home_id, self._refresh_token
                )
            except Exception:
                errors["base"] = "cannot_connect"
            else:
                if self._device_info is None:
                    errors["base"] = "cannot_connect"
                elif not self._device_info:
                    errors["base"] = "no_devices"
                else:
                    return await self.async_step_device()

        return self.async_show_form(
            step_id="home",
            data_schema=vol.Schema(
                {vol.Required("home_id"): vol.In(self._home_options)}
            ),
            errors=errors,
        )

    async def async_step_device(self, user_input=None):
        errors = {}

        if user_input is not None:
            device_ids = user_input["device_ids"]
            if not device_ids:
                errors["base"] = "no_devices"
            else:
                devices = [
                    self._device_info[device_id]
                    for device_id in device_ids
                ]
                return self.async_create_entry(
                    title="Hisense Dehumidifier",
                    data={"devices": devices}
                )

        device_id_to_label = {}
        for device_id, info in self._device_info.items():
            label = info.get("label", device_id)
            device_type = info.get("device_type", "")
            device_id_to_label[device_id] = f"{label} ({device_type})"

        data_schema = vol.Schema(
            {
                vol.Required("device_ids"): cv.multi_select(device_id_to_label),
            }
        )
        return self.async_show_form(
            step_id="device",
            data_schema=data_schema,
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        """Return the options flow for water-tank mobile notifications."""
        return HisenseOptionsFlow()


class HisenseOptionsFlow(config_entries.OptionsFlow):
    """Choose whether and where to push full-tank alerts to phones."""

    async def async_step_init(self, user_input=None):
        """Manage the water-tank mobile notification options."""
        current = self.config_entry.options
        current_targets = _notification_targets(
            current.get(CONF_MOBILE_NOTIFY_TARGETS, [])
        )

        services = self.hass.services.async_services().get("notify", {})
        available = sorted(
            name
            for name in services
            if isinstance(name, str) and name.startswith("mobile_app_")
        )
        # Keep previously saved targets visible even if that phone is
        # temporarily offline or its notify service has not loaded yet.
        targets = sorted(
            set(available)
            | set(current_targets)
        )
        if user_input is not None:
            enabled = bool(
                user_input.get(
                    CONF_MOBILE_NOTIFY_ENABLED, DEFAULT_MOBILE_NOTIFY_ENABLED
                )
            )
            selected = _notification_targets(
                user_input.get(CONF_MOBILE_NOTIFY_TARGETS, current_targets)
            )
            return self.async_create_entry(
                title="",
                data={
                    CONF_MOBILE_NOTIFY_ENABLED: enabled,
                    CONF_MOBILE_NOTIFY_TARGETS: selected,
                },
            )

        schema = {
            vol.Required(
                CONF_MOBILE_NOTIFY_ENABLED,
                default=bool(
                    current.get(
                        CONF_MOBILE_NOTIFY_ENABLED, DEFAULT_MOBILE_NOTIFY_ENABLED
                    )
                ),
            ): selector.BooleanSelector(),
        }
        if targets:
            schema[
                vol.Optional(
                    CONF_MOBILE_NOTIFY_TARGETS, default=list(current_targets)
                )
            ] = cv.multi_select({name: f"notify.{name}" for name in targets})

        return self.async_show_form(
            step_id="init", data_schema=vol.Schema(schema)
        )
