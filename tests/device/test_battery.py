"""Battery state via dumpsys battery, including FAKING device state.

``dumpsys battery set ...`` changes what the OS *believes* about the battery
without touching hardware. That lets us test low-battery behaviour in seconds
instead of draining a phone for hours. ``dumpsys battery reset`` undoes it.
"""
import pytest

from framework import battery
from framework.waits import wait_until


@pytest.fixture
def fake_battery(adb):
    yield
    battery.reset(adb)   # always restore real values, even if the test failed


def test_battery_level_in_range(adb):
    state = battery.battery_state(adb)
    assert "level" in state, f"no level in dumpsys battery: {state}"
    assert 0 <= int(state["level"]) <= 100


def test_battery_status_present(adb):
    state = battery.battery_state(adb)
    assert int(state.get("status", 0)) in battery.STATUS_NAMES, f"bad status: {state.get('status')}"


def test_battery_temperature_sane(adb):
    # reported in tenths of a degree C: 250 = 25.0 C
    temp = int(battery.battery_state(adb).get("temperature", 0))
    assert 0 <= temp <= 600, f"battery temperature out of range: {temp / 10:.1f} C"


def test_simulated_low_battery(adb, fake_battery):
    battery.set_level(adb, 15)
    wait_until(lambda: battery.battery_state(adb).get("level") == "15", timeout=10,
               message="battery level did not change to 15")


def test_simulated_unplug(adb, fake_battery):
    battery.unplug(adb)
    wait_until(lambda: battery.battery_state(adb).get("AC powered") == "false"
               and battery.battery_state(adb).get("USB powered") == "false",
               timeout=10, message="device still reports a charger after unplug")
