"""Verified device profiles for the Hisense dehumidifier integration.

The cloud API does not report a firmware version for every device (the
CF24BD/UW used for the original command tests reports no firmware field).
An empty firmware value in a profile therefore means "the API reported no
firmware", not "all firmware versions are known to work". If a device starts
reporting a firmware version, or any other identity field differs, it no
longer matches and remains read-only until that exact combination is tested.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

POWER = "power"
FAN_SPEED = "fan_speed"
MODE = "mode"
TARGET_HUMIDITY = "target_humidity"
ALL_COMMANDS = frozenset({POWER, FAN_SPEED, MODE, TARGET_HUMIDITY})


@dataclass(frozen=True)
class VerifiedDeviceProfile:
    """Exact identity and individually verified write commands."""

    model: str
    device_code: str
    device_type_name: str
    firmware_version: str
    commands: frozenset[str]


# Only this exact CF24BD/UW identity was used for the command-by-command
# tests. Do not add another model or an unverified firmware combination here.
VERIFIED_DEVICE_PROFILES = (
    VerifiedDeviceProfile(
        model="CF24BD/UW",
        device_code="00000000008",
        device_type_name="海信除湿机",
        firmware_version="",
        commands=ALL_COMMANDS,
    ),
)


def identity_text(value: Any) -> str:
    """Return a normalized identity field without treating unknown types as empty."""
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    # A firmware field might be reported as a number. Tag it with its type so
    # values such as 0 or 1.2 can never match the "firmware not reported" slot.
    return f"<{type(value).__name__}:{value!r}>"


def supported_commands(device_info: dict[str, Any]) -> frozenset[str]:
    """Return only the commands verified for this exact device identity."""
    identity = (
        identity_text(device_info.get("device_name")),
        identity_text(device_info.get("device_code")),
        identity_text(device_info.get("device_type_name")),
        identity_text(device_info.get("firmware_version")),
    )
    for profile in VERIFIED_DEVICE_PROFILES:
        if identity == (
            profile.model,
            profile.device_code,
            profile.device_type_name,
            profile.firmware_version,
        ):
            return frozenset(profile.commands) & ALL_COMMANDS
    return frozenset()
