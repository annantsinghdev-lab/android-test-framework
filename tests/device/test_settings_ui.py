"""UI Automator tests on the system Settings app (via uiautomator2).

Rules followed here:
* never time.sleep() - always wait for an element with a timeout;
* match text with a case-insensitive regex, because wording differs between
  Android versions and OEMs ("Network & internet" vs "Network and internet");
* "Wi-Fi" on Android is often written with a NON-BREAKING hyphen (U+2011),
  so we match "wi.?fi" instead of the literal string.
"""
import pytest

pytestmark = pytest.mark.ui

SETTINGS_PKG = "com.android.settings"
NETWORK_ITEM = r"(?i)^network (&|and) internet$"
NETWORK_PAGE = r"(?i)^(internet|wi.?fi|sims?|mobile network|airplane mode|hotspot.*)$"


def open_settings(adb, ui):
    # -W waits until the activity has launched; -S stops any old instance first
    adb.shell("am start -W -S -a android.settings.SETTINGS")
    assert ui(packageName=SETTINGS_PKG).wait(timeout=10), "Settings did not open"


def find_network_item(ui):
    item = ui(textMatches=NETWORK_ITEM)
    if not item.wait(timeout=5):
        # Smaller screens: scroll the list until the item appears
        ui(scrollable=True).scroll.to(textMatches=NETWORK_ITEM)
    assert item.wait(timeout=5), "'Network & internet' not found in Settings"
    return item


def test_settings_opens(adb, ui):
    open_settings(adb, ui)
    assert ui.app_current()["package"] == SETTINGS_PKG


def test_network_and_internet_navigation(adb, ui):
    open_settings(adb, ui)
    find_network_item(ui).click()
    assert ui(textMatches=NETWORK_PAGE).wait(timeout=10), \
        "Network & internet page did not show Internet / Wi-Fi"
    ui.press("back")
    assert ui(textMatches=NETWORK_ITEM).wait(timeout=10), "did not return to Settings main screen"
