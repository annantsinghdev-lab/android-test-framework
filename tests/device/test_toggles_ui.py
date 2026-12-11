"""Wi-Fi and Bluetooth toggles THROUGH THE SETTINGS UI (UI Automator).

Each test taps the real switch in Settings like a user would, then checks
the result at the SYSTEM level (cmd wifi status / dumpsys bluetooth_manager),
not just on screen. A switch that moves on screen while the radio stays on
would be a real bug, and only the system-level check catches it.

(test_connectivity.py does the same toggles with shell commands: fast,
version-independent API-level checks. Both styles are useful.)
"""
import pytest

from framework import connectivity as net
from framework import device as dev
from framework import ui_settings as uis
from framework.waits import wait_until

pytestmark = pytest.mark.ui


@pytest.fixture
def restore_wifi(adb):
    before = net.wifi_enabled(adb)
    yield
    if before is not None and net.wifi_enabled(adb) != before:
        net.set_wifi(adb, before)


@pytest.fixture
def restore_bluetooth(adb):
    before = net.bluetooth_enabled(adb)
    yield
    if before is not None and net.bluetooth_enabled(adb) != before:
        net.set_bluetooth(adb, before)


def test_wifi_toggle_via_settings_ui(adb, ui, restore_wifi):
    if net.wifi_enabled(adb) is None:
        pytest.skip("cannot read Wi-Fi state on this build")
    net.set_wifi(adb, True)
    wait_until(lambda: net.wifi_enabled(adb) is True, timeout=20, message="Wi-Fi not on before the test")

    uis.open_settings_page(adb, ui, uis.WIFI_SETTINGS)
    uis.set_switch(ui, uis.WIFI_LABEL, want_on=False)
    wait_until(lambda: net.wifi_enabled(adb) is False, timeout=20,
               message="switch shows OFF but the Wi-Fi service is still enabled")

    uis.set_switch(ui, uis.WIFI_LABEL, want_on=True)
    wait_until(lambda: net.wifi_enabled(adb) is True, timeout=20,
               message="switch shows ON but the Wi-Fi service is still disabled")


def test_bluetooth_toggle_via_settings_ui(adb, ui, build, restore_bluetooth):
    if not dev.has_feature(adb, "android.hardware.bluetooth"):
        pytest.skip("device has no Bluetooth feature")
    if net.bluetooth_enabled(adb) is None:
        pytest.skip("cannot read Bluetooth state on this build")
    net.set_bluetooth(adb, True)
    wait_until(lambda: net.bluetooth_enabled(adb) is True, timeout=30, message="Bluetooth not on before the test")

    uis.open_bluetooth_page(adb, ui)    # Android 15+: Connected devices -> Connection preferences -> Bluetooth
    uis.set_switch(ui, uis.BLUETOOTH_LABEL, want_on=False, timeout=15)
    wait_until(lambda: net.bluetooth_enabled(adb) is False, timeout=30,
               message="switch shows OFF but Bluetooth is still enabled")

    uis.set_switch(ui, uis.BLUETOOTH_LABEL, want_on=True, timeout=15)
    wait_until(lambda: net.bluetooth_enabled(adb) is True, timeout=30,
               message="switch shows ON but Bluetooth is still disabled")
