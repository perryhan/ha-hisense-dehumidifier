"""Constants for the Hisense dehumidifier integration."""

DOMAIN = "hisense"

# Configuration keys
CONF_USERNAME = "username"
CONF_PASSWORD = "password"

# Options keys for water-tank mobile notifications
CONF_MOBILE_NOTIFY_ENABLED = "mobile_notify_enabled"
CONF_MOBILE_NOTIFY_TARGETS = "mobile_notify_targets"
# Existing installations keep the original behaviour: alert every registered
# mobile_app service unless the user explicitly turns mobile alerts off or
# chooses a subset of targets in the options flow.
DEFAULT_MOBILE_NOTIFY_ENABLED = True
