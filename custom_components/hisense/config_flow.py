import voluptuous as vol
from homeassistant import config_entries
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers import config_validation as cv
from .const import DOMAIN, CONF_USERNAME, CONF_PASSWORD
from .pyhisenseapi import HiSenseLogin

class HisenseConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1
    CONNECTION_CLASS = config_entries.CONN_CLASS_CLOUD_POLL

    def __init__(self):
        self._home_options = None
        self._access_token = None
        self._refresh_token = None
        self._device_info = None
        self._mobile_phone = None

    async def async_step_user(self, user_input=None):
        """Ask whether to log in with an SMS code or with username/password."""
        return self.async_show_menu(
            step_id="user",
            menu_options=["password", "sms"],
        )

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
            except Exception:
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
                    vol.Required(CONF_PASSWORD): str,
                }
            ),
            errors=errors,
        )

    async def async_step_sms(self, user_input=None):
        """Send an SMS verification code to the phone number."""
        errors = {}
        if user_input is not None:
            phone = str(user_input["mobile_phone"]).strip()
            session = async_get_clientsession(self.hass)
            hisense_login = HiSenseLogin(session=session)
            try:
                sent = await hisense_login.send_sms_code(phone)
            except Exception:
                sent = False
            if sent:
                self._mobile_phone = phone
                return await self.async_step_sms_verify()
            errors["base"] = "sms_send_failed"

        return self.async_show_form(
            step_id="sms",
            data_schema=vol.Schema({vol.Required("mobile_phone"): str}),
            errors=errors,
        )

    async def async_step_sms_verify(self, user_input=None):
        """Exchange the SMS code for an access/refresh token pair."""
        errors = {}
        if user_input is not None:
            session = async_get_clientsession(self.hass)
            hisense_login = HiSenseLogin(session=session)
            try:
                token_pair = await hisense_login.login_by_sms_code(
                    self._mobile_phone, str(user_input["auth_code"]).strip()
                )
            except Exception:
                token_pair = None
            if not token_pair:
                errors["base"] = "invalid_code"
            elif await self._async_after_login(hisense_login, token_pair):
                return await self.async_step_home()
            else:
                errors["base"] = getattr(self, "_after_login_error", "cannot_connect")

        return self.async_show_form(
            step_id="sms_verify",
            data_schema=vol.Schema({vol.Required("auth_code"): str}),
            description_placeholders={"mobile_phone": self._mobile_phone or ""},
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
                    title="Hisense Dehumidifier CF24BD/UW",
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
