"""Wi-Fi, airplane mode and Bluetooth toggles.

Pattern used by every test here:  remember state -> change -> wait for the
system to report the new state -> restore original state in teardown (so one
test can never leave the device broken for the next one).
"""
import pytest

from framework import connectivity as net
from framework import device as dev
from framework.waits import wait_until


@pytest.fixture
def restore_radios(adb):
    wifi_before = net.wifi_enabled(adb)
    airplane_before = net.airplane_mode_on(adb)
    yield
    # airplane mode first: turning it off may itself switch Wi-Fi back on
    if net.airplane_mode_on(adb) != airplane_before:
        net.set_airplane_mode(adb, airplane_before)
    if wifi_before is not None and net.wifi_enabled(adb) != wifi_before:
        net.set_wifi(adb, wifi_before)


def test_wifi_toggle(adb, restore_radios):
    if net.wifi_enabled(adb) is None:
        pytest.skip("cannot read Wi-Fi state on this build")
    net.set_wifi(adb, False)
    wait_until(lambda: net.wifi_enabled(adb) is False, timeout=20, message="Wi-Fi did not turn off")
    net.set_wifi(adb, True)
    wait_until(lambda: net.wifi_enabled(adb) is True, timeout=20, message="Wi-Fi did not turn on")


def test_airplane_mode_toggle(adb, build, restore_radios):
    if build.sdk < 30:
        pytest.skip("'cmd connectivity airplane-mode' needs Android 11+")
    net.set_airplane_mode(adb, True)
    wait_until(lambda: net.airplane_mode_on(adb), timeout=15, message="airplane mode did not turn on")
    net.set_airplane_mode(adb, False)
    wait_until(lambda: not net.airplane_mode_on(adb), timeout=15, message="airplane mode did not turn off")


def test_bluetooth_toggle(adb, build):
    # Older emulator images have no Bluetooth at all; newer ones (API 33+) have
    # a virtual Bluetooth stack. Ask the device instead of guessing, and skip
    # honestly when the hardware is missing - that is why real-device labs exist.
    if not dev.has_feature(adb, "android.hardware.bluetooth"):
        pytest.skip("device has no Bluetooth feature (common on older emulator images)")
    before = net.bluetooth_enabled(adb)
    if before is None:
        pytest.skip("cannot read Bluetooth state on this build")
    try:
        net.set_bluetooth(adb, False)
        wait_until(lambda: net.bluetooth_enabled(adb) is False, timeout=20, message="BT did not turn off")
        net.set_bluetooth(adb, True)
        wait_until(lambda: net.bluetooth_enabled(adb) is True, timeout=20, message="BT did not turn on")
    finally:
        if before is not None and net.bluetooth_enabled(adb) != before:
            net.set_bluetooth(adb, before)
