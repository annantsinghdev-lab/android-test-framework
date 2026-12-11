"""Read and toggle Wi-Fi, Bluetooth and airplane mode from the shell.

Android changed these commands across versions, so each function tries the
modern command first and falls back to an older one.
"""
from __future__ import annotations

import re
from typing import Optional

from framework.adb import Adb, AdbError

_WIFI_RE = re.compile(r"Wi-?Fi is (enabled|disabled)", re.IGNORECASE)
_BT_ENABLED_RE = re.compile(r"^\s*enabled:\s*(true|false)", re.IGNORECASE | re.MULTILINE)
_BT_STATE_RE = re.compile(r"^\s*state:\s*(ON|OFF|TURNING_ON|TURNING_OFF|BLE_ON)", re.MULTILINE)


# --------------------------------------------------------------------------- #
# Wi-Fi
# --------------------------------------------------------------------------- #
def parse_wifi_state(text: str) -> Optional[bool]:
    """'Wifi is enabled' (cmd wifi status) or 'Wi-Fi is disabled' (dumpsys wifi)."""
    m = _WIFI_RE.search(text)
    if not m:
        return None
    return m.group(1).lower() == "enabled"


def wifi_enabled(adb: Adb) -> Optional[bool]:
    state = parse_wifi_state(adb.shell("cmd wifi status", check=False))   # Android 11+
    if state is None:
        state = parse_wifi_state(adb.shell("dumpsys wifi", check=False))  # older builds
    return state


def set_wifi(adb: Adb, enabled: bool) -> None:
    adb.shell(f"svc wifi {'enable' if enabled else 'disable'}")


# --------------------------------------------------------------------------- #
# Airplane mode
# --------------------------------------------------------------------------- #
def airplane_mode_on(adb: Adb) -> bool:
    return adb.shell("settings get global airplane_mode_on", check=False).strip() == "1"


def set_airplane_mode(adb: Adb, enabled: bool) -> None:
    """``cmd connectivity airplane-mode enable|disable`` (Android 11+)."""
    adb.shell(f"cmd connectivity airplane-mode {'enable' if enabled else 'disable'}")


# --------------------------------------------------------------------------- #
# Bluetooth
# --------------------------------------------------------------------------- #
def parse_bluetooth_state(dumpsys: str) -> Optional[bool]:
    m = _BT_ENABLED_RE.search(dumpsys)
    if m:
        return m.group(1).lower() == "true"
    m = _BT_STATE_RE.search(dumpsys)
    if m:
        return m.group(1) == "ON"
    return None


def bluetooth_enabled(adb: Adb) -> Optional[bool]:
    state = parse_bluetooth_state(adb.shell("dumpsys bluetooth_manager", check=False))
    if state is None:
        value = adb.shell("settings get global bluetooth_on", check=False).strip()
        state = {"1": True, "0": False}.get(value)
    return state


def set_bluetooth(adb: Adb, enabled: bool) -> None:
    verb = "enable" if enabled else "disable"
    try:
        adb.shell(f"cmd bluetooth_manager {verb}")   # Android 13+
    except AdbError:
        adb.shell(f"svc bluetooth {verb}")           # older builds
