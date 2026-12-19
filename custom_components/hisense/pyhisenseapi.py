from collections import Counter
from copy import deepcopy
import time
import base64
import json
import logging
_LOGGER = logging.getLogger(__name__)

_STATUS_SWING_MODES = {0, 1, 2, 3}
_MIN_STATUS_VALUES = 210
_MIN_FRIDGE_STATUS_VALUES = 130
# 除湿机第一阶段不做最小长度校验，先把完整原始状态数组打日志，便于分析索引布局
_MIN_DEHUMIDIFIER_STATUS_VALUES = 1


def _device_type_from_name(device_type_name) -> str | None:
    if not isinstance(device_type_name, str):
        return None
    if "空调" in device_type_name:
        return "空调"
    if "冰箱" in device_type_name:
        return "冰箱"
    # 除湿机识别：海信设备列表的 deviceTypeName 含"除湿"即归为除湿机
    if "除湿" in device_type_name:
        return "除湿机"
    return None


def _device_text(value) -> str:
    return value.strip() if isinstance(value, str) else ""


def _device_select_label(device: dict, device_id: str) -> str:
    room = _device_text(device.get("roomName"))
    nick = _device_text(device.get("deviceNickName"))
    if room and nick:
        return f"{room}-{nick}"
    if room:
        return room
    if nick:
        return nick
    device_name = _device_text(device.get("deviceName"))
    if device_name:
        return device_name
    return device_id


# --- Hisense portal SMS-login signing (verified against official H5 app.js v7.12.0-1) ---
_SMS_APP_KEY = 'commonweb'
_SMS_SECRET = 'MORZRbkuiWxjp+SM4vR_GxY4pZxLZ6rn'

def _sms_encrypt_phone(phone):
    """AES-256-CBC/PKCS7 encrypt the phone number exactly as the H5 login page does."""
    from .hisense_crypto import aes256_cbc_encrypt
    return base64.b64encode(aes256_cbc_encrypt(str(phone).encode(), _SMS_SECRET.encode(), _SMS_SECRET[:16].encode())).decode()

def _sms_prepare(body):
    """Return (raw_json_bytes, headers); the exact same bytes are signed and sent."""
    import hashlib
    raw = json.dumps(body, separators=(',', ':'), ensure_ascii=False).encode()
    sign = base64.b64encode(hashlib.md5(raw + _SMS_SECRET.encode()).digest()).decode()
    headers = {'Content-Type': 'application/json; charset=UTF-8', 'Accept': '*/*',
               'appKey': _SMS_APP_KEY, 'X-Sign-For': sign}
    return raw, headers

def _sms_sign_value(body, method):
    """X-Sign-For = base64(MD5(compact JSON body + secret)); no HMAC."""
    return _sms_prepare(body)[1]['X-Sign-For']

def _sms_sign_headers(body, method):
    return _sms_prepare(body)[1]


class HiSenseLogin:
    def __init__(self, session):
        self.session = session

    def get_timestamp(self):
        return int(time.time() * 1000)

    async def login(self, username, password):
        """Sign in with account+password via official /mobile/se/signon.

        loginName and signature are AES-256-CBC encrypted with the appKey
        secret, and the compact-JSON body is signed exactly as the
        official H5 login bundle (v7.12.0-1) does."""
        url = 'https://portal-account.hismarttv.com/mobile/se/signon'
        body = {
            'loginName': _sms_encrypt_phone(username),
            'signature': _sms_encrypt_phone(password),
            'serverCode': '9501',
            'distributeId': '2001',
        }
        raw, headers = _sms_prepare(body)
        params = {
            'lastUpdateTime': '0', 'version': '1.0', 'deviceType': '2',
            'appType': '100', 'versionCode': '101', 'adaptertRank': '4130',
            '_': str(self.get_timestamp()),
        }
        async with self.session.post(url, data=raw, headers=headers, params=params) as response:
            result = await response.json()
            data = result.get("data", {}) if isinstance(result, dict) else {}
            result_code = data.get("resultCode")
            _LOGGER.warning("Hisense signon http=%s resultCode=%s errorCode=%s dataKeys=%s",
                            response.status, result_code, data.get("errorCode"),
                            list(data.keys()) if isinstance(data, dict) else None)
            if result_code == 0:
                token_info = data.get("tokenInfo", {})
                return token_info.get("token"), token_info.get("refreshToken")
            _LOGGER.warning("Hisense signon failed errorDesc=%s", data.get("errorDesc"))
            return None

    async def send_sms_code(self, mobile_phone):
        """Send an SMS verification code via Hisense portal (returns True when accepted)."""
        url = 'https://portal-account.hismarttv.com/mobile/se/sendauthcode'
        body = {
            'mobilePhone': _sms_encrypt_phone(mobile_phone),
            # Matches loginByAuthCode and official H5 (serverCode 9501 -> newhxaj);
            # empty accCategory made the server send a 聚好看 (mvod) code that cannot be redeemed here.
            'accCategory': 'newhxaj',
            'serverCode': '9501',
            'termType': 2,
            'ottTVControlParty': '',
            'baseMedia': '',
            'sourceType': 2,
        }
        raw, headers = _sms_prepare(body)
        async with self.session.post(url, headers=headers, data=raw) as response:
            result = await response.json()
            data = result.get('data', result)
            try:
                code = int(data.get('resultCode', result.get('resultCode', -1)))
            except (TypeError, ValueError):
                return False
            return code in (0, 100000)

    async def login_by_sms_code(self, mobile_phone, auth_code):
        """Exchange an SMS code for (access_token, refresh_token)."""
        url = 'https://portal-account.hismarttv.com/mobile/se/loginByAuthCode'
        body = {
            'mobilePhone': _sms_encrypt_phone(mobile_phone),
            'authCode': str(auth_code),
            'sourceType': 1,
            'version': '7.5',
            'serverCode': '9501',
            'accCategory': 'newhxaj',
            'termType': 2,
        }
        raw, headers = _sms_prepare(body)
        async with self.session.post(url, headers=headers, data=raw) as response:
            result = await response.json()
            data = result.get('data', result)
            try:
                code = int(data.get('resultCode', result.get('resultCode', -1)))
            except (TypeError, ValueError):
                return None
            if code in (0, 100000):
                info = data.get('tokenInfo', {})
                token = info.get('token')
                refresh = info.get('refreshToken')
                if token and refresh:
                    return token, refresh
            return None

    async def get_home_select_options(self, access_token):
        """Return mapping home_id -> display name for config flow UI."""
        timestamp = self.get_timestamp()
        url='https://api-wg.hismarttv.com/wg/dm/getHomeList'

        headers = {
                'Host': 'api.wg.hismarttv.com',
                'Connection': 'Keep-Alive',
                'Accept-Encoding': 'gzip',
                'User-Agent': 'okhttp/4.10.0',
            }
        params = {
            'sign': '',
            'languageId': '0',
            'version': '8.0',
            'accessToken': access_token,
            'timezone':'28800',
            'format': '1',
            'timeStamp': str(timestamp),
        }
        async with self.session.get(url, headers=headers, params=params) as response:
            result = await response.json()
            result_code = result["response"]["resultCode"]
            if result_code == 0:
                home_list = result["response"]["homeList"]
                options = {}
                for home in home_list:
                    hid = home["homeId"]
                    name = (home.get("homeName") or "").strip()
                    options[hid] = name if name else hid
                return options
            else:
                return None

    async def get_device_wifi_id_and_labels(
        self, access_token, home_id, device_keywords="空调"
    ):
        """Return (device_id -> wifi_id, device_id -> UI label) for filtered devices."""
        timestamp = self.get_timestamp()
        url='https://api-wg.hismarttv.com/wg/dm/getHomeDeviceList'
        headers = {
                'Host': 'api.wg.hismarttv.com',
                'Connection': 'Keep-Alive',
                'Accept-Encoding': 'gzip',
                'User-Agent': 'okhttp/4.10.0',
            }
        params = {
            'sign': '',
            'languageId': '0',
            'version': '8.0',
            'accessToken': access_token,
            'homeId': home_id,
            'timezone':'28800',
            'format': '1',
            'timeStamp': str(timestamp),
        }
        async with self.session.get(url, headers=headers, params=params) as response:
            result = await response.json()
            result_code = result["response"]["resultCode"]
            if result_code == 0:
                device_list = result["response"]["deviceList"]
                device_wifi_id_dict = {}
                raw_labels = {}
                for device in device_list:
                    device_type_name = device["deviceTypeName"]
                    if device_keywords in device_type_name:
                        did = device["deviceId"]
                        device_wifi_id_dict[did] = device["wifiId"]
                        raw_labels[did] = _device_select_label(device, did)
                label_counts = Counter(raw_labels.values())
                device_id_to_label = {}
                for did, base in raw_labels.items():
                    if label_counts[base] > 1:
                        suffix = did[-6:] if len(did) >= 6 else did
                        device_id_to_label[did] = f"{base} ({suffix})"
                    else:
                        device_id_to_label[did] = base
                return device_wifi_id_dict, device_id_to_label
            else:
                return None

    async def get_all_devices(self, access_token, home_id, refresh_token):
        """仅返回海信除湿机 CF24BD/UW；本集成不支持空调/冰箱等其他设备。"""
        timestamp = self.get_timestamp()
        url = 'https://api-wg.hismarttv.com/wg/dm/getHomeDeviceList'
        headers = {
            'Host': 'api.wg.hismarttv.com',
            'Connection': 'Keep-Alive',
            'Accept-Encoding': 'gzip',
            'User-Agent': 'okhttp/4.10.0',
        }
        params = {
            'sign': '',
            'languageId': '0',
            'version': '8.0',
            'accessToken': access_token,
            'homeId': home_id,
            'timezone': '28800',
            'format': '1',
            'timeStamp': str(timestamp),
        }
        async with self.session.get(url, headers=headers, params=params) as response:
            result = await response.json()
            if not isinstance(result, dict):
                return None
            response_obj = result.get("response")
            if not isinstance(response_obj, dict) or response_obj.get("resultCode") != 0:
                return None
            device_list = response_obj.get("deviceList")
            if not isinstance(device_list, list):
                return None
            devices = {}
            raw_labels = {}
            for device in device_list:
                if not isinstance(device, dict):
                    continue
                device_type_name = device.get("deviceTypeName")
                device_type = _device_type_from_name(device_type_name)
                did = device.get("deviceId")
                wifi_id = device.get("wifiId")
                # 本集成只做除湿机：空调/冰箱虽有上游代码，但索引与指令从未验证，
                # 不在此集成中暴露，避免误添加后控制无效。
                if device_type != "除湿机":
                    continue

                if (
                    device_type is None
                    or not isinstance(did, str)
                    or not did
                    or not isinstance(wifi_id, str)
                    or not wifi_id
                ):
                    continue
                label = _device_select_label(device, did)
                raw_labels[did] = label
                devices[did] = {
                    "device_id": did,
                    "wifi_id": wifi_id,
                    "refresh_token": refresh_token,
                    "device_type": device_type,
                    "device_type_name": device_type_name,
                    "device_name": _device_text(device.get("deviceName")),
                    "device_code": _device_text(device.get("deviceCode")),
                    "label": label,
                }

            label_counts = Counter(raw_labels.values())
            for did, base in raw_labels.items():
                if label_counts[base] > 1:
                    suffix = did[-6:] if len(did) >= 6 else did
                    devices[did]["label"] = f"{base} ({suffix})"

            return devices


class HiSenseAC:
    def __init__(self, wifi_id, device_id, refresh_token, session, device_name="", entity_name=""):
        self.wifi_id = wifi_id
        self.device_id = device_id
        self.refresh_token = refresh_token
        self.access_token = None
        self.session = session
        self.device_name = device_name
        self.entity_name = entity_name
        app_name_encoding = "%E6%B5%B7%E4%BF%A1%E6%99%BA%E6%85%A7%E5%AE%B6"
        self.headers = {
            'Host': 'api-wg.hismarttv.com',
            'Content-Type': 'application/json',
            'Connection': 'keep-alive',
            'Accept': '*/*',
            'User-Agent': f"{app_name_encoding}/4 CFNetwork/1492.0.1 Darwin/23.3.0",
            'Accept-Language': 'zh-CN,zh-Hans;q=0.9',
            'Accept-Encoding': 'gzip, deflate, br',
        }
        self.refresh_headers = {
            'Host': 'bas-wg.hismarttv.com',
            'Content-Type': 'application/x-www-form-urlencoded',
            'Connection': 'keep-alive',
            'Accept': '*/*',
            'User-Agent': f"{app_name_encoding}/4 CFNetwork/1492.0.1 Darwin/23.3.0",
            'Accept-Language': 'zh-CN,zh-Hans;q=0.9',
            'Accept-Encoding': 'gzip, deflate, br'
        }
        self.url_head = "https://api-wg.hismarttv.com/agw/dsg/outer"
        self.power_url = f"{self.url_head}/sendDeviceModelCmd?accessToken="
        self.command_url = f"{self.url_head}/uploadRemoteLogicCmd?accessToken="
        self.check_url = f"{self.url_head}/getDeviceLogicalStatusArray?accessToken="
        self.refresh_url = "https://bas-wg.hismarttv.com/aaa/refresh_token2"
        self.power_data_template = {
            "wifiId": wifi_id,
            "deviceId": device_id,
            "extendParam": "1",
            "cmdVersion": "0",
        }
        self.check_data_template = {
            "deviceList": [
                {
                    "wifiId": wifi_id,
                    "deviceId": device_id,
                }
            ]
        }
        self.command_data_template = {
            "wifiId": wifi_id,
            "deviceId": device_id,
            "extendParm": "1",
            "cmdVersion": "1684085201",
        }
        self.status = {
            "power_on": False,
        }
        self.hvac_mode_lookup = {
            0: "FAN_ONLY",
            1: "HEAT",
            2: "COOL",
            3: "DRY",
            4: "AUTO",
        }
        self.fan_mode_lookup = {
            0: "AUTO",
            1: "DIFFUSE",
            2: "LOW",
            3: "MEDIUM",
            4: "HIGH",
        }
        self.climate_min_temp = 16
        self.climate_max_temp = 32

    async def _send_command(self, url, command_data, status_required=True):
        post_url = f"{url}{self.access_token}"
        try:
            async with self.session.post(
                post_url,
                headers=self.headers,
                json=command_data,
            ) as response:
                result = await response.json()
        except Exception:
            _LOGGER.error("Hisense request failed", exc_info=True)
            return False

        if not isinstance(result, dict):
            _LOGGER.error("Hisense response is not an object: %s", result)
            return False

        response_obj = result.get("response")
        if not isinstance(response_obj, dict):
            _LOGGER.error("Hisense response missing response object: %s", result)
            return False

        result_code = response_obj.get("resultCode")
        if result_code != 0:
            _LOGGER.warning("Hisense request failed with resultCode=%s", result_code)
            return False

        if not status_required:
            try:
                self._extract_status_payload(result)
            except ValueError:
                _LOGGER.debug("Hisense response accepted without status payload")
                return None

        if self._update_status_from_result(result):
            return True

        if not status_required:
            return None

        _LOGGER.error("Hisense response did not include a usable status payload")
        return False

    async def _robust_send_command(self, url, command_data, status_required=True):
        result = await self._send_command(url, command_data, status_required)
        if result is not False:
            return result
        _LOGGER.info("Attempting to refresh token and retry command")
        if not await self.refresh():
            _LOGGER.error("Failed to refresh token")
            return False
        return await self._send_command(url, command_data, status_required)

    def _extract_status_payload(self, result):
        if not isinstance(result, dict):
            raise ValueError("response is not an object")
        response = result.get("response")
        if not isinstance(response, dict):
            raise ValueError("missing response object")

        pre_status = response.get("preStatus")
        if isinstance(pre_status, str) and pre_status:
            return pre_status

        status_list = response.get("deviceStatusList")
        if isinstance(status_list, list) and status_list:
            first_status = status_list[0]
            if isinstance(first_status, dict):
                device_status = first_status.get("deviceStatus")
                if isinstance(device_status, str) and device_status:
                    return device_status

        raise ValueError("missing status payload")

    def _update_status_from_result(self, result):
        try:
            result_list_str = self._extract_status_payload(result)
            result_list = [int(i.strip()) for i in result_list_str.split(",")]
            if len(result_list) < _MIN_STATUS_VALUES:
                raise ValueError(
                    f"status payload has {len(result_list)} values, "
                    f"expected at least {_MIN_STATUS_VALUES}"
                )

            fan_mode_id = result_list[0]
            hvac_mode_id = result_list[4]
            swing_mode_id = result_list[209]
            if fan_mode_id not in self.fan_mode_lookup:
                raise ValueError(f"unknown fan mode id {fan_mode_id}")
            if hvac_mode_id not in self.hvac_mode_lookup:
                raise ValueError(f"unknown hvac mode id {hvac_mode_id}")
            if swing_mode_id not in _STATUS_SWING_MODES:
                raise ValueError(f"unknown swing mode id {swing_mode_id}")

            status = {
                "desired_temperature": result_list[9],
                "indoor_temperature": result_list[10],
                "hvac_mode_id": hvac_mode_id,
                "hvac_mode": self.hvac_mode_lookup[hvac_mode_id],
                "fan_mode_id": fan_mode_id,
                "fan_mode": self.fan_mode_lookup[fan_mode_id],
                "screen_on": result_list[58] == 1,
                "power_on": result_list[5] == 1,
                "aux_heat": result_list[45] == 1,
                "nature_wind": result_list[44] == 1,
                "swing_mode_id": swing_mode_id,
            }
        except (IndexError, TypeError, ValueError):
            _LOGGER.error("Failed to parse Hisense status response", exc_info=True)
            return False

        self.status.update(status)
        return True

    async def _send_command_and_update_status(self, url, command_data):
        result = await self._robust_send_command(
            url,
            command_data,
            status_required=False,
        )
        if result is True:
            return True
        if result is None:
            return bool(await self.check_status())
        return False

    async def turn_on(self):
        command_data = deepcopy(self.power_data_template)
        command_data["attributes"] = "{\"onAndOff\":\"On\"}"
        return await self._send_command_and_update_status(self.power_url, command_data)

    async def turn_off(self):
        command_data = deepcopy(self.power_data_template)
        command_data["attributes"] = "{\"onAndOff\":\"Off\"}"
        return await self._send_command_and_update_status(self.power_url, command_data)

    async def send_logic_command(self, id: int, param: int):
        command_data = deepcopy(self.command_data_template)
        command_data["cmdList"] = [
            {"cmdId": id, "cmdOrder": 0, "cmdParm": param, "delayTime": 0}
        ]
        return await self._send_command_and_update_status(self.command_url, command_data)

    async def check_status(self):
        if await self._robust_send_command(self.check_url, self.check_data_template):
            return self.get_status()
        return None

    def get_status(self):
        return dict(self.status)

    async def refresh(self):
        refresh_data = {
            'refreshToken': self.refresh_token,
            'appKey': "1234567890",
            'format': '1',
        }
        try:
            async with self.session.post(self.refresh_url,
                                         headers=self.refresh_headers,
                                         data=refresh_data) as response:
                result = await response.json()
                if not isinstance(result, list) or not result:
                    _LOGGER.error("Hisense token refresh returned unexpected body: %s", result)
                    return False
                token = result[0].get("token") if isinstance(result[0], dict) else None
                if not token:
                    _LOGGER.error("Hisense token refresh response did not include token")
                    return False
                self.access_token = token
                _LOGGER.debug(f"Get access token: {self.access_token}")
                return True
        except Exception:
            _LOGGER.error("Failed to refresh token", exc_info=True)
            return False


class HiSenseFridge:
    def __init__(self, wifi_id, device_id, refresh_token, session, device_name="", entity_name=""):
        self.wifi_id = wifi_id
        self.device_id = device_id
        self.refresh_token = refresh_token
        self.access_token = None
        self.session = session
        self.device_name = device_name
        self.entity_name = entity_name
        app_name_encoding = "%E6%B5%B7%E4%BF%A1%E6%99%BA%E6%85%A7%E5%AE%B6"
        self.headers = {
            'Host': 'api-wg.hismarttv.com',
            'Content-Type': 'application/json',
            'Connection': 'keep-alive',
            'Accept': '*/*',
            'User-Agent': f"{app_name_encoding}/4 CFNetwork/1492.0.1 Darwin/23.3.0",
            'Accept-Language': 'zh-CN,zh-Hans;q=0.9',
            'Accept-Encoding': 'gzip, deflate, br',
        }
        self.refresh_headers = {
            'Host': 'bas-wg.hismarttv.com',
            'Content-Type': 'application/x-www-form-urlencoded',
            'Connection': 'keep-alive',
            'Accept': '*/*',
            'User-Agent': f"{app_name_encoding}/4 CFNetwork/1492.0.1 Darwin/23.3.0",
            'Accept-Language': 'zh-CN,zh-Hans;q=0.9',
            'Accept-Encoding': 'gzip, deflate, br'
        }
        self.url_head = "https://api-wg.hismarttv.com/agw/dsg/outer"
        self.power_url = f"{self.url_head}/sendDeviceModelCmd?accessToken="
        self.command_url = f"{self.url_head}/uploadRemoteLogicCmd?accessToken="
        self.check_url = f"{self.url_head}/getDeviceLogicalStatusArray?accessToken="
        self.refresh_url = "https://bas-wg.hismarttv.com/aaa/refresh_token2"
        self.power_data_template = {
            "wifiId": wifi_id,
            "deviceId": device_id,
            "extendParam": "1",
            "cmdVersion": "0",
        }
        self.check_data_template = {
            "deviceList": [
                {
                    "wifiId": wifi_id,
                    "deviceId": device_id,
                }
            ]
        }
        self.command_data_template = {
            "wifiId": wifi_id,
            "deviceId": device_id,
            "extendParm": "1",
            "cmdVersion": "1684085201",
        }
        self.status = {
            "power_on": False,
            "refrigerator_set_temperature": 5,
            "freeze_set_temperature": -18,
            "refrigerator_real_temperature": 5,
            "freeze_real_temperature": -18,
            "variation_real_temperature": 0,
            "ambient_temperature": 25,
            "work_mode_id": 0,
            "work_mode": "自定义",
            "variation_mode_id": 0,
            "variation_mode": "NORMAL",
        }
        self.work_mode_lookup = {
            0: "自定义",
            64: "智能",
            65: "速冷",
        }
        self.variation_mode_lookup = {
            16: "原鲜",
            32: "0℃养鲜",
            64: "母婴",
        }

    async def _send_command(self, url, command_data, status_required=True):
        post_url = f"{url}{self.access_token}"
        try:
            async with self.session.post(
                post_url,
                headers=self.headers,
                json=command_data,
            ) as response:
                result = await response.json()
        except Exception:
            _LOGGER.error("Hisense fridge request failed", exc_info=True)
            return False

        if not isinstance(result, dict):
            _LOGGER.error("Hisense fridge response is not an object: %s", result)
            return False

        response_obj = result.get("response")
        if not isinstance(response_obj, dict):
            _LOGGER.error("Hisense fridge response missing response object: %s", result)
            return False

        result_code = response_obj.get("resultCode")
        if result_code != 0:
            _LOGGER.warning("Hisense fridge request failed with resultCode=%s", result_code)
            return False

        if not status_required:
            try:
                self._extract_status_payload(result)
            except ValueError:
                _LOGGER.debug("Hisense fridge response accepted without status payload")
                return None

        if self._update_status_from_result(result):
            return True

        if not status_required:
            return None

        _LOGGER.error("Hisense fridge response did not include a usable status payload")
        return False

    async def _robust_send_command(self, url, command_data, status_required=True):
        result = await self._send_command(url, command_data, status_required)
        if result is not False:
            return result
        _LOGGER.info("Attempting to refresh token and retry fridge command")
        if not await self.refresh():
            _LOGGER.error("Failed to refresh fridge token")
            return False
        return await self._send_command(url, command_data, status_required)

    def _extract_status_payload(self, result):
        if not isinstance(result, dict):
            raise ValueError("response is not an object")
        response = result.get("response")
        if not isinstance(response, dict):
            raise ValueError("missing response object")

        pre_status = response.get("preStatus")
        if isinstance(pre_status, str) and pre_status:
            return pre_status

        status_list = response.get("deviceStatusList")
        if isinstance(status_list, list) and status_list:
            first_status = status_list[0]
            if isinstance(first_status, dict):
                device_status = first_status.get("deviceStatus")
                if isinstance(device_status, str) and device_status:
                    return device_status

        raise ValueError("missing status payload")

    def _update_status_from_result(self, result):
        try:
            result_list_str = self._extract_status_payload(result)
            result_list = [int(i.strip()) for i in result_list_str.split(",")]
            if len(result_list) < _MIN_FRIDGE_STATUS_VALUES:
                raise ValueError(
                    f"status payload has {len(result_list)} values, "
                    f"expected at least {_MIN_FRIDGE_STATUS_VALUES}"
                )

            work_mode_id = result_list[3]
            variation_mode_id = result_list[130] if len(result_list) > 130 else 0

            status = {
                "refrigerator_set_temperature": result_list[0],
                "freeze_set_temperature": result_list[1],
                "work_mode_id": work_mode_id,
                "work_mode": self.work_mode_lookup.get(work_mode_id, "自定义"),
                "power_on": result_list[4] == 1,
                "refrigerator_real_temperature": result_list[6],
                "freeze_real_temperature": result_list[7],
                "variation_real_temperature": result_list[8],
                "ambient_temperature": result_list[9],
                "variation_mode_id": variation_mode_id,
                "variation_mode": self.variation_mode_lookup.get(variation_mode_id, "NORMAL"),
            }
        except (IndexError, TypeError, ValueError):
            _LOGGER.error("Failed to parse Hisense fridge status response", exc_info=True)
            return False

        self.status.update(status)
        return True

    async def _send_command_and_update_status(self, url, command_data):
        result = await self._robust_send_command(
            url,
            command_data,
            status_required=False,
        )
        if result is True:
            return True
        if result is None:
            return bool(await self.check_status())
        return False

    async def turn_on(self):
        command_data = deepcopy(self.power_data_template)
        command_data["attributes"] = "{\"onAndOff\":\"On\"}"
        return await self._send_command_and_update_status(self.power_url, command_data)

    async def turn_off(self):
        command_data = deepcopy(self.power_data_template)
        command_data["attributes"] = "{\"onAndOff\":\"Off\"}"
        return await self._send_command_and_update_status(self.power_url, command_data)

    async def send_logic_command(self, id: int, param: int):
        command_data = deepcopy(self.command_data_template)
        command_data["cmdList"] = [
            {"cmdId": id, "cmdOrder": 0, "cmdParm": param, "delayTime": 0}
        ]
        return await self._send_command_and_update_status(self.command_url, command_data)

    async def set_refrigerator_temperature(self, temperature: int):
        return await self.send_logic_command(1, temperature)

    async def set_freeze_temperature(self, temperature: int):
        return await self.send_logic_command(2, temperature)

    async def set_work_mode(self, mode_id: int):
        return await self.send_logic_command(3, mode_id)

    async def set_fridge_mode(self, mode_id: int):
        if mode_id == 64:
            return await self.send_logic_command(19, 1)
        if mode_id == 65:
            return await self.send_logic_command(25, 1)
        return False

    async def set_variation_mode(self, mode_id: int):
        if mode_id == 64:
            return await self.send_logic_command(33, 1)
        if mode_id == 32:
            return await self.send_logic_command(34, 1)
        if mode_id == 16:
            return await self.send_logic_command(35, 1)
        return False

    async def check_status(self):
        if await self._robust_send_command(self.check_url, self.check_data_template):
            return self.get_status()
        return None

    def get_status(self):
        return dict(self.status)

    async def refresh(self):
        refresh_data = {
            'refreshToken': self.refresh_token,
            'appKey': "1234567890",
            'format': '1',
        }
        try:
            async with self.session.post(self.refresh_url,
                                         headers=self.refresh_headers,
                                         data=refresh_data) as response:
                result = await response.json()
                if not isinstance(result, list) or not result:
                    _LOGGER.error("Hisense fridge token refresh returned unexpected body: %s", result)
                    return False
                token = result[0].get("token") if isinstance(result[0], dict) else None
                if not token:
                    _LOGGER.error("Hisense fridge token refresh response did not include token")
                    return False
                self.access_token = token
                _LOGGER.debug(f"Get fridge access token: {self.access_token}")
                return True
        except Exception:
            _LOGGER.error("Failed to refresh fridge token", exc_info=True)
            return False


class HiSenseDehumidifier:
    """海信除湿机设备类（第二阶段：完整状态解析 + 档位控制）。

    确认的状态数组索引布局 (len≈29):
    [0]  fan_speed (0=low 低风, 1=high 高风, 2=auto 自动风)
    [3]  mode (0=干衣, 1=正常, 2=智能)
    [4]  power 旧位 (恒为 1，已废弃)
    [5]  target_humidity (APP 显示的目标湿度 30-80)
    [8]  power (1=on, 0=off)
    [13] 旧版误读为风速，实测不随风速变化
    [18] water_tank_full (1=水箱满, 0=正常)
    [21] 旧湿度缓存（已改用 [24]）
    [22] 温度槽位：本型号恒为 30，不上报真实室温，不使用
    [23] PM2.5
    [24] current_humidity

    确认的 cmdId 映射:
    1         电源开关    0=关, 1=开
    2         风速        0=低风, 1=高风, 2=自动风（写 index[0]）
    3         模式        0=干衣, 1=正常, 2=智能
    7         目标湿度    30-80 (写 index[5])
    """

    def __init__(self, wifi_id, device_id, refresh_token, session, device_name="", entity_name=""):
        self.wifi_id = wifi_id
        self.device_id = device_id
        self.refresh_token = refresh_token
        self.access_token = None
        self.session = session
        self.device_name = device_name
        self.entity_name = entity_name
        app_name_encoding = "%E6%B5%B7%E4%BF%A1%E6%99%BA%E6%85%A7%E5%AE%B6"
        self.headers = {
            'Host': 'api-wg.hismarttv.com',
            'Content-Type': 'application/json',
            'Connection': 'keep-alive',
            'Accept': '*/*',
            'User-Agent': f"{app_name_encoding}/4 CFNetwork/1492.0.1 Darwin/23.3.0",
            'Accept-Language': 'zh-CN,zh-Hans;q=0.9',
            'Accept-Encoding': 'gzip, deflate, br',
        }
        self.refresh_headers = {
            'Host': 'bas-wg.hismarttv.com',
            'Content-Type': 'application/x-www-form-urlencoded',
            'Connection': 'keep-alive',
            'Accept': '*/*',
            'User-Agent': f"{app_name_encoding}/4 CFNetwork/1492.0.1 Darwin/23.3.0",
            'Accept-Language': 'zh-CN,zh-Hans;q=0.9',
            'Accept-Encoding': 'gzip, deflate, br'
        }
        self.url_head = "https://api-wg.hismarttv.com/agw/dsg/outer"
        self.power_url = f"{self.url_head}/sendDeviceModelCmd?accessToken="
        self.command_url = f"{self.url_head}/uploadRemoteLogicCmd?accessToken="
        self.check_url = f"{self.url_head}/getDeviceLogicalStatusArray?accessToken="
        self.refresh_url = "https://bas-wg.hismarttv.com/aaa/refresh_token2"
        self.power_data_template = {
            "wifiId": wifi_id,
            "deviceId": device_id,
            "extendParam": "1",
            "cmdVersion": "0",
        }
        self.check_data_template = {
            "deviceList": [
                {
                    "wifiId": wifi_id,
                    "deviceId": device_id,
                }
            ]
        }
        self.command_data_template = {
            "wifiId": wifi_id,
            "deviceId": device_id,
            "extendParm": "1",
            "cmdVersion": "1684085201",
        }
        # 除湿机模式：实测 cmdId=3 写入 index[3]；APP 三种模式 智能/正常/干衣。
        # 1=正常（已验证），0=干衣、2=智能（用户 APP 实测：原 0/2 映射相反）。
        self.mode_lookup = {0: "dry", 1: "normal", 2: "smart"}
        self.mode_reverse = {"dry": 0, "normal": 1, "smart": 2}
        # 风速映射（实测 cmdId=2 直接写入 index[0]）：0=low(低风), 1=high(高风), 2=auto(自动风)
        # 证据：APP 设为自动风时 idx0=2；HA 设高风(parm=1)后 idx0=1；设低风(parm=0)后 idx0=0
        self.fan_lookup = {0: "low", 1: "high", 2: "auto"}
        self.fan_reverse = {"low": 0, "high": 1, "auto": 2}
        # 状态字段
        self.status = {
            "power_on": False,
            "mode": None,
            "mode_id": None,
            "fan_mode": None,
            "fan_mode_id": None,
            "target_humidity": None,
            "current_humidity": None,
            "current_temperature": None,
            "pm25": None,
            "air_quality": None,
            "water_tank_full": False,
            "raw_status": "",
        }

    async def _send_command(self, url, command_data, status_required=True):
        self.last_result_code = None  # 每次请求前清空，便于追踪本次失败原因
        post_url = f"{url}{self.access_token}"
        try:
            async with self.session.post(
                post_url,
                headers=self.headers,
                json=command_data,
            ) as response:
                result = await response.json()
        except Exception:
            _LOGGER.error("Hisense dehumidifier request failed", exc_info=True)
            return False

        if not isinstance(result, dict):
            _LOGGER.error("Hisense dehumidifier response is not an object: %s", result)
            return False

        response_obj = result.get("response")
        if not isinstance(response_obj, dict):
            _LOGGER.error("Hisense dehumidifier response missing response object: %s", result)
            return False

        result_code = response_obj.get("resultCode")
        self.last_result_code = result_code
        if result_code != 0:
            _LOGGER.warning("Hisense dehumidifier request failed with resultCode=%s", result_code)
            return False

        if not status_required:
            try:
                self._extract_status_payload(result)
            except ValueError:
                _LOGGER.debug("Hisense dehumidifier response accepted without status payload")
                return None

        if self._update_status_from_result(result):
            return True

        if not status_required:
            return None

        _LOGGER.error("Hisense dehumidifier response did not include a usable status payload")
        return False

    async def _robust_send_command(self, url, command_data, status_required=True):
        result = await self._send_command(url, command_data, status_required)
        if result is not False:
            return result
        # resultCode=1005 表示设备离线/不可达，与 token 无关；刷 token 重试无意义且会掩盖真实原因
        if self.last_result_code is not None and self.last_result_code not in (401, 1001, 1002, 1003):
            _LOGGER.warning(
                "Hisense dehumidifier command failed with resultCode=%s; skip token refresh",
                self.last_result_code,
            )
            return False
        _LOGGER.info("Attempting to refresh token and retry dehumidifier command")
        if not await self.refresh():
            _LOGGER.error("Failed to refresh dehumidifier token")
            return False
        return await self._send_command(url, command_data, status_required)

    def _extract_status_payload(self, result):
        """优先 deviceStatusList（当前状态），回退 preStatus（命令前状态）。"""
        if not isinstance(result, dict):
            raise ValueError("response is not an object")
        response = result.get("response")
        if not isinstance(response, dict):
            raise ValueError("missing response object")

        status_list = response.get("deviceStatusList")
        if isinstance(status_list, list) and status_list:
            first_status = status_list[0]
            if isinstance(first_status, dict):
                device_status = first_status.get("deviceStatus")
                if isinstance(device_status, str) and device_status:
                    return device_status

        pre_status = response.get("preStatus")
        if isinstance(pre_status, str) and pre_status:
            return pre_status

        raise ValueError("missing status payload")

    def _update_status_from_result(self, result):
        """第二阶段：基于实测索引布局解析除湿机状态。"""
        try:
            result_list_str = self._extract_status_payload(result)
            result_list = [int(i.strip()) for i in result_list_str.split(",")]
            _LOGGER.debug(
                "DEHUMIDIFIER_STATUS_ARRAY [%s] len=%d: %s",
                self.device_id, len(result_list), result_list,
            )

            # 需要至少 25 个元素才能访问 index[24]（空气质量）
            if len(result_list) < 25:
                _LOGGER.warning(
                    "Dehumidifier status array too short (%d), partial parse",
                    len(result_list),
                )

            status = {"raw_status": result_list_str}

            # 电源：用户 APP 实测 index[8] 才是真正的电源位（1=on, 0=off）。
            # 历史代码误读 index[4]（模式/固定值），会导致电源状态恒为 on。
            # 只有 0/1 才视为有效电源值；其它数值（如 50）回退旧索引。
            if len(result_list) > 8 and result_list[8] in (0, 1):
                status["power_on"] = result_list[8] == 1
            elif len(result_list) > 4 and result_list[4] in (0, 1):
                status["power_on"] = result_list[4] == 1
            elif len(result_list) > 1:
                status["power_on"] = result_list[1] == 1

            # 模式：实测 cmdId=3 写入 index[3]，旧代码误读 index[0]。
            # 值 1=正常（用户 APP 实测），0=智能、2=干衣（推断）。
            if len(result_list) > 3:
                mode_id = result_list[3]
                status["mode_id"] = mode_id
                status["mode"] = self.mode_lookup.get(mode_id, "normal")

            # 风速真实位置是 index[0]（实测：cmdId=2 parm=1→idx0=1，parm=2→idx0=2）。
            # 旧代码读 index[13]，该位不随风速变化，导致 APP 改风速后 HA 读不回来。
            if len(result_list) > 0:
                fan_id = result_list[0]
                status["fan_mode_id"] = fan_id
                status["fan_mode"] = self.fan_lookup.get(fan_id, "low")

            # 目标湿度：用户 APP 实测 index[5] 才是 APP 显示的目标湿度（30-80）。
            # index[8] 已被确认为电源位（0/1），不能再当作湿度读取。
            if len(result_list) > 5:
                raw_target = result_list[5]
                if 30 <= raw_target <= 80:
                    status["target_humidity"] = raw_target
                elif len(result_list) > 8 and 30 <= result_list[8] <= 80:
                    status["target_humidity"] = result_list[8]
                else:
                    status["target_humidity"] = raw_target

            # 当前室内湿度：实测与 APP 一致的是 index[24]（APP=72/88 时该槽=72/88）；
            # index[21] 是过期缓存且设置湿度后会被扰动成 1，故改用 index[24]。
            if len(result_list) > 24:
                status["current_humidity"] = result_list[24]

            # index[18] 水箱满/异常：实测 1=水箱满（禁止运行），0=正常。
            if len(result_list) > 18:
                status["water_tank_full"] = result_list[18] == 1

            # index[22] 温度：本型号（CF24BD/UW）不上报室温。
            # 取证：29 位数组连续采样 12 次/60 秒，无任何一位变化，index[22] 恒为 30；
            # 用户 APP 端也不显示室内温度。因此不再把它当温度用（原来是恒 30 的假值）。
            # status["current_temperature"] 保持 None，不创建温度实体。

            # index[23] PM2.5
            if len(result_list) > 23:
                status["pm25"] = result_list[23]

            # index[24] 当前湿度（与 current_humidity 同一槽位，不再重复当作空气质量）

        except (IndexError, TypeError, ValueError):
            _LOGGER.error("Failed to parse Hisense dehumidifier status response", exc_info=True)
            return False

        self.status.update(status)
        return True

    async def _send_command_and_update_status(self, url, command_data):
        result = await self._robust_send_command(
            url,
            command_data,
            status_required=False,
        )
        if result is False:
            return False
        # 指令下发成功后，一律重新读取一次云端当前状态接口，
        # 以设备真实回读覆盖命令回包里的预置/缓存状态，避免刷新滞后。
        try:
            await self.check_status()
        except Exception:
            _LOGGER.debug("Failed to re-read dehumidifier status after command", exc_info=True)
        return True

    async def turn_on(self):
        """开机: cmdId=1, parm=1 (用户实测确认 cmdId=1 为电源开关)"""
        # send_logic_command 成功后会重新读取接口，电源状态以回读为准
        return await self.send_logic_command(1, 1)

    async def turn_off(self):
        """关机: cmdId=1, parm=0 (用户实测确认 cmdId=1 为电源开关)"""
        # send_logic_command 成功后会重新读取接口，电源状态以回读为准
        return await self.send_logic_command(1, 0)

    async def send_logic_command(self, id: int, param: int):
        """下发逻辑命令（档位 / 模式 / 目标湿度等）。"""
        command_data = deepcopy(self.command_data_template)
        command_data["cmdList"] = [
            {"cmdId": id, "cmdOrder": 0, "cmdParm": param, "delayTime": 0}
        ]
        success = await self._send_command_and_update_status(self.command_url, command_data)
        self.last_command_result_code = self.last_result_code
        return success

    async def set_mode(self, mode: str):
        """设置模式: smart(智能)/normal(正常)/dry(干衣)。cmdId=3，写入 index[3]"""
        mode_id = self.mode_reverse.get(mode)
        if mode_id is None:
            _LOGGER.error("Unknown dehumidifier mode: %s", mode)
            return False
        # 成功后 send_logic_command 会重新读取接口，模式以回读为准
        return await self.send_logic_command(3, mode_id)

    async def set_fan_speed(self, fan_mode: str):
        """设置风速: auto(自动风)/low(低风)/high(高风)。cmdId=2，写入 index[0]"""
        fan_id = self.fan_reverse.get(fan_mode)
        if fan_id is None:
            _LOGGER.error("Unknown dehumidifier fan mode: %s", fan_mode)
            return False
        # 成功后 send_logic_command 会重新读取接口，风速以回读为准
        return await self.send_logic_command(2, fan_id)

    async def set_target_humidity(self, humidity: int):
        """设置目标湿度 (30-80)。

        云端 preStatus 实测：cmdId=7 写 index[5]（集成读取的目标湿度槽），
        cmdId=1 是电源指令（parm 1=开机/0=关机），cmdId=4 写 index[11] 且会扰动
        index[8]/index[13]/index[21]，是"调湿度把机器关掉"的根因。
        故目标湿度走 cmdId=7（_hum_probe.py 实测 cid=7 首个命中，用户确认）。
        """
        humidity = max(30, min(80, int(humidity)))
        success = await self.send_logic_command(7, humidity)
        if success:
            self.status["target_humidity"] = humidity
        return success

    async def check_status(self):
        if await self._robust_send_command(self.check_url, self.check_data_template):
            return self.get_status()
        return None

    def get_status(self):
        return dict(self.status)

    async def refresh(self):
        refresh_data = {
            'refreshToken': self.refresh_token,
            'appKey': "1234567890",
            'format': '1',
        }
        try:
            async with self.session.post(self.refresh_url,
                                         headers=self.refresh_headers,
                                         data=refresh_data) as response:
                result = await response.json()
                if not isinstance(result, list) or not result:
                    _LOGGER.error("Hisense dehumidifier token refresh returned unexpected body: %s", result)
                    return False
                token = result[0].get("token") if isinstance(result[0], dict) else None
                if not token:
                    _LOGGER.error("Hisense dehumidifier token refresh response did not include token")
                    return False
                self.access_token = token
                _LOGGER.debug(f"Get dehumidifier access token: {self.access_token}")
                return True
        except Exception:
            _LOGGER.error("Failed to refresh dehumidifier token", exc_info=True)
            return False
