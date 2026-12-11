"""Battery state via ``dumpsys battery`` - and faking it for tests."""
from __future__ import annotations

from framework.adb import Adb

# BatteryManager.BATTERY_STATUS_* constants
STATUS_NAMES = {1: "unknown", 2: "charging", 3: "discharging", 4: "not charging", 5: "full"}


def parse_dumpsys_battery(text: str) -> dict[str, str]:
    """Turn ``dumpsys battery`` output into a dict.

    Example input::

        Current Battery Service state:
          AC powered: true
          USB powered: false
          status: 2
          health: 2
          level: 100
          temperature: 250
    """
    state = {}
    for line in text.splitlines():
        if ":" not in line or not line.startswith((" ", "\t")):
            continue
        key, _, value = line.strip().partition(":")
        state[key.strip()] = value.strip()
    return state


def battery_state(adb: Adb) -> dict[str, str]:
    return parse_dumpsys_battery(adb.shell("dumpsys battery"))


def set_level(adb: Adb, level: int) -> None:
    """Make the OS *believe* the battery is at ``level`` percent (no real drain)."""
    adb.shell(f"dumpsys battery set level {level}")


def unplug(adb: Adb) -> None:
    """Pretend the charger was removed."""
    adb.shell("dumpsys battery unplug")


def reset(adb: Adb) -> None:
    """Go back to the real battery values. ALWAYS call this in teardown."""
    adb.shell("dumpsys battery reset")
